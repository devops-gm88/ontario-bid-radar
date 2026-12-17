"""CanadaBuys CSV adapter tests using a synthetic bulk CSV fixture."""

import csv
import io
import json
from pathlib import Path

import pytest

import adapters
import taxonomy

CSV_URL = (
    "https://canadabuys.canada.ca/opendata/pub/"
    "openTenderNotice-ouvertAvisAppelOffres.csv"
)
HEADERS = [
    "title-titre-eng",
    "referenceNumber-numeroReference",
    "solicitationNumber-numeroSollicitation",
    "publicationDate-datePublication",
    "tenderClosingDate-appelOffresDateCloture",
    "tenderStatus-appelOffresStatut-eng",
    "gsinDescription-nibsDescription-eng",
    "unspscDescription-eng",
    "procurementCategory-categorieApprovisionnement",
    "noticeType-avisType-eng",
    "procurementMethod-methodeApprovisionnement-eng",
    "regionsOfDelivery-regionsLivraison-eng",
    "contractingEntityName-nomEntitContractante-eng",
    "noticeURL-URLavis-eng",
    "tenderDescription-descriptionAppelOffres-eng",
]
LONG_DESCRIPTION = " ".join(["paving"] * 400)


def row(**overrides):
    values = {
        "title-titre-eng": "Asphalt Paving and Storm Sewer Rehabilitation",
        "referenceNumber-numeroReference": "cb-101-10000001",
        "solicitationNumber-numeroSollicitation": "RFP-101",
        "publicationDate-datePublication": "2098-12-01",
        "tenderClosingDate-appelOffresDateCloture": "2099-01-15T14:00:00",
        "tenderStatus-appelOffresStatut-eng": "Open",
        "gsinDescription-nibsDescription-eng": "Asphalt paving",
        "unspscDescription-eng": "Paving services",
        "procurementCategory-categorieApprovisionnement": "*CNST",
        "noticeType-avisType-eng": "Request for Tenders",
        "procurementMethod-methodeApprovisionnement-eng": (
            "Competitive - Open bidding"
        ),
        "regionsOfDelivery-regionsLivraison-eng": "*Ontario (except NCR)",
        "contractingEntityName-nomEntitContractante-eng": (
            "Department of Public Works and Government Services"
        ),
        "noticeURL-URLavis-eng": (
            "https://canadabuys.canada.ca/en/tender-opportunities/"
            "tender-notice/cb-101-10000001"
        ),
        "tenderDescription-descriptionAppelOffres-eng": LONG_DESCRIPTION,
    }
    values.update(overrides)
    return values


def make_csv(rows):
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=HEADERS)
    writer.writeheader()
    writer.writerows(rows)
    return b"\xef\xbb\xbf" + output.getvalue().encode("utf-8")


