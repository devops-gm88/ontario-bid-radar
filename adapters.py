"""Adapters that turn public Bids&Tenders pages into normalized bids.

Only two public surfaces are read:
    GET <base>/sitemap.xml            the portal's own published list of bid pages
    GET <base>/Module/Tenders/en/Tender/Detail/<guid>

Both are allowed by each portal's robots.txt. Login, vendor, preview, download
and API routes are never requested. No session, cookie or account is used.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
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


def _get(client: httpx.Client, url: str, retries: int = 2) -> httpx.Response:
    last: Exception | None = None
    for attempt in range(retries):
        try:
            response = client.get(url)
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


def fetch_portal(
    portal: dict,
    client: httpx.Client | None = None,
    delay: float = 0.35,
    limit: int | None = None,
) -> tuple[list[Bid], list[str]]:
    """Fetch one portal. Returns the parsed bids and a list of error strings."""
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