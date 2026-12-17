"""Metrolinx MERX adapter tests using local HTML fixtures."""

from pathlib import Path

import pytest

import adapters

FIXTURES = Path(__file__).parent / "fixtures"
BASE = "https://www.metrolinx.merx.com"
OPEN_URL = f"{BASE}/public/solicitations/open"
METROLINX_PORTAL = {
    "name": "Metrolinx",
    "region": "ontario_transit",
    "url": BASE,
    "adapter": "metrolinx_merx",
    "enabled": True,
}


def load(name: str) -> str:
    return (FIXTURES / name).read_text()


class FakeResponse:
    def __init__(self, text: str = "", status_code: int = 200):
        self.text = text
        self.status_code = status_code


class FakeClient:
    def __init__(self, routes=None):
        if routes is None:
            routes = {
                OPEN_URL: load("metrolinx_open.html"),
                OPEN_URL + "?page=2": load("metrolinx_open_page2.html"),
                f"{BASE}/public/solicitations/4243512265/abstract": load(
                    "metrolinx_abstract.html"
                ),
                f"{BASE}/public/solicitations/4243512265/abstract/categories": (
                    load("metrolinx_categories.txt")
                ),
                f"{BASE}/public/solicitations/4241126063/abstract": load(
                    "metrolinx_abstract_page2.html"
                ),
                f"{BASE}/public/solicitations/4241126063/abstract/categories": (
                    load("metrolinx_categories.txt")
                ),
            }
        self.routes = routes
        self.calls = []
        self.closed = False

    def get(self, url, params=None, headers=None):
        self.calls.append((url, dict(params or {}), dict(headers or {})))
        value = self.routes.get(url)
        if value is None:
            return FakeResponse("", 404)
        if isinstance(value, FakeResponse):
            return value
        return FakeResponse(value)

    def close(self):
        self.closed = True


def test_parse_listing_and_next_page():
    rows = adapters.parse_metrolinx_listing(load("metrolinx_open.html"))
    assert len(rows) == 2
    assert rows[0]["title"] == (
        "For the Provision of a Lightweight Handheld Communications Service"
        " Monitor"
    )
    assert rows[0]["href"] == (
        "/public/solicitations/4243512265/abstract?origin=0"
    )
    assert rows[0]["region"] == "Southern Ontario, CAN"
    assert rows[0]["published"] == "08-Dec-2098"
    assert rows[0]["closing"] == "14-Jan-2099"
    assert rows[1]["closing"] == "14-Jan-2020"
    assert adapters._metrolinx_next_page(
        load("metrolinx_open.html"), OPEN_URL
    ) == OPEN_URL + "?page=2"
    assert adapters._metrolinx_next_page(
        load("metrolinx_open_page2.html"), OPEN_URL + "?page=2"
    ) is None


def test_next_page_rejects_routes_outside_public_solicitations():
    template = '<a rel="next" href="{}">Next</a>'
    assert adapters._metrolinx_next_page(
        template.format("/private/solicitations/open?page=2"), OPEN_URL
    ) is None
    assert adapters._metrolinx_next_page(
        template.format(
            "https://evil.example/public/solicitations/open?page=2"
        ),
        OPEN_URL,
    ) is None
    assert adapters._metrolinx_next_page(
        template.format("/public/registration/open?page=2"), OPEN_URL
    ) is None
    assert adapters._metrolinx_next_page(
        template.format("/public/solicitations/open?page=3"), OPEN_URL
    ) == OPEN_URL + "?page=3"


def test_parse_abstract_and_categories():
    fields = adapters.parse_metrolinx_abstract(load("metrolinx_abstract.html"))
    assert fields["Solicitation Number"] == "PTM-2026-RTEA-295"
    assert fields["Solicitation Type"] == "PT - Public Tender (Formal)"
    assert fields["Title"] == (
        "For the Provision of a Lightweight Handheld Communications Service"
        " Monitor"
    )
    assert fields["Closing Date"] == "14-Jan-2099 03:00:00 PM EST"
    assert (
        adapters.parse_metrolinx_categories(load("metrolinx_categories.txt"))
        == "Goods; G10 Electrical and Electronics"
    )


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("14-Jan-2027 03:00:00 PM EST", "2027-01-14T20:00:00Z"),
        ("14-Jul-2027 03:00:00 PM EDT", "2027-07-14T19:00:00Z"),
        ("11-Jan-2099 02:00:00 PM EST", "2099-01-11T19:00:00Z"),
        ("14-Jan-2099 3:00 PM EST", "2099-01-14T20:00:00Z"),
        ("not a date", None),
        ("", None),
    ],
)
def test_parse_closing(raw, expected):
    assert adapters.parse_metrolinx_closing(raw) == expected


