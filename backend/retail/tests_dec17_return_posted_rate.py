"""مرتجع فاتورة أجنبية يستخدم سعر الصرف الذي رُحّلت به الفاتورة.

حقل exchange_rate على الفاتورة قابل للتعديل بعد الترحيل، وقراءته عند
المرتجع تُقيّم المستند بسعر لم تُقيَّد به الفاتورة: المستند يقول 31,000
والدفتر نقص 30,000، فتنفصل الذمة الفرعية عن الدليل.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import effective_journal_lines
from core.services import get_or_create_currency
from currency.models import ExchangeRate
from partners.services import create_customer_with_opening
from purchasing.tests import make_company
from retail.models import Product, SalesInvoice, SalesInvoiceLine, SalesReturn, SalesReturnLine
from retail.services import post_sales_invoice, post_sales_return

DAY_1 = datetime.date(2026, 5, 4)
DAY_2 = datetime.date(2026, 5, 31)


def gl(company, code):
    rows = effective_journal_lines(company).filter(account__code=code)
    return sum((r.debit - r.credit for r in rows), Decimal("0"))


class ReturnUsesPostedRateTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.usd = get_or_create_currency("USD")
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=DAY_1, rate=Decimal("60"))
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=DAY_2, rate=Decimal("62"))
        self.customer = create_customer_with_opening(company=self.company, name="عميل تصدير", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="بضاعة تصدير",
            sku="EXP-R",
            purchase_price=Decimal("0"),
            sale_price=Decimal("500"),
            cost_method="FIFO",
            is_service=True,
        )
        self.invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="INV-RATE",
            invoice_date=DAY_1,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
            currency=self.usd,
            exchange_rate=Decimal("60"),
        )
        self.line = SalesInvoiceLine.objects.create(
            invoice=self.invoice,
            product=self.product,
            quantity=Decimal("500"),
            unit_price=Decimal("1"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(self.invoice, created_by=self.user)
        self.invoice.refresh_from_db()
        self.assertEqual(gl(self.company, "1100"), Decimal("30000.00"))

    def test_full_return_after_rate_edit_uses_the_posted_rate(self):
        SalesInvoice.objects.filter(pk=self.invoice.pk).update(exchange_rate=Decimal("62"))
        self.invoice.refresh_from_db()

        sales_return = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=self.invoice,
            number="SR-RATE",
            return_date=DAY_2,
        )
        SalesReturnLine.objects.create(
            sales_return=sales_return,
            invoice_line=self.line,
            product=self.product,
            quantity=Decimal("500"),
            unit_price=Decimal("1"),
            tax_rate=Decimal("0"),
        )
        post_sales_return(sales_return, created_by=self.user)
        sales_return.refresh_from_db()

        self.assertEqual(sales_return.total, Decimal("30000.00"))
        self.assertEqual(gl(self.company, "1100"), Decimal("0"))
