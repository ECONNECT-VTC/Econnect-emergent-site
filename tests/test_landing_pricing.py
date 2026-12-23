import asyncio
import copy
import os
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from pathlib import Path

import pytest
from fastapi import HTTPException

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "test")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

import server
from server import (
    BookingCheckoutCreate,
    DEFAULT_FIXED_TRANSFER_FARES,
    FIXED_TRANSFER_FARES,
    LANDING_PAGE_DEFAULTS,
    PriceEstimate,
    FIXED_TRANSFER_FARES_SCHEMA_VERSION,
    _resolve_client_booking_price,
    _fixed_transfer_fare,
    build_landing_fixed_fares,
    calculate_transfer_amount,
    migrate_fixed_transfer_fares,
    render_landing_page_fares,
    save_fixed_transfer_fares,
)


ZONE_POINTS = {
    "paris": ("1 Rue de Rivoli, 75001 Paris, France", 48.8556, 2.3469, "75001"),
    "orly": ("Aéroport de Paris-Orly, 94390 Orly, France", 48.7262, 2.3652, "94390"),
    "cdg": ("Paris Charles de Gaulle CDG, Terminal 2F", 49.0097, 2.5479, "95700"),
    "beauvais": ("Aéroport Beauvais, 60000 Tillé, France", 49.4544, 2.1128, "60000"),
    "disneyland": ("Disneyland Paris, 77777 Chessy, France", 48.8674, 2.7836, "77777"),
}


def _fare(page_key, pickup_zone, dropoff_zone, category="Berline"):
    fares = build_landing_fixed_fares(LANDING_PAGE_DEFAULTS[page_key])
    pickup, pickup_lat, pickup_lng, pickup_postcode = ZONE_POINTS[pickup_zone]
    dropoff, dropoff_lat, dropoff_lng, dropoff_postcode = ZONE_POINTS[dropoff_zone]
    return _fixed_transfer_fare(
        category,
        pickup,
        dropoff,
        pickup_lat,
        pickup_lng,
        dropoff_lat,
        dropoff_lng,
        fares,
        pickup_postcode,
        dropoff_postcode,
    )


@pytest.mark.parametrize("category,expected", [("Berline", 45), ("Van", 110)])
@pytest.mark.parametrize("pickup,dropoff", [("paris", "orly"), ("orly", "paris")])
def test_paris_orly_fare_in_both_directions(pickup, dropoff, category, expected):
    assert _fare("airport", pickup, dropoff, category) == expected


@pytest.mark.parametrize("category,expected", [("Berline", 70), ("Van", 110)])
@pytest.mark.parametrize("pickup,dropoff", [("paris", "cdg"), ("cdg", "paris")])
def test_paris_cdg_fare_in_both_directions(pickup, dropoff, category, expected):
    assert _fare("airport", pickup, dropoff, category) == expected


@pytest.mark.parametrize(
    "category,expected",
    [("Green", 203.2), ("Luxe", 260), ("Berline", 260), ("Van", 235)],
)
def test_luxe_landing_uses_its_own_paris_cdg_fares(category, expected):
    assert _fare("luxe", "paris", "cdg", category) == expected


def test_luxe_landing_does_not_replace_other_landing_defaults():
    assert LANDING_PAGE_DEFAULTS["luxe"]["price_cards"][0]["price"] == "260 €"
    assert LANDING_PAGE_DEFAULTS["airport"]["price_cards"][1]["price"] == "70 €"
    assert {card["key"] for card in LANDING_PAGE_DEFAULTS["luxe"]["fleet_cards"]} == {
        "Green", "Luxe", "Berline", "Van",
    }


def test_luxe_fleet_suv_uses_prestige_price_when_read_or_saved():
    page = copy.deepcopy(LANDING_PAGE_DEFAULTS["luxe"])
    fleet_cards = {card["key"]: card for card in page["fleet_cards"]}
    fleet_cards["Luxe"]["price"] = "À partir de 312,50 €"
    fleet_cards["Berline"]["price"] = "À partir de 90 €"

    synchronized = server.synchronize_luxe_fleet_card_prices(page)

    cards = {card["key"]: card for card in synchronized["fleet_cards"]}
    assert cards["Berline"]["price"] == "À partir de 312,50 €"


