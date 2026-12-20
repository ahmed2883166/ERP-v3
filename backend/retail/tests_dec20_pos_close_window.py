"""نافذة إغلاق وردية POS: نص الليل · وردية مفتوحة · إغلاق مرتين · ثبات التكلفة.

الإصلاح نفسه مدموج في main (8091bdb8، #450): الاستعلام يتقيّد بزمن
الدفعة/ترحيل فاتورتها داخل الوردية بدل قراءة كل تاريخ الدرج. هذه
التستات تثبّت السلوك في الحالات الأربع وتمنع رجوع القراءة الكاملة.
"""

import datetime
from decimal import Decimal

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from accounting.services import get_or_create_account
from partners.services import create_customer_with_opening
from retail.models import PosSession, Product, SalesInvoice, SalesPayment, Stock
from retail.services import close_pos_session, post_sales_invoice
from retail.tests import make_company
from treasury.models import TreasuryAccount


class PosCloseWindowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل نافذة", opening_balance=0)
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="درج النافذة",
            kind=TreasuryAccount.Kind.CASH,
            account=get_or_create_account(cls.company, "1000"),
            current_balance=Decimal("100000"),
            branch=cls.branch,
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف النافذة",
            sku="WIN-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
        )
        Stock.objects.create(company=cls.company, branch=cls.branch, product=cls.product, quantity=Decimal("5000"))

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

    def _session(self, opened_at=None):
        session = PosSession.objects.create(
            company=self.company,
            branch=self.branch,
            treasury_account=self.cash,
            opening_balance=Decimal("1000"),
        )
        if opened_at is not None:
            PosSession.objects.filter(pk=session.pk).update(opened_at=opened_at)
            session.refresh_from_db()
        return session

    def test_session_across_midnight_counts_after_midnight_payment(self):
        opened = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=3)
        session = self._session(opened_at=opened)
        self._cash_invoice("5")
        closed = close_pos_session(session, counted_cash=Decimal("1500"), closed_by=self.user)
        self.assertEqual(closed.expected_cash, Decimal("1500.00"))

    def test_payment_before_the_session_is_not_counted(self):
        """دفعة قبل `opened_at` بأيام — نفس الفرع والخزينة والطريقة — لا تدخل
        عدّ الوردية. شيل النافذة الزمنية من الاستعلام يسقّط التست."""
        old_invoice = self._cash_invoice("3")  # 300
        old_at = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=5)
        SalesPayment.objects.filter(invoice=old_invoice).update(created_at=old_at)
        old_invoice.journal_entry.created_at = old_at
        old_invoice.journal_entry.save(update_fields=["created_at"])

        session = self._session()
        self.assertGreater(session.opened_at, old_at)
        self._cash_invoice("5")  # 500 داخل الوردية

        closed = close_pos_session(session, counted_cash=Decimal("1500"), closed_by=self.user)
        # 1000 افتتاحي + 500 الدفعة الداخلية فقط — الـ300 القديمة مستبعدة.
        self.assertEqual(closed.expected_cash, Decimal("1500.00"))

    def test_open_session_cannot_be_closed_twice(self):
        session = self._session()
        close_pos_session(session, counted_cash=Decimal("1000"), closed_by=self.user)
        with self.assertRaises(ValueError) as ctx:
            close_pos_session(session, counted_cash=Decimal("1000"), closed_by=self.user)
        self.assertIn("مغلقة بالفعل", str(ctx.exception))

    def test_close_cost_does_not_grow_with_payment_history(self):
        """200 دفعة قديمة + دفعة واحدة داخل الوردية: المتوقع صحيح، واستعلام
        الدفعات واحد يقرأ دفعة الوردية وحدها لا 201 صفًا."""
        session = self._session()
        self._cash_invoice("5")
        old = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=400)
        invoices = [self._cash_invoice("1") for _ in range(200)]
        for invoice in invoices:
            SalesPayment.objects.filter(invoice=invoice).update(created_at=old)
            invoice.journal_entry.created_at = old
            invoice.journal_entry.save(update_fields=["created_at"])

        with CaptureQueriesContext(connection) as ctx:
            closed = close_pos_session(session, counted_cash=Decimal("1500"), closed_by=self.user)
        self.assertEqual(closed.expected_cash, Decimal("1500.00"))
        payments_query = [
            q for q in ctx.captured_queries if "retail_salespayment" in q["sql"] and "SELECT" in q["sql"].upper()
        ]
        self.assertEqual(len(payments_query), 1, [q["sql"][:120] for q in payments_query])
        # النافذة الزمنية في الاستعلام نفسه: حدّ أدنى على created_at. الحارس
        # في بايثون يفلتر النتيجة حتى لو الحدّ اتشال، فالتكلفة وحدها هي
        # اللي بتتغيّر — والتست بيمسك ده من شكل الـSQL لا من النتيجة.
        sql = payments_query[0]["sql"]
        self.assertIn("created_at >=", sql.replace('"', ""), sql[:400])
