"""إلغاء تمويل صندوق نثريات أُنشئ بالخطأ (بند مراجعة ١٦ ديسمبر — مسارات الإلغاء).

قبل الإصلاح: التمويل الأولي حركة خزينة مملوكة لمستند، فعكسها من شاشة
الخزينة مرفوض، ولا مسار في الصندوق — صندوق بمبلغ أو حساب تمويل أو أمين
خطأ لا يُصحَّح إلا بإغلاق يرد المتبقي ويسجّل فرق جرد ويستهلك الكود.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from hr.models import Employee
from modules.tests import make_company
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction

from petty_cash.models import PettyCashFund
from petty_cash.services import add_expense, cancel_fund_funding, create_fund, reverse_expense


class CancelFundFundingTests(TestCase):
    def setUp(self):
        self.company, self.admin = make_company()
        self.branch = self.company.branches.filter(is_main=True).first()
        self.today = datetime.date.today()
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="خزينة اختبار",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            branch=self.branch,
            current_balance=Decimal("0"),
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind="RECEIPT",
            amount=Decimal("10000"),
            transaction_date=self.today,
            description="تمويل",
            created_by=self.admin,
        )
        self.employee = Employee.objects.create(
            company=self.company,
            code="E-PC",
            full_name_ar="أمين الصندوق",
            branch=self.branch,
            hire_date=self.today,
            basic_salary=Decimal("1000"),
            currency=self.company.currency,
        )
        self.fund = create_fund(
            company=self.company,
            name="نثريات",
            code="PC-1",
            custodian=self.employee,
            approved_amount=Decimal("1000"),
            initial_funding_amount=Decimal("1000"),
            funding_treasury_account=self.cash,
            created_by=self.admin,
        )

    def test_cancel_restores_cash_and_marks_the_fund_cancelled(self):
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("9000.00"))

        cancel_fund_funding(self.fund, created_by=self.admin)

        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("10000.00"))
        self.fund.refresh_from_db()
        self.assertEqual(self.fund.status, PettyCashFund.Status.CANCELLED)
        # صندوق ملغى برصيد صفر: النقد رجع للخزينة والتمويل معكوس.
        self.assertEqual(self.fund.current_balance, Decimal("0"))
        self.assertEqual(self.fund.balance_as_of(self.today), Decimal("0"))

    def test_cancelled_fund_balance_is_zero_everywhere(self):
        """قائمة الصناديق بتجميع واحد — الرصيد المعروض لازم يكون صفرًا كذلك."""
        cancel_fund_funding(self.fund, created_by=self.admin)
        client = APIClient()
        client.force_authenticate(user=self.admin)

        resp = client.get("/api/petty_cash/funds/")

        self.assertEqual(resp.status_code, 200, resp.content)
        rows = resp.json()
        rows = rows.get("results", rows) if isinstance(rows, dict) else rows
        row = next(r for r in rows if r["id"] == self.fund.pk)
        self.assertEqual(Decimal(row["current_balance"]), Decimal("0"))

    def test_cancel_is_refused_once_the_fund_has_an_expense(self):
        add_expense(
            self.fund,
            expense_date=self.today,
            amount=Decimal("100"),
            expense_account=get_account(self.company, "6100"),
            receipt_ref="R-1",
            description="مصروف",
            created_by=self.admin,
        )

        with self.assertRaisesMessage(ValidationError, "عليه حركة"):
            cancel_fund_funding(self.fund, created_by=self.admin)

        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("9000.00"))
        self.fund.refresh_from_db()
        self.assertEqual(self.fund.status, PettyCashFund.Status.ACTIVE)

    def test_cancel_is_allowed_after_the_expense_was_reversed(self):
        """مصروف معكوس يبقى في السجل — ما يقفلش إلغاء صندوق أُنشئ بالخطأ."""
        expense = add_expense(
            self.fund,
            expense_date=self.today,
            amount=Decimal("100"),
            expense_account=get_account(self.company, "6100"),
            receipt_ref="R-1",
            description="مصروف",
            created_by=self.admin,
        )
        reverse_expense(expense.pk, actor=self.admin)

        cancel_fund_funding(self.fund, created_by=self.admin)

        self.fund.refresh_from_db()
        self.assertEqual(self.fund.status, PettyCashFund.Status.CANCELLED)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("10000.00"))

    def test_endpoint_cancels_the_funding(self):
        client = APIClient()
        client.force_authenticate(user=self.admin)

        resp = client.post(f"/api/petty_cash/funds/{self.fund.pk}/cancel-funding/", {}, format="json")

        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.json()["status"], PettyCashFund.Status.CANCELLED)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("10000.00"))
