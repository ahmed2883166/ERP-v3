"""بند 22 — الإصدارات التاريخية لضريبة الدخل وخصم الشريحة.

قبل الإصلاح كان في الجدول إصدار واحد من 2024-03-01، فأي دورة مرتبات
أقدم تُرفض. الأرقام هنا من نصوص القوانين (روابط المصادر في
`hr/tax_data.py`)، والخصم يُمنح مرة واحدة على الضريبة المستحقة حسب أعلى
شريحة — لا بتخفيض نسبة الشريحة نفسها.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from hr.models import TaxTableVersion
from hr.services import annual_income_tax
from hr.tax_data import (
    EGYPT_LAW_16_2020_BRACKET_GROUPS,
    EGYPT_LAW_7_2024_BRACKET_GROUPS,
    EGYPT_LAW_82_2017_BRACKET_GROUPS,
)


class HistoricalTaxTableTests(TestCase):
    def test_pre_2024_period_has_a_version(self):
        for day in (datetime.date(2018, 5, 1), datetime.date(2021, 6, 15), datetime.date(2023, 12, 31)):
            with self.subTest(day=day):
                version = TaxTableVersion.effective_for("EG", day)
                self.assertIsNotNone(version)

    def test_2017_version_brackets_and_exemption(self):
        version = TaxTableVersion.effective_for("EG", datetime.date(2018, 5, 1))
        self.assertEqual(Decimal(version.annual_personal_exemption), Decimal("7000"))
        brackets = version.bracket_groups[0]["brackets"]
        self.assertEqual(brackets[0]["up_to"], "7200")
        self.assertEqual(brackets[1]["discount_percent"], "80")

    def test_2020_version_brackets_and_exemption(self):
        before_july = TaxTableVersion.effective_for("EG", datetime.date(2020, 5, 1))
        self.assertEqual(Decimal(before_july.annual_personal_exemption), Decimal("7000"))
        self.assertEqual(before_july.bracket_groups[0]["brackets"][0]["up_to"], "8000")

        after_july = TaxTableVersion.effective_for("EG", datetime.date(2020, 8, 1))
        self.assertEqual(Decimal(after_july.annual_personal_exemption), Decimal("9000"))
        self.assertEqual(after_july.bracket_groups[0]["brackets"][1]["discount_percent"], "85")

    def test_2024_version_untouched(self):
        version = TaxTableVersion.effective_for("EG", datetime.date(2025, 1, 1))
        self.assertEqual(Decimal(version.annual_personal_exemption), Decimal("20000"))
        self.assertEqual(version.bracket_groups, EGYPT_LAW_7_2024_BRACKET_GROUPS)


class BracketDiscountMathTests(TestCase):
    def _tax(self, groups):
        return {"annual_personal_exemption": "0", "annual_bracket_groups": groups}

    def test_2017_second_bracket_discount_is_eighty_percent(self):
        # 20000: 7200 معفاة + 12800 × 10% = 1280، وبخصم 80% = 256.
        tax = annual_income_tax(Decimal("20000"), self._tax(EGYPT_LAW_82_2017_BRACKET_GROUPS))
        self.assertEqual(tax, Decimal("256.000"))

    def test_2020_second_bracket_discount_is_eighty_five_percent(self):
        # 20000: 8000 معفاة + 12000 × 10% = 1200، وبخصم 85% = 180.
        tax = annual_income_tax(Decimal("20000"), self._tax(EGYPT_LAW_16_2020_BRACKET_GROUPS))
        self.assertEqual(tax, Decimal("180.000"))

    def test_discount_follows_the_highest_bracket_only(self):
        # 100000: 8000 معفاة + 22000×10% + 15000×15% + 55000×20% = 15450،
        # والشريحة الأعلى هي الرابعة (خصم 7.5%) = 14291.25.
        tax = annual_income_tax(Decimal("100000"), self._tax(EGYPT_LAW_16_2020_BRACKET_GROUPS))
        self.assertEqual(tax, Decimal("14291.2500"))

    def test_top_bracket_gets_no_discount(self):
        # 300000: 2200 + 2250 + 31000 + 100000×22.5% = 57950 بلا خصم.
        tax = annual_income_tax(Decimal("300000"), self._tax(EGYPT_LAW_16_2020_BRACKET_GROUPS))
        self.assertEqual(tax, Decimal("57950.000"))

    def test_2024_table_is_unchanged_by_the_new_key(self):
        # 60000: 40000 بنسبة 0 + 15000×10% + 5000×15% = 2250 بلا خصم.
        tax = annual_income_tax(Decimal("60000"), self._tax(EGYPT_LAW_7_2024_BRACKET_GROUPS))
        self.assertEqual(tax, Decimal("2250.000"))
