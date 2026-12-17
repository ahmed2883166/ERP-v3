"""مراجعة 14/12 — الدفعة 5: حد الائتمان بعد خصم المنبع، وأمر مسودة لا يُفوتر."""

import datetime
from decimal import Decimal

from django.test import TestCase

from partners.services import create_customer_with_opening
from retail.models import Product, SalesInvoice, SalesOrder, SalesOrderLine
from retail.services import check_credit_limit, convert_order_to_invoice
from retail.tests import make_company


class CreditLimitWithholdingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل حد", opening_balance=Decimal("0"))
        cls.customer.credit_limit = Decimal("950")
        cls.customer.save(update_fields=["credit_limit"])

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.customer.refresh_from_db()

    def _invoice(self, total="1000", wht="100"):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="SI-WHT",
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            total=Decimal(total),
            wht_amount=Decimal(wht),
        )
        return invoice

    def test_withholding_is_not_counted_against_the_limit(self):
        # إجمالي 1000 وخصم منبع 100: المستحق الفعلي 900 داخل الحد 950.
        invoice = self._invoice()
        check_credit_limit(invoice)  # لا يرفع

    def test_plain_invoice_over_the_limit_is_still_refused(self):
        invoice = self._invoice(total="951", wht="0")
        with self.assertRaisesMessage(ValueError, "تجاوز حد الائتمان"):
            check_credit_limit(invoice)


class DraftOrderInvoiceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل أمر", opening_balance=Decimal("0"))
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف أمر",
            sku="SO-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
        )

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.customer.refresh_from_db()
        self.product.refresh_from_db()

    def _order(self, status):
        order = SalesOrder.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number=f"SO-{status}",
            order_date=self.today,
            status=status,
        )
        SalesOrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=Decimal("2"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        return order

    def test_draft_order_cannot_be_invoiced(self):
        order = self._order(SalesOrder.Status.DRAFT)
        with self.assertRaisesMessage(ValueError, "أمر بيع مسودة"):
            convert_order_to_invoice(order, created_by=self.user)

    def test_confirmed_order_can_be_invoiced(self):
        order = self._order(SalesOrder.Status.CONFIRMED)
        invoice = convert_order_to_invoice(order, created_by=self.user)
        self.assertEqual(invoice.status, SalesInvoice.Status.DRAFT)
