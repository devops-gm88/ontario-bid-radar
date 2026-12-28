"""Deterministic keyword classifier for Ontario municipal tender text.

The classifier is pure Python: no model calls, no randomness, no network.
Identical input always returns the identical bucket, so digests and change
tracking stay reproducible between runs.

Signal quality matters more than raw recall here. Each bucket therefore has two
keyword tiers:

    strong  domain specific wording such as "asphalt" or "fire alarm"
    weak    generic wording that only counts when it leads a title, such as
            "cleaning", "renovation" or "electric"

Weights:

    strong keyword in the title        3
    weak keyword in the title          2
    strong keyword in the categories   1, total contribution capped at 2
    strong keyword in the description  1, total contribution capped at 3
    weak keywords in categories or description are ignored

The portal category field is a broad commodity tree that often lists unrelated
sibling nodes, and descriptions are mostly submission boilerplate. Both are
therefore weak evidence and neither can create a trade on its own. The category
tree also cannot create a non trade on its own: a real construction category
blob lists siblings such as vending and food services that have nothing to do
with the bid. A trade bucket needs a score of at least 3 to win, which means a
real hit in the title, or a title hint confirmed by the page, or three
confirming phrases.

The portal's own classification field is consulted as an optional fourth
argument. When a portal tags a tender as Construction, the bid is treated as
trade work even if the title uses generic construction wording such as a source
list. That hint is ignored when the title names a pure service or when a supply
or study signal suppresses the trade, so consulting and goods tenders stay in
other_non_trade.

Ties, and any case where the non trade score is equal or higher, resolve to
other_non_trade so the digest stays clean. Ties between two trades fall back to
the declaration order of BUCKETS.

Two negative signals suppress an otherwise winning trade:

    supply only        "supply of", "supply and delivery", "supply only",
                       "pre-purchase of"
    study only         "management strategy", "feasibility study",
                       "environmental assessment", "class ea"

A pure goods tender or a pure strategy, plan or study does not become trade work
just because a material or asset word appears in its title. Both signals are
ignored when the title names construction or installation work, so "supply and
delivery of asphalt with installation" stays a paving bid. Descriptions are
deliberately not consulted for the exception: a long goods description that
mentions repairs or servicing would otherwise rescue a supply only tender.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

OTHER = "other_non_trade"

# Declaration order doubles as the deterministic tie break between trades.
BUCKETS: tuple[str, ...] = (
    "paving_sitework",
    "concrete_masonry",
    "mechanical_hvac",
    "electrical",
    "roofing_envelope",
    "landscaping_snow",
    "janitorial_facilities",
    "gc_renovations",
)

LABELS: dict[str, str] = {
    "paving_sitework": "Paving and Sitework",
    "concrete_masonry": "Concrete and Masonry",
    "mechanical_hvac": "Mechanical and HVAC",
    "electrical": "Electrical",
    "roofing_envelope": "Roofing and Envelope",
    "landscaping_snow": "Landscaping and Snow",
    "janitorial_facilities": "Janitorial and Facilities",
    "gc_renovations": "General Contracting and Renovations",
    OTHER: "Non trade (filtered)",
}

STRONG: dict[str, tuple[str, ...]] = {
    "paving_sitework": (
        "asphalt", "paving", "pavement", "resurfacing", "resurface",
        "slurry seal", "crack sealing", "pothole", "mill and overlay",
        "cold mix", "hot mix", "storm sewer", "sanitary sewer", "watermain",
        "water main", "road reconstruction", "road rehabilitation",
        "site servicing", "sanitary sewers", "storm sewers", "trunk sewer",
        "watermains", "water mains", "microsurfacing", "culvert replacement",
        "culvert rehabilitation", "culvert removal", "bridge rehabilitation",
        "pumping station upgrades", "pumping station construction",
        "road widening", "reconstruction and widening",
        "streetscaping construction", "stormwater drains", "sewer line",
        "soil remediation", "bridges rehabilitation", "bridge construction",
        "dam replacement", "sewer replacement", "line painting",
        "pavement marking", "parking lot", "trip hazard", "trip hazards",
        "sidewalk trip hazards", "catch basin cleaning", "shoreline protection",
    ),
    "concrete_masonry": (
        "concrete", "masonry", "precast", "shotcrete", "epoxy injection",
        "tuckpoint", "concrete repair", "concrete slab", "curb ramp",
        "masonry repair", "retaining wall", "retaining walls",
        "parking garage repair", "parking garage repairs", "garage repairs",
        "bridge deck", "concrete deck", "parapet",
    ),
    "mechanical_hvac": (
        "hvac", "heating", "ventilation", "air conditioning", "boiler", "chiller",
        "furnace", "plumbing", "ductwork", "refrigeration", "sprinkler system",
        "fire sprinkler", "building automation", "heat pump", "boilers",
        "chillers", "exhaust fan", "exhaust fans", "gas detection", "fan coil",
        "plumbing construction", "hvac and chiller", "bas replacement",
        "bas upgrade", "bas upgrades", "hoist", "compressor",
        "water treatment plant",
    ),
    "electrical": (
        "electrical", "luminaire", "transformer", "switchgear", "generator",
        "uninterruptible", "ups replacement", "panelboard", "fire alarm",
        "photovoltaic", "substation", "meter pedestal", "traffic signals",
        "street lighting", "advanced lighting", "fire and life safety",
        "communication cabling", "scada upgrades", "door control system",
        "ups batteries", "signalization", "traffic signalization", "streetlight",
        "streetlights", "radar speed display", "speed display sign", "audio visual",
        "audio-visual", "fibre", "fiber",
    ),
    "roofing_envelope": (
        "roof", "roofing", "re roof", "shingle", "membrane", "waterproofing",
        "building envelope", "glazing", "curtain wall", "eavestrough",
        "deep energy retrofit", "detention door", "roofs replacement",
    ),
    "landscaping_snow": (
        "landscaping", "landscape", "snow removal", "snow clearing",
        "winter maintenance", "salting", "de icing", "deicing", "de-icing",
        "turf", "grass cutting", "chain link fence", "fencing installation",
        "tree pruning", "forestry services", "playground", "playground equipment",
        "yard maintenance", "grounds maintenance",
    ),
    "janitorial_facilities": (
        "janitorial", "custodial", "litter collection", "debris collection",
    ),
    "gc_renovations": (
        "construction management", "general contractor", "general contracting",
        "design build", "design-build", "construction manager at risk", "cmar",
        "interior renovations", "interior renovation", "pre-qualification of general contractors",
        "fire station", "facility construction", "washroom structure",
        "carpet flooring replacement", "fit-up", "office fit-up",
        "building retrofit", "lab retrofit", "refit", "retrofit",
        "general construction", "recapitalization",
        "detachment renovation", "armoury", "training quarters",
        "asbestos abatement", "asbestos removal", "lead abatement",
        "demolition services", "demolition works", "demolition of",
    ),
    OTHER: (
        "information technology", "software", "cloud", "cybersecurity", "network",
        "data centre", "data center", "hardware refresh", "enterprise storage",
        "erp", "consulting", "consultant", "professional services", "legal",
        "insurance", "audit", "auditing", "actuarial", "marketing",
        "communications", "advertising", "public relations", "recruitment",
        "staffing", "human resources", "training", "facilitation", "coaching",
        "financial advisory", "financial audit", "banking", "investment",
        "engineering services", "architectural services", "planning services",
        "design services", "building condition report", "building condition reports",
        "study", "master plan", "feasibility", "survey",
        "research", "policy", "program delivery", "testing services",
        "laboratory", "medical", "pharmaceutical", "office supplies",
        "books", "media", "streaming", "ticketing", "catering",
        "food services", "vending", "workwear", "apparel", "promotional",
        "brokerage", "training services", "assessment services",
        "guard services", "security guard", "security services",
        "environmental assessment", "class ea", "subsurface utility engineering",
        "owner's advisor", "owners advisor",
        "contract administration and site inspection",
        "wifi", "wi-fi", "managed wifi", "wireless network", "tree inventory",
    ),
}

WEAK: dict[str, tuple[str, ...]] = {
    "paving_sitework": (
        "curb", "curbing", "sidewalk", "granular", "excavation", "earthworks",
        "grading", "drainage", "culvert",
        "trail construction", "hardscape", "aggregate", "roadway", "median",
        "boulevard", "sod restoration",
    ),
    "concrete_masonry": (
        "brick", "block wall", "mortar", "rebar", "formwork", "cast in place",
        "foundation repair", "plinth", "stonework", "caulking", "grout",
        "structural repair", "steps and railing",
    ),
    "mechanical_hvac": (
        "mechanical", "steam", "radiant", "pump replacement",
        "make up air", "building automation system", "backflow",
        "dehumidification", "cooling tower", "plumbing fixture", "gas fitting",
        "water heater", "duct cleaning",
    ),
    "electrical": (
        "electric", "led", "lighting", "wiring", "conduit", "solar", "cctv",
        "security system", "access control", "arc flash", "motor control",
        "emergency lighting", "power distribution", "traffic signal",
        "street light", "ev charging", "electric vehicle charger",
    ),
    "roofing_envelope": (
        "window replacement", "door replacement", "siding", "cladding",
        "facade", "insulation upgrade", "sealant", "skylight", "roof anchor",
        "attic", "soffit", "flashing", "downspout",
    ),
    "landscaping_snow": (
        "tree", "tree removal", "arboriculture", "horticulture", "mowing",
        "garden", "irrigation", "planting", "mulch", "pruning", "weed control",
        "fence", "fencing", "bench", "trailhead", "sod",
        "emerald ash borer", "invasive species", "brush clearing",
    ),
    "janitorial_facilities": (
        "cleaning", "sanitizing", "disinfection", "floor care", "carpet cleaning",
        "window cleaning", "waste collection", "garbage", "recycling collection",
        "pest control", "facility maintenance", "building maintenance",
        "washroom", "paper products",
        "moving services", "storage services", "uniform", "laundry", "chimney",
        "elevator maintenance", "fire extinguisher", "first aid", "signage",
        "furniture",
    ),
    "gc_renovations": (
        "renovation", "addition", "demolition", "restoration",
        "fit out", "fitup", "interior alteration", "accessibility upgrade",
        "building construction", "new building", "multi trade",
        "tenant improvement", "turnkey construction", "heritage restoration",
        "washroom renovation", "arena", "community centre construction",
        "construction services",
    ),
}

# Goods only wording. These never describe work being performed on a site.
SUPPLY_ONLY: tuple[str, ...] = (
    "supply of",
    "supply and delivery",
    "supply & delivery",
    "supply only",
    "supply and deliver",
    "pre-purchase of",
    "pre purchase of",
    "prepurchase of",
)

# Strategy, planning and study wording.
STUDY_ONLY: tuple[str, ...] = (
    "management strategy",
    "feasibility study",
    "feasibility assessment",
    "strategic plan",
    "environmental assessment",
    "class ea",
    "conceptual design",
    "subsurface utility engineering",
    "sue investigation",
    "condition assessment",
    "condition assessments",
    "master plan",
    "management plan",
    "forest management plan",
    "tree inventory",
    "notice of planned procurements",
)

# Pure service wording. Unlike a study or goods signal, this wording is not
# cancelled by project words such as retrofit, because the title names the
# advisory service itself rather than construction work on the site.
SERVICE_ONLY: tuple[str, ...] = (
    "consulting services",
    "engineering services",
    "design services",
    "architectural services",
    "planning services",
    "technical services",
    "contract administration",
    "site inspection",
    "preliminary design",
    "detailed design",
    "design and construction administration",
    "condition assessment",
    "condition assessments",
)

# Work delivery wording that cancels a negative signal. Replacement and
# maintenance are deliberately absent: "supply of replacement filters" is still
# a goods tender, not a repair job.
WORK_PAIRING: tuple[str, ...] = (
    "construction of",
    "construction services",
    "construction work",
    "construction works",
    "construction management",
    "construction contract",
    "install",
    "installation",
    "installing",
    "installed",
    "repair",
    "repairs",
    "rehabilitate",
    "rehabilitation",
    "retrofit",
    "renovation",
    "demolition",
    "erection",
)

RESEARCH_FACILITY_PHRASES: tuple[str, ...] = (
    "research farm",
    "research centre",
    "research center",
    "research and development centre",
    "research and development center",
)

RESEARCH_WORK_TERMS: tuple[str, ...] = (
    *WORK_PAIRING,
    "fit-up",
    "upgrades",
)

_BOUNDARY = r"(?<![a-z0-9]){}(?![a-z0-9])"


def _patterns(words: tuple[str, ...]) -> tuple[tuple[str, re.Pattern[str]], ...]:
    compiled = []
    for word in words:
        body = re.escape(word).replace("\\ ", " ")
        compiled.append((word, re.compile(_BOUNDARY.format(body), re.I)))
    return tuple(compiled)


_STRONG_RE = {bucket: _patterns(words) for bucket, words in STRONG.items()}
_WEAK_RE = {bucket: _patterns(words) for bucket, words in WEAK.items()}
_SUPPLY_RE = _patterns(SUPPLY_ONLY)
_STUDY_RE = _patterns(STUDY_ONLY)
_SERVICE_RE = _patterns(SERVICE_ONLY)
_WORK_RE = _patterns(WORK_PAIRING)
_RESEARCH_FACILITY_RE = _patterns(RESEARCH_FACILITY_PHRASES)
_RESEARCH_WORK_RE = _patterns(RESEARCH_WORK_TERMS)
_BARE_RESEARCH_RE = re.compile(
    _BOUNDARY.format(re.escape("research")), re.I
)
# Facility names can contain a word that otherwise means a service. Strip the
# name word before the non trade score so a training centre or a laboratory
# building under construction is not filtered as a training or lab contract.
_TRAINING_FACILITY_RE = re.compile(
    r"(?<![a-z0-9])training(?=\s+(?:centre|center|quarters)(?![a-z0-9]))",
    re.I,
)
_FIBRE_NETWORK_RE = re.compile(
    r"(?<![a-z0-9])(?:fibre|fiber)\s+network(?![a-z0-9])", re.I
)
_BARE_LABORATORY_RE = re.compile(
    _BOUNDARY.format(re.escape("laboratory")), re.I
)
_LABORATORY_BUILDING_RE = re.compile(
    r"(?<![a-z0-9])laboratory(?![a-z0-9]).*(?<![a-z0-9])building(?![a-z0-9])",
    re.I | re.S,
)


@dataclass(frozen=True)
class Classification:
    bucket: str
    trade: bool
    score: int
    runner_up: str | None = None
    matched: tuple[str, ...] = field(default_factory=tuple)
    suppressed_by: str = ""

    @property
    def label(self) -> str:
        return LABELS.get(self.bucket, self.bucket)


def _research_facility_work_title(title: str) -> bool:
    """Return True for a named research facility with construction work."""
    if not any(
        pattern.search(title) for _, pattern in _RESEARCH_FACILITY_RE
    ):
        return False
    return any(
        pattern.search(title) for _, pattern in _RESEARCH_WORK_RE
    )


def _suppression(title: str) -> str:
    """Return the negative signal that blocks a trade, or an empty string."""
    for word, pattern in _SERVICE_RE:
        if pattern.search(title):
            return word
    for word, pattern in (*_SUPPLY_RE, *_STUDY_RE):
        if not pattern.search(title):
            continue
        if any(work.search(title) for _, work in _WORK_RE):
            return ""
        return word
    return ""


def _hits(
    patterns: tuple[tuple[str, re.Pattern[str]], ...],
    text: str,
    weight: int,
) -> tuple[int, list[str]]:
    if not text or weight == 0:
        return 0, []
    total = 0
    found: list[str] = []
    for word, pattern in patterns:
        if pattern.search(text):
            total += weight
            found.append(word)
    return total, found


def _score_bucket(
    bucket: str,
    title: str,
    categories: str,
    description: str,
) -> tuple[int, list[str]]:
    strong = _STRONG_RE.get(bucket, ())
    weak = _WEAK_RE.get(bucket, ())

    title_strong, hits_title = _hits(strong, title, 3)
    title_weak, hits_title_weak = _hits(weak, title, 2)
    cat_strong, hits_cat = _hits(strong, categories, 1)
    cat_strong = min(cat_strong, 2)
    desc_strong, hits_desc = _hits(strong, description, 1)
    desc_strong = min(desc_strong, 3)

    total = title_strong + title_weak + cat_strong + desc_strong
    matched = hits_title + hits_title_weak + hits_cat + hits_desc
    return total, matched


def classify(
    title: str = "",
    description: str = "",
    categories: str = "",
    classification: str = "",
) -> Classification:
    """Return the deterministic trade bucket for one tender."""
    title = title or ""
    categories = categories or ""
    description = description or ""

    trade_rows: list[tuple[int, int, str, list[str]]] = []
    for order, bucket in enumerate(BUCKETS):
        score, matched = _score_bucket(bucket, title, categories, description)
        trade_rows.append((score, order, bucket, matched))
    trade_score, _, trade_bucket, trade_hits = max(
        trade_rows, key=lambda row: (row[0], -row[1])
    )
    ranked = sorted(trade_rows, key=lambda row: (-row[0], row[1]))
    other_title = title
    if _research_facility_work_title(title):
        other_title = _BARE_RESEARCH_RE.sub(" ", other_title)
    other_title = _TRAINING_FACILITY_RE.sub(" ", other_title)
    other_title = _FIBRE_NETWORK_RE.sub(" ", other_title)
    if _LABORATORY_BUILDING_RE.search(title):
        other_title = _BARE_LABORATORY_RE.sub(" ", other_title)
    # The commodity category tree is too noisy to make a bid non trade on its
    # own. It also cannot make one trade on its own, so it is left out here.
    other_score, other_hits = _score_bucket(OTHER, other_title, "", description)
    other_title_score, _ = _score_bucket(OTHER, other_title, "", "")

    blocked = _suppression(title)
    construction_class = classification.strip().lower() == "construction"

    if trade_score >= 3 and other_score < trade_score:
        if blocked:
            return Classification(
                bucket=OTHER,
                trade=False,
                score=other_score,
                runner_up=trade_bucket,
                matched=(blocked,),
                suppressed_by=blocked,
            )
        runner = ranked[1][2] if len(ranked) > 1 and ranked[1][0] > 0 else None
        return Classification(
            bucket=trade_bucket,
            trade=True,
            score=trade_score,
            runner_up=runner,
            matched=tuple(dict.fromkeys(trade_hits)),
        )

    # A portal that tags a bid as Construction has stated the work type, so a
    # generic title still counts. The hint never overrides a pure service title
    # or a supply or study signal.
    if construction_class and not blocked and other_title_score == 0:
        # Weak hits from the category tree do not name a confident bucket, so
        # the generic construction bucket owns that bid instead.
        hint_bucket = (
            trade_bucket if trade_score >= 3 else "gc_renovations"
        )
        matched = tuple(dict.fromkeys(trade_hits)) or ("construction classification",)
        return Classification(
            bucket=hint_bucket,
            trade=True,
            score=max(trade_score, 3),
            runner_up=None,
            matched=matched,
        )

    runner = trade_bucket if trade_score >= 3 else None
    return Classification(
        bucket=OTHER,
        trade=False,
        score=other_score,
        runner_up=runner,
        matched=tuple(dict.fromkeys(other_hits or trade_hits)),
    )


def bucket_label(bucket: str) -> str:
    return LABELS.get(bucket, bucket)
