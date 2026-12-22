import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "test")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

import server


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


def test_guest_can_defer_payment_to_driver_or_invoice():
    bookings = SimpleNamespace(
        find_one=AsyncMock(return_value=_booking_document()),
        update_one=AsyncMock(),
    )
    fake_db = SimpleNamespace(bookings=bookings)

    with patch.object(server, "db", fake_db):
        result = asyncio.run(server.choose_public_payment_method(
            "guest-booking-1",
            server.PublicPaymentMethodRequest(payment_method="invoice"),
        ))

    assert result.payment_method == "invoice"
    assert result.payment_mode == "deferred"
    assert bookings.update_one.await_args.args[1]["$set"]["payment_method"] == "invoice"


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
    assert create_session.call_args.kwargs["automatic_payment_methods"] == {"enabled": True}
    assert create_session.call_args.kwargs["metadata"]["payment_method"] == "cb"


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
import asyncio
