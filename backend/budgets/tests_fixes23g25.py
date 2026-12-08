"""fixes23 G25: تجاوز الخصوم في تقرير الموازنة غير معكوس.

الالتزامات الفعلية أكبر من المخطط = تجاوز؛ وأقل منه = ضمن المخطط
(عكس الإيراد وحقوق الملكية).
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, post_journal
from budgets.services import budget_vs_actual
from budgets.tests import make_company
from core.services import create_fiscal_year


class LiabilityBudgetOverrunTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        today = datetime.date.today()
        self.fy = create_fiscal_year(self.company, today.year)
        self.liability = get_account(self.company, "2000")  # الموردون — خصوم
        self.expense = get_account(self.company, "6000")

    def _budget_and_actual(self, budget, actual):
        from budgets.models import BudgetLine

        BudgetLine.objects.create(
            company=self.company,
            fiscal_year=self.fy,
            account=self.liability,
            month=1,
            amount=Decimal(budget),
        )
        post_journal(
            company=self.company,
            entry_date=datetime.date(self.fy.start_date.year, 1, 15),
            description="التزام مورد",
            lines=[
                {"account": self.expense, "debit": Decimal(actual), "credit": Decimal("0")},
                {"account": self.liability, "debit": Decimal("0"), "credit": Decimal(actual)},
            ],
            confirm_budget_overrun=True,
        )
        report = budget_vs_actual(self.company, self.fy, up_to_month=1)
        return {r["account_code"]: r for r in report["rows"]}["2000"]

    def test_liability_above_plan_is_overrun(self):
        row = self._budget_and_actual("2000", "2500")
        self.assertEqual(row["kind"], "liability")
        self.assertEqual(row["actual"], "2500.00")
        self.assertEqual(row["variance"], "500.00")
        self.assertTrue(row["overrun"])

    def test_liability_below_plan_is_within_plan(self):
        row = self._budget_and_actual("2000", "1500")
        self.assertEqual(row["actual"], "1500.00")
        self.assertEqual(row["variance"], "-500.00")
        self.assertFalse(row["overrun"])
