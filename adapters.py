"""Adapters that turn public portal pages and open data into normalized bids.

Bids&Tenders uses two public surfaces:
    GET <base>/sitemap.xml            the portal's own published list of bid pages
    GET <base>/Module/Tenders/en/Tender/Detail/<guid>

Both are allowed by each portal's robots.txt. Login, vendor, preview, download
and API routes are never requested. No session, cookie or account is used.

CanadaBuys uses one public Open Data CSV from the Government of Canada. It is
read in a single request and filtered locally, with no per-row network calls.

Toronto uses the City Open Data CKAN datastore API. Package metadata is read
from package_show and open solicitations are paged through datastore_search.
Dataset download routes are never requested.

Metrolinx uses the public MERX open-solicitations listing and the linked
/public/solicitations/<id>/abstract pages. Only routes under /public/ that are
permitted by robots.txt are requested.
"""

from __future__ import annotations

import csv
import html
import io
import re
import sys
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from urllib.parse import quote, urljoin, urlparse
from zoneinfo import ZoneInfo

import httpx

try:  # scrapling ships its own resilient HTML selector
    from scrapling.parser import Selector
except Exception:  # pragma: no cover - fallback keeps the tool usable
    Selector = None  # type: ignore[assignment]

TORONTO = ZoneInfo("America/Toronto")
DEFAULT_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
_BID_ROW_SELECTOR = "table[aria-label='Bid Details'] tr"
_GUID = re.compile(r"/Detail/([0-9a-fA-F-]{8,})")
_WS = re.compile(r"[ \t\r\n\u00a0]+")

TORONTO_CKAN_DATASET_ID = "tobids-all-open-solicitations"
TORONTO_CKAN_PAGE_SIZE = 1000
TORONTO_PORTAL_URL = (
    "https://www.toronto.ca/business-economy/doing-business-with-the-city/"
    "searching-bidding-on-city-contracts/toronto-bids-portal/"
)
METROLINX_BASE = "https://www.metrolinx.merx.com"
METROLINX_OPEN_PATH = "/public/solicitations/open"
METROLINX_MAX_PAGES = 50
_METROLINX_HOSTS = ("www.metrolinx.merx.com", "metrolinx.merx.com")
_METROLINX_DISALLOWED_PATHS = (
    "/private/",
    "/public/registration/",
    "/public/authentication/",
    "/public/info/",
    "/public/supplier/services/",
)
_METROLINX_ABSTRACT_PATH = re.compile(
    r"^/public/solicitations/(\d+)/abstract/?$"
)
_METROLINX_HEADERS = {"Accept": "*/*"}

CANADABUYS_TIMEOUT = 60.0
CANADABUYS_FIELD_LIMIT = 10 * 1024 * 1024
CANADABUYS_DESCRIPTION_LIMIT = 2000
CANADABUYS_COLUMNS = {
    "title": "title-titre-eng",
    "reference": "referenceNumber-numeroReference",
    "solicitation": "solicitationNumber-numeroSollicitation",
    "publication": "publicationDate-datePublication",
    "closing": "tenderClosingDate-appelOffresDateCloture",
    "status": "tenderStatus-appelOffresStatut-eng",
    "gsin": "gsinDescription-nibsDescription-eng",
    "unspsc": "unspscDescription-eng",
    "category": "procurementCategory-categorieApprovisionnement",
    "notice_type": "noticeType-avisType-eng",
    "method": "procurementMethod-methodeApprovisionnement-eng",
    "region": "regionsOfDelivery-regionsLivraison-eng",
    "notice_url": "noticeURL-URLavis-eng",
    "description": "tenderDescription-descriptionAppelOffres-eng",
    "entity": "contractingEntityName-nomEntitContractante-eng",
}

ONTARIO_CITIES = (
    "Ottawa", "Kingston", "London", "Toronto", "Hamilton", "Mississauga",
    "Brampton", "Oakville", "Burlington", "Kitchener", "Waterloo", "Guelph",
    "Barrie", "Oshawa", "Windsor", "Sudbury", "Thunder Bay", "Peterborough",
)
OUT_OF_PROVINCE_TOKENS = (
    "Yukon", "Nunavut", "NWT", "Yellowknife", "Whitehorse",
    "Northern Canada", "Quebec", "Alberta", "British Columbia",
    "Nova Scotia", "New Brunswick", "Manitoba", "Saskatchewan",
)
NCR_TEXT_TOKENS = ("Ottawa", ", ON", "Ontario")
NCR_EXCLUDE_TOKENS = OUT_OF_PROVINCE_TOKENS + ("Gatineau",)
BLANK_REGION_TITLE_TOKENS = (
    "Ontario", ", ON", "CFB Kingston", "CFB Borden", "CFB Petawawa",
    "8 Wing Trenton", "ASU Toronto", "22 Wing North Bay",
)

