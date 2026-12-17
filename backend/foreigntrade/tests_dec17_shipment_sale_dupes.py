"""بيع شحنة بسطرين لنفس الصنف: فاتورة واحدة بسطر واحد مجمّع.

الشحنة قد تحمل الصنف نفسه في سطرين (تشغيلتان بسعرين أو رسوم مختلفة)،
والفاتورة لا تحمل الصنف مرتين: البيع كان يسقط على قيد التفرّد فيفشل بـ500.
"""

import datetime
from decimal import Decimal

from foreigntrade.models import ShipmentLine
from foreigntrade.services import create_invoice_from_shipment, receive_shipment
from retail.models import SalesInvoice

from .tests import SalesAndProfitabilityTests


class ShipmentSaleDuplicateProductTests(SalesAndProfitabilityTests):
    def _shipment_two_lines_same_product(self):
        shipment = self.make_shipment(quantity="100", unit_price="10")
        ShipmentLine.objects.create(
            shipment=shipment,
            product=self.product,
            quantity=Decimal("50"),
            unit_price=Decimal("12"),
        )
        return receive_shipment(shipment.pk, company=self.company, actor=self.admin)

    def test_two_shipment_lines_same_product_merge_into_one_invoice_line(self):
        shipment = self._shipment_two_lines_same_product()
        lines = list(shipment.lines.all())
        self.assertEqual(len(lines), 2)

        invoice = create_invoice_from_shipment(
            shipment.pk,
            company=self.company,
            lines=[
                {"shipment_line": lines[0].pk, "quantity": "40", "unit_price": "700"},
                {"shipment_line": lines[1].pk, "quantity": "10", "unit_price": "700"},
            ],
            actor=self.admin,
            customer=self.customer,
            invoice_date=datetime.date(2026, 12, 15),
        )
        self.assertEqual(invoice.status, SalesInvoice.Status.DRAFT)
        self.assertEqual(invoice.lines.count(), 1)
        merged = invoice.lines.get()
        self.assertEqual(merged.quantity, Decimal("50"))
        self.assertEqual(merged.unit_price, Decimal("700"))
        self.assertEqual(invoice.subtotal, Decimal("35000.00"))
