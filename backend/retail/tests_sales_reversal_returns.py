"""سياسة عكس فاتورة بيع لها مرتجعات: بلا مرتجع مسموح، مسودة مرفوضة،
مرحّل مرفوض مباشرةً وله مسار مرتبط يصفّر 1200/1210/5000 و1100."""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import effective_journal_lines
from retail.costing import receive_stock
from retail.models import Product, SalesReturn, SalesReturnLine, Stock
from retail.services import (
    post_sales_invoice,
    post_sales_return,
    reverse_sales_invoice,
    reverse_sales_invoice_and_returns,
)
from retail.tests import make_company
from partners.services import create_customer_with_opening


def gl(company, code):
    lines = effective_journal_lines(company).filter(account__code=code)
    return sum((row.debit - row.credit for row in lines), Decimal("0"))


class SalesReversalReturnsTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="REV-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="rev-1",
        )

    def _invoice(self, qty="10"):
        from retail.models import SalesInvoice, SalesInvoiceLine

        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number=f"INV-{qty}",
            invoice_date=datetime.date.today(),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal(qty),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        return post_sales_invoice(invoice, created_by=self.user)

    def _return(self, invoice, qty="2"):
        ret = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=invoice,
            number=f"SR-{qty}-{invoice.pk}",
            return_date=datetime.date.today(),
        )
        SalesReturnLine.objects.create(
            sales_return=ret,
            product=self.product,
            invoice_line=invoice.lines.get(),
            quantity=Decimal(qty),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        return ret

    def test_no_returns_reversal_allowed(self):
        invoice = self._invoice()
        reverse_sales_invoice(invoice, created_by=self.user)
        self.assertEqual(Stock.objects.get(branch=self.branch, product=self.product).quantity, Decimal("10"))
        for code in ("1100", "1200", "4000", "5000"):
            self.assertEqual(gl(self.company, code), Decimal("0"))

    def test_draft_return_blocks_reversal(self):
        invoice = self._invoice()
        self._return(invoice)
        with self.assertRaisesMessage(ValueError, "مرتجع مسودة"):
            reverse_sales_invoice(invoice, created_by=self.user)
        with self.assertRaisesMessage(ValueError, "مرتجع مسودة"):
            reverse_sales_invoice_and_returns(invoice, created_by=self.user)

    def test_posted_return_refused_direct_linked_path_reconciles(self):
        invoice = self._invoice()
        ret = self._return(invoice)
        post_sales_return(ret, created_by=self.user)
        with self.assertRaisesMessage(ValueError, "مرتجع مرحّل"):
            reverse_sales_invoice(invoice, created_by=self.user)
        reverse_sales_invoice_and_returns(invoice, created_by=self.user)
        self.assertEqual(Stock.objects.get(branch=self.branch, product=self.product).quantity, Decimal("10"))
        for code in ("1100", "1200", "4000", "5000"):
            self.assertEqual(gl(self.company, code), Decimal("0"), code)