# Field labels seen across the six portals. Missing labels are simply absent.
FIELD_ALIASES: dict[str, str] = {
    "bid number": "bid_number",
    "solicitation number": "bid_number",
    "bid name": "title",
    "solicitation name": "title",
    "bid status": "status",
    "solicitation status": "status",
    "bid closing date": "closing_text",
    "solicitation closing date": "closing_text",
    "bid classification": "classification",
    "solicitation classification": "classification",
    "bid type": "bid_type",
    "solicitation type": "bid_type",
    "published date": "published_text",
    "publication date": "published_text",
    "description": "description",
    "categories": "categories",
}


def clean(text: str | None) -> str:
    return _WS.sub(" ", text or "").strip()


def strip_prefix(text: str, prefixes: tuple[str, ...]) -> str:
    for prefix in prefixes:
        if text.lower().startswith(prefix.lower()):
            text = text[len(prefix):]
    return clean(text)


def parse_closing(text: str) -> str | None:
    """Convert 'Thu Jan 7, 2027 2:00:59 PM (EST)' into a UTC ISO timestamp."""
    raw = strip_prefix(clean(text), ("Bid Closing Date",))
    raw = re.sub(r"\s*\([A-Z]{2,4}\)\s*$", "", raw)
    for fmt in ("%a %b %d, %Y %I:%M:%S %p", "%a %b %d, %Y %I:%M %p"):
        try:
            naive = datetime.strptime(raw, fmt)
        except ValueError:
            continue
        return naive.replace(tzinfo=TORONTO).astimezone(timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
    return None


@contextmanager
def _csv_field_limit_at_least(minimum: int):
    previous = csv.field_size_limit()
    target = max(previous, minimum)
    while target > previous:
        try:
            csv.field_size_limit(target)
        except OverflowError:
            target //= 10
        else:
            break
    try:
        yield
    finally:
        csv.field_size_limit(previous)


def parse_canadabuys_closing(text: str) -> str | None:
    """Parse a CanadaBuys closing value into a UTC ISO timestamp.

    Offset and Z values are converted directly. Values without an offset are
    CanadaBuys Eastern local time. A date without a time closes at 23:59:59
    Eastern local time.
    """
    raw = clean(text)
    if not raw:
        return None
    if len(raw) == 10:
        try:
            day = date.fromisoformat(raw)
        except ValueError:
            return None
        moment = datetime(
            day.year, day.month, day.day, 23, 59, 59, tzinfo=TORONTO
        )
    else:
        candidate = raw[:-1] + "+00:00" if raw[-1:].lower() == "z" else raw
        try:
            moment = datetime.fromisoformat(candidate)
        except ValueError:
            return None
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=TORONTO)
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _is_ca_https_url(url: str) -> bool:
    try:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
    except ValueError:
        return False
    return parsed.scheme.lower() == "https" and host.endswith(".ca")


def _canadabuys_notice_url(identifier: str) -> str:
    ident = clean(identifier)
    if not ident:
        return ""
    path = quote(ident.lower(), safe="-_.~")
    return (
        "https://canadabuys.canada.ca/en/tender-opportunities/tender-notice/"
        + path
    )


def _plain_text(value: str | None) -> str:
    text = html.unescape(value or "")
    for escaped in ("\\r\\n", "\\n", "\\r"):
        text = text.replace(escaped, " ")
    return clean(text)


