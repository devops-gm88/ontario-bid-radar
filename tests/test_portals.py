"""Portal configuration schema and coverage tests."""

import json
from pathlib import Path

import radar

PORTALS = Path(__file__).parent.parent / "portals.json"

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
}


def load() -> dict:
    return json.loads(PORTALS.read_text())


def test_portals_schema_and_region_keys():
    data = load()
    assert data["version"] == 1
    assert data["verified_on"] == "2026-12-16"
    assert set(data["adapter_notes"]) == {"bidsandtenders_sitemap"}
    portals = data["portals"]
    assert len(portals) == 37
    assert {portal["region"] for portal in portals} == set(EXPECTED)
    assert set(radar.REGION_LABELS) == set(EXPECTED) | {"all"}
    for portal in portals:
        assert set(portal) == {
            "name", "region", "url", "adapter", "enabled"
        }
        assert isinstance(portal["name"], str) and portal["name"]
        assert portal["adapter"] == "bidsandtenders_sitemap"
        assert portal["enabled"] is True
        assert portal["url"].startswith("https://")
        assert portal["url"].endswith(".bidsandtenders.ca")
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
        (region, name): f"https://{slug}.bidsandtenders.ca"
        for region, entries in EXPECTED.items()
        for name, slug in entries.items()
    }
    assert actual == expected
