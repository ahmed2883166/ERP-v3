"""تبديل مورّد (بند هـ٣): مرتجع شراء + فاتورة بديل، والفرق وحده على حساب المورّد.

المرجع الحسابي:
  فاتورة شراء: صنف أ × 5 بتكلفة 10 = 50.
  تبديل: ردّ أ × 2 (20) واستلام ب × 1 بتكلفة 15 (15).
  الفرق = 15 − 20 = −5 (رصيد لنا عند المورّد).
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from partners.services import create_supplier_with_opening
from purchasing.models import (
    PurchaseInvoice,
    PurchaseInvoiceLine,
    PurchaseReturn,
    SupplierExchange,
    SupplierExchangeLine,
)
from purchasing.services import post_purchase_invoice, post_supplier_exchange, reverse_supplier_exchange
from retail.models import Product, Stock
from retail.tests import make_company
from warehouses.models import Warehouse


class SupplierExchangeTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.warehouse = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="SXW", name="مخزن", is_default=True
        )
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد تبديل", opening_balance=0)
        self.old = Product.objects.create(
            company=self.company,
            name="صنف قديم",
            sku="SX-A",
            purchase_price=Decimal("10"),
            sale_price=Decimal("20"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
        )
        self.new = Product.objects.create(
            company=self.company,
            name="صنف جديد",
            sku="SX-B",
            purchase_price=Decimal("15"),
            sale_price=Decimal("30"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
        )
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            invoice_date=datetime.date.today(),
            payment_method=PurchaseInvoice.PaymentMethod.CREDIT,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice, product=self.old, quantity=Decimal("5"), unit_cost=Decimal("10"), tax_rate=Decimal("0")
        )
        self.invoice = post_purchase_invoice(invoice, user=self.user)
        self.invoice_line = self.invoice.lines.get()

    def _stock(self, product):
        return Stock.objects.get(company=self.company, branch=self.branch, product=product).quantity

    def _exchange(self, returned_qty="2", replacement_qty="1", replacement_price="15"):
        exchange = SupplierExchange.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_invoice=self.invoice,
            exchange_date=datetime.date.today(),
        )
        SupplierExchangeLine.objects.create(
            exchange=exchange,
            side=SupplierExchangeLine.Side.RETURNED,
            product=self.old,
            invoice_line=self.invoice_line,
            quantity=Decimal(returned_qty),
            unit_price=Decimal("10"),
            tax_rate=Decimal("0"),
        )
        SupplierExchangeLine.objects.create(
            exchange=exchange,
            side=SupplierExchangeLine.Side.REPLACEMENT,
            product=self.new,
            quantity=Decimal(replacement_qty),
            unit_price=Decimal(replacement_price),
            tax_rate=Decimal("0"),
        )
        return exchange

    def test_posts_return_and_replacement_with_difference_on_supplier(self):
        exchange = post_supplier_exchange(self._exchange(), created_by=self.user)
        self.assertEqual(exchange.status, SupplierExchange.Status.POSTED)
        self.assertTrue(exchange.number.startswith("SX-"))
        self.assertEqual(exchange.purchase_return.status, PurchaseReturn.Status.POSTED)
        self.assertEqual(exchange.replacement_invoice.status, PurchaseInvoice.Status.POSTED)
        # الراجع خرج من المخزون، والبديل دخل.
        self.assertEqual(self._stock(self.old), Decimal("3"))
        self.assertEqual(self._stock(self.new), Decimal("1"))
        self.assertEqual(exchange.returned_total, Decimal("20.00"))
        self.assertEqual(exchange.replacement_total, Decimal("15.00"))
        self.assertEqual(exchange.difference, Decimal("-5.00"))

    def test_reverse_restores_stock_and_documents(self):
        exchange = post_supplier_exchange(self._exchange(), created_by=self.user)
        reverse_supplier_exchange(exchange, created_by=self.user)
        exchange.refresh_from_db()
        self.assertEqual(exchange.status, SupplierExchange.Status.REVERSED)
        self.assertEqual(exchange.purchase_return.status, PurchaseReturn.Status.REVERSED)
        self.assertEqual(exchange.replacement_invoice.status, PurchaseInvoice.Status.REVERSED)
        self.assertEqual(self._stock(self.old), Decimal("5"))
        self.assertEqual(self._stock(self.new), Decimal("0"))

    def test_no_delete_after_posting_and_no_double_post(self):
        exchange = post_supplier_exchange(self._exchange(), created_by=self.user)
        with self.assertRaises(ValueError):
            post_supplier_exchange(exchange, created_by=self.user)
        self.assertEqual(PurchaseReturn.objects.filter(purchase_invoice=self.invoice).count(), 1)

    def test_original_invoice_must_be_posted(self):
        draft = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            invoice_date=datetime.date.today(),
            payment_method=PurchaseInvoice.PaymentMethod.CREDIT,
        )
        exchange = self._exchange()
        exchange.purchase_invoice = draft
        exchange.save(update_fields=["purchase_invoice"])
        with self.assertRaisesMessage(ValueError, "غير مرحّلة"):
            post_supplier_exchange(exchange, created_by=self.user)