def _clip_text(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    clipped = text[:max(limit - 3, 0)].rsplit(" ", 1)[0].rstrip(" ,;:-")
    if not clipped:
        clipped = text[:max(limit - 3, 0)]
    return clipped + "..."


def _canadabuys_value(row: dict, key: str) -> str:
    return row.get(CANADABUYS_COLUMNS[key]) or ""


def _filter_tokens(value) -> tuple[str, ...]:
    if isinstance(value, str):
        items = [value]
    elif isinstance(value, (list, tuple)):
        items = list(value)
    else:
        items = []
    tokens = []
    for item in items:
        token = clean(str(item))
        if token:
            tokens.append(token)
    return tuple(tokens)


def _text_has_token(text: str, tokens: tuple[str, ...]) -> bool:
    lower = clean(text).lower()
    if not lower:
        return False
    for token in tokens:
        needle = clean(token).lower()
        if not needle:
            continue
        if needle[0].isalnum() and needle[-1].isalnum():
            pattern = (
                r"(?<![a-z0-9])" + re.escape(needle) + r"(?![a-z0-9])"
            )
            if re.search(pattern, lower):
                return True
        elif needle in lower:
            return True
    return False


def _canadabuys_region_matches(row: dict, filters: dict) -> bool:
    """Apply Ontario delivery rules to one CanadaBuys CSV row."""
    region_raw = _canadabuys_value(row, "region") or ""
    lines = [
        line.strip().lstrip("*").strip()
        for line in region_raw.splitlines()
    ]
    lines = [line for line in lines if line]
    region_contains = _filter_tokens(
        filters.get("ontario_region_contains")
        or filters.get("region_contains")
        or "Ontario"
    )
    cities = _filter_tokens(filters.get("ontario_cities") or ONTARIO_CITIES)
    ncr_tokens = _filter_tokens(
        filters.get("ncr_region_contains")
        or ("National Capital Region (NCR)",)
    )
    title = clean(_canadabuys_value(row, "title"))
    description = _canadabuys_value(row, "description") or ""

    if lines:
        if _text_has_token(region_raw, region_contains):
            return True
        if _text_has_token(region_raw, cities):
            return True
        if lines and all(
            _text_has_token(line, ncr_tokens) for line in lines
        ):
            ncr_text = _filter_tokens(
                filters.get("ncr_text_contains") or NCR_TEXT_TOKENS
            )
            ncr_exclude = _filter_tokens(
                filters.get("ncr_exclude_contains") or NCR_EXCLUDE_TOKENS
            )
            combined = f"{title} {description}"
            return (
                _text_has_token(combined, ncr_text)
                and not _text_has_token(combined, ncr_exclude)
            )
        return False

    excluded = _filter_tokens(
        filters.get("out_of_province_contains") or OUT_OF_PROVINCE_TOKENS
    )
    combined = f"{title} {description}"
    if _text_has_token(combined, excluded):
        return False
    entity_tokens = _filter_tokens(
        filters.get("blank_region_entity_contains") or "Ontario Region"
    )
    if _text_has_token(_canadabuys_value(row, "entity"), entity_tokens):
        return True
    title_tokens = _filter_tokens(
        filters.get("blank_region_title_contains")
        or BLANK_REGION_TITLE_TOKENS
    )
    return _text_has_token(title, title_tokens)


@dataclass
class Bid:
    portal: str
    region: str
    bid_id: str
    bid_number: str
    title: str
    status: str
    closing_at: str | None
    closing_text: str
    url: str
    trade_bucket: str = ""
    classification: str = ""
    bid_type: str = ""
    published_at: str | None = None
    description: str = ""
    categories: str = ""
    matched: tuple[str, ...] = field(default_factory=tuple)

    @property
    def is_open(self) -> bool:
        return self.status.strip().lower().startswith("open")


_MARKERS = ("described as:", "scope of work:", "work includes:")
_BOILERPLATE = re.compile(r"^(\*[^*]{0,80}\*\s*)+")


def title_from_description(description: str, limit: int = 110) -> str:
    """Recover a readable scope line when a portal repeats the bid number as the name."""
    text = clean(description)
    if not text:
        return ""
    text = _BOILERPLATE.sub("", text)
    lower = text.lower()
    for marker in _MARKERS:
        index = lower.find(marker)
        if index != -1:
            text = text[index + len(marker):].strip()
            break
    cut = text.find(". ")
    if cut > 20:
        text = text[:cut]
    text = text.strip(" .;:-")
    if len(text) > limit:
        clipped = text[:limit].rsplit(" ", 1)[0].rstrip(" ,;:-")
        text = clipped + "."
    return text


def parse_sitemap(xml: str) -> list[str]:
    return [
        url.strip()
        for url in re.findall(r"<loc>\s*(.*?)\s*</loc>", xml or "")
        if "/Tender/Detail/" in url
    ]


def _text_of(node) -> str:
    try:
        return clean(node.get_all_text())
    except Exception:
        return clean(getattr(node, "text", ""))


def parse_detail(html: str, url: str, portal: str, region: str) -> Bid | None:
    """Parse one public detail page. Returns None when no bid number is found."""
    if Selector is None:  # pragma: no cover
        raise RuntimeError("scrapling parser unavailable")

    sel = Selector(html)
    values: dict[str, str] = {}
    for row in sel.css(_BID_ROW_SELECTOR):
        heads = row.css("th")
        cells = row.css("td")
        if not heads or not cells:
            continue
        label = _text_of(heads[0]).rstrip(":").strip().lower()
        target = FIELD_ALIASES.get(label)
        if target and target not in values:
            values[target] = _text_of(cells[0])

    heading = ""
    nodes = sel.css("h1.tender-detail-title")
    if nodes:
        heading = _text_of(nodes[0])

    title = values.get("title") or heading
    placeholder = title.startswith(portal) or title.startswith("Bid Details")
    if placeholder and heading and " - " in heading:
        title = heading.split(" - ", 1)[0]

    bid_number = values.get("bid_number", "")
    match = _GUID.search(url)
    guid = match.group(1) if match else ""
    if not bid_number and not guid:
        return None
    if not title:
        return None

    categories = strip_prefix(
        values.get("categories", ""), ("Show Categories [+]", "Show Categories")
    )
    description = clean(values.get("description", ""))[:4000]
    if not title or (bid_number and title.strip().lower() == bid_number.strip().lower()):
        recovered = title_from_description(description)
        if recovered:
            title = recovered
    published = strip_prefix(values.get("published_text", ""), ("Published Date",))

    return Bid(
        portal=portal,
        region=region,
        bid_id=guid or bid_number,
        bid_number=bid_number or guid[:8],
        title=title,
        status=clean(values.get("status", "Unknown")) or "Unknown",
        closing_at=parse_closing(values.get("closing_text", "")),
        closing_text=clean(values.get("closing_text", "")),
        url=url,
        classification=clean(values.get("classification", "")),
        bid_type=clean(values.get("bid_type", "")),
        published_at=parse_closing(published) or None,
        description=description,
        categories=categories,
    )


def build_client(timeout: float = 45.0) -> httpx.Client:
    return httpx.Client(
        headers={
            "User-Agent": DEFAULT_UA,
            "Accept": "text/html,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-CA,en;q=0.9",
        },
        follow_redirects=True,
        timeout=timeout,
    )


def fetch_canadabuys_csv(
    portal: dict,
    client: httpx.Client | None = None,
    delay: float = 0.0,
    limit: int | None = None,
) -> tuple[list[Bid], list[str]]:
    """Fetch and filter the single public CanadaBuys open tender CSV."""
    del delay
    owned = client is None
    client = client or build_client(CANADABUYS_TIMEOUT)
    name = portal["name"]
    region = portal.get("region", "")
    url = portal["url"]
    filters = portal.get("filters") or {}
    categories = [
        clean(str(item)).lower()
        for item in (filters.get("categories") or ["CNST", "Construction"])
        if clean(str(item))
    ]
    bids: list[Bid] = []
    errors: list[str] = []
    try:
        try:
            response = client.get(url, timeout=CANADABUYS_TIMEOUT)
        except Exception as exc:
            return [], [f"{name}: CSV request failed: {type(exc).__name__}"]
        if response.status_code != 200:
            return [], [f"{name}: CSV HTTP {response.status_code}"]
        try:
            text = response.content.decode("utf-8-sig")
        except UnicodeDecodeError:
            return [], [f"{name}: CSV is not valid UTF-8"]

        now_stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with _csv_field_limit_at_least(CANADABUYS_FIELD_LIMIT):
            reader = csv.DictReader(io.StringIO(text, newline=""))
            try:
                for row in reader:
                    if limit is not None and len(bids) >= limit:
                        break
                    status = clean(
                        _canadabuys_value(row, "status")
                    ).lower()
                    if status != "open":
                        continue
                    category = _canadabuys_value(row, "category")
                    category_lower = category.lower()
                    if not any(token in category_lower for token in categories):
                        continue
                    if not _canadabuys_region_matches(row, filters):
                        continue
                    closing_text = clean(
                        _canadabuys_value(row, "closing")
                    )
                    closing_at = parse_canadabuys_closing(closing_text)
                    if closing_at is None or closing_at < now_stamp:
                        continue

                    reference = clean(
                        _canadabuys_value(row, "reference")
                    )
                    solicitation = clean(
                        _canadabuys_value(row, "solicitation")
                    )
                    identifier = reference or solicitation
                    if not identifier:
                        continue
                    title = clean(_canadabuys_value(row, "title"))
                    if not title:
                        continue
                    notice_url = clean(
                        _canadabuys_value(row, "notice_url")
                    )
                    if not _is_ca_https_url(notice_url):
                        notice_url = _canadabuys_notice_url(identifier)
                    if not _is_ca_https_url(notice_url):
                        continue

                    description = _clip_text(
                        _plain_text(
                            _canadabuys_value(row, "description")
                        ),
                        CANADABUYS_DESCRIPTION_LIMIT,
                    )
                    category_descriptions = [
                        _plain_text(_canadabuys_value(row, "gsin")),
                        _plain_text(_canadabuys_value(row, "unspsc")),
                    ]
                    categories_text = "; ".join(
                        item for item in category_descriptions if item
                    )
                    bid_type = (
                        clean(_canadabuys_value(row, "notice_type"))
                        or clean(_canadabuys_value(row, "method"))
                    )
                    classification = (
                        "Construction"
                        if "cnst" in category_lower
                        or "construction" in category_lower
                        else clean(category)
                    )
                    bids.append(
                        Bid(
                            portal=name,
                            region=region,
                            bid_id=identifier,
                            bid_number=solicitation or reference,
                            title=title,
                            status="Open",
                            closing_at=closing_at,
                            closing_text=closing_text,
                            url=notice_url,
                            classification=classification,
                            bid_type=bid_type,
                            published_at=parse_canadabuys_closing(
                                _canadabuys_value(row, "publication")
                            ),
                            description=description,
                            categories=categories_text,
                        )
                    )
            except csv.Error as exc:
                errors.append(
                    f"{name}: CSV parse failed: {type(exc).__name__}"
                )
    finally:
        if owned:
            client.close()
    return bids, errors


def _get(
    client: httpx.Client,
    url: str,
    retries: int = 2,
    params: dict | None = None,
    headers: dict | None = None,
) -> httpx.Response:
    last: Exception | None = None
    for attempt in range(retries):
        try:
            response = client.get(url, params=params, headers=headers)
            if response.status_code >= 500:
                raise httpx.HTTPStatusError(
                    f"server error {response.status_code}",
                    request=response.request,
                    response=response,
                )
            return response
        except (httpx.TransportError, httpx.HTTPStatusError) as exc:
            last = exc
            if attempt + 1 < retries:
                time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"request failed for {url}: {last}")


