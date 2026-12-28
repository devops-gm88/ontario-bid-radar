#!/usr/bin/env python3
"""Export currently open trade tenders as sanitized JSON for the public site.

The export is read only: SQLite is opened through a ``mode=ro`` URI and this
module contains no INSERT, UPDATE or DELETE statement. It makes no network
calls. Every free text field passes through ``clean_text`` and every link passes
through ``clean_url`` before ``assert_no_personal_data`` guards the write.

Typical runs:

    python radar.py export-open-bids --out /tmp/open-bids.json
    python export_open_bids.py --db /tmp/bids.db --out /tmp/open-bids.json
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote, urlsplit
from zoneinfo import ZoneInfo

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import taxonomy

PORTALS_FILE = BASE_DIR / "portals.json"
BIDS_DB = BASE_DIR / "data" / "bids.db"
DEFAULT_OUT = BASE_DIR / "data" / "open-bids.json"

ET = ZoneInfo("America/Toronto")
STAMP_FORMAT = "%Y-%m-%dT%H:%M:%SZ"

OPEN_BUCKETS = taxonomy.BUCKETS
TRADE_LABELS = taxonomy.LABELS
METROLINX_HOST = "www.metrolinx.merx.com"
METROLINX_PUBLIC_PREFIX = "/public/solicitations/"

# Short labels and display order used by the public open bids board.
REGION_LABELS: dict[str, str] = {
    "halton": "Halton",
    "peel": "Peel",
    "hamilton": "Hamilton",
    "york": "York",
    "durham": "Durham",
    "waterloo_wellington": "Waterloo and Wellington",
    "niagara": "Niagara",
    "simcoe": "Simcoe",
    "other_ontario": "Other Ontario",
    "toronto": "Toronto",
    "ontario_transit": "Provincial Transit (Metrolinx)",
    "ontario_federal": "Federal (CanadaBuys Ontario)",
}
REGION_ORDER = tuple(REGION_LABELS)
NON_MUNICIPAL_REGION_KEYS = ("ontario_federal", "ontario_transit")

SLUG_RE = re.compile(r"[^a-z0-9]+")
TENDER_ID_RE = re.compile(r"[^a-z0-9-]+")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
EMAIL_FALLBACK_RE = re.compile(r"\S+\s*@\s*\S+")
DASH_RUN_RE = re.compile(r"-{2,}")
PHONE_RE = re.compile(
    r"(?:\+?1[\s.\-]?)?(?:\(\d{3}\)|\d{3})[\s.\-]\d{3}[\s.\-]\d{4}\b"
)
BARE_PHONE_RE = re.compile(r"(?<!\d)\d{10}(?!\d)")
STREET_RE = re.compile(
    r"\b\d{1,6}\s+(?:[A-Za-z0-9.'\-]+\s+){0,3}"
    r"(?:street|st\.?|avenue|ave\.?|road|rd\.?|drive|dr\.?|boulevard|blvd\.?|"
    r"lane|ln\.?|way|court|ct\.?|place|pl\.?|crescent|cres\.?|trail|trl\.?|"
    r"parkway|pkwy\.?|highway|hwy\.?|circle|cir\.?|terrace|ter\.?)\b\.?",
    re.IGNORECASE,
)
WHITESPACE_RE = re.compile(r"\s+")


def portal_slug(name: object) -> str:
    """Derive the stable portal slug shared by exports and links."""
    return SLUG_RE.sub("-", str(name or "").lower()).strip("-")


def tender_id(portal: str, bid_id: object) -> str:
    """Build the deterministic public tender ID."""
    slug = portal_slug(portal)
    raw = f"{slug}-{str(bid_id or '')[:8]}"
    safe = TENDER_ID_RE.sub("-", raw.lower()).strip("-")
    return safe or slug


def utc_stamp(moment: datetime | None = None) -> str:
    moment = moment or datetime.now(timezone.utc)
    return moment.astimezone(timezone.utc).strftime(STAMP_FORMAT)


def parse_stamp(value) -> datetime | None:
    """Parse an ISO 8601 timestamp, returning None for absent or bad input."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def clean_text(value: object, limit: int = 180) -> str:
    """Strip personal contact details and address parts from free text."""
    text = str(value or "")
    text = text.replace("\u2019", "'").replace("\u2018", "'")
    text = text.replace("\u201c", '"').replace("\u201d", '"')
    for dash in ("\u2014", "\u2013", "\u2012", "\u2015"):
        text = text.replace(dash, " - ")
    text = text.replace("\u2022", " ").replace("\u00a0", " ")
    text = DASH_RUN_RE.sub(" - ", text)
    text = EMAIL_RE.sub(" ", text)
    text = EMAIL_FALLBACK_RE.sub(" ", text)
    text = text.replace("@", " ")
    text = STREET_RE.sub(" ", text)
    text = PHONE_RE.sub(" ", text)
    text = BARE_PHONE_RE.sub(" ", text)
    text = text.replace("*", " ")
    text = WHITESPACE_RE.sub(" ", text).strip(" ,;:.-")
    if len(text) > limit:
        cut = text[:limit]
        if " " in cut:
            cut = cut.rsplit(" ", 1)[0]
        text = cut.rstrip(" ,;:.-") + "."
    return text


