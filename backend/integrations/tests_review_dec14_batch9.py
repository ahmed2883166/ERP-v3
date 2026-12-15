"""مراجعة 14/12/2026 — الدفعة 9: حدود الربط وETA/ZATCA.

- عنوان خدمة يدوي بلا https أو مضيف داخلي والأسرار تُرسل عليه.
- إعادة إرسال تلقائية بعد مهلة/5xx قد تكرر الفاتورة (نتيجة غير مؤكدة).
- أشكال رد غير متوقعة ترفع AttributeError بدل TransportError.
- جسم الخطأ الخام وتفاصيل الشبكة يدخلان رسالة المستخدم.
- قراءة رد الشبكة بلا حد حجم.
"""

import io
import urllib.error
from unittest import mock

from django.test import SimpleTestCase

from integrations.clients import (
    EtaClient,
    HttpResponse,
    TransportError,
    UrllibTransport,
    ZatcaClient,
    validate_base_url,
)
from integrations.models import EInvoiceSubmission
from integrations.tests_tax_integration import FakeTransport, TaxSubmissionBase


class BaseUrlValidationTests(SimpleTestCase):
    def test_plain_http_is_rejected(self):
        with self.assertRaises(ValueError):
            validate_base_url("http://api.example.com")

    def test_local_and_private_hosts_are_rejected(self):
        for url in (
            "https://localhost/x",
            "https://127.0.0.1/x",
            "https://10.1.2.3/x",
            "https://192.168.1.5/x",
            "https://[::1]/x",
        ):
            with self.assertRaises(ValueError, msg=url):
                validate_base_url(url)

    def test_userinfo_is_rejected(self):
        with self.assertRaises(ValueError):
            validate_base_url("https://user:pass@api.example.com")

    def test_public_https_is_accepted_and_normalized(self):
        self.assertEqual(validate_base_url("https://api.example.com/eta/"), "https://api.example.com/eta")


class TransportFailureTests(SimpleTestCase):
    def test_http_error_body_is_not_in_the_user_message(self):
        error = urllib.error.HTTPError(
            "https://api.example.com", 500, "boom", {}, io.BytesIO(b'{"detail":"s3cr3t-internal"}')
        )
        with mock.patch("urllib.request.urlopen", side_effect=error):
            with self.assertRaises(TransportError) as ctx:
                UrllibTransport().request("POST", "https://api.example.com", body=b"{}")
        exc = ctx.exception
        self.assertNotIn("s3cr3t-internal", str(exc))
        self.assertIn("s3cr3t-internal", exc.detail)
        self.assertTrue(exc.outcome_uncertain)

    def test_timeout_after_sending_is_uncertain(self):
        with mock.patch("urllib.request.urlopen", side_effect=TimeoutError("timed out")):
            with self.assertRaises(TransportError) as ctx:
                UrllibTransport().request("POST", "https://api.example.com", body=b"{}")
        self.assertTrue(ctx.exception.outcome_uncertain)

    def test_connection_refused_is_retryable_and_not_uncertain(self):
        refused = urllib.error.URLError(ConnectionRefusedError(111, "Connection refused"))
        with mock.patch("urllib.request.urlopen", side_effect=refused):
            with self.assertRaises(TransportError) as ctx:
                UrllibTransport().request("POST", "https://api.example.com", body=b"{}")
        self.assertTrue(ctx.exception.retryable)
        self.assertFalse(ctx.exception.outcome_uncertain)

    def test_oversized_response_is_rejected(self):
        class BigResponse:
            status = 200
            headers = {}

            def read(self, n=-1):
                return b"x" * (2 * 1024 * 1024 + 10)

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        with mock.patch("urllib.request.urlopen", return_value=BigResponse()):
            with self.assertRaises(TransportError) as ctx:
                UrllibTransport().request("POST", "https://api.example.com", body=b"{}")
        self.assertIn("أكبر من الحد", str(ctx.exception))


class MalformedResponseTests(SimpleTestCase):
    def _settings(self):
        return mock.Mock(
            api_base_url="https://api.example.com",
            environment="sandbox",
            client_id="cid",
            client_secret="secret",
            certificate="cert",
        )

    def test_eta_non_dict_document_raises_transport_error(self):
        transport = FakeTransport(
            [HttpResponse(200, {"access_token": "tok"}), HttpResponse(200, {"acceptedDocuments": ["نص"]})]
        )
        with self.assertRaises(TransportError):
            EtaClient(self._settings(), transport=transport).submit_document({"internalID": "1"})

    def test_eta_list_body_raises_transport_error(self):
        transport = FakeTransport([HttpResponse(200, {"access_token": "tok"}), HttpResponse(200, ["x"])])
        with self.assertRaises(TransportError):
            EtaClient(self._settings(), transport=transport).submit_document({"internalID": "1"})

    def test_zatca_bad_validation_results_shape_raises_transport_error(self):
        transport = FakeTransport([HttpResponse(200, {"validationResults": ["bad"], "clearanceStatus": "X"})])
        with self.assertRaises(TransportError):
            ZatcaClient(self._settings(), transport=transport).submit_signed_invoice(
                "<Invoice/>", invoice_hash="h", invoice_uuid="u"
            )

    def test_zatca_error_items_as_plain_strings_are_rejected_cleanly(self):
        transport = FakeTransport(
            [
                HttpResponse(
                    200,
                    {"validationResults": {"errorMessages": ["رمز ضريبي غير صحيح"]}, "clearanceStatus": "NOT_CLEARED"},
                )
            ]
        )
        from integrations.clients import SubmissionRejected

        with self.assertRaises(SubmissionRejected) as ctx:
            ZatcaClient(self._settings(), transport=transport).submit_signed_invoice(
                "<Invoice/>", invoice_hash="h", invoice_uuid="u"
            )
        self.assertIn("رمز ضريبي غير صحيح", str(ctx.exception))


class UncertainSubmissionTests(TaxSubmissionBase):
    authority = "eta"

    def test_uncertain_result_is_not_retried_automatically(self):
        transport = FakeTransport(
            [
                HttpResponse(200, {"access_token": "tok"}),
                TransportError("انقطاع", retryable=True, outcome_uncertain=True),
            ]
        )
        _invoice, submission, _record = self._submit(transport)
        self.assertEqual(submission.status, EInvoiceSubmission.Status.FAILED)
        self.assertIsNone(submission.next_retry_at)
        self.assertIn("غير مؤكدة", submission.error)