def fetch_bidsandtenders_sitemap(
    portal: dict,
    client: httpx.Client | None = None,
    delay: float = 0.35,
    limit: int | None = None,
) -> tuple[list[Bid], list[str]]:
    """Fetch one Bids&Tenders portal from its sitemap and detail pages."""
    owned = client is None
    client = client or build_client()
    base = portal["url"].rstrip("/")
    name = portal["name"]
    region = portal.get("region", "")
    bids: list[Bid] = []
    errors: list[str] = []
    try:
        response = _get(client, f"{base}/sitemap.xml")
        if response.status_code != 200:
            return [], [f"{name}: sitemap HTTP {response.status_code}"]
        urls = parse_sitemap(response.text)
        if limit:
            urls = urls[:limit]
        for url in urls:
            try:
                page = _get(client, url)
                if page.status_code != 200:
                    errors.append(f"{name}: {url} HTTP {page.status_code}")
                    continue
                bid = parse_detail(page.text, url, name, region)
                if bid is None:
                    errors.append(f"{name}: unparsed page {url}")
                else:
                    bids.append(bid)
            except Exception as exc:  # keep the run going on a single bad page
                errors.append(f"{name}: {url} {type(exc).__name__}")
            time.sleep(delay)
    finally:
        if owned:
            client.close()
    return bids, errors


