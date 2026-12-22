"""بند ٦ (عالٍ) — عكس استلام الشحنة يصرف طبقات الشحنة نفسها.

السيناريو من تقرير التجارة الخارجية (2026-12-22): شحنات عُكس استلامها
بقيمة 2,310 خرجت من المخزون بـ3,562.70 (FIFO استهلك طبقات شحنة أخرى)،
فصار رصيد المخزون أقل من حساب 1200 بـ1,252.70.
"""

import datetime
from decimal import Decimal

from foreigntrade.services import receive_shipment, reverse_shipment_receipt
from foreigntrade.tests import TradeBase, _balances, stock_value
from retail.models import StockCostLayer


class ReverseReceiptUsesShipmentLayersTests(TradeBase):
    def setUp(self):
        super().setUp()
        self.today = datetime.date(2026, 12, 20)
        # شحنة أقدم وأرخص: ١٠ × ٥ دولار × ٥٠ = ٢٬٥٠٠ (٢٥٠ للوحدة).
        cheap = self.make_shipment(quantity="10", unit_price="5", rate="50")
        receive_shipment(cheap.pk, company=self.company, actor=self.admin)
        # شحنة أحدث وأغلى: ١٠ × ١٠ دولار × ٥٠ = ٥٬٠٠٠ (٥٠٠ للوحدة).
        self.expensive = receive_shipment(
            self.make_shipment(quantity="10", unit_price="10", rate="50").pk,
            company=self.company,
            actor=self.admin,
        )

    def test_reversal_consumes_the_shipment_own_layers(self):
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("7500.00"))

        reverse_shipment_receipt(
            self.expensive.pk, company=self.company, actor=self.admin, reason="كمية خاطئة"
        )

        # المخزون المتبقي هو طبقات الشحنة الرخيصة وحدها.
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("2500.00"))
        # ولا طبقة متبقية من الشحنة المعكوسة.
        left = StockCostLayer.objects.filter(
            company=self.company, product=self.product, source_type="foreigntrade_shipment",
            source_id=str(self.expensive.pk),
        ).exclude(quantity=0)
        self.assertFalse(left.exists())
        # الدفتر والمخزون متطابقان: 1200 = قيمة المخزون.
        self.assertEqual(_balances(self.company, "1200"), Decimal("2500.00"))

    def test_reversal_of_a_partially_sold_shipment_is_still_refused(self):
        from retail.services import post_sales_invoice
        from foreigntrade.services import create_invoice_from_shipment

        line = self.expensive.lines.get()
        invoice = create_invoice_from_shipment(
            self.expensive.pk,
            company=self.company,
            lines=[{"shipment_line": line.pk, "quantity": "2", "unit_price": "700"}],
            customer=self.customer,
            actor=self.admin,
        )
        post_sales_invoice(invoice, created_by=self.admin)
        with self.assertRaisesMessage(ValueError, "اعكس البيع أولًا"):
            reverse_shipment_receipt(
                self.expensive.pk, company=self.company, actor=self.admin, reason="بعد بيع"
            )
