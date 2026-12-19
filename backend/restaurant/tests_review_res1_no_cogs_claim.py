"""RES-1 (مراجعة ١٩/١٢) — المطعم لا يرحّل تكلفة بضاعة ولا يمسّ المخزون.

الادعاء: الشاشة/الوصف يقول «تكلفة بضاعة في الدفاتر» بينما الموديول لا يخصم
مخزونًا ولا يرحّل 5000/1200: الصنف سعر بيع بلا وصفة (BOM) وبلا ربط بمخزون،
والمخزون لا يتحرك من طلبات المطعم إطلاقًا.

القرار: بلا BOM وخصم مخزون في هذه الدفعة، فيُزال ادعاء COGS من الوصف في
`restaurant/module_meta.py` و`modules/registry.py` ومن تعليقات التستات،
ويُثبَّت السلوك الفعلي بتست: طلب مدفوع يرحّل بيعًا وضريبة وخزينة فقط.
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from modules.registry import ACTIVITIES
from restaurant.models import RestaurantOrder, RestaurantOrderLine
from restaurant.module_meta import MODULE_META
from restaurant.tests import make_company
from retail.models import StockMovement


class NoCogsClaimTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()

    def test_description_does_not_claim_cogs(self):
        meta_description = MODULE_META["description_ar"]
        activity_description = next(a for a in ACTIVITIES if a["code"] == "restaurant")["description_ar"]
        # لا ادعاء تكلفة بضاعة، والوصف يقول حدّه صراحةً.
        self.assertNotIn("وتكلفة بضاعة", meta_description)
        self.assertIn("بلا تكلفة بضاعة", meta_description)
        # نسختان للوصف (module_meta وregistry) — لا تفترقان.
        self.assertEqual(meta_description, activity_description)

    def test_paid_order_posts_sale_vat_treasury_and_no_cogs(self):
        client = APIClient()
        client.force_authenticate(user=self.user)
        order = RestaurantOrder.objects.create(
            company=self.company,
            branch=self.branch,
            table_number="9",
            status=RestaurantOrder.Status.SERVED,
            total_amount=Decimal("115.00"),
            subtotal=Decimal("100.00"),
            tax_total=Decimal("15.00"),
        )
        RestaurantOrderLine.objects.create(
            order=order,
            description="طبق تجريبي",
            quantity=Decimal("1"),
            unit_price=Decimal("100.00"),
            tax_rate=Decimal("15.00"),
        )
        stock_before = StockMovement.objects.count()

        resp = client.patch(
            f"/api/restaurant/orders/{order.pk}/",
            {"status": RestaurantOrder.Status.PAID},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)

        order.refresh_from_db()
        entry = order.treasury_transaction.journal_entry
        codes = {line.account.code for line in entry.lines.all()}
        # البيع والضريبة والخزينة فقط — بلا تكلفة بضاعة ولا مخزون.
        self.assertIn("4000", codes)
        self.assertIn("2100", codes)
        self.assertNotIn("5000", codes)
        self.assertNotIn("1200", codes)
        self.assertEqual(StockMovement.objects.count(), stock_before)
