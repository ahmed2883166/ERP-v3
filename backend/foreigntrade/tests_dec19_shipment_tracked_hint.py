"""الصنف المتتبّع بالتشغيلة في بنود الشحنة: الرفض يظهر عند إضافة البند لا عند الاستلام.

بند الشحنة لا يحمل رقم تشغيلة ولا تاريخ صلاحية، فالاستلام كان يُرفض بعد أن
يبني المستخدم الشحنة كلها (والرسالة تظهر عند زر الاستلام). الرفض الآن على
حقل الصنف نفسه عند إضافة البند، ومعه تلميح دائم على الحقل.
"""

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

    def _post_line(self, product):
        return self.client.post(
            "/api/foreigntrade/shipment-lines/",
            {
                "shipment": self.shipment.pk,
                "product": product.pk,
                "quantity": "10",
                "unit_price": "10",
            },
            format="json",
        )

    def test_adding_a_batch_tracked_line_is_refused_with_the_reason(self):
        resp = self._post_line(self.batch_product)
        self.assertEqual(resp.status_code, 400, resp.content)
        message = " ".join(resp.data["product"])
        self.assertIn("قطع غيار برقم تشغيلة", message)
        self.assertIn("متتبّع بالتشغيلة", message)
        self.assertIn("إيصال استلام عادي", message)
        self.assertFalse(self.shipment.lines.exists())

    def test_untracked_product_is_still_accepted(self):
        resp = self._post_line(self.product)
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(self.shipment.lines.count(), 1)

    def test_the_product_field_carries_the_hint_before_any_error(self):
        help_text = ShipmentLineSerializer().fields["product"].help_text
        self.assertIn("الأصناف المتتبعة بالتشغيلة غير مدعومة", help_text)
        self.assertIn("إيصال استلام عادي", help_text)