ROWS = [
    row(),
    row(
        **{
            "title-titre-eng": "Roof Membrane Replacement",
            "referenceNumber-numeroReference": "WS-201-ROOF",
            "solicitationNumber-numeroSollicitation": "RFP-201",
            "tenderClosingDate-appelOffresDateCloture": (
                "2099-02-01T15:00:00-05:00"
            ),
            "gsinDescription-nibsDescription-eng": "Roofing membrane",
            "unspscDescription-eng": "Roofing services",
            "noticeType-avisType-eng": "",
            "regionsOfDelivery-regionsLivraison-eng": (
                "*Canada\n*Ontario (except NCR)"
            ),
            "noticeURL-URLavis-eng": (
                "https://portal.us.bn.cloud.ariba.com/dashboard/public"
            ),
            "tenderDescription-descriptionAppelOffres-eng": (
                "Roof replacement\\r\\nSecond line &amp; details"
            ),
        }
    ),
    row(
        **{
            "title-titre-eng": "Concrete Loading Dock Repairs",
            "referenceNumber-numeroReference": "cb-301-CONCRETE",
            "solicitationNumber-numeroSollicitation": "RFP-301",
            "tenderClosingDate-appelOffresDateCloture": "2099-03-01",
            "gsinDescription-nibsDescription-eng": "Concrete repairs",
            "unspscDescription-eng": "Concrete services",
            "noticeType-avisType-eng": "",
            "noticeURL-URLavis-eng": "",
            "tenderDescription-descriptionAppelOffres-eng": "Concrete repairs.",
        }
    ),
    row(
        **{
            "title-titre-eng": "Construction Consulting Services",
            "referenceNumber-numeroReference": "cb-401-CONSULT",
            "solicitationNumber-numeroSollicitation": "RFP-401",
            "tenderClosingDate-appelOffresDateCloture": (
                "2099-04-01T12:00:00Z"
            ),
            "gsinDescription-nibsDescription-eng": "",
            "unspscDescription-eng": "",
            "noticeURL-URLavis-eng": "",
            "tenderDescription-descriptionAppelOffres-eng": (
                "Professional consulting services."
            ),
        }
    ),
    row(
        **{
            "title-titre-eng": "Electrical Panel Upgrade",
            "referenceNumber-numeroReference": "",
            "solicitationNumber-numeroSollicitation": "RFP-501",
            "tenderClosingDate-appelOffresDateCloture": (
                "2099-05-01T12:00:00Z"
            ),
            "gsinDescription-nibsDescription-eng": "",
            "unspscDescription-eng": "",
            "noticeURL-URLavis-eng": "",
            "tenderDescription-descriptionAppelOffres-eng": (
                "Electrical panel replacement."
            ),
        }
    ),
    row(
        **{
            "title-titre-eng": "Bridge Construction in Gatineau",
            "referenceNumber-numeroReference": "cb-501-QC",
            "regionsOfDelivery-regionsLivraison-eng": "*Quebec (except NCR)",
        }
    ),
    row(
        **{
            "title-titre-eng": "Bridge Construction in Victoria",
            "referenceNumber-numeroReference": "cb-502-BC",
            "regionsOfDelivery-regionsLivraison-eng": "*British Columbia",
        }
    ),
    row(
        **{
            "title-titre-eng": "Canada-wide Bridge Construction",
            "referenceNumber-numeroReference": "cb-503-CANADA",
            "regionsOfDelivery-regionsLivraison-eng": "*Canada",
        }
    ),
    row(
        **{
            "title-titre-eng": "Ottawa Federal Building Roof Replacement",
            "referenceNumber-numeroReference": "cb-504-NCR",
            "regionsOfDelivery-regionsLivraison-eng": (
                "*National Capital Region (NCR)"
            ),
            "noticeURL-URLavis-eng": "",
            "tenderDescription-descriptionAppelOffres-eng": "Roof replacement.",
        }
    ),
    row(
        **{
            "title-titre-eng": "Concrete Slab Supply",
            "referenceNumber-numeroReference": "cb-505-GOODS",
            "procurementCategory-categorieApprovisionnement": "*GD",
        }
    ),
    row(
        **{
            "title-titre-eng": "Roof Inspection Services",
            "referenceNumber-numeroReference": "cb-506-SERVICES",
            "procurementCategory-categorieApprovisionnement": "*SRV",
        }
    ),
    row(
        **{
            "title-titre-eng": "Closed Asphalt Paving",
            "referenceNumber-numeroReference": "cb-507-CLOSED",
            "tenderStatus-appelOffresStatut-eng": "Closed",
        }
    ),
    row(
        **{
            "title-titre-eng": "Past Asphalt Paving",
            "referenceNumber-numeroReference": "cb-508-PAST",
            "tenderClosingDate-appelOffresDateCloture": (
                "2020-01-15T14:00:00"
            ),
        }
    ),
]
FIXTURE = make_csv(ROWS)
PORTALS = json.loads(
    (Path(__file__).parent.parent / "portals.json").read_text()
)
PORTAL = next(
    portal for portal in PORTALS["portals"] if portal["name"] == "CanadaBuys"
)


class FakeResponse:
    status_code = 200

    def __init__(self, content):
        self.content = content


class FakeClient:
    def __init__(self, content=FIXTURE):
        self.content = content
        self.calls = []

    def get(self, url, timeout=None):
        self.calls.append((url, timeout))
        return FakeResponse(self.content)


