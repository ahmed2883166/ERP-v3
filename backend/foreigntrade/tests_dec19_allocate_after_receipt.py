"""M-043 — تعديل القيمة بعد الاستلام كان يعيد كتابة التكلفة الواقعة بلا قيد.

الشحنة تُستلم بقيد واحد: المخزون بالتكلفة الواقعة (1200) مقابل ذمم
المورّد والمصروفات المستحقة. بعد الاستلام كان `allocate` (وتغيير
`allocation_method`) يعيد توزيع التكاليف ويكتب `landed_unit_cost` و
`landed_total` على البنود من جديد **بلا أي قيد يومية**، فيصير رقم
الشحنة ٥٢٬٠٠٠ ودفتر المخزون ٥١٬٥٠٠ وحساب 1200 ٥١٬٥٠٠.

هذه الاختبارات تفشل على الكود القديم: الأول لأن إعادة التوزيع تمرّ
بصمت، والثاني والثالث لأن الـAPI يقبل التعديل بعد الاستلام.
"""

from decimal import Decimal

from accounting.models import JournalEntry
from retail.costing import stock_value

from .models import Shipment, ShipmentCost
from .services import allocate_costs, receive_shipment
from .tests import TradeBase, _balances


class AllocateAfterReceiptTests(TradeBase):
    def _received(self):
        shipment = self.make_shipment()
        self.add_cost(shipment, ShipmentCost.Kind.FREIGHT, "1000")
        self.add_cost(shipment, ShipmentCost.Kind.CUSTOMS, "500")
        return receive_shipment(shipment.pk, company=self.company, actor=self.admin)

    def test_allocate_after_receipt_is_refused_and_values_stay_put(self):
        shipment = self._received()
        line = shipment.lines.get()
        # ١٠٠ × ١٠ دولار × ٥٠ = ٥٠٬٠٠٠ + ١٬٥٠٠ تكاليف ← ٥١٥ للوحدة، مخزون ٥١٬٥٠٠.
        self.assertEqual(line.landed_unit_cost, Decimal("515.0000"))
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("51500.00"))
        self.assertEqual(_balances(self.company, "1200"), Decimal("51500.00"))
        entries_before = JournalEntry.objects.filter(company=self.company).count()

        # بند تكلفة أُضيف على مستوى الموديل بعد الاستلام (يتجاوز السيريالايزر)
        # ثم إعادة توزيع — المسار الذي كان يغيّر القيمة بلا قيد.
        ShipmentCost.objects.create(shipment=shipment, kind=ShipmentCost.Kind.PORT, amount=Decimal("500"))
        shipment.allocation_method = Shipment.AllocationMethod.QUANTITY
        shipment.save(update_fields=["allocation_method"])

        with self.assertRaisesMessage(ValueError, "لا إعادة توزيع"):
            allocate_costs(shipment)

        line.refresh_from_db()
        self.assertEqual(line.landed_unit_cost, Decimal("515.0000"))
        self.assertEqual(line.landed_total, Decimal("51500.00"))
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("51500.00"))
        self.assertEqual(_balances(self.company, "1200"), Decimal("51500.00"))
        self.assertEqual(JournalEntry.objects.filter(company=self.company).count(), entries_before)

    def test_allocation_method_change_after_receipt_is_refused_by_api(self):
        shipment = self._received()
        response = self.client.patch(
            f"/api/foreigntrade/shipments/{shipment.pk}/",
            {"allocation_method": Shipment.AllocationMethod.QUANTITY},
            format="json",
        )
        self.assertEqual(response.status_code, 400, response.content)
        shipment.refresh_from_db()
        self.assertEqual(shipment.allocation_method, Shipment.AllocationMethod.VALUE)

    def test_allocate_action_after_receipt_is_refused_by_api(self):
        shipment = self._received()
        response = self.client.post(f"/api/foreigntrade/shipments/{shipment.pk}/allocate/", {}, format="json")
        self.assertEqual(response.status_code, 400, response.content)
        line = shipment.lines.get()
        self.assertEqual(line.landed_unit_cost, Decimal("515.0000"))

    def test_allocate_before_receipt_still_works(self):
        """المسار المشروع لم يُغلق: التوزيع على شحنة مسودة يعمل كالسابق."""
        shipment = self.make_shipment(quantity="10", unit_price="10", rate="10", status=Shipment.Status.DRAFT)
        self.add_cost(shipment, ShipmentCost.Kind.FREIGHT, "400")

        response = self.client.post(f"/api/foreigntrade/shipments/{shipment.pk}/allocate/", {}, format="json")

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(Decimal(response.json()["landed_total"]), Decimal("1400.00"))
        line = shipment.lines.get()
        self.assertEqual(line.landed_unit_cost, Decimal("140.0000"))
        self.assertIsNone(shipment.received_at)
