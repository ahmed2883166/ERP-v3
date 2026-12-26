"""البندان العاليان ١ و٢ من «التقرير الواحد للمراجعة العميقة» — ٢٦ ديسمبر ٢٠٢٦.

١. مقدمة مورد أجنبي أكبر من قيمة الشحنة: كانت تُتخطى كلها (خطأ «أكبر من
   المتبقي» يُلتقط فيُستبعد الدفعة بكاملها)، فيبقى متبقي الشحنة كاملًا ويُقبل
   سداد ثانٍ — مدفوع 90,000 مقابل بضاعة 40,000.
٢. مقدمة تغطي حصة استلام جزئي: لا تُطبَّق تلقائيًا لأن الاستلام الجزئي لا
   يختم `received_at`، فيُقبل سداد ثانٍ على الحصة المستلمة (32,000 مقابل 16,000).

الأرقام من التقرير نفسه: شحنة 100 × 10$ × 40 = 40,000 جنيه (1,000$).
"""

import datetime
from decimal import Decimal

from foreigntrade.models import ShipmentSupplierPayment
from foreigntrade.services import receive_shipment, settle_foreign_supplier, shipment_supplier_balance
from foreigntrade.tests import TradeBase, _balances
from purchasing.services import create_supplier_payment


class _AdvanceBase(TradeBase):
    def setUp(self):
        super().setUp()
        self.today = datetime.date(2026, 12, 20)

    def _advance(self, amount):
        return create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.treasury,
            payment_date=self.today,
            amount=Decimal(amount),
            user=self.admin,
            confirm_negative_treasury=True,
        )

    def _settle(self, shipment, amount_fc):
        return settle_foreign_supplier(
            shipment.pk,
            company=self.company,
            amount_fc=Decimal(amount_fc),
            rate=Decimal("40"),
            payment_date=self.today,
            treasury_account=self.treasury,
            actor=self.admin,
        )


class AdvanceBiggerThanShipmentTests(_AdvanceBase):
    """بند ١ — مقدمة 50,000 على شحنة 40,000: تطبيق جزئي والفائض يبقى مقدمة."""

    def test_advance_applies_up_to_the_shipment_value_only(self):
        self._advance("50000")
        shipment = receive_shipment(
            self.make_shipment(quantity="100", unit_price="10", rate="40").pk,
            company=self.company,
            actor=self.admin,
        )

        self.assertEqual(shipment_supplier_balance(shipment)["remaining_fc"], Decimal("0.00"))
        applied = ShipmentSupplierPayment.objects.get(shipment=shipment)
        self.assertEqual(applied.amount_fc, Decimal("1000.00"))
        self.assertEqual(applied.amount_base, Decimal("40000.00"))
        # الفائض 10,000 يبقى مقدمة على حساب المورّد (2000 مدينًا).
        self.assertEqual(_balances(self.company, "2000"), Decimal("10000.00"))

    def test_second_settlement_after_the_partial_application_is_refused(self):
        self._advance("50000")
        shipment = receive_shipment(
            self.make_shipment(quantity="100", unit_price="10", rate="40").pk,
            company=self.company,
            actor=self.admin,
        )

        with self.assertRaisesMessage(ValueError, "أكبر من المتبقي"):
            self._settle(shipment, "1000")

    def test_the_leftover_advance_covers_a_later_shipment(self):
        self._advance("50000")
        receive_shipment(
            self.make_shipment(quantity="100", unit_price="10", rate="40").pk,
            company=self.company,
            actor=self.admin,
        )
        # شحنة تالية 25 × 10$ × 40 = 10,000 جنيه = 250$ — يغطيها الفائض.
        second = receive_shipment(
            self.make_shipment(quantity="25", unit_price="10", rate="40").pk,
            company=self.company,
            actor=self.admin,
        )

        self.assertEqual(shipment_supplier_balance(second)["remaining_fc"], Decimal("0.00"))
        self.assertEqual(_balances(self.company, "2000"), Decimal("0.00"))


