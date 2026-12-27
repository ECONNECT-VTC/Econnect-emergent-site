import asyncio
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "test")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

import server


class _Cursor:
    def __init__(self, documents):
        self.documents = documents

    async def to_list(self, _limit):
        return list(self.documents)


class _VehicleCategories:
    def __init__(self, documents):
        self.documents = documents
        self.updates = []

    async def find_one(self, query, _projection=None):
        return next(
            (
                document
                for document in self.documents
                if all(document.get(key) == value for key, value in query.items())
            ),
            None,
        )

    def find(self, query, _projection=None):
        return _Cursor([
            document
            for document in self.documents
            if all(document.get(key) == value for key, value in query.items())
        ])


def _booking_document(**overrides):
    document = {
        "id": "guest-booking-1",
        "client_id": None,
        "client_name": "Jean Dupont",
        "client_email": "jean@example.com",
        "client_phone": "0612345678",
        "pickup_address": "1 Rue de Rivoli, 75001 Paris",
        "dropoff_address": "Aéroport Charles de Gaulle, 95700 Roissy",
        "pickup_date": "20/12/2027",
        "pickup_time": "10:30",
        "transfer_type": "simple",
        "vehicle_category_id": "berline",
        "vehicle_category_name": "Berline",
        "distance_km": 30,
        "duration_minutes": 40,
        "estimated_price": 70,
        "passenger_count": 1,
        "baby_seat_count": 0,
        "adult_count": 1,
        "child_count": 0,
        "infant_count": 0,
        "booster_seat_count": 0,
        "luggage_count": 2,
        "flight_number": "AF1234",
        "train_number": None,
        "status": "QUOTE_ACCEPTED",
        "payment_status": "pending",
        "payment_method": None,
        "payment_mode": "deferred",
        "created_at": "2026-12-20T00:00:00Z",
        "terms_accepted": True,
        "terms_version": "2026-11-12",
        "terms_accepted_at": "2026-12-20T00:00:00Z",
    }
    document.update(overrides)
    return document


def test_guest_booking_accepts_contact_and_transport_details_without_a_landing_key():
    booking = server.PublicBookingCreate(
        client_name="Jean Dupont",
        client_email="jean@example.com",
        client_phone="0612345678",
        pickup_address="Paris",
        dropoff_address="CDG",
        pickup_lat=48.8566,
        pickup_lng=2.3522,
        dropoff_lat=49.0097,
        dropoff_lng=2.5479,
        pickup_date="20/12/2027",
        pickup_time="10:30",
        transfer_type="simple",
        vehicle_category_id="berline",
        distance_km=30,
        duration_minutes=40,
        estimated_price=70,
        flight_number="AF1234",
        luggage_count=2,
    )
    assert booking.landing_page is None
    assert booking.flight_number == "AF1234"
    assert booking.luggage_count == 2


def test_guest_booking_preserves_admin_attribution_fields():
    booking = server.PublicBookingCreate(
        client_name="Jean Dupont",
        client_email="jean@example.com",
        client_phone="0612345678",
        pickup_address="Gagny",
        dropoff_address="Paris",
        pickup_lat=48.8833,
        pickup_lng=2.5333,
        dropoff_lat=48.8566,
        dropoff_lng=2.3522,
        pickup_date="20/12/2027",
        pickup_time="10:30",
        transfer_type="simple",
        vehicle_category_id="berline",
        landing_page="paris",
        landing_page_path="/vtc-paris",
        booking_request_type="immediat",
        utm_source="google",
        utm_campaign="paris-vtc",
        gclid="test-gclid",
    )

    document = server._build_guest_booking_doc(
        booking,
        "Berline",
        40,
        {"terms_accepted": True},
    )

    assert document["landing_page_path"] == "/vtc-paris"
    assert document["booking_request_type"] == "immediat"
    assert document["utm_source"] == "google"
    assert document["utm_campaign"] == "paris-vtc"
    assert document["gclid"] == "test-gclid"


def test_category_aliases_normalize_internal_names_and_slugs():
    assert server.normalize_category_name("comfort-classique") == "Berline"
    assert server.normalize_category_name("confort_classique") == "Berline"
    assert server.normalize_category_name("comfort-premium") == "Green"
    assert server.normalize_category_name("prestige") == "Luxe"
    assert server.normalize_category_name("van") == "Van"


