import os
import sys
import unittest
from email.message import EmailMessage
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "test_db")
os.environ.setdefault("JWT_SECRET", "test-jwt-secret")

backend_dir = os.path.join(os.path.dirname(__file__), "..", "backend")
sys.path.insert(0, backend_dir)

import server  # noqa: E402


class TestAdminBookingAlerts(unittest.IsolatedAsyncioTestCase):
    async def test_admin_can_delete_unpaid_unassigned_booking(self):
        booking = {
            "id": "booking-delete",
            "status": "QUOTE_ACCEPTED",
            "payment_status": "pending",
        }
        bookings = SimpleNamespace(
            find_one=AsyncMock(return_value=booking),
            update_one=AsyncMock(return_value=SimpleNamespace(modified_count=1)),
        )
        fake_db = SimpleNamespace(
            bookings=bookings,
        )

        with (
            patch.object(server, "db", fake_db),
            patch.object(server, "require_admin", AsyncMock(return_value={"id": "admin"})),
        ):
            result = await server.delete_admin_booking("booking-delete", Mock())

        self.assertIn("retirée", result["message"])
        bookings.update_one.assert_awaited_once()
        update_query = bookings.update_one.await_args.args[0]
        self.assertEqual(update_query["id"], "booking-delete")

    async def test_admin_can_hide_paid_test_booking_without_deleting_payment_history(self):
        booking = {
            "id": "booking-paid",
            "status": "COMPLETED",
            "payment_status": "paid",
            "stripe_checkout_session_id": None,
        }
        bookings = SimpleNamespace(
            find_one=AsyncMock(return_value=booking),
            update_one=AsyncMock(return_value=SimpleNamespace(modified_count=1)),
        )
        fake_db = SimpleNamespace(bookings=bookings)

        with (
            patch.object(server, "db", fake_db),
            patch.object(server, "require_admin", AsyncMock(return_value={"id": "admin"})),
        ):
            result = await server.delete_admin_booking("booking-paid", Mock())

        self.assertIn("retirée", result["message"])
        update = bookings.update_one.await_args.args[1]["$set"]
        self.assertIn("admin_deleted_at", update)
        self.assertEqual(booking["payment_status"], "paid")

    async def test_admin_delete_is_idempotent_for_already_hidden_booking(self):
        booking = {
            "id": "booking-hidden",
            "admin_deleted_at": server.datetime.now(server.timezone.utc),
        }
        fake_db = SimpleNamespace(
            bookings=SimpleNamespace(find_one=AsyncMock(return_value=booking)),
        )

        with (
            patch.object(server, "db", fake_db),
            patch.object(server, "require_admin", AsyncMock(return_value={"id": "admin"})),
        ):
            with self.assertRaises(server.HTTPException) as raised:
                await server.delete_admin_booking("booking-hidden", Mock())

        self.assertEqual(raised.exception.status_code, 404)

    async def test_admin_delete_expires_open_stripe_checkout_before_hiding_booking(self):
        booking = {
            "id": "booking-open-stripe",
            "status": "QUOTE_ACCEPTED",
            "payment_status": "pending",
            "stripe_checkout_session_id": "cs_open",
        }
        bookings = SimpleNamespace(
            find_one=AsyncMock(return_value=booking),
            update_one=AsyncMock(return_value=SimpleNamespace(modified_count=1)),
        )
        fake_db = SimpleNamespace(
            bookings=bookings,
        )

        with (
            patch.object(server, "db", fake_db),
            patch.object(server, "require_admin", AsyncMock(return_value={"id": "admin"})),
            patch.object(server, "STRIPE_SECRET_KEY", "sk_test"),
            patch.object(server.stripe.checkout.Session, "retrieve", return_value={
                "id": "cs_open",
                "status": "open",
                "payment_status": "unpaid",
            }),
            patch.object(server.stripe.checkout.Session, "expire") as expire,
        ):
            await server.delete_admin_booking("booking-open-stripe", Mock())

        expire.assert_called_once_with("cs_open")
        bookings.update_one.assert_awaited_once()

    async def test_new_booking_alert_contains_actionable_booking_details(self):
        booking = {
            "id": "1234567890abcdef",
            "client_name": "Jean Dupont",
            "client_phone": "06 12 34 56 78",
            "client_email": "jean@example.com",
            "pickup_address": "12 rue du Centre, 93220 Gagny, France",
            "dropoff_address": "10 avenue des Champs-Élysées, 75008 Paris, France",
            "pickup_date": "20/06/2027",
            "pickup_time": "10:30",
            "estimated_price": 40,
            "payment_status": "pending",
            "transfer_type": "disposition",
            "disposition_hours": 4,
            "vehicle_category_name": "Comfort Classique",
            "passenger_count": 3,
            "luggage_count": 2,
            "landing_page_path": "/vtc-paris",
            "utm_source": "google",
            "utm_campaign": "paris-vtc",
            "gclid": "test-gclid",
            "notes": "Accueil avec pancarte",
        }

        with patch.object(server, "send_booking_alert_email", AsyncMock(return_value=True)) as send:
            self.assertTrue(await server.send_admin_booking_alert(booking, "new_booking"))

        subject, html = send.await_args.args
        self.assertIn("Nouvelle demande NON PAYÉE", subject)
        self.assertIn("Gagny → Paris", subject)
        self.assertIn("40 €", subject)
        self.assertIn('href="tel:0612345678"', html)
        self.assertIn('href="mailto:jean@example.com"', html)
        self.assertIn("Non payé - en attente Stripe", html)
        self.assertIn("Mise à disposition (4 h)", html)
        self.assertIn("Comfort Classique", html)
        self.assertIn("Accueil avec pancarte", html)
        self.assertIn("utm_source=google", html)
        self.assertIn("Ouvrir l'administration", html)

    async def test_invoice_booking_is_not_described_as_waiting_for_stripe(self):
        booking = {
            "id": "1234567890abcdef",
            "client_name": "Jean Dupont",
            "client_email": "jean@example.com",
            "client_phone": "0612345678",
            "pickup_address": "Gagny",
            "dropoff_address": "Paris",
            "pickup_date": "20/06/2027",
            "pickup_time": "10:30",
            "estimated_price": 40,
            "payment_status": "pending",
            "payment_method": "invoice",
            "transfer_type": "simple",
        }

        with patch.object(server, "send_booking_alert_email", AsyncMock(return_value=True)) as send:
            await server.send_admin_booking_alert(booking, "new_booking")

        self.assertIn("Non payé - paiement sur facture", send.await_args.args[1])
        self.assertNotIn("en attente Stripe", send.await_args.args[1])

    async def test_new_booking_subject_removes_address_line_breaks(self):
        booking = {
            "id": "1234567890abcdef",
            "client_name": "Jean Dupont",
            "client_email": "jean@example.com",
            "client_phone": "0612345678",
            "pickup_address": "Gagny\nBcc: attack@example.com",
            "dropoff_address": "Paris",
            "pickup_date": "20/06/2027",
            "pickup_time": "10:30",
            "estimated_price": 40,
            "payment_status": "pending",
            "transfer_type": "simple",
        }

        with patch.object(server, "send_booking_alert_email", AsyncMock(return_value=True)) as send:
            await server.send_admin_booking_alert(booking, "new_booking")

        self.assertNotIn("\n", send.await_args.args[0])
        self.assertNotIn("\r", send.await_args.args[0])

    async def test_payment_confirmation_alert_is_short_and_clickable(self):
        booking = {
            "id": "1234567890abcdef",
            "client_name": "Jean Dupont",
            "client_phone": "+33 6 12 34 56 78",
        }

        with patch.object(server, "send_booking_alert_email", AsyncMock(return_value=True)) as send:
            self.assertTrue(await server.send_admin_booking_alert(
                booking,
                "payment_confirmed",
                payment_amount=40,
            ))

        subject, html = send.await_args.args
        self.assertIn("Paiement confirmé", subject)
        self.assertIn("40 €", subject)
        self.assertIn('href="tel:+33612345678"', html)
        self.assertIn("12345678", html)
        self.assertNotIn("Ouvrir l'administration", html)

    async def test_admin_can_request_a_real_alert_delivery_test(self):
        with (
            patch.object(server, "require_admin", AsyncMock(return_value={"id": "admin", "name": "Admin"})),
            patch.object(server, "get_commission_settings", AsyncMock(
                return_value={"booking_alert_email": "admin@example.com"}
            )),
            patch.object(server, "send_booking_alert_email", AsyncMock(return_value=True)) as send,
        ):
            result = await server.test_admin_booking_alert(Mock())

        self.assertEqual(result["recipient"], "admin@example.com")
        self.assertTrue(result["sent"])
        self.assertIn("Test des alertes", send.await_args.args[0])

    async def test_smtp_alert_uses_configured_recipient(self):
        settings = {"booking_alert_email": "admin@gmail.com"}
        sent = []

        def capture(message, host, port, username, password, use_tls):
            sent.append((message, host, port, username, password, use_tls))

        with (
            patch.object(server, "get_commission_settings", AsyncMock(return_value=settings)),
            patch.object(server.asyncio, "to_thread", side_effect=lambda fn, *args: fn(*args)),
            patch.object(server, "_send_smtp_message", side_effect=capture),
            patch.dict(os.environ, {
                "SMTP_HOST": "smtp.example.com",
                "SMTP_PORT": "587",
                "SMTP_USERNAME": "reservation@example.com",
                "SMTP_PASSWORD": "secret",
                "SMTP_FROM_EMAIL": "reservation@example.com",
                "SMTP_USE_TLS": "true",
            }),
        ):
            result = await server.send_booking_alert_email("Nouvelle course", "<p>Test</p>")

        self.assertTrue(result)
        message, host, port, username, password, use_tls = sent[0]
        self.assertIsInstance(message, EmailMessage)
        self.assertEqual(message["To"], "admin@gmail.com")
        self.assertEqual(message["From"], "reservation@example.com")
        self.assertEqual((host, port, username, password, use_tls), (
            "smtp.example.com", 587, "reservation@example.com", "secret", True
        ))

    async def test_alert_falls_back_to_brevo_when_smtp_is_not_configured(self):
        with (
            patch.object(server, "get_commission_settings", AsyncMock(return_value={})),
            patch.object(server, "send_notification_email", AsyncMock(return_value=True)) as send_brevo,
            patch.dict(os.environ, {"SMTP_HOST": "", "BREVO_RESERVATION_SENDER_EMAIL": "reservation@econnect-vtc.com"}, clear=False),
        ):
            self.assertTrue(await server.send_booking_alert_email("Sujet", "<p>Test</p>"))
        send_brevo.assert_awaited_once_with(
            "reservation@econnect-vtc.com", "Sujet", "<p>Test</p>",
            sender_email="reservation@econnect-vtc.com",
        )

    def test_port_465_uses_implicit_ssl_without_starttls(self):
        class Connection:
            def __init__(self):
                self.ehlo = Mock()
                self.starttls = Mock()
                self.login = Mock()
                self.send_message = Mock()
            def __enter__(self):
                return self
            def __exit__(self, exc_type, exc, tb):
                return None

        connection = Connection()
        with patch.object(server.smtplib, "SMTP_SSL", return_value=connection) as smtp_ssl, \
                patch.object(server.smtplib, "SMTP") as smtp:
            server._send_smtp_message(
                EmailMessage(), "smtp.hostinger.com", 465, "reservation@econnect-vtc.com", "secret", True,
            )
        smtp_ssl.assert_called_once_with("smtp.hostinger.com", 465, timeout=20)
        smtp.assert_not_called()
        connection.starttls.assert_not_called()
        connection.login.assert_called_once_with("reservation@econnect-vtc.com", "secret")

    async def test_alert_falls_back_to_brevo_when_smtp_fails(self):
        with (
            patch.object(server, "get_commission_settings", AsyncMock(return_value={})),
            patch.object(server.asyncio, "to_thread", AsyncMock(side_effect=OSError("SMTP down"))),
            patch.object(server, "send_notification_email", AsyncMock(return_value=True)) as send_brevo,
            patch.dict(os.environ, {"SMTP_HOST": "smtp.example.com", "SMTP_PORT": "587"}, clear=False),
        ):
            self.assertTrue(await server.send_booking_alert_email("Sujet", "<p>Test</p>"))
        self.assertEqual(send_brevo.await_args.args[0], "reservation@econnect-vtc.com")

    async def test_driver_cancellation_alert_uses_smtp_transport(self):
        with patch.object(server, "send_admin_booking_alert", AsyncMock(return_value=True)) as send_alert:
            result = await server.send_driver_cancellation_to_admins(
                {"id": "abcdef123456"},
                {"name": "Chauffeur"},
                "Indisponible",
            )

        self.assertEqual(result, 1)
        send_alert.assert_awaited_once_with(
            {"id": "abcdef123456"},
            "driver_cancellation",
            reason="Indisponible",
            actor_name="Chauffeur",
        )

    async def test_notification_wrapper_reports_delivery_failure_without_raising(self):
        with patch.object(server, "send_admin_booking_alert", AsyncMock(return_value=False)):
            self.assertFalse(await server._notify_admin_booking_alert({"id": "booking-1"}, "new_booking"))


if __name__ == "__main__":
    unittest.main()
