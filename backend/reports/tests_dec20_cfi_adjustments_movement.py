"""تسويات التدفق غير المباشر من حركة الفترة لا من فرق رصيدين (بند #١، ٢٠ ديسمبر ٢٠٢٦).

العيب: تسوية الإهلاك كانت تُحسب فرق رصيد تراكمي بين أول الفترة وآخرها، وقيد
الإقفال (٣١ ديسمبر) يصفّر حسابات المصروف، فالتغير عبر سنة مقفولة **صفر** مهما
كان الإهلاك — فتسوية الإهلاك صفر في كل السنوات المقفلة، والقائمة لا تتطابق
(`reconciles=false`، والفرق يسقط في «غير مصنف»).

القاعدة الآن: التسوية = **حركة الفترة** على حسابات المصروف/الإيراد **بلا قيود
الإقفال**.
"""

from decimal import Decimal

from django.test import TestCase

from accounting.services import post_journal, seed_default_chart
from core.models import Period
from reports.services import cash_flow_indirect
from retail.tests import make_company


class IndirectAdjustmentMovementTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        seed_default_chart(self.company)
        period = Period.objects.filter(fiscal_year__company=self.company).order_by("start_date").first()
        self.date_from, self.date_to = period.start_date, period.end_date

    def _journal(self, entry_date, lines, source_id, source_type="manual"):
        return post_journal(
            company=self.company,
            branch=self.branch,
            entry_date=entry_date,
            description=source_id,
            lines=lines,
            source_type=source_type,
            source_id=source_id,
        )

    def _closed_year_scenario(self):
        """سنة مقفولة: إيراد آجل 10,000 + إهلاك 1,000 + قيد إقفال يصفّر الاثنين."""
        self._journal(
            self.date_to,
            [
                {"account": "1100", "debit": Decimal("10000"), "credit": Decimal("0")},
                {"account": "4000", "debit": Decimal("0"), "credit": Decimal("10000")},
            ],
            "SALE",
            source_type="sale",
        )
        self._journal(
            self.date_to,
            [
                {"account": "6400", "debit": Decimal("1000"), "credit": Decimal("0")},
                {"account": "1410", "debit": Decimal("0"), "credit": Decimal("1000")},
            ],
            "DEP",
            source_type="depreciation",
        )
        # قيد الإقفال: تصفير الإيراد والمصروف في الأرباح المرحلة.
        self._journal(
            self.date_to,
            [
                {"account": "4000", "debit": Decimal("10000"), "credit": Decimal("0")},
                {"account": "6400", "debit": Decimal("0"), "credit": Decimal("1000")},
                {"account": "3200", "debit": Decimal("0"), "credit": Decimal("9000")},
            ],
            "CLOSE",
            source_type="closing",
        )

    def _flow(self):
        return cash_flow_indirect(self.company, self.date_from, self.date_to)

    def _adjustment(self, report, key):
        return next(row for row in report["adjustments"] if row["key"] == key)

    def test_depreciation_adjustment_is_not_zero_in_a_closed_year(self):
        self._closed_year_scenario()
        report = self._flow()
        self.assertEqual(Decimal(self._adjustment(report, "depreciation")["amount"]), Decimal("1000.00"))
        self.assertEqual(Decimal(report["adjustments_total"]), Decimal("1000.00"))

    def test_closed_year_reconciles(self):
        """الإقفال لا يغيّر التدفق: التشغيلي = المباشر، والفرق صفر."""
        self._closed_year_scenario()
        report = self._flow()
        self.assertEqual(Decimal(report["unclassified"]), Decimal("0.00"))
        self.assertTrue(report["reconciles"])

    def test_unclosed_year_keeps_the_same_adjustment(self):
        """بلا قيد إقفال: نفس الرقم — الإصلاح لا يغيّر سنة غير مقفولة."""
        self._journal(
            self.date_to,
            [
                {"account": "1100", "debit": Decimal("10000"), "credit": Decimal("0")},
                {"account": "4000", "debit": Decimal("0"), "credit": Decimal("10000")},
            ],
            "SALE-2",
            source_type="sale",
        )
        self._journal(
            self.date_to,
            [
                {"account": "6400", "debit": Decimal("1000"), "credit": Decimal("0")},
                {"account": "1410", "debit": Decimal("0"), "credit": Decimal("1000")},
            ],
            "DEP-2",
            source_type="depreciation",
        )
        report = self._flow()
        self.assertEqual(Decimal(self._adjustment(report, "depreciation")["amount"]), Decimal("1000.00"))
        self.assertEqual(Decimal(report["unclassified"]), Decimal("0.00"))

    def test_previous_period_depreciation_does_not_leak(self):
        """إهلاك سنة سابقة لا يدخل تسوية السنة الحالية (حركة الفترة فقط)."""
        from core.services import create_fiscal_year

        prior_year = self.date_from.year - 1
        create_fiscal_year(self.company, prior_year)
        self._journal(
            self.date_from.replace(year=prior_year),
            [
                {"account": "6400", "debit": Decimal("4000"), "credit": Decimal("0")},
                {"account": "1410", "debit": Decimal("0"), "credit": Decimal("4000")},
            ],
            "DEP-PRIOR",
            source_type="depreciation",
        )
        self._journal(
            self.date_to,
            [
                {"account": "6400", "debit": Decimal("700"), "credit": Decimal("0")},
                {"account": "1410", "debit": Decimal("0"), "credit": Decimal("700")},
            ],
            "DEP-CURRENT",
            source_type="depreciation",
        )
        report = self._flow()
        self.assertEqual(Decimal(self._adjustment(report, "depreciation")["amount"]), Decimal("700.00"))
