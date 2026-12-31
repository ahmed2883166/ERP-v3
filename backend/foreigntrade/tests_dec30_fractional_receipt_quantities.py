"""كميات الاستلام بثلاث خانات: دون القرش تُستلم كما هي، لا تُقرَّب للقرش.

الكميات في الموديول ٣ خانات (`QTY`)، وكانت تُمرَّر على ``money`` (قرشان)
في أربعة مواضع: المتبقي، والكمية المطلوبة، وحفظ المستلَم، وحساب اكتمال
الاستلام. النتيجة: بند بـ٠٫٠٠٤ يُقرأ صفرًا فيُرفض «لا كمية متبقية»، وبند
بـ٠٫٠٠٦ على متبقٍ ٠٫٠٠٥ يمرّ لأن ٠٫٠١ ليس أكبر من ٠٫٠١ — استلام أكبر من
المتبقي.

الإصلاح: ``qty()`` بثلاث خانات لكل كمية، و``money`` للقيم وحدها.
"""

import datetime
from decimal import Decimal

from foreigntrade.models import Shipment, ShipmentLine
from foreigntrade.services import receive_shipment
from foreigntrade.tests import TradeBase, _balances, stock_value
from retail.models import Stock


class FractionalReceiptQuantityTests(TradeBase):
    def _shipment(self, quantity):
        shipment = Shipment.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            reference="شحنة كميات دون القرش",
            origin_country="الصين",
            arrival_port="الإسكندرية",
            bill_of_lading_no="BL-001",
            shipping_date=datetime.date(2026, 12, 1),
            arrival_date=datetime.date(2026, 12, 10),
            exchange_rate=Decimal("50"),
            status=Shipment.Status.ARRIVED,
        )
        ShipmentLine.objects.create(
            shipment=shipment,
            product=self.product,
            quantity=Decimal(quantity),
            unit_price=Decimal("10"),
        )
        return shipment

    def test_sub_cent_line_is_received_and_stored_exactly(self):
        # ٠٫٠٠٤ × ١٠ دولار × ٥٠ = ٢٫٠٠ جنيه.
        shipment = self._shipment("0.004")
        line = shipment.lines.get()

        shipment = receive_shipment(shipment.pk, company=self.company, actor=self.admin)

        shipment.refresh_from_db()
        line.refresh_from_db()
        self.assertIsNotNone(shipment.received_at, "البند المستلم بالكامل يُقفل الشحنة")
        self.assertEqual(line.received_quantity, Decimal("0.004"))
        self.assertEqual(
            Stock.objects.get(company=self.company, branch=self.branch, product=self.product).quantity,
            Decimal("0.004"),
        )
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("2.00"))
        self.assertEqual(_balances(self.company, "2000"), Decimal("-2.00"))

    def test_remaining_is_computed_in_thousandths(self):
        # متبقٍ ٠٫٠٠٥: استلام ٠٫٠٠٤ جزئي، ثم ٠٫٠٠١ يُكمل الشحنة.
        shipment = self._shipment("0.005")
        line = shipment.lines.get()

        shipment = receive_shipment(
            shipment.pk,
            company=self.company,
            actor=self.admin,
            quantities={str(line.pk): "0.004"},
        )
        shipment.refresh_from_db()
        line.refresh_from_db()
        self.assertIsNone(shipment.received_at, "الشحنة لا تُقفل باستلام جزئي")
        self.assertEqual(line.received_quantity, Decimal("0.004"))
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("2.00"))

        shipment = receive_shipment(shipment.pk, company=self.company, actor=self.admin)

        shipment.refresh_from_db()
        line.refresh_from_db()
        self.assertIsNotNone(shipment.received_at)
        self.assertEqual(line.received_quantity, Decimal("0.005"))
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("2.50"))
        self.assertEqual(_balances(self.company, "2000"), Decimal("-2.50"))

    def test_over_receipt_in_thousandths_is_refused(self):
        # ٠٫٠٠٦ على متبقٍ ٠٫٠٠٥: كان يمرّ لأن ٠٫٠١ ليس أكبر من ٠٫٠١.
        shipment = self._shipment("0.005")
        line = shipment.lines.get()

        with self.assertRaisesMessage(ValueError, "أكبر من المتبقي"):
            receive_shipment(
                shipment.pk,
                company=self.company,
                actor=self.admin,
                quantities={str(line.pk): "0.006"},
            )

        line.refresh_from_db()
        self.assertEqual(line.received_quantity, Decimal("0"))
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("0.00"))