def test_landing_van_price_accepts_the_admin_luggage_capacity_label():
    page = copy.deepcopy(LANDING_PAGE_DEFAULTS["luxe"])
    for card in page["price_cards"]:
        card["detail"] = card["detail"].replace("Van 7 places", "Van 8 places")
    fares = build_landing_fixed_fares(page, strict=True)
    assert fares[frozenset(("paris", "cdg"))]["Van"] == 235
    assert fares[frozenset(("paris", "cdg"))]["Luxe"] == 260
    assert fares[frozenset(("paris", "cdg"))]["Green"] == 203.2
    assert fares[frozenset(("paris", "cdg"))]["Berline"] == 260
    assert fares[frozenset(("paris", "cdg"))]["Green"] == 203.2


def test_luxe_distance_estimates_keep_prestige_and_suv_identical():
    categories = SimpleNamespace(
        find=lambda *args, **kwargs: SimpleNamespace(
            sort=lambda *args, **kwargs: SimpleNamespace(
                to_list=AsyncMock(return_value=[
                    {
                        "id": "prestige",
                        "name": "Luxe",
                        "description": "Prestige",
                        "price_per_km": 4.8,
                        "min_fare": 50,
                        "is_active": True,
                    },
                    {
                        "id": "suv",
                        "name": "Berline",
                        "description": "SUV",
                        "price_per_km": 2.5,
                        "min_fare": 40,
                        "is_active": True,
                    },
                ]),
            ),
        ),
    )
    with patch("server.db", SimpleNamespace(vehicle_categories=categories)), \
         patch("server.ensure_default_vehicle_categories", AsyncMock()), \
         patch("server.get_landing_fixed_fares", AsyncMock(return_value={})):
        estimates = asyncio.run(server.calculate_price_estimates(
            distance_km=28,
            duration_minutes=35,
            landing_page="luxe",
        ))

    by_name = {estimate.category_name: estimate for estimate in estimates}
    assert by_name["Luxe"].final_price == by_name["Berline"].final_price == 134.4


def test_luxe_landing_requires_all_four_category_prices_when_saving():
    page = copy.deepcopy(LANDING_PAGE_DEFAULTS["luxe"])
    page["price_cards"][0]["detail"] = "Van 7 places : 235 €"
    with pytest.raises(HTTPException) as error:
        build_landing_fixed_fares(page, strict=True)
    assert error.value.status_code == 422


@pytest.mark.parametrize("category,expected", [("Berline", 70), ("Van", 110)])
@pytest.mark.parametrize(
    "pickup,dropoff",
    [
        ("paris", "disneyland"),
        ("disneyland", "paris"),
        ("cdg", "disneyland"),
        ("disneyland", "cdg"),
        ("orly", "disneyland"),
        ("disneyland", "orly"),
    ],
)
def test_disney_fares_in_both_directions(pickup, dropoff, category, expected):
    assert _fare("disneyland", pickup, dropoff, category) == expected


@pytest.mark.parametrize("category,expected", [("Berline", 150), ("Van", 250)])
@pytest.mark.parametrize("pickup,dropoff", [("paris", "beauvais"), ("beauvais", "paris")])
def test_beauvais_fare_in_both_directions(pickup, dropoff, category, expected):
    assert _fare("airport", pickup, dropoff, category) == expected


def test_admin_edits_override_the_coded_defaults_for_each_landing():
    for page_key, expected_price in (("paris", 51), ("airport", 52), ("disneyland", 53)):
        edited_page = copy.deepcopy(LANDING_PAGE_DEFAULTS[page_key])
        edited_page["price_cards"][0]["price"] = f"{expected_price} €"
        fares = build_landing_fixed_fares(edited_page)
        route_key = {
            "paris": frozenset(("paris", "orly")),
            "airport": frozenset(("paris", "orly")),
            "disneyland": frozenset(("paris", "disneyland")),
        }[page_key]
        actual = fares[route_key]["Berline"]
        assert actual == expected_price


