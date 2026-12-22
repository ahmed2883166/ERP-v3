"""بيانات التشغيلة على بند الشحنة: تُدخل مع البند وتُرفض ناقصة قبل الحفظ.

كانت إضافة صنف متتبّع بالتشغيلة إلى بند شحنة مرفوضة كليًا لأن البند لا يحمل
رقم تشغيلة ولا تاريخ صلاحية. الآن البند يحملها، والتحقق عند إضافة البند نفسه:
ناقص البيانات يُسمّى صنفه وناقصه، والصنف غير المتتبّع لا يقبل بيانات تشغيلة.
"""

import datetime
from decimal import Decimal

from foreigntrade.models import Shipment
from foreigntrade.serializers import ShipmentLineSerializer
from foreigntrade.tests import TradeBase
from retail.models import Product


class ShipmentLineTrackedProductHintTests(TradeBase):
    def setUp(self):
        super().setUp()
        self.batch_product = Product.objects.create(
            company=self.company,
            name="قطع غيار برقم تشغيلة",
            sku="IMP-TRACK-1",
            purchase_price=Decimal("500"),
            sale_price=Decimal("700"),
            tax_rate=Decimal("0"),
            tracking_mode=Product.TrackingMode.BATCH,
        )
        self.shipment = self.make_shipment(status=Shipment.Status.DRAFT)
        self.shipment.lines.all().delete()

    def _post_line(self, product, **extra):
        payload = {
            "shipment": self.shipment.pk,
            "product": product.pk,
            "quantity": "10",
            "unit_price": "10",
        }
        payload.update(extra)
        return self.client.post("/api/foreigntrade/shipment-lines/", payload, format="json")

    def test_batch_tracked_line_without_batch_number_is_refused_with_the_product_name(self):
        resp = self._post_line(self.batch_product)

        self.assertEqual(resp.status_code, 400, resp.content)
        message = " ".join(resp.data["batch_number"])
        self.assertIn("قطع غيار برقم تشغيلة", message)
        self.assertIn("أدخل رقم التشغيلة", message)
        self.assertFalse(self.shipment.lines.exists())

    def test_batch_tracked_line_without_expiry_is_refused(self):
        resp = self._post_line(self.batch_product, batch_number="B-1")

        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("تاريخ الصلاحية", " ".join(resp.data["expiry_date"]))
        self.assertFalse(self.shipment.lines.exists())

    def test_batch_tracked_line_with_full_data_is_accepted(self):
        resp = self._post_line(
            self.batch_product,
            batch_number="B-1",
            production_date="2026-01-01",
            expiry_date="2027-01-01",
        )

        self.assertEqual(resp.status_code, 201, resp.content)
        line = self.shipment.lines.get()
        self.assertEqual(line.batch_number, "B-1")
        self.assertEqual(line.expiry_date, datetime.date(2027, 1, 1))

    def test_expiry_before_production_is_refused(self):
        resp = self._post_line(
            self.batch_product,
            batch_number="B-1",
            production_date="2027-05-01",
            expiry_date="2027-01-01",
        )

        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("قبل تاريخ الإنتاج", " ".join(resp.data["expiry_date"]))

    def test_untracked_product_is_still_accepted(self):
        resp = self._post_line(self.product)

        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(self.shipment.lines.count(), 1)

    def test_untracked_product_with_batch_data_is_refused(self):
        resp = self._post_line(self.product, batch_number="B-1", expiry_date="2027-01-01")

        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("غير متتبّع بالتشغيلة", " ".join(resp.data["batch_number"]))
        self.assertFalse(self.shipment.lines.exists())

    def test_the_product_field_carries_the_hint_before_any_error(self):
        help_text = ShipmentLineSerializer().fields["product"].help_text
        self.assertIn("تُدخل رقم تشغيلتها وتاريخ صلاحيتها", help_text)
        self.assertIn("الأصناف العادية تترك حقول التشغيلة فارغة", help_text)
