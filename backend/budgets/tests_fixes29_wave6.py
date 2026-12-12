"""fixes29 wave6 — budgets: جانب «الفعلي» في موازنة مقابل فعلي بنطاق فرع
المستخدم، والمخطط يفضل شركة-كامل."""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, post_journal, seed_default_chart
from core.models import Branch
from core.services import create_company_with_setup, create_fiscal_year
from modules.services import activate_core_modules
from permissions.services import seed_default_roles

from .services import budget_vs_actual


class BudgetActualBranchScopeTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة الموازنات", currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.other = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        self.fy = create_fiscal_year(self.company, 2025)
        self.expense = get_account(self.company, "6000")
        self.cash = get_account(self.company, "1000")
        for branch, amount, number in ((self.branch, "100", "JE-1"), (self.other, "900", "JE-2")):
            post_journal(
                company=self.company,
                entry_date=datetime.date(2025, 2, 1),
                description=f"مصروف {number}",
                lines=[
                    {"account": self.expense, "debit": Decimal(amount), "credit": Decimal("0")},
                    {"account": self.cash, "debit": Decimal("0"), "credit": Decimal(amount)},
                ],
                source_type="test",
                source_id=number,
                branch=branch,
                confirm_negative_treasury=True,
            )

    def _actual_for_expense(self, report):
        for row in report["rows"]:
            if row["account_code"] == "6000":
                return Decimal(str(row["actual"]))
        return Decimal("0")

    def test_actual_is_limited_to_the_requested_branch(self):
        report = budget_vs_actual(self.company, self.fy, branch=self.branch)
        self.assertEqual(self._actual_for_expense(report), Decimal("100.00"))

    def test_actual_without_branch_covers_the_company(self):
        report = budget_vs_actual(self.company, self.fy)
        self.assertEqual(self._actual_for_expense(report), Decimal("1000.00"))
