"""١٥٨ — أيام الفترة تُحسب لكل فترة بأيامها، لا بأيام فترة التقرير.

`financial_ratios` كان يحسب `days` من الفترة المطلوبة مرة واحدة ويستخدمه
في نسب الأيام للفترة السابقة كمان. فبراير ٢٠٢٤ (٢٩ يومًا) مقابل فبراير
٢٠٢٣ (٢٨ يومًا) كان يضرب نسبة السنة السابقة في ٢٩.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import post_journal
from core.services import create_fiscal_year
from purchasing.tests import make_company
from reports.services import financial_ratios

D = Decimal


class PriorPeriodDaysTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        create_fiscal_year(self.company, 2023)
        create_fiscal_year(self.company, 2024)
        # فبراير ٢٠٢٣: ذمم 28,000 وإيراد 28,000 ⇒ نسبة 1.0 × ٢٨ يومًا = 28.
        post_journal(
            company=self.company,
            entry_date=datetime.date(2023, 2, 10),
            description="إيراد فبراير ٢٠٢٣",
            lines=[
                {"account": "1100", "debit": D("28000"), "credit": D("0")},
                {"account": "4300", "debit": D("0"), "credit": D("28000")},
            ],
            branch=self.branch,
        )

    def test_prior_year_day_ratios_use_their_own_period_length(self):
        report = financial_ratios(
            self.company,
            datetime.date(2024, 2, 1),
            datetime.date(2024, 2, 29),
            compare_year=2023,
        )
        row = next(r for r in report["ratios"] if r["key"] == "receivables_days")
        # الفترة السابقة ٢٠٢٣/٢/١ → ٢٠٢٣/٢/٢٨ = ٢٨ يومًا: 1.0 × 28 = 28.00، لا 29.00.
        self.assertEqual(row["prior_value"], "28.0000")
