"""ملاحظتان في مراجعة موديول الموازنات (ديسمبر 2026).

1) علامة التجاوز `overrun` كانت تُحسب بلا `has_budget`: حساب له صرف فعلي
   وبلا سطر موازنة أصلًا (مخطط صفر) كان يظهر «متجاوزًا» موازنة لم يعتمدها
   أحد. لا سقف بلا موازنة ⇒ لا تجاوز. `unfavorable` كان يشترط
   `has_budget` بالفعل، فبقيت العلامتان متسقتين.

2) عدّاد الرد في `save_grid` كان يحسب السطور المكتوبة وحدها ويغفل
   المحذوفة، فلا يقول للمستخدم ما حدث فعلًا. الرد الآن: `saved` (سطور
   مكتوبة) و`deleted` (سطور حُذفت فعلًا) و`frozen` (سطور بصفر).

   **تحديث ٢٠ ديسمبر ٢٠٢٦ (بند ١٦٢):** المبلغ صفر لم يبق حذفًا — صار سطرًا
   حقيقيًا يقفل الصرف على الحساب في الشهر، والحذف بزر الحذف وحده. اختبارات
   هذا الملف تحدَّثت على القرار الجديد.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, post_journal
from budgets.models import BudgetLine
from budgets.services import budget_vs_actual
from budgets.tests import make_company
from core.services import create_fiscal_year

GRID_URL = "/api/budgets/lines/save-grid/"


class OverrunNeedsBudgetTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.fy = create_fiscal_year(self.company, 2026)
        self.expense = get_account(self.company, "6000")
        self.other_expense = get_account(self.company, "6100")
        self.cash = get_account(self.company, "1000")

    def _spend(self, amount, account=None):
        account = account or self.expense
        post_journal(
            company=self.company,
            entry_date=datetime.date(self.fy.start_date.year, 1, 15),
            description="مصروف",
            lines=[
                {"account": account, "debit": Decimal(amount), "credit": Decimal("0")},
                {"account": self.cash, "debit": Decimal("0"), "credit": Decimal(amount)},
            ],
            confirm_negative_treasury=True,
            confirm_budget_overrun=True,
        )

    def _rows(self):
        report = budget_vs_actual(self.company, self.fy)
        return {row["account_code"]: row for row in report["rows"]}

    def test_unbudgeted_expense_is_not_overrun(self):
        self._spend("700", account=self.other_expense)

        row = self._rows()["6100"]

        self.assertFalse(row["has_budget"])
        self.assertEqual(row["budgeted"], "0.00")
        self.assertEqual(row["actual"], "700.00")
        self.assertFalse(row["overrun"])
        self.assertFalse(row["unfavorable"])

    def test_unbudgeted_revenue_is_not_overrun(self):
        revenue = get_account(self.company, "4100")
        post_journal(
            company=self.company,
            entry_date=datetime.date(self.fy.start_date.year, 1, 15),
            description="إيراد",
            lines=[
                {"account": self.cash, "debit": Decimal("900"), "credit": Decimal("0")},
                {"account": revenue, "debit": Decimal("0"), "credit": Decimal("900")},
            ],
            confirm_negative_treasury=True,
            confirm_budget_overrun=True,
        )

        row = self._rows()["4100"]

        self.assertFalse(row["has_budget"])
        self.assertFalse(row["overrun"])

    def test_budgeted_overrun_still_flagged(self):
        BudgetLine.objects.create(
            company=self.company, fiscal_year=self.fy, account=self.expense, month=1, amount=Decimal("100")
        )
        self._spend("250")

        row = self._rows()["6000"]

        self.assertTrue(row["has_budget"])
        self.assertTrue(row["overrun"])
        self.assertTrue(row["unfavorable"])

    def test_spending_within_budget_is_not_overrun(self):
        BudgetLine.objects.create(
            company=self.company, fiscal_year=self.fy, account=self.expense, month=1, amount=Decimal("1000")
        )
        self._spend("400")

        row = self._rows()["6000"]

        self.assertFalse(row["overrun"])
        self.assertFalse(row["unfavorable"])


class SaveGridCountersTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.fy = create_fiscal_year(self.company, 2026)

    def _grid(self, lines):
        resp = self.client.post(GRID_URL, {"fiscal_year": self.fy.pk, "lines": lines}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def test_zero_rows_are_frozen_not_deleted(self):
        # قرار ٢٠ ديسمبر ٢٠٢٦: صفر يقفل الصرف على الحساب في الشهر، ولا
        # يحذف السطر. `deleted` يبقى صفرًا لأن الشبكة لا تحذف أصلًا.
        self._grid(
            [
                {"account": "6000", "month": 1, "amount": "100"},
                {"account": "6000", "month": 2, "amount": "200"},
            ]
        )

        data = self._grid(
            [
                {"account": "6000", "month": 1, "amount": "0"},
                {"account": "6000", "month": 2, "amount": "0"},
                {"account": "6100", "month": 3, "amount": "300"},
            ]
        )

        self.assertEqual(data["saved"], 3)
        self.assertEqual(data["frozen"], 2)
        self.assertEqual(data["deleted"], 0)
        self.assertEqual(
            list(BudgetLine.objects.filter(company=self.company, fiscal_year=self.fy).values_list("month", "amount")),
            [(1, Decimal("0.00")), (2, Decimal("0.00")), (3, Decimal("300.00"))],
        )

    def test_zero_on_missing_row_freezes_it(self):
        data = self._grid([{"account": "6000", "month": 5, "amount": "0"}])

        self.assertEqual(data["saved"], 1)
        self.assertEqual(data["frozen"], 1)
        self.assertEqual(data["deleted"], 0)
        line = BudgetLine.objects.get(company=self.company, fiscal_year=self.fy)
        self.assertEqual(line.amount, Decimal("0.00"))

    def test_overwrite_is_saved_not_deleted(self):
        self._grid([{"account": "6000", "month": 1, "amount": "100"}])

        data = self._grid([{"account": "6000", "month": 1, "amount": "150"}])

        self.assertEqual(data["saved"], 1)
        self.assertEqual(data["deleted"], 0)
        self.assertEqual(
            BudgetLine.objects.get(company=self.company, fiscal_year=self.fy, month=1).amount,
            Decimal("150.00"),
        )