def test_one_updated_fare_is_rendered_on_every_landing_that_advertises_it():
    fares = copy.deepcopy(FIXED_TRANSFER_FARES)
    fares[frozenset(("paris", "cdg"))]["Berline"] = 73
    paris = render_landing_page_fares(LANDING_PAGE_DEFAULTS["paris"], fares)
    airport = render_landing_page_fares(LANDING_PAGE_DEFAULTS["airport"], fares)
    assert paris["price_cards"][1]["price"] == "73 €"
    assert airport["price_cards"][1]["price"] == "73 €"
    assert paris["price_cards"][1]["detail"] == "Van 7 places : 110 €"
    assert "Berline ·" not in airport["price_cards"][1]["detail"]


def test_incomplete_landing_card_is_rejected():
    edited_page = copy.deepcopy(LANDING_PAGE_DEFAULTS["paris"])
    edited_page["price_cards"][0]["detail"] = "Berline uniquement"

    with pytest.raises(HTTPException) as error:
        build_landing_fixed_fares(edited_page, strict=True)

    assert error.value.status_code == 422


def test_zero_price_is_rejected():
    edited_page = copy.deepcopy(LANDING_PAGE_DEFAULTS["paris"])
    edited_page["price_cards"][0]["price"] = "0 €"

    with pytest.raises(HTTPException) as error:
        build_landing_fixed_fares(edited_page, strict=True)

    assert error.value.status_code == 422


def test_every_advertised_route_is_a_global_fixed_route():
    advertised_routes = {
        route_key
        for page in LANDING_PAGE_DEFAULTS.values()
        for route_key in build_landing_fixed_fares(page)
    }
    assert advertised_routes.issubset(FIXED_TRANSFER_FARES)


def test_only_paris_postcodes_75001_through_75020_match_the_paris_zone():
    for district in range(1, 21):
        assert _fixed_transfer_fare(
            "Berline",
            "Adresse, Paris, France", "Terminal 2F, CDG",
            48.86, 2.35, 49.0097, 2.5479,
            FIXED_TRANSFER_FARES,
            f"750{district:02d}", "95700",
        ) == 70
    assert _fixed_transfer_fare(
        "Berline",
        "Adresse, Rungis, France", "Terminal 2F, CDG",
        48.86, 2.35, 49.0097, 2.5479,
        FIXED_TRANSFER_FARES,
        "94150", "95700",
    ) is None
    assert _fixed_transfer_fare(
        "Berline",
        "Adresse, Paris, France", "Terminal 2F, CDG",
        48.86, 2.35, 49.0097, 2.5479,
        FIXED_TRANSFER_FARES,
        "75021", "95700",
    ) is None


def test_paris_selected_without_a_postcode_uses_intramural_coordinates():
    assert _fixed_transfer_fare(
        "Comfort Classique",
        "Paris, France", "Aéroport Charles de Gaulle CDG, France",
        48.8566, 2.3522, 49.0097, 2.5479,
        FIXED_TRANSFER_FARES,
    ) == 70
    assert _fixed_transfer_fare(
        "Berline",
        "Boulogne-Billancourt, France", "Aéroport Charles de Gaulle CDG, France",
        48.8355, 2.2410, 49.0097, 2.5479,
        FIXED_TRANSFER_FARES,
    ) is None


def test_comfort_classique_receives_the_berline_fare():
    assert _fixed_transfer_fare(
        "Comfort Classique",
        "Paris, France", "Disneyland Paris, France",
        48.8566, 2.3522, 48.8674, 2.7836,
        FIXED_TRANSFER_FARES,
    ) == 70


@pytest.mark.parametrize(
    "postcode,lat,lng",
    [
        ("95700", 49.0060, 2.5140),
        ("93290", 48.9530, 2.5730),
        ("77290", 49.0665, 2.6160),
        ("77990", 49.0290, 2.5800),
        ("77990", 49.0180, 2.5960),
    ],
)
def test_cdg_service_towns_receive_the_fixed_fare(postcode, lat, lng):
    assert _fixed_transfer_fare(
        "Comfort Classique",
        "Paris, France", "Zone CDG sélectionnée",
        48.8566, 2.3522, lat, lng,
        FIXED_TRANSFER_FARES,
        "75001", postcode,
    ) == 70


