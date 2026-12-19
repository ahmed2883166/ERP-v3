"""بند L-037 — فائض صنف بسعر شراء صفر ينشئ رصيدًا بلا قيد وتكلفة صفر.

الزيادة كانت تُستلم بتكلفة صفر حين لا طبقات ولا سعر شراء: يُنشأ رصيد
وطبقة بصفر بلا قيد 1200/4200، ويُباع لاحقًا بتكلفة صفر وربح وهمي.
الآن يُرفض الترحيل إلا بسعر تكلفة صريح على البند.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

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

    def test_explicit_cost_from_api_is_saved_and_used(self):
        client = APIClient()
        client.force_authenticate(user=self.user)
        response = client.post(
            "/api/retail/adjustments/",
            {
                "branch": self.branch.pk,
                "kind": "ADJUSTMENT",
                # adjustment_date مطلوب في الـAPI (بقى إلزاميًا في دفعة الضوابط)،
                # والاختبار ده بيفحص التكلفة الصريحة مش التاريخ.
                "adjustment_date": str(datetime.date.today()),
                "lines": [
                    {"product": self.product.pk, "counted_quantity": "5", "unit_cost": "7.1250"},
                ],
            },
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.content)
        adjustment = StockAdjustment.objects.get(pk=response.data["id"])
        self.assertEqual(adjustment.lines.get().unit_cost, Decimal("7.1250"))
        post_stock_adjustment(adjustment, created_by=self.user)
        # المحرك بيفصل الوحدة الأخيرة في طبقة تانية عمدًا ليطابق مدين 1200
        # بالقرش (٤×7.1250 + ١×7.1300 = 35.63)، فالثابت الصح مجموع الطبقات
        # مش طبقة واحدة. لو استلام واحد عمل طبقتين بكمية ٥ لكل واحدة، ده اللي
        # هيوقّع التست — وهو العيب الحقيقي اللي بنحرسه.
        layers = list(StockCostLayer.objects.filter(company=self.company, product=self.product))
        self.assertEqual(sum((layer.quantity for layer in layers), Decimal("0")), Decimal("5"))
        self.assertEqual(
            sum((layer.quantity * layer.unit_cost for layer in layers), Decimal("0")).quantize(Decimal("0.01")),
            Decimal("35.63"),
        )
        self.assertIn(Decimal("7.1250"), [layer.unit_cost for layer in layers])

    def test_negative_explicit_cost_is_rejected_on_create(self):
        client = APIClient()
        client.force_authenticate(user=self.user)
        response = client.post(
            "/api/retail/adjustments/",
            {
                "branch": self.branch.pk,
                "lines": [{"product": self.product.pk, "counted_quantity": "5", "unit_cost": "-1"}],
            },
            format="json",
        )
        self.assertEqual(response.status_code, 400, response.content)
        self.assertFalse(StockAdjustment.objects.filter(company=self.company).exists())
