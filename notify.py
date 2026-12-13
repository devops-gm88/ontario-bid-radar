#!/usr/bin/env python
"""Push one concise ntfy alert for new or closing changed trade bids.

Usage (run from this folder):
    python notify.py --dry-run
    python notify.py

An alert is produced only when the last run recorded a NEW or
CLOSING_CHANGED event for a bid that still classifies as a trade and is still
open or closing in the future. Everything else stays silent.

The endpoint comes from the environment and is never hardcoded:

    BID_RADAR_NTFY_URL      full topic URL, for example https://ntfy.example/mytopic
    BID_RADAR_NTFY_TOPIC    topic name, combined with BID_RADAR_NTFY_BASE
    BID_RADAR_NTFY_BASE     optional base, default https://ntfy.sh
    BID_RADAR_NTFY_CONFIG   optional JSON file holding ntfy_url or ntfy_topic

No endpoint configured means no alert and a zero exit, the same convention as
the other watchers in this workspace. A send failure returns a non zero exit so
a scheduled run shows up as failed.

A small state file next to the database remembers when the last check ran, so a
daily schedule does not repeat yesterday's alerts. A dry run never advances it.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import taxonomy
from store import Store

DEFAULT_DB = BASE_DIR / "data" / "bids.db"
DEFAULT_HOURS = 26.0
MAX_ITEMS = 10
TORONTO = ZoneInfo("America/Toronto")
STAMP = "%Y-%m-%dT%H:%M:%SZ"


@dataclass(frozen=True)
class AlertItem:
    kind: str
    portal: str
    bid_id: str
    bid_number: str
    title: str
    closing_at: str | None
    url: str

    @property
    def number(self) -> str:
        return self.bid_number or self.bid_id[:8]


def _parse_stamp(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.strptime(value, STAMP).replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _closing_label(value: str | None, now: datetime) -> str:
    moment = _parse_stamp(value)
    if moment is None:
        return "closing unknown"
    days = (moment - now).days
    when = moment.astimezone(TORONTO).strftime("%b %d %I:%M %p").replace(" 0", " ")
    return f"closes {when} ET, {days} day" + ("" if days == 1 else "s")


def collect(store: Store, since: str, now: datetime) -> list[AlertItem]:
    """One item per bid, NEW winning over CLOSING_CHANGED for the same bid."""
    items: dict[tuple[str, str], AlertItem] = {}
    for row in store.alertable_changes(since, now.strftime(STAMP)):
        key = (row["portal"], row["bid_id"])
        existing = items.get(key)
        if existing is not None and existing.kind == "new":
            continue
        items[key] = AlertItem(
            kind="new" if row["change_type"] == "NEW" else "closing_changed",
            portal=row["portal"],
            bid_id=row["bid_id"],
            bid_number=row["bid_number"],
            title=row["title"],
            closing_at=row["closing_at"],
            url=row["url"],
        )
    return list(items.values())


def render(items: list[AlertItem], now: datetime) -> tuple[str, str] | None:
    """Return (title, body) or None when there is nothing worth a push."""
    if not items:
        return None
    new = sum(1 for item in items if item.kind == "new")
    changed = len(items) - new
    parts = []
    if new:
        parts.append(f"{new} new")
    if changed:
        parts.append(f"{changed} closing changed")
    title = "Bid Radar: " + ", ".join(parts)

    lines = []
    for item in items[:MAX_ITEMS]:
        marker = "NEW" if item.kind == "new" else "MOVED"
        lines.append(
            f"[{marker}] {item.portal} {item.number}: {item.title} "
            f"({_closing_label(item.closing_at, now)})"
        )
    extra = len(items) - MAX_ITEMS
    if extra > 0:
        lines.append(f"and {extra} more in today's digest")
    return title, "\n".join(lines)


def resolve_endpoint() -> str:
    url = os.environ.get("BID_RADAR_NTFY_URL", "").strip()
    if url:
        return url
    topic = os.environ.get("BID_RADAR_NTFY_TOPIC", "").strip()
    base = os.environ.get("BID_RADAR_NTFY_BASE", "https://ntfy.sh").strip()
    if topic:
        return f"{base.rstrip('/')}/{topic}"
    config = os.environ.get("BID_RADAR_NTFY_CONFIG", "").strip()
    if config:
        try:
            data = json.loads(Path(config).read_text())
        except (OSError, ValueError):
            return ""
        for key in ("ntfy_url", "ntfy_topic"):
            value = str(data.get(key) or "").strip()
            if not value:
                continue
            if key == "ntfy_topic":
                return f"{base.rstrip('/')}/{value}"
            return value
    return ""


def send_alert(title: str, body: str, endpoint: str, timeout: float = 10.0) -> bool:
    """POST the alert to ntfy. Returns True only on a 2xx response."""
    import httpx

    headers = {
        "Title": title,
        "Tags": "construction,bid",
        "Content-Type": "text/plain; charset=utf-8",
    }
    try:
        with httpx.Client(timeout=timeout) as client:
            response = client.post(endpoint, content=body.encode("utf-8"), headers=headers)
        return 200 <= response.status_code < 300
    except Exception as exc:  # never print the endpoint, it carries the topic
        print(f"notify: send failed ({type(exc).__name__})", file=sys.stderr)
        return False


def state_path(db_path: Path) -> Path:
    return db_path.parent / "notify_state.json"


def load_watermark(path: Path) -> str | None:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    value = str(data.get("last_checked") or "").strip()
    return value or None


def save_watermark(path: Path, now: datetime) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"last_checked": now.strftime(STAMP)}, indent=2) + "\n"
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="notify.py",
        description="Push one ntfy alert for new or changed trade bids.",
    )
    parser.add_argument("--db", default=str(DEFAULT_DB), help="SQLite file path")
    parser.add_argument(
        "--hours",
        type=float,
        default=DEFAULT_HOURS,
        help="how far back to look when no watermark exists",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print the alert payload without sending it",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    db_path = Path(args.db)
    now = datetime.now(timezone.utc)

    if not db_path.exists():
        print(f"notify: no database at {db_path}, nothing to send")
        return 0

    watermark = load_watermark(state_path(db_path))
    since = watermark or (now - timedelta(hours=args.hours)).strftime(STAMP)

    with Store(db_path) as store:
        items = collect(store, since, now)
    rendered = render(items, now)

    if rendered is None:
        print("notify: no new or changed trade bids")
        if not args.dry_run:
            save_watermark(state_path(db_path), now)
        return 0

    title, body = rendered
    print(title)
    print()
    print(body)

    if args.dry_run:
        print("\n(dry run: payload printed, nothing sent)")
        return 0

    endpoint = resolve_endpoint()
    if not endpoint:
        print(
            "notify: no endpoint configured, set BID_RADAR_NTFY_URL; alert not sent",
            file=sys.stderr,
        )
        return 0

    if not send_alert(title, body, endpoint):
        return 1
    save_watermark(state_path(db_path), now)
    print("notify: sent")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
