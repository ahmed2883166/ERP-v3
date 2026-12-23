"""بند ١٤ (عالٍ) — أعمار الذمم الطبية لا تطابق الدفتر بسبب الشيكات.

من التقرير النهائي: «أعمار طبية: تأمين 0 رغم 1120 مدين 40,000 (التحصيل
المعكوس يُحسب سدادًا، والشيكات غائبة)؛ أعمار عملاء −234,200 مقابل دفتر
−2,700».

بعد ربط شيك المريض/التأمين بالفاتورة (بند ٢ و٣) صار الشيك سدادًا في
الدفاتر (قيد استلام مدين أوراق قبض / دائن 1100 أو 1120) لكن التقرير كان
يقرأ التحصيلات النقدية وحدها — فينفصل عن الدفتر. هذا التست يثبت مطابقة
الأعمار للدفتر في الحالتين.
"""

import datetime
from decimal import Decimal

from accounting.services import EFFECTIVE_STATUSES, get_account
from cheques.models import Cheque
from cheques.services import clear_cheque, create_cheque
from django.db.models import Sum

from .models import InsuranceClaim, VisitInvoice
from .tests import MedicalBase


class MedicalAgingChequeTests(MedicalBase):
    def _balance(self, code):
        from accounting.models import JournalLine

        account = get_account(self.company, code)
        agg = JournalLine.objects.filter(account=account, entry__status__in=EFFECTIVE_STATUSES).aggregate(
            debit=Sum("debit"), credit=Sum("credit")
        )
        return (agg["debit"] or Decimal("0")) - (agg["credit"] or Decimal("0"))

    def _posted_invoice(self, fee, coverage="0"):
        patient = self._make_patient(coverage=coverage, insurance="شركة التأمين الأهلية")
        visit = self._make_visit(patient_id=patient["id"])
        resp = self.client.post(
            f"/api/medical/visits/{visit['id']}/create_invoice/",
            {"examination_fee": fee, "invoice_date": self.today},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = VisitInvoice.objects.get(pk=resp.data["id"])
        resp = self.client.post(f"/api/medical/visit-invoices/{invoice.pk}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        invoice.refresh_from_db()
        return invoice

    def _cheque(self, invoice, party_type, amount, number):
        return create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            party_type=party_type,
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

    def test_insurance_cheque_clears_aging_to_match_the_ledger(self):
        from reports.services import medical_receivables_aging

        invoice = self._posted_invoice("50000", coverage="80")
        self.assertEqual(invoice.insurance_share, Decimal("40000.00"))
        InsuranceClaim.objects.create(
            company=self.company,
            invoice=invoice,
            insurance_company=invoice.insurance_company,
            policy_number=invoice.insurance_policy_number,
            claimed_amount=invoice.insurance_share,
            approved_amount=Decimal("40000"),
            status=InsuranceClaim.Status.APPROVED,
            submitted_date=datetime.date.today(),
            decision_date=datetime.date.today(),
        )
        self._cheque(invoice, Cheque.PartyType.INSURANCE, "40000", "CH-AG-I1")

        report = medical_receivables_aging(self.company, datetime.date.today())
        # 1120 بعد قيد الاستلام صفر، والأعمار يجب أن تطابقه لا أن تعرض 40,000.
        self.assertEqual(self._balance("1120"), Decimal("0.00"))
        self.assertEqual(Decimal(report["insurance_total"]), Decimal("0.00"))
        # حصة المريض 10,000 ما زالت قائمة في 1100 والأعمار.
        self.assertEqual(self._balance("1100"), Decimal("10000.00"))
        self.assertEqual(Decimal(report["patient_total"]), Decimal("10000.00"))

    def test_patient_cheque_clears_patient_aging(self):
        from reports.services import medical_receivables_aging

        invoice = self._posted_invoice("24000")
        cheque = self._cheque(invoice, Cheque.PartyType.PATIENT, "24000", "CH-AG-P1")
        clear_cheque(
            cheque,
            user=self.user,
            treasury_account=self.bank,
            clear_date=datetime.date.today(),
        )
        report = medical_receivables_aging(self.company, datetime.date.today())
        self.assertEqual(self._balance("1100"), Decimal("0.00"))
        self.assertEqual(Decimal(report["patient_total"]), Decimal("0.00"))
        self.assertEqual(Decimal(report["total"]), Decimal("0.00"))
