import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "test_db")
os.environ.setdefault("JWT_SECRET", "test-jwt-secret")

backend_dir = os.path.join(os.path.dirname(__file__), "..", "backend")
sys.path.insert(0, backend_dir)

import email_service  # noqa: E402
import server  # noqa: E402


class _FakeConfiguration:
    def __init__(self):
        self.api_key = {}


class _FakeApiClient:
    def __init__(self, _configuration):
        pass

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class _FakeSendSmtpEmail:
    def __init__(self, **kwargs):
        self.kwargs = kwargs


class _FakeApiException(Exception):
    def __init__(self, status=None, message="error"):
        super().__init__(message)
        self.status = status


def _make_brevo_sdk(sent_payloads, raise_exception=None):
    class _FakeTransactionalEmailsApi:
        def __init__(self, _api_client):
            pass

        def send_transac_email(self, request):
            sent_payloads.append(request.kwargs)
            if raise_exception:
                raise raise_exception
            return SimpleNamespace(message_id="msg-123")

    return SimpleNamespace(
        Configuration=_FakeConfiguration,
        ApiClient=_FakeApiClient,
        TransactionalEmailsApi=_FakeTransactionalEmailsApi,
        SendSmtpEmail=_FakeSendSmtpEmail,
    )


class TestBookingShortReference(unittest.TestCase):
    def test_reference_normalizes_and_truncates_display_only(self):
        for booking_id, expected in (
            ("abcdef123456", "ABCDEF"),
            ("  abcdef123456 \n", "ABCDEF"),
            ("ab-c", "AB-C"),
            (12345678, "123456"),
            (None, "INCONNU"),
            ("", "INCONNU"),
            (" \t\n", "INCONNU"),
        ):
            with self.subTest(booking_id=booking_id):
                self.assertEqual(server.booking_short_reference(booking_id), expected)


