"""بند ٧ (١٧/١٢) — رد صرف السلفة يعكس الحالة الجديدة.

الـview كان يسلّم نسخة السلفة التي قرأها قبل الصرف: الرد يقول
``disbursement_transaction: null`` و``outstanding_balance`` صفر والسلفة
مصروفة فعلًا. أي واجهة تقرأ الرد تفتكر السلفة لسه لم تُصرف.
"""

from decimal import Decimal

from django.utils import timezone

from core.services import create_fiscal_year
from hr.models import EmployeeLoan
from hr.tests import HrTestBase
from treasury.models import TreasuryTransaction
from treasury.services import post_treasury_transaction


class LoanDisburseResponseTests(HrTestBase):
    def setUp(self):
        super().setUp()
        create_fiscal_year(self.company, 2026)
        self.today = timezone.localdate()
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("100000"),
            transaction_date=self.today,
            description="تمويل الصندوق",
            created_by=self.user,
        )

    def _loan(self):
        resp = self.client.post(
            "/api/hr/employee-loans/",
            {
                "employee": self._employee().pk,
                "reference": f"LN-{self.today}",
                "issue_date": str(self.today),
                "principal": "5000",
                "installment_count": 5,
                "installment_amount": "1000",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return EmployeeLoan.objects.get(pk=resp.data["id"])

    def _disburse(self, loan):
        return self.client.post(
            f"/api/hr/employee-loans/{loan.pk}/disburse/",
            {"treasury_account": self.cash.pk},
            format="json",
        )

    def test_disbursement_response_reflects_the_new_state(self):
        loan = self._loan()
        resp = self._disburse(loan)
        self.assertEqual(resp.status_code, 201, resp.content)
        payload = resp.data["loan"]
        self.assertEqual(payload["disbursement_transaction"], resp.data["treasury_transaction_id"])
        self.assertEqual(Decimal(str(payload["outstanding_balance"])), Decimal("5000"))
        self.assertIsNotNone(payload["disbursed_at"])
        self.assertEqual(len(payload["installments"]), 5)
