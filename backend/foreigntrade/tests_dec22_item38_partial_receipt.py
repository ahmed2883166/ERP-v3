"""بند ٣٨ (هيكلي) — استلام جزئي حقيقي ورفض صريح للكمية الأكبر من المتبقي.

قبل الإصلاح: طلب استلام 40 من 100 كان يرد 200 ويستلم 100 كاملة بلا تنبيه —
معامل الكمية يُتجاهل صامتًا.
"""

import datetime
from decimal import Decimal

from foreigntrade.services import receive_shipment
from foreigntrade.tests import TradeBase, _balances, stock_value


class PartialShipmentReceiptTests(TradeBase):
    def setUp(self):
        super().setUp()
        # 100 × 10 دولار × 50 = 50,000 جنيه.
        self.shipment = self.make_shipment(quantity="100", unit_price="10", rate="50")
        self.line = self.shipment.lines.get()

    def test_partial_receipt_books_only_the_received_share(self):
        shipment = receive_shipment(
            self.shipment.pk,
            company=self.company,
            actor=self.admin,
            quantities={str(self.line.pk): "40"},
        )
        shipment.refresh_from_db()
        self.line.refresh_from_db()

        self.assertIsNone(shipment.received_at, "الشحنة لا تُقفل باستلام جزئي")
        self.assertEqual(self.line.received_quantity, Decimal("40.000"))
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("20000.00"))
        # ذمة المورد بنصيب المستلَم فقط: 40 × 10 × 50.
        self.assertEqual(_balances(self.company, "2000"), Decimal("-20000.00"))

    def test_second_receipt_completes_the_shipment(self):
        receive_shipment(
            self.shipment.pk, company=self.company, actor=self.admin, quantities={str(self.line.pk): "40"}
        )
        shipment = receive_shipment(self.shipment.pk, company=self.company, actor=self.admin)
        shipment.refresh_from_db()
        self.line.refresh_from_db()

        self.assertIsNotNone(shipment.received_at)
        self.assertEqual(self.line.received_quantity, Decimal("100.000"))
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("50000.00"))
        self.assertEqual(_balances(self.company, "2000"), Decimal("-50000.00"))

    def test_quantity_above_the_remaining_is_refused(self):
        with self.assertRaisesMessage(ValueError, "أكبر من المتبقي"):
            receive_shipment(
                self.shipment.pk,
                company=self.company,
                actor=self.admin,
                quantities={str(self.line.pk): "120"},
            )
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("0.00"))

    def test_zero_quantity_is_refused(self):
        with self.assertRaisesMessage(ValueError, "أكبر من صفر"):
            receive_shipment(
                self.shipment.pk,
                company=self.company,
                actor=self.admin,
                quantities={str(self.line.pk): "0"},
            )

    def test_full_receipt_without_quantities_is_unchanged(self):
        shipment = receive_shipment(self.shipment.pk, company=self.company, actor=self.admin)
        shipment.refresh_from_db()
        self.assertIsNotNone(shipment.received_at)
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("50000.00"))
        self.assertEqual(_balances(self.company, "2000"), Decimal("-50000.00"))

    def test_partial_receipt_can_be_reversed(self):
        from foreigntrade.services import reverse_shipment_receipt

        receive_shipment(
            self.shipment.pk, company=self.company, actor=self.admin, quantities={str(self.line.pk): "40"}
        )
        shipment = reverse_shipment_receipt(
            self.shipment.pk, company=self.company, actor=self.admin, reason="كمية خاطئة"
        )
        shipment.refresh_from_db()
        self.line.refresh_from_db()
        self.assertIsNone(shipment.received_at)
        self.assertEqual(shipment.status, shipment.Status.ARRIVED)
        self.assertEqual(self.line.received_quantity, Decimal("0.000"))
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("0.00"))
        self.assertEqual(_balances(self.company, "2000"), Decimal("0.00"))

    def test_multi_receipt_shipment_reversal_reverses_every_receipt(self):
        from foreigntrade.services import reverse_shipment_receipt

        receive_shipment(
            self.shipment.pk, company=self.company, actor=self.admin, quantities={str(self.line.pk): "40"}
        )
        receive_shipment(self.shipment.pk, company=self.company, actor=self.admin)
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("50000.00"))

        shipment = reverse_shipment_receipt(
            self.shipment.pk, company=self.company, actor=self.admin, reason="إلغاء الشحنة"
        )
        shipment.refresh_from_db()
        self.assertIsNone(shipment.received_at)
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("0.00"))
        self.assertEqual(_balances(self.company, "2000"), Decimal("0.00"))
        self.assertEqual(shipment.receipt_entry_ids, [])
