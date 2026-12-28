"""Trade classification tests: deterministic buckets and clean non trade filtering."""

import pytest

import taxonomy


@pytest.mark.parametrize(
    "title,expected",
    [
        ("Asphalt Resurfacing Program on Various Roads", "paving_sitework"),
        ("Municipal Road Rehabilitation and Crack Sealing", "paving_sitework"),
        ("Sidewalk Curb and Boulevards Restoration", "paving_sitework"),
        ("Concrete Foundation Repair and Rebar Replacement", "concrete_masonry"),
        ("Precast Block Wall Restoration", "concrete_masonry"),
        ("HVAC Boiler and Chiller Replacement", "mechanical_hvac"),
        ("Plumbing Fixture and Sprinkler System Upgrades", "mechanical_hvac"),
        ("LED Lighting Retrofit and Switchgear Replacement", "electrical"),
        ("Fire Alarm System Upgrade at Community Centre", "electrical"),
        ("Roof Membrane Replacement", "roofing_envelope"),
        ("Window and Building Envelope Waterproofing", "roofing_envelope"),
        ("Snow Removal and Salting Services", "landscaping_snow"),
        ("Grass Cutting and Turf Maintenance", "landscaping_snow"),
        ("Janitorial Cleaning Services", "janitorial_facilities"),
        ("Washroom and Floor Care Cleaning Contract", "janitorial_facilities"),
        ("Community Centre Renovation and Fit Out", "gc_renovations"),
        ("Arena Retrofit Construction Management", "gc_renovations"),
        ("Enterprise Storage Refresh", taxonomy.OTHER),
        ("Cybersecurity Consulting Services", taxonomy.OTHER),
        ("Human Resources Recruitment and Staffing Services", taxonomy.OTHER),
        ("Legal Services Retainer", taxonomy.OTHER),
        ("Insurance Brokerage Services", taxonomy.OTHER),
    ],
)
def test_title_bucket(title, expected):
    assert taxonomy.classify(title).bucket == expected


def test_pumping_station_does_not_force_mechanical_hvac():
    prequalification = taxonomy.classify(
        "Request for Pre-Qualification for Halton Hills No. 4 Wastewater "
        "Pumping Station Category 1: General Contractor"
    )
    assert prequalification.bucket == "gc_renovations"
    cleaning = taxonomy.classify("Stormwater Pumping Station Wet Well Cleaning")
    assert cleaning.bucket != "mechanical_hvac"


def test_empty_input_is_other():
    result = taxonomy.classify("", "", "")
    assert result.bucket == taxonomy.OTHER
    assert result.trade is False
    assert result.score == 0


def test_description_alone_needs_three_confirming_phrases():
    weak = taxonomy.classify("Annual Scheduled Works", "Includes asphalt paving and sidewalk work")
    assert weak.bucket == taxonomy.OTHER
    strong = taxonomy.classify(
        "Annual Scheduled Works",
        "Includes asphalt paving, crack sealing and storm sewer repairs",
    )
    assert strong.bucket == "paving_sitework"
    assert "asphalt" in strong.matched


def test_non_trade_beats_weak_trade_language():
    result = taxonomy.classify(
        "Engineering Services for Road Study",
        "The study reviews asphalt pavement condition across the network.",
    )
    assert result.bucket == taxonomy.OTHER
    assert result.trade is False


def test_categories_layer_weighs_less_than_title():
    title_wins = taxonomy.classify(
        "Roof Membrane Replacement", "", "Snow Removal and Salting"
    )
    assert title_wins.bucket == "roofing_envelope"
    categories_only = taxonomy.classify(
        "Supply and Delivery of Material", "", "Roads Snow Removal"
    )
    assert categories_only.bucket == taxonomy.OTHER


def test_classification_is_deterministic():
    args = ("Roof Membrane Replacement", "roof and flashing works", "Roofing")
    first = taxonomy.classify(*args)
    for _ in range(20):
        assert taxonomy.classify(*args) == first


def test_bucket_labels_cover_all_buckets():
    for bucket in (*taxonomy.BUCKETS, taxonomy.OTHER):
        assert taxonomy.bucket_label(bucket) != bucket
    assert taxonomy.LABELS[taxonomy.OTHER].startswith("Non trade")


def test_noisy_commodity_categories_do_not_create_trades():
    assert (
        taxonomy.classify(
            "Tender for Supply and Delivery of Sports Field Marking Paint",
            "",
            "Building Operation Supplies and Equipment Lighting Electrical Janitorial",
        ).bucket
        == taxonomy.OTHER
    )
    assert (
        taxonomy.classify(
            "Supply and Delivery of Two Battery Electric Buses",
            "",
            "Transit Capital Bus",
        ).bucket
        == taxonomy.OTHER
    )
    assert (
        taxonomy.classify("Station Workwear", "", "Clothing and Uniform Dry Cleaning")
        .bucket
        == taxonomy.OTHER
    )


