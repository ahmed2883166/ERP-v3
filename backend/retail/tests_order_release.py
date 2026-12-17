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
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            sku="ORD-1",
            name="صنف",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="ord-1",
        )
        cls.order = SalesOrder.objects.create(
            company=cls.company,
            branch=cls.branch,
            customer=cls.customer,
            number="SO-1",
            order_date=datetime.date.today(),
            status=SalesOrder.Status.CONFIRMED,
        )
        cls.line = SalesOrderLine.objects.create(
            order=cls.order,
            product=cls.product,
            quantity=Decimal("4"),
            unit_price=Decimal("100"),
        )

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.line.refresh_from_db()
        self.order.refresh_from_db()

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
