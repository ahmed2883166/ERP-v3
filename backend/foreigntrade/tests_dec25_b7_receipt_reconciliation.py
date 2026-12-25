"""ب7 (بند ١٩): مطابقة تقرير المخزون مع حساب ١٢٠٠ بالقرش.

التقرير قال: «عكس بسيط يعمل… وبعد استهلاك طبقات يُرفض بحارس، وتقرير مخزون
يفرق قروشًا عن حساب 1200» — بلا مبلغ ولا رقم شحنة. المساران المشكوك فيهما
هما الاستلام الجزئي (نصيب `share` + فرق القيمة) وتكلفة الوصول المتأخرة
(بند ٧٣). الاختبار يثبت المطابقة بالقرش في المسارين، بأرقام تُنتج تكلفة
وحدة غير منتهية (قسمة على ٣) حتى لا تمرّ المطابقة بحظّ الأرقام المستديرة.
"""

from decimal import Decimal

from foreigntrade.models import ShipmentCost
from foreigntrade.services import post_value_delta, receive_shipment, reverse_shipment_receipt
from foreigntrade.tests import TradeBase, _balances, stock_value


class ReceiptReconciliationTests(TradeBase):
    def _assert_reconciled(self, expected):
        stock = stock_value(self.company, self.branch, self.product)
        gl = _balances(self.company, "1200")
        self.assertEqual(stock, expected, "قيمة المخزون")
        self.assertEqual(gl, expected, "رصيد 1200")
        self.assertEqual(gl - stock, Decimal("0.00"), "فرق التقرير عن الدفتر")

    def test_partial_receipt_with_non_terminating_unit_cost_reconciles(self):
        # ٣ × ١٠$ × ٥٠ = ١٬٥٠٠ + شحن ١ = ١٬٥٠١ ← ٥٠٠.٣٣٣٣ للوحدة.
        # استلام ٢ من ٣: نصيب المستلم ١٬٠٠٠.٦٧ والفرق يبقى خارج ١٢٠٠.
        shipment = self.make_shipment(quantity="3", unit_price="10", rate="50")
        self.add_cost(shipment, ShipmentCost.Kind.FREIGHT, "1")
        line = shipment.lines.get()

        receive_shipment(shipment.pk, company=self.company, actor=self.admin, quantities={str(line.pk): "2"})
        self._assert_reconciled(Decimal("1000.67"))

        # إكمال الاستلام: الشحنة كلها في المخزون بقيمتها الواقعة بالقرش.
        receive_shipment(shipment.pk, company=self.company, actor=self.admin)
        self._assert_reconciled(Decimal("1501.00"))

    def test_late_arrival_cost_after_receipt_reconciles(self):
        shipment = receive_shipment(
            self.make_shipment(quantity="3", unit_price="10", rate="50").pk,
            company=self.company,
            actor=self.admin,
        )
        self._assert_reconciled(Decimal("1500.00"))

        # تكلفة وصول متأخرة ١٬٠٠٠.٠١ على ٣ وحدات ← ٣٣٣.٣٣٦٧ للوحدة.
        ShipmentCost.objects.create(shipment=shipment, kind=ShipmentCost.Kind.FREIGHT, amount=Decimal("1000.01"))
        post_value_delta(shipment.pk, company=self.company, actor=self.admin, reason="فاتورة شحن متأخرة")
        self._assert_reconciled(Decimal("2500.01"))

    def test_late_cost_on_partial_receipt_posts_the_received_share_only(self):
        # ب42 فتح ترحيل فرق القيمة بعد استلام جزئي: الفرق يُحمَّل على ما دخل
        # المخزن وحده (١٠٠ على ١٠٠ وحدة ← ١ × ١ مستلمة)، والمطابقة قائمة.
        shipment = self.make_shipment(quantity="3", unit_price="10", rate="50")
        self.add_cost(shipment, ShipmentCost.Kind.CUSTOMS, "500")
        line = shipment.lines.get()
        receive_shipment(shipment.pk, company=self.company, actor=self.admin, quantities={str(line.pk): "1"})
        self._assert_reconciled(Decimal("666.67"))

        ShipmentCost.objects.create(shipment=shipment, kind=ShipmentCost.Kind.FREIGHT, amount=Decimal("100.01"))
        post_value_delta(shipment.pk, company=self.company, actor=self.admin, reason="شحن متأخر")
        # 100.01 على 3 وحدات ← 33.3367 للوحدة × 1 مستلمة؛ طبقة الوحدة
        # تتقرّب لأقرب قرش عند التعديل، والمهم أن الدفتر والمخزون متطابقان.
        self._assert_reconciled(Decimal("700.00"))

    def test_reversal_after_partial_receipt_reconciles(self):
        shipment = self.make_shipment(quantity="3", unit_price="10", rate="50")
        self.add_cost(shipment, ShipmentCost.Kind.FREIGHT, "1")
        line = shipment.lines.get()
        receive_shipment(shipment.pk, company=self.company, actor=self.admin, quantities={str(line.pk): "2"})
        self._assert_reconciled(Decimal("1000.67"))

        reverse_shipment_receipt(shipment.pk, company=self.company, actor=self.admin, reason="كمية خاطئة")
        self._assert_reconciled(Decimal("0.00"))