def test_fetch_paginates_and_normalizes():
    client = FakeClient()
    bids, errors = adapters.fetch_metrolinx_merx(METROLINX_PORTAL, client=client)
    assert errors == []
    assert [bid.bid_id for bid in bids] == ["4243512265", "4241126063"]

    first = bids[0]
    assert first.portal == "Metrolinx"
    assert first.region == "ontario_transit"
    assert first.bid_number == "PTM-2026-RTEA-295"
    assert first.title == (
        "For the Provision of a Lightweight Handheld Communications Service"
        " Monitor"
    )
    assert first.status == "Open"
    assert first.closing_at == "2099-01-14T20:00:00Z"
    assert first.closing_text == "14-Jan-2099 03:00:00 PM EST"
    assert first.url == (
        f"{BASE}/public/solicitations/4243512265/abstract"
    )
    assert first.classification == "Public Tender (Formal)"
    assert first.bid_type == "PT - Public Tender (Formal)"
    assert "Call For Tenders" in first.description
    assert not first.description.endswith("See more")
    assert first.categories == "Goods; G10 Electrical and Electronics"

    second = bids[1]
    assert second.bid_number == "PTM-2098-RFP-001"
    assert second.closing_at == "2099-01-11T19:00:00Z"
    assert second.classification == "Request for Proposals"
    assert second.bid_type == "RFP - Request for Proposals"

    requested = [call[0] for call in client.calls]
    assert OPEN_URL in requested
    assert OPEN_URL + "?page=2" in requested
    assert all(url.startswith(f"{BASE}/public/") for url in requested)
    assert not any("/private/" in url for url in requested)
    assert not any(
        url.startswith(f"{BASE}/public/solicitations/4196533970")
        for url in requested
    )
    category_calls = [
        call for call in client.calls if call[0].endswith("/categories")
    ]
    assert category_calls
    assert all(
        call[2].get("X-Requested-With") == "XMLHttpRequest"
        for call in category_calls
    )


def test_fetch_excludes_past_listing_dates():
    client = FakeClient()
    bids, errors = adapters.fetch_metrolinx_merx(METROLINX_PORTAL, client=client)
    assert errors == []
    assert "4196533970" not in {bid.bid_id for bid in bids}


def test_fetch_limit_stops_after_requested_bids():
    client = FakeClient()
    bids, errors = adapters.fetch_metrolinx_merx(
        METROLINX_PORTAL, client=client, limit=1
    )
    assert errors == []
    assert [bid.bid_id for bid in bids] == ["4243512265"]
    requested = [call[0] for call in client.calls]
    assert not any("/4241126063/" in url for url in requested)


def test_fetch_reports_listing_error():
    client = FakeClient(routes={})
    bids, errors = adapters.fetch_metrolinx_merx(METROLINX_PORTAL, client=client)
    assert bids == []
    assert errors == [f"Metrolinx: {OPEN_URL} HTTP 404"]


def test_fetch_keeps_going_after_one_abstract_error():
    routes = {
        OPEN_URL: load("metrolinx_open.html"),
        OPEN_URL + "?page=2": load("metrolinx_open_page2.html"),
        f"{BASE}/public/solicitations/4243512265/abstract": load(
            "metrolinx_abstract.html"
        ),
        f"{BASE}/public/solicitations/4243512265/abstract/categories": (
            load("metrolinx_categories.txt")
        ),
        f"{BASE}/public/solicitations/4241126063/abstract": FakeResponse(
            "", 404
        ),
    }
    client = FakeClient(routes=routes)
    bids, errors = adapters.fetch_metrolinx_merx(METROLINX_PORTAL, client=client)
    assert [bid.bid_id for bid in bids] == ["4243512265"]
    assert errors == [
        f"Metrolinx: {BASE}/public/solicitations/4241126063/abstract"
        " HTTP 404"
    ]


def test_fetch_portal_dispatches_metrolinx_adapter():
    assert adapters.ADAPTERS["metrolinx_merx"] is adapters.fetch_metrolinx_merx
    client = FakeClient()
    bids, errors = adapters.fetch_portal(
        METROLINX_PORTAL, client=client, delay=0
    )
    assert errors == []
    assert len(bids) == 2
    assert all(bid.portal == "Metrolinx" for bid in bids)
