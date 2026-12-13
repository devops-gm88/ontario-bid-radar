"""Parser tests against real public pages saved during portal recon."""

from pathlib import Path

import adapters
import pytest

FIXTURES = Path(__file__).parent / "fixtures"


def load(name: str) -> str:
    return (FIXTURES / name).read_text()


def test_sitemap_lists_detail_urls():
    urls = adapters.parse_sitemap(load("oakville_sitemap.xml"))
    assert len(urls) == 12
    assert all("/Tender/Detail/" in url for url in urls)
    assert urls[0].startswith("https://oakville.bidsandtenders.ca/")


def test_sitemap_halton_region_lists_fourteen_pages():
    urls = adapters.parse_sitemap(load("haltonregion_sitemap.xml"))
    assert len(urls) == 14
    assert all(url.startswith("https://haltonregion.bidsandtenders.ca/") for url in urls)


def test_sitemap_ignores_non_detail_entries():
    xml = (
        "<urlset><url><loc>https://x.bidsandtenders.ca/Module/Tenders/en"
        "</loc></url><url><loc>https://x.bidsandtenders.ca/Module/Tenders/en/"
        "Tender/Detail/abc-123</loc></url></urlset>"
    )
    assert adapters.parse_sitemap(xml) == [
        "https://x.bidsandtenders.ca/Module/Tenders/en/Tender/Detail/abc-123"
    ]


def test_parse_oakville_detail():
    url = (
        "https://oakville.bidsandtenders.ca/Module/Tenders/en/Tender/Detail/"
        "6d028360-1fdd-4d44-935d-227ac230ae1c"
    )
    bid = adapters.parse_detail(load("oakville_detail_0.html"), url, "Oakville", "halton")
    assert bid is not None
    assert bid.bid_number == "RFP-19-2026"
    assert bid.title == "Enterprise Storage Refresh"
    assert bid.status == "Open"
    assert bid.is_open is True
    assert bid.closing_at == "2027-01-07T19:00:59Z"
    assert bid.classification == "Goods"
    assert bid.bid_type == "Request for Proposals"
    assert bid.bid_id == "6d028360-1fdd-4d44-935d-227ac230ae1c"
    assert bid.region == "halton"
    assert "storage" in bid.description.lower()


def test_parse_halton_region_detail():
    url = (
        "https://haltonregion.bidsandtenders.ca/Module/Tenders/en/Tender/Detail/"
        "50fbbceb-20b8-4db0-8d7a-5c60e99e1b91"
    )
    bid = adapters.parse_detail(
        load("haltonregion_detail_0.html"), url, "Halton Region", "halton"
    )
    assert bid is not None
    assert bid.bid_number
    assert bid.status
    assert bid.closing_at is not None


def test_parse_hamilton_notice_with_canoe_agency():
    url = (
        "https://hamilton.bidsandtenders.ca/Module/Tenders/en/Tender/Detail/"
        "aaaaaaaa-1111-2222-3333-444444444444"
    )
    bid = adapters.parse_detail(load("hamilton_detail_0.html"), url, "Hamilton", "hamilton")
    assert bid is not None
    assert bid.title == "Notice of Participation - City of Hamilton"
    assert not bid.categories.lower().startswith("show categories")
    assert "Fire" in bid.categories or "Fire" in bid.description


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("Thu Jan 7, 2027 2:00:59 PM (EST)", "2027-01-07T19:00:59Z"),
        ("Wed Dec 16, 2026 2:00:59 PM (EST)", "2026-12-16T19:00:59Z"),
        ("Tue Jul 7, 2026 2:00:00 PM (EDT)", "2026-07-07T18:00:00Z"),
        ("not a date", None),
        ("", None),
    ],
)
def test_parse_closing(raw, expected):
    assert adapters.parse_closing(raw) == expected


def test_title_recovered_when_portal_repeats_bid_number():
    url = "https://x.bidsandtenders.ca/Module/Tenders/en/Tender/Detail/abc-1"
    html = """
    <html><body>
    <h1 class="tender-detail-title">RFT-80-2026</h1>
    <table aria-label='Bid Details'>
      <tr><th>Bid Number:</th><td>RFT-80-2026</td></tr>
      <tr><th>Bid Name:</th><td>RFT-80-2026</td></tr>
      <tr><th>Bid Status:</th><td>Open</td></tr>
      <tr><th>Bid Closing Date:</th><td>Mon Dec 21, 2026 2:00:59 PM (EST)</td></tr>
      <tr><th>Description:</th><td>* Electronic Submissions Only * The Town invites bids
      for construction services described as: The provision of paving and storm sewer
      works at Shipyard Park. Further described in Section 3.</td></tr>
    </table></body></html>
    """
    bid = adapters.parse_detail(html, url, "Oakville", "halton")
    assert bid is not None
    assert bid.title.startswith("The provision of paving")
    assert "Section 3" not in bid.title
    assert bid.bid_number == "RFT-80-2026"


def test_title_from_description_strips_boilerplate():
    text = "* Online Submissions * Work includes: roof membrane replacement on the arena."
    assert adapters.title_from_description(text) == (
        "roof membrane replacement on the arena"
    )


def test_parse_detail_requires_identity():
    assert adapters.parse_detail("<html></html>", "https://x.test/none", "X", "x") is None


def test_fetch_portal_uses_sitemap_and_detail_pages(monkeypatch):
    sitemap = load("oakville_sitemap.xml")
    detail = load("oakville_detail_0.html")
    calls: list[str] = []

    class Page:
        status_code = 200

        def __init__(self, text: str):
            self.text = text

    def fake_get(client, url, retries=2):
        calls.append(url)
        if url.endswith("/sitemap.xml"):
            return Page(sitemap)
        return Page(detail)

    monkeypatch.setattr(adapters, "_get", fake_get)
    bids, errors = adapters.fetch_portal(
        {"name": "Oakville", "region": "halton", "url": "https://oakville.bidsandtenders.ca"},
        client=object(),
        delay=0,
    )
    assert errors == []
    assert len(bids) == 12
    assert calls[0].endswith("/sitemap.xml")
    assert len([c for c in calls if "/Tender/Detail/" in c]) == 12
    assert bids[0].portal == "Oakville"


def test_fetch_portal_reports_bad_sitemap(monkeypatch):
    class Page:
        status_code = 404
        text = ""

    monkeypatch.setattr(adapters, "_get", lambda client, url, retries=2: Page())
    bids, errors = adapters.fetch_portal(
        {"name": "Nowhere", "region": "x", "url": "https://nowhere.test"}, client=object()
    )
    assert bids == []
    assert errors and "sitemap HTTP 404" in errors[0]
