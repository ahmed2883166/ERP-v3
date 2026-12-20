"""موازنة الفرع: الفعلي بفرع السطر لا فرع القيد، وسطر «بلا فرع».

عيب ٢٠ ديسمبر ٢٠٢٦ (تقرير القوائم): فلتر الفعلي كان `entry__branch` أو
بلا فرع، بينما كل التقارير تستخدم فرع السطر. النتيجة: سطر مصروف فرعه ب
داخل قيد فرعه أ يسقط من فعلي ب (قائمة الدخل 5,000 والموازنة 3,000).
وبعد تصحيح الفلتر، ما ليس على أي فرع لا يدخل فعلي فرع معيّن — وإلا تكرر
عند الجمع — فيظهر في سطر «بلا فرع» على نطاق الشركة، وتبقى الهوية:
مجموع الفروع + بلا فرع = إجمالي الشركة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, post_journal
from budgets.models import BudgetLine
from budgets.services import budget_vs_actual
from core.models import Branch
from core.services import create_fiscal_year
from retail.tests import make_company


class BranchLineScopeTests(TestCase):
    def setUp(self):
        self.company, self.branch_a, self.user = make_company()
        self.branch_b = Branch.objects.create(company=self.company, name="فرع ب", is_main=False)
        self.fy = create_fiscal_year(self.company, 2026)
        self.expense = get_account(self.company, "6000")
        self.cash = get_account(self.company, "1000")
        BudgetLine.objects.create(
            company=self.company,
            fiscal_year=self.fy,
            account=self.expense,
            month=1,
            amount=Decimal("10000"),
        )
        day = datetime.date(self.fy.start_date.year, self.fy.start_date.month, 15)

        # 1) قيد فرعه ب: المصروف على فرع ب (3,000).
        post_journal(
            company=self.company,
            branch=self.branch_b,
            entry_date=day,
            description="مصروف فرع ب",
            lines=[
                {"account": self.expense, "debit": Decimal("3000"), "credit": Decimal("0")},
                {"account": self.cash, "debit": Decimal("0"), "credit": Decimal("3000")},
            ],
            confirm_negative_treasury=True,
            confirm_budget_overrun=True,
        )
        # 2) قيد فرعه أ لكن السطر نفسه على فرع ب (2,000).
        post_journal(
            company=self.company,
            branch=self.branch_a,
            entry_date=day,
            description="مصروف فرع ب داخل قيد فرع أ",
            lines=[
                {
                    "account": self.expense,
                    "debit": Decimal("2000"),
                    "credit": Decimal("0"),
                    "branch": self.branch_b,
                },
                {"account": self.cash, "debit": Decimal("0"), "credit": Decimal("2000")},
            ],
            confirm_negative_treasury=True,
            confirm_budget_overrun=True,
        )
        # 3) مصروف على فرع أ نفسه (500).
        post_journal(
            company=self.company,
            branch=self.branch_a,
            entry_date=day,
            description="مصروف فرع أ",
            lines=[
                {"account": self.expense, "debit": Decimal("500"), "credit": Decimal("0")},
                {"account": self.cash, "debit": Decimal("0"), "credit": Decimal("500")},
            ],
            confirm_negative_treasury=True,
            confirm_budget_overrun=True,
        )
        # 4) مصروف على مستوى الشركة: لا فرع سطر ولا فرع قيد (1,000).
        post_journal(
            company=self.company,
            entry_date=day,
            description="مصروف بلا فرع",
            lines=[
                {"account": self.expense, "debit": Decimal("1000"), "credit": Decimal("0")},
                {"account": self.cash, "debit": Decimal("0"), "credit": Decimal("1000")},
            ],
            confirm_negative_treasury=True,
            confirm_budget_overrun=True,
        )

    def _report(self, branch):
        return budget_vs_actual(self.company, self.fy, up_to_month=1, branch=branch)

    def _actual(self, branch):
        rows = {row["account_code"]: row for row in self._report(branch)["rows"]}
        return Decimal(rows["6000"]["actual"])

    def test_branch_actual_follows_the_line_branch(self):
        """فعلي فرع ب = 3,000 (قيده) + 2,000 (سطر فرعه داخل قيد أ) = 5,000."""
        self.assertEqual(self._actual(self.branch_b), Decimal("5000.00"))
        self.assertEqual(self._actual(self.branch_a), Decimal("500.00"))

    def test_unbranched_expense_is_not_counted_in_every_branch(self):
        """قيد بلا فرع لا يدخل فعلي فرع معيّن — وإلا تكرر عند جمع الفروع."""
        self.assertEqual(self._actual(self.branch_b), Decimal("5000.00"))
        self.assertEqual(self._actual(self.branch_a), Decimal("500.00"))

    def test_branches_plus_unbranched_equal_the_company_total(self):
        """الهوية: مجموع الفروع + بلا فرع = إجمالي الشركة (بالقرش)."""
        total = self._actual(None)
        branch_a = self._actual(self.branch_a)
        branch_b = self._actual(self.branch_b)
        unbranched = Decimal(self._report(None)["unbranched_totals"]["expense"]["actual"])
        self.assertEqual(branch_a + branch_b + unbranched, total)
        self.assertEqual(total, Decimal("6500.00"))
        self.assertEqual(unbranched, Decimal("1000.00"))
        # السطر نفسه يحمل نصيب «بلا فرع» بجانب الفعلي.
        rows = {row["account_code"]: row for row in self._report(None)["rows"]}
        self.assertEqual(Decimal(rows["6000"]["unbranched"]), Decimal("1000.00"))
