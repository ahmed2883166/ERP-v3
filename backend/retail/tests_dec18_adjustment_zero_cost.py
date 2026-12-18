"""بند L-037 — فائض صنف بسعر شراء صفر ينشئ رصيدًا بلا قيد وتكلفة صفر.

الزيادة كانت تُستلم بتكلفة صفر حين لا طبقات ولا سعر شراء: يُنشأ رصيد
وطبقة بصفر بلا قيد 1200/4200، ويُباع لاحقًا بتكلفة صفر وربح وهمي.
الآن يُرفض الترحيل إلا بسعر تكلفة صريح على البند.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from retail.models import Product, Stock, StockAdjustment, StockAdjustmentLine, StockCostLayer
from retail.services import post_stock_adjustment
from retail.tests import make_company


class AdjustmentZeroCostGainTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.product = Product.objects.create(
            company=self.company,
            name="صنف بلا تكلفة",
            sku="ZERO-COST-1",
            purchase_price=Decimal("0"),
            sale_price=Decimal("20"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )

    def _adjustment(self, unit_cost=Decimal("0")):
        adjustment = StockAdjustment.objects.create(
            company=self.company,
            branch=self.branch,
            kind=StockAdjustment.Kind.ADJUSTMENT,
            number="ADJ-ZC-1",
            adjustment_date=datetime.date.today(),
            created_by=self.user,
        )
        StockAdjustmentLine.objects.create(
            adjustment=adjustment,
            product=self.product,
            system_quantity=Decimal("0"),
            counted_quantity=Decimal("5"),
            unit_cost=unit_cost,
        )
        return adjustment

    def test_surplus_without_known_cost_is_rejected(self):
        adjustment = self._adjustment()
        with self.assertRaisesMessage(ValueError, "بلا تكلفة معروفة"):
            post_stock_adjustment(adjustment, created_by=self.user)
        self.assertFalse(Stock.objects.filter(company=self.company, product=self.product, quantity__gt=0).exists())
        self.assertFalse(StockCostLayer.objects.filter(company=self.company, product=self.product).exists())

    def test_surplus_with_explicit_line_cost_is_accepted(self):
        adjustment = self._adjustment(unit_cost=Decimal("7"))
        post_stock_adjustment(adjustment, created_by=self.user)
        layer = StockCostLayer.objects.get(company=self.company, product=self.product)
        self.assertEqual(layer.unit_cost, Decimal("7"))
        self.assertEqual(layer.quantity, Decimal("5"))