def test_category_blob_cannot_create_a_trade_on_its_own():
    siblings = (
        "Trade Services Tile and Marble Work Glass and Glazing Heating, "
        "Ventilating and Air Conditioning (HVAC) Plumbing Plastering Drywall"
    )
    assert taxonomy.classify("Trade Services Request", "", siblings).bucket == taxonomy.OTHER
    works = taxonomy.classify(
        "Concrete Slab Replacement at Works Yard", "", siblings
    )
    assert works.bucket == "concrete_masonry"


def test_guard_services_stay_non_trade():
    result = taxonomy.classify(
        "Third Party Security Guard Services for City Wide Patrols",
        "guard services across city facilities",
        "Consulting Services Professional Services",
    )
    assert result.bucket == taxonomy.OTHER


def test_word_boundaries_avoid_false_positives():
    result = taxonomy.classify("Catering Services")
    assert result.bucket == taxonomy.OTHER
    result = taxonomy.classify("Testing of Ductile Watermain")
    assert result.bucket == "paving_sitework"


def test_supply_only_tenders_are_filtered():
    for title in (
        "Supply of De-Icing Material",
        "Supply and Delivery of Custodial Supplies",
        "Supply and Delivery of Mixed Concrete",
        "Supply Only of HVAC Filters",
    ):
        result = taxonomy.classify(title)
        assert result.bucket == taxonomy.OTHER, title
        assert result.trade is False, title
        assert result.suppressed_by, title


def test_supply_with_installation_stays_trade():
    result = taxonomy.classify(
        "Supply and Delivery of Asphalt Pavement with Installation"
    )
    assert result.bucket == "paving_sitework"
    assert result.trade is True
    assert result.suppressed_by == ""


def test_description_alone_cannot_cancel_a_negative_signal():
    result = taxonomy.classify(
        "Supply and Delivery of Fire Alarm Panels",
        "Includes installation of each panel and wiring.",
    )
    assert result.bucket == taxonomy.OTHER
    assert result.suppressed_by == "supply and delivery"


def test_goods_description_mentioning_repairs_stays_filtered():
    result = taxonomy.classify(
        "Supply and Delivery of Small Landscaping Equipment",
        "The contract provides access to equipment, batteries, chargers, "
        "accessories, warranty support, repairs and technical services.",
    )
    assert result.bucket == taxonomy.OTHER
    assert result.trade is False
    assert result.suppressed_by == "supply and delivery"


def test_study_only_tenders_are_filtered():
    for title in (
        "Management Strategy for Snow Removal Services",
        "Feasibility Study for a New Transit Terminal",
        "Facilities Strategic Plan and Space Study",
    ):
        result = taxonomy.classify(title)
        assert result.bucket == taxonomy.OTHER, title
        assert result.trade is False, title
    suppressed = taxonomy.classify(
        "Management Strategy for Snow Removal Services"
    )
    assert suppressed.suppressed_by == "management strategy"


def test_study_paired_with_installation_stays_trade():
    result = taxonomy.classify(
        "Management Strategy and Installation of Fire Alarm Systems"
    )
    assert result.bucket == "electrical"
    assert result.trade is True
    assert result.suppressed_by == ""


def test_negative_signal_names_the_suppressed_trade():
    result = taxonomy.classify("Supply and Delivery of Asphalt Pavement")
    assert result.bucket == taxonomy.OTHER
    assert result.suppressed_by == "supply and delivery"
    assert result.runner_up == "paving_sitework"
    assert result.matched == ("supply and delivery",)


def test_categories_cannot_cancel_a_negative_signal():
    result = taxonomy.classify(
        "Supply and Delivery of Mixed Concrete", "", "Construction Services"
    )
    assert result.bucket == taxonomy.OTHER
    assert result.suppressed_by == "supply and delivery"

