"""بند ١٨١: إعادة تقييم عُكست لاحقًا لا تمحو أعمار شهرها."""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import reverse_journal
from core.services import get_or_create_currency
from currency.models import ExchangeRate, FxInvoiceRevaluation
from currency.services import revalue_open_invoices
from currency.tests import make_company
from partners.services import create_customer_with_opening
from reports.services import ar_aging
from retail.models import Product, SalesInvoice, SalesInvoiceLine
from retail.services import post_sales_invoice

DAY0 = datetime.date.today() - datetime.timedelta(days=3)
DAY1 = datetime.date.today() - datetime.timedelta(days=2)
TODAY = datetime.date.today()


class ReversedRevaluationAgingTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.usd = get_or_create_currency("USD")
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=DAY0, rate=Decimal("40"))
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=DAY1, rate=Decimal("42"))
        self.customer = create_customer_with_opening(company=self.company, name="عميل ١٨١", opening_balance=0)
        self.service = Product.objects.create(
            company=self.company,
            name="خدمة ١٨١",
            sku="SVC-B181",
            purchase_price=Decimal("0"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
            is_service=True,
        )
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="S-B181",
            invoice_date=DAY0,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
            currency=self.usd,
            exchange_rate=Decimal("40"),
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.service,
            quantity=Decimal("1"),
            unit_price=Decimal("200"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(invoice, created_by=self.user)

    def test_reversed_revaluation_still_counts_before_its_reversal(self):
        revalue_open_invoices(self.company, self.usd, DAY1, user=self.user)
        self.assertEqual(Decimal(ar_aging(self.company, DAY1)["total"]), Decimal("8400.00"))
        revaluation = FxInvoiceRevaluation.objects.get(company=self.company)
        # تاريخ العكس مثبَّت صراحةً: الافتراضي `clock_today()` بتوقيت القاهرة،
        # وتست بيقارن بـ`date.today()` بتوقيت الـrunner (UTC) — بين ٢٢:٠٠ و٢٤:٠٠
        # UTC اليومين يختلفوا والاختبار يفشل بلا أي عيب في الكود.
        reverse_journal(revaluation.journal_entry, created_by=self.user, entry_date=TODAY)
        # قبل تاريخ العكس: إعادة التقييم كانت فعّالة — الأعمار 8,400 لا 8,000.
        self.assertEqual(Decimal(ar_aging(self.company, DAY1)["total"]), Decimal("8400.00"))
        # من تاريخ العكس: ترجع للقيمة الأصلية.
        self.assertEqual(Decimal(ar_aging(self.company, TODAY)["total"]), Decimal("8000.00"))
