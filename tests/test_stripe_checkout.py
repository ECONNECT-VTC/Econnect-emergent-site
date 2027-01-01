import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "test_db")
os.environ.setdefault("JWT_SECRET", "test-jwt-secret")

backend_dir = os.path.join(os.path.dirname(__file__), "..", "backend")
sys.path.insert(0, backend_dir)

import server  # noqa: E402
from tests.legal_document_fakes import legal_database


class _InsertResult:
    inserted_id = "fake"


class _UpdateResult:
    def __init__(self, modified_count):
        self.modified_count = modified_count
        self.matched_count = modified_count


class InMemoryBookingsCollection:
    def __init__(self):
        self.docs = {}

    async def insert_one(self, doc):
        self.docs[doc["id"]] = dict(doc)
        return _InsertResult()

    async def update_one(self, query, update):
        booking_id = query.get("id")
        doc = self.docs.get(booking_id)
        if not doc:
            return _UpdateResult(0)

        payment_filter = query.get("payment_status", {})
        if isinstance(payment_filter, dict) and "$ne" in payment_filter and doc.get("payment_status") == payment_filter["$ne"]:
            return _UpdateResult(0)

        doc.update(update.get("$set", {}))
        self.docs[booking_id] = doc
        return _UpdateResult(1)

    async def find_one(self, query, projection=None):
        booking_id = query.get("id")
        doc = self.docs.get(booking_id) if booking_id else next(
            (
                item
                for item in self.docs.values()
                if item.get("stripe_payment_intent_id") == query.get("stripe_payment_intent_id")
            ),
            None,
        )
        if not doc:
            return None
        return dict(doc)