@pytest.mark.parametrize(
    "title,expected",
    [
        (
            "Peel Region: Construction Services for Sanitary Sewers and "
            "Watermains on Coleraine Drive, Emil Kolb Parkway and King Street "
            "in the Town of Caledon, Projects 24-1190 and 24-2196",
            "paving_sitework",
        ),
        (
            "Durham Region: Preventative maintenance inspections and repair "
            "services for boilers and chillers at various facilities in the "
            "Regional Municipality of Durham",
            "mechanical_hvac",
        ),
        (
            "York Region: Microsurfacing Various Locations in the City of Vaughan",
            "paving_sitework",
        ),
        (
            "York Region: Culvert Removal and Replacement at Various Locations "
            "in the Region of York",
            "paving_sitework",
        ),
        (
            "Caledon: Supply and Installation of Chain Link Fence",
            "landscaping_snow",
        ),
    ],
)
def test_real_ontario_titles_match_construction_trades(title, expected):
    result = taxonomy.classify(title)
    assert result.bucket == expected, title
    assert result.trade is True, title


@pytest.mark.parametrize(
    "title",
    [
        "Vaughan: McNaughton Wastewater Municipal Class EA",
        (
            "Peel Region: SUBSURFACE UTILITY ENGINEERING (SUE) INVESTIGATION "
            "FOR WATERMAIN EXTENSION ON LAKESHORE RD E, CITY OF MISSISSAUGA, "
            "PROJECT 22-1125"
        ),
        (
            "Peel Region: Subsurface Utility Engineering (SUE) Investigation "
            "for the Flow Central Brampton Program Water and Wastewater State "
            "Of Good Repair (SOGR), Package B"
        ),
        "Halton Region: Pre-Purchase of Diesel Engine Driven Generator Set",
    ],
)
def test_real_consulting_and_prepurchase_titles_stay_non_trade(title):
    result = taxonomy.classify(title)
    assert result.bucket == taxonomy.OTHER, title
    assert result.trade is False, title


def test_prepurchase_generator_reports_supply_suppression():
    result = taxonomy.classify(
        "Halton Region: Pre-Purchase of Diesel Engine Driven Generator Set"
    )
    assert result.suppressed_by == "pre-purchase of"
    assert result.runner_up == "electrical"


def test_sue_investigation_is_filtered_by_non_trade_strong_signal():
    result = taxonomy.classify(
        "Peel Region: SUBSURFACE UTILITY ENGINEERING (SUE) INVESTIGATION "
        "FOR WATERMAIN EXTENSION ON LAKESHORE RD E, CITY OF MISSISSAUGA, "
        "PROJECT 22-1125"
    )
    assert result.bucket == taxonomy.OTHER
    assert "subsurface utility engineering" in result.matched


@pytest.mark.parametrize(
    "title,expected",
    [
        (
            "Jordan Research Farm Building 30 Retrofit",
            "gc_renovations",
        ),
        (
            "Westlake Hall Sanitary and Stormwater Drains Replacement",
            "paving_sitework",
        ),
        ("Office Fit-up - Phase II", "gc_renovations"),
    ],
)
def test_federal_construction_titles_classify_into_trades(title, expected):
    result = taxonomy.classify(title)
    assert result.bucket == expected, title
    assert result.trade is True, title


def test_safety_repairs_meaford_uses_concrete_deck_and_parapet():
    result = taxonomy.classify(
        "Safety Repairs - Meaford, ON",
        "Removal and replacement of designated areas of the existing "
        "concrete deck and Parapet on the east wharf.",
    )
    assert result.bucket == "concrete_masonry"
    assert result.trade is True


def test_research_facility_name_does_not_penalize_work_title():
    result = taxonomy.classify(
        "Jordan Research Farm Building 30 Retrofit"
    )
    assert result.bucket == "gc_renovations"
    assert "research" not in result.matched


@pytest.mark.parametrize(
    "title",
    [
        "Research Study",
        "Research",
        "Jordan Research Farm Feasibility Study",
    ],
)
def test_pure_research_stays_other_non_trade(title):
    result = taxonomy.classify(title)
    assert result.bucket == taxonomy.OTHER, title
    assert result.trade is False, title


@pytest.mark.parametrize(
    "title,expected",
    [
        ("CK Hub Managed Wifi", "other_non_trade"),
        (
            "Urban Forest Management Plan & Tree Inventory",
            "other_non_trade",
        ),
        (
            "Request for Tender for Sewer Replacement including Outfall "
            "and Slope Stability",
            "paving_sitework",
        ),
        (
            "Construction Services for Streetsville GO Bus Garage "
            "BAS Replacement",
            "mechanical_hvac",
        ),
        (
            "Construction Svs for Brampton Bus Garage Parking Lot & "
            "Bus Wash Rehabilitation",
            "paving_sitework",
        ),
        (
            "Provision of Line Painting Services for Stations and "
            "Bus Rapid Transit (BRT)",
            "paving_sitework",
        ),
    ],
)
def test_wave_two_taxonomy_regressions(title, expected):
    result = taxonomy.classify(title)
    assert result.bucket == expected, title
    assert result.trade is (expected != taxonomy.OTHER), title


