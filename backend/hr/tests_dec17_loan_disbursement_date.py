"""بند 4/3 — لا صرف سلفة قبل تاريخ إصدارها.

القيد المؤرخ مستقبلًا مسموح بالتصميم، لكن حركة خزينة لا تسبق وجود السلفة:
سلفة مجدولة بتاريخ إصدار مستقبلي لا تُصرف اليوم، والتاريخ الافتراضي هو
تاريخ الصرف الفعلي (اليوم) لا تاريخ الإصدار — فلا تُصرف سلفة ٢٠٢٧ اليوم
بحركة مؤرخة ٢٠٢٧ وتظهر مصروفة الآن.
"""

import calendar
import datetime
from decimal import Decimal

from django.utils import timezone

from core.clock import today as clock_today
from core.services import create_fiscal_year
from hr.models import EmployeeLoan
from hr.tests import HrTestBase
from treasury.models import TreasuryTransaction
from treasury.services import post_treasury_transaction


class LoanDisbursementDateTests(HrTestBase):
    def setUp(self):
        super().setUp()
        create_fiscal_year(self.company, 2026)
        # الساعة المثبتة في HrTestBase، لا التاريخ الحقيقي.
        self.today = clock_today()
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("100000"),
            transaction_date=self.today,
            description="تمويل الصندوق",
            created_by=self.user,
        )

    def _loan(self, issue_date):
        resp = self.client.post(
            "/api/hr/employee-loans/",
            {
                "employee": self._employee().pk,
                "reference": f"LN-{issue_date}",
                "issue_date": str(issue_date),
                "principal": "5000",
                "installment_count": 5,
                "installment_amount": "1000",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return EmployeeLoan.objects.get(pk=resp.data["id"])

    def _disburse(self, loan, **extra):
        return self.client.post(
            f"/api/hr/employee-loans/{loan.pk}/disburse/",
            {"treasury_account": self.cash.pk, **extra},
            format="json",
        )

    def _payments(self):
        return TreasuryTransaction.objects.filter(company=self.company, kind=TreasuryTransaction.Kind.PAYMENT)

    def test_future_issued_loan_is_not_disbursed_today(self):
        loan = self._loan(self.today + datetime.timedelta(days=30))
        resp = self._disburse(loan)
        self.assertEqual(resp.status_code, 400, resp.content)
        loan.refresh_from_db()
        self.assertIsNone(loan.disbursement_transaction_id)
        self.assertIsNone(loan.disbursed_at)
        self.assertEqual(self._payments().count(), 0)
        self.assertEqual(loan.installments.count(), 0)

    def test_disbursement_before_issue_date_is_refused(self):
        loan = self._loan(self.today - datetime.timedelta(days=10))
        resp = self._disburse(loan, disbursement_date=str(self.today - datetime.timedelta(days=20)))
        self.assertEqual(resp.status_code, 400, resp.content)
        loan.refresh_from_db()
        self.assertIsNone(loan.disbursement_transaction_id)
        self.assertEqual(self._payments().count(), 0)

    def test_disbursement_today_is_dated_today(self):
        loan = self._loan(self.today)
        resp = self._disburse(loan)
        self.assertEqual(resp.status_code, 201, resp.content)
        loan.refresh_from_db()
        self.assertEqual(loan.disbursement_transaction.transaction_date, self.today)
        # disbursed_at ختم وقت حقيقي (auto_now)، وتاريخ الحركة يتبع ساعة العمل.
        self.assertEqual(timezone.localtime(loan.disbursed_at).date(), timezone.localdate())

    def test_first_installment_is_due_one_month_after_disbursement(self):
        # بند 18/12 M-050: أول قسط بعد شهر من الصرف لا في يومه، فلا يُخصم
        # من مرتب الشهر الذي استلم فيه الموظف السلفة.
        loan = self._loan(self.today)
        resp = self._disburse(loan)
        self.assertEqual(resp.status_code, 201, resp.content)
        first_due = loan.installments.order_by("due_date").first().due_date
        next_month = (self.today.month % 12) + 1
        next_year = self.today.year + (1 if self.today.month == 12 else 0)
        last_day = calendar.monthrange(next_year, next_month)[1]
        self.assertEqual(first_due, datetime.date(next_year, next_month, min(self.today.day, last_day)))
