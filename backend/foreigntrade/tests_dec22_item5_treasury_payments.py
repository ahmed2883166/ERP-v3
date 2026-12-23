"""بند ٥ (عالٍ) — سداد مورد الشحنة وسداد الجمارك يمرّان على الخزينة.

السيناريو من تقرير التجارة الخارجية (2026-12-22): سدادات شحنات 32,000 +
31,000 + 42,000 كانت قيودًا دفترية بلا حركة خزينة — دفتر البنك 25,000 مقابل
تشغيلي 130,000 (فرق 105,000) ومطابقة البنك فاشلة كل سنة، وسداد بيان جمركي
24,000 لم ينقص رصيد نقدية اللوحة.
"""

import datetime
from decimal import Decimal

from foreigntrade.models import CustomsDeclaration, ShipmentSupplierPayment
from foreigntrade.services import post_customs_declaration, receive_shipment, settle_foreign_supplier
from foreigntrade.tests import TradeBase, _balances
from treasury.models import TreasuryTransaction


class CashPaymentsThroughTreasuryTests(TradeBase):
    def setUp(self):
        super().setUp()
        self.today = datetime.date(2026, 12, 20)
        self.shipment = receive_shipment(
            self.make_shipment(quantity="100", unit_price="10", rate="50").pk,
            company=self.company,
            actor=self.admin,
        )
        self.treasury.refresh_from_db()

    def test_supplier_settlement_creates_a_treasury_movement(self):
        before = self.treasury.current_balance

        settle_foreign_supplier(
            self.shipment.pk,
            company=self.company,
            amount_fc=Decimal("100"),
            rate=Decimal("50"),
            payment_date=self.today,
            treasury_account=self.treasury,
            actor=self.admin,
        )

        movement = TreasuryTransaction.objects.get(
            treasury_account=self.treasury, journal_entry__source_type="trade_supplier_settlement"
        )
        self.assertEqual(movement.amount, Decimal("5000.00"))
        payment = ShipmentSupplierPayment.objects.get(shipment=self.shipment)
        self.assertEqual(payment.journal_entry_id, movement.journal_entry_id)
        # رصيد الخزينة التشغيلي ينقص بمقدار السداد — لا الدفتر وحده.
        self.treasury.refresh_from_db()
        self.assertEqual(self.treasury.current_balance, before - Decimal("5000.00"))
        self.assertEqual(_balances(self.company, "1000"), self.treasury.current_balance)

    def test_customs_payment_creates_a_treasury_movement(self):
        before = self.treasury.current_balance
        declaration = CustomsDeclaration.objects.create(
            shipment=self.make_shipment(),
            declaration_no="CUS-5",
            customs_office="الإسكندرية",
            declaration_date=datetime.date(2026, 12, 9),
            duty_amount=Decimal("500"),
            paid_duty=Decimal("450"),
            vat_amount=Decimal("1000"),
            paid_vat=Decimal("0"),
            treasury_account=self.treasury,
        )

        declaration = post_customs_declaration(declaration.pk, company=self.company, actor=self.admin)

        movement = TreasuryTransaction.objects.get(
            treasury_account=self.treasury, journal_entry__source_type="foreigntrade_customs"
        )
        self.assertEqual(movement.amount, Decimal("450.00"))
        self.assertEqual(declaration.journal_entry_id, movement.journal_entry_id)
        self.treasury.refresh_from_db()
        self.assertEqual(self.treasury.current_balance, before - Decimal("450.00"))
        self.assertEqual(_balances(self.company, "1000"), self.treasury.current_balance)
