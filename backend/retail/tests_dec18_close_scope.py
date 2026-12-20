"""M-039: إغلاق وردية نقطة البيع لا يمسح تاريخ الدفعات النقدية كله.

قبل الإصلاح كان استعلام الدفعات النقدية في `close_pos_session` بلا حد أدنى
زمني: كل إغلاق يقرأ **كل** دفعات الدرج عبر تاريخ الشركة ثم يفلترها في
بايثون، وبلا فهرس مركب يدعم (خزينة، طريقة، وقت).

الإصلاح: حد أدنى زمني على الدفعة أو على ترحيل فاتورتها داخل الوردية،
وفهرس مركب `(treasury_account, method, created_at)` على SalesPayment.
النطاق المحسوب نفسه لم يتغير: دفعة قديمة لا تُحتسب، وفاتورة مختلطة كُتبت
قبل الوردية ورُحّلت داخلها تُحتسب (تغطيها `tests_dec17_pos_recon`).
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_or_create_account
from partners.services import create_customer_with_opening
from retail.models import PosSession, Product, SalesInvoice, SalesPayment, Stock
from retail.services import close_pos_session, post_sales_invoice
from retail.tests import make_company
from treasury.models import TreasuryAccount


class PosCloseScopeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل إغلاق", opening_balance=0)
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="درج الإغلاق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_or_create_account(cls.company, "1000"),
            current_balance=Decimal("1000"),
            branch=cls.branch,
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف إغلاق",
            sku="CLS-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
        )
        Stock.objects.create(company=cls.company, branch=cls.branch, product=cls.product, quantity=Decimal("50"))

    def _cash_invoice(self, qty="5"):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=datetime.date.today(),
            payment_method=SalesInvoice.PaymentMethod.CASH,
            treasury_account=self.cash,
            status=SalesInvoice.Status.APPROVED,
        )
        invoice.lines.create(
            product=self.product,
            quantity=Decimal(qty),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        return post_sales_invoice(invoice, created_by=self.user)

    def _session(self, opening="1000"):
        return PosSession.objects.create(
            company=self.company,
            branch=self.branch,
            treasury_account=self.cash,
            opening_balance=Decimal(opening),
        )

    def test_sales_payment_has_composite_drawer_index(self):
        """الفهرس المركب موجود على (خزينة، طريقة، وقت)."""
        indexed_fields = [tuple(index.fields) for index in SalesPayment._meta.indexes]
        self.assertIn(("treasury_account", "method", "created_at"), indexed_fields)

    def test_payment_from_a_previous_shift_is_not_counted(self):
        """دفعة قبض قديمة (خارج نافذة الوردية) لا تدخل المتوقع."""
        invoice = self._cash_invoice("5")
        old = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=30)
        SalesPayment.objects.filter(invoice=invoice).update(created_at=old)
        invoice.journal_entry.created_at = old
        invoice.journal_entry.save(update_fields=["created_at"])

        session = self._session()
        closed = close_pos_session(session, counted_cash=Decimal("1000"), closed_by=self.user)

        self.assertEqual(closed.expected_cash, Decimal("1000.00"))

    def test_payment_received_inside_the_shift_is_counted(self):
        """دفعة قبضت داخل الوردية تدخل المتوقع (السلوك الأصلي محفوظ)."""
        session = self._session()
        self._cash_invoice("5")

        closed = close_pos_session(session, counted_cash=Decimal("1500"), closed_by=self.user)

        self.assertEqual(closed.expected_cash, Decimal("1500.00"))

    def test_payment_posted_in_next_shift_is_not_double_counted(self):
        """دفعة قُبضت في وردية أ ورُحّلت فاتورتها في وردية ب: تُحسب مرة واحدة."""
        invoice = self._cash_invoice("5")
        first = self._session()
        close_pos_session(first, counted_cash=Decimal("1500"), closed_by=self.user)

        # وردية تانية: الفاتورة ترحّلت بعد إغلاق الأولى (الدفعة أُنشئت داخلها).
        payment = SalesPayment.objects.get(invoice=invoice)
        payment.created_at = first.opened_at + datetime.timedelta(minutes=5)
        payment.save(update_fields=["created_at"])
        invoice.journal_entry.created_at = first.closed_at + datetime.timedelta(minutes=5)
        invoice.journal_entry.save(update_fields=["created_at"])

        second = self._session()
        closed = close_pos_session(second, counted_cash=Decimal("1000"), closed_by=self.user)

        self.assertEqual(closed.expected_cash, Decimal("1000.00"))
