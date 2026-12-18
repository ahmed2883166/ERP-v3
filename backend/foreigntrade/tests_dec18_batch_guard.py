"""بند وكيل C — استلام شحنة استيراد لصنف متتبع بالتشغيلة.

بند الشحنة لا يحمل رقم تشغيلة ولا تاريخ صلاحية، فالاستلام كان يزيد
المخزون العام والطبقات ويترك رصيد التشغيلات صفرًا: مخزون فعلي بلا
تتبع. الاستلام يُرفض قبل أي حركة، ولا يتغيّر شيء.
"""

from decimal import Decimal

from foreigntrade.models import Shipment, ShipmentLine
from foreigntrade.services import receive_shipment
from foreigntrade.tests import TradeBase
from retail.models import Product, ProductBatch, Stock, StockCostLayer


class ShipmentBatchGuardTests(TradeBase):
    def setUp(self):
        super().setUp()
        self.batch_product = Product.objects.create(
            company=self.company,
            name="صنف مستورد بتشغيلة",
            sku="IMP-BATCH-1",
            purchase_price=Decimal("500"),
            sale_price=Decimal("700"),
            tax_rate=Decimal("0"),
            tracking_mode=Product.TrackingMode.BATCH,
        )

    def _shipment_with(self, product):
        shipment = self.make_shipment()
        shipment.lines.all().delete()
        ShipmentLine.objects.create(
            shipment=shipment,
            product=product,
            quantity=Decimal("10"),
            unit_price=Decimal("10"),
        )
        return shipment

    def test_receipt_of_batch_tracked_product_is_rejected_before_any_movement(self):
        shipment = self._shipment_with(self.batch_product)

        with self.assertRaisesMessage(ValueError, "أصناف متتبعة بالتشغيلة"):
            receive_shipment(shipment.pk, company=self.company, actor=self.admin)

        shipment.refresh_from_db()
        self.assertIsNone(shipment.received_at)
        self.assertEqual(shipment.status, Shipment.Status.ARRIVED)
        self.assertFalse(Stock.objects.filter(company=self.company, product=self.batch_product).exists())
        self.assertFalse(StockCostLayer.objects.filter(company=self.company, product=self.batch_product).exists())
        self.assertFalse(ProductBatch.objects.filter(company=self.company, product=self.batch_product).exists())

    def test_receipt_of_untracked_product_still_posts(self):
        shipment = self._shipment_with(self.product)

        shipment = receive_shipment(shipment.pk, company=self.company, actor=self.admin)

        self.assertIsNotNone(shipment.received_at)
        stock = Stock.objects.get(company=self.company, product=self.product, branch=self.branch)
        self.assertEqual(stock.quantity, Decimal("10.000"))
