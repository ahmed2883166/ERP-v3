"""تفسير خانة نسبة التغير الفارغة في المقارنات (٢٠ ديسمبر ٢٠٢٦).

بعد إصلاح الأساس السالب (بند ١٥) صارت `change_pct` تُترك فارغة عند أساس
صفر أو سالب. لكن الفراغ وحده في جدول مقارنة يُقرأ «مفيش تغير» أو «بيانات
ناقصة»، لا «الأساس سالب». فكل مقارنة بتحمل الآن `change_pct_note_ar` تذكر
البنود وأساسها، ولا تظهر إن كانت كل النسب محسوبة.

الواجهة أصلًا ترسم `None` كـ«—» (`frontend/src/pages/reports/format.ts` —
`fmtPct` بترجع «—» للقيمة غير الرقمية)، وتخفي عمود النسبة كلية لو كل
الصفوف فارغة؛ فالتفسير مطلوب من الـAPI لا من الواجهة.
"""

from decimal import Decimal

from django.test import TestCase

from accounting.services import post_journal, seed_default_chart
from core.models import Period
from core.services import create_fiscal_year
from reports.services import (
    balance_sheet_comparison,
    cash_flow_comparison,
    income_statement_comparison,
)
from retail.tests import make_company


def _note_keys(note):
    """مفاتيح البنود المذكورة في ملاحظة نسبة التغير.

    «other_revenue (» يحتوي «revenue (» كنص فرعي، فمقارنة النص الخام تعطي
    نتيجة خاطئة (بند revenue يبدو مسكوتًا وهو محسوب). نفكّ البنود ونقارن
    المفتاح نفسه.
    """
    if not note or ": " not in note:
        return set()
    return {item.split(" (", 1)[0] for item in note.split(": ", 1)[1].split("، ")}


class ChangePctNoteTests(TestCase):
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

    def _negative_prior_revenue(self):
        """إيراد سالب في سنة المقارنة (مرتجع) وإيراد موجب في السنة الحالية."""
        self._journal(
            self.prior_to,
            [
                {"account": "4000", "debit": Decimal("1000"), "credit": Decimal("0")},
                {"account": "1100", "debit": Decimal("0"), "credit": Decimal("1000")},
            ],
            "NOTE-PRIOR",
        )
        self._journal(
            self.date_to,
            [
                {"account": "1100", "debit": Decimal("500"), "credit": Decimal("0")},
                {"account": "4000", "debit": Decimal("0"), "credit": Decimal("500")},
            ],
            "NOTE-CURRENT",
        )

    def test_income_statement_comparison_explains_the_blank(self):
        self._negative_prior_revenue()
        report = income_statement_comparison(self.company, self.date_from, self.date_to, self.prior_year)
        self.assertIsNone(report["comparison"]["revenue"]["change_pct"])
        note = report["change_pct_note_ar"]
        self.assertIsNotNone(note)
        self.assertIn("revenue", note)
        self.assertIn("الأساس", note)
        self.assertIn("-1000.00", note)

    def test_note_absent_when_every_change_is_computed(self):
        self._journal(
            self.prior_to,
            [
                {"account": "1100", "debit": Decimal("1000"), "credit": Decimal("0")},
                {"account": "4000", "debit": Decimal("0"), "credit": Decimal("1000")},
            ],
            "OK-PRIOR",
        )
        self._journal(
            self.date_to,
            [
                {"account": "1100", "debit": Decimal("1500"), "credit": Decimal("0")},
                {"account": "4000", "debit": Decimal("0"), "credit": Decimal("1500")},
            ],
            "OK-CURRENT",
        )
        report = income_statement_comparison(self.company, self.date_from, self.date_to, self.prior_year)
        self.assertEqual(report["comparison"]["revenue"]["change_pct"], "50.00")
        # بنود أخرى بلا حركة أساسها صفر ⇒ الملاحظة موجودة وتسمّيها، ولا
        # تدّعي أن كل النسب محسوبة.
        self.assertIsNotNone(report["change_pct_note_ar"])
        self.assertNotIn("revenue", _note_keys(report["change_pct_note_ar"]))

    def test_balance_sheet_comparison_carries_the_note_key(self):
        report = balance_sheet_comparison(self.company, self.date_to, self.prior_year)
        self.assertIn("change_pct_note_ar", report)
        self.assertIn("change_pct", report["comparison"]["assets"])

    def test_cash_flow_comparison_carries_the_note_key(self):
        report = cash_flow_comparison(self.company, self.date_from, self.date_to, self.prior_year)
        self.assertIn("change_pct_note_ar", report)
        self.assertIn("net_cash_flow", report["comparison"])

    def test_note_names_every_suppressed_line(self):
        self._negative_prior_revenue()
        report = income_statement_comparison(self.company, self.date_from, self.date_to, self.prior_year)
        suppressed = [key for key, row in report["comparison"].items() if row["change_pct"] is None]
        note = report["change_pct_note_ar"]
        for key in suppressed:
            with self.subTest(key=key):
                self.assertIn(f"{key} (", note)
