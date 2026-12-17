"""الفواتير المرفوضة: قائمة «مرفوضة» وإعادة إرسال بعد الإصلاح.

الرفض يُخزَّن مع الفاتورة (السبب في `last_error`)، والحمولة المخزّنة في
الطلب المرفوض تخصّ الفاتورة قبل الإصلاح — فإعادة الإرسال تبني حمولة
جديدة من بيانات الفاتورة الحالية.
"""

from __future__ import annotations

from unittest import mock

from rest_framework.test import APIClient

from .clients import HttpResponse
from .models import EInvoiceRecord, EInvoiceSubmission, IntegrationSettings
from .services import process_submission, queue_submission
from .tests_tax_integration import FakeTransport, TaxSubmissionBase

REJECTED_BODY = {"rejectedDocuments": [{"error": {"message": "رقم ضريبي غير صحيح"}}]}


class RejectedInvoiceTests(TaxSubmissionBase):
    authority = IntegrationSettings.Authority.ETA

    def setUp(self):
        super().setUp()
        self.api = APIClient()
        self.api.force_authenticate(user=self.user)

    def _rejected_invoice(self):
        invoice = self._posted_invoice()
        submission = queue_submission(invoice)
        transport = FakeTransport([HttpResponse(200, {"access_token": "tok"}), HttpResponse(200, REJECTED_BODY)])
        with mock.patch("integrations.clients.default_transport", return_value=transport):
            process_submission(submission)
        return invoice, EInvoiceRecord.objects.get(sales_invoice=invoice)

    def test_rejection_reason_is_stored_on_record(self):
        _invoice, record = self._rejected_invoice()
        self.assertEqual(record.status, EInvoiceRecord.Status.REJECTED)
        self.assertIn("رقم ضريبي غير صحيح", record.last_error)

    def test_rejected_filter_lists_only_rejected(self):
        _invoice, record = self._rejected_invoice()
        response = self.api.get("/api/integrations/einvoice-records/?status=rejected")
        self.assertEqual(response.status_code, 200, response.content)
        ids = [row["id"] for row in response.data.get("results", response.data)]
        self.assertEqual(ids, [record.pk])

    def test_unknown_status_filter_is_rejected(self):
        response = self.api.get("/api/integrations/einvoice-records/?status=bogus")
        self.assertEqual(response.status_code, 400)

    def test_resubmit_queues_fresh_payload_for_rejected_invoice(self):
        _invoice, record = self._rejected_invoice()
        before = EInvoiceSubmission.objects.filter(record=record).count()

        response = self.api.post(f"/api/integrations/einvoice-records/{record.pk}/resubmit/", format="json")

        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(EInvoiceSubmission.objects.filter(record=record).count(), before + 1)
        record.refresh_from_db()
        self.assertEqual(record.status, EInvoiceRecord.Status.PENDING)

    def test_resubmit_refuses_non_rejected_record(self):
        invoice = self._posted_invoice()
        submission = queue_submission(invoice)
        transport = FakeTransport(
            [HttpResponse(200, {"access_token": "tok"}), HttpResponse(200, {"acceptedDocuments": [{"uuid": "U1"}]})]
        )
        with mock.patch("integrations.clients.default_transport", return_value=transport):
            process_submission(submission)
        record = EInvoiceRecord.objects.get(sales_invoice=invoice)

        response = self.api.post(f"/api/integrations/einvoice-records/{record.pk}/resubmit/", format="json")

        self.assertEqual(response.status_code, 400)