def clean_url(raw: object) -> str:
    """Allow public .ca hosts and Metrolinx public solicitation pages only.

    Query strings are always dropped. Arbitrary .com hosts and Metrolinx
    private paths are rejected.
    """
    text = str(raw or "").strip()
    if not text:
        return ""
    try:
        parts = urlsplit(text)
    except ValueError:
        return ""
    host = (parts.hostname or "").lower()
    if host == METROLINX_HOST:
        if parts.scheme != "https":
            return ""
        path = parts.path or ""
        if not path.startswith(METROLINX_PUBLIC_PREFIX):
            return ""
        if "/private/" in path.lower():
            return ""
        if "@" in path or " " in path or ".." in path.split("/"):
            return ""
        return f"https://{host}{path}"
    if parts.scheme not in ("http", "https"):
        return ""
    if not host.endswith(".ca"):
        return ""
    path = parts.path or "/"
    if "@" in path or " " in path:
        return ""
    return f"https://{host}{path}"


def open_readonly(path: Path) -> sqlite3.Connection:
    """Open an existing SQLite file without any write capability."""
    if not path.exists():
        raise SystemExit(f"bid database not found: {path}")
    uri = f"file:{quote(str(path.resolve()))}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def public_portal_url(raw: object) -> str:
    """Return the public tender portal URL from the registry without query data."""
    text = str(raw or "").strip()
    if not text:
        return ""
    try:
        parts = urlsplit(text)
    except ValueError:
        return ""
    host = (parts.hostname or "").lower()
    if parts.scheme not in ("http", "https") or not host:
        return ""
    path = parts.path or ""
    if "@" in path or " " in path:
        return ""
    if path == "/":
        path = ""
    return f"https://{host}{path}"


def _text_fields(value: object, key: str = "") -> list[str]:
    """Yield every free text string, skipping link fields and numeric ids."""
    if isinstance(value, dict):
        found: list[str] = []
        for name, item in value.items():
            if name in (
                "source_url",
                "portal_url",
                "url",
                "id",
                "closing_at",
                "generated_at",
            ):
                continue
            found.extend(_text_fields(item, name))
        return found
    if isinstance(value, list):
        found = []
        for item in value:
            found.extend(_text_fields(item, key))
        return found
    if isinstance(value, str):
        return [value]
    return []


def assert_no_personal_data(payload: dict) -> None:
    """Fail the run rather than publish contact details."""
    blob = json.dumps(payload, ensure_ascii=False)
    if "@" in blob:
        raise ValueError("email address found in export payload")
    for text in _text_fields(payload):
        if PHONE_RE.search(text) or BARE_PHONE_RE.search(text):
            raise ValueError("phone number found in export payload")
        if STREET_RE.search(text):
            raise ValueError("street address found in export payload")


def write_json(path: Path, payload: dict) -> None:
    """Write a payload only after the contact detail guard passes."""
    assert_no_personal_data(payload)
    text = json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False)
    path.write_text(text + "\n", encoding="utf-8")


