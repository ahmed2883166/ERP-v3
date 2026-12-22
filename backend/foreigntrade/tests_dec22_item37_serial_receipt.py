"""بند ٣٧ (هيكلي) — شحنة صنف متتبّع بالسيريال تُستلم وتُربط سيريالاتها.

قبل الإصلاح: أي شحنة فيها صنف متتبّع بالسيريال كانت تُرفض عند الاستلام
رفضًا مطلقًا («استلمها بإذن استلام يحمل السيريالات») — أي لا تُستلم أبدًا.
"""

import datetime
from decimal import Decimal

from foreigntrade.models import ShipmentLine
from foreigntrade.services import receive_shipment
from foreigntrade.tests import TradeBase
from retail.models import Product, ProductSerial, StockCostLayer


class SerialTrackedShipmentReceiptTests(TradeBase):
    def setUp(self):
        super().setUp()
        self.serial_product = Product.objects.create(
            company=self.company,
            name="سيارة مستوردة",
            sku="CAR-IMP",
            purchase_price=Decimal("500"),
            sale_price=Decimal("700"),
            tax_rate=Decimal("0"),
            tracking_mode=Product.TrackingMode.SERIAL,
        )
        self.shipment = self.make_shipment(quantity="1", unit_price="10", rate="50")
        # بند السيريال بدل بند الصنف العادي.
        self.shipment.lines.all().delete()
        self.line = ShipmentLine.objects.create(
            shipment=self.shipment,
            product=self.serial_product,
            quantity=Decimal("2"),
            unit_price=Decimal("10"),
            line_total_fc=Decimal("20"),
            serial_numbers=["VIN-001", "VIN-002"],
        )

    def test_shipment_with_serials_is_received_and_serials_are_created(self):
        shipment = receive_shipment(self.shipment.pk, company=self.company, actor=self.admin)
        self.assertIsNotNone(shipment.received_at)
        serials = ProductSerial.objects.filter(company=self.company, product=self.serial_product)
        self.assertEqual(sorted(serials.values_list("serial_number", flat=True)), ["VIN-001", "VIN-002"])
        self.assertTrue(all(row.status == ProductSerial.Status.AVAILABLE for row in serials))
        # طبقة لكل سيريال موسومة بسيريالها — تكلفة بعينها عند البيع.
        bound = StockCostLayer.objects.filter(
            company=self.company, product=self.serial_product, serial__isnull=False
        )
        self.assertEqual(bound.count(), 2)

    def test_missing_serials_are_refused_with_a_clear_message(self):
        self.line.serial_numbers = []
        self.line.save(update_fields=["serial_numbers"])
        with self.assertRaisesMessage(ValueError, "بلا أرقام سيريال"):
            receive_shipment(self.shipment.pk, company=self.company, actor=self.admin)

    def test_serial_count_must_match_quantity(self):
        self.line.serial_numbers = ["VIN-001"]
        self.line.save(update_fields=["serial_numbers"])
        with self.assertRaisesMessage(ValueError, "لا يساوي الكمية"):
            receive_shipment(self.shipment.pk, company=self.company, actor=self.admin)

    def test_duplicate_serials_are_refused(self):
        self.line.serial_numbers = ["VIN-001", "VIN-001"]
        self.line.save(update_fields=["serial_numbers"])
        with self.assertRaisesMessage(ValueError, "سيريال مكرر"):
            receive_shipment(self.shipment.pk, company=self.company, actor=self.admin)
