"""Tests for the public sanitized open bids export."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

import export_open_bids as openbids
import radar

NOW = datetime(2026, 12, 17, 12, 0, tzinfo=timezone.utc)
SAFE_URL = "https://oakville.bidsandtenders.ca/Module/Tenders/en/Tender/Detail/abc"
FEDERAL_URL = "https://canadabuys.canada.ca/en/tender-opportunities/tender-notice/abc"
METROLINX_URL = "https://www.metrolinx.merx.com/public/solicitations/12345/abstract"
TENDER_FIELDS = (
    "id",
    "title",
    "bid_number",
    "bid_type",
    "city",
    "city_slug",
    "region_key",
    "region",
    "trade_bucket",
    "trade_label",
    "posted_date",
    "closing_at",
    "closing_date",
    "source_url",
    "summary",
)


def stamp(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def bid(**overrides) -> dict:
    row = {
        "bid_id": "bid-1",
        "title": "Sidewalk rehabilitation",
        "bid_number": "RFT-2026-001",
        "first_seen": stamp(NOW - timedelta(days=5)),
        "closing_at": stamp(NOW + timedelta(days=10)),
        "url": SAFE_URL,
        "portal": "Oakville",
        "status": "Open",
        "region": "halton",
        "bucket": "paving_sitework",
        "bid_type": "Request for Tenders",
        "description": "Supply and install sidewalk panels on municipal property.",
    }
    row.update(overrides)
    return row


def make_db(tmp_path, rows) -> object:
    tmp_path.mkdir(parents=True, exist_ok=True)
    db_path = tmp_path / "bids.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        """
        CREATE TABLE bids (
            portal TEXT NOT NULL,
            bid_id TEXT NOT NULL,
            bid_number TEXT NOT NULL DEFAULT '',
            title TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT '',
            closing_at TEXT,
            closing_text TEXT NOT NULL DEFAULT '',
            region TEXT NOT NULL DEFAULT '',
            url TEXT NOT NULL DEFAULT '',
            trade_bucket TEXT NOT NULL DEFAULT '',
            classification TEXT NOT NULL DEFAULT '',
            bid_type TEXT NOT NULL DEFAULT '',
            description TEXT NOT NULL DEFAULT '',
            categories TEXT NOT NULL DEFAULT '',
            first_seen TEXT NOT NULL,
            last_seen TEXT NOT NULL,
            PRIMARY KEY (portal, bid_id)
        )
        """
    )
    for row in rows:
        conn.execute(
            "INSERT INTO bids (portal, bid_id, bid_number, title, status,"
            " closing_at, region, url, trade_bucket, bid_type, description,"
            " first_seen, last_seen) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                row["portal"],
                row["bid_id"],
                row["bid_number"],
                row["title"],
                row["status"],
                row["closing_at"],
                row["region"],
                row["url"],
                row["bucket"],
                row["bid_type"],
                row["description"],
                row["first_seen"],
                row["first_seen"],
            ),
        )
    conn.commit()
    conn.close()
    return db_path


def run_export(tmp_path, rows, **kwargs):
    db = make_db(tmp_path, rows)
    out = tmp_path / "open-bids.json"
    result = openbids.export_open_bids(db, out, now=NOW, **kwargs)
    return result, json.loads(out.read_text(encoding="utf-8"))


def test_schema_and_aggregates(tmp_path):
    result, payload = run_export(
        tmp_path,
        [
            bid(bid_id="oakville-1"),
            bid(
                bid_id="burlington-1",
                portal="Burlington",
                bucket="electrical",
                title="Fire alarm replacement",
                closing_at=stamp(NOW + timedelta(days=5)),
            ),
        ],
    )

    assert payload["portal_count"] == 74
    assert payload["municipal_portal_count"] == 72
    assert payload["region_count"] == 12
    assert payload["total"] == 2
    assert result["tenders"] == 2
    assert payload["lag_days"] == 0
    assert payload["max_days"] == 90
    assert payload["generated_at"] == stamp(NOW)

    assert [region["label"] for region in payload["regions"]] == [
        "Halton",
        "Peel",
        "Hamilton",
        "York",
        "Durham",
        "Waterloo and Wellington",
        "Niagara",
        "Simcoe",
        "Other Ontario",
        "Toronto",
        "Provincial Transit (Metrolinx)",
        "Federal (CanadaBuys Ontario)",
    ]
    halton = payload["regions"][0]
    assert halton["key"] == "halton"
    assert "count" in halton["cities"][0]
    assert {"slug", "name", "count"} == set(halton["cities"][0])

    assert [bucket["key"] for bucket in payload["buckets"]] == list(
        openbids.OPEN_BUCKETS
    )
    assert len(payload["buckets"]) == 8
    paving = next(
        item for item in payload["buckets"] if item["key"] == "paving_sitework"
    )
    assert paving == {
        "key": "paving_sitework",
        "label": "Paving and Sitework",
        "count": 1,
    }

    assert payload["tenders"] == sorted(
        payload["tenders"],
        key=lambda item: (item["closing_at"], item["city"], item["title"]),
    )
    for tender in payload["tenders"]:
        assert set(tender) == set(TENDER_FIELDS)
        assert tender["region_key"] in openbids.REGION_LABELS
        assert tender["source_url"].startswith("https://")
        assert tender["closing_date"]


def test_canadabuys_exports_under_federal_region_and_scrubs_contacts(tmp_path):
    _, payload = run_export(
        tmp_path,
        [
            bid(
                bid_id="federal-1",
                portal="CanadaBuys",
                url=FEDERAL_URL,
                title="Federal office fit-up at 1234 Queen Street",
                description=(
                    "Contact Jane Doe at jane.doe@forces.gc.ca or 613-555-1234. "
                    "Site office at 1234 Queen Street. Email bids@canada.ca."
                ),
            )
        ],
    )

    federal = next(
        region for region in payload["regions"] if region["key"] == "ontario_federal"
    )
    assert federal["label"] == "Federal (CanadaBuys Ontario)"
    assert federal["count"] == 1
    assert federal["cities"] == [
        {"slug": "canadabuys", "name": "CanadaBuys", "count": 1}
    ]

    tender = payload["tenders"][0]
    assert tender["region_key"] == "ontario_federal"
    assert tender["region"] == "Federal (CanadaBuys Ontario)"
    assert tender["source_url"] == FEDERAL_URL

    blob = json.dumps(payload)
    assert "@" not in blob
    assert "jane.doe" not in blob
    assert "613-555-1234" not in blob
    assert "1234 Queen Street" not in blob


def test_stale_expired_closed_far_and_dateless_bids_are_excluded(tmp_path):
    _, payload = run_export(
        tmp_path,
        [
            bid(bid_id="expired", closing_at=stamp(NOW - timedelta(hours=1))),
            bid(bid_id="closed", status="Closed"),
            bid(bid_id="awarded", status="Awarded"),
            bid(bid_id="far", closing_at=stamp(NOW + timedelta(days=91))),
            bid(bid_id="dateless", closing_at=None),
            bid(bid_id="noise", bucket="other_non_trade"),
            bid(bid_id="blank-bucket", bucket=""),
            bid(bid_id="live", closing_at=stamp(NOW + timedelta(days=3))),
        ],
    )
    assert [item["id"] for item in payload["tenders"]] == ["oakville-live"]


def test_status_open_prefix_is_case_insensitive(tmp_path):
    _, payload = run_export(
        tmp_path,
        [
            bid(bid_id="lower", status="open"),
            bid(bid_id="prefixed", status="Open - Issued"),
        ],
    )
    assert {item["id"] for item in payload["tenders"]} == {
        "oakville-lower",
        "oakville-prefixed",
    }


def test_lag_days_controls_fresh_bid_window(tmp_path):
    rows = [
        bid(bid_id="fresh", first_seen=stamp(NOW - timedelta(days=1))),
        bid(bid_id="aged", first_seen=stamp(NOW - timedelta(days=5))),
    ]

    _, zero = run_export(tmp_path / "zero", rows, lag_days=0)
    assert {item["id"] for item in zero["tenders"]} == {
        "oakville-fresh",
        "oakville-aged",
    }

    _, three = run_export(tmp_path / "three", rows, lag_days=3)
    assert [item["id"] for item in three["tenders"]] == ["oakville-aged"]
    assert three["lag_days"] == 3


def test_radar_cli_writes_sanitized_payload(tmp_path):
    db = make_db(
        tmp_path,
        [
            bid(
                bid_id="fresh",
                first_seen=stamp(NOW - timedelta(days=1)),
                closing_at=stamp(NOW + timedelta(days=4)),
            ),
            bid(
                bid_id="aged",
                first_seen=stamp(NOW - timedelta(days=6)),
                closing_at=stamp(NOW + timedelta(days=6)),
            ),
            bid(
                bid_id="late",
                first_seen=stamp(NOW - timedelta(days=6)),
                closing_at=stamp(NOW + timedelta(days=40)),
            ),
        ],
    )
    out = tmp_path / "cli-out.json"
    code = radar.main(
        [
            "--db",
            str(db),
            "export-open-bids",
            "--out",
            str(out),
            "--now",
            stamp(NOW),
            "--lag-days",
            "3",
            "--max-days",
            "30",
            "--quiet",
        ]
    )
    assert code == 0
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert [item["id"] for item in payload["tenders"]] == ["oakville-aged"]
    assert payload["lag_days"] == 3
    assert payload["max_days"] == 30

    out_zero = tmp_path / "cli-zero.json"
    radar.main(
        [
            "--db",
            str(db),
            "export-open-bids",
            "--out",
            str(out_zero),
            "--now",
            stamp(NOW),
            "--max-days",
            "30",
            "--quiet",
        ]
    )
    zero = json.loads(out_zero.read_text(encoding="utf-8"))
    assert zero["total"] == 2
    assert zero["lag_days"] == 0


def test_negative_window_options_are_rejected(tmp_path):
    db = make_db(tmp_path, [bid()])
    with pytest.raises(SystemExit):
        radar.main(
            [
                "--db",
                str(db),
                "export-open-bids",
                "--out",
                str(tmp_path / "out.json"),
                "--lag-days",
                "-1",
                "--quiet",
            ]
        )
    with pytest.raises(SystemExit):
        radar.main(
            [
                "--db",
                str(db),
                "export-open-bids",
                "--out",
                str(tmp_path / "out.json"),
                "--max-days",
                "-1",
                "--quiet",
            ]
        )


def test_personal_data_is_scrubbed_from_every_text_field(tmp_path):
    dirty = bid(
        bid_id="dirty",
        title=(
            "Sidewalk work at 1234 Bronte Road, contact Susan.elkins@yorkca "
            "or michael.freethy @richmondhill.ca"
        ),
        bid_number="RFT 1 call 905-555-1234",
        description=(
            "Site office at 77 Trafalgar Road. Email Jane.doe@example.com "
            "or michael.freethy @richmondhill.ca, call 905 555 1234."
        ),
    )
    result, payload = run_export(tmp_path, [dirty])
    blob = json.dumps(payload)
    assert "@" not in blob
    assert "905-555-1234" not in blob
    assert "905 555 1234" not in blob
    assert "1234 Bronte Road" not in blob
    assert "77 Trafalgar Road" not in blob
    assert "Susan.elkins" not in blob
    assert "michael.freethy" not in blob
    assert result["tenders"] == 1


def test_unsafe_links_are_dropped_and_queries_removed(tmp_path):
    _, payload = run_export(
        tmp_path,
        [
            bid(bid_id="offsite", url="https://example.test/bid/1"),
            bid(bid_id="safe", url=SAFE_URL + "?token=secret"),
        ],
    )
    assert len(payload["tenders"]) == 1
    tender = payload["tenders"][0]
    assert tender["source_url"] == SAFE_URL
    assert "token" not in tender["source_url"]


def test_metrolinx_public_allowlist_and_private_denylist(tmp_path):
    _, payload = run_export(
        tmp_path,
        [
            bid(
                bid_id="metro-1",
                portal="Metrolinx",
                url=METROLINX_URL + "?token=secret#frag",
                title="GO station platform repair",
            ),
            bid(
                bid_id="metro-private",
                portal="Metrolinx",
                url="https://www.metrolinx.merx.com/private/solicitations/12345/abstract",
            ),
            bid(
                bid_id="metro-other-com",
                portal="Metrolinx",
                url="https://evil.example.com/public/solicitations/12345/abstract",
            ),
            bid(
                bid_id="metro-http",
                portal="Metrolinx",
                url="http://www.metrolinx.merx.com/public/solicitations/12345/abstract",
            ),
            bid(
                bid_id="metro-outside",
                portal="Metrolinx",
                url="https://www.metrolinx.merx.com/public/registration/12345/abstract",
            ),
        ],
    )
    assert [item["id"] for item in payload["tenders"]] == ["metrolinx-metro-1"]
    tender = payload["tenders"][0]
    assert tender["source_url"] == METROLINX_URL
    assert tender["region_key"] == "ontario_transit"
    assert tender["region"] == "Provincial Transit (Metrolinx)"


def test_custom_portal_registry_controls_counts(tmp_path):
    registry = tmp_path / "portals.json"
    registry.write_text(
        json.dumps(
            {
                "portals": [
                    {
                        "name": "Oakville",
                        "region": "halton",
                        "url": "https://oakville.bidsandtenders.ca",
                        "enabled": True,
                    },
                    {
                        "name": "Milton",
                        "region": "halton",
                        "url": "https://milton.bidsandtenders.ca",
                        "enabled": False,
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    db = make_db(tmp_path, [bid()])
    out = tmp_path / "custom.json"
    openbids.export_open_bids(db, out, portals_path=registry, now=NOW)
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["portal_count"] == 1
    assert payload["region_count"] == 1
    assert payload["regions"] == [
        {
            "key": "halton",
            "label": "Halton",
            "count": 1,
            "cities": [{"slug": "oakville", "name": "Oakville", "count": 1}],
        }
    ]


def test_radar_reclassify_updates_stale_buckets_without_network(tmp_path):
    db = make_db(
        tmp_path,
        [
            bid(
                bid_id="hoist",
                title="Vehicle Service Hoist Replacement",
                bucket="other_non_trade",
            ),
            bid(
                bid_id="consulting",
                title="Consulting Services for Streetscape Design and Site Inspection",
                bucket="paving_sitework",
            ),
        ],
    )
    conn = sqlite3.connect(db)
    conn.execute(
        "UPDATE bids SET classification = 'Construction',"
        " categories = 'HVAC Plumbing' WHERE bid_id = 'hoist'"
    )
    conn.execute(
        "UPDATE bids SET classification = 'Services' WHERE bid_id = 'consulting'"
    )
    conn.commit()
    conn.close()

    assert radar.main(["--db", str(db), "reclassify"]) == 0

    conn = sqlite3.connect(db)
    buckets = dict(conn.execute("SELECT bid_id, trade_bucket FROM bids").fetchall())
    conn.close()
    assert buckets["hoist"] == "mechanical_hvac"
    assert buckets["consulting"] == "other_non_trade"


def test_portals_metadata_carries_public_tender_portal_urls(tmp_path):
    _, payload = run_export(tmp_path, [bid()])
    portals = {portal["slug"]: portal for portal in payload["portals"]}
    assert len(payload["portals"]) == 74
    assert portals["oakville"]["url"] == "https://oakville.bidsandtenders.ca"
    assert portals["barrie"]["url"] == "https://barrie.bidsandtenders.ca"
    assert portals["toronto"]["url"].startswith("https://www.toronto.ca/")
    assert portals["metrolinx"]["url"].startswith(
        "https://www.metrolinx.merx.com/public/solicitations"
    )
    assert portals["canadabuys"]["url"] == (
        "https://canadabuys.canada.ca/en/tender-opportunities"
    )
    for portal in payload["portals"]:
        assert portal["url"].startswith("https://")
        assert set(portal) == {"slug", "name", "region_key", "region", "url"}


def test_filtered_by_portal_lists_open_non_trade_and_scrubs_contacts(tmp_path):
    rows = [
        bid(
            bid_id="storage",
            bucket="other_non_trade",
            title="Enterprise Storage Refresh at 1234 Bronte Road",
            bid_number="RFP-19-2026",
            description="Contact Jane.doe@oakville.ca or 905-555-1234.",
        ),
        bid(
            bid_id="supply",
            bucket="other_non_trade",
            title="Supply and Delivery of Industrial Hardware",
            bid_number="RFQ-55-2026",
            closing_at=stamp(NOW + timedelta(days=20)),
        ),
        bid(
            bid_id="expired",
            bucket="other_non_trade",
            title="Expired non trade posting",
            closing_at=stamp(NOW - timedelta(hours=1)),
        ),
        bid(
            bid_id="closed",
            bucket="other_non_trade",
            title="Closed non trade posting",
            status="Closed",
        ),
        bid(bid_id="trade", bucket="paving_sitework", title="Sidewalk rehabilitation"),
    ]
    db = make_db(tmp_path, rows)
    conn = sqlite3.connect(db)
    conn.execute(
        "UPDATE bids SET classification = 'Goods', closing_text = 'Thu Jan 7, 2027'"
        " WHERE bid_id = 'storage'"
    )
    conn.commit()
    conn.close()
    out = tmp_path / "open-bids.json"
    openbids.export_open_bids(db, out, now=NOW)
    payload = json.loads(out.read_text(encoding="utf-8"))

    assert payload["filtered_total"] == 2
    entries = payload["filtered_by_portal"]["oakville"]
    assert [entry["bid_number"] for entry in entries] == [
        "RFP-19-2026",
        "RFQ-55-2026",
    ]
    first = entries[0]
    assert set(first) == {
        "bid_number",
        "title",
        "closing_at",
        "closing_text",
        "url",
        "bid_type",
        "classification",
    }
    assert first["classification"] == "Goods"
    blob = json.dumps(payload)
    assert "@" not in blob
    assert "905-555-1234" not in blob
    assert "1234 Bronte Road" not in blob
    assert [entry["id"] for entry in payload["tenders"]] == ["oakville-trade"]


def test_filtered_by_portal_keeps_main_tenders_to_trade_buckets(tmp_path):
    _, payload = run_export(
        tmp_path,
        [
            bid(bid_id="trade", bucket="electrical", title="Fire alarm replacement"),
            bid(bid_id="other", bucket="other_non_trade", title="Consulting Services"),
        ],
    )
    assert [tender["id"] for tender in payload["tenders"]] == ["oakville-trade"]
    assert payload["filtered_total"] == 1
    assert list(payload["filtered_by_portal"]) == ["oakville"]
