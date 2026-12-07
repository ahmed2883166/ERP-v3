"""تحرير كمية أمر البيع عند عكس الفاتورة أو حذف مسودتها."""

import datetime
from decimal import Decimal

from django.test import TestCase

from partners.services import create_customer_with_opening

from retail.costing import receive_stock
from retail.models import Product, SalesOrder, SalesOrderLine
from retail.services import (
    convert_order_to_invoice,
    delete_sales_invoice_draft,
    post_sales_invoice,
    reverse_sales_invoice,
)
from retail.tests import make_company


class OrderInvoicedQuantityReleaseTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            sku="ORD-1",
            name="صنف",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="ord-1",
        )
        self.order = SalesOrder.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="SO-1",
            order_date=datetime.date.today(),
            status=SalesOrder.Status.CONFIRMED,
        )
        self.line = SalesOrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=Decimal("4"),
            unit_price=Decimal("100"),
        )

    def test_reverse_releases_and_reconvert_succeeds(self):
        invoice = convert_order_to_invoice(self.order, created_by=self.user)
        invoice.status = invoice.Status.APPROVED
        invoice.save(update_fields=["status"])
        post_sales_invoice(invoice, created_by=self.user)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, SalesOrder.Status.INVOICED)
        reverse_sales_invoice(invoice, created_by=self.user)
        self.line.refresh_from_db()
        self.order.refresh_from_db()
        self.assertEqual(self.line.invoiced_quantity, Decimal("0"))
        self.assertEqual(self.order.status, SalesOrder.Status.CONFIRMED)
        again = convert_order_to_invoice(self.order, created_by=self.user)
        self.assertEqual(again.lines.first().quantity, Decimal("4"))

    def test_deleted_draft_releases_reservation(self):
        invoice = convert_order_to_invoice(self.order, created_by=self.user)
        self.line.refresh_from_db()
        self.assertEqual(self.line.invoiced_quantity, Decimal("4"))
        delete_sales_invoice_draft(invoice, created_by=self.user)
        self.line.refresh_from_db()
        self.order.refresh_from_db()
        self.assertEqual(self.line.invoiced_quantity, Decimal("0"))
        self.assertNotEqual(self.order.status, SalesOrder.Status.INVOICED)
        again = convert_order_to_invoice(self.order, created_by=self.user)
        self.assertEqual(again.lines.first().quantity, Decimal("4"))
