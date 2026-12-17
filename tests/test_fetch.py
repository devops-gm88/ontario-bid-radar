"""Concurrent fetch tests: worker bounds, client ownership, failure isolation."""

import json
import threading

import radar
from adapters import Bid
from store import Store


class FakeClient:
    def __init__(self, client_id):
        self.client_id = client_id
        self.closed = False

    def close(self):
        self.closed = True


def write_portals(path, count):
    regions = ["halton", "peel", "hamilton", "york"]
    portals = [
        {
            "name": f"Portal {index}",
            "region": regions[index % len(regions)],
            "url": f"https://portal{index}.bidsandtenders.ca",
            "adapter": "bidsandtenders_sitemap",
            "enabled": True,
        }
        for index in range(count)
    ]
    path.write_text(json.dumps({"portals": portals}))
    return portals


def make_bid(portal):
    return Bid(
        portal=portal["name"],
        region=portal["region"],
        bid_id=f"bid-{portal['name']}",
        bid_number="RFP-1",
        title="Sidewalk Restoration",
        status="Open",
        closing_at="2026-12-20T19:00:00Z",
        closing_text="Sun Dec 20, 2026 2:00:00 PM (EST)",
        url=f"{portal['url']}/Module/Tenders/en/Tender/Detail/bid",
    )


def prepare(tmp_path, monkeypatch, workers, count=8, failing=()):
    portals_path = tmp_path / "portals.json"
    portals = write_portals(portals_path, count)
    db = tmp_path / f"bids-{workers}.db"
    built = []
    calls = []
    per_thread = {}
    lock = threading.Lock()

    def build_client():
        with lock:
            client = FakeClient(len(built) + 1)
            built.append(client)
        return client

    def fake_fetch(portal, client=None, delay=0.35, limit=None):
        if portal["name"] in failing:
            raise TimeoutError("simulated timeout")
        with lock:
            calls.append((portal["name"], delay, limit))
            per_thread.setdefault(threading.get_ident(), set()).add(
                client.client_id
            )
        return [make_bid(portal)], []

    monkeypatch.setattr(radar.adapters, "fetch_portal", fake_fetch)
    monkeypatch.setattr(radar.adapters, "build_client", build_client)
    return portals, portals_path, db, built, calls, per_thread


def check_worker_mode(tmp_path, monkeypatch, workers):
    portals, portals_path, db, built, calls, per_thread = prepare(
        tmp_path, monkeypatch, workers
    )
    code = radar.main(
        [
            "--db", str(db),
            "--portals", str(portals_path),
            "fetch",
            "--workers", str(workers),
            "--delay", "0.05",
            "--limit", "7",
        ]
    )
    assert code == 0
    assert len(calls) == len(portals)
    assert {name for name, _, _ in calls} == {p["name"] for p in portals}
    assert all(delay == 0.05 for _, delay, _ in calls)
    assert all(limit == 7 for _, _, limit in calls)
    assert len(built) <= workers
    assert built
    assert all(client.closed for client in built)
    assert all(len(client_ids) == 1 for client_ids in per_thread.values())
    with Store(db) as store:
        assert sum(store.counts().values()) == len(portals)
        run = store.conn.execute("SELECT * FROM runs").fetchone()
        assert run["portals"] == len(portals)
        assert run["fetched"] == len(portals)
        assert run["errors"] == 0


def test_fetch_with_one_worker(tmp_path, monkeypatch):
    check_worker_mode(tmp_path, monkeypatch, 1)


def test_fetch_with_four_workers(tmp_path, monkeypatch):
    check_worker_mode(tmp_path, monkeypatch, 4)


def test_fetch_isolates_portal_failure(tmp_path, monkeypatch, capsys):
    portals, portals_path, db, built, calls, _ = prepare(
        tmp_path, monkeypatch, 2, count=4, failing=("Portal 1",)
    )
    code = radar.main(
        [
            "--db", str(db),
            "--portals", str(portals_path),
            "fetch",
            "--workers", "2",
        ]
    )
    captured = capsys.readouterr()
    assert code == 0
    assert "warn: Portal 1: fetch failed: TimeoutError" in captured.err
    assert len(calls) == 3
    assert all(client.closed for client in built)
    with Store(db) as store:
        assert sum(store.counts().values()) == 3
        run = store.conn.execute("SELECT * FROM runs").fetchone()
        assert run["portals"] == 4
        assert run["errors"] == 1