class TestStripeCheckoutFlow(unittest.IsolatedAsyncioTestCase):
    async def test_resolve_vehicle_category_name_prefers_id_lookup(self):
        vehicle_categories = SimpleNamespace(find_one=AsyncMock(return_value={"id": "uuid-1", "name": "Green"}))
        fake_db = SimpleNamespace(vehicle_categories=vehicle_categories)

        with patch.object(server, "db", fake_db):
            resolved = await server.resolve_vehicle_category_name("uuid-1")

        self.assertEqual(resolved, "Green")
        vehicle_categories.find_one.assert_awaited_once_with({"id": "uuid-1"}, {"_id": 0})

    async def test_resolve_vehicle_category_name_falls_back_to_name_lookup(self):
        cursor = SimpleNamespace(to_list=AsyncMock(return_value=[{"id": "uuid-2", "name": "Berline"}]))
        vehicle_categories = SimpleNamespace(
            find_one=AsyncMock(return_value=None),
            find=Mock(return_value=cursor),
        )
        fake_db = SimpleNamespace(vehicle_categories=vehicle_categories)

        with patch.object(server, "db", fake_db):
            resolved = await server.resolve_vehicle_category_name("Berline")

        self.assertEqual(resolved, "Berline")
        vehicle_categories.find_one.assert_awaited_once_with({"id": "Berline"}, {"_id": 0})
        vehicle_categories.find.assert_called_once_with({}, {"_id": 0})
        cursor.to_list.assert_awaited_once_with(100)

    async def test_resolve_vehicle_category_name_returns_reference_as_last_resort(self):
        cursor = SimpleNamespace(to_list=AsyncMock(return_value=[{"id": "uuid-2", "name": "Berline"}]))
        vehicle_categories = SimpleNamespace(find_one=AsyncMock(return_value=None), find=Mock(return_value=cursor))
        fake_db = SimpleNamespace(vehicle_categories=vehicle_categories)

        with patch.object(server, "db", fake_db):
            resolved = await server.resolve_vehicle_category_name("Confort Premium")

        self.assertEqual(resolved, "Confort Premium")
        vehicle_categories.find_one.assert_awaited_once_with({"id": "Confort Premium"}, {"_id": 0})
        vehicle_categories.find.assert_called_once_with({}, {"_id": 0})
        cursor.to_list.assert_awaited_once_with(100)

    async def test_create_booking_checkout_creates_session(self):
        bookings = InMemoryBookingsCollection()
        vehicle_categories = SimpleNamespace(find_one=AsyncMock(return_value={"id": "berline", "name": "Berline"}))

        fake_db = legal_database(bookings=bookings, vehicle_categories=vehicle_categories)
        payload = server.BookingCheckoutCreate(
            pickup_lat=48.85, pickup_lng=2.35, dropoff_lat=49.01, dropoff_lng=2.55,
            pickup_address="Aéroport CDG",
            dropoff_address="Paris",
            pickup_date="20/06/2026",
            pickup_time="10:30",
            transfer_type="simple",
            vehicle_category_id="berline",
            distance_km=30.0,
            estimated_price=95.0,
            success_path="/fr/booking/confirmation",
            cancel_path="/fr/booking/cancel",
        )

        with patch.object(server, "db", fake_db), \
             patch.object(server, "STRIPE_SECRET_KEY", "sk_test_123"), \
             patch.object(server, "STRIPE_PUBLISHABLE_KEY", "pk_test_123"), \
             patch.object(server, "_resolve_client_booking_price", AsyncMock(return_value=95.0)), \
             patch.object(server, "get_current_user", AsyncMock(return_value={"id": "u1", "name": "Client", "email": "client@test.com"})), \
             patch.object(server.stripe.checkout.Session, "create", return_value={"id": "cs_test_1", "url": "https://checkout.stripe.test/1"}) as create_session:
            result = await server.create_booking_checkout(payload, request=object())

        self.assertEqual(result.session_id, "cs_test_1")
        self.assertEqual(result.publishable_key, "pk_test_123")
        self.assertEqual(len(bookings.docs), 1)
        created_booking = next(iter(bookings.docs.values()))
        self.assertEqual(created_booking["payment_status"], "pending")
        self.assertEqual(created_booking["stripe_checkout_session_id"], "cs_test_1")
        create_kwargs = create_session.call_args.kwargs
        self.assertEqual(
            create_kwargs["line_items"][0]["price_data"]["product_data"]["name"],
            f"Réservation VTC #{created_booking['id'][:6].upper()}",
        )
        self.assertEqual(create_kwargs["metadata"]["booking_id"], created_booking["id"])

    async def test_create_booking_checkout_uses_20_percent_deposit_for_transfer_payments(self):
        bookings = InMemoryBookingsCollection()
        vehicle_categories = SimpleNamespace(find_one=AsyncMock(return_value={"id": "berline", "name": "Berline"}))

        fake_db = legal_database(bookings=bookings, vehicle_categories=vehicle_categories)
        payload = server.BookingCheckoutCreate(
            pickup_lat=48.85, pickup_lng=2.35, dropoff_lat=49.01, dropoff_lng=2.55,
            pickup_address="Aéroport CDG",
            dropoff_address="Paris",
            pickup_date="20/06/2026",
            pickup_time="10:30",
            transfer_type="simple",
            vehicle_category_id="berline",
            distance_km=30.0,
            estimated_price=95.0,
            payment_method="virement",
            success_path="/fr/booking/confirmation",
            cancel_path="/fr/booking/cancel",
        )

        with patch.object(server, "db", fake_db), \
             patch.object(server, "STRIPE_SECRET_KEY", "sk_test_123"), \
             patch.object(server, "STRIPE_PUBLISHABLE_KEY", "pk_test_123"), \
             patch.object(server, "_resolve_client_booking_price", AsyncMock(return_value=95.0)), \
             patch.object(server, "get_current_user", AsyncMock(return_value={"id": "u1", "name": "Client", "email": "client@test.com"})), \
             patch.object(server.stripe.checkout.Session, "create", return_value={"id": "cs_test_2", "url": "https://checkout.stripe.test/2"}) as create_session:
            result = await server.create_booking_checkout(payload, request=object())

        self.assertEqual(result.session_id, "cs_test_2")
        created_booking = next(iter(bookings.docs.values()))
        self.assertEqual(created_booking["payment_method"], "virement")
        self.assertEqual(created_booking["payment_mode"], "deposit")
        create_session.assert_called_once()
        create_kwargs = create_session.call_args.kwargs
        self.assertEqual(create_kwargs["line_items"][0]["price_data"]["unit_amount"], 1900)
        self.assertEqual(create_kwargs["metadata"]["payment_scope"], "deposit")

    async def test_resume_booking_checkout_reuses_open_session(self):
        bookings = InMemoryBookingsCollection()
        booking_id = "booking_resume"
        await bookings.insert_one({
            "id": booking_id,
            "client_id": "u1",
            "client_email": "client@test.com",
            "status": "DRAFT",
            "payment_status": "pending",
            "payment_method": "cash",
            "estimated_price": 25.50,
            "stripe_checkout_session_id": "cs_open",
        })
        fake_db = SimpleNamespace(bookings=bookings)
        payload = server.BookingCheckoutResumeRequest()

        with patch.object(server, "db", fake_db), \
             patch.object(server, "STRIPE_SECRET_KEY", "sk_test_123"), \
             patch.object(server, "STRIPE_PUBLISHABLE_KEY", "pk_test_123"), \
             patch.object(server, "get_current_user", AsyncMock(return_value={"id": "u1", "email": "client@test.com"})), \
             patch.object(server.stripe.checkout.Session, "retrieve", return_value={
                 "id": "cs_open",
                 "status": "open",
                 "url": "https://checkout.stripe.com/c/pay/cs_open",
             }), \
             patch.object(server.stripe.checkout.Session, "create") as create_session:
            result = await server.resume_booking_checkout(booking_id, payload, request=object())

        self.assertEqual(result.session_id, "cs_open")
        self.assertEqual(result.checkout_url, "https://checkout.stripe.com/c/pay/cs_open")
        create_session.assert_not_called()

    async def test_resume_booking_checkout_replaces_expired_session_on_same_booking(self):
        bookings = InMemoryBookingsCollection()
        booking_id = "booking_expired"
        await bookings.insert_one({
            "id": booking_id,
            "client_id": "u1",
            "client_email": "client@test.com",
            "pickup_address": "Paris",
            "dropoff_address": "Roissy",
            "status": "DRAFT",
            "payment_status": "pending",
            "payment_method": "cash",
            "estimated_price": 25.50,
            "stripe_checkout_session_id": "cs_expired",
        })
        fake_db = SimpleNamespace(bookings=bookings)

        with patch.object(server, "db", fake_db), \
             patch.object(server, "STRIPE_SECRET_KEY", "sk_test_123"), \
             patch.object(server, "STRIPE_PUBLISHABLE_KEY", "pk_test_123"), \
             patch.object(server, "get_current_user", AsyncMock(return_value={"id": "u1", "email": "client@test.com"})), \
             patch.object(server.stripe.checkout.Session, "retrieve", return_value={
                 "id": "cs_expired",
                 "status": "expired",
             }), \
             patch.object(server.stripe.checkout.Session, "create", return_value={
                 "id": "cs_new",
                 "url": "https://checkout.stripe.com/c/pay/cs_new",
             }) as create_session:
            result = await server.resume_booking_checkout(
                booking_id,
                server.BookingCheckoutResumeRequest(),
                request=object(),
            )

        self.assertEqual(result.session_id, "cs_new")
        self.assertEqual(bookings.docs[booking_id]["stripe_checkout_session_id"], "cs_new")
        self.assertEqual(len(bookings.docs), 1)
        create_kwargs = create_session.call_args.kwargs
        self.assertEqual(create_kwargs["line_items"][0]["price_data"]["unit_amount"], 510)
        self.assertEqual(create_kwargs["metadata"]["booking_id"], booking_id)
        self.assertEqual(create_kwargs["metadata"]["payment_scope"], "deposit")

    async def test_mark_booking_paid_is_idempotent(self):
        bookings = InMemoryBookingsCollection()
        booking_id = "booking_1"
        await bookings.insert_one({
            "id": booking_id,
            "client_id": "u1",
            "client_name": "Client Test",
            "client_email": "client@test.com",
            "client_phone": None,
            "pickup_date": "20/06/2026",
            "pickup_time": "10:30",
            "pickup_address": "A",
            "dropoff_address": "B",
            "transfer_type": "simple",
            "vehicle_category_id": None,
            "vehicle_category_name": None,
            "distance_km": 12.0,
            "duration_minutes": None,
            "notes": None,
            "disposition_hours": None,
            "payment_status": "pending",
            "status": "pending",
            "estimated_price": 100.0,
            "stripe_checkout_session_id": "cs_test_paid",
            "stripe_payment_intent_id": None,
            "paid_amount": None,
            "paid_currency": None,
            "driver_id": None,
            "driver_name": None,
            "driver_display_name": None,
            "commission_override": None,
            "fulfilled_by_admin": None,
            "cancellation_reason": None,
            "driver_cancellation_reason": None,
            "cancellation_previous_status": None,
            "refund_amount": None,
            "refunded_at": None,
            "payment_completed_at": None,
            "created_at": server.datetime.now(server.timezone.utc),
            "assigned_at": None,
        })
        fake_db = SimpleNamespace(bookings=bookings)

        checkout_session = {
            "id": "cs_test_paid",
            "status": "complete",
            "payment_status": "paid",
            "payment_intent": "pi_test_1",
            "amount_total": 10000,
            "currency": "eur",
            "metadata": {"booking_id": booking_id},
        }

        with patch.object(server, "db", fake_db), \
             patch.object(server, "_notify_admin_payment_confirmation", AsyncMock(return_value=True)) as admin_alert, \
             patch.object(server, "send_booking_confirmation_to_client", AsyncMock()) as send_email:
            booking, was_updated = await server._mark_booking_paid(checkout_session)
            booking_repeat, was_updated_repeat = await server._mark_booking_paid(checkout_session)

        updated_booking = bookings.docs[booking_id]
        self.assertEqual(updated_booking["payment_status"], "paid")
        self.assertEqual(updated_booking["status"], "QUOTE_ACCEPTED")
        self.assertEqual(updated_booking["paid_amount"], 100.0)
        self.assertTrue(was_updated)
        self.assertFalse(was_updated_repeat)
        self.assertEqual(booking["id"], booking_id)
        self.assertEqual(booking_repeat["id"], booking_id)
        self.assertEqual(send_email.await_count, 1)
        self.assertEqual(admin_alert.await_count, 2)

    async def test_admin_payment_confirmation_email_is_claimed_and_idempotent(self):
        bookings = InMemoryBookingsCollection()
        booking_id = "booking_admin_payment"
        await bookings.insert_one({
            "id": booking_id,
            "stripe_payment_intent_id": "pi_admin_payment",
            "stripe_checkout_session_id": "cs_admin_payment",
        })
        fake_db = SimpleNamespace(bookings=bookings)

        with patch.object(server, "db", fake_db), \
             patch.object(server, "_notify_admin_booking_alert", AsyncMock(return_value=True)) as send:
            first = await bookings.find_one({"id": booking_id}, {"_id": 0})
            self.assertTrue(await server._notify_admin_payment_confirmation(first, 40.0))
            updated = await bookings.find_one({"id": booking_id}, {"_id": 0})
            self.assertFalse(await server._notify_admin_payment_confirmation(updated, 40.0))

        send.assert_awaited_once_with(first, "payment_confirmed", payment_amount=40.0)
        self.assertEqual(
            bookings.docs[booking_id]["admin_payment_confirmation_id"],
            "pi_admin_payment",
        )

    async def test_confirm_booking_payment_retrieves_and_validates_session(self):
        bookings = InMemoryBookingsCollection()
        booking_id = "booking_2"
        await bookings.insert_one({
            "id": booking_id,
            "client_id": "u1",
            "client_name": "Client Test",
            "client_email": "client@test.com",
            "client_phone": None,
            "pickup_date": "20/06/2026",
            "pickup_time": "10:30",
            "pickup_address": "A",
            "dropoff_address": "B",
            "transfer_type": "simple",
            "vehicle_category_id": None,
            "vehicle_category_name": None,
            "distance_km": 12.0,
            "duration_minutes": None,
            "notes": None,
            "disposition_hours": None,
            "payment_status": "pending",
            "status": "pending",
            "estimated_price": 120.0,
            "stripe_checkout_session_id": "cs_test_confirm",
            "stripe_payment_intent_id": None,
            "paid_amount": None,
            "paid_currency": None,
            "driver_id": None,
            "driver_name": None,
            "driver_display_name": None,
            "commission_override": None,
            "fulfilled_by_admin": None,
            "cancellation_reason": None,
            "driver_cancellation_reason": None,
            "cancellation_previous_status": None,
            "refund_amount": None,
            "refunded_at": None,
            "payment_completed_at": None,
            "created_at": server.datetime.now(server.timezone.utc),
            "assigned_at": None,
        })
        fake_db = SimpleNamespace(bookings=bookings)
        checkout_session = {
            "id": "cs_test_confirm",
            "payment_status": "paid",
            "payment_intent": "pi_test_2",
            "amount_total": 12000,
            "currency": "eur",
            "metadata": {"booking_id": booking_id},
        }

        with patch.object(server, "db", fake_db), \
             patch.object(server, "STRIPE_SECRET_KEY", "sk_test_123"), \
             patch.object(server, "get_current_user", AsyncMock(return_value={"id": "u1"})), \
             patch.object(server, "send_booking_confirmation_to_client", AsyncMock()) as send_email, \
             patch.object(server.stripe.checkout.Session, "retrieve", return_value=checkout_session):
            response = await server.confirm_booking_payment(
                booking_id,
                server.BookingPaymentConfirmationRequest(session_id="cs_test_confirm"),
                request=object()
            )

        self.assertTrue(response.verified)
        self.assertEqual(response.payment_status, "paid")
        self.assertEqual(response.booking.id, booking_id)
        self.assertEqual(bookings.docs[booking_id]["status"], "QUOTE_ACCEPTED")
        self.assertEqual(send_email.await_count, 1)

    async def test_confirm_booking_payment_marks_transfer_deposit_as_partially_paid(self):
        bookings = InMemoryBookingsCollection()
        booking_id = "booking_deposit_confirm"
        await bookings.insert_one({
            "id": booking_id,
            "client_id": "u1",
            "client_name": "Client Test",
            "client_email": "client@test.com",
            "client_phone": None,
            "pickup_date": "20/06/2026",
            "pickup_time": "10:30",
            "pickup_address": "A",
            "dropoff_address": "B",
            "transfer_type": "simple",
            "vehicle_category_id": None,
            "vehicle_category_name": None,
            "distance_km": 12.0,
            "duration_minutes": None,
            "notes": None,
            "disposition_hours": None,
            "payment_status": "pending",
            "payment_method": "virement",
            "payment_mode": "deposit",
            "status": "pending",
            "estimated_price": 120.0,
            "stripe_checkout_session_id": "cs_test_deposit",
            "stripe_payment_intent_id": None,
            "paid_amount": None,
            "paid_currency": None,
            "driver_id": None,
            "driver_name": None,
            "driver_display_name": None,
            "commission_override": None,
            "fulfilled_by_admin": None,
            "cancellation_reason": None,
            "driver_cancellation_reason": None,
            "cancellation_previous_status": None,
            "refund_amount": None,
            "refunded_at": None,
            "payment_completed_at": None,
            "created_at": server.datetime.now(server.timezone.utc),
            "assigned_at": None,
        })
        fake_db = SimpleNamespace(bookings=bookings)
        checkout_session = {
            "id": "cs_test_deposit",
            "payment_status": "paid",
            "payment_intent": "pi_test_deposit",
            "amount_total": 2400,
            "currency": "eur",
            "metadata": {"booking_id": booking_id},
        }

        with patch.object(server, "db", fake_db), \
             patch.object(server, "STRIPE_SECRET_KEY", "sk_test_123"), \
             patch.object(server, "get_current_user", AsyncMock(return_value={"id": "u1"})), \
             patch.object(server, "send_booking_confirmation_to_client", AsyncMock()) as send_email, \
             patch.object(server.stripe.checkout.Session, "retrieve", return_value=checkout_session):
            response = await server.confirm_booking_payment(
                booking_id,
                server.BookingPaymentConfirmationRequest(session_id="cs_test_deposit"),
                request=object()
            )

        self.assertFalse(response.verified)
        self.assertEqual(response.payment_status, "partially_paid")
        self.assertEqual(response.booking.paid_amount, 24.0)
        self.assertEqual(response.booking.remaining_amount, 96.0)
        self.assertEqual(bookings.docs[booking_id]["status"], "QUOTE_ACCEPTED")
        self.assertEqual(send_email.await_count, 1)

    async def test_mark_booking_paid_accumulates_existing_deposit_before_marking_paid(self):
        bookings = InMemoryBookingsCollection()
        booking_id = "booking_deposit_balance"
        await bookings.insert_one({
            "id": booking_id,
            "client_id": "u1",
            "client_name": "Client Test",
            "client_email": "client@test.com",
            "pickup_address": "A",
            "dropoff_address": "B",
            "pickup_date": "20/06/2026",
            "pickup_time": "10:30",
            "transfer_type": "simple",
            "payment_status": "partially_paid",
            "payment_method": "virement",
            "payment_mode": "deposit",
            "status": "QUOTE_ACCEPTED",
            "estimated_price": 120.0,
            "stripe_checkout_session_id": "cs_test_balance",
            "stripe_payment_intent_id": None,
            "paid_amount": 24.0,
            "paid_currency": "EUR",
            "manual_payments": [],
            "created_at": server.datetime.now(server.timezone.utc),
        })
        fake_db = SimpleNamespace(bookings=bookings)
        checkout_session = {
            "id": "cs_test_balance",
            "payment_status": "paid",
            "payment_intent": "pi_test_balance",
            "amount_total": 9600,
            "currency": "eur",
            "metadata": {"booking_id": booking_id},
        }

        with patch.object(server, "db", fake_db), \
             patch.object(server, "send_booking_confirmation_to_client", AsyncMock()):
            booking, was_updated = await server._mark_booking_paid(checkout_session)

        self.assertTrue(was_updated)
        self.assertEqual(booking["payment_status"], "paid")
        self.assertEqual(booking["paid_amount"], 120.0)
        self.assertEqual(booking["remaining_amount"], 0.0)

    async def test_refund_booking_payment_full_refund_without_amount_param(self):
        booking = {
            "id": "booking_refund_full",
            "payment_status": "paid",
            "stripe_payment_intent_id": "pi_full_1",
            "paid_amount": 100.0,
            "paid_currency": "EUR",
        }

        with patch.object(server, "STRIPE_SECRET_KEY", "sk_test_123"), \
             patch.object(server.stripe.Refund, "create", return_value={
                 "id": "re_full_1",
                 "status": "succeeded",
                 "currency": "eur",
                 "amount": 10000,
                 "created": 1710000000,
             }) as create_refund:
            refund_trace = await server._refund_booking_payment(booking, None, "admin:1")

        create_refund.assert_called_once_with(
            payment_intent="pi_full_1",
            idempotency_key="booking-refund-booking_refund_full-pi_full_1-10000",
        )
        self.assertEqual(refund_trace["stripe_refund_id"], "re_full_1")
        self.assertEqual(refund_trace["refund_amount"], 100.0)
        self.assertEqual(refund_trace["refund_currency"], "EUR")
        self.assertEqual(refund_trace["refund_status"], "succeeded")
        self.assertEqual(refund_trace["refund_initiated_by"], "admin:1")

    async def test_refund_booking_payment_partial_refund_uses_cents(self):
        booking = {
            "id": "booking_refund_partial",
            "payment_status": "paid",
            "stripe_payment_intent_id": "pi_partial_1",
            "paid_amount": 100.0,
            "paid_currency": "EUR",
        }

        with patch.object(server, "STRIPE_SECRET_KEY", "sk_test_123"), \
             patch.object(server.stripe.Refund, "create", return_value={
                 "id": "re_partial_1",
                 "status": "succeeded",
                 "currency": "eur",
                 "amount": 2550,
             }) as create_refund:
            refund_trace = await server._refund_booking_payment(booking, 25.50, "admin_decision")

        create_refund.assert_called_once_with(
            payment_intent="pi_partial_1",
            amount=2550,
            idempotency_key="booking-refund-booking_refund_partial-pi_partial_1-2550",
        )
        self.assertEqual(refund_trace["refund_amount"], 25.5)
        self.assertEqual(refund_trace["refund_status"], "succeeded")

    async def test_refund_booking_payment_rejects_invalid_amounts(self):
        booking = {
            "id": "booking_refund_invalid",
            "payment_status": "paid",
            "stripe_payment_intent_id": "pi_invalid_1",
            "paid_amount": 40.0,
            "paid_currency": "EUR",
        }

        with patch.object(server, "STRIPE_SECRET_KEY", "sk_test_123"), \
             patch.object(server.stripe.Refund, "create") as create_refund:
            with self.assertRaises(server.HTTPException) as zero_error:
                await server._refund_booking_payment(booking, 0, "admin:1")
            with self.assertRaises(server.HTTPException) as too_high_error:
                await server._refund_booking_payment(booking, 41.0, "admin:1")

        self.assertEqual(zero_error.exception.status_code, 400)
        self.assertEqual(too_high_error.exception.status_code, 400)
        create_refund.assert_not_called()

    async def test_refund_booking_payment_refunds_stripe_deposit_marked_partially_paid(self):
        booking = {
            "id": "booking_refund_deposit",
            "payment_status": "partially_paid",
            "stripe_payment_intent_id": "pi_deposit_1",
            "paid_amount": 9.49,
            "paid_currency": "EUR",
            "estimated_price": 47.44,
        }

        with patch.object(server, "STRIPE_SECRET_KEY", "sk_test_123"), \
             patch.object(server.stripe.Refund, "create", return_value={
                 "id": "re_deposit_1",
                 "status": "succeeded",
                 "currency": "eur",
                 "amount": 949,
                 "created": 1710000000,
             }) as create_refund:
            refund_trace = await server._refund_booking_payment(booking, None, "admin:1")

        create_refund.assert_called_once_with(
            payment_intent="pi_deposit_1",
            idempotency_key="booking-refund-booking_refund_deposit-pi_deposit_1-949",
        )
        self.assertEqual(refund_trace["stripe_refund_id"], "re_deposit_1")
        self.assertEqual(refund_trace["refund_amount"], 9.49)
        self.assertEqual(refund_trace["refund_status"], "succeeded")

    async def test_refund_booking_payment_is_idempotent_for_existing_refund(self):
        booking = {
            "id": "booking_refund_idempotent",
            "payment_status": "refunded",
            "stripe_refund_id": "re_existing",
            "refund_amount": 15.0,
            "refund_status": "succeeded",
            "refund_currency": "EUR",
            "refunded_at": server.datetime.now(server.timezone.utc),
            "refund_initiated_by": "admin:legacy",
            "stripe_payment_intent_id": "pi_existing",
        }

        with patch.object(server.stripe.Refund, "create") as create_refund:
            refund_trace = await server._refund_booking_payment(booking, None, "admin:1")

        create_refund.assert_not_called()
        self.assertEqual(refund_trace["stripe_refund_id"], "re_existing")
        self.assertEqual(refund_trace["refund_status"], "succeeded")
        self.assertEqual(refund_trace["refund_amount"], 15.0)

    async def test_cancel_booking_admin_non_paid_does_not_call_stripe_refund(self):
        bookings = InMemoryBookingsCollection()
        booking_id = "booking_non_paid_cancel"
        await bookings.insert_one({
            "id": booking_id,
            "client_id": "u1",
            "client_name": "Client Test",
            "client_email": "client@test.com",
            "client_phone": None,
            "pickup_date": "20/06/2026",
            "pickup_time": "10:30",
            "pickup_address": "A",
            "dropoff_address": "B",
            "transfer_type": "simple",
            "vehicle_category_id": None,
            "vehicle_category_name": None,
            "distance_km": 12.0,
            "duration_minutes": None,
            "notes": None,
            "disposition_hours": None,
            "payment_status": "not_required",
            "status": "received",
            "estimated_price": 80.0,
            "stripe_checkout_session_id": None,
            "stripe_payment_intent_id": None,
            "paid_amount": None,
            "paid_currency": None,
            "driver_id": None,
            "driver_name": None,
            "driver_display_name": None,
            "commission_override": None,
            "fulfilled_by_admin": None,
            "cancellation_reason": None,
            "driver_cancellation_reason": None,
            "cancellation_previous_status": None,
            "refund_amount": None,
            "refunded_at": None,
            "stripe_refund_id": None,
            "refund_status": None,
            "refund_currency": None,
            "refund_initiated_by": None,
            "payment_completed_at": None,
            "created_at": server.datetime.now(server.timezone.utc),
            "assigned_at": None,
        })
        fake_db = SimpleNamespace(
            bookings=bookings,
            booking_status_history=SimpleNamespace(insert_one=AsyncMock()),
        )

        with patch.object(server, "db", fake_db), \
             patch.object(server, "require_admin", AsyncMock(return_value={"id": "admin1", "role": "admin"})), \
             patch.object(server.stripe.Refund, "create") as create_refund:
            response = await server.cancel_booking_admin(
                booking_id,
                server.AdminCancellationRequest(cancellation_reason="Test", refund_amount=None),
                request=object()
            )

        create_refund.assert_not_called()
        self.assertEqual(response["status"], "cancelled")
        self.assertEqual(response["refund"]["refund_status"], "none")
        self.assertEqual(bookings.docs[booking_id]["status"], "cancelled")

    async def test_stripe_refund_webhook_marks_partial_payment_refunded(self):
        bookings = InMemoryBookingsCollection()
        booking_id = "booking_external_refund"
        await bookings.insert_one({
            "id": booking_id,
            "client_email": "client@test.com",
            "payment_status": "partially_paid",
            "stripe_payment_intent_id": "pi_external_deposit",
            "paid_amount": 9.49,
            "paid_currency": "EUR",
            "estimated_price": 47.44,
            "refund_status": None,
        })
        refund = {
            "id": "re_external_deposit",
            "payment_intent": "pi_external_deposit",
            "status": "succeeded",
            "amount": 949,
            "currency": "eur",
            "created": 1710000000,
        }

        with patch.object(server, "db", SimpleNamespace(bookings=bookings)), \
             patch.object(server.stripe.Refund, "list", side_effect=server.stripe.error.StripeError("list unavailable")):
            await server._handle_stripe_refund_webhook(refund)

        stored = bookings.docs[booking_id]
        self.assertEqual(stored["payment_status"], "refunded")
        self.assertEqual(stored["refund_amount"], 9.49)
        self.assertEqual(stored["stripe_refund_id"], "re_external_deposit")
        self.assertEqual(stored["refund_initiated_by"], "stripe_webhook")


if __name__ == "__main__":
    unittest.main()
