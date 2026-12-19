"""بند M-088 — تحويل أمر بيع جزئيًا إلى فاتورة.

قبل الإصلاح كان التحويل يفوتر كل الكميات المتبقية دائمًا (لا واجهة ولا API
لكمية أقل)، فلا يمكن فوترة جزء من بند وترك الباقي في الأمر.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from partners.services import create_customer_with_opening
from retail.models import Product, SalesInvoice, SalesOrder, SalesOrderLine
from retail.services import convert_order_to_invoice
from retail.tests import make_company


class OrderPartialInvoiceTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.today = datetime.date.today()
        self.product_a = Product.objects.create(
            company=self.company,
            name="صنف أ",
            sku="SO-PART-A",
            purchase_price=Decimal("10"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        self.product_b = Product.objects.create(
            company=self.company,
            name="صنف ب",
            sku="SO-PART-B",
            purchase_price=Decimal("20"),
            sale_price=Decimal("200"),
            tax_rate=Decimal("0"),
        )
        self.order = SalesOrder.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="SO-PART-1",
            order_date=self.today,
            status=SalesOrder.Status.CONFIRMED,
        )
        self.line_a = SalesOrderLine.objects.create(
            order=self.order,
            product=self.product_a,
            quantity=Decimal("10"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        self.line_b = SalesOrderLine.objects.create(
            order=self.order,
            product=self.product_b,
            quantity=Decimal("5"),
            unit_price=Decimal("200"),
            tax_rate=Decimal("0"),
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_partial_quantity_leaves_the_rest_on_the_order(self):
        invoice = convert_order_to_invoice(self.order, created_by=self.user, line_quantities={self.line_a.pk: "4"})
        self.assertEqual(invoice.lines.count(), 1)
        line = invoice.lines.get()
        self.assertEqual(line.product_id, self.product_a.pk)
        self.assertEqual(line.quantity, Decimal("4"))
        self.line_a.refresh_from_db()
        self.line_b.refresh_from_db()
        self.assertEqual(self.line_a.invoiced_quantity, Decimal("4"))
        self.assertEqual(self.line_b.invoiced_quantity, Decimal("0"))
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, SalesOrder.Status.CONFIRMED)

        second = convert_order_to_invoice(
            self.order,
            created_by=self.user,
            line_quantities={self.line_a.pk: "6", self.line_b.pk: "5"},
        )
        self.assertEqual(second.lines.count(), 2)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, SalesOrder.Status.INVOICED)

    def test_quantity_over_remaining_is_rejected(self):
        with self.assertRaises(ValueError):
            convert_order_to_invoice(self.order, created_by=self.user, line_quantities={self.line_a.pk: "11"})
        self.line_a.refresh_from_db()
        self.assertEqual(self.line_a.invoiced_quantity, Decimal("0"))

    def test_line_of_another_order_is_rejected(self):
        other = SalesOrder.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="SO-PART-2",
            order_date=self.today,
            status=SalesOrder.Status.CONFIRMED,
        )
        other_line = SalesOrderLine.objects.create(
            order=other,
            product=self.product_a,
            quantity=Decimal("3"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        with self.assertRaises(ValueError):
            convert_order_to_invoice(self.order, created_by=self.user, line_quantities={other_line.pk: "1"})
        self.assertFalse(SalesInvoice.objects.filter(sales_order=self.order).exists())

    def test_api_accepts_partial_lines(self):
        response = self.client.post(
            f"/api/retail/orders/{self.order.pk}/convert_to_invoice/",
            {"lines": [{"order_line": self.line_b.pk, "quantity": "2"}]},
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.content)
        invoice = SalesInvoice.objects.get(pk=response.json()["id"])
        self.assertEqual(invoice.lines.get().quantity, Decimal("2"))
        self.line_b.refresh_from_db()
        self.assertEqual(self.line_b.invoiced_quantity, Decimal("2"))
