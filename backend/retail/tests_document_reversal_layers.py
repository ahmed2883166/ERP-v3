"""عكس المستندات يربط بطبقات المستند الأصلي لا بالتكلفة والترتيب (البند ٥).

كانت `restore_receipt_layers` ترفض العكس إن تغيّرت تكلفة طبقة المستند
(مثلًا بتعديل قيمة مخزون لاحق)، و`subtract_breakdowns` لا يطابق الشريحة
إن اختلفت تكلفتها. المطابقة الصحيحة بهوية الطبقة (layer_id).
"""

from decimal import Decimal

from django.test import TestCase

from retail.costing import adjust_stock_value, receive_stock, restore_receipt_layers, subtract_breakdowns
from retail.models import Product, StockCostLayer
from retail.tests import make_company
from warehouses.models import Warehouse


class DocumentLayerIdentityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.warehouse = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="DL1", name="مخزن", is_default=True
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف DL-1",
            sku="DL-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.product.refresh_from_db()
        self.warehouse.refresh_from_db()

    def _receive(self, qty, cost, source_id="GRN-1"):
        return receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal(str(qty)),
            unit_cost=Decimal(str(cost)),
            source_type="goods_receipt_line",
            source_id=source_id,
            warehouse=self.warehouse,
        )

    def test_restore_receipt_layers_matches_by_layer_id_after_value_adjustment(self):
        """تكلفة الطبقة تغيّرت بتعديل قيمة: العكس يعود لنفس الطبقة لا يرفض."""
        self._receive(10, 100)
        layer = StockCostLayer.objects.get(branch=self.branch, product=self.product)
        removed = [{"layer_id": layer.pk, "quantity": "4", "unit_cost": "100.0000"}]
        # نقص 4 من الطبقة ثم رُفعت تكلفتها بتعديل قيمة (ضريبة مرسملة).
        layer.quantity = Decimal("6")
        layer.save(update_fields=["quantity"])
        adjust_stock_value(
            company=self.company,
            branch=self.branch,
            product=self.product,
            amount=Decimal("6"),
            source_type="goods_receipt_line",
            source_id="GRN-1",
            warehouse=self.warehouse,
        )
        layer.refresh_from_db()
        self.assertNotEqual(layer.unit_cost, Decimal("100.0000"))
        total = restore_receipt_layers(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("4"),
            unit_cost=Decimal("100"),
            source_type="goods_receipt_line",
            source_id="GRN-1",
            warehouse=self.warehouse,
            removed_layers=removed,
        )
        layer.refresh_from_db()
        self.assertEqual(layer.quantity, Decimal("10"))
        # القيمة المعادة بتكلفة المستند المحفوظة (4 × 100) لا بالتكلفة المعدّلة.
        self.assertEqual(total, Decimal("400.00"))

    def test_restore_receipt_layers_creates_layer_when_original_is_gone(self):
        """الطبقة الأصلية اختفت: تعود طبقة جديدة بتكلفة المستند لا مطابقة بالتكلفة."""
        self._receive(10, 100)
        layer = StockCostLayer.objects.get(branch=self.branch, product=self.product)
        removed = [{"layer_id": layer.pk, "quantity": "3", "unit_cost": "100.0000"}]
        layer.quantity = Decimal("7")
        layer.save(update_fields=["quantity"])
        layer.delete()
        total = restore_receipt_layers(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("3"),
            unit_cost=Decimal("100"),
            source_type="goods_receipt_line",
            source_id="GRN-1",
            warehouse=self.warehouse,
            removed_layers=removed,
        )
        self.assertEqual(total, Decimal("300.00"))
        restored = StockCostLayer.objects.get(branch=self.branch, product=self.product)
        self.assertEqual(restored.quantity, Decimal("3"))
        self.assertEqual(restored.unit_cost, Decimal("100.0000"))

    def test_restore_after_removed_receipt_does_not_double_stock(self):
        """3 وحدات ترجع 3 لا 6: الاستلام عبر receive_stock + الإضافة اليدوية."""
        from retail.costing import remove_receipt_layers
        from retail.models import Stock

        self._receive(10, 100)
        layer = StockCostLayer.objects.get(branch=self.branch, product=self.product)
        removed = []
        remove_receipt_layers(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("3"),
            unit_cost=Decimal("100"),
            source_type="goods_receipt_line",
            source_id="GRN-1",
            warehouse=self.warehouse,
            removed_layers=removed,
        )
        self.assertEqual(Stock.objects.get(branch=self.branch, product=self.product).quantity, Decimal("7"))
        # الطبقة حُذفت بعد الإزالة (تنظيف بيانات)، ثم عُكس المستند.
        layer.delete()
        restore_receipt_layers(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("3"),
            unit_cost=Decimal("100"),
            source_type="goods_receipt_line",
            source_id="GRN-1",
            warehouse=self.warehouse,
            removed_layers=removed,
        )
        # الرصيد 10 لا 13: الكمية التي عادت كطبقة جديدة لم تُضف مرتين.
        self.assertEqual(Stock.objects.get(branch=self.branch, product=self.product).quantity, Decimal("10"))

    def test_subtract_breakdowns_matches_layer_even_when_cost_changed(self):
        breakdown = [{"layer_id": 7, "quantity": "5", "unit_cost": "100.0000", "warehouse_id": 1}]
        subtractions = [{"layer_id": 7, "quantity": "2", "unit_cost": "110.0000", "warehouse_id": 1}]
        remaining = subtract_breakdowns(breakdown, subtractions)
        self.assertEqual(len(remaining), 1)
        self.assertEqual(remaining[0]["quantity"], "3")

    def test_subtract_breakdowns_keeps_other_warehouse_chunk(self):
        breakdown = [{"layer_id": 7, "quantity": "5", "unit_cost": "100.0000", "warehouse_id": 1}]
        subtractions = [{"layer_id": 7, "quantity": "2", "unit_cost": "100.0000", "warehouse_id": 2}]
        remaining = subtract_breakdowns(breakdown, subtractions)
        self.assertEqual(remaining[0]["quantity"], "5")
