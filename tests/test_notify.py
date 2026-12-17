"""Alert tests: only new or changed open trade bids reach ntfy."""

from datetime import datetime, timezone
from pathlib import Path

import pytest

import notify
import taxonomy
from adapters import Bid
from store import Store

NOW = datetime(2026, 12, 13, 15, tzinfo=timezone.utc)


class _FixedDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        if tz is None:
            return NOW.replace(tzinfo=None)
        return NOW.astimezone(tz)


@pytest.fixture(autouse=True)
def fixed_notify_clock(monkeypatch):
    monkeypatch.setattr(notify, "datetime", _FixedDatetime)


def _bid(**overrides) -> Bid:
    data = dict(
        portal="Oakville",
        region="halton",
        bid_id="aaa",
        bid_number="RFQ-35-2026",
        title="Asphalt Resurfacing Program",
        status="Open",
        closing_at="2026-12-20T19:00:00Z",
        closing_text="Sun Dec 20, 2026 2:00:00 PM (EST)",
        url="https://example.test/Detail/aaa",
        trade_bucket="paving_sitework",
    )
    data.update(overrides)
    return Bid(**data)


def seed(path: Path) -> None:
    with Store(path) as store:
        store.upsert(
            _bid(), now="2026-12-13T00:00:00Z"
        )  # open trade, one week out
        store.upsert(
            _bid(
                bid_id="book",
                bid_number="LIB-1",
                title="Bookmobile Supply",
                trade_bucket=taxonomy.OTHER,
            ),
            now="2026-12-13T00:00:00Z",
        )
        store.upsert(
            _bid(
                bid_id="old",
                bid_number="OLD-1",
                title="Old Boiler Replacement",
                status="Closed",
                closing_at="2026-12-01T19:00:00Z",
            ),
            now="2026-12-13T00:00:00Z",
        )
        store.commit()


def test_render_is_none_without_items():
    assert notify.render([], NOW) is None


def test_only_open_trade_bids_alert(tmp_path):
    db = tmp_path / "bids.db"
    seed(db)
    with Store(db) as store:
        items = notify.collect(store, "2026-12-01T00:00:00Z", NOW)
    assert [item.bid_id for item in items] == ["aaa"]
    title, body = notify.render(items, NOW)
    assert title == "Bid Radar: 1 new"
    assert "[NEW] Oakville RFQ-35-2026: Asphalt Resurfacing Program" in body
    assert "Bookmobile" not in body
    assert "Old Boiler" not in body


def test_closing_change_is_marked_moved(tmp_path):
    db = tmp_path / "bids.db"
    with Store(db) as store:
        store.upsert(_bid(), now="2026-12-13T00:00:00Z")
        store.upsert(
            _bid(closing_at="2026-12-22T19:00:00Z"),
            now="2026-12-13T02:00:00Z",
        )
        store.commit()
        items = notify.collect(store, "2026-12-13T01:00:00Z", NOW)
    assert len(items) == 1
    assert items[0].kind == "closing_changed"
    title, body = notify.render(items, NOW)
    assert title == "Bid Radar: 1 closing changed"
    assert "[MOVED]" in body


def test_new_wins_over_a_later_closing_change(tmp_path):
    db = tmp_path / "bids.db"
    with Store(db) as store:
        store.upsert(_bid(), now="2026-12-13T00:00:00Z")
        store.upsert(
            _bid(closing_at="2026-12-22T19:00:00Z"),
            now="2026-12-13T02:00:00Z",
        )
        store.commit()
        items = notify.collect(store, "2026-12-12T00:00:00Z", NOW)
    assert len(items) == 1
    assert items[0].kind == "new"


