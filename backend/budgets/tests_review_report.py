"""BG-01 وBG-05 وBG-06: تقرير مخطط مقابل فعلي.

BG-01 إجمالي واحد يجمع المصروفات والإيرادات لا معنى له: الإجماليات منفصلة
      والصافي = إيرادات − مصروفات.
BG-05 حساب له حركة فعلية بلا سطر موازنة كان يختفي من السطور ومن الإجمالي،
      فيقل إجمالي الفعلي عن الإنفاق الحقيقي بصمت.
BG-06 سطر إيراد دون المخطط كان يُعلَّم «تجاوزًا»، وهو عكس معناه.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, post_journal
from budgets.models import BudgetLine
from budgets.services import budget_vs_actual
from budgets.tests import make_company
from core.services import create_fiscal_year


class BudgetReportTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.fy = create_fiscal_year(self.company, datetime.date.today().year)
        self.expense = get_account(self.company, "6000")
        self.other_expense = get_account(self.company, "6100")
        self.revenue = get_account(self.company, "4000")
        self.other_revenue = get_account(self.company, "4100")
        self.cash = get_account(self.company, "1000")

    def _budget(self, account, month, amount):
        return BudgetLine.objects.create(
            company=self.company,
            fiscal_year=self.fy,
            account=account,
            month=month,
            amount=Decimal(amount),
        )

    def _post(self, lines, month=1, day=15):
        return post_journal(
            company=self.company,
            entry_date=datetime.date(self.fy.start_date.year, month, day),
            description="قيد اختبار",
            lines=lines,
            confirm_negative_treasury=True,
            confirm_budget_overrun=True,
        )

    def _expense_entry(self, amount, account=None):
        account = account or self.expense
        return self._post(
            [
                {"account": account, "debit": Decimal(amount), "credit": Decimal("0")},
                {"account": self.cash, "debit": Decimal("0"), "credit": Decimal(amount)},
            ]
        )

    def _revenue_entry(self, amount):
        return self._post(
            [
                {"account": self.cash, "debit": Decimal(amount), "credit": Decimal("0")},
                {"account": self.revenue, "debit": Decimal("0"), "credit": Decimal(amount)},
            ]
        )

    def _rows(self, up_to_month=None):
        report = budget_vs_actual(self.company, self.fy, up_to_month=up_to_month)
        return report, {row["account_code"]: row for row in report["rows"]}

    # ---------- BG-01 ----------

    def test_expense_and_revenue_totals_are_separate(self):
        self._budget(self.expense, 1, "1000")
        self._budget(self.revenue, 1, "5000")
        self._expense_entry("600")
        self._revenue_entry("2000")

        report, _ = self._rows(up_to_month=1)
        totals = report["totals"]

        self.assertEqual(totals["expense"]["budgeted"], "1000.00")
        self.assertEqual(totals["expense"]["actual"], "600.00")
        self.assertEqual(totals["expense"]["variance"], "-400.00")
        self.assertEqual(totals["revenue"]["budgeted"], "5000.00")
        self.assertEqual(totals["revenue"]["actual"], "2000.00")
        self.assertEqual(totals["revenue"]["variance"], "-3000.00")
        # الصافي = إيرادات − مصروفات.
        self.assertEqual(totals["net"]["budgeted"], "4000.00")
        self.assertEqual(totals["net"]["actual"], "1400.00")
        self.assertEqual(totals["net"]["variance"], "-2600.00")
        # لا يبقى إجمالي واحد يجمع المصروفات والإيرادات معًا.
        self.assertNotIn("budgeted", totals)

    def test_each_row_carries_its_section(self):
        self._budget(self.expense, 1, "1000")
        self._budget(self.revenue, 1, "5000")
        _, rows = self._rows()
        self.assertEqual(rows["6000"]["section"], "expense")
        self.assertEqual(rows["4000"]["section"], "revenue")

    # ---------- BG-05 ----------

    def test_unbudgeted_expense_account_appears_with_zero_budget(self):
        self._budget(self.expense, 1, "1000")
        self._expense_entry("1500")
        self._expense_entry("700", account=self.other_expense)

        report, rows = self._rows(up_to_month=1)
        self.assertIn("6100", rows)
        row = rows["6100"]
        self.assertEqual(row["budgeted"], "0.00")
        self.assertEqual(row["actual"], "700.00")
        self.assertEqual(row["variance"], "700.00")
        self.assertIsNone(row["variance_pct"])
        self.assertFalse(row["has_budget"])
        self.assertTrue(rows["6000"]["has_budget"])
        # إجمالي المصروفات يشمل الفعلي بلا موازنة.
        self.assertEqual(report["totals"]["expense"]["budgeted"], "1000.00")
        self.assertEqual(report["totals"]["expense"]["actual"], "2200.00")

    def test_unbudgeted_revenue_account_included_in_revenue_total(self):
        self._budget(self.revenue, 1, "5000")
        self._revenue_entry("2000")
        self._post(
            [
                {"account": self.cash, "debit": Decimal("300"), "credit": Decimal("0")},
                {"account": self.other_revenue, "debit": Decimal("0"), "credit": Decimal("300")},
            ]
        )
        report, rows = self._rows(up_to_month=1)
        self.assertEqual(rows["4100"]["actual"], "300.00")
        self.assertFalse(rows["4100"]["has_budget"])
        self.assertEqual(report["totals"]["revenue"]["actual"], "2300.00")

    def test_balance_sheet_accounts_without_budget_stay_out(self):
        self._budget(self.expense, 1, "1000")
        self._expense_entry("1500")
        report, rows = self._rows(up_to_month=1)
        # النقدية (أصل) تحركت بقيد المصروف لكنها ليست أداءً ولا سطر موازنة.
        self.assertNotIn("1000", rows)
        self.assertEqual([row["account_code"] for row in report["rows"]], ["6000"])

    # ---------- BG-06 ----------

    def test_revenue_under_budget_is_not_labelled_overrun(self):
        self._budget(self.revenue, 1, "5000")
        self._revenue_entry("2000")
        _, rows = self._rows(up_to_month=1)
        row = rows["4000"]
        self.assertFalse(row["overrun"])
        self.assertTrue(row["unfavorable"])

    def test_revenue_above_budget_is_not_unfavorable(self):
        self._budget(self.revenue, 1, "1000")
        self._revenue_entry("2000")
        _, rows = self._rows(up_to_month=1)
        row = rows["4000"]
        self.assertTrue(row["overrun"])
        self.assertFalse(row["unfavorable"])

    def test_expense_above_budget_is_overrun_and_unfavorable(self):
        self._budget(self.expense, 1, "100")
        self._expense_entry("250")
        _, rows = self._rows(up_to_month=1)
        row = rows["6000"]
        self.assertTrue(row["overrun"])
        self.assertTrue(row["unfavorable"])
