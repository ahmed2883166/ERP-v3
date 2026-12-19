"""L-040 (فرق القرش): تكلفة المبيعات تساوي قيمة المخزون بالضبط عند النفاد.

العيب: تصفية فرق التقريب عند نفاد الرصيد كانت مقتصرة على طريقة AVG.
مسار FIFO كان يصرف ٣ وحدات بـ٣٣٫٣٣٣٣ ثم ٧ بـ١١٠ (قيمة ٨٧٠٫٠٠) مقابل
تكلفة مبيعات ٨٦٩٫٩٩ — القرش يختفي من 1200 ولا يدخل تكلفة المبيعات.
الإصلاح: التصفية عند النفاد لكل الطرق، على البند الأخير نفسه.
"""

from decimal import Decimal

from django.test import TestCase

from retail.costing import consume_stock, receive_stock
from retail.models import Product, Stock
from retail.tests import make_company
from warehouses.models import Warehouse


class CostExhaustionExactTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.warehouse = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="EX", name="مخزن النفاد", is_default=True
        )

    def _product(self, sku, method):
        return Product.objects.create(
            company=self.company,
            name=sku,
            sku=sku,
            purchase_price=Decimal("0"),
            sale_price=Decimal("0"),
            tax_rate=Decimal("0"),
            cost_method=method,
        )

    def _receive(self, product, quantity, unit_cost):
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal(quantity),
            unit_cost=Decimal(unit_cost),
            warehouse=self.warehouse,
            created_by=self.user,
        )

    def _consume(self, product, quantity):
        return consume_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal(quantity),
            warehouse=self.warehouse,
            created_by=self.user,
        )

    def _stock(self, product):
        return Stock.objects.get(branch=self.branch, product=product, warehouse=self.warehouse)

    def _exhaust_unit_by_unit(self, method):
        product = self._product(f"EX-{method}", method)
        # ٣ وحدات بـ١٠٠ إجمالًا (متوسط ٣٣٫٣٣٣٣) + ٧ بـ١١٠ ⇒ قيمة ٨٧٠٫٠٠
        self._receive(product, "3", Decimal("100") / 3)
        self._receive(product, "7", "110")
        value_at_receipt = self._stock(product).book_value
        self.assertEqual(value_at_receipt, Decimal("870.00"))
        cogs = [self._consume(product, "1") for _ in range(10)]
        stock = self._stock(product)
        self.assertEqual(stock.quantity, Decimal("0"))
        self.assertEqual(stock.book_value, Decimal("0.00"))
        self.assertEqual(stock.average_cost, Decimal("0"))
        # تكلفة المبيعات = قيمة المخزون وقت الاستلام، بلا قرش معلّق.
        self.assertEqual(sum(cogs, Decimal("0")), value_at_receipt)

    def test_fifo_consumption_charges_the_full_inventory_value(self):
        self._exhaust_unit_by_unit("FIFO")

    def test_avg_consumption_charges_the_full_inventory_value(self):
        self._exhaust_unit_by_unit("AVG")

    def test_restock_after_full_sale_is_charged_at_its_own_cost(self):
        # إعادة التموين بعد بيع كامل: الطريقتان تحمّلان البضاعة الجديدة
        # بتكلفتها هي (2000)، لا بسعر البضاعة القديمة ولا بمتوسط مخلوط.
        for method in ("FIFO", "AVG"):
            product = self._product(f"RS-{method}", method)
            self._receive(product, "10", "100")
            first = self._consume(product, "10")
            self._receive(product, "10", "200")
            second = self._consume(product, "10")
            self.assertEqual(first, Decimal("1000.00"))
            self.assertEqual(second, Decimal("2000.00"))
            self.assertEqual(self._stock(product).book_value, Decimal("0.00"))
