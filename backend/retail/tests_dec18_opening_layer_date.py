"""بند M-093 — رصيد افتتاحي مؤرخ في الماضي يدخل FIFO بتاريخ الإدخال.

الطبقة كانت تُنشأ بتاريخ اليوم (تاريخ الإدخال) لا بتاريخ الافتتاح،
فيدخل الرصيد الافتتاحي كأحدث طبقة: مشتريات لاحقة بتاريخ أقدم منه
تُصرف قبله، وتكلفة البيع تأتي من الطبقة الخطأ.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from retail.costing import consume_stock, receive_stock
from retail.models import Product, StockCostLayer
from retail.services import create_opening_stock
from retail.tests import make_company


class OpeningStockLayerDateTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.product = Product.objects.create(
            company=self.company,
            name="صنف افتتاحي",
            sku="OPEN-DATE-1",
            purchase_price=Decimal("10"),
            sale_price=Decimal("20"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )

    def test_layer_takes_opening_date_not_entry_date(self):
        opening_date = datetime.date.today() - datetime.timedelta(days=200)
        create_opening_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("10"),
            opening_date=opening_date,
            created_by=self.user,
        )
        layer = StockCostLayer.objects.get(company=self.company, product=self.product, source_type="opening_stock")
        self.assertEqual(layer.received_date, opening_date)

    def test_sale_after_opening_consumes_opening_layer_first(self):
        opening_date = datetime.date.today() - datetime.timedelta(days=200)
        create_opening_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("10"),
            opening_date=opening_date,
            created_by=self.user,
        )
        # شراء لاحق بتاريخ أقرب من الافتتاح: يجب أن يبقى في الطبقة الثانية.
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("20"),
            source_type="test_purchase",
            source_id="P-1",
            movement_date=datetime.date.today() - datetime.timedelta(days=10),
        )
        cost = consume_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            source_type="test_sale",
            source_id="S-1",
        )
        self.assertEqual(cost, Decimal("100.00"))
        remaining = StockCostLayer.objects.filter(company=self.company, product=self.product, quantity__gt=0)
        self.assertEqual(remaining.count(), 1)
        self.assertEqual(remaining.first().unit_cost, Decimal("20"))
