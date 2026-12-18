"""بند L-040 — تقريب متوسط AVG يخلق فرق قرش دائمًا.

المتوسط كان يُحفظ بأربع منازل، فتُراكم كل حركة كسر قرش ويبقى فرق دائم
بين مجموع تكلفة الصرف وقيمة المخزون المتبقي وتكلفة الداخل. الآن المتوسط
بثماني منازل والتقريب للقرش عند الترحيل فقط، فالفرق يتصفّر بالمليم.
"""

from decimal import Decimal

from django.test import TestCase

from retail.costing import consume_stock, receive_stock, stock_value
from retail.models import Product
from retail.tests import make_company
from warehouses.models import Warehouse


class AverageCostPrecisionTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.warehouse = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="AVG-W", name="مخزن", is_default=True
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف كسور",
            sku="AVG-1000",
            purchase_price=Decimal("7.77"),
            sale_price=Decimal("10"),
            tax_rate=Decimal("0"),
            cost_method="AVG",
        )

    def test_thousand_movements_keep_value_to_the_cent(self):
        total_in = Decimal("0")
        total_out = Decimal("0")
        for index in range(1000):
            if index % 2 == 0:
                quantity = Decimal("3.333")
                unit_cost = Decimal("7.77") + Decimal(index % 7) / Decimal("100")
                result = receive_stock(
                    company=self.company,
                    branch=self.branch,
                    product=self.product,
                    quantity=quantity,
                    unit_cost=unit_cost,
                    source_type="test_receipt",
                    source_id=f"R-{index}",
                    warehouse=self.warehouse,
                )
                total_in += result["inventory_value"]
            else:
                total_out += consume_stock(
                    company=self.company,
                    branch=self.branch,
                    product=self.product,
                    quantity=Decimal("1.111"),
                    source_type="test_issue",
                    source_id=f"I-{index}",
                    warehouse=self.warehouse,
                )
        remaining = stock_value(self.company, self.branch, self.product, warehouse=self.warehouse)
        self.assertEqual(total_in - total_out, remaining)
        # الصرف الكلي والباقي بالمليم: لا كسر قرش معلّق.
        self.assertEqual((total_out + remaining).quantize(Decimal("0.01")), total_in.quantize(Decimal("0.01")))
