"""ب42 (بند ٧٢): استلام جزئي بلا استلام رسمي — الذمة تفتح بقدر المستلم.

قبل الإصلاح: استلام ٤٠ من ١٠٠ كان يدخل المخزون ويقيّد نصيب المستلم في
الدفتر، لكن `received_at` يبقى فارغًا، فيُرفض سداد المورّد وتصفية الاعتماد
وسداد التكاليف بذريعة «لا سداد قبل الاستلام» رغم وجود ذمة جزئية قائمة.

الأرقام: شحنة ١٠٠ × ١٠$ × ٥٠ = ٥٠٬٠٠٠ + شحن ١٬٠٠٠ + جمارك ٥٠٠ = ٥١٬٥٠٠.
استلام ٤٠: مخزون ٢٠٬٦٠٠ (٤٠ × ٥١٥) · ذمة مورد ٤٠٠$ = ٢٠٬٠٠٠ ·
مستحق تكاليف ٦٠٠ (٤٠٪ من ١٬٥٠٠).
"""

import datetime
from decimal import Decimal

from foreigntrade.models import ShipmentCost
from foreigntrade.services import (
    post_value_delta,
    receive_shipment,
    settle_accrued_costs,
    settle_foreign_supplier,
    shipment_accrued_outstanding,
    shipment_supplier_balance,
)
from foreigntrade.tests import TradeBase, _balances, stock_value

TODAY = datetime.date(2026, 12, 20)


class PartialReceiptLiabilityTests(TradeBase):
    def setUp(self):
        super().setUp()
        self.shipment = self.make_shipment(quantity="100", unit_price="10", rate="50")
        self.add_cost(self.shipment, ShipmentCost.Kind.FREIGHT, "1000")
        self.add_cost(self.shipment, ShipmentCost.Kind.CUSTOMS, "500")
        self.line = self.shipment.lines.get()
        receive_shipment(
            self.shipment.pk,
            company=self.company,
            actor=self.admin,
            quantities={str(self.line.pk): "40"},
        )
        self.shipment.refresh_from_db()
        self.line.refresh_from_db()

    def test_liability_and_accrual_are_the_received_share_only(self):
        balance = shipment_supplier_balance(self.shipment)
        self.assertEqual(balance["remaining_fc"], Decimal("400.00"))
        self.assertEqual(balance["remaining_base"], Decimal("20000.00"))
        self.assertEqual(_balances(self.company, "2000"), Decimal("-20000.00"))
        self.assertEqual(shipment_accrued_outstanding(self.shipment), Decimal("600.00"))
        self.assertEqual(_balances(self.company, "2120"), Decimal("-600.00"))
        # الشحنة ما زالت «وصلت» لا «مستلمة».
        self.assertIsNone(self.shipment.received_at)

    def test_supplier_payment_within_the_received_share_is_allowed(self):
        settle_foreign_supplier(
            self.shipment.pk,
            company=self.company,
            amount_fc=Decimal("400"),
            rate=Decimal("50"),
            payment_date=TODAY,
            treasury_account=self.treasury,
            actor=self.admin,
        )
        self.assertEqual(shipment_supplier_balance(self.shipment)["remaining_fc"], Decimal("0.00"))

    def test_supplier_payment_above_the_received_share_is_refused(self):
        with self.assertRaisesMessage(ValueError, "أكبر من المتبقي"):
            settle_foreign_supplier(
                self.shipment.pk,
                company=self.company,
                amount_fc=Decimal("500"),
                rate=Decimal("50"),
                payment_date=TODAY,
                treasury_account=self.treasury,
                actor=self.admin,
            )

    def test_accrued_costs_settle_within_the_received_share(self):
        with self.assertRaisesMessage(ValueError, "أكبر من المستحق"):
            settle_accrued_costs(
                company=self.company,
                treasury_account=self.treasury,
                amount=Decimal("601"),
                settlement_date=TODAY,
                shipment=self.shipment,
                supplier=self.supplier,
                actor=self.admin,
            )
        settle_accrued_costs(
            company=self.company,
            treasury_account=self.treasury,
            amount=Decimal("600"),
            settlement_date=TODAY,
            shipment=self.shipment,
            supplier=self.supplier,
            actor=self.admin,
        )
        self.assertEqual(shipment_accrued_outstanding(self.shipment), Decimal("0.00"))

    def test_late_cost_after_partial_receipt_posts_the_received_share(self):
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("20600.00"))
        ShipmentCost.objects.create(shipment=self.shipment, kind=ShipmentCost.Kind.FREIGHT, amount=Decimal("100"))
        post_value_delta(self.shipment.pk, company=self.company, actor=self.admin, reason="فاتورة شحن متأخرة")

        # ١٠٠ تكلفة إضافية على ١٠٠ وحدة = ١ للوحدة × ٤٠ مستلمة = ٤٠ فقط.
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("20640.00"))
        self.assertEqual(_balances(self.company, "1200"), Decimal("20640.00"))

        # إكمال الاستلام يضم الباقي بقيمته الواقعة الجديدة (٥١٦ للوحدة).
        receive_shipment(self.shipment.pk, company=self.company, actor=self.admin)
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("51600.00"))
        self.assertEqual(_balances(self.company, "1200"), Decimal("51600.00"))
