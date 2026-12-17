"""قيد دفعة المورّد: لا يُعكس من شاشة القيود، ويُعكس من مسار الدفعة."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry
from accounting.services import get_account
from partners.services import create_supplier_with_opening
from purchasing.models import PurchaseInvoice, SupplierPayment
from purchasing.services import (
    create_supplier_payment,
    post_purchase_invoice,
    reverse_supplier_payment,
    supplier_outstanding,
)
from purchasing.tests import make_company
from retail.models import Product
from treasury.models import TreasuryAccount


class SupplierPaymentJournalGuardTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=Decimal("10000"),
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="SUP1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            tax_rate=Decimal("0"),
        )
        cls.invoice = cls._post_invoice(
            cls,
        )
        cls.payment = cls._pay(cls, Decimal("500"))

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.cash.refresh_from_db()
        self.product.refresh_from_db()
        self.supplier.refresh_from_db()

    def _post_invoice(self):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PI-GUARD-1",
            invoice_date=self.today,
        )
        invoice.lines.create(
            product=self.product,
            quantity=Decimal("5"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        invoice.refresh_from_db()
        return invoice

    def _pay(self, amount):
        return create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            payment_date=self.today,
            amount=amount,
            user=self.user,
            allocations=[{"invoice": self.invoice.pk, "amount": amount}],
            confirm_negative_treasury=True,
        )

    def test_journal_screen_refuses_supplier_payment_journal(self):
        payment = self.payment
        self.assertEqual(payment.status, SupplierPayment.Status.POSTED)
        entry = payment.treasury_transaction.journal_entry
        self.cash.refresh_from_db()
        cash_before = self.cash.current_balance
        outstanding_before = supplier_outstanding(self.company, self.supplier)

        resp = self.client.post(f"/api/accounting/journals/{entry.pk}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("شاشته", str(resp.data["detail"]))

        payment.refresh_from_db()
        entry.refresh_from_db()
        self.cash.refresh_from_db()
        self.assertEqual(entry.status, JournalEntry.Status.POSTED)
        self.assertEqual(payment.status, SupplierPayment.Status.POSTED)
        self.assertEqual(payment.allocations.count(), 1)
        self.assertEqual(self.cash.current_balance, cash_before)
        self.assertEqual(supplier_outstanding(self.company, self.supplier), outstanding_before)

    def test_reverse_supplier_payment_still_works(self):
        payment = self.payment
        self.cash.refresh_from_db()
        cash_after_payment = self.cash.current_balance
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("0.00"))

        reverse_supplier_payment(payment, user=self.user)

        payment.refresh_from_db()
        self.cash.refresh_from_db()
        self.assertEqual(payment.status, SupplierPayment.Status.REVERSED)
        self.assertIsNotNone(payment.reversal_entry)
        self.assertEqual(payment.treasury_transaction.journal_entry.status, JournalEntry.Status.REVERSED)
        self.assertEqual(self.cash.current_balance, cash_after_payment + Decimal("500"))
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("500.00"))
