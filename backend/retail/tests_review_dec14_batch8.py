"""مراجعة 14/12/2026 — الدفعة 8: تكلفة المخزون (عكس NRV، تعديل قيمة بلا طبقة).

7) رصيد قديم بلا طبقات: التقييم كان ينشئ طبقة بسعر الشراء ويسجّلها في
   اللقطة حتى لو لم تُخفَّض، فيرفض العكس بعدها لأن تكلفتها لا تساوي
   NRV — تخفيض لا يمكن عكسه.
8) تعديل قيمة استلام كان يرجع لطبقة أخرى عند غياب طبقة الاستلام، فيرفع
   تكلفة استلام آخر ويستحيل عكسه (العكس يبحث عن طبقة الاستلام نفسها).
"""

from decimal import Decimal

from django.test import TestCase

from retail.costing import (
    adjust_stock_value,
    apply_nrv_write_down,
    consume_stock,
    receive_stock,
    restore_nrv_write_down,
)
from retail.models import Product, Stock, StockCostLayer
from retail.tests import make_company


def _receive(company, branch, product, qty, cost, source_id="r1"):
    return receive_stock(
        company=company,
        branch=branch,
        product=product,
        quantity=Decimal(str(qty)),
        unit_cost=Decimal(str(cost)),
        source_type="goods_receipt_line",
        source_id=source_id,
    )


def _make_product(company, purchase_price="5"):
    return Product.objects.create(
        company=company,
        name="صنف تقييم",
        sku="NRV-1",
        purchase_price=Decimal(purchase_price),
        sale_price=Decimal("100"),
        cost_method="FIFO",
    )


class NrvReversalWithLegacyBalanceTests(TestCase):
    """البند 7: تخفيض رصيد قديم بلا طبقات قابل للعكس."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.product = _make_product(cls.company)
        _receive(cls.company, cls.branch, cls.product, 6, 10, source_id="r1")
        stock = Stock.objects.get(company=cls.company, branch=cls.branch, product=cls.product)
        # رصيد قديم بلا طبقات: 4 وحدات فوق الطبقات الست
        stock.quantity = Decimal("10")
        stock.save(update_fields=["quantity"])

    def test_write_down_of_legacy_balance_can_be_restored(self):
        result = apply_nrv_write_down(
            company=self.company,
            branch=self.branch,
            product=self.product,
            nrv_per_unit=Decimal("8"),
            source_id="1",
        )
        self.assertEqual(result["adjustment_amount"], Decimal("12.00"))

        restore_nrv_write_down(
            company=self.company,
            branch=self.branch,
            product=self.product,
            snapshot=result["snapshot"],
            nrv_per_unit=Decimal("8"),
        )

        layer = StockCostLayer.objects.get(company=self.company, product=self.product)
        self.assertEqual(layer.unit_cost, Decimal("10.0000"))


class StockValueAdjustmentWithoutItsLayerTests(TestCase):
    """البند 8: لا تعديل قيمة على طبقة استلام أخرى."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.product = _make_product(cls.company, purchase_price="10")
        _receive(cls.company, cls.branch, cls.product, 5, 10, source_id="r1")
        _receive(cls.company, cls.branch, cls.product, 5, 10, source_id="r2")
        # استُهلكت طبقة الاستلام الأول بالكامل
        consume_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("5"),
            source_type="test",
            source_id="sell-1",
        )

    def test_adjustment_skips_when_the_receipt_layer_is_gone(self):
        other_layer = StockCostLayer.objects.get(company=self.company, product=self.product, source_id="r2")
        before = other_layer.unit_cost

        result = adjust_stock_value(
            company=self.company,
            branch=self.branch,
            product=self.product,
            amount=Decimal("100"),
            source_type="goods_receipt_line",
            source_id="r1",
            detail=True,
        )

        self.assertEqual(result["applied"], Decimal("0"))
        other_layer.refresh_from_db()
        self.assertEqual(other_layer.unit_cost, before)
