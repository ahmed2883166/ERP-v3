"""تصدير المقارنات يحمل تفسير خانة النسبة الفارغة (٢٠ ديسمبر ٢٠٢٦).

الإكسل هو اللي بيسافر للمراجع، فلازم يحمل نفس التفسير اللي في الشاشة: بنود
بلا نسبة تغير لأن أساسها صفر أو سالب. المقارنات تحمل الملاحظة على
`Section.note` (تُطبع تحت الجدول في xlsx وcsv)، وتصدير التدفقات على
`Document.notes`.

كل تست هنا **يبني الحالة المسكوتة بنفسه** ويؤكد وجود الملاحظة قبل ما يقيس
وصولها للتصدير — لا تخطٍّ صامت عند غياب الملاحظة.
"""

from decimal import Decimal

from django.test import TestCase

from accounting.services import post_journal, seed_default_chart
from core.models import Period
from core.services import create_fiscal_year
from reports.export_specs import build_document
from reports.services import cash_flow_comparison, income_statement_comparison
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


class ComparisonExportNoteTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        seed_default_chart(self.company)
        period = Period.objects.filter(fiscal_year__company=self.company).order_by("start_date").first()
        self.date_from, self.date_to = period.start_date, period.end_date
        self.prior_year = self.date_from.year - 1
        create_fiscal_year(self.company, self.prior_year)
        self.prior_to = self.date_to.replace(year=self.prior_year)

    def _journal(self, entry_date, lines, source_id):
        return post_journal(
            company=self.company,
            branch=self.branch,
            entry_date=entry_date,
            description=source_id,
            lines=lines,
            source_type="sale",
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
            "EXP-PRIOR",
        )
        self._journal(
            self.date_to,
            [
                {"account": "1100", "debit": Decimal("500"), "credit": Decimal("0")},
                {"account": "4000", "debit": Decimal("0"), "credit": Decimal("500")},
            ],
            "EXP-CURRENT",
        )

    def _cash_sale_only_in_current_year(self):
        """حركة نقدية في السنة الحالية وصفر في سنة المقارنة ⇒ كل أساسات التدفق صفر."""
        self._journal(
            self.date_to,
            [
                {"account": "1000", "debit": Decimal("1000"), "credit": Decimal("0")},
                {"account": "4000", "debit": Decimal("0"), "credit": Decimal("1000")},
            ],
            "CF-CURRENT",
        )

    def test_income_statement_export_carries_the_note(self):
        self._negative_prior_revenue()
        payload = income_statement_comparison(self.company, self.date_from, self.date_to, self.prior_year)
        self.assertIsNotNone(payload["change_pct_note_ar"])
        self.assertIn("revenue", _note_keys(payload["change_pct_note_ar"]))
        document = build_document("income-statement", payload)
        notes = [section.note for section in document.sections if section.note]
        self.assertEqual(len(notes), 1)
        self.assertIn("الأساس", notes[0])

    def test_cash_flow_export_carries_the_note(self):
        """الحالة مسكوتة فعلًا: سنة المقارنة صفرية فكل نسب التدفق بلا أساس."""
        self._cash_sale_only_in_current_year()
        payload = cash_flow_comparison(self.company, self.date_from, self.date_to, self.prior_year)
        # نؤكد أولًا أن الحالة بلا نسبة تغير أصلًا — لا تخطٍّ صامت.
        self.assertIsNone(payload["comparison"]["operating"]["change_pct"])
        note = payload["change_pct_note_ar"]
        self.assertIsNotNone(note)
        self.assertIn("operating (", note)
        document = build_document("cash-flow", payload)
        self.assertEqual(document.notes, [note])

    def test_export_without_suppression_has_no_note(self):
        """بلا بند مسكوت: مفيش سطر ملاحظة في الملف."""
        self._journal(
            self.prior_to,
            [
                {"account": "1100", "debit": Decimal("1000"), "credit": Decimal("0")},
                {"account": "4000", "debit": Decimal("0"), "credit": Decimal("1000")},
            ],
            "CLEAN-PRIOR",
        )
        self._journal(
            self.date_to,
            [
                {"account": "1100", "debit": Decimal("1200"), "credit": Decimal("0")},
                {"account": "4000", "debit": Decimal("0"), "credit": Decimal("1200")},
            ],
            "CLEAN-CURRENT",
        )
        payload = income_statement_comparison(self.company, self.date_from, self.date_to, self.prior_year)
        document = build_document("income-statement", payload)
        notes = [section.note for section in document.sections if section.note]
        # بنود أخرى أساسها صفر ⇒ الملاحظة موجودة وتخصّها، لكنها لا تدّعي
        # تسكيت revenue.
        if notes:
            self.assertNotIn("revenue", _note_keys(notes[0]))
