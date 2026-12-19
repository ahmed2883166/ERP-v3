"""سداد المورد الأجنبي على شحنة استيراد: تقفيل الذمة وفرق عملة محقق.

الشحنة ليست فاتورة شراء، فسدادها من مسار المشتريات لا يحسب فرق عملة محقق
(لا تخصيص لفواتير) — والذمة (2000) كانت تبقى مفتوحة بلا مستند مربوط.
"""

import datetime
from decimal import Decimal

from foreigntrade.services import (
    receive_shipment,
    settle_foreign_supplier,
    shipment_supplier_balance,
)
from foreigntrade.tests import TradeBase, _balances


class ForeignSupplierSettlementTests(TradeBase):
    """شحنة ١٠٠ × ١٠ دولار بسعر ٥٠ ⇒ ذمة ١٠٠٠ دولار = ٥٠٬٠٠٠ جنيه."""

    def setUp(self):
        super().setUp()
        self.today = datetime.date(2026, 12, 19)
        self.shipment = self.make_shipment(quantity="100", unit_price="10", rate="50")
        receive_shipment(self.shipment.pk, company=self.company, actor=self.admin)
        self.shipment.refresh_from_db()

    def _settle(self, amount_fc, rate):
        return settle_foreign_supplier(
            self.shipment.pk,
            company=self.company,
            amount_fc=Decimal(amount_fc),
            rate=Decimal(rate),
            payment_date=self.today,
            treasury_account=self.treasury,
            actor=self.admin,
        )

    def test_full_settlement_at_a_higher_rate_books_the_exchange_loss(self):
        self.assertEqual(_balances(self.company, "2000"), Decimal("-50000.00"))
        self.assertEqual(shipment_supplier_balance(self.shipment)["remaining_fc"], Decimal("1000.00"))

        self._settle("1000", "52")

        self.assertEqual(_balances(self.company, "2000"), Decimal("0.00"))
        self.assertEqual(_balances(self.company, "5710"), Decimal("2000.00"))
        self.assertEqual(_balances(self.company, "4710"), Decimal("0.00"))
        self.assertEqual(_balances(self.company, "1000"), Decimal("48000.00"))
        self.assertEqual(shipment_supplier_balance(self.shipment)["remaining_fc"], Decimal("0.00"))

    def test_partial_settlement_at_a_lower_rate_books_the_exchange_gain(self):
        self._settle("400", "48")

        self.assertEqual(_balances(self.company, "2000"), Decimal("-30000.00"))
        self.assertEqual(_balances(self.company, "4710"), Decimal("-800.00"))
        self.assertEqual(_balances(self.company, "5710"), Decimal("0.00"))
        balance = shipment_supplier_balance(self.shipment)
        self.assertEqual(balance["remaining_fc"], Decimal("600.00"))
        self.assertEqual(balance["remaining_base"], Decimal("30000.00"))

    def test_settlement_above_the_remaining_liability_is_refused(self):
        with self.assertRaisesMessage(ValueError, "أكبر من المتبقي"):
            self._settle("1200", "50")
        self.assertEqual(_balances(self.company, "2000"), Decimal("-50000.00"))

    def test_settlement_before_receipt_is_refused(self):
        draft = self.make_shipment(quantity="5", unit_price="10", rate="50", status="DRAFT")
        with self.assertRaisesMessage(ValueError, "لا سداد قبل استلام الشحنة"):
            settle_foreign_supplier(
                draft.pk,
                company=self.company,
                amount_fc=Decimal("10"),
                rate=Decimal("50"),
                payment_date=self.today,
                treasury_account=self.treasury,
                actor=self.admin,
            )