@pytest.mark.parametrize(
    "title,classification,categories,expected",
    [
        (
            "Vehicle Service Hoist Replacement",
            "Construction",
            "Equipment Vending Equipment Industrial/Manufacturing Food Services "
            "Trade Services Heating, Ventilating and Air Conditioning (HVAC) "
            "Plumbing Electrical Concrete Roofing and Siding",
            "mechanical_hvac",
        ),
        (
            "Supply and Installation of Radar Speed Display Signs",
            "Services Related To Goods",
            "Transit Capital Signs Design Information Technology Services "
            "Streetlight supply & maintenance",
            "electrical",
        ),
        (
            "Design, Supply and Installation of Playground Equipment,and "
            "Surfacing at Various Park",
            "Services",
            "Parks Equipment & Supplies",
            "landscaping_snow",
        ),
        (
            "Grove Street East & Johnson Street Intersection Signalization",
            "Construction",
            "Construction Infrastructure (Traffic Signalization) Roads - "
            "Maintenance, Services and Traffic Streetlight supply & maintenance",
            "electrical",
        ),
        (
            "Prequalification for General Contractors for the Construction of "
            "the New Barrie Performing Arts and Convention Centre (BPACC)",
            "Construction",
            "Construction Infrastructure Building & Renovation",
            "gc_renovations",
        ),
        (
            "Supply, Maintenance, Support and Installation Services of Audio "
            "Visual Systems for a three (3) year period",
            "Services",
            "Audio/Visual/Printing/Photography/Theatre Supplies and Equipment Services",
            "electrical",
        ),
        (
            "Open Construction Source List for ASU Toronto",
            "Construction",
            "",
            "gc_renovations",
        ),
        (
            "Tecumseh Park Lighting Project",
            "Construction",
            "Roads - Maintenance, Services and Traffic Streetlight supply & maintenance",
            "electrical",
        ),
        (
            "Prequalification - Sidewalk Trip Hazards",
            "Services",
            "Construction Roads, Bridge, Sidewalks",
            "paving_sitework",
        ),
    ],
)
def test_construction_and_installation_cases_are_rescued(
    title, classification, categories, expected
):
    result = taxonomy.classify(title, "", categories, classification)
    assert result.bucket == expected, title
    assert result.trade is True, title


@pytest.mark.parametrize(
    "title,classification,expected",
    [
        (
            "Enterprise Storage Refresh",
            "Goods",
            taxonomy.OTHER,
        ),
        (
            "Supply and Delivery of Industrial Hardware and Supplies",
            "Services",
            taxonomy.OTHER,
        ),
        (
            "Consulting Services-Lower Kerr Streetscaping-Lakeshore Road-Dorval "
            "Drive to Forsythe Street",
            "Services",
            taxonomy.OTHER,
        ),
        (
            "Supply and Delivery of Two Conventional Battery Electric Buses",
            "Goods",
            taxonomy.OTHER,
        ),
        (
            "Supply and Delivery of Four (4) New All-Wheel Drive Electric Sport "
            "Utility Vehicles (SUVs)",
            "Goods",
            taxonomy.OTHER,
        ),
        (
            "Supply and Delivery of Imagery (Ortho) and GIS (Topographic & "
            "Elevation Data) For a Three (3) year period",
            "Goods",
            taxonomy.OTHER,
        ),
        (
            "Supply And Delivery Of Various Clothing Items For Brampton "
            "Enforcement & By-Law, Animal Services, And Security Services For A "
            "Three Year Period",
            "Goods",
            taxonomy.OTHER,
        ),
        (
            "Re-tender Supply of De-icing Material",
            "Goods",
            taxonomy.OTHER,
        ),
        (
            "Manhole and Catch Basin Frames, Covers & Related Materials",
            "Goods",
            taxonomy.OTHER,
        ),
        (
            "ENGINEERING SERVICES FOR PROPOSED 1200MM WATERMAIN ON BLOOR STREET",
            "Services",
            taxonomy.OTHER,
        ),
        (
            "Consulting Services for the Design and Construction Administration "
            "of the Material Recovery Building Retrofit",
            "Services",
            taxonomy.OTHER,
        ),
        (
            "Transportation and Processing of Construction and Demolition Material",
            "Services",
            taxonomy.OTHER,
        ),
        (
            "Request for Standing Offer - Engineering Services for National Parks",
            "Construction",
            taxonomy.OTHER,
        ),
        (
            "RFSO - BUILDING CONDITION REPORTS",
            "Construction",
            taxonomy.OTHER,
        ),
        (
            "Consulting Services (Design, Contract Administration, and Site "
            "Inspection) for Y1-A2 Leslie Street Trunk Sewer Expansion",
            "Construction",
            taxonomy.OTHER,
        ),
    ],
)
def test_true_non_trade_cases_stay_filtered(title, classification, expected):
    result = taxonomy.classify(title, "", "", classification)
    assert result.bucket == expected, title
    assert result.trade is False, title


