"""حركات حقوق الملكية: الإقفال مفتاحان والتوزيعات سطر مستقل (بند ١٦، ٢٠ ديسمبر ٢٠٢٦).

العيب: إجمالي `profit_closing` كان صفرًا كل سنة لأن +الربح على الأرباح
المرحلة و‎−الربح‎ على الربح غير المقفل يتقاصان في الإجمالي، وتوزيعات ١٥,٠٠٠
كانت داخل `other_movements`. المكوّنات كانت صحيحة والإجمالي يطابق الميزانية.

القاعدة الآن:
- الإقفال مفتاحان: `profit_closing` (+X على 3200) و`profit_closing_out`
  (‎−X‎ على الربح غير المقفل) — فالإجمالي يطلع صفر بمجموع المفتاحين،
  والقيمة والاتجاه ظاهران.
- التوزيعات: خصم صافٍ على الأرباح المرحلة **مقابله نقد/بنك** ولا هو إقفال
  ولا حركة رأس مال ⇒ سطر `distributions`. خصم مقابله مصروف/ذمم (تسوية سنة
  سابقة) يبقى في `other_movements` — لا تصنيف توزيعات غلط.
"""

from decimal import Decimal

from django.test import TestCase

from accounting.models import ChartOfAccount
from accounting.services import post_journal, seed_default_chart
from core.models import Period
from reports.services import equity_statement
from retail.tests import make_company
from treasury.models import TreasuryAccount


class EquityMovementsTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        seed_default_chart(self.company)
        period = Period.objects.filter(fiscal_year__company=self.company).order_by("start_date").first()
        self.date_from, self.date_to = period.start_date, period.end_date
        self.cash_account = ChartOfAccount.objects.get(company=self.company, code="1000")
        TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=self.cash_account,
            current_balance=Decimal("0"),
        )
        self._journal(
            self.date_from,
            [
                {"account": "1000", "debit": Decimal("100000"), "credit": Decimal("0")},
                {"account": "3000", "debit": Decimal("0"), "credit": Decimal("100000")},
            ],
            "CAPITAL",
            source_type="opening_entry",
        )
        # ربح الفترة 10,000: بيع نقدي.
        self._journal(
            self.date_to,
            [
                {"account": "1000", "debit": Decimal("10000"), "credit": Decimal("0")},
                {"account": "4000", "debit": Decimal("0"), "credit": Decimal("10000")},
            ],
            "SALE",
        )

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

    def _close_profit(self):
        """قيد إقفال: تصفير الإيراد وترحيل الربح إلى 3200."""
        self._journal(
            self.date_to,
            [
                {"account": "4000", "debit": Decimal("10000"), "credit": Decimal("0")},
                {"account": "3200", "debit": Decimal("0"), "credit": Decimal("10000")},
            ],
            "CLOSE",
            source_type="closing",
        )

    def _report(self):
        return equity_statement(self.company, self.date_from, self.date_to)

    def _component(self, report, key):
        return next(row for row in report["components"] if row["key"] == key)

    def test_closing_is_two_keys_that_sum_to_zero(self):
        self._close_profit()
        report = self._report()
        totals = report["totals"]["movements"]
        self.assertEqual(Decimal(totals["profit_closing"]), Decimal("10000.00"))
        self.assertEqual(Decimal(totals["profit_closing_out"]), Decimal("-10000.00"))
        self.assertEqual(Decimal(totals["profit_closing"]) + Decimal(totals["profit_closing_out"]), Decimal("0.00"))
        retained = self._component(report, "retained_earnings")
        self.assertEqual(Decimal(retained["movements"]["profit_closing"]), Decimal("10000.00"))
        current = self._component(report, "current_profit")
        self.assertEqual(Decimal(current["movements"]["profit_closing_out"]), Decimal("-10000.00"))
        # القائمة ما زالت متماسكة.
        self.assertEqual(Decimal(report["check_difference"]), Decimal("0.00"))

    def test_no_distributions_when_there_are_none(self):
        self._close_profit()
        report = self._report()
        self.assertEqual(Decimal(report["totals"]["movements"]["distributions"]), Decimal("0.00"))
        retained = self._component(report, "retained_earnings")
        self.assertEqual(Decimal(retained["movements"]["distributions"]), Decimal("0.00"))

    def test_cash_distribution_gets_its_own_line(self):
        self._close_profit()
        self._journal(
            self.date_to,
            [
                {"account": "3200", "debit": Decimal("4000"), "credit": Decimal("0")},
                {"account": "1000", "debit": Decimal("0"), "credit": Decimal("4000")},
            ],
            "DIVIDEND",
        )
        report = self._report()
        totals = report["totals"]["movements"]
        self.assertEqual(Decimal(totals["distributions"]), Decimal("-4000.00"))
        retained = self._component(report, "retained_earnings")
        self.assertEqual(Decimal(retained["movements"]["distributions"]), Decimal("-4000.00"))
        # لم تبق في «أخرى».
        self.assertEqual(Decimal(retained["movements"]["other_movements"]), Decimal("0.00"))
        self.assertEqual(Decimal(report["check_difference"]), Decimal("0.00"))

    def test_prior_year_adjustment_is_not_a_distribution(self):
        """خصم على 3200 مقابله مصروف/ذمم = تسوية، تبقى في «أخرى»."""
        self._close_profit()
        self._journal(
            self.date_to,
            [
                {"account": "3200", "debit": Decimal("1500"), "credit": Decimal("0")},
                {"account": "1100", "debit": Decimal("0"), "credit": Decimal("1500")},
            ],
            "PRIOR-ADJ",
        )
        report = self._report()
        retained = self._component(report, "retained_earnings")
        self.assertEqual(Decimal(retained["movements"]["distributions"]), Decimal("0.00"))
        self.assertEqual(Decimal(retained["movements"]["other_movements"]), Decimal("-1500.00"))
        self.assertEqual(Decimal(report["totals"]["movements"]["distributions"]), Decimal("0.00"))

    def test_distribution_and_adjustment_side_by_side(self):
        self._close_profit()
        self._journal(
            self.date_to,
            [
                {"account": "3200", "debit": Decimal("4000"), "credit": Decimal("0")},
                {"account": "1000", "debit": Decimal("0"), "credit": Decimal("4000")},
            ],
            "DIVIDEND-2",
        )
        self._journal(
            self.date_to,
            [
                {"account": "3200", "debit": Decimal("1500"), "credit": Decimal("0")},
                {"account": "1100", "debit": Decimal("0"), "credit": Decimal("1500")},
            ],
            "ADJ-2",
        )
        report = self._report()
        retained = self._component(report, "retained_earnings")
        self.assertEqual(Decimal(retained["movements"]["distributions"]), Decimal("-4000.00"))
        self.assertEqual(Decimal(retained["movements"]["other_movements"]), Decimal("-1500.00"))
        # الإجمالي ما زال يطابق الميزانية.
        self.assertEqual(Decimal(report["total_equity"]), Decimal(report["balance_sheet_total_equity"]))
        self.assertEqual(Decimal(report["check_difference"]), Decimal("0.00"))
