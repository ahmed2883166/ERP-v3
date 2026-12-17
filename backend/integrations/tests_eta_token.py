"""دورة حياة توكن ETA — التخزين والتجديد قبل الانتهاء، بلا أي شبكة.

التوثيق الرسمي (sdk.invoicing.eta.gov.eg) يوجب تخزين التوكن لمدته وطلب
توكن جديد قبل انتهائه، ويعدّ طلب توكن مع كل نداء نمطًا خاطئًا صريحًا.
هذه الاختبارات تثبت السلوك: توكن واحد يخدم عدة إرسالات، تجديد قرب
الانتهاء، احترام ``expires_in``، وإسقاط التوكن عند 401 أو تغيير الاعتماد.
"""

from __future__ import annotations

from datetime import timedelta
from unittest import mock

from django.utils import timezone

from .clients import ETA_DEFAULT_TOKEN_TTL, HttpResponse
from .models import EInvoiceSubmission, IntegrationSettings
from .serializers import IntegrationSettingsSerializer
from .services import process_submission, queue_submission
from .tests_tax_integration import FakeTransport, TaxSubmissionBase


def _accepted(uuid: str) -> HttpResponse:
    return HttpResponse(200, {"acceptedDocuments": [{"uuid": uuid}], "submissionId": f"SUB-{uuid}"})


def _token(value: str, expires_in: int | None = 3600) -> HttpResponse:
    body = {"access_token": value, "token_type": "Bearer"}
    if expires_in is not None:
        body["expires_in"] = expires_in
    return HttpResponse(200, body)


