"""الميزانية بعد إقفال السنة: الربح في حقوق الملكية، لا في سطر صافي ربح الفترة.

قيد الإقفال يصفّر حسابات النتيجة وينقل الربح إلى الأرباح المرحلة (3200).
فقراءة (إيراد − مصروف) من الميزان بعد الإقفال ترجع صفرًا — وهذا صحيح، لأن
نتيجة السنة المقفولة تظهر داخل حقوق الملكية لا في سطر «صافي ربح الفترة».

الاختبار يثبت ثلاث نقاط على نفس الشركة:
1) قبل الإقفال الرقم في سطر صافي ربح الفترة، والحقوق = رأس المال + الربح.
2) بعد الإقفال سطر صافي ربح الفترة = صفر، والربح داخل حقوق الملكية (3200)،
   والميزانية متوازنة في الحالتين.
3) الرقم لا يضيع: يُعرض في حقل وصفي `net_income_closed` مع ملاحظة عربية،
   ولا يدخل في أي إجمالي فلا تُضاعف الحقوق.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.closing import close_fiscal_year
from accounting.services import post_journal, trial_balance
from accounting.tests import make_company
from core.test_support import drop_older_fiscal_years
from core.services import create_fiscal_year
from reports.services import balance_sheet, balance_sheet_comparison


def _post_pl(company, entry_date, revenue, expense):
    if revenue:
        post_journal(
            company=company,
            entry_date=entry_date,
            description="إيراد اختبار",
            lines=[
                {"account": "1000", "debit": Decimal(revenue)},
                {"account": "4000", "credit": Decimal(revenue)},
            ],
        )
    if expense:
        post_journal(
            company=company,
            entry_date=entry_date,
            description="مصروف اختبار",
            lines=[
                {"account": "6000", "debit": Decimal(expense)},
                {"account": "1000", "credit": Decimal(expense)},
            ],
        )


class ClosedYearBalanceSheetTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.fy25 = create_fiscal_year(self.company, 2025)
        self.fy26 = create_fiscal_year(self.company, 2026)
        _post_pl(self.company, datetime.date(2025, 6, 15), "1000", "400")

    def _ledger_net_income(self, year):
        """صافي الربح من الميزان مباشرة — مصدر مستقل عن حقول الميزانية."""
        data = trial_balance(
            self.company,
            date_from=datetime.date(year, 1, 1),
            date_to=datetime.date(year, 12, 31),
        )
        total = Decimal("0")
        for row in data["rows"]:
            if row["kind"] == "revenue":
                total += -Decimal(row["balance"])
            elif row["kind"] == "expense":
                total -= Decimal(row["balance"])
        return total

    def test_open_year_reports_profit_in_net_income_line(self):
        # قبل الإقفال: الرقم في سطر صافي ربح الفترة، والحقوق = رأس المال + الربح.
        bs = balance_sheet(self.company, datetime.date(2025, 12, 31))
        self.assertEqual(Decimal(bs["net_income"]), Decimal("600"))
        self.assertEqual(Decimal(bs["equity"]), Decimal("0"))
        self.assertEqual(Decimal(bs["total_equity"]), Decimal("600"))
        self.assertTrue(bs["balanced"], bs)
        self.assertIsNone(bs["net_income_closed"])
        self.assertIsNone(bs["net_income_note_ar"])

    def test_closed_year_result_sits_in_equity_not_in_net_income_line(self):
        ledger_before = self._ledger_net_income(2025)
        self.assertEqual(ledger_before, Decimal("600"))
        drop_older_fiscal_years(self.company, self.fy25)
        close_fiscal_year(self.company, self.fy25)

        bs = balance_sheet(self.company, datetime.date(2025, 12, 31))
        # 1) القاعدة: سطر صافي ربح الفترة صفر بعد الإقفال.
        self.assertEqual(Decimal(bs["net_income"]), Decimal("0.00"))
        # 2) والنتيجة داخل حقوق الملكية (3200)، بلا مضاعفة.
        self.assertEqual(Decimal(bs["equity"]), Decimal("600"))
        self.assertEqual(Decimal(bs["total_equity"]), Decimal("600"))
        self.assertEqual(Decimal(bs["difference"]), Decimal("0"))
        self.assertTrue(bs["balanced"], bs)
        # 3) والرقم محفوظ للعرض في حقل وصفي، لا في الإجماليات.
        self.assertEqual(Decimal(bs["net_income_closed"]), Decimal("600"))
        self.assertIsNotNone(bs["net_income_note_ar"])

    def test_closed_year_comparison_keeps_result_out_of_net_income_line(self):
        close_fiscal_year(self.company, self.fy25)
        cmp = balance_sheet_comparison(self.company, datetime.date(2026, 12, 31), 2025)
        prior = cmp["prior"]
        self.assertEqual(Decimal(prior["net_income"]), Decimal("0.00"))
        self.assertEqual(Decimal(prior["equity"]), Decimal("600"))
        self.assertEqual(Decimal(prior["total_equity"]), Decimal("600"))
        self.assertEqual(Decimal(prior["net_income_closed"]), Decimal("600"))
        self.assertTrue(prior["balanced"], prior)
        self.assertEqual(Decimal(cmp["current"]["net_income"]), Decimal("0"))
        self.assertIsNone(cmp["current"]["net_income_closed"])

    def test_branch_balance_sheet_after_closing_stays_balanced(self):
        close_fiscal_year(self.company, self.fy25)
        bs = balance_sheet(self.company, datetime.date(2025, 12, 31))
        # حتى بلا فرع محدد: القيد الإقفالي نفسه لا يخلّ بالتوازن.
        self.assertTrue(bs["balanced"], bs)
        self.assertEqual(Decimal(bs["assets"]), Decimal(bs["liabilities"]) + Decimal(bs["total_equity"]))
