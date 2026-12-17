"""Toronto CKAN adapter tests using local JSON fixtures."""

import json
from pathlib import Path

import pytest

import adapters

FIXTURES = Path(__file__).parent / "fixtures"
TORONTO_PORTAL = {
    "name": "Toronto",
    "region": "toronto",
    "url": "https://ckan0.cf.opendata.inter.prod-toronto.ca",
    "adapter": "toronto_ckan",
    "enabled": True,
}


def load_json(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


class FakeResponse:
    def __init__(self, payload=None, status_code: int = 200):
        self.payload = payload
        self.status_code = status_code

    def json(self):
        if isinstance(self.payload, Exception):
            raise self.payload
        return self.payload


class FakeClient:
    def __init__(self, package=None, pages=None, statuses=None):
        self.package = package or load_json("toronto_package.json")
        self.pages = pages or {
            0: load_json("toronto_page1.json"),
            2: load_json("toronto_page2.json"),
        }
        self.statuses = statuses or {}
        self.calls = []
        self.closed = False

    def get(self, url, params=None, headers=None):
        params = dict(params or {})
        self.calls.append((url, params))
        if url.endswith("/package_show"):
            if "package_show" in self.statuses:
                return FakeResponse(status_code=self.statuses["package_show"])
            return FakeResponse(self.package)
        if url.endswith("/datastore_search"):
            if "datastore_search" in self.statuses:
                return FakeResponse(
                    status_code=self.statuses["datastore_search"]
                )
            offset = params.get("offset", 0)
            if offset in self.pages:
                return FakeResponse(self.pages[offset])
            return FakeResponse(
                {"success": True, "result": {"records": [], "total": 0}}
            )
        return FakeResponse(status_code=404)

    def close(self):
        self.closed = True


def test_deadline_and_notice_url_helpers():
    assert adapters._toronto_deadline_at("2099-01-15") == "2099-01-16T04:59:59Z"
    assert adapters._toronto_deadline_at("2099-07-15") == "2099-07-16T03:59:59Z"
    assert (
        adapters._toronto_deadline_at("2099-01-15T12:30:00Z")
        == "2099-01-15T12:30:00Z"
    )
    assert adapters._toronto_deadline_at("not a date") is None
    assert (
        adapters._toronto_notice_url(
            {"Notice URL": "http://www.toronto.ca/not-secure"}
        )
        == adapters.TORONTO_PORTAL_URL
    )
    assert (
        adapters._toronto_notice_url(
            {"Notice URL": "https://www.toronto.ca/notice/1"}
        )
        == "https://www.toronto.ca/notice/1"
    )


def test_fetch_paginates_and_normalizes(monkeypatch):
    monkeypatch.setattr(adapters, "TORONTO_CKAN_PAGE_SIZE", 2)
    client = FakeClient()
    bids, errors = adapters.fetch_toronto_ckan(
        TORONTO_PORTAL, client=client
    )
    assert errors == []
    assert [bid.bid_number for bid in bids] == ["6034828388", "5992041506"]

    first = bids[0]
    assert first.portal == "Toronto"
    assert first.region == "toronto"
    assert first.bid_id == "6034828388"
    assert first.title == (
        "Resurfacing the Tipping Floor and Fan Gallery Enclosure at the"
        " Scarborough Transfer Station"
    )
    assert first.status == "Open"
    assert first.closing_at == "2099-01-16T04:59:59Z"
    assert first.closing_text == "2099-01-15"
    assert first.classification == "Construction Services"
    assert first.bid_type == "RFT"
    assert first.categories == "Construction Services"
    assert "Resurfacing" in first.description
    assert first.url == adapters.TORONTO_PORTAL_URL

    second = bids[1]
    assert second.bid_id == "5992041506"
    assert second.closing_at == "2099-07-16T03:59:59Z"
    assert second.url == "https://www.toronto.ca/notice/5992041506"

    package_calls = [
        call for call in client.calls if call[0].endswith("/package_show")
    ]
    assert len(package_calls) == 1
    assert package_calls[0][1] == {"id": "tobids-all-open-solicitations"}

    search_calls = [
        call for call in client.calls if call[0].endswith("/datastore_search")
    ]
    assert [call[1]["offset"] for call in search_calls] == [0, 2]
    assert all(
        call[1]["resource_id"] == "active-resource-123"
        for call in search_calls
    )
    assert all(call[1]["limit"] == 2 for call in search_calls)
    assert all("download" not in call[0] for call in client.calls)


def test_fetch_excludes_past_deadlines_and_future_issue_dates(monkeypatch):
    monkeypatch.setattr(adapters, "TORONTO_CKAN_PAGE_SIZE", 2)
    client = FakeClient()
    bids, errors = adapters.fetch_toronto_ckan(
        TORONTO_PORTAL, client=client
    )
    assert errors == []
    numbers = {bid.bid_number for bid in bids}
    assert "OLD-1" not in numbers
    assert "FUTURE-ISSUE" not in numbers


def test_fetch_limit_stops_early(monkeypatch):
    monkeypatch.setattr(adapters, "TORONTO_CKAN_PAGE_SIZE", 2)
    client = FakeClient()
    bids, errors = adapters.fetch_toronto_ckan(
        TORONTO_PORTAL, client=client, limit=1
    )
    assert errors == []
    assert [bid.bid_number for bid in bids] == ["6034828388"]
    search_calls = [
        call for call in client.calls if call[0].endswith("/datastore_search")
    ]
    assert len(search_calls) == 1


@pytest.mark.parametrize(
    "statuses,message",
    [
        ({"package_show": 404}, "Toronto: package_show HTTP 404"),
        ({"datastore_search": 404}, "Toronto: datastore_search HTTP 404"),
    ],
)
def test_fetch_reports_http_errors(statuses, message):
    client = FakeClient(statuses=statuses)
    bids, errors = adapters.fetch_toronto_ckan(TORONTO_PORTAL, client=client)
    assert bids == []
    assert message in errors


def test_fetch_reports_bad_package_payloads():
    client = FakeClient(package={"success": False})
    bids, errors = adapters.fetch_toronto_ckan(TORONTO_PORTAL, client=client)
    assert bids == []
    assert errors == ["Toronto: package_show failed"]

    client = FakeClient(package={"success": True, "result": {"resources": []}})
    bids, errors = adapters.fetch_toronto_ckan(TORONTO_PORTAL, client=client)
    assert bids == []
    assert errors == ["Toronto: no active datastore resource"]


def test_fetch_reports_invalid_json(monkeypatch):
    monkeypatch.setattr(adapters, "TORONTO_CKAN_PAGE_SIZE", 2)
    client = FakeClient(pages={0: ValueError("bad json")})
    bids, errors = adapters.fetch_toronto_ckan(TORONTO_PORTAL, client=client)
    assert bids == []
    assert errors == ["Toronto: datastore_search invalid JSON"]


def test_fetch_portal_dispatches_toronto_adapter(monkeypatch):
    monkeypatch.setattr(adapters, "TORONTO_CKAN_PAGE_SIZE", 2)
    assert adapters.ADAPTERS["toronto_ckan"] is adapters.fetch_toronto_ckan
    client = FakeClient()
    bids, errors = adapters.fetch_portal(
        TORONTO_PORTAL, client=client, delay=0
    )
    assert errors == []
    assert len(bids) == 2
    assert all(bid.portal == "Toronto" for bid in bids)
