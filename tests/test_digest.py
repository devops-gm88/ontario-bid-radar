"""Digest rendering tests: grouping, filters and Markdown shape."""

import json
from datetime import datetime, timezone

import pytest

import radar
from adapters import Bid
from store import Store

NOW = datetime(2026, 12, 13, 15, tzinfo=timezone.utc)


def seed(path):
    rows = [
        Bid(
            portal="Oakville",
            region="halton",
            bid_id="aaa",
            bid_number="RFQ-35-2026",
            title="Supply of De-Icing Material",
            status="Open",
            closing_at="2026-12-16T19:00:59Z",
            closing_text="Wed Dec 16, 2026 2:00:59 PM (EST)",
            url="https://oakville.bidsandtenders.ca/Module/Tenders/en/Tender/Detail/aaa",
            trade_bucket="landscaping_snow",
            bid_type="Request for Quotations",
            classification="Goods",
        ),
        Bid(
            portal="Brampton",
            region="peel",
            bid_id="bbb",
            bid_number="RFP2026-400",
            title="Roof Membrane Replacement",
            status="Open",
            closing_at="2026-12-20T19:00:00Z",
            closing_text="Sun Dec 20, 2026 2:00:00 PM (EST)",
            url="https://brampton.bidsandtenders.ca/Module/Tenders/en/Tender/Detail/bbb",
            trade_bucket="roofing_envelope",
        ),
        Bid(
            portal="Hamilton",
            region="hamilton",
            bid_id="ccc",
            bid_number="C11-61-26",
            title="Bookmobile Supply",
            status="Open",
            closing_at="2026-12-18T20:00:59Z",
            closing_text="Fri Dec 18, 2026 3:00:59 PM (EST)",
            url="https://hamilton.bidsandtenders.ca/Module/Tenders/en/Tender/Detail/ccc",
            trade_bucket=radar.taxonomy.OTHER,
        ),
    ]
    with Store(path) as store:
        for row in rows:
            store.upsert(row, now="2026-12-13T00:00:00Z")
        store.commit()


def test_digest_groups_by_trade_and_skips_non_trade(tmp_path):
    db = tmp_path / "bids.db"
    seed(db)
    with Store(db) as store:
        rows = store.bids_in_window(days=14, now=NOW)
    text = radar.build_digest(rows, 14, "all", "all", NOW)
    assert text.startswith("# Ontario Construction Bid Radar")
    assert "## Landscaping and Snow (1)" in text
    assert "## Roofing and Envelope (1)" in text
    assert "Bookmobile" not in text
    assert "RFQ-35-2026" in text
    assert "https://oakville.bidsandtenders.ca/Module/Tenders/en/Tender/Detail/aaa" in text
    assert "closes in 3 days" in text
    assert "Open trade bids in window: 2" in text


def test_digest_region_filter(tmp_path):
    db = tmp_path / "bids.db"
    seed(db)
    with Store(db) as store:
        rows = store.bids_in_window(days=14, region="peel", now=NOW)
    text = radar.build_digest(rows, 14, "peel", "all", NOW)
    assert "RFQ-35-2026" not in text
    assert "RFP2026-400" in text
    assert "Peel (Mississauga, Brampton, Peel Region, Caledon)" in text


def test_region_labels_cover_all_twelve_regions_and_all():
    regions = {
        "all", "toronto", "halton", "peel", "hamilton", "york", "durham",
        "waterloo_wellington", "niagara", "simcoe", "other_ontario",
        "ontario_transit", "ontario_federal",
    }
    assert set(radar.REGION_LABELS) == regions
    assert radar.REGION_LABELS["toronto"] == "Toronto"
    assert radar.REGION_LABELS["ontario_transit"] == (
        "Provincial Transit (Metrolinx)"
    )
    parser = radar.build_parser()
    digest = next(
        action for action in parser._actions
        if getattr(action, "dest", None) == "command"
    )
    digest_parser = digest.choices["digest"]
    region_action = next(
        action for action in digest_parser._actions
        if action.dest == "region"
    )
    assert region_action.choices == list(radar.REGION_LABELS)


