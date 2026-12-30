"""fixes29 G11: بنود فاتورة مرتبطة بأمر شراء لا تتجاوز ربط الأمر وكميته."""

import datetime
from decimal import Decimal

from django.test import TestCase

from partners.services import create_supplier_with_opening
from purchasing.models import GoodsReceiptLine, GoodsReceiptNote, PurchaseInvoice, PurchaseOrder
from purchasing.services import post_goods_receipt, post_purchase_invoice
from purchasing.tests import make_company
from retail.models import Product, Stock


class PurchaseInvoiceOrderLineLinkTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.supplier = create_supplier_with_opening(
            company=cls.company,
            name="مورّد اختبار",
            opening_balance=0,
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف أ",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        cls.other_product = Product.objects.create(
            company=cls.company,
            name="صنف ب",
            sku="B1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        cls.today = datetime.date.today()
        cls._invoice_number = 0

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.other_product.refresh_from_db()
        self.product.refresh_from_db()
        self.supplier.refresh_from_db()

    def _order(self, quantity="10", product=None):
        order = PurchaseOrder.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number=f"PO-{PurchaseOrder.objects.count() + 1}",
            order_date=self.today,
            status=PurchaseOrder.Status.APPROVED,
        )
        order.lines.create(
            product=product or self.product,
            quantity=Decimal(quantity),
            unit_cost=Decimal("50"),
            tax_rate=Decimal("0"),
        )
        return order

    def _invoice(self, order, lines):
        self._invoice_number += 1
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            number=f"PI-F29G11-{self._invoice_number}",
            invoice_date=self.today,
        )
        for product, purchase_order_line, quantity in lines:
            invoice.lines.create(
                product=product,
                purchase_order_line=purchase_order_line,
                quantity=Decimal(quantity),
                unit_cost=Decimal("50"),
                tax_rate=Decimal("0"),
            )
        return invoice

    def _stock_quantity(self):
        rows = Stock.objects.filter(branch=self.branch, product=self.product)
        return sum((row.quantity for row in rows), Decimal("0"))

    def test_unlinked_stock_line_cannot_exceed_order_quantity(self):
        order = self._order(quantity="10")
        invoice = self._invoice(order, [(self.product, None, "15")])

        with self.assertRaisesRegex(ValueError, "يحتاج ربطه ببند من أمر الشراء"):
            post_purchase_invoice(invoice, user=self.user)

        invoice.refresh_from_db()
        order_line = order.lines.get()
        self.assertEqual(invoice.status, PurchaseInvoice.Status.DRAFT)
        self.assertEqual(order_line.received_quantity, Decimal("0"))
        self.assertEqual(self._stock_quantity(), Decimal("0"))

    def test_line_from_another_purchase_order_is_refused(self):
        order = self._order()
        other_order = self._order()
        invoice = self._invoice(order, [(self.product, other_order.lines.get(), "10")])

        with self.assertRaisesRegex(ValueError, "لا ينتمي إلى أمر شراء هذه الفاتورة"):
            post_purchase_invoice(invoice, user=self.user)

        self.assertEqual(other_order.lines.get().received_quantity, Decimal("0"))
        self.assertEqual(self._stock_quantity(), Decimal("0"))

    def test_order_line_product_mismatch_is_refused(self):
        order = self._order(product=self.other_product)
        invoice = self._invoice(order, [(self.product, order.lines.get(), "10")])

        with self.assertRaisesRegex(ValueError, "لا يخص المنتج"):
            post_purchase_invoice(invoice, user=self.user)

        self.assertEqual(order.lines.get().received_quantity, Decimal("0"))
        self.assertEqual(self._stock_quantity(), Decimal("0"))

    def test_duplicate_lines_are_checked_against_remaining_quantity_in_aggregate(self):
        order = self._order(quantity="10")
        order_line = order.lines.get()
        invoice = self._invoice(
            order,
            [
                (self.product, order_line, "6"),
                (self.product, order_line, "5"),
            ],
        )

        with self.assertRaisesRegex(ValueError, "تتجاوز"):
            post_purchase_invoice(invoice, user=self.user)

        self.assertEqual(order_line.received_quantity, Decimal("0"))
        self.assertEqual(self._stock_quantity(), Decimal("0"))

    def test_grn_line_supplies_missing_purchase_order_line_link(self):
        order = self._order(quantity="10")
        grn = GoodsReceiptNote.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            number="GRN-F29G11",
            receipt_date=self.today,
        )
        grl = GoodsReceiptLine.objects.create(
            goods_receipt=grn,
            purchase_order_line=order.lines.get(),
            product=self.product,
            received_quantity=Decimal("10"),
            unit_cost=Decimal("50"),
        )
        post_goods_receipt(grn, user=self.user)
        invoice = self._invoice(order, [(self.product, None, "10")])
        invoice.goods_receipt = grn
        invoice.save(update_fields=["goods_receipt"])
        line = invoice.lines.get()
        line.goods_receipt_line = grl
        line.save(update_fields=["goods_receipt_line"])

        post_purchase_invoice(invoice, user=self.user)

        line.refresh_from_db()
        self.assertEqual(line.purchase_order_line_id, order.lines.get().pk)
        self.assertEqual(self._stock_quantity(), Decimal("10"))

    def test_valid_linked_line_posts_and_updates_received_quantity(self):
        order = self._order(quantity="10")
        invoice = self._invoice(order, [(self.product, order.lines.get(), "10")])

        post_purchase_invoice(invoice, user=self.user)

        invoice.refresh_from_db()
        order.refresh_from_db()
        self.assertEqual(invoice.status, PurchaseInvoice.Status.POSTED)
        # بند ورقة القرار ٢: الفاتورة لا تُعلن الأمر مستلمًا ولا تُدخل المخزون.
        self.assertEqual(order.lines.get().received_quantity, Decimal("0"))
        self.assertEqual(order.status, PurchaseOrder.Status.APPROVED)
        self.assertEqual(self._stock_quantity(), Decimal("0"))
