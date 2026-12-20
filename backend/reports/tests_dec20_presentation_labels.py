"""عرض وتسميات: وحدة كل نسبة وتسمية إجماليات المقارنة (بند ١٨، ٢٠ ديسمبر ٢٠٢٦).

الهوامش تُرجع في الـAPI **كسورًا** (٠٫٦) لا مئويات، ونسبة التداول **مضاعفًا**
(١٫٤) لا كسرًا، وأيام الدوران أيامًا. حقل وحدة واحد بقاعدة على اللاحقة كان
يوصف نسبة التداول «نسبة (٠ إلى ١)» فتضربها الواجهة في ١٠٠ وتعرض «١٤٠%» —
رقم غلط بثقة. الوحدة الآن **مفتاح بمفتاح** في `RATIO_UNITS`، والتست يمرّ على
كل مفاتيح التقرير بلا استثناء.

وإجماليا مقارنة ميزان المراجعة **حركة فترة** لا أرصدة — صار لهما
`totals_label_ar`. **ما تغيّر رقم واحد.**
"""

from decimal import Decimal

from django.test import TestCase

from accounting.models import ChartOfAccount
from accounting.services import post_journal, seed_default_chart
from core.models import Period
from reports.services import RATIO_UNITS, _cash_codes, financial_ratios, trial_balance_comparison
from retail.tests import make_company


class PresentationLabelsTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        seed_default_chart(self.company)
        period = Period.objects.filter(fiscal_year__company=self.company).order_by("start_date").first()
        self.date_from, self.date_to = period.start_date, period.end_date
        post_journal(
            company=self.company,
            branch=self.branch,
            entry_date=self.date_to,
            description="بيع",
            lines=[
                {"account": "1100", "debit": Decimal("1000"), "credit": Decimal("0")},
                {"account": "4000", "debit": Decimal("0"), "credit": Decimal("1000")},
            ],
            source_type="sale",
            source_id="P-1",
        )
        post_journal(
            company=self.company,
            branch=self.branch,
            entry_date=self.date_to,
            description="تكلفة",
            lines=[
                {"account": "5000", "debit": Decimal("400"), "credit": Decimal("0")},
                {"account": "1200", "debit": Decimal("0"), "credit": Decimal("400")},
            ],
            source_type="cogs",
            source_id="P-2",
        )

    def _ratios(self):
        return financial_ratios(self.company, self.date_from, self.date_to, self.date_from.year - 1)

    def _by_key(self):
        return {row["key"]: row for row in self._ratios()["ratios"]}

    def test_every_ratio_key_has_an_explicit_unit(self):
        """لا مفتاح بلا وحدة — ولا وحدة افتراضية بالقياس على اللاحقة."""
        rows = self._by_key()
        self.assertEqual(set(rows), set(RATIO_UNITS))
        for key, row in rows.items():
            with self.subTest(key=key):
                self.assertEqual(row["unit"], RATIO_UNITS[key][0])
                self.assertEqual(row["unit_ar"], RATIO_UNITS[key][1])
                self.assertIn(row["unit"], {"ratio", "times", "days"})

    def test_margins_are_fractions(self):
        row = self._by_key()["gross_margin"]
        self.assertEqual(row["unit"], "ratio")
        self.assertEqual(Decimal(row["value"]), Decimal("0.6000"))

    def test_liquidity_and_leverage_ratios_are_multiples(self):
        rows = self._by_key()
        for key in ("current_ratio", "quick_ratio", "debt_to_equity"):
            with self.subTest(key=key):
                self.assertEqual(rows[key]["unit"], "times")
                self.assertIn("مضاعف", rows[key]["unit_ar"])

    def test_days_ratios_are_days(self):
        rows = self._by_key()
        for key in ("receivables_days", "inventory_days", "payables_days"):
            with self.subTest(key=key):
                self.assertEqual(rows[key]["unit"], "days")
                self.assertEqual(rows[key]["unit_ar"], "أيام")

    def test_trial_balance_totals_are_labelled_as_movements(self):
        report = trial_balance_comparison(self.company, self.date_from, self.date_to, self.date_from.year - 1)
        self.assertIn("حركة", report["totals_label_ar"])
        self.assertIn("ليست أرصدة", report["totals_label_ar"])

    def test_cash_codes_include_fixed_bank_codes(self):
        """تعريف النقدية يشمل 1010/1020 الثابتة حتى بلا حساب خزينة مربوط."""
        codes = _cash_codes(self.company)
        self.assertTrue({"1000", "1010", "1020"} <= codes)
        linked = ChartOfAccount.objects.get(company=self.company, code="1010")
        self.assertIn(linked.code, codes)
