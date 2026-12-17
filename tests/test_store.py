"""Storage tests: duplicate suppression, closing date change, status change."""

from datetime import datetime, timedelta, timezone

import pytest

from adapters import Bid
from store import Store


def make_bid(**overrides) -> Bid:
    data = dict(
        portal="Oakville",
        region="halton",
        bid_id="6d028360-1fdd-4d44-935d-227ac230ae1c",
        bid_number="RFP-19-2026",
        title="Enterprise Storage Refresh",
        status="Open",
        closing_at="2027-01-07T19:00:59Z",
        closing_text="Thu Jan 7, 2027 2:00:59 PM (EST)",
        url=(
            "https://oakville.bidsandtenders.ca/Module/Tenders/en/Tender/Detail/"
            "6d028360-1fdd-4d44-935d-227ac230ae1c"
        ),
        trade_bucket="other_non_trade",
        classification="Goods",
        bid_type="Request for Proposals",
    )
    data.update(overrides)
    return Bid(**data)


@pytest.fixture()
def store(tmp_path):
    with Store(tmp_path / "bids.db") as instance:
        yield instance


def test_first_insert_is_new(store):
    result = store.upsert(make_bid(), now="2026-12-13T00:00:00Z")
    assert result.created is True
    assert result.changed is False
    assert store.counts() == {"other_non_trade": 1}
    changes = store.changes_since("2000-01-01T00:00:00Z")
    assert [c["change_type"] for c in changes] == ["NEW"]


def test_duplicate_suppression(store):
    store.upsert(make_bid(), now="2026-12-13T00:00:00Z")
    second = store.upsert(make_bid(), now="2026-12-13T01:00:00Z")
    assert second.created is False
    assert second.changed is False
    totals = store.counts()
    assert sum(totals.values()) == 1
    changes = store.changes_since("2000-01-01T00:00:00Z")
    assert len(changes) == 1


def test_same_bid_number_on_two_portals_is_two_rows(store):
    store.upsert(make_bid(), now="2026-12-13T00:00:00Z")
    store.upsert(make_bid(portal="Burlington"), now="2026-12-13T00:00:00Z")
    assert sum(store.counts().values()) == 2


def test_closing_date_change_is_detected(store):
    store.upsert(make_bid(), now="2026-12-13T00:00:00Z")
    moved = store.upsert(
        make_bid(
            closing_at="2027-02-01T19:00:00Z",
            closing_text="Mon Feb 1, 2027 2:00:00 PM (EST)",
        ),
        now="2026-12-14T00:00:00Z",
    )
    assert moved.created is False
    assert moved.closing_changed is True
    changes = store.changes_since("2026-12-13T00:00:00Z")
    closing = [c for c in changes if c["change_type"] == "CLOSING_CHANGED"]
    assert len(closing) == 1
    assert closing[0]["old_value"] == "2027-01-07T19:00:59Z"
    assert closing[0]["new_value"] == "2027-02-01T19:00:00Z"


def test_status_change_is_detected(store):
    store.upsert(make_bid(), now="2026-12-13T00:00:00Z")
    closed = store.upsert(make_bid(status="Closed"), now="2026-12-15T00:00:00Z")
    assert closed.status_changed is True
    assert closed.closing_changed is False
    changes = store.changes_since("2026-12-14T00:00:00Z")
    assert [c["change_type"] for c in changes] == ["STATUS_CHANGED"]
    assert changes[0]["old_value"] == "Open"


def test_window_query_filters_by_days_and_region(store):
    now = datetime(2026, 12, 13, tzinfo=timezone.utc)
    store.upsert(make_bid(), now="2026-12-13T00:00:00Z")
    store.upsert(
        make_bid(
            bid_id="far-away",
            bid_number="RFP-99-2026",
            closing_at="2027-06-01T19:00:00Z",
            trade_bucket="paving_sitework",
        ),
        now="2026-12-13T00:00:00Z",
    )
    store.upsert(
        make_bid(
            portal="Brampton",
            region="peel",
            bid_id="peel-1",
            bid_number="RFP2026-351",
            closing_at="2026-12-16T19:00:00Z",
            trade_bucket="mechanical_hvac",
        ),
        now="2026-12-13T00:00:00Z",
    )
    window = store.bids_in_window(days=14, region="all", bucket="all", now=now)
    assert [row["bid_number"] for row in window] == ["RFP2026-351"]
    assert store.bids_in_window(days=30, region="peel", bucket="all", now=now)
    assert len(store.bids_in_window(days=14, region="all", bucket="mechanical_hvac", now=now)) == 1
    assert store.bids_in_window(days=14, region="all", bucket="paving_sitework", now=now) == []


def test_region_closing_index_exists(store):
    names = {
        row["name"]
        for row in store.conn.execute("PRAGMA index_list(bids)").fetchall()
    }
    assert "idx_bids_region_closing" in names


def test_open_bids_baseline_filters_past_and_window(store):
    now = datetime(2026, 12, 13, tzinfo=timezone.utc)

    def stamp(days: int) -> str:
        moment = now + timedelta(days=days)
        return moment.strftime("%Y-%m-%dT%H:%M:%SZ")

    rows = [
        ("past", stamp(-1), "Open", "paving_sitework", "halton"),
        ("too-soon", stamp(1), "Open", "paving_sitework", "halton"),
        ("in-window", stamp(10), "Open", "paving_sitework", "halton"),
        ("too-far", stamp(90), "Open", "paving_sitework", "halton"),
        ("closed", stamp(10), "Closed", "paving_sitework", "halton"),
        ("non-trade", stamp(10), "Open", "other_non_trade", "halton"),
        ("other-region", stamp(10), "Open", "paving_sitework", "peel"),
    ]
    for bid_id, closing_at, status, bucket, region in rows:
        store.upsert(
            make_bid(
                bid_id=bid_id,
                bid_number=bid_id.upper(),
                closing_at=closing_at,
                status=status,
                trade_bucket=bucket,
                region=region,
            ),
            now="2026-12-13T00:00:00Z",
        )
    baseline = store.open_bids_baseline(now=now)
    assert [row["bid_id"] for row in baseline] == ["in-window", "other-region"]
    assert [row["bid_id"] for row in store.open_bids_baseline(
        min_days=0, max_days=3, now=now
    )] == ["too-soon"]
    assert [row["bid_id"] for row in store.open_bids_baseline(
        region="peel", now=now
    )] == ["other-region"]
    assert [row["bid_id"] for row in store.open_bids_baseline(
        bucket="other_non_trade", now=now
    )] == ["non-trade"]


def test_runs_table_records_totals(store):
    run_id = store.start_run(now="2026-12-13T00:00:00Z")
    store.finish_run(
        run_id,
        {"portals": 6, "fetched": 74, "new": 74, "changed": 0, "trade": 20,
         "filtered_trade": 54, "errors": 0},
        now="2026-12-13T00:05:00Z",
    )
    row = store.conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
    assert row["fetched"] == 74
    assert row["filtered_trade"] == 54
    assert row["finished_at"] == "2026-12-13T00:05:00Z"
