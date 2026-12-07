"""fixes14: ترحيل فاتورة المبيعات ذري بالكامل — خطأ في منتصف الترحيل
(بعد خصم المخزون والقيد والخزينة والحالة) لا يترك أي أثر جزئي."""

import datetime
from decimal import Decimal
from unittest import mock

from django.test import TestCase

from accounting.models import JournalEntry
from accounting.services import get_account
from core.services import create_fiscal_year
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, SalesInvoiceLine, Stock, StockMovement
from retail.services import post_sales_invoice
from retail.tests import make_company
from treasury.models import TreasuryAccount


class PostSalesInvoiceAtomicTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        create_fiscal_year(self.company, datetime.date.today().year)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            branch=self.branch,
            current_balance=Decimal("5000"),
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف أ",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
        )
        self.invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            number="INV-ATOMIC-1",
            invoice_date=datetime.date.today(),
            payment_method=SalesInvoice.PaymentMethod.CASH,
            treasury_account=self.cash,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=self.invoice,
            product=self.product,
            quantity=Decimal("10"),
            unit_price=Decimal("100"),
        )

    def test_mid_posting_failure_rolls_back_everything(self):
        movements_before = StockMovement.objects.count()
        journals_before = JournalEntry.objects.filter(company=self.company).count()
        with mock.patch(
            "logistics.services.recognize_waybill_costs_for_invoice",
            side_effect=RuntimeError("خطأ مُحقن بعد الترحيل"),
        ):
            with self.assertRaises(RuntimeError):
                post_sales_invoice(self.invoice, created_by=self.user)
        # لا خصم مخزون ولا حركة ولا قيد ولا تحديث خزينة ولا تغيير حالة.
        stock = Stock.objects.get(company=self.company, branch=self.branch, product=self.product)
        self.assertEqual(stock.quantity, Decimal("10"))
        self.assertEqual(StockMovement.objects.count(), movements_before)
        self.assertEqual(JournalEntry.objects.filter(company=self.company).count(), journals_before)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("5000"))
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.status, SalesInvoice.Status.APPROVED)
        self.assertIsNone(self.invoice.journal_entry_id)
        self.assertEqual(self.invoice.payments.count(), 0)

    def test_posting_still_works_after_rollback(self):
        with mock.patch(
            "logistics.services.recognize_waybill_costs_for_invoice",
            side_effect=RuntimeError("خطأ مُحقن"),
        ):
            with self.assertRaises(RuntimeError):
                post_sales_invoice(self.invoice, created_by=self.user)
        self.invoice.refresh_from_db()
        posted = post_sales_invoice(self.invoice, created_by=self.user)
        self.assertEqual(posted.status, SalesInvoice.Status.POSTED)
        stock = Stock.objects.get(company=self.company, branch=self.branch, product=self.product)
        self.assertEqual(stock.quantity, Decimal("0"))
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("6000"))
