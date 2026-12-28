#!/usr/bin/env python
"""Ontario Construction Bid Radar command line entry point.

Usage (run from this folder):
    python radar.py fetch
    python radar.py digest --days 14 --region halton

Run with the pinned workspace interpreter:
    python radar.py fetch

Zero paid model calls: classification is keyword scoring in taxonomy.py and
fetching is plain HTTP against each portal's own public sitemap and bid pages.
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import adapters
import taxonomy
from store import Store

PORTALS_FILE = BASE_DIR / "portals.json"
DB_FILE = BASE_DIR / "data" / "bids.db"

REGION_LABELS = {
    "all": "All regions",
    "toronto": "Toronto",
    "halton": (
        "Halton (Oakville, Burlington, Halton Region, Milton, Halton Hills)"
    ),
    "peel": "Peel (Mississauga, Brampton, Peel Region, Caledon)",
    "hamilton": "Hamilton",
    "york": (
        "York (York Region, Vaughan, Markham, Richmond Hill, Newmarket,"
        " Aurora, Georgina, King, East Gwillimbury)"
    ),
    "durham": (
        "Durham (Durham Region, Oshawa, Whitby, Ajax, Pickering, Clarington,"
        " Scugog, Uxbridge)"
    ),
    "waterloo_wellington": (
        "Waterloo and Wellington (Guelph, Region of Waterloo, Kitchener,"
        " Waterloo, Wellington County)"
    ),
    "niagara": (
        "Niagara (Niagara Region, St. Catharines, Niagara Falls, Welland,"
        " Port Colborne, Lincoln, Grimsby, Fort Erie, Pelham)"
    ),
    "simcoe": (
        "Simcoe (Barrie, Innisfil, Orillia, Wasaga Beach, Midland,"
        " New Tecumseth)"
    ),
    "other_ontario": (
        "Other Ontario (London, Brantford, Greater Sudbury, Thunder Bay,"
        " Belleville, Sarnia, Sault Ste. Marie, Cornwall, Chatham-Kent,"
        " Kawartha Lakes, Haldimand County, Oxford County, Dufferin County,"
        " Timmins, Stratford, Owen Sound, Orangeville, St. Thomas,"
        " Perth County, Middlesex County, Elgin County, District of Muskoka,"
        " Cobourg, Port Hope)"
    ),
    "ontario_transit": "Provincial Transit (Metrolinx)",
    "ontario_federal": "Federal (CanadaBuys Ontario)",
}

DIGEST_ORDER = list(taxonomy.BUCKETS) + [taxonomy.OTHER]


def load_portals(path: Path = PORTALS_FILE) -> list[dict]:
    data = json.loads(Path(path).read_text())
    portals = data.get("portals", []) if isinstance(data, dict) else data
    return [p for p in portals if p.get("enabled", True)]


def _worker_count(value: str) -> int:
    try:
        number = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError("workers must be an integer from 1 to 8")
    if not 1 <= number <= 8:
        raise argparse.ArgumentTypeError("workers must be between 1 and 8")
    return number


def cmd_fetch(args: argparse.Namespace) -> int:
    portals = load_portals(Path(args.portals))
    workers = args.workers
    db_path = Path(args.db)
    counts = {
        "portals": 0, "fetched": 0, "new": 0, "changed": 0,
        "trade": 0, "filtered_trade": 0, "errors": 0,
    }
    per_portal: list[dict] = []
    thread_state = threading.local()
    clients = []
    clients_lock = threading.Lock()

    def thread_client():
        client = getattr(thread_state, "client", None)
        if client is None:
            client = adapters.build_client()
            thread_state.client = client
            with clients_lock:
                clients.append(client)
        return client

    def fetch_one(portal):
        try:
            bids, errors = adapters.fetch_portal(
                portal, client=thread_client(), delay=args.delay, limit=args.limit
            )
            return portal, bids, errors
        except Exception as exc:
            return portal, [], [
                f"{portal['name']}: fetch failed: {type(exc).__name__}: {exc}"
            ]

    with Store(db_path) as store:
        run_id = store.start_run()
        try:
            with ThreadPoolExecutor(max_workers=workers) as executor:
                futures = [
                    executor.submit(fetch_one, portal) for portal in portals
                ]
                for future in as_completed(futures):
                    portal, bids, errors = future.result()
                    new = changed = trade = filtered = 0
                    for bid in bids:
                        result = taxonomy.classify(
                            bid.title,
                            bid.description,
                            bid.categories,
                            bid.classification,
                        )
                        bid.trade_bucket = result.bucket
                        bid.matched = result.matched
                        outcome = store.upsert(bid)
                        new += int(outcome.created)
                        changed += int(outcome.changed)
                        if result.trade:
                            trade += 1
                        else:
                            filtered += 1
                    store.commit()
                    counts["portals"] += 1
                    counts["fetched"] += len(bids)
                    counts["new"] += new
                    counts["changed"] += changed
                    counts["trade"] += trade
                    counts["filtered_trade"] += filtered
                    counts["errors"] += len(errors)
                    per_portal.append(
                        {
                            "portal": portal["name"],
                            "fetched": len(bids),
                            "new": new,
                            "changed": changed,
                            "filtered_trade": filtered,
                            "errors": len(errors),
                        }
                    )
                    for message in errors:
                        print(f"warn: {message}", file=sys.stderr)
                    print(
                        f"{portal['name']:<14} fetched={len(bids):<3} "
                        f"new={new:<3} changed={changed:<3} "
                        f"filtered_trade={filtered:<3} errors={len(errors)}"
                    )
        finally:
            for client in clients:
                try:
                    client.close()
                except Exception:
                    pass
        store.finish_run(run_id, counts)

    print(
        "totals: "
        f"portals={counts['portals']} fetched={counts['fetched']} "
        f"new={counts['new']} changed={counts['changed']} "
        f"trade={counts['trade']} filtered_trade={counts['filtered_trade']} "
        f"errors={counts['errors']}"
    )
    if args.json:
        print(json.dumps({"totals": counts, "portals": per_portal}, indent=2))
    return 0


def _human_closing(value: str | None) -> str:
    if not value:
        return "unknown"
    try:
        moment = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=timezone.utc
        )
    except ValueError:
        return value
    eastern = moment.astimezone(adapters.TORONTO)
    return eastern.strftime("%a %b %d, %Y %I:%M %p").replace(" 0", " ") + " ET"


def _days_left(value: str | None, now: datetime) -> str:
    if not value:
        return ""
    try:
        moment = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=timezone.utc
        )
    except ValueError:
        return ""
    delta = moment - now
    days = delta.days
    if days <= 0:
        hours = max(int(delta.total_seconds() // 3600), 0)
        return "closes today" if hours else "closing now"
    return f"closes in {days} day" + ("" if days == 1 else "s")


def build_digest(rows, days: int, region: str, trade: str, now: datetime) -> str:
    start = now.astimezone(adapters.TORONTO).strftime("%Y-%m-%d")
    end = (now + timedelta(days=days)).astimezone(adapters.TORONTO).strftime(
        "%Y-%m-%d"
    )
    trade_label = (
        "all trades" if trade == "all" else taxonomy.bucket_label(trade)
    )
    lines = [
        "# Ontario Construction Bid Radar",
        "",
        f"Window: {start} to {end} ({days} days)",
        f"Region: {REGION_LABELS.get(region, region)}",
        f"Trades: {trade_label}",
        f"Open trade bids in window: {len(rows)}",
        "",
    ]
    if not rows:
        lines.append("No open trade bids match this window.")
        return "\n".join(lines) + "\n"

    grouped: dict[str, list] = {}
    for row in rows:
        grouped.setdefault(row["trade_bucket"], []).append(row)

    order = [trade] if trade != "all" else DIGEST_ORDER
    for bucket in order:
        items = grouped.get(bucket)
        if not items:
            continue
        label = taxonomy.bucket_label(bucket)
        lines.append(f"## {label} ({len(items)})")
        lines.append("")
        for row in items:
            number = row["bid_number"] or row["bid_id"][:8]
            lines.append(f"### {row['portal']}: {number}, {row['title']}")
            lines.append(
                f"- Closing: {_human_closing(row['closing_at'])} "
                f"({_days_left(row['closing_at'], now)})"
            )
            meta = [f"Status: {row['status']}"]
            if row["bid_type"]:
                meta.append(f"Type: {row['bid_type']}")
            if row["classification"]:
                meta.append(f"Class: {row['classification']}")
            lines.append("- " + " | ".join(meta))
            lines.append(f"- Link: {row['url']}")
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def cmd_digest(args: argparse.Namespace) -> int:
    now = datetime.now(timezone.utc)
    with Store(Path(args.db)) as store:
        rows = store.bids_in_window(
            days=args.days, region=args.region, bucket=args.trade, now=now
        )
    text = build_digest(rows, args.days, args.region, args.trade, now)
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text)
        print(f"wrote {out} ({len(rows)} bids)")
    else:
        print(text, end="")
    return 0


def cmd_reclassify(args: argparse.Namespace) -> int:
    """Re-run the current taxonomy over every stored row. No network access."""
    db_path = Path(args.db)
    with Store(db_path) as store:
        rows = store.conn.execute(
            "SELECT portal, bid_id, title, description, categories,"
            " classification, trade_bucket FROM bids"
        ).fetchall()
        changed = 0
        for row in rows:
            result = taxonomy.classify(
                row["title"],
                row["description"],
                row["categories"],
                row["classification"],
            )
            if result.bucket == row["trade_bucket"]:
                continue
            store.conn.execute(
                "UPDATE bids SET trade_bucket = ? WHERE portal = ? AND bid_id = ?",
                (result.bucket, row["portal"], row["bid_id"]),
            )
            changed += 1
        store.commit()
    print(f"reclassified: {changed} of {len(rows)} rows changed bucket")
    return 0


def cmd_export_open_bids(args: argparse.Namespace) -> int:
    import export_open_bids

    if args.lag_days < 0:
        raise SystemExit("--lag-days must be zero or positive")
    if args.max_days < 0:
        raise SystemExit("--max-days must be zero or positive")
    now = export_open_bids.parse_now(args.now)
    result = export_open_bids.export_open_bids(
        Path(args.db),
        Path(args.out),
        portals_path=Path(args.portals),
        now=now,
        lag_days=args.lag_days,
        max_days=args.max_days,
    )
    if not args.quiet:
        export_open_bids.print_summary(result, args.lag_days, args.max_days)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="radar.py",
        description="Public tender watcher for Ontario municipal bids.",
    )
    parser.add_argument("--db", default=str(DB_FILE), help="SQLite file path")
    parser.add_argument(
        "--portals", default=str(PORTALS_FILE), help="portal config path"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    fetch = sub.add_parser("fetch", help="fetch all enabled portals and store bids")
    fetch.add_argument(
        "--delay", type=float, default=0.35, help="seconds between page requests"
    )
    fetch.add_argument(
        "--workers",
        type=_worker_count,
        default=4,
        help="parallel portal workers, from 1 to 8 (default 4)",
    )
    fetch.add_argument(
        "--limit", type=int, default=None, help="max bid pages per portal"
    )
    fetch.add_argument("--json", action="store_true", help="also print JSON summary")
    fetch.set_defaults(func=cmd_fetch)

    digest = sub.add_parser("digest", help="render a Markdown digest")
    digest.add_argument("--days", type=int, default=14, help="closing window in days")
    digest.add_argument(
        "--region",
        default="all",
        choices=list(REGION_LABELS),
        help="region filter",
    )
    digest.add_argument(
        "--trade",
        default="all",
        choices=["all", *taxonomy.BUCKETS, taxonomy.OTHER],
        help="trade bucket filter",
    )
    digest.add_argument("--out", default=None, help="write Markdown to this file")
    digest.set_defaults(func=cmd_digest)

    reclassify = sub.add_parser(
        "reclassify",
        help="re-run the current taxonomy over every stored bid and update buckets",
    )
    reclassify.set_defaults(func=cmd_reclassify)

    export = sub.add_parser(
        "export-open-bids",
        help="write sanitized open tender JSON for the public site",
    )
    export.add_argument(
        "--db",
        default=argparse.SUPPRESS,
        help="SQLite file path, overrides the top level option",
    )
    export.add_argument(
        "--portals",
        default=argparse.SUPPRESS,
        help="portal config path, overrides the top level option",
    )
    export.add_argument(
        "--out",
        default=str(BASE_DIR / "data" / "open-bids.json"),
        help="output JSON file path",
    )
    export.add_argument(
        "--lag-days",
        type=int,
        default=0,
        help="minimum days since first_seen before a tender is public (default 0)",
    )
    export.add_argument(
        "--max-days",
        type=int,
        default=90,
        help="include tenders closing within this many days (default 90)",
    )
    export.add_argument("--now", default=None, help="ISO timestamp override for tests")
    export.add_argument("--quiet", action="store_true", help="suppress the summary")
    export.set_defaults(func=cmd_export_open_bids)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