@pytest.mark.parametrize(
    "lat,lng",
    [
        (49.0060, 2.5140),
        (49.0290, 2.5800),
        (49.0180, 2.5960),
        (49.0665, 2.6160),
        (48.9530, 2.5730),
    ],
)
def test_cdg_service_towns_without_postcode_use_selected_coordinates(lat, lng):
    assert _fixed_transfer_fare(
        "Berline",
        "Paris, France", "Zone CDG sélectionnée",
        48.8566, 2.3522, lat, lng,
        FIXED_TRANSFER_FARES,
    ) == 70


def test_route_outside_the_grid_keeps_distance_pricing():
    fixed_fare = _fixed_transfer_fare(
        "Berline",
        "10 Avenue du Général de Gaulle, Versailles", "Terminal 2F, CDG",
        48.796, 2.125, 49.0097, 2.5479,
        FIXED_TRANSFER_FARES,
        "78000", "95700",
    )
    base, final, minimum = calculate_transfer_amount(
        34, {"price_per_km": 2.5, "min_fare": 25}, fixed_fare
    )
    assert fixed_fare is None
    assert (base, final, minimum) == (85, 85, 25)


def test_checkout_replaces_the_client_price_with_the_current_fixed_fare():
    booking = BookingCheckoutCreate(
        pickup_address="1 Rue de Rivoli, 75001 Paris, France",
        dropoff_address="Aéroport Charles de Gaulle, Terminal 2F, 95700",
        pickup_lat=48.8556,
        pickup_lng=2.3469,
        dropoff_lat=49.0097,
        dropoff_lng=2.5479,
        pickup_postcode="75001",
        dropoff_postcode="95700",
        pickup_date="20/06/2027",
        pickup_time="10:30",
        transfer_type="simple",
        vehicle_category_id="berline",
        distance_km=30,
        duration_minutes=40,
        estimated_price=75,
    )
    estimate = PriceEstimate(
        category_id="berline",
        category_name="Berline",
        distance_km=30,
        duration_minutes=40,
        base_price=75,
        final_price=70,
        min_fare=25,
        price_per_km=2.5,
        pricing_basis="fixed",
    )
    with patch("server.get_fixed_transfer_fares", AsyncMock(return_value=FIXED_TRANSFER_FARES)), \
         patch("server.calculate_price_estimates", AsyncMock(return_value=[estimate])):
        resolved = asyncio.run(_resolve_client_booking_price(booking))
    assert resolved == 70


def test_old_fare_schema_is_migrated_once_to_the_validated_grid():
    fake_db = type("DB", (), {})()
    fake_db.fixed_transfer_fares = type("Collection", (), {})()
    fake_db.fixed_transfer_fares.find_one = AsyncMock(
        return_value={"schema_version": FIXED_TRANSFER_FARES_SCHEMA_VERSION - 1}
    )
    with patch("server.db", fake_db), \
         patch("server.save_fixed_transfer_fares", AsyncMock()) as save:
        asyncio.run(migrate_fixed_transfer_fares())
    save.assert_awaited_once_with(DEFAULT_FIXED_TRANSFER_FARES)


def test_current_fare_schema_keeps_admin_changes():
    fake_db = type("DB", (), {})()
    fake_db.fixed_transfer_fares = type("Collection", (), {})()
    fake_db.fixed_transfer_fares.find_one = AsyncMock(
        return_value={"schema_version": FIXED_TRANSFER_FARES_SCHEMA_VERSION}
    )
    with patch("server.db", fake_db), \
         patch("server.save_fixed_transfer_fares", AsyncMock()) as save:
        asyncio.run(migrate_fixed_transfer_fares())
    save.assert_not_awaited()


def test_future_admin_saves_are_schema_versioned():
    collection = type("Collection", (), {})()
    collection.update_one = AsyncMock()
    fake_db = type("DB", (), {})()
    fake_db.fixed_transfer_fares = collection
    with patch("server.db", fake_db):
        asyncio.run(save_fixed_transfer_fares(DEFAULT_FIXED_TRANSFER_FARES))
    document = collection.update_one.await_args.args[1]["$set"]
    assert document["schema_version"] == FIXED_TRANSFER_FARES_SCHEMA_VERSION