def test_public_booking_resolves_legacy_category_without_database_id():
    legacy_category = {
        "name": "Comfort Classique",
        "display_name": "Comfort Classique",
        "description": "Berline",
        "price_per_km": 2,
        "min_fare": 40,
        "max_passengers": 4,
        "max_luggage": 2,
        "is_active": True,
    }
    fake_db = SimpleNamespace(vehicle_categories=_VehicleCategories([legacy_category]))
    booking = server.PublicBookingCreate(
        client_name="Jean Dupont",
        client_email="jean@example.com",
        client_phone="0612345678",
        pickup_address="Paris",
        dropoff_address="Aéroport Charles de Gaulle",
        pickup_lat=48.8405,
        pickup_lng=2.319,
        dropoff_lat=49.0097,
        dropoff_lng=2.5479,
        pickup_date="20/12/2027",
        pickup_time="10:30",
        transfer_type="simple",
        vehicle_category_id="comfort-classique",
        distance_km=30,
        duration_minutes=40,
        estimated_price=70,
        flight_number=None,
        passenger_count=1,
        adult_count=1,
        child_count=0,
        infant_count=0,
        terms_accepted=True,
        terms_version="test",
    )
    estimate = server.PriceEstimate(
        category_id="comfort-classique",
        category_name="Comfort Classique",
        distance_km=30,
        duration_minutes=40,
        base_price=70,
        final_price=70,
        min_fare=40,
        price_per_km=2,
    )

    with patch.object(server, "db", fake_db), \
         patch.object(server, "calculate_map_route", AsyncMock(return_value={
             "routes": [{"distance": 30000, "duration": 2400}],
         })), \
         patch.object(server, "calculate_price_estimates", AsyncMock(return_value=[estimate])):
        document, selected = asyncio.run(server._prepare_public_booking(
            booking,
            {"terms_accepted": True, "terms_version": "test", "terms_accepted_at": None},
        ))

    assert selected.category_id == "comfort-classique"
    assert document["vehicle_category_id"] == "comfort-classique"
    assert document["vehicle_category_name"] == "Comfort Classique"


def test_public_disposition_booking_reuses_hourly_estimate_without_map_route():
    category = {
        "name": "Berline",
        "display_name": "Comfort Classique",
        "description": "Berline",
        "price_per_km": 2,
        "min_fare": 40,
        "max_passengers": 4,
        "max_luggage": 2,
        "is_active": True,
    }
    fake_db = SimpleNamespace(vehicle_categories=_VehicleCategories([category]))
    booking = server.PublicBookingCreate(
        client_name="Jean Dupont",
        client_email="jean@example.com",
        client_phone="0612345678",
        pickup_address="1 Rue de Rivoli, 75001 Paris",
        dropoff_address="1 Rue de Rivoli, 75001 Paris",
        pickup_lat=48.8566,
        pickup_lng=2.3522,
        dropoff_lat=48.8566,
        dropoff_lng=2.3522,
        pickup_date="20/12/2027",
        pickup_time="10:30",
        transfer_type="disposition",
        disposition_hours=4,
        vehicle_category_id="berline",
        estimated_price=160,
        passenger_count=1,
        adult_count=1,
        child_count=0,
        infant_count=0,
        terms_accepted=True,
        terms_version="test",
    )
    estimate = server.PriceEstimate(
        category_id="berline",
        category_name="Berline",
        distance_km=0,
        duration_minutes=240,
        base_price=160,
        final_price=160,
        min_fare=160,
        price_per_km=2,
        pricing_basis="hourly",
        disposition_hours=4,
        rate_label="40.00€/h × 4h",
    )
    calculate_map_route = AsyncMock()
    calculate_price_estimates = AsyncMock(return_value=[estimate])

    with patch.object(server, "db", fake_db), \
         patch.object(server, "calculate_map_route", calculate_map_route), \
         patch.object(server, "calculate_price_estimates", calculate_price_estimates):
        document, selected = asyncio.run(server._prepare_public_booking(
            booking,
            {"terms_accepted": True, "terms_version": "test", "terms_accepted_at": None},
        ))

    calculate_map_route.assert_not_awaited()
    calculate_price_estimates.assert_awaited_once()
    assert calculate_price_estimates.await_args.kwargs["distance_km"] == 0
    assert calculate_price_estimates.await_args.kwargs["duration_minutes"] == 240
    assert document["distance_km"] == 0
    assert document["duration_minutes"] == 240
    assert selected.final_price == 160