def _record_value_ci(record: dict, name: str):
    target = name.strip().lower()
    for key, value in record.items():
        if str(key).strip().lower() == target:
            return value
    return None


def _toronto_active_resource(resources) -> str:
    active = [
        item for item in resources or []
        if isinstance(item, dict) and item.get("datastore_active")
    ]
    for item in active:
        if clean(str(item.get("name", ""))).lower() == "all solicitations":
            return clean(str(item.get("id", "")))
    if active:
        return clean(str(active[0].get("id", "")))
    return ""


def _toronto_deadline_at(value) -> str | None:
    raw = clean(str(value)) if value is not None else ""
    if not raw:
        return None
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        try:
            day = date.fromisoformat(raw)
        except ValueError:
            return None
        stamp = datetime(
            day.year, day.month, day.day, 23, 59, 59, tzinfo=TORONTO
        )
        return stamp.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        stamp = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=TORONTO)
    return stamp.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _toronto_issue_day(value) -> date | None:
    raw = clean(str(value)) if value is not None else ""
    if not raw:
        return None
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        return None


def _toronto_notice_url(record: dict) -> str:
    def valid(value) -> str:
        if not isinstance(value, str):
            return ""
        candidate = value.strip()
        if not candidate:
            return ""
        try:
            parsed = urlparse(candidate)
        except ValueError:
            return ""
        if parsed.scheme != "https" or not parsed.netloc:
            return ""
        return candidate

    for key in (
        "Notice URL",
        "Public Notice URL",
        "Solicitation URL",
        "URL",
        "Link",
    ):
        found = valid(_record_value_ci(record, key))
        if found:
            return found
    for key, value in record.items():
        lowered = str(key).strip().lower()
        if "url" in lowered or "link" in lowered:
            found = valid(value)
            if found:
                return found
    return TORONTO_PORTAL_URL


def _toronto_bid(
    record: dict, portal: str, region: str, now_stamp: str, today: date
) -> Bid | None:
    document = clean(str(record.get("Document Number") or ""))
    if not document:
        return None
    deadline = _toronto_deadline_at(record.get("Submission Deadline"))
    if not deadline or deadline < now_stamp:
        return None
    issue_raw = clean(str(record.get("Issue Date") or ""))
    if issue_raw:
        issue_day = _toronto_issue_day(issue_raw)
        if issue_day is not None and issue_day > today:
            return None
    classification = clean(str(record.get("High Level Category") or ""))
    description = clean(
        str(record.get("Solicitation Document Description") or "")
    )[:4000]
    title = (
        title_from_description(description, limit=140)
        or f"City of Toronto Solicitation {document}"
    )
    return Bid(
        portal=portal,
        region=region,
        bid_id=document,
        bid_number=document,
        title=title,
        status="Open",
        closing_at=deadline,
        closing_text=clean(str(record.get("Submission Deadline") or "")),
        url=_toronto_notice_url(record),
        classification=classification,
        bid_type=clean(str(record.get("RFx (Solicitation) Type") or "")),
        description=description,
        categories=classification,
    )


