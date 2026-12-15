"""إلغاء فاتورة معتمدة يحرر حجز كميات أمر البيع.

convert_order_to_invoice يرفع invoiced_quantity على بند الأمر (حجز حتى لا
تُفوتر الكمية مرتين). الإلغاء كان يغيّر الحالة فقط، فيبقى الأمر «مفوترًا
بالكامل» ولا يمكن إصدار فاتورة بديلة عن الكمية نفسها.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from partners.services import create_customer_with_opening
from retail.models import Product, SalesOrder, SalesOrderLine, SalesInvoice, Stock
from retail.services import (
    approve_sales_invoice,
    cancel_approved_sales_invoice,
    compute_order_totals,
    convert_order_to_invoice,
    submit_sales_invoice,
)
from retail.tests import make_approver, make_company


class CancelApprovedInvoiceReleasesOrderTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.approver = make_approver(self.company, self.branch)
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="CANCEL-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        Stock.objects.create(company=self.company, branch=self.branch, product=self.product, quantity=Decimal("50"))
        self.today = datetime.date.today()

    def _order(self, quantity="5"):
        order = SalesOrder.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="SO-CANCEL-1",
            order_date=self.today,
            status=SalesOrder.Status.CONFIRMED,
        )
        SalesOrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=Decimal(quantity),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        compute_order_totals(order)
        order.save(update_fields=["subtotal", "discount_total", "tax_total", "total"])
        return order

    def test_cancel_releases_reserved_quantity_for_replacement_invoice(self):
        order = self._order("5")
        invoice = convert_order_to_invoice(order, created_by=self.user)
        order.refresh_from_db()
        self.assertEqual(order.lines.get().invoiced_quantity, Decimal("5"))
        submit_sales_invoice(invoice, user=self.user)
        approve_sales_invoice(invoice, user=self.approver)

        cancel_approved_sales_invoice(invoice, user=self.approver, reason="بضاعة غير متوفرة")
        order.refresh_from_db()
        self.assertEqual(invoice.status, SalesInvoice.Status.CANCELLED)
        self.assertEqual(order.lines.get().invoiced_quantity, Decimal("0"))

        replacement = convert_order_to_invoice(order, created_by=self.user)
        self.assertEqual(replacement.lines.get().quantity, Decimal("5"))
        self.assertNotEqual(replacement.pk, invoice.pk)
        order.refresh_from_db()
        self.assertEqual(order.lines.get().invoiced_quantity, Decimal("5"))