def test_fixture_has_bom_and_verified_headers():
    assert FIXTURE.startswith(b"\xef\xbb\xbf")
    reader = csv.DictReader(
        io.StringIO(FIXTURE.decode("utf-8-sig"), newline="")
    )
    assert reader.fieldnames == HEADERS
    assert "title-titre-eng" in reader.fieldnames
    assert "tenderClosingDate-appelOffresDateCloture" in reader.fieldnames
    assert "regionsOfDelivery-regionsLivraison-eng" in reader.fieldnames


def test_fetch_includes_open_ontario_construction_rows():
    client = FakeClient()
    bids, errors = adapters.fetch_canadabuys_csv(PORTAL, client=client)
    assert errors == []
    assert [bid.title for bid in bids] == [
        "Asphalt Paving and Storm Sewer Rehabilitation",
        "Roof Membrane Replacement",
        "Concrete Loading Dock Repairs",
        "Construction Consulting Services",
        "Electrical Panel Upgrade",
        "Ottawa Federal Building Roof Replacement",
    ]
    assert len(client.calls) == 1
    assert client.calls[0] == (CSV_URL, adapters.CANADABUYS_TIMEOUT)

    paving = bids[0]
    assert paving.portal == "CanadaBuys"
    assert paving.region == "ontario_federal"
    assert paving.bid_id == "cb-101-10000001"
    assert paving.bid_number == "RFP-101"
    assert paving.status == "Open"
    assert paving.closing_at == "2099-01-15T19:00:00Z"
    assert paving.closing_text == "2099-01-15T14:00:00"
    assert paving.url == (
        "https://canadabuys.canada.ca/en/tender-opportunities/"
        "tender-notice/cb-101-10000001"
    )
    assert paving.classification == "Construction"
    assert paving.bid_type == "Request for Tenders"
    assert paving.categories == "Asphalt paving; Paving services"
    assert paving.description.endswith("...")
    assert len(paving.description) <= adapters.CANADABUYS_DESCRIPTION_LIMIT
    assert "  " not in paving.description

    roof = bids[1]
    assert roof.closing_at == "2099-02-01T20:00:00Z"
    assert roof.url == (
        "https://canadabuys.canada.ca/en/tender-opportunities/"
        "tender-notice/ws-201-roof"
    )
    assert roof.bid_type == "Competitive - Open bidding"
    assert roof.categories == "Roofing membrane; Roofing services"
    assert roof.description == "Roof replacement Second line & details"

    ncr = bids[5]
    assert ncr.bid_id == "cb-504-NCR"
    assert ncr.url == (
        "https://canadabuys.canada.ca/en/tender-opportunities/"
        "tender-notice/cb-504-ncr"
    )

    concrete = bids[2]
    assert concrete.closing_at == "2099-03-02T04:59:59Z"
    assert concrete.url == (
        "https://canadabuys.canada.ca/en/tender-opportunities/"
        "tender-notice/cb-301-concrete"
    )
    assert concrete.closing_text == "2099-03-01"

    electrical = bids[4]
    assert electrical.bid_id == "RFP-501"
    assert electrical.bid_number == "RFP-501"
    assert electrical.url == (
        "https://canadabuys.canada.ca/en/tender-opportunities/"
        "tender-notice/rfp-501"
    )


def test_fetch_excludes_non_region_non_construction_closed_and_past():
    bids, errors = adapters.fetch_canadabuys_csv(
        PORTAL, client=FakeClient()
    )
    assert errors == []
    identifiers = {bid.bid_id for bid in bids}
    for excluded in (
        "cb-501-QC",
        "cb-502-BC",
        "cb-503-CANADA",
        "cb-505-GOODS",
        "cb-506-SERVICES",
        "cb-507-CLOSED",
        "cb-508-PAST",
    ):
        assert excluded not in identifiers


def fetch_titles(rows):
    portal = dict(PORTAL)
    portal["filters"] = dict(PORTAL["filters"])
    bids, errors = adapters.fetch_canadabuys_csv(
        portal, client=FakeClient(make_csv(rows))
    )
    assert errors == []
    return [bid.title for bid in bids]