def fetch_toronto_ckan(
    portal: dict,
    client: httpx.Client | None = None,
    delay: float = 0.0,
    limit: int | None = None,
) -> tuple[list[Bid], list[str]]:
    """Read open City of Toronto solicitations from the CKAN datastore API."""
    owned = client is None
    client = client or build_client()
    base = portal["url"].rstrip("/")
    name = portal["name"]
    region = portal.get("region", "toronto")
    bids: list[Bid] = []
    errors: list[str] = []
    try:
        response = _get(
            client,
            f"{base}/api/3/action/package_show",
            params={"id": TORONTO_CKAN_DATASET_ID},
        )
        if response.status_code != 200:
            return [], [f"{name}: package_show HTTP {response.status_code}"]
        try:
            package = response.json()
        except ValueError:
            return [], [f"{name}: package_show invalid JSON"]
        if not isinstance(package, dict) or not package.get("success"):
            return [], [f"{name}: package_show failed"]
        result = package.get("result")
        if not isinstance(result, dict):
            return [], [f"{name}: package_show missing result"]
        resource_id = _toronto_active_resource(result.get("resources"))
        if not resource_id:
            return [], [f"{name}: no active datastore resource"]

        now = datetime.now(timezone.utc)
        now_stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        today = now.astimezone(TORONTO).date()
        offset = 0
        while True:
            if limit is not None and len(bids) >= limit:
                break
            params = {
                "resource_id": resource_id,
                "limit": TORONTO_CKAN_PAGE_SIZE,
                "offset": offset,
                "sort": "Submission Deadline desc",
            }
            response = _get(
                client,
                f"{base}/api/3/action/datastore_search",
                params=params,
            )
            if response.status_code != 200:
                errors.append(
                    f"{name}: datastore_search HTTP {response.status_code}"
                )
                break
            try:
                payload = response.json()
            except ValueError:
                errors.append(f"{name}: datastore_search invalid JSON")
                break
            result = payload.get("result") if isinstance(payload, dict) else None
            if not isinstance(result, dict):
                errors.append(f"{name}: datastore_search missing result")
                break
            records = result.get("records") or []
            if not records:
                break
            for record in records:
                if limit is not None and len(bids) >= limit:
                    break
                if not isinstance(record, dict):
                    continue
                bid = _toronto_bid(
                    record, name, region, now_stamp, today
                )
                if bid is not None:
                    bids.append(bid)
            offset += len(records)
            total = result.get("total")
            if isinstance(total, int) and offset >= total:
                break
            if len(records) < TORONTO_CKAN_PAGE_SIZE:
                break
            if delay:
                time.sleep(delay)
    except Exception as exc:
        errors.append(f"{name}: {type(exc).__name__}")
    finally:
        if owned:
            client.close()
    return bids, errors


def _metrolinx_url_allowed(url: str) -> bool:
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    if parsed.scheme != "https":
        return False
    if parsed.hostname not in _METROLINX_HOSTS:
        return False
    path = parsed.path or "/"
    if not path.startswith("/public/"):
        return False
    for prefix in _METROLINX_DISALLOWED_PATHS:
        if path.startswith(prefix):
            return False
    return True


def parse_metrolinx_listing(html_text: str) -> list[dict]:
    """Parse the open-solicitations table into row dictionaries."""
    if Selector is None:  # pragma: no cover
        raise RuntimeError("scrapling parser unavailable")
    sel = Selector(html_text)
    rows: list[dict] = []
    for row in sel.css("tr.mets-table-row"):
        links = row.css("a.solicitation-link")
        if not links:
            continue
        link = links[0]
        href = clean(str(link.attrib.get("href") or ""))
        title = _text_of(link)
        if not href or not title:
            continue
        region_nodes = row.css(".sol-region-item")
        published_nodes = row.css(".sol-publication-date .date-value")
        closing_nodes = row.css(".sol-closing-date .date-value")
        rows.append(
            {
                "href": href,
                "title": title,
                "region": _text_of(region_nodes[0]) if region_nodes else "",
                "published": (
                    _text_of(published_nodes[0]) if published_nodes else ""
                ),
                "closing": (
                    _text_of(closing_nodes[0]) if closing_nodes else ""
                ),
            }
        )
    return rows