def test_dry_run_prints_payload_and_writes_no_watermark(tmp_path, capsys, monkeypatch):
    db = tmp_path / "bids.db"
    seed(db)
    monkeypatch.setenv("BID_RADAR_NTFY_URL", "https://ntfy.invalid/topic")
    code = notify.main(["--db", str(db), "--dry-run"])
    out = capsys.readouterr().out
    assert code == 0
    assert "Bid Radar: 1 new" in out
    assert "Asphalt Resurfacing Program" in out
    assert "(dry run: payload printed, nothing sent)" in out
    assert not notify.state_path(db).exists()


def test_no_changes_is_silent_and_advances_watermark(tmp_path, capsys):
    db = tmp_path / "bids.db"
    with Store(db) as store:
        store.commit()
    code = notify.main(["--db", str(db)])
    out = capsys.readouterr().out
    assert code == 0
    assert "no new or changed trade bids" in out
    assert notify.state_path(db).exists()


def test_successful_send_advances_watermark(tmp_path, capsys, monkeypatch):
    db = tmp_path / "bids.db"
    seed(db)
    monkeypatch.setenv("BID_RADAR_NTFY_URL", "https://ntfy.invalid/topic")
    sent = {}

    def fake_send(title, body, endpoint, timeout=10.0):
        sent.update(title=title, endpoint=endpoint)
        return True

    monkeypatch.setattr(notify, "send_alert", fake_send)
    assert notify.main(["--db", str(db)]) == 0
    assert sent["title"] == "Bid Radar: 1 new"
    assert notify.state_path(db).exists()
    capsys.readouterr()
    assert notify.main(["--db", str(db)]) == 0
    assert "no new or changed trade bids" in capsys.readouterr().out


def test_failed_send_keeps_the_watermark(tmp_path, monkeypatch):
    db = tmp_path / "bids.db"
    seed(db)
    monkeypatch.setenv("BID_RADAR_NTFY_URL", "https://ntfy.invalid/topic")
    monkeypatch.setattr(notify, "send_alert", lambda *a, **k: False)
    assert notify.main(["--db", str(db)]) == 1
    assert not notify.state_path(db).exists()


def test_no_endpoint_configured_is_silent(tmp_path, capsys, monkeypatch):
    db = tmp_path / "bids.db"
    seed(db)
    for name in ("BID_RADAR_NTFY_URL", "BID_RADAR_NTFY_TOPIC", "BID_RADAR_NTFY_CONFIG"):
        monkeypatch.delenv(name, raising=False)
    assert notify.main(["--db", str(db)]) == 0
    err = capsys.readouterr().err
    assert "no endpoint configured" in err


def test_endpoint_precedence_and_config_file(tmp_path, monkeypatch):
    monkeypatch.delenv("BID_RADAR_NTFY_URL", raising=False)
    monkeypatch.delenv("BID_RADAR_NTFY_TOPIC", raising=False)
    monkeypatch.setenv("BID_RADAR_NTFY_URL", "https://ntfy.example/full")
    assert notify.resolve_endpoint() == "https://ntfy.example/full"

    monkeypatch.delenv("BID_RADAR_NTFY_URL")
    monkeypatch.setenv("BID_RADAR_NTFY_TOPIC", "watcher")
    monkeypatch.setenv("BID_RADAR_NTFY_BASE", "https://ntfy.example")
    assert notify.resolve_endpoint() == "https://ntfy.example/watcher"

    monkeypatch.delenv("BID_RADAR_NTFY_TOPIC")
    config = tmp_path / "notify.json"
    config.write_text('{"ntfy_topic": "from-config"}')
    monkeypatch.setenv("BID_RADAR_NTFY_CONFIG", str(config))
    assert notify.resolve_endpoint() == "https://ntfy.example/from-config"


def test_watermark_file_is_scoped_to_the_database(tmp_path):
    db = tmp_path / "nested" / "bids.db"
    assert notify.state_path(db) == tmp_path / "nested" / "notify_state.json"
    notify.save_watermark(notify.state_path(db), NOW)
    assert notify.load_watermark(notify.state_path(db)) == "2026-12-13T15:00:00Z"