class TestBrevoTransport(unittest.IsolatedAsyncioTestCase):
    async def test_default_sender_is_unchanged(self):
        sent_payloads = []
        with patch.dict(os.environ, {"BREVO_API_KEY": "brevo-test-key"}, clear=True), patch.object(
            email_service, "sib_api_v3_sdk", _make_brevo_sdk(sent_payloads)
        ), patch.object(email_service.asyncio, "to_thread", side_effect=lambda fn: fn()):
            self.assertTrue(await server.send_notification_email("client@example.com", "Sujet", "<p>HTML</p>"))

        self.assertEqual(sent_payloads[0]["sender"], {"email": "noreply@econnect-vtc.com", "name": "Econnect VTC"})
        self.assertNotIn("reply_to", sent_payloads[0])

    async def test_sender_selection_by_template_key(self):
        sent_payloads = []
        reservation_keys = (
            email_service.TEMPLATE_KEY_BOOKING_CREATED,
            email_service.TEMPLATE_KEY_QUOTE_AVAILABLE,
            email_service.TEMPLATE_KEY_PAYMENT_CONFIRMED,
            email_service.TEMPLATE_KEY_DRIVER_ASSIGNED,
            email_service.TEMPLATE_KEY_DRIVER_ASSIGNED_CLIENT,
            email_service.TEMPLATE_KEY_DRIVER_DOCUMENTS,
            email_service.TEMPLATE_KEY_BOOKING_COMPLETED,
            email_service.TEMPLATE_KEY_INVOICE,
            email_service.TEMPLATE_KEY_CANCELLATION,
        )
        default_keys = (
            email_service.TEMPLATE_KEY_ACCOUNT_ACTIVATION,
            email_service.TEMPLATE_KEY_PASSWORD_RESET,
            email_service.TEMPLATE_KEY_ADMIN_MESSAGE,
            None,
            "unknown",
        )
        with patch.dict(
            os.environ,
            {
                "BREVO_API_KEY": "brevo-test-key",
                "BREVO_SENDER_EMAIL": "noreply@example.com",
                "BREVO_SENDER_NAME": "Configured Sender",
                "BREVO_RESERVATION_SENDER_EMAIL": "reservation@example.com",
                "BREVO_TEMPLATE_INVOICE": "2001",
            },
            clear=True,
        ), patch.object(email_service, "sib_api_v3_sdk", _make_brevo_sdk(sent_payloads)), patch.object(
            email_service.asyncio, "to_thread", side_effect=lambda fn: fn()
        ):
            for template_key in reservation_keys + default_keys:
                with self.subTest(template_key=template_key):
                    self.assertTrue(await server.send_notification_email(
                        "client@example.com", "Sujet", "<p>HTML</p>", template_key=template_key
                    ))
                    expected_email = (
                        "reservation@example.com" if template_key in reservation_keys else "noreply@example.com"
                    )
                    self.assertEqual(
                        sent_payloads[-1]["sender"], {"email": expected_email, "name": "Configured Sender"}
                    )

    async def test_reservation_sender_falls_back_to_default(self):
        sent_payloads = []
        with patch.dict(
            os.environ,
            {"BREVO_API_KEY": "brevo-test-key", "BREVO_SENDER_EMAIL": "configured@example.com"},
            clear=True,
        ), patch.object(email_service, "sib_api_v3_sdk", _make_brevo_sdk(sent_payloads)), patch.object(
            email_service.asyncio, "to_thread", side_effect=lambda fn: fn()
        ):
            for reservation_sender in (None, ""):
                with self.subTest(reservation_sender=reservation_sender):
                    if reservation_sender is not None:
                        os.environ["BREVO_RESERVATION_SENDER_EMAIL"] = reservation_sender
                    self.assertTrue(await server.send_notification_email(
                        "client@example.com", "Sujet", "<p>HTML</p>",
                        template_key=email_service.TEMPLATE_KEY_BOOKING_CREATED,
                    ))
                    self.assertEqual(sent_payloads[-1]["sender"]["email"], "configured@example.com")

    async def test_reply_to_is_included_when_configured(self):
        sent_payloads = []
        with patch.dict(
            os.environ,
            {"BREVO_API_KEY": "brevo-test-key", "BREVO_REPLY_TO_EMAIL": "support@example.com"},
            clear=True,
        ), patch.object(email_service, "sib_api_v3_sdk", _make_brevo_sdk(sent_payloads)), patch.object(
            email_service.asyncio, "to_thread", side_effect=lambda fn: fn()
        ):
            self.assertTrue(await server.send_notification_email("client@example.com", "Sujet", "<p>HTML</p>"))
            self.assertEqual(sent_payloads[-1]["reply_to"], {"email": "support@example.com"})
            self.assertTrue(await server.send_notification_email(
                "client@example.com", "Sujet", "<p>HTML</p>", reply_to=""
            ))
            self.assertNotIn("reply_to", sent_payloads[-1])

    async def test_explicit_sender_and_reply_to_override_configuration(self):
        sent_payloads = []
        with patch.dict(
            os.environ,
            {
                "BREVO_API_KEY": "brevo-test-key",
                "BREVO_RESERVATION_SENDER_EMAIL": "reservation@example.com",
                "BREVO_SENDER_NAME": "Configured Sender",
                "BREVO_REPLY_TO_EMAIL": "support@example.com",
            },
            clear=True,
        ), patch.object(email_service, "sib_api_v3_sdk", _make_brevo_sdk(sent_payloads)), patch.object(
            email_service.asyncio, "to_thread", side_effect=lambda fn: fn()
        ):
            self.assertTrue(await server.send_notification_email(
                "client@example.com", "Sujet", "<p>HTML</p>",
                template_key=email_service.TEMPLATE_KEY_INVOICE,
                sender_email="custom@example.com",
                sender_name="Custom Sender",
                reply_to="custom-reply@example.com",
            ))

        self.assertEqual(sent_payloads[0]["sender"], {"email": "custom@example.com", "name": "Custom Sender"})
        self.assertEqual(sent_payloads[0]["reply_to"], {"email": "custom-reply@example.com"})

    async def test_send_notification_email_html_fallback_without_template(self):
        sent_payloads = []
        sdk = _make_brevo_sdk(sent_payloads)
        with patch.dict(
            os.environ,
            {
                "BREVO_API_KEY": "brevo-test-key",
                "BREVO_SENDER_EMAIL": "noreply@test.com",
                "BREVO_SENDER_NAME": "Test Sender",
            },
            clear=False,
        ), patch.object(email_service, "sib_api_v3_sdk", sdk), patch.object(
            email_service.asyncio, "to_thread", side_effect=lambda fn: fn()
        ):
            result = await server.send_notification_email("client@example.com", "Sujet", "<p>HTML fallback</p>")

        self.assertTrue(result)
        self.assertEqual(len(sent_payloads), 1)
        payload = sent_payloads[0]
        self.assertEqual(payload["sender"], {"email": "noreply@test.com", "name": "Test Sender"})
        self.assertEqual(payload["subject"], "Sujet")
        self.assertEqual(payload["html_content"], "<p>HTML fallback</p>")
        self.assertNotIn("template_id", payload)

    async def test_send_notification_email_uses_template_id_and_dynamic_params(self):
        sent_payloads = []
        sdk = _make_brevo_sdk(sent_payloads)
        with patch.dict(
            os.environ,
            {
                "BREVO_API_KEY": "brevo-test-key",
                "BREVO_TEMPLATE_PAYMENT_CONFIRMED": "2001",
            },
            clear=False,
        ), patch.object(email_service, "sib_api_v3_sdk", sdk), patch.object(
            email_service.asyncio, "to_thread", side_effect=lambda fn: fn()
        ):
            result = await server.send_notification_email(
                "client@example.com",
                "Sujet",
                "<p>HTML fallback</p>",
                template_key=email_service.TEMPLATE_KEY_PAYMENT_CONFIRMED,
                template_params={"CLIENT_NAME": "Client", "BOOKING_ID": "book-1"},
            )

        self.assertTrue(result)
        payload = sent_payloads[0]
        self.assertEqual(payload["template_id"], 2001)
        self.assertEqual(payload["params"]["CLIENT_NAME"], "Client")
        self.assertEqual(payload["params"]["BOOKING_ID"], "book-1")
        self.assertNotIn("html_content", payload)

    async def test_send_notification_email_supports_pdf_attachment(self):
        sent_payloads = []
        sdk = _make_brevo_sdk(sent_payloads)
        with patch.dict(os.environ, {"BREVO_API_KEY": "brevo-test-key"}, clear=False), patch.object(
            email_service, "sib_api_v3_sdk", sdk
        ), patch.object(email_service.asyncio, "to_thread", side_effect=lambda fn: fn()):
            result = await server.send_notification_email(
                "client@example.com",
                "Facture",
                "<p>Facture</p>",
                attachment_bytes=b"%PDF-1.4",
                attachment_filename="facture.pdf",
            )

        self.assertTrue(result)
        attachment = sent_payloads[0]["attachment"][0]
        self.assertEqual(attachment["name"], "facture.pdf")
        self.assertEqual(attachment["content"], "JVBERi0xLjQ=")

    async def test_send_notification_email_without_api_key_returns_false(self):
        with patch.dict(os.environ, {"BREVO_API_KEY": ""}, clear=False):
            result = await server.send_notification_email("client@example.com", "Sujet", "<p>HTML</p>")
        self.assertFalse(result)

    async def test_invalid_template_id_falls_back_to_html(self):
        sent_payloads = []
        sdk = _make_brevo_sdk(sent_payloads)
        with patch.dict(
            os.environ,
            {"BREVO_API_KEY": "brevo-test-key", "BREVO_TEMPLATE_PAYMENT_CONFIRMED": "not_an_int"},
            clear=False,
        ), patch.object(email_service, "sib_api_v3_sdk", sdk), patch.object(
            email_service.asyncio, "to_thread", side_effect=lambda fn: fn()
        ):
            result = await server.send_notification_email(
                "client@example.com",
                "Sujet",
                "<p>Fallback</p>",
                template_key=email_service.TEMPLATE_KEY_PAYMENT_CONFIRMED,
                template_params={"CLIENT_NAME": "Client"},
            )

        self.assertTrue(result)
        payload = sent_payloads[0]
        self.assertEqual(payload["html_content"], "<p>Fallback</p>")
        self.assertNotIn("template_id", payload)

    async def test_missing_template_id_falls_back_to_html(self):
        sent_payloads = []
        sdk = _make_brevo_sdk(sent_payloads)
        with patch.dict(os.environ, {"BREVO_API_KEY": "brevo-test-key"}, clear=False), patch.object(
            email_service, "sib_api_v3_sdk", sdk
        ), patch.object(email_service.asyncio, "to_thread", side_effect=lambda fn: fn()):
            result = await server.send_notification_email(
                "client@example.com",
                "Sujet",
                "<p>Fallback missing template</p>",
                template_key=email_service.TEMPLATE_KEY_PAYMENT_CONFIRMED,
                template_params={"CLIENT_NAME": "Client"},
            )

        self.assertTrue(result)
        payload = sent_payloads[0]
        self.assertEqual(payload["html_content"], "<p>Fallback missing template</p>")
        self.assertNotIn("template_id", payload)

    async def test_brevo_api_exception_is_handled_without_logging_secrets(self):
        sent_payloads = []
        secret_token = "token-secret-123456"
        api_exception = _FakeApiException(status=401, message=f"unauthorized {secret_token}")
        sdk = _make_brevo_sdk(sent_payloads, raise_exception=api_exception)
        with patch.dict(os.environ, {"BREVO_API_KEY": "xkeysib-secret-key"}, clear=False), patch.object(
            email_service, "sib_api_v3_sdk", sdk
        ), patch.object(email_service, "ApiException", _FakeApiException), patch.object(
            email_service.asyncio, "to_thread", side_effect=lambda fn: fn()
        ), self.assertLogs(email_service.logger, level="ERROR") as captured_logs:
            result = await server.send_notification_email(
                "client@example.com",
                "Reset",
                f"<p>{secret_token}</p>",
            )

        self.assertFalse(result)
        joined_logs = " ".join(captured_logs.output)
        self.assertNotIn(secret_token, joined_logs)
        self.assertNotIn("xkeysib-secret-key", joined_logs)


