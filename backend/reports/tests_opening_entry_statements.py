"""القيد الافتتاحي رصيد بداية في القوائم كلها، لا نشاط داخل الفترة.

قرار من مراجعة القوائم (٢٠/١٢/٢٠٢٦): قيد أول يوم (opening_entry وما
يشبهه) كان يظهر تدفقات نقدية استثمارية وتمويلية في قائمة التدفقات
المباشرة، و«حركة» في قائمة حقوق الملكية، بينما النسب تعامله رصيد
بداية — ثلاث دلالات للافتتاحي في ثلاث قوائم.
"""

from decimal import Decimal

from django.test import TestCase

from accounting.services import post_journal
from core.models import Period
from reports.services import cash_flow, equity_statement
from retail.tests import make_company


class OpeningEntryStatementTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        period = Period.objects.filter(fiscal_year__company=self.company).order_by("start_date").first()
        self.date_from, self.date_to = period.start_date, period.end_date
        post_journal(
            company=self.company,
            branch=self.branch,
            entry_date=self.date_from,
            description="قيد افتتاحي",
            lines=[
                {"account": "1000", "debit": Decimal("20000"), "credit": Decimal("0")},
                {"account": "1400", "debit": Decimal("100000"), "credit": Decimal("0")},
                {"account": "1200", "debit": Decimal("60000"), "credit": Decimal("0")},
                {"account": "3100", "debit": Decimal("0"), "credit": Decimal("180000")},
            ],
            source_type="opening_entry",
            source_id="OPEN-1",
        )

    def test_opening_entry_is_not_a_cash_flow(self):
        cf = cash_flow(self.company, self.date_from, self.date_to)
        self.assertEqual(cf["operating"]["net"], "0.00")
        self.assertEqual(cf["investing"]["net"], "0.00")
        self.assertEqual(cf["financing"]["net"], "0.00")
        self.assertEqual(cf["net_cash_flow"], "0.00")
        self.assertEqual(cf["opening_cash"], "20000.00")
        self.assertEqual(cf["closing_cash"], "20000.00")
        self.assertEqual(cf["check_difference"], "0.00")

    def test_opening_entry_is_opening_equity_not_a_movement(self):
        eq = equity_statement(self.company, self.date_from, self.date_to)
        opening = next(c for c in eq["components"] if c["key"] == "opening_balance")
        self.assertEqual(opening["opening"], "180000.00")
        self.assertEqual(opening["movements"]["other_movements"], "0.00")
        self.assertEqual(opening["movements"]["capital_movements"], "0.00")
        self.assertEqual(opening["closing"], "180000.00")
        self.assertEqual(eq["totals"]["movement_total"], "0.00")
        self.assertEqual(eq["check_difference"], "0.00")
