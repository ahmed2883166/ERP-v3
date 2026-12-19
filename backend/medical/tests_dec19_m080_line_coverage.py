"""M-080 مرحلة ١: تغطية التأمين لكل بند، لا نسبة واحدة على إجمالي الفاتورة.

قبل الإصلاح: `post_visit_invoice` كان يحسب حصة التأمين = الإجمالي × نسبة
المريض، فبند غير مغطى (تجميل) كان يأخذ نفس نسبة الكشف، أو العكس — تغطية
بند مغطى تضيع لأن النسبة واحدة على الكل.

الآن: كل بند يحمل نسبته وقت إنشاء الفاتورة (لقطة)، والترحيل يجمع حصة كل
بند على حدة. بند بلا نسبة يرجع لنسبة المريض (فواتير قديمة).
"""

from decimal import Decimal

from medical.models import VisitInvoice, VisitInvoiceLine
from medical.tests import MedicalBase


class LineCoverageTests(MedicalBase):
    def test_mixed_coverage_split_per_line(self):
        visit = self._make_visit()
        lab = self._make_lab(visit["id"], price="200")
        self._record_result(lab["id"])
        invoice = self._make_invoice(visit["id"], fee="300")
        # البند غير المغطى (التحليل) نسبته صفر — كان يأخذ 70% من المريض.
        VisitInvoiceLine.objects.filter(invoice_id=invoice["id"], kind=VisitInvoiceLine.Kind.LAB).update(
            insurance_coverage_pct=Decimal("0")
        )
        posted = self._post_invoice(invoice["id"])
        row = VisitInvoice.objects.get(pk=posted["id"])
        # كشف 300 × 70% = 210، تحليل 200 × 0% = 0 → تأمين 210 ومريض 290.
        self.assertEqual(row.total_amount, Decimal("500"))
        self.assertEqual(row.insurance_share, Decimal("210"))
        self.assertEqual(row.patient_share, Decimal("290"))

    def test_full_coverage_line_pays_everything(self):
        visit = self._make_visit()
        invoice = self._make_invoice(visit["id"], fee="300")
        VisitInvoiceLine.objects.filter(invoice_id=invoice["id"]).update(insurance_coverage_pct=Decimal("100"))
        posted = self._post_invoice(invoice["id"])
        row = VisitInvoice.objects.get(pk=posted["id"])
        self.assertEqual(row.insurance_share, Decimal("300"))
        self.assertEqual(row.patient_share, Decimal("0"))
        self.assertEqual(row.insurance_coverage_pct, Decimal("100"))

    def test_lines_without_pct_fall_back_to_patient_rate(self):
        # فاتورة قديمة: بلا نسبة على البنود → نسبة المريض 70%.
        visit = self._make_visit()
        invoice = self._make_invoice(visit["id"], fee="300")
        VisitInvoiceLine.objects.filter(invoice_id=invoice["id"]).update(insurance_coverage_pct=None)
        posted = self._post_invoice(invoice["id"])
        row = VisitInvoice.objects.get(pk=posted["id"])
        self.assertEqual(row.insurance_share, Decimal("210"))
        self.assertEqual(row.patient_share, Decimal("90"))

    def test_new_lines_snapshot_patient_rate(self):
        visit = self._make_visit()
        invoice = self._make_invoice(visit["id"], fee="300")
        line = VisitInvoiceLine.objects.get(invoice_id=invoice["id"], kind=VisitInvoiceLine.Kind.EXAMINATION)
        self.assertEqual(line.insurance_coverage_pct, Decimal("70"))