def test_city_only_delivery_regions_match_ontario():
    titles = fetch_titles(
        [
            row(
                **{
                    "title-titre-eng": "Kingston Roof Replacement",
                    "referenceNumber-numeroReference": "cb-KING",
                    "regionsOfDelivery-regionsLivraison-eng": "*Kingston",
                }
            ),
            row(
                **{
                    "title-titre-eng": "Ottawa Paving",
                    "referenceNumber-numeroReference": "cb-OTT",
                    "regionsOfDelivery-regionsLivraison-eng": "*Ottawa",
                }
            ),
            row(
                **{
                    "title-titre-eng": "London Concrete Repair",
                    "referenceNumber-numeroReference": "cb-LON",
                    "regionsOfDelivery-regionsLivraison-eng": "*London",
                }
            ),
            row(
                **{
                    "title-titre-eng": "Montreal Bridge Construction",
                    "referenceNumber-numeroReference": "cb-MTL",
                    "regionsOfDelivery-regionsLivraison-eng": "*Montreal",
                }
            ),
            row(
                **{
                    "title-titre-eng": "Quebec Bridge Construction",
                    "referenceNumber-numeroReference": "cb-QC",
                    "regionsOfDelivery-regionsLivraison-eng": "*Quebec (except NCR)",
                }
            ),
        ]
    )
    assert titles == [
        "Kingston Roof Replacement",
        "Ottawa Paving",
        "London Concrete Repair",
    ]


def test_ncr_only_includes_ottawa_and_excludes_gatineau_or_yukon():
    titles = fetch_titles(
        [
            row(
                **{
                    "title-titre-eng": "Ottawa Federal Building Roof Replacement",
                    "referenceNumber-numeroReference": "cb-NCR-OTT",
                    "regionsOfDelivery-regionsLivraison-eng": (
                        "*National Capital Region (NCR)"
                    ),
                }
            ),
            row(
                **{
                    "title-titre-eng": "Facility Repairs, ON",
                    "referenceNumber-numeroReference": "cb-NCR-ON",
                    "regionsOfDelivery-regionsLivraison-eng": (
                        "*National Capital Region (NCR)"
                    ),
                }
            ),
            row(
                **{
                    "title-titre-eng": "Bridge Construction in Gatineau",
                    "referenceNumber-numeroReference": "cb-NCR-GAT",
                    "regionsOfDelivery-regionsLivraison-eng": (
                        "*National Capital Region (NCR)"
                    ),
                }
            ),
            row(
                **{
                    "title-titre-eng": "Yukon Hangar Construction",
                    "referenceNumber-numeroReference": "cb-NCR-YK",
                    "regionsOfDelivery-regionsLivraison-eng": (
                        "*National Capital Region (NCR)"
                    ),
                }
            ),
            row(
                **{
                    "title-titre-eng": "Northern Site Construction",
                    "referenceNumber-numeroReference": "cb-NCR-NORTH",
                    "regionsOfDelivery-regionsLivraison-eng": (
                        "*National Capital Region (NCR)"
                    ),
                    "tenderDescription-descriptionAppelOffres-eng": (
                        "Work at Whitehorse, Yukon."
                    ),
                }
            ),
        ]
    )
    assert titles == [
        "Ottawa Federal Building Roof Replacement",
        "Facility Repairs, ON",
    ]


