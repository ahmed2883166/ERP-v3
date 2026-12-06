"""تصنيف التدفقات النقدية بأصل الالتزام لا بحساب السداد (fixes11 بند 14).

شراء أصل ثابت آجل ثم سداد المورد: استثماري لا تشغيلي.
سداد أصل قرض بنكي: تمويلي لا تشغيلي.
"""

import datetime

from django.test import TestCase

from accounting.models import ChartOfAccount
from accounting.services import post_journal
from core.services import create_fiscal_year
from purchasing.tests import make_company
from reports.services import cash_flow


class CashFlowOriginTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.year = datetime.date.today().year
        create_fiscal_year(self.company, self.year)
        self.jan_from = datetime.date(self.year, 1, 1)
        self.jan_to = datetime.date(self.year, 1, 31)
        # رأس مال نقدي افتتاحي خارج فترة القياس حتى لا تختلط الأقسام.
        self._post(datetime.date(self.year, 1, 1), [("1000", "100000", 0), ("3000", 0, "100000")])

    def _post(self, day, lines):
        return post_journal(
            company=self.company,
            entry_date=day,
            description="قيد اختبار",
            lines=[{"account": code, "debit": d, "credit": c} for code, d, c in lines],
            created_by=self.user,
        )

    def _flow(self):
        return cash_flow(self.company, datetime.date(self.year, 1, 2), self.jan_to)

    def test_asset_bought_on_credit_then_supplier_paid_is_investing(self):
        day = datetime.date(self.year, 1, 10)
        self._post(day, [("1400", "8000", 0), ("2000", 0, "8000")])  # أصل آجل
        self._post(datetime.date(self.year, 1, 20), [("2000", "8000", 0), ("1000", 0, "8000")])
        result = self._flow()
        self.assertEqual(result["investing"]["outflows"], "8000.00")
        self.assertEqual(result["investing"]["net"], "-8000.00")
        self.assertEqual(result["operating"]["net"], "0.00")
        self.assertEqual(result["net_cash_flow"], "-8000.00")
        self.assertEqual(result["check_difference"], "0.00")

    def test_mixed_payable_split_by_origin_fifo(self):
        day = datetime.date(self.year, 1, 10)
        # فاتورة واحدة: أصل 800 + مخزون 200 مقابل موردين 1000.
        self._post(day, [("1400", "800", 0), ("1200", "200", 0), ("2000", 0, "1000")])
        self._post(datetime.date(self.year, 1, 20), [("2000", "1000", 0), ("1000", 0, "1000")])
        result = self._flow()
        self.assertEqual(result["investing"]["outflows"], "800.00")
        self.assertEqual(result["operating"]["outflows"], "200.00")
        self.assertEqual(result["net_cash_flow"], "-1000.00")
        self.assertEqual(result["check_difference"], "0.00")

    def test_inventory_on_credit_then_paid_stays_operating(self):
        day = datetime.date(self.year, 1, 10)
        self._post(day, [("1200", "3000", 0), ("2000", 0, "3000")])
        self._post(datetime.date(self.year, 1, 20), [("2000", "3000", 0), ("1000", 0, "3000")])
        result = self._flow()
        self.assertEqual(result["operating"]["outflows"], "3000.00")
        self.assertEqual(result["investing"]["net"], "0.00")
        self.assertEqual(result["check_difference"], "0.00")

    def test_loan_drawdown_and_principal_repayment_are_financing(self):
        ChartOfAccount.objects.create(
            company=self.company,
            code="2400",
            name_ar="قروض بنكية",
            kind=ChartOfAccount.Kind.LIABILITY,
        )
        self._post(datetime.date(self.year, 1, 10), [("1000", "50000", 0), ("2400", 0, "50000")])
        self._post(datetime.date(self.year, 1, 20), [("2400", "10000", 0), ("1000", 0, "10000")])
        result = self._flow()
        self.assertEqual(result["financing"]["inflows"], "50000.00")
        self.assertEqual(result["financing"]["outflows"], "10000.00")
        self.assertEqual(result["financing"]["net"], "40000.00")
        self.assertEqual(result["operating"]["net"], "0.00")
        self.assertEqual(result["net_cash_flow"], "40000.00")
        self.assertEqual(result["check_difference"], "0.00")
