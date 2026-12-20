"""الميزانية العمومية بعد إقفال السنة: صافي الربح لا يضيع.

قيد الإقفال يصفّر حسابات النتيجة وينقل الربح إلى الأرباح المرحلة (3200).
قبل الإصلاح كانت الميزانية تقرأ صافي الربح = إيراد − مصروف من الميزان،
فتقرأ صفرًا لأي تاريخ داخل سنة مقفولة، وتفقد المقارنة مع السنة السابقة
رقمها. الاختبار يبني ربحًا حقيقيًا، يقفل السنة، ثم يطالب بالرقم نفسه من
الميزانية ومن الميزان — وبنفس الرقم في مقارنة السنوات.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.closing import close_fiscal_year
from accounting.services import post_journal, trial_balance
from accounting.tests import make_company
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
        """صافي الربح من الميزان مباشرة — المصدر الذي لا يعتمد على الإقفال."""
        data = trial_balance(
            self.company,
            date_from=datetime.date(year, 1, 1),
            date_to=datetime.date(year, 12, 31),
        )
        total = Decimal("0")
        for row in data["rows"]:
            if row["kind"] == "revenue":
                # الميزان بالعُرف المدين-موجب: رصيد الإيراد سالب.
                total += -Decimal(row["balance"])
            elif row["kind"] == "expense":
                total -= Decimal(row["balance"])
        return total

    def test_open_year_net_income_from_ledger(self):
        # سنة مفتوحة: السلوك القديم كما هو.
        bs = balance_sheet(self.company, datetime.date(2025, 12, 31))
        self.assertEqual(Decimal(bs["net_income"]), Decimal("600"))
        self.assertEqual(Decimal(bs["total_equity"]), Decimal("600"))
        self.assertTrue(bs["balanced"])

    def test_closed_year_keeps_net_income(self):
        ledger_before = self._ledger_net_income(2025)
        self.assertEqual(ledger_before, Decimal("600"))
        close_fiscal_year(self.company, self.fy25)

        bs = balance_sheet(self.company, datetime.date(2025, 12, 31))
        # 1) الرقم لا يضيع بعد الإقفال.
        self.assertEqual(Decimal(bs["net_income"]), Decimal("600"))
        # 2) والحقوق لا تُضاعف: الربح داخل 3200 أصلًا.
        self.assertEqual(Decimal(bs["total_equity"]), Decimal("600"))
        self.assertEqual(Decimal(bs["difference"]), Decimal("0"))
        self.assertTrue(bs["balanced"])

    def test_closed_year_comparison_matches_ledger(self):
        close_fiscal_year(self.company, self.fy25)
        cmp = balance_sheet_comparison(self.company, datetime.date(2026, 12, 31), 2025)
        prior = cmp["prior"]
        self.assertEqual(Decimal(prior["net_income"]), Decimal("600"))
        self.assertEqual(Decimal(prior["total_equity"]), Decimal("600"))
        self.assertTrue(prior["balanced"])
        self.assertEqual(Decimal(cmp["current"]["net_income"]), Decimal("0"))