def _metrolinx_next_page(html_text: str, current_url: str) -> str | None:
    if Selector is None:  # pragma: no cover
        raise RuntimeError("scrapling parser unavailable")
    sel = Selector(html_text)
    for link in sel.css("a[href]"):
        href = clean(str(link.attrib.get("href") or ""))
        if not href:
            continue
        rel = str(link.attrib.get("rel") or "").lower().split()
        text = _text_of(link).lower()
        aria = str(link.attrib.get("aria-label") or "").lower()
        classes = str(link.attrib.get("class") or "").lower().split()
        is_next = (
            "next" in rel
            or text in ("next", "next page", "next >", ">")
            or "next" in aria
            or "next" in classes
        )
        if not is_next:
            continue
        candidate = urljoin(current_url, href)
        if not _metrolinx_url_allowed(candidate):
            continue
        parsed = urlparse(candidate)
        if parsed.path.rstrip("/") != METROLINX_OPEN_PATH:
            continue
        return parsed._replace(fragment="").geturl()
    return None


def parse_metrolinx_abstract(html_text: str) -> dict[str, str]:
    """Parse the Basic Information, Details and Dates fields of an abstract."""
    if Selector is None:  # pragma: no cover
        raise RuntimeError("scrapling parser unavailable")
    sel = Selector(html_text)
    fields: dict[str, str] = {}
    for node in sel.css("div.mets-field"):
        labels = node.css(".mets-field-label")
        bodies = node.css(".mets-field-body")
        if not labels or not bodies:
            continue
        label = _text_of(labels[0]).rstrip(":").strip()
        if label and label not in fields:
            fields[label] = _text_of(bodies[0])
    return fields


def _metrolinx_field(fields: dict[str, str], name: str) -> str:
    target = name.strip().lower()
    for label, value in fields.items():
        if label.strip().lower() == target:
            return value
    return ""