def test_blank_region_dcc_ontario_included_and_out_of_province_excluded():
    titles = fetch_titles(
        [
            row(
                **{
                    "title-titre-eng": "Hangar Construction",
                    "referenceNumber-numeroReference": "cb-DCC-ON",
                    "regionsOfDelivery-regionsLivraison-eng": "",
                    "contractingEntityName-nomEntitContractante-eng": (
                        "Defence Construction Canada - Ontario Region"
                    ),
                }
            ),
            row(
                **{
                    "title-titre-eng": "CFB Kingston Roof Replacement",
                    "referenceNumber-numeroReference": "cb-DCC-CFB",
                    "regionsOfDelivery-regionsLivraison-eng": "",
                    "contractingEntityName-nomEntitContractante-eng": (
                        "Defence Construction Canada"
                    ),
                }
            ),
            row(
                **{
                    "title-titre-eng": "Yellowknife Hangar Construction",
                    "referenceNumber-numeroReference": "cb-DCC-YK",
                    "regionsOfDelivery-regionsLivraison-eng": "",
                    "contractingEntityName-nomEntitContractante-eng": (
                        "Defence Construction Canada - Ontario Region"
                    ),
                }
            ),
            row(
                **{
                    "title-titre-eng": "Site Servicing",
                    "referenceNumber-numeroReference": "cb-DCC-NU",
                    "regionsOfDelivery-regionsLivraison-eng": "",
                    "contractingEntityName-nomEntitContractante-eng": (
                        "Defence Construction Canada - Ontario Region"
                    ),
                    "tenderDescription-descriptionAppelOffres-eng": (
                        "Work at the Nunavut site."
                    ),
                }
            ),
            row(
                **{
                    "title-titre-eng": "Whitehorse Hangar",
                    "referenceNumber-numeroReference": "cb-DCC-WH",
                    "regionsOfDelivery-regionsLivraison-eng": "",
                    "contractingEntityName-nomEntitContractante-eng": (
                        "Defence Construction Canada - Ontario Region"
                    ),
                }
            ),
        ]
    )
    assert titles == [
        "Hangar Construction",
        "CFB Kingston Roof Replacement",
    ]


def test_limit_stops_after_matched_rows():
    client = FakeClient()
    bids, errors = adapters.fetch_canadabuys_csv(
        PORTAL, client=client, limit=2
    )
    assert errors == []
    assert [bid.title for bid in bids] == [
        "Asphalt Paving and Storm Sewer Rehabilitation",
        "Roof Membrane Replacement",
    ]
    assert len(client.calls) == 1


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("2099-01-15T14:00:00", "2099-01-15T19:00:00Z"),
        ("2099-01-15T14:00:00-05:00", "2099-01-15T19:00:00Z"),
        ("2099-01-15T14:00:00+02:00", "2099-01-15T12:00:00Z"),
        ("2099-01-15T14:00:00Z", "2099-01-15T14:00:00Z"),
        ("2099-03-01", "2099-03-02T04:59:59Z"),
        ("2099-07-01", "2099-07-02T03:59:59Z"),
        ("not a date", None),
        ("", None),
    ],
)
def test_canadabuys_closing_parsing(raw, expected):
    assert adapters.parse_canadabuys_closing(raw) == expected


def test_taxonomy_mapping_is_deterministic():
    bids, errors = adapters.fetch_canadabuys_csv(
        PORTAL, client=FakeClient()
    )
    assert errors == []
    buckets = []
    for bid in bids:
        first = taxonomy.classify(bid.title, bid.description, bid.categories)
        second = taxonomy.classify(bid.title, bid.description, bid.categories)
        assert first == second
        buckets.append(first.bucket)
    assert buckets == [
        "paving_sitework",
        "roofing_envelope",
        "concrete_masonry",
        taxonomy.OTHER,
        "electrical",
        "roofing_envelope",
    ]


def test_adapter_map_supports_all_adapter_types():
    assert set(adapters.ADAPTERS) == {
        "bidsandtenders_sitemap",
        "canadabuys_csv",
        "toronto_ckan",
        "metrolinx_merx",
    }


def test_fetch_portal_dispatches_canadabuys_adapter():
    client = FakeClient()
    bids, errors = adapters.fetch_portal(
        PORTAL, client=client, delay=0, limit=1
    )
    assert errors == []
    assert len(bids) == 1
    assert bids[0].portal == "CanadaBuys"
    assert len(client.calls) == 1


def test_fetch_portal_reports_bad_csv_status(monkeypatch):
    class NotFound(FakeClient):
        def get(self, url, timeout=None):
            self.calls.append((url, timeout))
            return type(
                "Response", (), {"status_code": 404, "content": b""}
            )()

    client = NotFound()
    bids, errors = adapters.fetch_portal(PORTAL, client=client, delay=0)
    assert bids == []
    assert errors and "CSV HTTP 404" in errors[0]
