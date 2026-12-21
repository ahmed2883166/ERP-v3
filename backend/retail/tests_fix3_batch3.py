"""تجاري-113: الطبقة الراجعة بمرتجع تحتفظ بتاريخها فتتقدم في FIFO.

قاعدة موثقة للمستخدم في docs/inventory-costing-ar.md — هذا اختبار
السيناريو المثبّت لها: يناير 10×50، فبراير 10×80، بيع 10 ثم مرتجعها،
فالبيع التالي يستهلك الراجعة (500) لا طبقة فبراير (800).
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from retail.costing import consume_stock, consume_stock_detail, receive_stock, restore_stock_layers
from retail.models import Product
from retail.tests import make_company
from warehouses.models import Warehouse


class Fix3FifoReturnedLayerTests(TestCase):
    def test_returned_layer_consumed_before_newer_layer(self):
        company, branch, user = make_company()
        warehouse = Warehouse.objects.create(
            company=company, branch=branch, code="F3W", name="مخزن دفعة3", is_default=True
        )
        product = Product.objects.create(
            company=company,
            name="صنف FIFO دفعة3",
            sku="F3-FIFO",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )
        receive_stock(
            company=company,
            branch=branch,
            product=product,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            warehouse=warehouse,
            movement_date=datetime.date(2026, 1, 10),
        )
        receive_stock(
            company=company,
            branch=branch,
            product=product,
            quantity=Decimal("10"),
            unit_cost=Decimal("80"),
            warehouse=warehouse,
            movement_date=datetime.date(2026, 2, 10),
        )
        total, breakdown = consume_stock_detail(
            company=company,
            branch=branch,
            product=product,
            quantity=Decimal("10"),
            warehouse=warehouse,
            movement_date=datetime.date(2026, 2, 20),
        )
        self.assertEqual(total, Decimal("500"))
        restore_stock_layers(
            company=company,
            branch=branch,
            product=product,
            breakdown=breakdown,
            movement_date=datetime.date(2026, 3, 1),
        )
        second = consume_stock(
            company=company,
            branch=branch,
            product=product,
            quantity=Decimal("10"),
            warehouse=warehouse,
            movement_date=datetime.date(2026, 3, 5),
        )
        self.assertEqual(second, Decimal("500"))
