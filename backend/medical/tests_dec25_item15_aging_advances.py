"""بند ١٥ (عالٍ جزئي) — أعمار ذمم المرضى تتجاهل تخصيص سلفة المريض.

السيناريو من التقرير النهائي لإعادة الفحص (رأس e54aa31d، 2026-12-24):
مقدمة 16,000 استُهلكت على فاتورة زيارة 16,000، ثم حصة مريض 10,000 على
فاتورة أخرى — أظهرت أعمار المرضى 26,000 بدل 10,000، أي ذمة مسدَّدة
تُطالب مرتين.

السبب: `patient_outstanding` يخصم تخصيصات السلف (مدين 2145 / دائن 1100)،
و`medical_receivables_aging` كان يخصم التحصيل النقدي والشيك فقط. الإصلاح:
التخصيص يُخصم من مستحق الفاتورة في الأعمار بنفس تاريخه، فيطابق صافي
الأعمار رصيد 1100.
"""

import datetime
from decimal import Decimal

from accounting.models import JournalLine
from accounting.services import EFFECTIVE_STATUSES, get_account
from django.db.models import Sum
from reports.services import medical_receivables_aging

from .models import VisitInvoice
from .services import patient_outstanding
from .tests import MedicalBase


class MedicalAgingAdvanceAllocationTests(MedicalBase):
    def _ledger_1100(self):
        account = get_account(self.company, "1100")
        agg = JournalLine.objects.filter(account=account, entry__status__in=EFFECTIVE_STATUSES).aggregate(
            debit=Sum("debit"), credit=Sum("credit")
        )
        return (agg["debit"] or Decimal("0")) - (agg["credit"] or Decimal("0"))

    def _advance(self, amount):
        resp = self.client.post(
            "/api/medical/patient-advances/",
            {
                "branch": self.branch.pk,
                "patient": self.patient["id"],
                "treasury_account": self.cash.pk,
                "amount": amount,
                "advance_date": self.today,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def _posted_invoice(self, fee):
        visit = self._make_visit(patient_id=self.patient["id"])
        resp = self.client.post(
            f"/api/medical/visits/{visit['id']}/create_invoice/",
            {"examination_fee": fee, "invoice_date": self.today},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = VisitInvoice.objects.get(pk=resp.data["id"])
        posted = self.client.post(f"/api/medical/visit-invoices/{invoice.pk}/post/", {}, format="json")
        self.assertEqual(posted.status_code, 200, posted.content)
        invoice.refresh_from_db()
        return invoice

    def test_consumed_advance_is_not_shown_as_patient_receivable(self):
        # المريض هنا بلا تغطية تأمينية (self.patient من MedicalBase تغطيته
        # 70%): نستخدم مريضًا بلا تغطية حتى تكون الحصة كاملة على 1100.
        self.patient = self._make_patient(coverage="0", insurance="")
        self._advance("16000")
        first = self._posted_invoice("16000")
        second = self._posted_invoice("10000")
        # السلفة خُصمت تلقائيًا على الفاتورة الأولى.
        self.assertEqual(patient_outstanding(first), Decimal("0.00"))
        self.assertEqual(patient_outstanding(second), Decimal("10000.00"))

        aging = medical_receivables_aging(self.company, datetime.date.today())
        self.assertEqual(Decimal(aging["patient_total"]), Decimal("10000.00"))
        # ولا رصيد دائن وهمي على المريض: التخصيص سداد لا مقدمة زائدة.
        self.assertEqual(Decimal(aging["patient_advances"]), Decimal("0.00"))
        rows = {row["partner_id"]: row for row in aging["patients"]}
        self.assertEqual(Decimal(rows[self.patient["id"]]["total"]), Decimal("10000.00"))
        # مطابقة الدفتر: صافي الأعمار = رصيد 1100.
        self.assertEqual(Decimal(aging["patient_total"]), self._ledger_1100())

    def test_partial_advance_leaves_only_the_remainder_in_aging(self):
        self.patient = self._make_patient(coverage="0", insurance="")
        self._advance("4000")
        invoice = self._posted_invoice("10000")
        # 4,000 سلفة + 6,000 مستحق على الفاتورة.
        self.assertEqual(patient_outstanding(invoice), Decimal("6000.00"))
        aging = medical_receivables_aging(self.company, datetime.date.today())
        self.assertEqual(Decimal(aging["patient_total"]), Decimal("6000.00"))
        self.assertEqual(Decimal(aging["patient_total"]), self._ledger_1100())