def load_portals(path: Path | str | None = None) -> tuple[dict[str, str], ...]:
    """Load enabled portals from the shared registry in display order."""
    source = Path(path) if path is not None else PORTALS_FILE
    payload = json.loads(source.read_text(encoding="utf-8"))
    entries = payload.get("portals") if isinstance(payload, dict) else payload
    if not isinstance(entries, list):
        raise ValueError(f"portal registry has no portals list: {source}")
    portals: list[dict[str, str]] = []
    seen: set[str] = set()
    for entry in entries:
        if not isinstance(entry, dict) or not entry.get("enabled"):
            continue
        name = str(entry.get("name") or "").strip()
        url = str(entry.get("url") or "").strip()
        public_url = public_portal_url(entry.get("portal_url") or url)
        if not public_url:
            public_url = public_portal_url(url)
        region_key = str(entry.get("region") or "").strip().lower()
        slug = portal_slug(name)
        if not name or not url or not public_url or not slug or slug in seen:
            continue
        seen.add(slug)
        label = REGION_LABELS.get(
            region_key,
            region_key.replace("_", " ").title() if region_key else "Other Ontario",
        )
        portals.append(
            {
                "slug": slug,
                "name": name,
                "region_key": region_key,
                "region": label,
                "url": public_url,
            }
        )
    return tuple(portals)


def _portal_lookup(
    portals: tuple[dict[str, str], ...],
) -> dict[str, dict[str, str]]:
    lookup: dict[str, dict[str, str]] = {}
    for portal in portals:
        lookup[portal["slug"]] = portal
        lookup[portal["name"].strip().lower()] = portal
    return lookup


def load_open_tenders(
    db_path: Path,
    portals: tuple[dict[str, str], ...],
    now: datetime,
    lag_days: int = 0,
    max_days: int = 90,
) -> tuple[list[dict], int]:
    """Read open trade tenders closing between now and now plus max_days."""
    if lag_days < 0:
        raise ValueError("lag_days must be zero or positive")
    if max_days < 0:
        raise ValueError("max_days must be zero or positive")

    now_stamp = utc_stamp(now)
    end_stamp = utc_stamp(now + timedelta(days=max_days))
    clauses = [
        "lower(status) LIKE 'open%'",
        "trade_bucket != 'other_non_trade'",
        "trade_bucket != ''",
        "closing_at IS NOT NULL",
        "closing_at >= ?",
        "closing_at <= ?",
    ]
    params: list[str] = [now_stamp, end_stamp]
    if lag_days > 0:
        clauses.append("first_seen IS NOT NULL AND first_seen != ''")
        clauses.append("first_seen <= ?")
        params.append(utc_stamp(now - timedelta(days=lag_days)))

    conn = open_readonly(db_path)
    try:
        rows = conn.execute(
            "SELECT portal, bid_id, bid_number, title, status, closing_at,"
            " region, url, trade_bucket, bid_type, description, first_seen"
            " FROM bids WHERE " + " AND ".join(clauses),
            params,
        ).fetchall()
    finally:
        conn.close()

    lookup = _portal_lookup(portals)
    limit_moment = now + timedelta(days=max_days)
    tenders: list[dict] = []
    dropped = 0
    for row in rows:
        portal = lookup.get(str(row["portal"]).strip().lower())
        if portal is None:
            dropped += 1
            continue
        bucket = str(row["trade_bucket"] or "").strip()
        if bucket not in OPEN_BUCKETS:
            continue
        closing = parse_stamp(row["closing_at"])
        if closing is None or closing < now or closing > limit_moment:
            continue
        source = clean_url(row["url"])
        if not source:
            dropped += 1
            continue
        first_seen = parse_stamp(row["first_seen"])
        title = clean_text(row["title"], limit=140) or (
            f"{portal['name']} tender posting"
        )
        tenders.append(
            {
                "id": tender_id(portal["name"], str(row["bid_id"])),
                "title": title,
                "bid_number": clean_text(row["bid_number"], limit=40),
                "bid_type": clean_text(row["bid_type"], limit=48),
                "city": portal["name"],
                "city_slug": portal["slug"],
                "region_key": portal["region_key"],
                "region": portal["region"],
                "trade_bucket": bucket,
                "trade_label": TRADE_LABELS[bucket],
                "posted_date": (
                    first_seen.astimezone(ET).date().isoformat() if first_seen else ""
                ),
                "closing_at": utc_stamp(closing),
                "closing_date": closing.astimezone(ET).date().isoformat(),
                "source_url": source,
                "summary": clean_text(row["description"], limit=180),
            }
        )

    tenders.sort(key=lambda item: (item["closing_at"], item["city"], item["title"]))
    return tenders, dropped


