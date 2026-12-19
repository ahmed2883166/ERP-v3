"""الشحنة لا تُعدَّل بعد ما تصدر بوليصتها (مراجعة ١٩ ديسمبر).

البوليصة تنسخ من الشحنة: الشركة المشحون لها، من/إلى، السعر، الحمولة.
تعديل الشحنة بعدها يترك مستندين لواقعة واحدة برقمين مختلفين.
"""

from decimal import Decimal

from .models import City, Shipment, Waybill
from .tests import LogisticsBase


class ShipmentLockAfterWaybillTests(LogisticsBase):
    def setUp(self):
        super().setUp()
        self.city_a = City.objects.create(company=self.company, name="القاهرة")
        self.city_b = City.objects.create(company=self.company, name="الإسكندرية")
        self.shipment = Shipment.objects.create(
            company=self.company,
            customer=self.shipper,
            from_city=self.city_a,
            to_city=self.city_b,
            origin="القاهرة",
            destination="الإسكندرية",
            product_name="بضاعة",
            price=Decimal("10000"),
            weight=Decimal("100"),
        )
        self.waybill = Waybill.objects.create(
            company=self.company,
            branch=self.branch,
            shipment=self.shipment,
            shipper=self.shipper,
            owner=self.owner,
            origin="القاهرة",
            destination="الإسكندرية",
            client_price=Decimal("10000"),
            owner_price=Decimal("8000"),
            status=Waybill.Status.DRAFT,
        )

    def test_shipment_price_cannot_change_after_waybill(self):
        response = self.client.patch(
            f"/api/logistics/shipments/{self.shipment.pk}/",
            {"price": "12000"},
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.shipment.refresh_from_db()
        self.assertEqual(self.shipment.price, Decimal("10000.00"))

    def test_shipment_status_still_editable(self):
        response = self.client.patch(
            f"/api/logistics/shipments/{self.shipment.pk}/",
            {"status": "IN_TRANSIT"},
            format="json",
        )

        self.assertEqual(response.status_code, 200, response.content)
