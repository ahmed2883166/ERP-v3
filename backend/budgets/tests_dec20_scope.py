"""بند ١٥٣ (٢٠ ديسمبر ٢٠٢٦) — نطاق سطر الموازنة: فرع ومركز تكلفة.

القرار: السقف = **الأخص** (سطر الفرع إن وُجد، وإلا سطر الشركة)، و**عمره ما
يبقى أعلى من سقف الشركة** — لأن سطر الشركة يُفحص أيضًا على حركة الشركة كلها
التي تشمل صرف الفرع، فيتقيّد الفرع بالأقل. وموازنة الشركة سقف أعلى لا
توزيع: مجموع سطور الفروع لا يلزم أن يساويها، وسطر الشركة على حساب له سطور
فروع يُعرض للمقارنة ولا يدخل الإجماليات.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import BudgetOverrunConfirmationRequired, get_account, post_journal
from budgets.models import BudgetLine
from budgets.services import budget_vs_actual
from budgets.tests import make_company
from core.services import create_fiscal_year
from cost_centers.models import CostCenter

GRID_URL = "/api/budgets/lines/save-grid/"


class BudgetScopeTests(TestCase):
    def setUp(self):
        self.company, self.main_branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.fy = create_fiscal_year(self.company, 2026)
        self.branch_b = self.company.branches.create(name="فرع ب")
        self.center = CostCenter.objects.create(company=self.company, code="CC1", name="مركز خدمة")
        self.expense = get_account(self.company, "6000")
        self.cash = get_account(self.company, "1000")

    def _line(self, amount, branch=None, center=None, month=1):
        return BudgetLine.objects.create(
            company=self.company,
            fiscal_year=self.fy,
            account=self.expense,
            month=month,
            amount=Decimal(amount),
            branch=branch,
            cost_center=center,
        )

    def _spend(self, amount, branch=None, center=None, confirm=False):
        line = {"account": self.expense, "debit": Decimal(amount), "credit": Decimal("0")}
        if center is not None:
            line["cost_center"] = center
        return post_journal(
            company=self.company,
            branch=branch,
            entry_date=datetime.date(2026, 1, 15),
            description="مصروف",
            lines=[line, {"account": self.cash, "debit": Decimal("0"), "credit": Decimal(amount)}],
            confirm_negative_treasury=True,
            confirm_budget_overrun=confirm,
        )

    def test_branch_line_is_the_cap_for_its_branch(self):
        self._line("1000")
        self._line("300", branch=self.branch_b)

        with self.assertRaises(BudgetOverrunConfirmationRequired) as ctx:
            self._spend("400", branch=self.branch_b)

        warnings = ctx.exception.warnings
        self.assertEqual([w["account_code"] for w in warnings], ["6000"])
        self.assertEqual(warnings[0]["budget_amount"], Decimal("300.00"))
        self.assertEqual(warnings[0]["scope"], "branch")
        self.assertEqual(warnings[0]["actual_after"], Decimal("400.00"))

    def test_branch_spending_under_its_line_does_not_touch_the_company_cap(self):
        self._line("1000")
        self._line("300", branch=self.branch_b)

        self._spend("200", branch=self.branch_b)
        self._spend("500", branch=self.main_branch)

    def test_branch_line_cannot_exceed_the_company_cap(self):
        """سطر الشركة ٥٠٠ وسطر الفرع ١٠٠٠: الفرع يتقيّد بالأقل (٥٠٠)."""
        self._line("500")
        self._line("1000", branch=self.branch_b)

        with self.assertRaises(BudgetOverrunConfirmationRequired) as ctx:
            self._spend("600", branch=self.branch_b)

        scopes = {w["scope"]: w for w in ctx.exception.warnings}
        self.assertIn("company", scopes)
        self.assertEqual(scopes["company"]["budget_amount"], Decimal("500.00"))
        self.assertEqual(scopes["company"]["actual_after"], Decimal("600.00"))

    def test_cost_center_line_scopes_its_spending(self):
        self._line("200", center=self.center)

        with self.assertRaises(BudgetOverrunConfirmationRequired) as ctx:
            self._spend("250", center=self.center)

        warning = ctx.exception.warnings[0]
        self.assertEqual(warning["scope"], "cost_center")
        self.assertEqual(warning["budget_amount"], Decimal("200.00"))

    def test_spending_outside_the_center_is_not_checked_against_it(self):
        self._line("200", center=self.center)

        self._spend("900", branch=self.main_branch)

    def test_report_shows_scope_rows_and_keeps_company_line_as_a_cap(self):
        self._line("1000")
        self._line("300", branch=self.branch_b)
        self._spend("200", branch=self.branch_b, confirm=True)
        self._spend("500", branch=self.main_branch, confirm=True)

        report = budget_vs_actual(self.company, self.fy)
        rows = [row for row in report["rows"] if row["account_code"] == "6000"]

        by_scope = {row["scope"]: row for row in rows}
        self.assertEqual(by_scope["company"]["budgeted"], "1000.00")
        self.assertEqual(by_scope["company"]["actual"], "700.00")
        self.assertTrue(by_scope["company"]["cap_only"])
        self.assertEqual(by_scope["branch"]["budgeted"], "300.00")
        self.assertEqual(by_scope["branch"]["actual"], "200.00")
        self.assertEqual(by_scope["branch"]["branch_name"], "فرع ب")
        # الإجماليات لا تجمع السقف مع توزيعاته.
        self.assertEqual(report["totals"]["expense"]["budgeted"], "300.00")
        self.assertEqual(report["totals"]["expense"]["actual"], "700.00")

    def test_grid_saves_company_and_branch_rows_for_the_same_account(self):
        resp = self.client.post(
            GRID_URL,
            {
                "fiscal_year": self.fy.pk,
                "lines": [
                    {"account": self.expense.pk, "month": 1, "amount": "1000"},
                    {"account": self.expense.pk, "month": 1, "amount": "300", "branch": self.branch_b.pk},
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["saved"], 2)
        self.assertEqual(
            BudgetLine.objects.filter(company=self.company, account=self.expense).count(),
            2,
        )

    def test_grid_rejects_a_branch_from_another_company(self):
        from core.services import create_company_with_setup
        from core.testing import unique_company_name

        other_company = create_company_with_setup(name=unique_company_name())
        foreign_branch = other_company.branches.first()

        resp = self.client.post(
            GRID_URL,
            {
                "fiscal_year": self.fy.pk,
                "lines": [
                    {"account": self.expense.pk, "month": 1, "amount": "100", "branch": foreign_branch.pk},
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(BudgetLine.objects.filter(company=self.company).exists())

    def test_company_level_behavior_is_unchanged_without_scope(self):
        self._line("1000")
        self._spend("400", branch=self.branch_b, confirm=True)

        report = budget_vs_actual(self.company, self.fy)
        row = {row["account_code"]: row for row in report["rows"]}["6000"]

        self.assertEqual(row["scope"], "company")
        self.assertNotIn("cap_only", row)
        self.assertEqual(row["actual"], "400.00")
        self.assertEqual(report["totals"]["expense"]["budgeted"], "1000.00")
