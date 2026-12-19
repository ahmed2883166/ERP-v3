"""بند L-032 — سقف كمية مرتجع الخدمة: التوثيق يقول قيمة والكود كان كمية.

بند الخدمة يُردّ بالمال لا بالوحدات (سقفه قيمة البند — قاعدة الترحيل في
M-094)، لكن حساب «المتبقي للرد» كان يخصم الكمية، فيصير صفرًا بعد أول
مرتجع جزئي ويوهم المستخدم أن البند استُنفد بينما الترحيل يقبل باقي القيمة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from partners.services import create_customer_with_opening
from retail.models import Product, SalesInvoice, SalesInvoiceLine, SalesReturn, SalesReturnLine
from retail.services import remaining_sales_return_line_quantities
from retail.tests import make_company

TODAY = datetime.date.today()


class ServiceReturnRemainingTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.service = Product.objects.create(
            company=self.company,
            name="خدمة نقل",
            sku="L032-SVC",
            purchase_price=Decimal("0"),
            sale_price=Decimal("500"),
            tax_rate=Decimal("0"),
            is_service=True,
        )
        self.invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=TODAY,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.POSTED,
            created_by=self.user,
        )
        self.line = SalesInvoiceLine.objects.create(
            invoice=self.invoice,
            product=self.service,
            quantity=Decimal("1"),
            unit_price=Decimal("500"),
            tax_rate=Decimal("0"),
        )

    def _posted_return(self, amount):
        ret = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=self.invoice,
            return_date=TODAY,
            status=SalesReturn.Status.POSTED,
            created_by=self.user,
        )
        SalesReturnLine.objects.create(
            sales_return=ret,
            product=self.service,
            invoice_line=self.line,
            quantity=Decimal("1"),
            unit_price=Decimal(amount),
            tax_rate=Decimal("0"),
        )
        return ret

    def test_partial_service_return_keeps_line_returnable(self):
        self._posted_return("300")
        remaining = remaining_sales_return_line_quantities([self.invoice])
        self.assertEqual(remaining[self.line.pk], Decimal("1"))

    def test_fully_returned_service_line_is_exhausted(self):
        self._posted_return("500")
        remaining = remaining_sales_return_line_quantities([self.invoice])
        self.assertEqual(remaining[self.line.pk], Decimal("0"))

    def test_over_returned_service_line_is_exhausted(self):
        self._posted_return("500")
        self._posted_return("1")
        remaining = remaining_sales_return_line_quantities([self.invoice])
        self.assertEqual(remaining[self.line.pk], Decimal("0"))
