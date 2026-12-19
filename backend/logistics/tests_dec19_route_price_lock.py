"""سعر الخط المستخدم في بوالص لا يُعدَّل بأثر رجعي (مراجعة ١٩ ديسمبر).

البوليصة تحمل مفتاح سعر الخط الذي سُعّرت به؛ تعديل سعر الصف بعدها يجعل
«سعر الخط» في البوليصة رقمًا آخر غير الذي سُعّرت به.
"""

from decimal import Decimal

from .models import RoutePrice, Waybill
from .tests import LogisticsBase


class RoutePriceLockTests(LogisticsBase):
    def setUp(self):
        super().setUp()
        self.price_row = RoutePrice.objects.create(
            company=self.company,
            branch=self.branch,
            shipper=self.shipper,
            origin="القاهرة",
            destination="الإسكندرية",
            price=Decimal("10000"),
            effective_from="2026-01-01",
        )
        self.waybill = Waybill.objects.create(
            company=self.company,
            branch=self.branch,
            shipper=self.shipper,
            owner=self.owner,
            origin="القاهرة",
            destination="الإسكندرية",
            route_price=self.price_row,
            client_price=Decimal("10000"),
            owner_price=Decimal("8000"),
            status=Waybill.Status.DELIVERED,
        )

    def test_price_cannot_change_after_being_used(self):
        response = self.client.patch(
            f"/api/logistics/route-prices/{self.price_row.pk}/",
            {"price": "12000"},
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.price_row.refresh_from_db()
        self.assertEqual(self.price_row.price, Decimal("10000.00"))

    def test_ending_validity_is_still_allowed(self):
        response = self.client.patch(
            f"/api/logistics/route-prices/{self.price_row.pk}/",
            {"effective_to": "2026-06-30", "is_active": False},
            format="json",
        )

        self.assertEqual(response.status_code, 200, response.content)
        self.price_row.refresh_from_db()
        self.assertFalse(self.price_row.is_active)
