"""حارس القيمة الدفترية: لا تنزل تحت الصفر في كل طرق التكلفة (بند ٢٠٦).

``stock.book_value`` رقم مرصود يُخصم منه عند كل صرف. لو الرقم المرصود أقل
من تكلفة الصرف — فرق قديم سابق للحارس أو إعادة تقييم ناقصة — كان الخصم
يترك قيمة سالبة تُقرأ غلطًا في التقييم وبيتراكم الفرق مع كل حركة بعدها.
الصرف كان يعمل كده في كل الطرق، لا FIFO وحده.

السالب مرفوض. والنزول تحت قيمة الطبقات ولسه فوق الصفر **يمرّ** (إيقاف
صرف صنف على فرق قديم يمنع بيعه) ويُعلَن في تقرير المخزن.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from retail.costing import consume_stock, receive_stock
from retail.models import Product, Stock
from retail.tests import make_company
from warehouses.models import Warehouse


class BookValueFloorTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.warehouse = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="BV", name="مخزن حارس", is_default=True
        )
        cls.today = datetime.date.today()

    def _product(self, sku, method="FIFO"):
        return Product.objects.create(
            company=self.company,
            name=f"صنف {sku}",
            sku=sku,
            purchase_price=Decimal("100"),
            sale_price=Decimal("200"),
            cost_method=method,
            tax_rate=Decimal("0"),
        )

    def _received(self, product, quantity="10", unit_cost="50"):
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal(quantity),
            unit_cost=Decimal(unit_cost),
            warehouse=self.warehouse,
            movement_date=self.today - datetime.timedelta(days=5),
        )
        return Stock.objects.get(company=self.company, branch=self.branch, product=product, warehouse=self.warehouse)

    def _consume(self, product, quantity):
        return consume_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal(quantity),
            warehouse=self.warehouse,
            movement_date=self.today,
        )

    def test_negative_book_value_is_refused_before_it_is_written(self):
        """قيمة دفترية 50 وصرف بتكلفة 80 ⇒ مرفوض، والرصيد كما هو."""
        product = self._product("BV-NEG")
        stock = self._received(product, quantity="10", unit_cost="50")
        # فرق قديم: القيمة المرصودة أقل من الطبقات (500).
        stock.book_value = Decimal("50")
        stock.save(update_fields=["book_value"])

        with self.assertRaisesMessage(ValueError, "تحت الصفر"):
            self._consume(product, "2")

        stock.refresh_from_db()
        self.assertEqual(stock.book_value, Decimal("50"))
        self.assertEqual(stock.quantity, Decimal("10"))

    def test_sale_above_zero_but_below_layers_passes(self):
        """طبقات 500 وقيمة دفترية 480: الصرف بيمرّ (مفيش رفض) والرصيد بيتخصم."""
        product = self._product("BV-GAP")
        stock = self._received(product, quantity="10", unit_cost="50")
        stock.book_value = Decimal("480")
        stock.save(update_fields=["book_value"])

        self._consume(product, "1")

        stock.refresh_from_db()
        self.assertEqual(stock.quantity, Decimal("9"))
        self.assertGreaterEqual(stock.book_value, Decimal("0"))
        self.assertEqual(stock.book_value, Decimal("430.00"))

    def test_healthy_stock_passes_unchanged(self):
        product = self._product("BV-OK")
        stock = self._received(product, quantity="10", unit_cost="50")
        self.assertEqual(stock.book_value, Decimal("500.00"))

        self._consume(product, "2")

        stock.refresh_from_db()
        self.assertEqual(stock.quantity, Decimal("8"))
        self.assertEqual(stock.book_value, Decimal("400.00"))


class LegacyUnvaluedPassTests(TestCase):
    """صنف قديم غير مُقيَّم: يمرّ، ويظهر موسومًا في تقرير المخزن (بند ٢٠٦)."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.warehouse = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="BV2", name="مخزن قديم", is_default=True
        )
        cls.today = datetime.date.today()

    def _legacy_stock(self, sku="BV-LEGACY", quantity="10"):
        """كمية بلا طبقات وبلا قيمة دفترية — الحالة اللي كسرت الريجرشن."""
        product = Product.objects.create(
            company=self.company,
            name=f"صنف {sku}",
            sku=sku,
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
        )
        Stock.objects.create(
            company=self.company,
            branch=self.branch,
            warehouse=self.warehouse,
            product=product,
            quantity=Decimal(quantity),
            average_cost=Decimal("0"),
            book_value=Decimal("0"),
        )
        return product

    def test_unvalued_stock_can_be_issued_and_is_declared(self):
        product = self._legacy_stock()
        consume_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("3"),
            warehouse=self.warehouse,
            movement_date=self.today,
        )
        stock = Stock.objects.get(company=self.company, branch=self.branch, product=product, warehouse=self.warehouse)
        self.assertEqual(stock.quantity, Decimal("7"))
        # الرصيد السالب هنا من صنف غير مُقيَّم، لا فرق تراكم بعد الحارس.
        self.assertEqual(stock.book_value, Decimal("-150.00"))

        from warehouses.services import warehouse_stock_summary

        summary = warehouse_stock_summary(company=self.company, warehouse=self.warehouse)
        row = summary["rows"][0]
        self.assertEqual(row["book_value_state"], "UNVALUED")
        self.assertEqual(summary["unvalued_count"], 1)
        self.assertEqual(summary["below_layers_count"], 0)
