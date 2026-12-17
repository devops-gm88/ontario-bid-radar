"""Portal configuration schema and coverage tests."""

import json
from pathlib import Path

import radar

PORTALS = Path(__file__).parent.parent / "portals.json"
CANADABUYS_URL = (
    "https://canadabuys.canada.ca/opendata/pub/"
    "openTenderNotice-ouvertAvisAppelOffres.csv"
)

EXPECTED = {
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
    },
    "durham": {
        "Durham Region": "durham",
        "Oshawa": "oshawa",
        "Whitby": "whitby",
        "Ajax": "ajax",
        "Pickering": "pickering",
        "Clarington": "clarington",
    },
    "waterloo_wellington": {
        "Guelph": "guelph",
        "Region of Waterloo": "regionofwaterloo",
        "Kitchener": "kitchener",
        "Waterloo": "waterloo",
    },
    "niagara": {
        "Niagara Region": "niagararegion",
        "St. Catharines": "stcatharines",
        "Niagara Falls": "niagarafalls",
        "Welland": "welland",
    },
    "simcoe": {
        "Barrie": "barrie",
        "Innisfil": "innisfil",
    },
    "other_ontario": {
        "London": "london",
        "Brantford": "brantford",
        "Greater Sudbury": "greatersudbury",
        "Thunder Bay": "thunderbay",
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
    assert data["verified_on"] == "2026-12-16"
    assert set(data["adapter_notes"]) == {
        "bidsandtenders_sitemap", "canadabuys_csv"
    }
    portals = data["portals"]
    assert len(portals) == 38
    assert {portal["region"] for portal in portals} == set(EXPECTED)
    assert set(radar.REGION_LABELS) == set(EXPECTED) | {"all"}
    for portal in portals:
        base_keys = {
            "name", "region", "url", "adapter", "enabled"
        }
        if portal["name"] == "CanadaBuys":
            assert set(portal) == base_keys | {"filters"}
            assert portal["region"] == "ontario_federal"
            assert portal["adapter"] == "canadabuys_csv"
            assert portal["url"] == CANADABUYS_URL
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