def build_portals(portals: tuple[dict[str, str], ...]) -> list[dict]:
    """Build the public portal metadata list used by city hubs."""
    return [
        {
            "slug": portal["slug"],
            "name": portal["name"],
            "region_key": portal["region_key"],
            "region": portal["region"],
            "url": portal["url"],
        }
        for portal in portals
    ]


def load_filtered_by_portal(
    db_path: Path,
    portals: tuple[dict[str, str], ...],
    now: datetime,
) -> tuple[dict[str, list[dict]], int]:
    """Return open, non-expired non trade postings grouped by portal slug.

    Every field is scrubbed with the same helpers as the main tender list. Rows
    with an unsafe or missing link are dropped, so each entry still points at a
    public portal page.
    """
    now_stamp = utc_stamp(now)
    conn = open_readonly(db_path)
    try:
        rows = conn.execute(
            "SELECT portal, bid_id, bid_number, title, status, closing_at,"
            " closing_text, url, bid_type, classification FROM bids"
            " WHERE trade_bucket = 'other_non_trade'"
            " AND lower(status) LIKE 'open%'"
            " AND closing_at IS NOT NULL AND closing_at >= ?"
            " ORDER BY closing_at ASC, portal ASC, title ASC",
            (now_stamp,),
        ).fetchall()
    finally:
        conn.close()

    lookup = _portal_lookup(portals)
    grouped: dict[str, list[dict]] = {}
    dropped = 0
    for row in rows:
        portal = lookup.get(str(row["portal"]).strip().lower())
        if portal is None:
            dropped += 1
            continue
        closing = parse_stamp(row["closing_at"])
        if closing is None or closing < now:
            continue
        source = clean_url(row["url"])
        if not source:
            dropped += 1
            continue
        entry = {
            "bid_number": clean_text(row["bid_number"], limit=40),
            "title": clean_text(row["title"], limit=140)
            or f"{portal['name']} posting",
            "closing_at": utc_stamp(closing),
            "closing_text": clean_text(row["closing_text"], limit=120),
            "url": source,
            "bid_type": clean_text(row["bid_type"], limit=48),
            "classification": clean_text(row["classification"], limit=48),
        }
        grouped.setdefault(portal["slug"], []).append(entry)
    return grouped, dropped


def build_regions(
    portals: tuple[dict[str, str], ...], tenders: list[dict]
) -> list[dict]:
    """Build the ordered region and municipality count tree."""
    region_order: list[str] = []
    region_labels: dict[str, str] = {}
    cities_by_region: dict[str, list[dict[str, str]]] = {}
    for portal in portals:
        key = portal["region_key"] or portal_slug(portal["region"]).replace("-", "_")
        if key not in region_labels:
            region_order.append(key)
            region_labels[key] = REGION_LABELS.get(key, portal["region"])
            cities_by_region[key] = []
        cities_by_region[key].append(portal)

    ordered_keys = [key for key in REGION_ORDER if key in region_labels]
    ordered_keys.extend(key for key in region_order if key not in ordered_keys)

    regions: list[dict] = []
    for key in ordered_keys:
        cities = []
        region_count = 0
        for portal in cities_by_region[key]:
            count = sum(
                1
                for tender in tenders
                if tender["city_slug"] == portal["slug"]
                and tender["region_key"] == key
            )
            region_count += count
            cities.append(
                {"slug": portal["slug"], "name": portal["name"], "count": count}
            )
        regions.append(
            {
                "key": key,
                "label": region_labels[key],
                "count": region_count,
                "cities": cities,
            }
        )
    return regions


