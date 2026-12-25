"""المرتجع يحرر كمية الشحنة — بتوزيع نسبي على بنود الشحنة (FT-FT6، ٢٠ ديسمبر ٢٠٢٦).

العيب: `ShipmentLine.remaining_quantity` = الكمية − المباع − المحجوز، والمباع
يجمع كميات البيع من الشحنة بلا خصم المرتجعات المرحّلة. ففاتورة ٥٠ من شحنة ١٠٠
ثم مرتجع ١٠ تبقى «٥٠ متبقيًا» بدل ٦٠ — الكمية المرتجعة محجوزة للأبد.

والحالة الأصعب: نفس الصنف على بندَي شحنة (٦٠ و٤٠) يُدمج في سطر فاتورة واحد
(٥٠)، فتحرير المرتجع من كل بند كاملًا يحرر ١٠ مرتين. التوزيع نسبي بنسبة
الكمية المباعة من كل بند.
"""

import datetime
from decimal import Decimal


from retail.models import SalesInvoice, SalesReturn, SalesReturnLine, Stock
from retail.services import post_sales_invoice, post_sales_return
from warehouses.models import Warehouse

from .models import ShipmentLine
from .services import create_invoice_from_shipment, receive_shipment
from .tests import TradeBase


class ShipmentReturnQuantityBase(TradeBase):
    def setUp(self):
        super().setUp()
        self.warehouse = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="WH1", name="مخزن الشحنة"
        )

    def _shipment(self, *quantities):
        """شحنة بعدد بنود، كلها لنفس الصنف وبأسعار مختلفة."""
        shipment = self.make_shipment(quantity=str(quantities[0]), unit_price="10")
        shipment.warehouse = self.warehouse
        shipment.save(update_fields=["warehouse"])
        for quantity in quantities[1:]:
            ShipmentLine.objects.create(
                shipment=shipment,
                product=self.product,
                quantity=Decimal(str(quantity)),
                unit_price=Decimal("12"),
            )
        return receive_shipment(shipment.pk, company=self.company, actor=self.admin)

    def _invoice(self, shipment, rows):
        invoice = create_invoice_from_shipment(
            shipment.pk,
            company=self.company,
            lines=[
                {"shipment_line": line.pk, "quantity": str(quantity), "unit_price": "700"} for line, quantity in rows
            ],
            actor=self.admin,
            customer=self.customer,
            invoice_date=datetime.date(2026, 12, 15),
        )
        invoice.status = SalesInvoice.Status.APPROVED
        invoice.save(update_fields=["status"])
        post_sales_invoice(invoice, created_by=self.admin)
        return invoice

    def _return(self, invoice, quantity, *, post=True):
        sales_return = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=invoice,
            number=f"SR-{quantity}",
            return_date=datetime.date(2026, 12, 20),
        )
        SalesReturnLine.objects.create(
            sales_return=sales_return,
            product=self.product,
            invoice_line=invoice.lines.first(),
            quantity=Decimal(str(quantity)),
            unit_price=Decimal("700"),
            tax_rate=Decimal("0"),
        )
        if post:
            post_sales_return(sales_return, created_by=self.admin)
        return sales_return


class SingleLineReturnTests(ShipmentReturnQuantityBase):
    def test_posted_return_releases_the_shipment_quantity(self):
        shipment = self._shipment(100)
        line = shipment.lines.get()
        invoice = self._invoice(shipment, [(line, 40)])
        self.assertEqual(line.remaining_quantity, Decimal("60.000"))

        self._return(invoice, 10)

        self.assertEqual(line.remaining_quantity, Decimal("70.000"))

    def test_draft_return_does_not_release_quantity(self):
        shipment = self._shipment(100)
        line = shipment.lines.get()
        invoice = self._invoice(shipment, [(line, 40)])

        self._return(invoice, 10, post=False)

        self.assertEqual(line.remaining_quantity, Decimal("60.000"))

    def test_reversed_return_does_not_release_quantity(self):
        shipment = self._shipment(100)
        line = shipment.lines.get()
        invoice = self._invoice(shipment, [(line, 40)])
        sales_return = self._return(invoice, 10)
        sales_return.status = SalesReturn.Status.REVERSED
        sales_return.save(update_fields=["status"])

        self.assertEqual(line.remaining_quantity, Decimal("60.000"))

    def test_returned_quantity_and_stock_move_together(self):
        """الكمية المحررة والكمية الراجعة للمخزون رقم واحد: ٥٠ − ١٠ = ٤٠ في الاثنين."""
        shipment = self._shipment(100)
        line = shipment.lines.get()
        invoice = self._invoice(shipment, [(line, 50)])
        self._return(invoice, 10)

        stock = Stock.objects.get(branch=self.branch, product=self.product)
        self.assertEqual(stock.quantity, Decimal("60.000"))  # ١٠٠ − ٥٠ + ١٠
        self.assertEqual(line.remaining_quantity, Decimal("60.000"))
        self.assertEqual(line.sold_quantity - line.returned_quantity, Decimal("40.000"))


class TwoLinesSameProductReturnTests(ShipmentReturnQuantityBase):
    def test_return_is_split_proportionally_and_not_freed_twice(self):
        shipment = self._shipment(60, 40)
        line_a, line_b = list(shipment.lines.order_by("id"))
        invoice = self._invoice(shipment, [(line_a, 30), (line_b, 20)])
        self.assertEqual(invoice.lines.count(), 1)  # سطر واحد مجمّع للصنف نفسه

        self._return(invoice, 10)

        # ١٠ مرتجعة موزعة ٣٠:٢٠ ⇒ ٦ على أ و٤ على ب.
        self.assertEqual(line_a.remaining_quantity, Decimal("36.000"))
        self.assertEqual(line_b.remaining_quantity, Decimal("24.000"))
        # الإجمالي ١٠٠ − ٥٠ + ١٠ = ٦٠: اتحررت ١٠ مرة واحدة لا ٢٠.
        self.assertEqual(line_a.remaining_quantity + line_b.remaining_quantity, Decimal("60.000"))

    def test_odd_return_quantity_keeps_the_total_exact(self):
        """٧ مرتجعة على بندين (٣٠:٢٠) ⇒ ٤٫٢ و٢٫٨: الإجمالي ٥٧ بالظبط، والباقي للأخير."""
        shipment = self._shipment(60, 40)
        line_a, line_b = list(shipment.lines.order_by("id"))
        invoice = self._invoice(shipment, [(line_a, 30), (line_b, 20)])

        self._return(invoice, 7)

        self.assertEqual(line_a.remaining_quantity, Decimal("34.200"))  # ٦٠ − ٣٠ + ٤٫٢
        self.assertEqual(line_b.remaining_quantity, Decimal("22.800"))  # ٤٠ − ٢٠ + ٢٫٨
        self.assertEqual(line_a.remaining_quantity + line_b.remaining_quantity, Decimal("57.000"))
