"""M-075: الزيارة المجانية (خصم ١٠٠٪) لا تعلق — تُفوتر بإجمالي صفر.

قبل الإصلاح: `post_visit_invoice` كان يرفض أي إجمالي ≤ 0، والزيارة لا تُلغى
ما دام لها فاتورة مسودة — فالزيارة المجانية عالقة: لا تُفوتر ولا تُلغى.
"""

from decimal import Decimal

from accounting.services import get_account

from .models import MedicalInvoiceAdjustmentItem, Patient, VisitInvoice
from .tests import MedicalBase


class FreeVisitTests(MedicalBase):
    def _full_discount(self):
        return MedicalInvoiceAdjustmentItem.objects.create(
            company=self.company,
            patient=Patient.objects.get(pk=self.patient["id"]),
            name="إعفاء كامل",
            kind="DEDUCTION",
            calc_type="PERCENT",
            value=Decimal("100"),
            account=get_account(self.company, "6100"),
            tax_rate=Decimal("0"),
            apply_by_default=True,
        )

    def test_free_visit_can_be_posted(self):
        self._full_discount()
        visit = self._make_visit()
        invoice = self._make_invoice(visit["id"], fee="300")
        self.assertEqual(Decimal(invoice["total_amount"]), Decimal("0"))
        posted = self._post_invoice(invoice["id"])
        row = VisitInvoice.objects.get(pk=posted["id"])
        self.assertEqual(row.status, VisitInvoice.Status.POSTED)
        self.assertEqual(row.total_amount, Decimal("0"))
        self.assertEqual(row.patient_share, Decimal("0"))
        self.assertEqual(row.insurance_share, Decimal("0"))
        self.assertIsNotNone(row.journal_entry_id)
        # القيد متوازن: إيراد 300 دائن مقابل خصم 300 مدين.
        entry = row.journal_entry
        debit = sum(line.debit for line in entry.lines.all())
        credit = sum(line.credit for line in entry.lines.all())
        self.assertEqual(debit, credit)
        self.assertEqual(visit["status"], "OPEN")

    def test_negative_total_refused(self):
        item = self._full_discount()
        item.value = Decimal("150")
        item.save(update_fields=("value",))
        visit = self._make_visit()
        invoice = self._make_invoice(visit["id"], fee="300")
        resp = self.client.post(f"/api/medical/visit-invoices/{invoice['id']}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_invoice_without_any_amount_refused(self):
        visit = self._make_visit()
        invoice = self._make_invoice(visit["id"], fee="0")
        resp = self.client.post(f"/api/medical/visit-invoices/{invoice['id']}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("بلا مبالغ", str(resp.data))