def test_digest_cli_accepts_every_region(tmp_path, capsys):
    db = tmp_path / "bids.db"
    for region, label in radar.REGION_LABELS.items():
        assert radar.main(
            ["--db", str(db), "digest", "--region", region]
        ) == 0
        assert f"Region: {label}" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        radar.main(["--db", str(db), "digest", "--region", "unknown"])


def test_fetch_workers_cli_bounds():
    parser = radar.build_parser()
    assert parser.parse_args(["fetch"]).workers == 4
    assert parser.parse_args(["fetch", "--workers", "1"]).workers == 1
    assert parser.parse_args(["fetch", "--workers", "8"]).workers == 8
    for value in ("0", "9"):
        with pytest.raises(SystemExit):
            parser.parse_args(["fetch", "--workers", value])


def test_digest_trade_filter_and_empty_state(tmp_path):
    db = tmp_path / "bids.db"
    seed(db)
    with Store(db) as store:
        rows = store.bids_in_window(days=14, bucket="paving_sitework", now=NOW)
    text = radar.build_digest(rows, 14, "all", "paving_sitework", NOW)
    assert "No open trade bids match this window." in text
    assert "Paving and Sitework" in text


def test_digest_window_excludes_far_closings(tmp_path):
    db = tmp_path / "bids.db"
    seed(db)
    with Store(db) as store:
        rows = store.bids_in_window(days=1, now=NOW)
    assert rows == []


class _FixedDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        if tz is None:
            return NOW.replace(tzinfo=None)
        return NOW.astimezone(tz)


def test_digest_cli_writes_file(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(radar, "datetime", _FixedDatetime)
    db = tmp_path / "bids.db"
    seed(db)
    out = tmp_path / "digest.md"
    code = radar.main(
        ["--db", str(db), "digest", "--days", "14", "--out", str(out)]
    )
    assert code == 0
    saved = capsys.readouterr().out
    assert "wrote" in saved
    body = out.read_text()
    assert "## Landscaping and Snow (1)" in body
    assert body.endswith("\n")


def test_fetch_is_idempotent(tmp_path, monkeypatch, capsys):
    db = tmp_path / "bids.db"

    def fake_fetch(portal, client=None, delay=0.35, limit=None):
        bid = Bid(
            portal=portal["name"],
            region=portal["region"],
            bid_id="abc",
            bid_number="RFP-1",
            title="Sidewalk Restoration",
            status="Open",
            closing_at="2026-12-20T19:00:00Z",
            closing_text="Sun Dec 20, 2026 2:00:00 PM (EST)",
            url=f"{portal['url']}/Module/Tenders/en/Tender/Detail/abc",
        )
        return [bid], []

    monkeypatch.setattr(radar.adapters, "fetch_portal", fake_fetch)
    monkeypatch.setattr(radar.adapters, "build_client", lambda: _NullClient())
    portals = tmp_path / "portals.json"
    portals.write_text(
        json.dumps(
            {
                "portals": [
                    {"name": "Oakville", "region": "halton",
                     "url": "https://oakville.bidsandtenders.ca", "enabled": True},
                    {"name": "Brampton", "region": "peel",
                     "url": "https://brampton.bidsandtenders.ca", "enabled": True},
                    {"name": "Offline", "region": "peel",
                     "url": "https://offline.test", "enabled": False},
                ]
            }
        )
    )
    args = ["--db", str(db), "--portals", str(portals), "fetch"]
    assert radar.main(args) == 0
    first = capsys.readouterr().out
    assert "new=2" in first
    assert "Offline" not in first

    assert radar.main(args) == 0
    second = capsys.readouterr().out
    assert "new=0" in second
    assert "fetched=2" in second

    with Store(db) as store:
        assert sum(store.counts().values()) == 2


class _NullClient:
    def close(self):
        return None