def parse_metrolinx_date(text: str) -> date | None:
    raw = clean(text)
    if not raw:
        return None
    for fmt in ("%d-%b-%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    return None


def parse_metrolinx_closing(text: str) -> str | None:
    raw = clean(text)
    if not raw:
        return None
    parts = raw.rsplit(" ", 1)
    if (
        len(parts) == 2
        and re.fullmatch(r"[A-Za-z]{2,4}", parts[1])
        and parts[1].upper() not in ("AM", "PM")
    ):
        raw = parts[0].strip()
    for fmt in ("%d-%b-%Y %I:%M:%S %p", "%d-%b-%Y %I:%M %p"):
        try:
            naive = datetime.strptime(raw, fmt)
        except ValueError:
            continue
        return naive.replace(tzinfo=TORONTO).astimezone(
            timezone.utc
        ).strftime("%Y-%m-%dT%H:%M:%SZ")
    return None


def parse_metrolinx_categories(text: str) -> str:
    """Decode the categories tab fragment into a readable category list."""
    raw = text or ""
    for source, target in (
        ("\\u003C", "<"),
        ("\\u003E", ">"),
        ("\\u003c", "<"),
        ("\\u003e", ">"),
        ("\\/", "/"),
        ("\\'", "'"),
        ('\\"', '"'),
        ("\\n", "\n"),
        ("\\r", ""),
        ("\\t", " "),
    ):
        raw = raw.replace(source, target)
    names: list[str] = []
    pattern = r'class=["\']categoryName["\'][^>]*>(.*?)<'
    placeholders = {"loading", "loading...", "no entries", "next"}
    for match in re.finditer(pattern, raw, flags=re.I | re.S):
        value = clean(
            html.unescape(re.sub(r"<[^>]+>", " ", match.group(1)))
        )
        if value and value.lower() not in placeholders and value not in names:
            names.append(value)
    return "; ".join(names)


def fetch_metrolinx_merx(
    portal: dict,
    client: httpx.Client | None = None,
    delay: float = 0.35,
    limit: int | None = None,
) -> tuple[list[Bid], list[str]]:
    """Fetch Metrolinx public MERX open solicitations and their abstracts."""
    owned = client is None
    client = client or build_client()
    base = (portal.get("url") or METROLINX_BASE).rstrip("/")
    name = portal.get("name", "Metrolinx")
    region = portal.get("region", "ontario_transit")
    bids: list[Bid] = []
    errors: list[str] = []
    seen_ids: set[str] = set()
    try:
        rows: list[dict] = []
        visited: set[str] = set()
        current = f"{base}{METROLINX_OPEN_PATH}"
        for _ in range(METROLINX_MAX_PAGES):
            if current in visited:
                break
            if not _metrolinx_url_allowed(current):
                errors.append(f"{name}: blocked URL {current}")
                break
            visited.add(current)
            response = _get(client, current, headers=_METROLINX_HEADERS)
            if delay:
                time.sleep(delay)
            if response.status_code != 200:
                errors.append(f"{name}: {current} HTTP {response.status_code}")
                break
            page_rows = parse_metrolinx_listing(response.text)
            known = {row["href"] for row in rows}
            fresh = [row for row in page_rows if row["href"] not in known]
            if page_rows and not fresh:
                break
            rows.extend(fresh)
            next_url = _metrolinx_next_page(response.text, current)
            if not next_url or next_url in visited:
                break
            current = next_url

        now = datetime.now(timezone.utc)
        now_stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        today = now.astimezone(TORONTO).date()
        for row in rows:
            if limit is not None and len(bids) >= limit:
                break
            href = clean(str(row.get("href") or ""))
            href_path = urlparse(href).path or ""
            match = _METROLINX_ABSTRACT_PATH.match(href_path)
            if not match:
                errors.append(f"{name}: unsupported solicitation link {href}")
                continue
            solicitation_id = match.group(1)
            if solicitation_id in seen_ids:
                continue
            seen_ids.add(solicitation_id)
            listing_day = parse_metrolinx_date(str(row.get("closing") or ""))
            if listing_day is not None and listing_day < today:
                continue
            abstract_url = (
                f"{METROLINX_BASE}/public/solicitations/"
                f"{solicitation_id}/abstract"
            )
            if not _metrolinx_url_allowed(abstract_url):
                continue
            try:
                response = _get(
                    client, abstract_url, headers=_METROLINX_HEADERS
                )
                if delay:
                    time.sleep(delay)
                if response.status_code != 200:
                    errors.append(
                        f"{name}: {abstract_url} HTTP {response.status_code}"
                    )
                    continue
                fields = parse_metrolinx_abstract(response.text)
                closing_raw = _metrolinx_field(fields, "Closing Date")
                closing_at = parse_metrolinx_closing(closing_raw)
                closing_text = closing_raw
                if closing_at is None and listing_day is not None:
                    stamp = datetime(
                        listing_day.year,
                        listing_day.month,
                        listing_day.day,
                        23,
                        59,
                        59,
                        tzinfo=TORONTO,
                    )
                    closing_at = stamp.astimezone(timezone.utc).strftime(
                        "%Y-%m-%dT%H:%M:%SZ"
                    )
                    closing_text = clean(str(row.get("closing") or ""))
                if closing_at is None:
                    errors.append(
                        f"{name}: missing closing date {solicitation_id}"
                    )
                    continue
                if closing_at < now_stamp:
                    continue
                title = _metrolinx_field(fields, "Title") or clean(
                    str(row.get("title") or "")
                )
                if not title:
                    errors.append(f"{name}: missing title {solicitation_id}")
                    continue
                description = _metrolinx_field(fields, "Description")
                description = re.sub(
                    r"\s+See more\s*$", "", description
                )[:4000]
                number = (
                    _metrolinx_field(fields, "Solicitation Number")
                    or _metrolinx_field(fields, "Reference Number")
                    or solicitation_id
                )
                type_text = _metrolinx_field(fields, "Solicitation Type")
                if " - " in type_text:
                    classification = type_text.split(" - ", 1)[1].strip()
                else:
                    classification = type_text
                categories = ""
                categories_url = (
                    f"{METROLINX_BASE}/public/solicitations/"
                    f"{solicitation_id}/abstract/categories"
                )
                if _metrolinx_url_allowed(categories_url):
                    try:
                        cat_response = _get(
                            client,
                            categories_url,
                            headers={
                                **_METROLINX_HEADERS,
                                "X-Requested-With": "XMLHttpRequest",
                            },
                        )
                        if delay:
                            time.sleep(delay)
                        if cat_response.status_code == 200:
                            categories = parse_metrolinx_categories(
                                cat_response.text
                            )
                    except Exception:
                        categories = ""
                bids.append(
                    Bid(
                        portal=name,
                        region=region,
                        bid_id=solicitation_id,
                        bid_number=number,
                        title=title,
                        status="Open",
                        closing_at=closing_at,
                        closing_text=closing_text,
                        url=abstract_url,
                        classification=classification,
                        bid_type=type_text,
                        description=description,
                        categories=categories,
                    )
                )
            except Exception as exc:
                errors.append(
                    f"{name}: {solicitation_id} {type(exc).__name__}"
                )
    except Exception as exc:
        errors.append(f"{name}: {type(exc).__name__}")
    finally:
        if owned:
            client.close()
    return bids, errors


ADAPTERS = {
    "bidsandtenders_sitemap": fetch_bidsandtenders_sitemap,
    "canadabuys_csv": fetch_canadabuys_csv,
    "toronto_ckan": fetch_toronto_ckan,
    "metrolinx_merx": fetch_metrolinx_merx,
}


def fetch_portal(
    portal: dict,
    client: httpx.Client | None = None,
    delay: float = 0.35,
    limit: int | None = None,
) -> tuple[list[Bid], list[str]]:
    """Dispatch one portal to its configured adapter."""
    adapter_name = portal.get("adapter", "bidsandtenders_sitemap")
    fetcher = ADAPTERS.get(adapter_name)
    if fetcher is None:
        name = portal.get("name", "portal")
        return [], [f"{name}: unknown adapter {adapter_name}"]
    return fetcher(portal, client, delay=delay, limit=limit)