def test_guest_can_defer_payment_to_driver_or_invoice():
    bookings = SimpleNamespace(
        find_one=AsyncMock(return_value=_booking_document()),
        update_one=AsyncMock(),
    )
    fake_db = SimpleNamespace(bookings=bookings)

    with patch.object(server, "db", fake_db), \
         patch.object(server, "send_public_booking_confirmation", AsyncMock(return_value=True)):
        result = asyncio.run(server.choose_public_payment_method(
            "guest-booking-1",
            server.PublicPaymentMethodRequest(payment_method="invoice"),
        ))

    assert result.payment_method == "invoice"
    assert result.payment_mode == "deferred"
    assert bookings.update_one.await_args.args[1]["$set"]["payment_method"] == "invoice"


def test_payment_method_cannot_change_during_an_existing_checkout_session():
    booking = _booking_document(stripe_checkout_session_id="cs_open")
    bookings = SimpleNamespace(
        find_one=AsyncMock(return_value=booking),
        update_one=AsyncMock(),
    )
    with patch.object(server, "db", SimpleNamespace(bookings=bookings)):
        with pytest.raises(HTTPException) as caught:
            asyncio.run(server.choose_public_payment_method(
                "guest-booking-1",
                server.PublicPaymentMethodRequest(payment_method="tpe"),
            ))

    assert caught.value.status_code == 409
    bookings.update_one.assert_not_awaited()


def test_guest_checkout_uses_automatic_stripe_payment_methods():
    bookings = SimpleNamespace(
        find_one=AsyncMock(return_value=_booking_document()),
        update_one=AsyncMock(),
    )
    fake_db = SimpleNamespace(bookings=bookings)
    with patch.object(server, "db", fake_db), \
         patch.object(server, "_ensure_stripe_configured"), \
         patch.object(server.stripe.checkout.Session, "create", return_value={
             "id": "cs_guest", "url": "https://checkout.stripe.test/guest",
         }) as create_session:
        result = asyncio.run(server.create_public_booking_checkout(
            "guest-booking-1",
            server.PublicBookingCheckoutRequest(),
        ))

    assert result.checkout_url == "https://checkout.stripe.test/guest"
    assert create_session.call_args.kwargs["payment_method_types"] == ["card"]
    assert "automatic_payment_methods" not in create_session.call_args.kwargs
    assert create_session.call_args.kwargs["metadata"]["payment_method"] == "cb"
    assert create_session.call_args.kwargs["metadata"]["payment_scope"] == "full"
    assert create_session.call_args.kwargs["line_items"][0]["price_data"]["unit_amount"] == 7000


def test_tpe_guest_checkout_charges_only_twenty_percent_deposit():
    booking = _booking_document(payment_method="tpe")
    bookings = SimpleNamespace(
        find_one=AsyncMock(return_value=booking),
        update_one=AsyncMock(),
    )
    with patch.object(server, "db", SimpleNamespace(bookings=bookings)), \
         patch.object(server, "_ensure_stripe_configured"), \
         patch.object(server.stripe.checkout.Session, "create", return_value={
             "id": "cs_deposit", "url": "https://checkout.stripe.test/deposit",
         }) as create_session:
        asyncio.run(server.create_public_booking_checkout(
            "guest-booking-1",
            server.PublicBookingCheckoutRequest(),
        ))

    session = create_session.call_args.kwargs
    assert session["line_items"][0]["price_data"]["unit_amount"] == 1400
    assert session["metadata"]["payment_method"] == "tpe"
    assert session["metadata"]["payment_scope"] == "deposit"
    assert "Acompte 20 %" in session["line_items"][0]["price_data"]["product_data"]["name"]


def test_public_checkout_returns_actionable_safe_stripe_errors():
    class StripeAuthenticationError(Exception):
        pass

    booking = _booking_document(payment_method="cash")
    bookings = SimpleNamespace(
        find_one=AsyncMock(return_value=booking),
        update_one=AsyncMock(),
    )
    with patch.object(server, "db", SimpleNamespace(bookings=bookings)), \
         patch.object(server, "_ensure_stripe_configured"), \
         patch.object(
             server.stripe.checkout.Session,
             "create",
             side_effect=StripeAuthenticationError("secret-like-provider-message"),
         ):
        with pytest.raises(HTTPException) as caught:
            asyncio.run(server.create_public_booking_checkout(
                "guest-booking-1",
                server.PublicBookingCheckoutRequest(),
            ))

    assert caught.value.status_code == 502
    assert "Stripe refuse la configuration" in caught.value.detail
    assert "secret-like-provider-message" not in caught.value.detail


