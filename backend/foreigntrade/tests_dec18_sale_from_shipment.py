"""فاتورة البيع من شحنة: مخزن الشحنة، الخصم، العملة، والسعر الصفري الموثّق (L-021)."""

from decimal import Decimal

from core.models import Currency
from retail.models import StockMovement
from retail.services import post_sales_invoice
from warehouses.models import Warehouse

from .services import create_invoice_from_shipment, receive_shipment
from .tests import TradeBase


class ShipmentSaleTests(TradeBase):
    def setUp(self):
        super().setUp()
        self.warehouse = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="WH1", name="مخزن الشحنة"
        )
        self.shipment = self.make_shipment()
        self.shipment.warehouse = self.warehouse
        self.shipment.save(update_fields=["warehouse"])
        self.received = receive_shipment(self.shipment.pk, company=self.company, actor=self.admin)
        self.line = self.received.lines.get()

    def _invoice(self, **overrides):
        row = {"shipment_line": self.line.pk, "quantity": "10", "unit_price": "700"}
        row.update(overrides.pop("row", {}))
        return create_invoice_from_shipment(
            self.received.pk, company=self.company, lines=[row], customer=self.customer, actor=self.admin, **overrides
        )

    def test_sale_keeps_the_shipment_warehouse_and_issues_stock_from_it(self):
        invoice = self._invoice()
        self.assertEqual(invoice.trade_sale.warehouse_id, self.warehouse.pk)
        post_sales_invoice(invoice, created_by=self.admin)
        movements = StockMovement.objects.filter(kind=StockMovement.Kind.SALE, product=self.product)
        self.assertTrue(movements.exists())
        for movement in movements:
            self.assertEqual(movement.warehouse_id, self.warehouse.pk)

    def test_document_discount_is_passed_through(self):
        invoice = self._invoice(discount_total="100")
        self.assertEqual(invoice.discount_total, Decimal("100.00"))

    def test_currency_and_exchange_rate_are_passed_through(self):
        currency = Currency.objects.create(code="USD", name_ar="دولار", name_en="Dollar", symbol="$")
        invoice = self._invoice(currency=currency.pk, exchange_rate="50")
        self.assertEqual(invoice.currency_id, currency.pk)
        self.assertEqual(invoice.exchange_rate, Decimal("50"))

    def test_zero_price_invoice_posts_and_keeps_the_reason(self):
        invoice = self._invoice(row={"unit_price": "0", "zero_price_reason": "هدية"})
        post_sales_invoice(invoice, created_by=self.admin)
        invoice.refresh_from_db()
        self.assertIsNotNone(invoice.journal_entry_id)
        self.assertIn("سعر صفر: هدية", invoice.lines.get().description)

    def test_foreign_currency_without_a_rate_is_refused(self):
        currency = Currency.objects.create(code="EUR", name_ar="يورو", name_en="Euro", symbol="E")
        with self.assertRaisesMessage(ValueError, "سعر الصرف غير محدد"):
            self._invoice(currency=currency.pk)

    def test_receipt_into_another_warehouse_updates_the_shipment_warehouse(self):
        other = Warehouse.objects.create(company=self.company, branch=self.branch, code="WH2", name="مخزن ثانٍ")
        shipment = self.make_shipment()
        shipment.warehouse = self.warehouse
        shipment.save(update_fields=["warehouse"])
        received = receive_shipment(shipment.pk, company=self.company, actor=self.admin, warehouse=other)
        self.assertEqual(received.warehouse_id, other.pk)
        line = received.lines.get()
        invoice = create_invoice_from_shipment(
            received.pk,
            company=self.company,
            lines=[{"shipment_line": line.pk, "quantity": "5", "unit_price": "700"}],
            customer=self.customer,
            actor=self.admin,
        )
        self.assertEqual(invoice.trade_sale.warehouse_id, other.pk)

    def test_zero_price_needs_a_documented_reason(self):
        with self.assertRaisesMessage(ValueError, "سبب البيع بسعر صفر"):
            self._invoice(row={"unit_price": "0"})
        invoice = self._invoice(row={"unit_price": "0", "zero_price_reason": "عينة"})
        line = invoice.lines.get()
        self.assertEqual(line.unit_price, Decimal("0.00"))
        # السبب محفوظ مع البند لا يضيع بعد الرد.
        self.assertIn("سعر صفر: عينة", line.description)

    def test_negative_price_is_always_refused(self):
        with self.assertRaisesMessage(ValueError, "سعر بيع صحيحًا"):
            self._invoice(row={"unit_price": "-5"})
