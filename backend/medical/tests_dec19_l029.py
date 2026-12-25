"""L-029: مسودة فاتورة الزيارة قابلة للتعديل، وزر المطالبة يختفي بعد التقديم.

قبل الإصلاح: المسودة لا تُعدَّل إطلاقًا (لا PATCH في الـViewSet) — خطأ في
رسم الكشف يعني حذف الفاتورة وإعادة إصدارها؛ والواجهة تعرض «تقديم مطالبة
تأمين» حتى بعد تقديمها.
"""

from decimal import Decimal

from medical.models import VisitInvoice
from medical.tests import MedicalBase


class DraftInvoiceEditTests(MedicalBase):
    def test_draft_fee_can_be_edited_and_total_recalculated(self):
        visit = self._make_visit()
        invoice = self._make_invoice(visit["id"], fee="200")
        resp = self.client.patch(
            f"/api/medical/visit-invoices/{invoice['id']}/",
            {"examination_fee": "350", "notes": "تصحيح رسم الكشف"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Decimal(resp.data["examination_fee"]), Decimal("350"))
        self.assertEqual(Decimal(resp.data["total_amount"]), Decimal("350"))
        row = VisitInvoice.objects.get(pk=invoice["id"])
        self.assertEqual(row.examination_fee, Decimal("350"))
        exam_line = row.lines.get(kind="EXAMINATION")
        self.assertEqual(exam_line.amount, Decimal("350"))

    def test_posted_invoice_cannot_be_edited(self):
        visit = self._make_visit()
        invoice = self._make_invoice(visit["id"], fee="200")
        self._post_invoice(invoice["id"])
        resp = self.client.patch(
            f"/api/medical/visit-invoices/{invoice['id']}/", {"examination_fee": "100"}, format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(VisitInvoice.objects.get(pk=invoice["id"]).examination_fee, Decimal("200"))

    def test_negative_fee_refused(self):
        visit = self._make_visit()
        invoice = self._make_invoice(visit["id"], fee="200")
        resp = self.client.patch(
            f"/api/medical/visit-invoices/{invoice['id']}/", {"examination_fee": "-50"}, format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_invoice_exposes_claim_so_button_hides(self):
        visit = self._make_visit()
        invoice = self._make_invoice(visit["id"], fee="300")
        self._post_invoice(invoice["id"])
        before = self.client.get(f"/api/medical/visit-invoices/{invoice['id']}/")
        self.assertIsNone(before.data["claim_id"])

        submitted = self.client.post(f"/api/medical/visit-invoices/{invoice['id']}/submit_claim/", {}, format="json")
        self.assertEqual(submitted.status_code, 201, submitted.content)
        after = self.client.get(f"/api/medical/visit-invoices/{invoice['id']}/")
        self.assertEqual(after.data["claim_id"], submitted.data["id"])
        self.assertEqual(after.data["claim_status"], "SUBMITTED")
