"""بند ٣٩ (هيكلي) — تكلفة وصول متأخرة بعد الاستلام وترحيل فرق القيمة من الـAPI.

قبل الإصلاح: أي بند تكلفة على شحنة مستلمة كان مرفوضًا، فلا يتولد فرق أصلًا
ويبقى `post-value-delta` غير قابل للوصول عمليًا.
"""

import datetime
from decimal import Decimal

from foreigntrade.models import ShipmentCost
from foreigntrade.services import post_value_delta, receive_shipment
from foreigntrade.tests import TradeBase, _balances, stock_value


class LateCostAfterReceiptTests(TradeBase):
    def setUp(self):
        super().setUp()
        self.shipment = receive_shipment(
            self.make_shipment(quantity="10", unit_price="10", rate="50").pk,
            company=self.company,
            actor=self.admin,
        )

    def test_cost_can_be_added_after_receipt_and_delta_is_posted(self):
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("5000.00"))

        ShipmentCost.objects.create(shipment=self.shipment, kind=ShipmentCost.Kind.FREIGHT, amount=Decimal("500"))
        post_value_delta(self.shipment.pk, company=self.company, actor=self.admin, reason="فاتورة شحن متأخرة")

        # التكلفة المتأخرة دخلت المخزون (البند كله ما زال في المخزن).
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("5500.00"))
        # والمقابل التزام على 2120 — لا مصروف يمرّ على قائمة الدخل.
        self.assertEqual(_balances(self.company, "2120"), Decimal("-500.00"))
        self.shipment.refresh_from_db()
        self.assertIsNotNone(self.shipment.journal_entry_id)

    def test_editing_an_existing_cost_after_receipt_is_still_refused(self):
        cost = ShipmentCost.objects.create(
            shipment=self.shipment, kind=ShipmentCost.Kind.FREIGHT, amount=Decimal("100")
        )
        from foreigntrade.serializers import ShipmentCostSerializer

        serializer = ShipmentCostSerializer(instance=cost, data={"amount": "200"}, partial=True)
        self.assertFalse(serializer.is_valid())
        self.assertIn("لا تُعدّل", str(serializer.errors))

    def test_cost_decrease_after_receipt_reduces_stock_value(self):
        cost = ShipmentCost.objects.create(
            shipment=self.shipment, kind=ShipmentCost.Kind.FREIGHT, amount=Decimal("500")
        )
        post_value_delta(self.shipment.pk, company=self.company, actor=self.admin, reason="شحن")
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("5500.00"))

        cost.amount = Decimal("300")
        cost.save(update_fields=["amount"])
        post_value_delta(self.shipment.pk, company=self.company, actor=self.admin, reason="تصحيح شحن")

        # النقصان ينزل بالمخزون أيضًا، لا القيد وحده.
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("5300.00"))
        self.assertEqual(_balances(self.company, "2120"), Decimal("-300.00"))
        self.assertEqual(_balances(self.company, "1200"), Decimal("5300.00"))
