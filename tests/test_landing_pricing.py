import copy
import os
import sys
from pathlib import Path

import pytest
from fastapi import HTTPException

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "test")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from server import (
    FIXED_TRANSFER_FARES,
    LANDING_PAGE_DEFAULTS,
    _fixed_transfer_fare,
    build_landing_fixed_fares,
)


def _fare(page_key, pickup, dropoff, category="Berline"):
    fares = build_landing_fixed_fares(LANDING_PAGE_DEFAULTS[page_key])
    return _fixed_transfer_fare(
        category,
        pickup,
        dropoff,
        None,
        None,
        None,
        None,
        fares,
    )


def test_each_landing_pricing_card_drives_the_estimate():
    assert _fare("paris", "Paris, France", "Aéroport de Paris-Orly") == 45
    assert _fare("paris", "Paris, France", "Paris Charles de Gaulle CDG") == 60
    assert _fare("paris", "Paris, France", "Disneyland Paris") == 70

    assert _fare("airport", "Paris, France", "Aéroport de Paris-Orly") == 45
    assert _fare("airport", "Paris, France", "Roissy Charles de Gaulle") == 60
    assert _fare("airport", "Paris, France", "Aéroport Beauvais") == 180

    assert _fare("disneyland", "Disneyland Paris", "Paris, France") == 70
    assert _fare("disneyland", "Disneyland Paris", "Roissy CDG", "Van") == 110
    assert _fare("disneyland", "Orly", "Disneyland Paris", "Van") == 110


def test_admin_edits_override_the_coded_defaults_for_each_landing():
    for page_key, expected_price in (("paris", 51), ("airport", 52), ("disneyland", 53)):
        edited_page = copy.deepcopy(LANDING_PAGE_DEFAULTS[page_key])
        edited_page["price_cards"][0]["price"] = f"{expected_price} €"
        fares = build_landing_fixed_fares(edited_page)
        route = edited_page["price_cards"][0]["route"]
        pickup, dropoff = [part.strip() for part in route.split("↔")]
        actual = _fixed_transfer_fare(
            "Berline",
            pickup,
            dropoff,
            None,
            None,
            None,
            None,
            fares,
        )
        assert actual == expected_price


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