def build_buckets(tenders: list[dict]) -> list[dict]:
    counts: dict[str, int] = {}
    for tender in tenders:
        counts[tender["trade_bucket"]] = counts.get(tender["trade_bucket"], 0) + 1
    return [
        {"key": key, "label": TRADE_LABELS[key], "count": counts.get(key, 0)}
        for key in OPEN_BUCKETS
    ]


def export_open_bids(
    db_path: Path,
    out_path: Path,
    portals_path: Path | str | None = None,
    now: datetime | None = None,
    lag_days: int = 0,
    max_days: int = 90,
) -> dict:
    """Build, sanitize and write the open bids export."""
    moment = now or datetime.now(timezone.utc)
    portals = load_portals(portals_path)
    tenders, dropped = load_open_tenders(
        db_path, portals, moment, lag_days=lag_days, max_days=max_days
    )
    filtered, filtered_dropped = load_filtered_by_portal(db_path, portals, moment)
    regions = build_regions(portals, tenders)
    municipal_portal_count = sum(
        1
        for portal in portals
        if portal["region_key"] not in NON_MUNICIPAL_REGION_KEYS
    )
    filtered_total = sum(len(items) for items in filtered.values())
    payload = {
        "generated_at": utc_stamp(moment),
        "lag_days": lag_days,
        "max_days": max_days,
        "portal_count": len(portals),
        "municipal_portal_count": municipal_portal_count,
        "region_count": len(regions),
        "total": len(tenders),
        "filtered_total": filtered_total,
        "regions": regions,
        "buckets": build_buckets(tenders),
        "tenders": tenders,
        "portals": build_portals(portals),
        "filtered_by_portal": filtered,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    write_json(out_path, payload)
    return {
        "out": str(out_path),
        "tenders": len(tenders),
        "filtered": filtered_total,
        "portals": len(portals),
        "regions": len(regions),
        "dropped": dropped + filtered_dropped,
        "generated_at": payload["generated_at"],
    }


def parse_now(value: str | None) -> datetime:
    if not value:
        return datetime.now(timezone.utc)
    moment = parse_stamp(value)
    if moment is None:
        raise SystemExit(f"bad --now value: {value}")
    return moment


def print_summary(result: dict, lag_days: int, max_days: int) -> None:
    print(f"export_open_bids: {result['tenders']} open trade tenders")
    print(f"  filtered   {result.get('filtered', 0)} open non trade postings")
    print(f"  out        {result['out']}")
    print(f"  portals    {result['portals']} enabled across {result['regions']} regions")
    print(f"  lag_days   {lag_days}")
    print(f"  max_days   {max_days}")
    print(f"  dropped    {result['dropped']} (missing link or unknown portal)")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Export open trade tenders as sanitized JSON for the public site."
    )
    parser.add_argument("--db", default=str(BIDS_DB), help="bids.db path, opened read only")
    parser.add_argument(
        "--portals",
        default=str(PORTALS_FILE),
        help="shared portal registry JSON path",
    )
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="output JSON file path")
    parser.add_argument(
        "--lag-days",
        type=int,
        default=0,
        help="minimum days since first_seen before a tender is public (default 0)",
    )
    parser.add_argument(
        "--max-days",
        type=int,
        default=90,
        help="include tenders closing within this many days (default 90)",
    )
    parser.add_argument("--now", default=None, help="ISO timestamp override for tests")
    parser.add_argument("--quiet", action="store_true", help="suppress the summary")
    args = parser.parse_args(argv)

    if args.lag_days < 0:
        parser.error("--lag-days must be zero or positive")
    if args.max_days < 0:
        parser.error("--max-days must be zero or positive")

    now = parse_now(args.now)
    result = export_open_bids(
        Path(args.db),
        Path(args.out),
        portals_path=Path(args.portals),
        now=now,
        lag_days=args.lag_days,
        max_days=args.max_days,
    )

    if not args.quiet:
        print_summary(result, args.lag_days, args.max_days)
    return 0


if __name__ == "__main__":
    sys.exit(main())
