"""مراجعة 16 ديسمبر — القسم 6، البند 23ب (95ب): تقرير موازنة فرع كان
يقارن موازنة **الشركة كلها** بفعلي فرع واحد (مع قيود بلا فرع)، فيُظهر
انحرافًا مضللًا.
"""

from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, seed_default_chart
from budgets.models import BudgetLine
from budgets.services import budget_vs_actual
from core.models import Branch
from core.services import create_company_with_setup, create_fiscal_year
from modules.services import activate_core_modules
from permissions.services import seed_default_roles


class BranchBudgetScopeTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة موازنة", currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.other = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        self.fiscal_year = create_fiscal_year(self.company, 2026)
        BudgetLine.objects.create(
            company=self.company,
            fiscal_year=self.fiscal_year,
            account=get_account(self.company, "6000"),
            month=1,
            amount=Decimal("10000"),
        )

    def test_branch_report_does_not_compare_against_company_budget(self):
        data = budget_vs_actual(self.company, self.fiscal_year, branch=self.branch)
        self.assertFalse(data["comparable"])
        self.assertEqual(data["budget_scope"], "company")
        self.assertEqual(data["scope"], "branch")
        self.assertTrue(data["scope_note"])
        for row in data["rows"]:
            self.assertIsNone(row["variance"])
            self.assertIsNone(row["variance_pct"])
            self.assertFalse(row["overrun"])

    def test_company_report_still_compares(self):
        data = budget_vs_actual(self.company, self.fiscal_year)
        self.assertTrue(data["comparable"])
        self.assertEqual(data["scope"], "company")
        row = data["rows"][0]
        self.assertEqual(Decimal(row["budgeted"]), Decimal("10000.00"))
        self.assertIsNotNone(row["variance"])