def test_construction_classification_does_not_override_supply_suppression():
    result = taxonomy.classify(
        "Supply of Primary Clarifier Mechanisms Galt WWTP", "", "", "Construction"
    )
    assert result.bucket == taxonomy.OTHER
    assert result.trade is False


def test_construction_classification_only_counts_when_portal_supplies_it():
    title = "New municipal operations depot building"
    hinted = taxonomy.classify(title, "", "", "Construction")
    plain = taxonomy.classify(title, "", "", "")
    assert hinted.bucket == "gc_renovations"
    assert hinted.trade is True
    assert plain.bucket == taxonomy.OTHER
    assert plain.trade is False


def test_noisy_category_tree_cannot_force_non_trade():
    result = taxonomy.classify(
        "Vehicle Service Hoist Replacement",
        "",
        "Equipment Vending Equipment Food Services Equipment Heavy Equipment",
        "Construction",
    )
    assert result.bucket == "mechanical_hvac"
    assert "vending" not in result.matched


def test_service_only_titles_stay_filtered_even_with_project_words():
    for title in (
        "Engineering Services for Proposed 1200MM Watermain on Bloor Street",
        "Detailed Design and Engineering Services for Mount Albert Road",
        "Contract Administration and Site Inspection Services for Tank Rehabilitation",
        "Hydrogeological Technical Services for Municipal Groundwater Resources",
    ):
        result = taxonomy.classify(title)
        assert result.bucket == taxonomy.OTHER, title
        assert result.trade is False, title


def test_additional_trade_work_in_zero_trade_portals_is_rescued():
    assert (
        taxonomy.classify("Demolition Services 340 King St East").bucket
        == "gc_renovations"
    )
    assert (
        taxonomy.classify("Catch Basin Cleaning", "", "Water and Sewer Catch Basin Cleaning")
        .bucket
        == "paving_sitework"
    )
    assert (
        taxonomy.classify(
            "Contractors for Yard Maintenance and Property Standards Services"
        ).bucket
        == "landscaping_snow"
    )
    assert (
        taxonomy.classify(
            "Tender for the Asbestos Abatement of Pipe Insulation at the Timmins "
            "Water Filtration Plant"
        ).bucket
        == "gc_renovations"
    )
    assert (
        taxonomy.classify(
            "Tender for the Supply, Delivery, Install and Commissioning of One (1) "
            "Compressor and One (1) Compressor Fill Station",
            "",
            "",
            "Goods",
        ).bucket
        == "mechanical_hvac"
    )
    assert (
        taxonomy.classify(
            "Newport Street & Shoreline Protection",
            "The City is seeking a qualified design-builder to complete the "
            "detailed design and construction for the installation of shoreline "
            "protection along the Lake Ontario shoreline.",
            "Construction Parks, Trails & Landscape Roads, Bridge, Sidewalks",
            "Services",
        ).bucket
        == "paving_sitework"
    )


@pytest.mark.parametrize(
    "title,classification,expected",
    [
        (
            "APN_Construction of Training Quarters Buildings 2 and 3, CFB Borden ON",
            "Construction",
            "gc_renovations",
        ),
        (
            "MDB Joint Intelligence Training Centre, CFB Kingston",
            "Construction",
            "gc_renovations",
        ),
        (
            "Georgetown Water Treatment Plant Laboratory and Administrative "
            "Building Upgrades",
            "Construction",
            "mechanical_hvac",
        ),
        (
            "YorkNet Fibre Network Splicing and Capital Upgrades",
            "Construction",
            "electrical",
        ),
    ],
)
def test_facility_names_do_not_trigger_service_filtering(title, classification, expected):
    result = taxonomy.classify(title, "", "", classification)
    assert result.bucket == expected, title
    assert result.trade is True, title


def test_pure_laboratory_and_network_tenders_stay_filtered():
    lab = taxonomy.classify("Laboratory Equipment Supply")
    assert lab.bucket == taxonomy.OTHER
    assert lab.trade is False
    network = taxonomy.classify("Managed Network Services")
    assert network.bucket == taxonomy.OTHER
    assert network.trade is False
