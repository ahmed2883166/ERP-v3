"""M-076: إعادة إصدار فاتورة بعد شطب دواء — التكلفة تعود مع الإيراد.

قبل الإصلاح: عكس الفاتورة بعد صرف الدواء يشطبه إلى 5700 (شطب أدوية مصروفة).
إعادة إصدار فاتورة للزيارة كانت تُعيد الإيراد وتُبقي التكلفة في 5700 —
إيراد بلا تكلفة، وشطب لم يبقَ له معنى (الدواء فُوتر فعلًا).
"""

from decimal import Decimal

from django.db.models import Sum

from accounting.models import JournalLine
from medical.models import VisitInvoice
from medical.tests import MedicalBase


class ReissueAfterWriteoffTests(MedicalBase):
    def _written_off_visit(self, fee="200"):
        visit = self._make_visit()
        product = self._make_product()
        rx = self._make_prescription(visit["id"], product, qty="2")
        self._dispense(rx["id"])
        invoice = self._make_invoice(visit["id"], fee=fee)
        posted = self._post_invoice(invoice["id"])
        resp = self.client.post(f"/api/medical/visit-invoices/{posted['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return visit

    def _balance(self, company, code):
        totals = JournalLine.objects.filter(entry__company=company, account__code=code).aggregate(
            debit=Sum("debit"), credit=Sum("credit")
        )
        return (totals["debit"] or Decimal("0")) - (totals["credit"] or Decimal("0"))

    def test_reissue_restores_medicine_cost(self):
        visit = self._written_off_visit()
        writeoff_before = self._balance(self.company, "5700")
        self.assertGreater(writeoff_before, Decimal("0"))

        reissued = self._make_invoice(visit["id"], fee="200")
        posted = self._post_invoice(reissued["id"])
        row = VisitInvoice.objects.get(pk=posted["id"])
        self.assertEqual(row.status, VisitInvoice.Status.POSTED)
        # الشطب صار صفرًا: التكلفة عادت إلى 5000 مع الإيراد.
        self.assertEqual(self._balance(self.company, "5700"), Decimal("0"))
        self.assertTrue(row.lines.filter(kind="MEDICINE").exists())

    def test_second_reversal_writes_off_again(self):
        visit = self._written_off_visit()
        reissued = self._make_invoice(visit["id"], fee="200")
        posted = self._post_invoice(reissued["id"])
        self.assertEqual(self._balance(self.company, "5700"), Decimal("0"))

        resp = self.client.post(f"/api/medical/visit-invoices/{posted['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        # عكس ثالث: يُشطب الدواء من جديد (مرة واحدة للتكلفة).
        self.assertGreater(self._balance(self.company, "5700"), Decimal("0"))
