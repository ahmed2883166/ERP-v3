"""عكس استلام شحنة استيراد — مسار العكس اللي كان مذكورًا في الرسالة وغير موجود.

`cancel_shipment` يرفض الشحنة المستلمة ويقول «صحّح بالعكس»، ولا دالة عكس في
الموديول: الخطأ في شحنة مستلمة كان يُصحَّح بتسوية مخزون يدوية تترك قيد
الاستلام وذمة المورد الأجنبي قائمين.
"""

from decimal import Decimal

from foreigntrade.models import Shipment
from foreigntrade.services import receive_shipment, reverse_shipment_receipt
from foreigntrade.tests import TradeBase, _balances
from retail.costing import consume_stock
from retail.models import Stock, StockMovement


class ReverseShipmentReceiptTests(TradeBase):
    def _received_shipment(self):
        shipment = self.make_shipment()
        receive_shipment(shipment.pk, company=self.company, actor=self.admin)
        shipment.refresh_from_db()
        return shipment

    def _stock_quantity(self):
        stock = Stock.objects.filter(company=self.company, product=self.product, branch=self.branch).first()
        return stock.quantity if stock else Decimal("0")

    def test_receipt_is_reversed_and_the_shipment_goes_back_to_arrived(self):
        shipment = self._received_shipment()
        self.assertEqual(self._stock_quantity(), Decimal("100.000"))
        payable_before = _balances(self.company, "2000")
        self.assertNotEqual(payable_before, Decimal("0"))

        reverse_shipment_receipt(
            shipment.pk,
            company=self.company,
            actor=self.admin,
            reason="سعر الصرف على الشحنة خطأ — تُستلم من جديد",
        )

        shipment.refresh_from_db()
        self.assertEqual(shipment.status, Shipment.Status.ARRIVED)
        self.assertIsNone(shipment.received_at)
        self.assertIsNone(shipment.journal_entry_id)
        self.assertEqual(self._stock_quantity(), Decimal("0"))
        self.assertEqual(_balances(self.company, "2000"), Decimal("0.00"))
        self.assertTrue(
            StockMovement.objects.filter(
                company=self.company,
                source_type="foreigntrade_shipment_reversal",
                source_id=str(shipment.pk),
            ).exists()
        )

    def test_reversal_is_refused_when_goods_left_the_warehouse(self):
        shipment = self._received_shipment()
        consume_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("40"),
            kind=StockMovement.Kind.SALE,
            source_type="test_sale",
            source_id="sale-1",
            created_by=self.admin,
        )

        with self.assertRaises(ValueError):
            reverse_shipment_receipt(shipment.pk, company=self.company, actor=self.admin)

        shipment.refresh_from_db()
        self.assertIsNotNone(shipment.received_at)
        self.assertEqual(self._stock_quantity(), Decimal("60.000"))

    def test_reversal_is_refused_for_a_shipment_that_was_never_received(self):
        shipment = self.make_shipment()
        with self.assertRaisesMessage(ValueError, "لم تُستلم"):
            reverse_shipment_receipt(shipment.pk, company=self.company, actor=self.admin)
