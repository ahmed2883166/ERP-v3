"""أساس سالب في نسب التغير ومقامات سالبة في النسب المالية (بند ١٥، ٢٠ ديسمبر ٢٠٢٦).

العيب: `_cmp` كان يحسب نسبة التغير لأي أساس غير صفري، فتحسّن من ‎−100,000‎
إلى +50,000 يُعرض ‎−150%‎ (التحسّن يبدو انهيارًا). و`_div` كان يرفض المقام
الصفري وحده، فمخزون سالب يعطي «أيام مخزون» بالسالب تُعرض كأنها طبيعية.

القاعدة الآن: نسبة التغير تُترك فارغة (None) عند أساس غير موجب، وأي نسبة
مقامها غير موجب تُترك فارغة مع سبب في `note_ar`، وأيام الدوران تُترك فارغة
إذا كان رصيدها سالبًا.
"""

from decimal import Decimal

from django.test import TestCase

from accounting.services import post_journal, seed_default_chart
from core.models import Period
from core.services import create_fiscal_year
from reports.services import financial_ratios, income_statement_comparison
from retail.tests import make_company


class NegativeBaseTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        seed_default_chart(self.company)
        period = Period.objects.filter(fiscal_year__company=self.company).order_by("start_date").first()
        self.date_from, self.date_to = period.start_date, period.end_date
        self.prior_year = self.date_from.year - 1
        create_fiscal_year(self.company, self.prior_year)
        self.prior_from = self.date_from.replace(year=self.prior_year)
        self.prior_to = self.date_to.replace(year=self.prior_year)

    def _journal(self, entry_date, lines, source_id, source_type="sale"):
        return post_journal(
            company=self.company,
            branch=self.branch,
            entry_date=entry_date,
            description=source_id,
            lines=lines,
            source_type=source_type,
            source_id=source_id,
        )

    def _ratios(self):
        return financial_ratios(self.company, self.date_from, self.date_to, self.prior_year)

    def _ratio(self, report, key):
        return next(row for row in report["ratios"] if row["key"] == key)

    # ————— نسبة التغير على أساس سالب —————
    def test_change_pct_blank_when_prior_is_negative(self):
        """إيراد سالب في سنة المقارنة (مرتجع) ثم إيراد موجب: الفرق يظهر، النسبة لا."""
        self._journal(
            self.prior_to,
            [
                {"account": "4000", "debit": Decimal("1000"), "credit": Decimal("0")},
                {"account": "1100", "debit": Decimal("0"), "credit": Decimal("1000")},
            ],
            "NEG-PRIOR",
        )
        self._journal(
            self.date_to,
            [
                {"account": "1100", "debit": Decimal("500"), "credit": Decimal("0")},
                {"account": "4000", "debit": Decimal("0"), "credit": Decimal("500")},
            ],
            "POS-CURRENT",
        )
        report = income_statement_comparison(self.company, self.date_from, self.date_to, self.prior_year)
        revenue = report["comparison"]["revenue"]
        self.assertEqual(Decimal(revenue["prior"]), Decimal("-1000.00"))
        self.assertEqual(Decimal(revenue["current"]), Decimal("500.00"))
        # الفرق يبقى معروضًا: ٥٠٠ − (−١٠٠٠) = ١٥٠٠.
        self.assertEqual(Decimal(revenue["variance"]), Decimal("1500.00"))
        self.assertIsNone(revenue["change_pct"])

    def test_change_pct_still_computed_on_a_positive_base(self):
        self._journal(
            self.prior_to,
            [
                {"account": "1100", "debit": Decimal("1000"), "credit": Decimal("0")},
                {"account": "4000", "debit": Decimal("0"), "credit": Decimal("1000")},
            ],
            "BASE-PRIOR",
        )
        self._journal(
            self.date_to,
            [
                {"account": "1100", "debit": Decimal("1500"), "credit": Decimal("0")},
                {"account": "4000", "debit": Decimal("0"), "credit": Decimal("1500")},
            ],
            "BASE-CURRENT",
        )
        report = income_statement_comparison(self.company, self.date_from, self.date_to, self.prior_year)
        self.assertEqual(report["comparison"]["revenue"]["change_pct"], "50.00")

    def test_change_pct_still_blank_on_a_zero_base(self):
        """السلوك القديم عند الأساس الصفري لم يتغير."""
        self._journal(
            self.date_to,
            [
                {"account": "1100", "debit": Decimal("700"), "credit": Decimal("0")},
                {"account": "4000", "debit": Decimal("0"), "credit": Decimal("700")},
            ],
            "ZERO-PRIOR",
        )
        report = income_statement_comparison(self.company, self.date_from, self.date_to, self.prior_year)
        self.assertIsNone(report["comparison"]["revenue"]["change_pct"])

    # ————— أيام المخزون برصيد سالب —————
    def test_inventory_days_blank_when_inventory_is_negative(self):
        # مخزون سالب: إخراج أكبر من الإدخال.
        self._journal(
            self.date_from,
            [
                {"account": "1200", "debit": Decimal("1000"), "credit": Decimal("0")},
                {"account": "3100", "debit": Decimal("0"), "credit": Decimal("1000")},
            ],
            "STOCK-IN",
            source_type="opening_entry",
        )
        self._journal(
            self.date_to,
            [
                {"account": "5000", "debit": Decimal("5000"), "credit": Decimal("0")},
                {"account": "1200", "debit": Decimal("0"), "credit": Decimal("5000")},
            ],
            "STOCK-OUT",
            source_type="cogs",
        )
        report = self._ratios()
        inventory_days = self._ratio(report, "inventory_days")
        self.assertIsNone(inventory_days["value"])
        self.assertIn("لا تُحسب", inventory_days["note_ar"])

    def test_inventory_days_computed_with_a_positive_inventory(self):
        self._journal(
            self.date_from,
            [
                {"account": "1200", "debit": Decimal("9000"), "credit": Decimal("0")},
                {"account": "3100", "debit": Decimal("0"), "credit": Decimal("9000")},
            ],
            "POS-IN",
            source_type="opening_entry",
        )
        self._journal(
            self.date_to,
            [
                {"account": "5000", "debit": Decimal("3000"), "credit": Decimal("0")},
                {"account": "1200", "debit": Decimal("0"), "credit": Decimal("3000")},
            ],
            "POS-OUT",
            source_type="cogs",
        )
        report = self._ratios()
        inventory_days = self._ratio(report, "inventory_days")
        self.assertIsNotNone(inventory_days["value"])
        self.assertIsNone(inventory_days["note_ar"])

    # ————— نسبة بمقام سالب —————
    def test_current_ratio_blank_when_current_liabilities_are_negative(self):
        # موردون سالبون: مدين أكبر من دائن بلا رصيد سابق.
        self._journal(
            self.date_to,
            [
                {"account": "2000", "debit": Decimal("4000"), "credit": Decimal("0")},
                {"account": "1100", "debit": Decimal("0"), "credit": Decimal("4000")},
            ],
            "NEG-LIAB",
        )
        report = self._ratios()
        current_ratio = self._ratio(report, "current_ratio")
        self.assertIsNone(current_ratio["value"])
        self.assertIn("لا تُحسب", current_ratio["note_ar"])

    def test_zero_denominator_still_blank(self):
        """المقام الصفري: نفس السلوك السابق (None)، والآن مع سبب."""
        report = self._ratios()
        current_ratio = self._ratio(report, "current_ratio")
        self.assertIsNone(current_ratio["value"])