class TestTemplateSelectionForBusinessFlows(unittest.IsolatedAsyncioTestCase):
    def _booking_for_email(self):
        return {
            "id": "quote123456789",
            "client_email": "client@example.com",
            "client_name": "<Client & Test>",
            "pickup_date": "10/06/2026",
            "pickup_time": "10:00",
            "pickup_address": "<Paris>",
            "dropoff_address": "CDG",
            "estimated_price": 120.0,
        }

    async def test_quote_and_completion_use_their_configured_brevo_templates(self):
        sent_payloads = []
        sdk = _make_brevo_sdk(sent_payloads)
        bookings = SimpleNamespace(find_one=AsyncMock(return_value={}), update_one=AsyncMock())
        with patch.object(server, "db", SimpleNamespace(bookings=bookings)), patch.object(
            server, "get_commission_settings", AsyncMock(return_value={})
        ), patch.object(
            server, "generate_and_store_document", AsyncMock(return_value=(b"%PDF-test", {}))
        ), patch.dict(
            os.environ,
            {
                "BREVO_API_KEY": "brevo-test-key",
                "BREVO_TEMPLATE_QUOTE_AVAILABLE": "3001",
                "BREVO_TEMPLATE_BOOKING_COMPLETED": "3002",
            },
            clear=False,
        ), patch.object(email_service, "sib_api_v3_sdk", sdk), patch.object(
            email_service.asyncio, "to_thread", side_effect=lambda fn: fn()
        ):
            booking = self._booking_for_email()
            self.assertTrue(await server.send_quote_available_to_client(booking))
            self.assertTrue(await server.send_booking_completed_to_client(booking))

        quote_payload, completed_payload = sent_payloads
        self.assertEqual(quote_payload["template_id"], 3001)
        self.assertEqual(
            quote_payload["params"],
            {
                "CLIENT_NAME": "<Client & Test>",
                "BOOKING_ID": "QUOTE1",
                "BOOKING_REFERENCE": "QUOTE1",
                "PICKUP_DATE": booking["pickup_date"],
                "PICKUP_TIME": booking["pickup_time"],
                "PICKUP_ADDRESS": booking["pickup_address"],
                "DROPOFF_ADDRESS": booking["dropoff_address"],
                "AMOUNT": "120.00 €",
                "BOOKING_URL": f"{server.FRONTEND_URL}/fr/client/bookings",
            },
        )
        self.assertEqual(quote_payload["subject"], "📄 Votre devis Econnect VTC #QUOTE1")
        self.assertEqual(quote_payload["attachment"][0]["name"], "devis-QUOTE1.pdf")
        self.assertEqual(completed_payload["template_id"], 3002)
        self.assertEqual(completed_payload["params"]["BOOKING_ID"], "QUOTE1")
        self.assertEqual(completed_payload["params"]["BOOKING_URL"], f"{server.FRONTEND_URL}/fr/client/bookings")
        self.assertEqual(
            completed_payload["subject"],
            "Merci d'avoir voyagé avec Econnect VTC – course #QUOTE1",
        )
        self.assertEqual(bookings.update_one.await_count, 2)

    async def test_quote_and_completion_emails_fall_back_to_html_without_template_ids(self):
        sent_payloads = []
        sdk = _make_brevo_sdk(sent_payloads)
        bookings = SimpleNamespace(find_one=AsyncMock(return_value={}), update_one=AsyncMock())
        with patch.object(server, "db", SimpleNamespace(bookings=bookings)), patch.object(
            server, "get_commission_settings", AsyncMock(return_value={})
        ), patch.object(
            server, "generate_and_store_document", AsyncMock(return_value=(b"%PDF-test", {}))
        ), patch.dict(
            os.environ,
            {
                "BREVO_API_KEY": "brevo-test-key",
                "BREVO_TEMPLATE_QUOTE_AVAILABLE": "",
                "BREVO_TEMPLATE_BOOKING_COMPLETED": "",
            },
            clear=False,
        ), patch.object(email_service, "sib_api_v3_sdk", sdk), patch.object(
            email_service.asyncio, "to_thread", side_effect=lambda fn: fn()
        ):
            booking = self._booking_for_email()
            await server.send_quote_available_to_client(booking)
            await server.send_booking_completed_to_client(booking)

        self.assertNotIn("template_id", sent_payloads[0])
        self.assertIn(
            "Votre devis est prêt. Veuillez le consulter en pièce jointe",
            sent_payloads[0]["html_content"],
        )
        self.assertIn("&lt;Paris&gt;", sent_payloads[0]["html_content"])
        self.assertNotIn("template_id", sent_payloads[1])
        self.assertIn("Merci d'avoir voyagé avec Econnect VTC", sent_payloads[1]["html_content"])
        self.assertIn("&lt;Paris&gt;", sent_payloads[1]["html_content"])
        for payload in sent_payloads:
            self.assertIn("QUOTE1", payload["html_content"])
            self.assertNotIn(booking["id"], payload["html_content"])

    async def test_quote_and_completion_emails_are_not_resent_when_already_sent(self):
        booking = self._booking_for_email()
        send_email = AsyncMock()
        find_one = AsyncMock(
            side_effect=[
                {"quote_email_sent_at": "already-sent"},
                {"completed_email_sent_at": "already-sent"},
            ]
        )
        with patch.object(server, "send_notification_email", send_email), patch.object(
            server, "db", SimpleNamespace(bookings=SimpleNamespace(find_one=find_one, update_one=AsyncMock()))
        ):
            self.assertFalse(await server.send_quote_available_to_client(booking))
            self.assertFalse(await server.send_booking_completed_to_client(booking))
        send_email.assert_not_awaited()

    async def test_send_invoice_to_client_uses_invoice_template(self):
        booking = {
            "id": "booking-12345678",
            "client_email": "client@example.com",
            "client_name": "Client Test",
            "pickup_date": "10/06/2026",
            "pickup_time": "10:00",
            "pickup_address": "Paris",
            "dropoff_address": "CDG",
            "estimated_price": 120.0,
        }
        fake_bookings = SimpleNamespace(find_one=AsyncMock(return_value={}), update_one=AsyncMock())

        with patch.object(server, "db", SimpleNamespace(bookings=fake_bookings)), patch.object(
            server, "get_commission_settings", AsyncMock(return_value={"commission_rate": 0.1, "tva_commission_rate": 0.2})
        ), patch.object(
            server, "generate_and_store_document", AsyncMock(return_value=(b"%PDF-test", {"invoice_number": "000001"}))
        ), patch.object(server, "send_notification_email", AsyncMock(return_value=True)) as send_email:
            sent = await server.send_invoice_to_client(booking)

        self.assertTrue(sent)
        self.assertEqual(send_email.await_args.kwargs["template_key"], email_service.TEMPLATE_KEY_INVOICE)
        self.assertEqual(send_email.await_args.kwargs["template_params"]["BOOKING_ID"], server.booking_short_reference(booking["id"]))
        self.assertEqual(send_email.await_args.kwargs["template_params"]["BOOKING_REFERENCE"], server.booking_short_reference(booking["id"]))
        self.assertEqual(send_email.await_args.args[1], "📄 Votre facture Econnect VTC #BOOKIN")
        self.assertEqual(send_email.await_args.kwargs["attachment_filename"], "facture-BOOKIN.pdf")
        self.assertIn("BOOKIN", send_email.await_args.args[2])
        self.assertNotIn(booking["id"], send_email.await_args.args[2])
        fake_bookings.find_one.assert_awaited_once_with(
            {"id": booking["id"]}, {"_id": 0, "invoice_email_sent_at": 1}
        )

    async def test_activation_email_uses_account_activation_template(self):
        tokens = SimpleNamespace(insert_one=AsyncMock())
        mock_send = AsyncMock(return_value=True)
        with patch.object(server, "db", SimpleNamespace(email_verification_tokens=tokens)), patch.object(
            server, "send_notification_email", mock_send
        ):
            await server._create_and_send_activation_token("user-1", "user@example.com", "Test User")

        self.assertEqual(mock_send.await_args.kwargs["template_key"], email_service.TEMPLATE_KEY_ACCOUNT_ACTIVATION)
        self.assertIn("ACTIVATION_URL", mock_send.await_args.kwargs["template_params"])

    async def test_forgot_password_uses_password_reset_template(self):
        users = SimpleNamespace(find_one=AsyncMock(return_value={"id": "u1", "email": "user@example.com", "name": "User"}))
        tokens = SimpleNamespace(update_many=AsyncMock(), insert_one=AsyncMock())
        mock_send = AsyncMock(return_value=True)

        with patch.object(server, "db", SimpleNamespace(users=users, password_reset_tokens=tokens)), patch.object(
            server, "send_notification_email", mock_send
        ):
            await server.forgot_password(server.PasswordResetRequest(email="user@example.com"))

        self.assertEqual(mock_send.await_args.kwargs["template_key"], email_service.TEMPLATE_KEY_PASSWORD_RESET)
        self.assertIn("RESET_URL", mock_send.await_args.kwargs["template_params"])

    async def test_payment_confirmation_uses_payment_template(self):
        booking = {
            "id": "abcdef123456",
            "client_email": "client@example.com",
            "client_name": "Client",
            "pickup_date": "01/01/2026",
            "pickup_time": "12:00",
            "pickup_address": "Paris",
            "dropoff_address": "Lyon",
            "paid_amount": 99.5,
            "paid_currency": "eur",
        }
        with patch.object(server, "send_notification_email", AsyncMock(return_value=True)) as send_email:
            await server.send_booking_confirmation_to_client(booking)
        self.assertEqual(send_email.await_args.kwargs["template_key"], email_service.TEMPLATE_KEY_PAYMENT_CONFIRMED)
        self.assertEqual(
            send_email.await_args.args[1],
            "✅ Confirmation de réservation #ABCDEF - Econnect VTC",
        )
        self.assertEqual(send_email.await_args.kwargs["template_params"]["BOOKING_ID"], server.booking_short_reference(booking["id"]))
        self.assertEqual(send_email.await_args.kwargs["template_params"]["BOOKING_REFERENCE"], server.booking_short_reference(booking["id"]))
        self.assertIn("ABCDEF", send_email.await_args.args[2])
        self.assertNotIn(booking["id"], send_email.await_args.args[2])

    async def test_cancellation_confirmation_reaches_client_and_assigned_driver(self):
        booking = {
            "id": "abcdef123456",
            "driver_id": "driver-1",
            "client_email": "client@example.com",
            "client_name": "Client",
            "pickup_date": "03/03/2026",
            "pickup_time": "11:00",
            "pickup_address": "Paris",
            "dropoff_address": "Orly",
        }
        users = SimpleNamespace(find_one=AsyncMock(return_value={
            "id": "driver-1", "email": "driver@example.com", "name": "Chauffeur",
        }))
        with patch.object(server, "db", SimpleNamespace(users=users)), patch.object(
            server, "send_notification_email", AsyncMock(return_value=True)
        ) as send_email:
            await server.send_cancellation_confirmation_to_client(booking, "Indisponibilité", {
                "refund_status": "not_required",
            })
            await server.send_cancellation_confirmation_to_driver(booking, "Indisponibilité")
        self.assertEqual(send_email.await_count, 2)
        client_call, driver_call = send_email.await_args_list
        self.assertEqual(client_call.args[0], "client@example.com")
        self.assertIn("Course annulée", client_call.args[1])
        self.assertEqual(driver_call.args[0], "driver@example.com")
        self.assertIn("Course annulée", driver_call.args[1])
        self.assertEqual(client_call.kwargs["template_key"], email_service.TEMPLATE_KEY_CANCELLATION)
        self.assertEqual(driver_call.kwargs["template_key"], email_service.TEMPLATE_KEY_CANCELLATION_DRIVER)
        self.assertIn("course annulée", driver_call.args[2].lower())
        self.assertNotIn("Votre paiement a été reçu", driver_call.args[2])

    async def test_driver_withdrawal_notifies_client_about_reassignment(self):
        booking = {
            "id": "abcdef123456",
            "client_email": "client@example.com",
            "client_name": "Client",
            "pickup_date": "03/03/2026",
            "pickup_time": "11:00",
            "pickup_address": "Paris",
            "dropoff_address": "Orly",
        }
        with patch.object(server, "send_notification_email", AsyncMock(return_value=True)) as send_email:
            sent = await server.send_reassignment_notice_to_client(booking, "Indisponible")
        self.assertTrue(sent)
        self.assertIn("nouveau chauffeur", send_email.await_args.args[2])

    async def test_driver_assignment_uses_driver_template(self):
        booking = {
            "id": "abcdef123456",
            "pickup_date": "02/02/2026",
            "pickup_time": "10:30",
            "pickup_address": "Paris",
            "dropoff_address": "CDG",
            "transfer_type": "simple",
            "notes": "N/A",
        }
        driver = {"email": "driver@example.com"}
        client = {"name": "Client", "phone": "0102030405", "email": "client@example.com"}
        with patch.object(server, "send_notification_email", AsyncMock(return_value=True)) as send_email:
            await server.send_booking_notification_to_driver(driver, booking, client)
        self.assertIn("#ABCDEF", send_email.await_args.args[1])
        self.assertIn("ABCDEF", send_email.await_args.args[2])
        self.assertNotIn(booking["id"], send_email.await_args.args[2])

    async def test_driver_assignment_uses_guest_booking_client_details(self):
        booking = {
            "id": "book-guest",
            "client_id": None,
            "client_name": "Client sans compte",
            "client_phone": "0601020304",
            "client_email": "guest@example.com",
            "status": "QUOTE_ACCEPTED",
            "pickup_date": "02/02/2026",
            "pickup_time": "10:30",
            "pickup_address": "Paris",
            "dropoff_address": "CDG",
            "transfer_type": "simple",
        }
        driver = {"id": "driver-1", "name": "Chauffeur", "email": "driver@example.com"}
        bookings = SimpleNamespace(
            find_one=AsyncMock(return_value=booking),
            update_one=AsyncMock(return_value=SimpleNamespace(matched_count=1, modified_count=1)),
        )
        users = SimpleNamespace(find_one=AsyncMock(return_value=driver))
        booking_status_history = SimpleNamespace(insert_one=AsyncMock())

        with patch.object(server, "db", SimpleNamespace(
            bookings=bookings, users=users, booking_status_history=booking_status_history
        )), patch.object(
            server, "require_admin", AsyncMock(return_value={"id": "admin-1"})
        ), patch.object(server, "get_commission_settings", AsyncMock(return_value={})), patch.object(
            server, "generate_and_store_document", AsyncMock()
        ), patch.object(server, "send_notification_email", AsyncMock(return_value=True)) as send_email:
            await server.assign_booking_to_driver(
                booking["id"],
                server.AssignBooking(driver_id=driver["id"]),
                SimpleNamespace(base_url="https://example.com/"),
            )

        users.find_one.assert_awaited_once()
        booking_status_history.insert_one.assert_awaited_once()
        self.assertEqual(send_email.await_args.args[0], driver["email"])
        html_content = send_email.await_args.args[2]
        self.assertIn(booking["client_name"], html_content)
        self.assertIn(booking["client_phone"], html_content)
        self.assertIn(booking["client_email"], html_content)

    async def test_refund_confirmation_uses_cancellation_template(self):
        booking = {
            "id": "abcdef123456",
            "client_email": "client@example.com",
            "client_name": "Client",
            "pickup_date": "03/03/2026",
            "pickup_time": "11:00",
            "pickup_address": "Paris",
            "dropoff_address": "Orly",
            "paid_currency": "EUR",
        }
        refund_trace = {"refund_amount": 25.0, "refund_currency": "EUR", "refund_status": "succeeded"}
        with patch.object(server, "send_notification_email", AsyncMock(return_value=True)) as send_email:
            await server.send_refund_confirmation_to_client(booking, refund_trace)
        self.assertEqual(send_email.await_args.kwargs["template_key"], email_service.TEMPLATE_KEY_CANCELLATION)
        self.assertEqual(
            send_email.await_args.args[1],
            "💸 Remboursement effectué - Réservation #ABCDEF - Econnect VTC",
        )
        self.assertEqual(send_email.await_args.kwargs["template_params"]["BOOKING_ID"], server.booking_short_reference(booking["id"]))
        self.assertEqual(send_email.await_args.kwargs["template_params"]["BOOKING_REFERENCE"], server.booking_short_reference(booking["id"]))
        self.assertIn("ABCDEF", send_email.await_args.args[2])
        self.assertNotIn(booking["id"], send_email.await_args.args[2])

    async def test_admin_created_booking_emails_share_display_reference(self):
        booking = self._booking_for_email()
        for is_guest, template_key in (
            (False, email_service.TEMPLATE_KEY_BOOKING_CREATED),
            (True, email_service.TEMPLATE_KEY_ADMIN_MESSAGE),
        ):
            with self.subTest(is_guest=is_guest), patch.object(
                server, "send_notification_email", AsyncMock(return_value=True)
            ) as send_email:
                await server._send_admin_booking_notification(booking, is_guest, "deferred")
                self.assertEqual(send_email.await_count, 1)
                self.assertEqual(send_email.await_args.kwargs["template_key"], template_key)
                params = send_email.await_args.kwargs["template_params"]
                self.assertEqual(params["BOOKING_ID"], "QUOTE1")
                self.assertEqual(params["BOOKING_REFERENCE"], "QUOTE1")
                self.assertIn("#QUOTE1", send_email.await_args.args[1])
                self.assertIn("QUOTE1", send_email.await_args.args[2])
                self.assertNotIn(booking["id"], send_email.await_args.args[2])


if __name__ == "__main__":
    unittest.main()
