"""اختبارات مقارنة التقارير على سنة مالية ١/٧ – ٣٠/٦ (لا سنة تقويمية).

قبل الإصلاح كانت المقارنة تستبدل السنة على طرفي المدى، فسنة ١/٧/٢٠٢٦ –
٣٠/٦/٢٠٢٧ تُقارن بـ١/٧/٢٠٢٥ – ٣٠/٦/٢٠٢٥: مدى مقلوب طوله أحد عشر شهرًا
أقل. الصحيح: السنة المالية السابقة نفسها (١/٧/٢٠٢٥ – ٣٠/٦/٢٠٢٦).
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import post_journal
from core.models import FiscalYear
from core.services import build_periods, create_fiscal_year
from purchasing.tests import make_company
from reports.services import (
    balance_sheet_comparison,
    income_statement_comparison,
    trial_balance_comparison,
)


def _revenue(company, day, amount):
    post_journal(
        company=company,
        entry_date=day,
        description="إيراد اختبار",
        lines=[
            {"account": "1000", "debit": Decimal(amount)},
            {"account": "4000", "credit": Decimal(amount)},
        ],
    )


class JulyToJuneComparisonTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        # سنة ٢٠٢٥/٢٠٢٦ ثم ٢٠٢٦/٢٠٢٧ — نفس ترتيب الشركة التي تفتح ١/٧.
        self.prior = FiscalYear.objects.create(
            company=self.company,
            name="2025/2026",
            start_date=datetime.date(2025, 7, 1),
            end_date=datetime.date(2026, 6, 30),
        )
        build_periods(self.prior)
        self.current = FiscalYear.objects.create(
            company=self.company,
            name="2026/2027",
            start_date=datetime.date(2026, 7, 1),
            end_date=datetime.date(2027, 6, 30),
        )
        build_periods(self.current)
        _revenue(self.company, datetime.date(2025, 9, 15), "7000")
        _revenue(self.company, datetime.date(2026, 2, 10), "3000")
        _revenue(self.company, datetime.date(2026, 10, 5), "12000")

    def test_income_statement_compares_against_previous_fiscal_year(self):
        payload = income_statement_comparison(
            self.company,
            datetime.date(2026, 7, 1),
            datetime.date(2027, 6, 30),
            compare_year=2025,
        )
        self.assertEqual(payload["prior_date_from"], "2025-07-01")
        self.assertEqual(payload["prior_date_to"], "2026-06-30")
        self.assertEqual(payload["compare_year"], 2025)
        self.assertEqual(payload["current"]["revenue"], "12000.00")
        self.assertEqual(payload["prior"]["revenue"], "10000.00")
        self.assertEqual(payload["comparison"]["revenue"]["variance"], "2000.00")

    def test_without_compare_year_the_previous_fiscal_year_is_used(self):
        payload = income_statement_comparison(
            self.company,
            datetime.date(2026, 7, 1),
            datetime.date(2027, 6, 30),
        )
        self.assertEqual(payload["prior_date_from"], "2025-07-01")
        self.assertEqual(payload["prior_date_to"], "2026-06-30")

    def test_trial_balance_default_comparison_is_not_inverted(self):
        payload = trial_balance_comparison(
            self.company,
            datetime.date(2026, 7, 1),
            datetime.date(2027, 6, 30),
        )
        self.assertLess(payload["prior_date_from"], payload["prior_date_to"])
        self.assertEqual(payload["prior_date_from"], "2025-07-01")
        self.assertEqual(payload["prior_date_to"], "2026-06-30")

    def test_partial_period_compares_same_months_one_year_back(self):
        # نصف السنة: ١/٧–٣١/١٢/٢٠٢٦ يُقارن بـ١/٧–٣١/١٢/٢٠٢٥ (لا سنة كاملة).
        payload = income_statement_comparison(
            self.company,
            datetime.date(2026, 7, 1),
            datetime.date(2026, 12, 31),
        )
        self.assertEqual(payload["prior_date_from"], "2025-07-01")
        self.assertEqual(payload["prior_date_to"], "2025-12-31")
        self.assertEqual(payload["prior"]["revenue"], "7000.00")

    def test_balance_sheet_compares_same_day_one_year_back(self):
        payload = balance_sheet_comparison(self.company, datetime.date(2027, 6, 30), compare_year=2026)
        self.assertEqual(payload["prior_as_of"], "2026-06-30")


class CalendarYearComparisonUnchangedTests(TestCase):
    """سنة ميلادية: المقارنة كما كانت تمامًا (١/١ – ٣١/١٢ من السنة السابقة)."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        create_fiscal_year(self.company, 2025)
        create_fiscal_year(self.company, 2026)
        _revenue(self.company, datetime.date(2025, 3, 3), "500")
        _revenue(self.company, datetime.date(2026, 3, 3), "800")

    def test_calendar_year_prior_period_is_previous_calendar_year(self):
        payload = income_statement_comparison(
            self.company,
            datetime.date(2026, 1, 1),
            datetime.date(2026, 12, 31),
            compare_year=2025,
        )
        self.assertEqual(payload["prior_date_from"], "2025-01-01")
        self.assertEqual(payload["prior_date_to"], "2025-12-31")
        self.assertEqual(payload["prior"]["revenue"], "500.00")