def test_transport_detection_ignores_generic_station_metadata():
    assert server.booking_location_is("12 rue de Paris, 75008", "station", "station") is False
    assert server.booking_location_is("Rue de la Gare, Cergy", "station", "station") is False
    assert server.booking_location_is("Avenue de l’Aéroport, Paris", "residential", "airport") is False
    assert server.booking_location_is("Gare de Lyon, Paris", "train_station", "station") is True
    assert server.booking_location_is("Aéroport Charles de Gaulle", "airport", "airport") is True


def test_client_notification_retries_through_smtp_when_brevo_fails():
    with patch.dict(os.environ, {
        "SMTP_HOST": "smtp.example.test",
        "SMTP_PORT": "465",
        "SMTP_USERNAME": "sender@example.com",
        "SMTP_PASSWORD": "test",
        "SMTP_FROM_EMAIL": "reservation@example.com",
    }), patch.object(server, "send_brevo_transactional_email", AsyncMock(return_value=False)), \
         patch.object(server, "_send_smtp_message") as send_smtp:
        sent = asyncio.run(server.send_notification_email(
            "client@example.com",
            "Réservation confirmée",
            "<p>Confirmation</p>",
        ))

    assert sent is True
    assert send_smtp.call_args.args[0]["To"] == "client@example.com"
    assert send_smtp.call_args.args[0]["From"] == "reservation@example.com"


def test_email_activation_claims_matching_guest_bookings():
    users = SimpleNamespace(
        find_one=AsyncMock(return_value={
            "id": "client-1",
            "email": "jean@example.com",
            "name": "Jean Dupont",
            "phone": "0612345678",
            "role": "client",
        }),
        update_one=AsyncMock(),
    )
    tokens = SimpleNamespace(update_one=AsyncMock())
    bookings = SimpleNamespace(update_many=AsyncMock())
    fake_db = SimpleNamespace(
        users=users,
        email_verification_tokens=tokens,
        bookings=bookings,
    )
    response = SimpleNamespace(set_cookie=lambda **kwargs: None)

    with patch.object(server, "db", fake_db), \
         patch.object(server, "_find_verification_token_record", AsyncMock(return_value={
             "id": "token-1", "user_id": "client-1",
         })), \
         patch.object(server, "create_access_token", return_value="access"), \
         patch.object(server, "create_refresh_token", return_value="refresh"):
        asyncio.run(server.activate_email("raw-token", response))

    query = bookings.update_many.await_args.args[0]
    assert query["client_id"] is None
    assert query["client_email"]["$regex"] == r"^jean@example\.com$"


def test_email_activation_code_uses_the_same_secure_account_activation():
    users = SimpleNamespace(find_one=AsyncMock(return_value={
        "id": "client-1",
        "email": "jean@example.com",
        "name": "Jean Dupont",
        "phone": "0612345678",
        "role": "client",
    }), update_one=AsyncMock())
    tokens = SimpleNamespace(
        find_one=AsyncMock(return_value={
            "id": "token-1", "user_id": "client-1",
        }),
        update_one=AsyncMock(),
    )
    bookings = SimpleNamespace(update_many=AsyncMock())
    fake_db = SimpleNamespace(
        users=users,
        email_verification_tokens=tokens,
        bookings=bookings,
    )
    response = SimpleNamespace(set_cookie=lambda **kwargs: None)
    with patch.object(server, "db", fake_db), \
         patch.object(server, "create_access_token", return_value="access"), \
         patch.object(server, "create_refresh_token", return_value="refresh"):
        result = asyncio.run(server.activate_email_code(
            server.ActivationCodeRequest(email="jean@example.com", code="123456"),
            response,
            SimpleNamespace(client=None),
        ))
    assert result["email"] == "jean@example.com"
    assert tokens.find_one.await_args.args[0]["code_hash"] == server._hash_verification_token("123456")