class AdvanceOnPartialReceiptTests(_AdvanceBase):
    """بند ٢ — مقدمة 16,000 تغطي حصة 40/100: تُطبَّق عند الاستلام الجزئي."""

    def _partial(self, shipment):
        line = shipment.lines.get()
        return receive_shipment(
            shipment.pk,
            company=self.company,
            actor=self.admin,
            quantities={str(line.pk): "40"},
        )

    def test_advance_of_the_received_share_is_applied_on_partial_receipt(self):
        self._advance("16000")
        shipment = self._partial(self.make_shipment(quantity="100", unit_price="10", rate="40"))

        self.assertIsNone(shipment.received_at)
        self.assertEqual(shipment_supplier_balance(shipment)["remaining_fc"], Decimal("0.00"))
        applied = ShipmentSupplierPayment.objects.get(shipment=shipment)
        self.assertEqual(applied.amount_fc, Decimal("400.00"))
        self.assertEqual(applied.amount_base, Decimal("16000.00"))
        self.assertEqual(_balances(self.company, "2000"), Decimal("0.00"))

    def test_second_settlement_on_the_received_share_is_refused(self):
        self._advance("16000")
        shipment = self._partial(self.make_shipment(quantity="100", unit_price="10", rate="40"))

        with self.assertRaisesMessage(ValueError, "أكبر من المتبقي"):
            self._settle(shipment, "400")

    def test_full_receipt_afterwards_keeps_only_the_unreceived_share_due(self):
        self._advance("16000")
        shipment = self._partial(self.make_shipment(quantity="100", unit_price="10", rate="40"))
        shipment = receive_shipment(shipment.pk, company=self.company, actor=self.admin)

        # المتبقي 60% من 1,000$ = 600$ — والمقدمة لا تُطبَّق مرتين.
        self.assertEqual(shipment_supplier_balance(shipment)["remaining_fc"], Decimal("600.00"))
        self.assertEqual(ShipmentSupplierPayment.objects.filter(shipment=shipment).count(), 1)


class AdvanceBiggerThanAPartialReceiptTests(_AdvanceBase):
    """البندان معًا — مقدمة 50,000 على شحنة 40,000 تُستلم حصة 40/100 منها."""

    def test_the_received_share_is_applied_and_the_rest_of_the_advance_stays(self):
        self._advance("50000")
        shipment = self.make_shipment(quantity="100", unit_price="10", rate="40")
        line = shipment.lines.get()
        shipment = receive_shipment(
            shipment.pk,
            company=self.company,
            actor=self.admin,
            quantities={str(line.pk): "40"},
        )

        # الحصة المستلمة 16,000 تُطبَّق، ويبقى 34,000 مقدمة على الحساب.
        self.assertEqual(shipment_supplier_balance(shipment)["remaining_fc"], Decimal("0.00"))
        applied = ShipmentSupplierPayment.objects.get(shipment=shipment)
        self.assertEqual(applied.amount_base, Decimal("16000.00"))
        self.assertEqual(_balances(self.company, "2000"), Decimal("34000.00"))


class ManualApplicationKeepsItsExplicitRefusalTests(_AdvanceBase):
    """الربط اليدوي يبقى يرفض مقدارًا أكبر من الذمة — التطبيق الجزئي للتلقائي."""

    def test_manual_apply_of_an_advance_bigger_than_the_debt_is_refused(self):
        from foreigntrade.services import apply_supplier_payment_to_shipment

        # شحنتان مستلمتان بلا مقدمة (الذمة 40,000 + 20,000)، ثم مقدمة 50,000
        # صُرفت بعدهما: لم يمرّ عليها التطبيق التلقائي.
        first = receive_shipment(
            self.make_shipment(quantity="100", unit_price="10", rate="40").pk,
            company=self.company,
            actor=self.admin,
        )
        receive_shipment(
            self.make_shipment(quantity="50", unit_price="10", rate="40").pk,
            company=self.company,
            actor=self.admin,
        )
        payment = self._advance("50000")

        with self.assertRaisesMessage(ValueError, "أكبر من المتبقي"):
            apply_supplier_payment_to_shipment(first.pk, company=self.company, payment_id=payment.pk, actor=self.admin)
        self.assertFalse(ShipmentSupplierPayment.objects.filter(shipment=first).exists())
