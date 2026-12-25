"""بند ٢ (حرج جزئي) — شيك «رصيد» أكبر من متبقي ذمة فاتورة الزيارة.

السيناريو من التقرير النهائي لإعادة الفحص (رأس e54aa31d، 2026-12-24):
شيك رصيد 16,000 قبل فاتورة زيارة 16,000 — الدفتر أقفل (1100 صفر) بينما
مستحق المريض بقي 16,000، فصار للمبلغ باب تحصيل ثانٍ: الموظف يحصّل مستحق
الفاتورة، والشيك المرحَّل «رصيدًا» يقيّد 1100 دائنًا بلا دين يقابله فيسدّد
فاتورة تالية بلا أن يظهر ذلك في أي مستحق.

الإصلاح: شيك المريض/التأمين لا يتجاوز متبقي ذمة فاتورته (بنفس منطق
`patient_outstanding` الذي يخصم الشيكات والسلف غير الملغاة)، والمقدمة قبل
الفاتورة لها مستندها: سلفة مريض تُستهلك تلقائيًا على الفاتورة.
"""

import datetime
from decimal import Decimal

from accounting.models import JournalLine
from accounting.services import EFFECTIVE_STATUSES, get_account
from cheques.models import Cheque
from cheques.services import create_cheque
from django.db.models import Sum
from reports.services import medical_receivables_aging

from .models import VisitInvoice
from .services import collect_visit_payment, patient_outstanding
from .tests import MedicalBase


class MedicalBalanceChequeCapTests(MedicalBase):
    def _balance(self, code):
        account = get_account(self.company, code)
        agg = JournalLine.objects.filter(account=account, entry__status__in=EFFECTIVE_STATUSES).aggregate(
            debit=Sum("debit"), credit=Sum("credit")
        )
        return (agg["debit"] or Decimal("0")) - (agg["credit"] or Decimal("0"))

    def _posted_invoice(self, fee, coverage="0", patient=None):
        patient = patient or self._make_patient(coverage=coverage, insurance="شركة التأمين الأهلية")
        visit = self._make_visit(patient_id=patient["id"])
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

    def _patient_cheque(self, invoice, amount, number):
        return create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            party_type=Cheque.PartyType.PATIENT,
            medical_invoice_id=invoice.pk,
            allocate_to_balance=True,
            cheque_number=number,
            bank_name="بنك مصر",
            amount=Decimal(amount),
            issue_date=datetime.date.today(),
            due_date=datetime.date.today() + datetime.timedelta(days=10),
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )

    def test_cheque_above_patient_share_is_rejected(self):
        # فاتورة 16,000 حصة المريض منها 10,000 (تغطية 37.5%) — شيك 16,000
        # كان يُقبل ويقيّد 1100 دائنًا 6,000 بلا دين.
        invoice = self._posted_invoice("16000", coverage="37.5")
        self.assertEqual(patient_outstanding(invoice), Decimal("10000.00"))
        with self.assertRaises(ValueError) as ctx:
            self._patient_cheque(invoice, "16000", "CH-CAP-1")
        self.assertIn("أكبر من", str(ctx.exception))
        # شيك بمقدار الحصة المتبقية يُقبل.
        cheque = self._patient_cheque(invoice, "10000", "CH-CAP-2")
        self.assertEqual(cheque.amount, Decimal("10000.00"))
        self.assertEqual(patient_outstanding(invoice), Decimal("0.00"))

    def test_cheque_after_cash_settlement_leaves_no_second_collection_channel(self):
        invoice = self._posted_invoice("16000")
        collect_visit_payment(
            company=self.company,
            branch=self.branch,
            invoice=invoice,
            treasury_account=self.cash,
            payment_date=datetime.date.today(),
            amount=Decimal("16000"),
            kind="PATIENT",
            user=self.user,
        )
        self.assertEqual(patient_outstanding(invoice), Decimal("0.00"))
        receivable_before = self._balance("1100")
        with self.assertRaises(ValueError):
            self._patient_cheque(invoice, "16000", "CH-CAP-3")
        # لا شيك ولا رصيد دائن شبحي على 1100، والأعمار صفر.
        self.assertEqual(self._balance("1100"), receivable_before)
        aging = medical_receivables_aging(self.company, datetime.date.today())
        self.assertEqual(Decimal(aging["patient_total"]), Decimal("0.00"))

    def test_patient_advance_is_the_supported_route_for_a_cheque_before_the_invoice(self):
        patient = self._make_patient(coverage="0", insurance="")
        resp = self.client.post(
            "/api/medical/patient-advances/",
            {
                "branch": self.branch.pk,
                "patient": patient["id"],
                "treasury_account": self.cash.pk,
                "amount": "16000",
                "advance_date": self.today,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = self._posted_invoice("16000", patient=patient)
        # السلفة استُهلكت تلقائيًا على الفاتورة، فلا متبقي لشيك «رصيد».
        self.assertEqual(patient_outstanding(invoice), Decimal("0.00"))
        with self.assertRaises(ValueError):
            self._patient_cheque(invoice, "16000", "CH-CAP-4")
        aging = medical_receivables_aging(self.company, datetime.date.today())
        self.assertEqual(Decimal(aging["patient_total"]), Decimal("0.00"))
