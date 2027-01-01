"""استلام جزئي متتابع لبند سيريالي: السيريالات تتقدّم لا تتكرر (٣١ ديسمبر).

`receive_shipment` كان يقطع سيريالات البند من **أول** القائمة في كل استلام
جزئي (`numbers[:take]`). الاستلام الثاني كان يعيد نفس السيريالات الأولى،
فتُرفض (أو تُكرَّر) ويبقى باقي الشحنة بلا استلام — فجوة في التتبع.
"""

from decimal import Decimal

from foreigntrade.models import ShipmentLine
from foreigntrade.services import receive_shipment
from foreigntrade.tests import TradeBase
from retail.models import Product, ProductSerial


class SerialPartialReceiptTests(TradeBase):
    def setUp(self):
        super().setUp()
        self.serial_product = Product.objects.create(
            company=self.company,
            name="معدة مستوردة",
            sku="EQ-IMP",
            purchase_price=Decimal("500"),
            sale_price=Decimal("700"),
            tax_rate=Decimal("0"),
            tracking_mode=Product.TrackingMode.SERIAL,
        )
        self.shipment = self.make_shipment(quantity="1", unit_price="10", rate="50")
        self.shipment.lines.all().delete()
        self.line = ShipmentLine.objects.create(
            shipment=self.shipment,
            product=self.serial_product,
            quantity=Decimal("3"),
            unit_price=Decimal("10"),
            line_total_fc=Decimal("30"),
            serial_numbers=["SER-001", "SER-002", "SER-003"],
        )

    def _receive(self, quantity):
        return receive_shipment(
            self.shipment.pk,
            company=self.company,
            actor=self.admin,
            quantities={str(self.line.pk): quantity},
        )

    def _serials(self):
        return sorted(
            ProductSerial.objects.filter(company=self.company, product=self.serial_product).values_list(
                "serial_number", flat=True
            )
        )

    def test_two_partial_receipts_take_the_next_serials(self):
        self._receive("1")
        self.assertEqual(self._serials(), ["SER-001"])

        self._receive("1")
        self.assertEqual(self._serials(), ["SER-001", "SER-002"], "الاستلام الثاني يأخذ السيريال التالي لا الأول")

        self._receive("1")
        self.assertEqual(self._serials(), ["SER-001", "SER-002", "SER-003"], "لا تكرار ولا فجوة")

    def test_received_quantity_matches_created_serials_after_each_receipt(self):
        self._receive("2")
        self.line.refresh_from_db()
        self.assertEqual(self.line.received_quantity, Decimal("2.000"))
        self.assertEqual(len(self._serials()), 2)

        self._receive("1")
        self.line.refresh_from_db()
        self.assertEqual(self.line.received_quantity, Decimal("3.000"))
        self.assertEqual(len(self._serials()), 3)
