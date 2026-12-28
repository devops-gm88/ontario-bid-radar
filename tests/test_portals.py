"""Portal configuration schema and coverage tests."""

import json
from pathlib import Path

import radar

PORTALS = Path(__file__).parent.parent / "portals.json"
CANADABUYS_URL = (
    "https://canadabuys.canada.ca/opendata/pub/"
    "openTenderNotice-ouvertAvisAppelOffres.csv"
)
TORONTO_URL = "https://ckan0.cf.opendata.inter.prod-toronto.ca"
METROLINX_URL = "https://www.metrolinx.merx.com"

EXPECTED = {
    "toronto": {
        "Toronto": TORONTO_URL,
    },
    "halton": {
        "Oakville": "oakville",
        "Burlington": "burlington",
        "Halton Region": "haltonregion",
        "Milton": "milton",
        "Halton Hills": "haltonhills",
    },
    "peel": {
        "Mississauga": "mississauga",
        "Brampton": "brampton",
        "Peel Region": "peelregion",
        "Caledon": "caledon",
    },
    "hamilton": {
        "Hamilton": "hamilton",
    },
    "york": {
        "York Region": "york",
        "Vaughan": "vaughan",
        "Markham": "markham",
        "Richmond Hill": "richmondhill",
        "Newmarket": "newmarket",
        "Aurora": "aurora",
        "Georgina": "georgina",
        "King": "king",
        "East Gwillimbury": "eastgwillimbury",
    },
    "durham": {
        "Durham Region": "durham",
        "Oshawa": "oshawa",
        "Whitby": "whitby",
        "Ajax": "ajax",
        "Pickering": "pickering",
        "Clarington": "clarington",
        "Scugog": "scugog",
        "Uxbridge": "uxbridge",
    },
    "waterloo_wellington": {
        "Guelph": "guelph",
        "Region of Waterloo": "regionofwaterloo",
        "Kitchener": "kitchener",
        "Waterloo": "waterloo",
        "Wellington County": "wellington",
    },
    "niagara": {
        "Niagara Region": "niagararegion",
        "St. Catharines": "stcatharines",
        "Niagara Falls": "niagarafalls",
        "Welland": "welland",
        "Port Colborne": "portcolborne",
        "Lincoln": "lincoln",
        "Grimsby": "grimsby",
        "Fort Erie": "forterie",
        "Pelham": "pelham",
    },
    "simcoe": {
        "Barrie": "barrie",
        "Innisfil": "innisfil",
        "Orillia": "orillia",
        "Wasaga Beach": "wasagabeach",
        "Midland": "midland",
        "New Tecumseth": "newtecumseth",
    },
    "other_ontario": {
        "London": "london",
        "Brantford": "brantford",
        "Greater Sudbury": "greatersudbury",
        "Thunder Bay": "thunderbay",
        "Belleville": "belleville",
        "Sarnia": "sarnia",
        "Sault Ste. Marie": "saultstemarie",
        "Cornwall": "cornwall",
        "Chatham-Kent": "chatham-kent",
        "Kawartha Lakes": "kawarthalakes",
        "Haldimand County": "haldimandcounty",
        "Oxford County": "oxfordcounty",
        "Dufferin County": "dufferincounty",
        "Timmins": "timmins",
        "Stratford": "stratford",
        "Owen Sound": "owensound",
        "Orangeville": "orangeville",
        "St. Thomas": "stthomas",
        "Perth County": "perthcounty",
        "Middlesex County": "middlesex",
        "Elgin County": "elgincounty",
        "District of Muskoka": "muskoka",
        "Cobourg": "cobourg",
        "Port Hope": "porthope",
    },
    "ontario_transit": {
        "Metrolinx": METROLINX_URL,
    },
    "ontario_federal": {
        "CanadaBuys": CANADABUYS_URL,
    },
}


def load() -> dict:
    return json.loads(PORTALS.read_text())


def test_portals_schema_and_region_keys():
    data = load()
    assert data["version"] == 1
    assert data["verified_on"] == "2026-12-17"
    assert set(data["adapter_notes"]) == {
        "bidsandtenders_sitemap",
        "canadabuys_csv",
        "toronto_ckan",
        "metrolinx_merx",
    }
    portals = data["portals"]
    assert len(portals) == 74
    assert len(EXPECTED) == 12
    assert {portal["region"] for portal in portals} == set(EXPECTED)
    assert set(radar.REGION_LABELS) == set(EXPECTED) | {"all"}
    for portal in portals:
        base_keys = {
            "name", "region", "url", "adapter", "enabled"
        }
        if portal["name"] == "CanadaBuys":
            assert set(portal) == base_keys | {"filters", "portal_url"}
            assert portal["region"] == "ontario_federal"
            assert portal["adapter"] == "canadabuys_csv"
            assert portal["url"] == CANADABUYS_URL
            assert portal["portal_url"] == (
                "https://canadabuys.canada.ca/en/tender-opportunities"
            )
            filters = portal["filters"]
            assert filters["region_contains"] == "Ontario"
            assert filters["categories"] == ["CNST", "Construction"]
            for city in ("Ottawa", "Kingston", "London", "Toronto"):
                assert city in filters["ontario_cities"]
            assert filters["ncr_region_contains"] == [
                "National Capital Region (NCR)"
            ]
            assert "Ottawa" in filters["ncr_text_contains"]
            assert "Gatineau" in filters["ncr_exclude_contains"]
            assert "Yukon" in filters["out_of_province_contains"]
            assert "Ontario Region" in filters["blank_region_entity_contains"]
            assert "CFB Kingston" in filters["blank_region_title_contains"]
        elif portal["name"] == "Toronto":
            assert set(portal) == base_keys | {"portal_url"}
            assert portal["region"] == "toronto"
            assert portal["adapter"] == "toronto_ckan"
            assert portal["url"] == TORONTO_URL
            assert portal["portal_url"].startswith("https://www.toronto.ca/")
        elif portal["name"] == "Metrolinx":
            assert set(portal) == base_keys | {"portal_url"}
            assert portal["region"] == "ontario_transit"
            assert portal["adapter"] == "metrolinx_merx"
            assert portal["url"] == METROLINX_URL
            assert portal["portal_url"].startswith(
                "https://www.metrolinx.merx.com/public/solicitations"
            )
        else:
            assert set(portal) == base_keys
            assert portal["adapter"] == "bidsandtenders_sitemap"
            assert portal["url"].startswith("https://")
            assert portal["url"].endswith(".bidsandtenders.ca")
        assert isinstance(portal["name"], str) and portal["name"]
        assert portal["enabled"] is True
    names = [portal["name"] for portal in portals]
    urls = [portal["url"] for portal in portals]
    assert len(names) == len(set(names))
    assert len(urls) == len(set(urls))
    assert sum(
        portal["adapter"] == "bidsandtenders_sitemap" for portal in portals
    ) == 71


def test_portals_exact_names_and_urls():
    portals = load()["portals"]
    actual = {
        (portal["region"], portal["name"]): portal["url"] for portal in portals
    }
    expected = {
        (region, name): slug if slug.startswith("https://")
        else f"https://{slug}.bidsandtenders.ca"
        for region, entries in EXPECTED.items()
        for name, slug in entries.items()
    }
    assert actual == expected
