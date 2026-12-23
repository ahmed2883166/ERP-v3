"""بند ٢ و٣ (حرج طبي) — شيك المريض وشيك شركة التأمين.

السيناريو من التقرير النهائي (7 أنشطة، رأس a186f2c3):
- بند ٢: زيارة 24,000 سُددت بشيك رصيد وحُصّل، فبقي مستحق الزيارة 24,000
  وقُبل تحصيل نقدي ثانٍ 24,000. وجزئي 36,000 بشيك 15,000 + نقدي ترك
  مستحقًا 15,000.
- بند ٣: فاتورة 50,000 حصة تأمينها 40,000 على 1120، شيك تأمين 40,000
  حُصّل فبقي 1120 مدينًا 40,000 وصار 1100 دائنًا شبحيًا −40,000.

قبل الإصلاح: نموذج الشيك بلا طرف/فاتورة زيارة، وقيد الاستلام دائن 1100
محفور دائمًا، والمستحق يُحسب من VisitPayment وحدها.
"""

import datetime
from decimal import Decimal

from accounting.models import JournalLine
from accounting.services import EFFECTIVE_STATUSES, get_account
from cheques.models import Cheque
from cheques.services import clear_cheque, create_cheque
from django.db.models import Sum

from .models import InsuranceClaim, VisitInvoice
from .services import collect_visit_payment, insurance_outstanding, patient_outstanding
from .tests import MedicalBase


class MedicalChequeSettlementTests(MedicalBase):
    def _balance(self, code):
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
        return invoice

    def _post(self, invoice):
        resp = self.client.post(f"/api/medical/visit-invoices/{invoice.pk}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        invoice.refresh_from_db()
        return invoice

    def _approved_claim(self, invoice, approved):
        claim = InsuranceClaim.objects.create(
            company=self.company,
            invoice=invoice,
            insurance_company=invoice.insurance_company,
            policy_number=invoice.insurance_policy_number,
            claimed_amount=invoice.insurance_share,
            approved_amount=Decimal(approved),
            status=InsuranceClaim.Status.APPROVED,
            submitted_date=datetime.date.today(),
            decision_date=datetime.date.today(),
        )
        return claim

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

    def _clear(self, cheque):
        clear_cheque(
            cheque,
            user=self.user,
            treasury_account=self.bank,
            clear_date=datetime.date.today(),
        )
        cheque.refresh_from_db()
        return cheque

    # ————— بند ٢: شيك المريض —————

    def test_patient_cheque_reduces_visit_outstanding_and_blocks_second_collection(self):
        invoice = self._post(self._posted_invoice("24000"))
        self.assertEqual(patient_outstanding(invoice), Decimal("24000.00"))

        cheque = self._cheque(invoice, Cheque.PartyType.PATIENT, "24000", "CH-MED-P1")
        self.assertEqual(cheque.post_dated_receipt_entry_id is not None, True)
        self.assertEqual(patient_outstanding(invoice), Decimal("0.00"))

        self._clear(cheque)
        self.assertEqual(patient_outstanding(invoice), Decimal("0.00"))
        # التحصيل النقدي الثاني لنفس الحصة مرفوض (كان مقبولًا = تحصيل مزدوج).
        with self.assertRaises(ValueError):
            collect_visit_payment(
                company=self.company,
                branch=self.branch,
                invoice=invoice,
                treasury_account=self.cash,
                payment_date=datetime.date.today(),
                amount=Decimal("24000"),
                kind="PATIENT",
                user=self.user,
            )

    def test_partial_patient_cheque_leaves_only_the_remainder(self):
        invoice = self._post(self._posted_invoice("36000"))
        cheque = self._cheque(invoice, Cheque.PartyType.PATIENT, "15000", "CH-MED-P2")
        self._clear(cheque)
        self.assertEqual(patient_outstanding(invoice), Decimal("21000.00"))

        collect_visit_payment(
            company=self.company,
            branch=self.branch,
            invoice=invoice,
            treasury_account=self.cash,
            payment_date=datetime.date.today(),
            amount=Decimal("21000"),
            kind="PATIENT",
            user=self.user,
        )
        invoice.refresh_from_db()
        self.assertEqual(patient_outstanding(invoice), Decimal("0.00"))

    def test_patient_cheque_receipt_posts_to_patient_receivable(self):
        invoice = self._post(self._posted_invoice("24000"))
        before = self._balance("1100")
        self._cheque(invoice, Cheque.PartyType.PATIENT, "24000", "CH-MED-P3")
        # قيد الاستلام يخفض ذمة المريض (1100) ويدين أوراق القبض.
        self.assertEqual(self._balance("1100"), before - Decimal("24000.00"))

    # ————— بند ٣: شيك شركة التأمين —————

    def test_insurance_cheque_settles_insurance_receivable_not_customer_account(self):
        invoice = self._post(self._posted_invoice("50000", coverage="80"))
        invoice.refresh_from_db()
        self.assertEqual(invoice.insurance_share, Decimal("40000.00"))
        self._approved_claim(invoice, "40000")
        invoice.refresh_from_db()

        insurance_before = self._balance("1120")
        customer_before = self._balance("1100")
        cheque = self._cheque(invoice, Cheque.PartyType.INSURANCE, "40000", "CH-MED-I1")

        # قيد الاستلام دائن 1120 (ذمة التأمين) لا 1100.
        self.assertEqual(self._balance("1120"), insurance_before - Decimal("40000.00"))
        self.assertEqual(self._balance("1100"), customer_before)
        self.assertEqual(insurance_outstanding(invoice), Decimal("0.00"))

        self._clear(cheque)
        self.assertEqual(insurance_outstanding(invoice), Decimal("0.00"))
        # تحصيل تأمين ثانٍ لنفس المطالبة مرفوض.
        with self.assertRaises(ValueError):
            collect_visit_payment(
                company=self.company,
                branch=self.branch,
                invoice=invoice,
                treasury_account=self.cash,
                payment_date=datetime.date.today(),
                amount=Decimal("40000"),
                kind="INSURANCE",
                user=self.user,
            )

    def test_insurance_cheque_leaves_no_phantom_credit_on_customer_account(self):
        invoice = self._post(self._posted_invoice("50000", coverage="80"))
        self._approved_claim(invoice, "40000")
        invoice.refresh_from_db()
        customer_before = self._balance("1100")
        self._clear(self._cheque(invoice, Cheque.PartyType.INSURANCE, "40000", "CH-MED-I2"))
        # 1100 يبقى حصة المريض وحدها — لا يصير دائنًا شبحيًا −40,000.
        self.assertEqual(self._balance("1100"), customer_before)
        self.assertEqual(customer_before, Decimal("10000.00"))
