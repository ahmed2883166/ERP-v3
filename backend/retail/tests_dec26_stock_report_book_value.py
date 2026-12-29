"""بند ٣ (منخفض) — انحراف قرش/قرشين بين تقرير المخزون ودفتر 1200.

تقييم التقرير كان «الكمية × متوسط التكلفة المقرَّب»، بينما الدفتر يخصم
مبالغ مقرّبة قرشًا عند كل صرف — فبيفضل فرق صغير يتراكم ولا يتصفّر،
والتقرير يقول رقمًا والدفتر رقمًا آخر. الآن التقرير يقرأ القيمة الدفترية
المرصودة على الصف (نفس ما يقرأه كارت الصنف)، وصف لم يُقيَّم قط يبقى على
بديله الموثّق (سعر الشراء).
"""

from decimal import Decimal

from django.test import TestCase

from reports.services import stock_report
from retail.costing import stock_values_for_rows
from retail.models import Product, Stock
from retail.tests import make_company
from warehouses.models import Warehouse


class StockReportBookValueTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.warehouse = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="BV1", name="مخزن القيمة", is_default=True
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف تقريب",
            sku="BV-1",
            purchase_price=Decimal("1"),
            sale_price=Decimal("2"),
            tax_rate=Decimal("0"),
        )
        # 3 وحدات: متوسط محفوظ 1.0000 لكن القيمة المرحّلة على 1200 هي 3.33
        # (سلسلة صرف سابقة قرّبت القرش) — تقييم التقرير القديم كان 3.00.
        cls.stock = Stock.objects.create(
            company=cls.company,
            branch=cls.branch,
            warehouse=cls.warehouse,
            product=cls.product,
            quantity=Decimal("3"),
            average_cost=Decimal("1.0000"),
            average_cost_initialized=True,
            book_value=Decimal("3.33"),
        )

    def test_report_value_follows_the_posted_book_value(self):
        values = stock_values_for_rows(company=self.company, stocks=[self.stock])

        self.assertEqual(values[self.stock.pk], Decimal("3.33"))

    def test_stock_report_row_matches_the_posted_value(self):
        report = stock_report(self.company)

        rows = [row for row in report["rows"] if row.get("product_id") == self.product.pk]
        self.assertTrue(rows)
        self.assertEqual(Decimal(rows[0]["value_amount"]), Decimal("3.33"))

    def test_row_without_a_posted_value_keeps_the_documented_fallback(self):
        legacy = Stock.objects.create(
            company=self.company,
            branch=self.branch,
            warehouse=self.warehouse,
            product=Product.objects.create(
                company=self.company,
                name="صنف قديم بلا تقييم",
                sku="BV-2",
                purchase_price=Decimal("5"),
                sale_price=Decimal("9"),
                tax_rate=Decimal("0"),
            ),
            quantity=Decimal("2"),
        )

        values = stock_values_for_rows(company=self.company, stocks=[legacy])

        # بلا طبقات وبلا قيمة مرحّلة: سعر الشراء (2 × 5).
        self.assertEqual(values[legacy.pk], Decimal("10.00"))
