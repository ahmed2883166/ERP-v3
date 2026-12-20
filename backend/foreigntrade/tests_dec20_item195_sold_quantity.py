"""الكمية المباعة في ربحية الشحنة صافية المرتجعات (بند ١٩٥).

تكلفة المرتجع اتحلت في ٢٣٦ (تُقرأ من بنود المرتجع)، وفضل الجزء التاني
من البند: الكمية المباعة/المعروضة تُحسب من بنود الفواتير المرحّلة وحدها،
فشحنة مباع منها ١٠٠ ورجع منها ٢٠ تُقرأ ١٠٠ مباع — بضاعة رجعت للمخزن
وتظهر كأنها عند العميل.
"""

from decimal import Decimal

from retail.models import SalesReturn, SalesReturnLine

from .services import shipment_profitability
from .tests_dec19_review import ReviewBase


class ShipmentSoldQuantityTests(ReviewBase):
    def _return_with_line(self, invoice, *, quantity="10", unit_price="700", cogs="5100"):
        sales_return = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=invoice,
            return_date=invoice.invoice_date,
            status=SalesReturn.Status.POSTED,
            subtotal=Decimal(unit_price) * Decimal(quantity),
            discount_total=Decimal("0"),
        )
        SalesReturnLine.objects.create(
            sales_return=sales_return,
            product=self.product,
            quantity=Decimal(quantity),
            unit_price=Decimal(unit_price),
            line_total=Decimal(unit_price) * Decimal(quantity),
            unit_cost=Decimal(cogs) / Decimal(quantity),
            cogs_amount=Decimal(cogs),
        )
        return sales_return

    def test_sold_quantity_is_net_of_returns(self):
        shipment = self.received_shipment()
        invoice = self.posted_invoice(shipment)  # ٤٠ وحدة
        self._return_with_line(invoice, quantity="10")

        report = shipment_profitability(shipment)

        self.assertEqual(report["sold_quantity"], "30.000", "المباع صافي المرتجع لا إجمالي الفواتير")

    def test_sold_quantity_without_returns_is_unchanged(self):
        shipment = self.received_shipment()
        self.posted_invoice(shipment)

        report = shipment_profitability(shipment)

        self.assertEqual(report["sold_quantity"], "40.000")
