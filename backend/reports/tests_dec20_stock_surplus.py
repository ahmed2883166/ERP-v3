"""تجاري/مخزون (منخفض، كود): فائض الجرد كان يظهر داخل «إيراد» قائمة الدخل.

تسوية الجرد بالزيادة تُقيَّد دائنة على 4200، فكان إيراد القائمة يخلط
المبيعات بفائض الجرد (2025: 8,465 بدل مبيعات 8,400). الآن يُفصل بندًا
مستقلًا كالعجز في 5200، والصافي لا يتغيّر.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, post_journal
from reports.services import income_statement
from retail.models import Product
from retail.tests import make_company


class StockSurplusSeparationTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        Product.objects.create(
            company=self.company,
            name="صنف",
            sku="SUR-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )

    def _post(self, lines, source_type):
        return post_journal(
            company=self.company,
            entry_date=datetime.date.today(),
            description="قيد اختبار",
            lines=[{"account": get_account(self.company, code), "debit": d, "credit": c} for code, d, c in lines],
            source_type=source_type,
            source_id="1",
            created_by=self.user,
            branch=self.branch,
        )

    def test_surplus_is_a_separate_line_not_inside_revenue(self):
        # مبيعات 8,400 (4000 دائن) وفائض جرد 65 على 4200 من قيد تسوية مخزون.
        self._post([("1100", Decimal("8400"), Decimal("0")), ("4000", Decimal("0"), Decimal("8400"))], "sales_invoice")
        self._post([("1200", Decimal("65"), Decimal("0")), ("4200", Decimal("0"), Decimal("65"))], "stock_adjustment")
        result = income_statement(self.company, datetime.date.today(), datetime.date.today())
        self.assertEqual(Decimal(result["revenue"]), Decimal("8400.00"))
        self.assertEqual(Decimal(result["stock_surplus"]), Decimal("65.00"))
        self.assertEqual(Decimal(result["net_income"]), Decimal("8465.00"))

    def test_other_income_on_4200_is_not_treated_as_stock_surplus(self):
        self._post(
            [("1100", Decimal("1000"), Decimal("0")), ("4200", Decimal("0"), Decimal("1000"))], "service_invoice"
        )
        result = income_statement(self.company, datetime.date.today(), datetime.date.today())
        self.assertEqual(Decimal(result["stock_surplus"]), Decimal("0.00"))
        self.assertEqual(Decimal(result["revenue"]), Decimal("1000.00"))
