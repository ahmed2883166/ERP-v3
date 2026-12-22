"""حارس بيانات التشغيلة عند استلام شحنة استيراد.

الاستلام لم يكن يستلم الصنف المتتبّع بالتشغيلة أصلًا (كان يرفض الشحنة كلها).
الآن البند يحمل رقم تشغيلته وتاريخ صلاحيتها، والحارس يرفض البند الناقص قبل
أي حركة مخزون برسالة تسمّي الصنف والناقص — لا يرفض الشحنة لوجود صنف متتبّع.
"""

import datetime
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
        self.serial_product = Product.objects.create(
            company=self.company,
            name="صنف مستورد بسيريال",
            sku="IMP-SERIAL-1",
            purchase_price=Decimal("500"),
            sale_price=Decimal("700"),
            tax_rate=Decimal("0"),
            tracking_mode=Product.TrackingMode.SERIAL,
        )

    def _shipment_with(self, product, **line_fields):
        shipment = self.make_shipment()
        shipment.lines.all().delete()
        ShipmentLine.objects.create(
            shipment=shipment,
            product=product,
            quantity=Decimal("10"),
            unit_price=Decimal("10"),
            **line_fields,
        )
        return shipment

    def test_receipt_of_tracked_line_without_batch_data_is_rejected_before_any_movement(self):
        shipment = self._shipment_with(self.batch_product)

        with self.assertRaisesMessage(ValueError, "صنف مستورد بتشغيلة"):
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

    def test_serial_tracked_line_is_refused_with_the_reason(self):
        # بند الشحنة لا يحمل أرقام سيريال: استلامه كان يزيد مخزونًا بلا سجل
        # تتبع ولا طريقة لبيعه. الرفض الصريح أصدق من رصيد بلا تتبّع.
        shipment = self._shipment_with(self.serial_product)

        # الرسالة اتوسّعت في بند ٣٧ (سيريالات إلزامية لكل بند متتبَّع): بقت تسمّي
        # البند وتقول إن أرقام السيريال ناقصة أو غير مطابقة — نفس الرفض بلفظ أدق.
        with self.assertRaisesMessage(ValueError, "بيانات سيريال ناقصة أو غير مطابقة في الشحنة"):
            receive_shipment(shipment.pk, company=self.company, actor=self.admin)

        self.assertFalse(Stock.objects.filter(company=self.company, product=self.serial_product).exists())

    def test_full_batch_data_passes_the_guard(self):
        shipment = self._shipment_with(
            self.batch_product,
            batch_number="B-77",
            production_date=datetime.date(2026, 3, 1),
            expiry_date=datetime.date(2027, 3, 1),
        )

        shipment = receive_shipment(shipment.pk, company=self.company, actor=self.admin)

        self.assertIsNotNone(shipment.received_at)
        self.assertEqual(
            ProductBatch.objects.get(product=self.batch_product, batch_number="B-77").quantity,
            Decimal("10.000"),
        )
