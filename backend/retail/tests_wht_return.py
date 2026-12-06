"""BUG-018: مرتجع مبيعات بخصم منبع يعكس 1140 ويرد الصافي فقط."""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import effective_journal_lines
from partners.services import create_customer_with_opening
from purchasing.tests import make_company
from retail.models import Product, SalesInvoice, SalesInvoiceLine, SalesReturn, SalesReturnLine
from retail.services import post_sales_invoice, post_sales_return


class SalesReturnWhtTests(TestCase):
    def test_return_reverses_wht_receivable(self):
        company, branch, user = make_company()
        customer = create_customer_with_opening(company=company, name="عميل", opening_balance=0)
        product = Product.objects.create(
            company=company,
            name="خدمة",
            sku="SVC-WHT",
            purchase_price=Decimal("0"),
            sale_price=Decimal("1000"),
            cost_method="FIFO",
            is_service=True,
        )
        invoice = SalesInvoice.objects.create(
            company=company,
            branch=branch,
            customer=customer,
            number="INV-WHT",
            invoice_date=datetime.date.today(),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
            wht_rate=Decimal("3"),
        )
        line = SalesInvoiceLine.objects.create(
            invoice=invoice, product=product, quantity=Decimal("1"), unit_price=Decimal("1000"), tax_rate=Decimal("0")
        )
        post_sales_invoice(invoice, created_by=user)
        sales_return = SalesReturn.objects.create(
            company=company,
            branch=branch,
            customer=customer,
            sales_invoice=invoice,
            number="SR-WHT",
            return_date=datetime.date.today(),
        )
        SalesReturnLine.objects.create(
            sales_return=sales_return,
            product=product,
            invoice_line=line,
            quantity=Decimal("1"),
            unit_price=Decimal("1000"),
            tax_rate=Decimal("0"),
        )
        post_sales_return(sales_return, created_by=user)

        def gl(code):
            lines = effective_journal_lines(company).filter(account__code=code)
            return sum((row.debit - row.credit for row in lines), Decimal("0"))

        # العميل وخصم المنبع والإيراد كلها صفر بعد المرتجع الكامل.
        self.assertEqual(gl("1100"), Decimal("0"))
        self.assertEqual(gl("1140"), Decimal("0"))
        self.assertEqual(gl("4000"), Decimal("0"))