class EtaTokenCacheTests(TaxSubmissionBase):
    authority = IntegrationSettings.Authority.ETA

    def _submit(self, transport):
        invoice = self._posted_invoice()
        submission = queue_submission(invoice)
        with mock.patch("integrations.clients.default_transport", return_value=transport):
            return process_submission(submission)

    def _token_calls(self, transport):
        return [call for call in transport.calls if call["url"].endswith("/connect/token")]

    def test_one_token_serves_two_submissions(self):
        """الطلب الثاني لا يسأل خدمة الهوية توكنًا جديدًا."""
        transport = FakeTransport([_token("tok-1"), _accepted("U1"), _accepted("U2")])
        first = self._submit(transport)
        second = self._submit(transport)

        self.assertEqual(first.status, EInvoiceSubmission.Status.ACCEPTED)
        self.assertEqual(second.status, EInvoiceSubmission.Status.ACCEPTED)
        self.assertEqual(len(self._token_calls(transport)), 1)
        # كل إرسال استعمل التوكن نفسه.
        auth = [call["headers"]["Authorization"] for call in transport.calls if "documentsubmissions" in call["url"]]
        self.assertEqual(auth, ["Bearer tok-1", "Bearer tok-1"])

    def test_valid_cached_token_skips_identity_call(self):
        self.settings.eta_access_token = "cached-tok"
        self.settings.eta_token_expires_at = timezone.now() + timedelta(minutes=30)
        self.settings.save(update_fields=["eta_access_token", "eta_token_expires_at"])

        transport = FakeTransport([_accepted("U1")])
        submission = self._submit(transport)

        self.assertEqual(submission.status, EInvoiceSubmission.Status.ACCEPTED)
        self.assertEqual(self._token_calls(transport), [])
        self.assertEqual(transport.calls[0]["headers"]["Authorization"], "Bearer cached-tok")

    def test_token_renewed_before_expiry(self):
        """توكن قارب على الانتهاء لا يُستعمل — يُطلب بديل قبل الانتهاء."""
        self.settings.eta_access_token = "old-tok"
        self.settings.eta_token_expires_at = timezone.now() + timedelta(seconds=30)
        self.settings.save(update_fields=["eta_access_token", "eta_token_expires_at"])

        transport = FakeTransport([_token("fresh-tok"), _accepted("U1")])
        submission = self._submit(transport)

        self.assertEqual(submission.status, EInvoiceSubmission.Status.ACCEPTED)
        self.assertEqual(len(self._token_calls(transport)), 1)
        self.assertEqual(transport.calls[1]["headers"]["Authorization"], "Bearer fresh-tok")

    def test_expires_in_sets_stored_expiry(self):
        transport = FakeTransport([_token("tok", expires_in=3600), _accepted("U1")])
        self._submit(transport)

        self.settings.refresh_from_db()
        self.assertEqual(self.settings.eta_access_token, "tok")
        remaining = self.settings.eta_token_expires_at - timezone.now()
        self.assertGreater(remaining, timedelta(seconds=3500))
        self.assertLessEqual(remaining, timedelta(seconds=3600))

    def test_missing_expires_in_uses_documented_default(self):
        """بلا ``expires_in`` نأخذ المدة المعلنة في التوثيق (ساعة) لا رقمًا مخترعًا."""
        transport = FakeTransport([_token("tok", expires_in=None), _accepted("U1")])
        self._submit(transport)

        self.settings.refresh_from_db()
        remaining = self.settings.eta_token_expires_at - timezone.now()
        self.assertGreater(remaining, timedelta(seconds=ETA_DEFAULT_TOKEN_TTL - 120))
        self.assertLessEqual(remaining, timedelta(seconds=ETA_DEFAULT_TOKEN_TTL))

    def test_unauthorized_response_drops_token_and_retries_once(self):
        """401 يعني توكنًا منتهيًا: يُسقط ويُجدد مرة واحدة ثم ينجح الإرسال."""
        transport = FakeTransport(
            [_token("tok-1"), HttpResponse(401, {"error": "unauthorized"}), _token("tok-2"), _accepted("U1")]
        )
        submission = self._submit(transport)

        self.assertEqual(submission.status, EInvoiceSubmission.Status.ACCEPTED)
        self.assertEqual(len(self._token_calls(transport)), 2)
        auth = [call["headers"]["Authorization"] for call in transport.calls if "documentsubmissions" in call["url"]]
        self.assertEqual(auth, ["Bearer tok-1", "Bearer tok-2"])

    def test_unauthorized_after_renewal_fails_without_retry(self):
        transport = FakeTransport([_token("tok-1"), HttpResponse(401, {}), _token("tok-2"), HttpResponse(401, {})])
        submission = self._submit(transport)

        self.assertEqual(submission.status, EInvoiceSubmission.Status.FAILED)
        self.assertIsNone(submission.next_retry_at)

    def test_credentials_change_drops_cached_token(self):
        self.settings.eta_access_token = "stale-tok"
        self.settings.eta_token_expires_at = timezone.now() + timedelta(minutes=30)
        self.settings.save(update_fields=["eta_access_token", "eta_token_expires_at"])

        serializer = IntegrationSettingsSerializer(
            self.settings, data={"client_id": "other-client"}, partial=True, context={"company": self.company}
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()

        self.settings.refresh_from_db()
        self.assertEqual(self.settings.eta_access_token, "")
        self.assertIsNone(self.settings.eta_token_expires_at)

    def test_token_never_returned_by_api(self):
        self.settings.eta_access_token = "secret-tok"
        self.settings.eta_token_expires_at = timezone.now() + timedelta(minutes=30)
        self.settings.save(update_fields=["eta_access_token", "eta_token_expires_at"])

        data = IntegrationSettingsSerializer(self.settings, context={"company": self.company}).data
        self.assertNotIn("eta_access_token", data)
        self.assertNotIn("secret-tok", str(data))

    def test_token_requested_from_identity_service_not_api_host(self):
        """التوكن من خدمة الهوية الرسمية، والإرسال إلى مضيف الـAPI.

        العناوين من جدول البيئات في توثيق ETA: https://sdk.invoicing.eta.gov.eg/faq/
        """
        self.settings.api_base_url = ""
        self.settings.save(update_fields=["api_base_url"])

        transport = FakeTransport([_token("tok-1"), _accepted("U1")])
        submission = self._submit(transport)

        self.assertEqual(submission.status, EInvoiceSubmission.Status.ACCEPTED)
        token_url = self._token_calls(transport)[0]["url"]
        self.assertEqual(token_url, "https://id.preprod.eta.gov.eg/connect/token")
        submit_url = next(call["url"] for call in transport.calls if "documentsubmissions" in call["url"])
        self.assertTrue(submit_url.startswith("https://api.preprod.invoicing.eta.gov.eg/"))

    def test_manual_base_url_serves_token_and_documents(self):
        """عنوان يدوي (محاكي) يخدم الاثنين — لا يخرج طلب توكن لمضيف آخر."""
        transport = FakeTransport([_token("tok-1"), _accepted("U1")])
        self._submit(transport)

        token_url = self._token_calls(transport)[0]["url"]
        self.assertEqual(token_url, "https://sandbox.example/connect/token")
