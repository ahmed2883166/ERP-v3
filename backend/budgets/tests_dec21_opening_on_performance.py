"""BG-14: سطر ملاحظة لرصيد افتتاحي على حساب أداء في تقرير الموازنة.

الافتتاحي على حساب مصروف/إيراد ليس أداءً، فيُستبعد من «فعلي» (وإلا ظهر
تجاوز وهمي بمليون في حساب مصروف). لكن الاستبعاد وحده كان يُخفي المبلغ من
التقرير بلا أثر: مصروف مؤجل/مستحق مرحّل، أو رصيد موازنة وُضع بالغلط على
حساب أداء. المطلوب سطر ملاحظة صريح يُعلن الحساب والمبلغ ليُراجَع.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, post_journal
from budgets.models import BudgetLine
from budgets.services import budget_vs_actual
from core.services import create_fiscal_year
from retail.tests import make_company


class OpeningOnPerformanceTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.fy = create_fiscal_year(self.company, 2026)
        self.expense = get_account(self.company, "6000")
        self.cash = get_account(self.company, "1000")
        BudgetLine.objects.create(
            company=self.company,
            fiscal_year=self.fy,
            account=self.expense,
            month=1,
            amount=Decimal("5000"),
        )
        # رصيد افتتاحي على حساب مصروف: مصروف مستحق مرحّل من السنة السابقة.
        post_journal(
            company=self.company,
            branch=self.branch,
            entry_date=self.fy.start_date,
            description="افتتاحي — مصروف مستحق مرحّل",
            lines=[
                {"account": self.expense, "debit": Decimal("2000"), "credit": Decimal("0")},
                {"account": self.cash, "debit": Decimal("0"), "credit": Decimal("2000")},
            ],
            source_type="opening_entry",
            source_id="OPEN-6000",
            confirm_negative_treasury=True,
        )
        day = datetime.date(self.fy.start_date.year, self.fy.start_date.month, 10)
        post_journal(
            company=self.company,
            branch=self.branch,
            entry_date=day,
            description="مصروف فعلي",
            lines=[
                {"account": self.expense, "debit": Decimal("500"), "credit": Decimal("0")},
                {"account": self.cash, "debit": Decimal("0"), "credit": Decimal("500")},
            ],
            confirm_negative_treasury=True,
        )

    def _row(self, report, code):
        return next(row for row in report["rows"] if row["account_code"] == code)

    def test_opening_balance_is_not_counted_as_actual(self):
        report = budget_vs_actual(self.company, self.fy, up_to_month=1)
        self.assertEqual(Decimal(self._row(report, "6000")["actual"]), Decimal("500.00"))

    def test_report_says_there_is_an_opening_balance_on_a_performance_account(self):
        report = budget_vs_actual(self.company, self.fy, up_to_month=1)
        note = report["opening_on_performance_note_ar"]
        self.assertIn("6000", note)
        self.assertIn("2000.00", note)
        self.assertIn("غير محسوب كأداء", note)
        rows = report["opening_on_performance"]
        self.assertEqual(rows, [{"account": "6000", "account_name": "مصروفات عمومية وإدارية", "amount": "2000.00"}])

    def test_no_note_when_there_is_no_opening_balance_on_a_performance_account(self):
        # سنة أخرى بلا افتتاحي: لا ملاحظة ولا سطر.
        other = create_fiscal_year(self.company, 2027)
        report = budget_vs_actual(self.company, other, up_to_month=1)
        self.assertEqual(report["opening_on_performance_note_ar"], "")
        self.assertEqual(report["opening_on_performance"], [])
