"""توزيع تعديل قيمة المخزون على كل طبقات الاستلام وعكسه (البند ٦).

المراجعة: adjust_stock_value كان يرفع تكلفة الطبقة الأولى وحدها،
فالطبقة الثانية من نفس الاستلام (الوحدة الأخيرة التي تُفصل لضبط
القرش) تبقى على تكلفتها القديمة وتختلف قيمة الطبقات عن قيمة
الاستلام. المثال المرجعي: استلام 3 وحدات بـ37.9967 وتعديل 3 جنيه.
"""

from decimal import Decimal

from django.test import TestCase

from retail.costing import (
    adjust_stock_value,
    consume_stock,
    receive_stock,
    reverse_stock_value_adjustment,
    stock_value,
)
from retail.models import Product, StockCostLayer
from retail.tests import make_company
from warehouses.models import Warehouse


class StockValueDistributionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.warehouse = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="VD1", name="مخزن", is_default=True
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف VD-1",
            sku="VD-1",
            purchase_price=Decimal("37.9967"),
            sale_price=Decimal("60"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.product.refresh_from_db()
        self.warehouse.refresh_from_db()

    def _receive(self, qty, cost, source_id="GRN-V1"):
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

    def _layers(self):
        return list(
            StockCostLayer.objects.filter(branch=self.branch, product=self.product).order_by("created_at", "id")
        )

    def test_adjustment_spreads_over_all_remaining_layers_by_quantity(self):
        """3 جنيه على طبقتين (2 و1) من 37.9967: كل طبقة تاخد نصيبها."""
        self._receive(3, "37.9967")
        layers = self._layers()
        self.assertEqual(len(layers), 2)
        before = {layer.pk: (layer.quantity, layer.unit_cost) for layer in layers}
        before_value = stock_value(self.company, self.branch, self.product, warehouse=self.warehouse)

        result = adjust_stock_value(
            company=self.company,
            branch=self.branch,
            product=self.product,
            amount=Decimal("3"),
            source_type="goods_receipt_line",
            source_id="GRN-V1",
            warehouse=self.warehouse,
            detail=True,
        )

        self.assertEqual(result["applied"], Decimal("3.00"))
        self.assertEqual(len(result["distribution"]), 2)
        self.assertEqual(sum(Decimal(row["amount"]) for row in result["distribution"]), Decimal("3.00"))
        after_value = stock_value(self.company, self.branch, self.product, warehouse=self.warehouse)
        self.assertEqual(after_value - before_value, Decimal("3.00"))
        for layer in self._layers():
            self.assertGreater(layer.unit_cost, before[layer.pk][1])

    def test_reversal_restores_every_layer_cost(self):
        self._receive(3, "37.9967")
        before = {layer.pk: layer.unit_cost for layer in self._layers()}
        result = adjust_stock_value(
            company=self.company,
            branch=self.branch,
            product=self.product,
            amount=Decimal("3"),
            source_type="goods_receipt_line",
            source_id="GRN-V1",
            warehouse=self.warehouse,
            detail=True,
        )
        reversed_amount = reverse_stock_value_adjustment(
            company=self.company,
            branch=self.branch,
            product=self.product,
            amount=result["applied"],
            quantity=result["quantity"],
            source_type="goods_receipt_line",
            source_id="GRN-V1",
            warehouse=self.warehouse,
        )
        self.assertEqual(reversed_amount, Decimal("3.00"))
        for layer in self._layers():
            self.assertEqual(layer.unit_cost, before[layer.pk])

    def test_reversal_uses_saved_distribution_when_given(self):
        self._receive(3, "37.9967")
        before = {layer.pk: layer.unit_cost for layer in self._layers()}
        result = adjust_stock_value(
            company=self.company,
            branch=self.branch,
            product=self.product,
            amount=Decimal("3"),
            source_type="goods_receipt_line",
            source_id="GRN-V1",
            warehouse=self.warehouse,
            detail=True,
        )
        reverse_stock_value_adjustment(
            company=self.company,
            branch=self.branch,
            product=self.product,
            amount=result["applied"],
            quantity=result["quantity"],
            source_type="goods_receipt_line",
            source_id="GRN-V1",
            warehouse=self.warehouse,
            distribution=result["distribution"],
        )
        for layer in self._layers():
            self.assertEqual(layer.unit_cost, before[layer.pk])

    def test_reversal_rejected_when_quantity_changed(self):
        self._receive(3, "37.9967")
        result = adjust_stock_value(
            company=self.company,
            branch=self.branch,
            product=self.product,
            amount=Decimal("3"),
            source_type="goods_receipt_line",
            source_id="GRN-V1",
            warehouse=self.warehouse,
            detail=True,
        )
        consume_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("1"),
            warehouse=self.warehouse,
        )
        with self.assertRaisesMessage(ValueError, "تغيّرت كمية"):
            reverse_stock_value_adjustment(
                company=self.company,
                branch=self.branch,
                product=self.product,
                amount=result["applied"],
                quantity=result["quantity"],
                source_type="goods_receipt_line",
                source_id="GRN-V1",
                warehouse=self.warehouse,
            )
