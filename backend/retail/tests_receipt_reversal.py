"""عكس إيصال التحصيل: المستند والأستاذ والخزينة يتفقون بعد العكس."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry
from accounting.services import get_account
from partners.services import create_customer_with_opening
from reports.services import ar_aging
from retail.models import CustomerReceipt, Product, ReceiptAllocation, SalesInvoice, Stock
from retail.tests import make_approver, make_company, submit_and_approve_invoice
from treasury.models import TreasuryAccount


class CustomerReceiptReversalTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.approver = make_approver(self.company, self.branch)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.today = datetime.date.today()
        self.ar = get_account(self.company, "1100")
        self.treasury = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="P1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("14"),
        )
        Stock.objects.create(company=self.company, branch=self.branch, product=self.product, quantity=Decimal("5"))
        self.invoice = self._post_invoice()
        self.receipt = self._post_receipt()

    def _post_invoice(self):
        created = self.client.post(
            "/api/retail/invoices/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "payment_method": "CREDIT",
                "invoice_date": str(self.today),
                "lines": [{"product": self.product.pk, "quantity": "5", "price": "100"}],
            },
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.content)
        invoice_id = created.data["id"]
        submit_and_approve_invoice(self.client, invoice_id, self.approver)
        self.client.force_authenticate(user=self.user)
        posted = self.client.post(f"/api/retail/invoices/{invoice_id}/post/", {}, format="json")
        self.assertEqual(posted.status_code, 200, posted.content)
        return SalesInvoice.objects.get(pk=invoice_id)

    def _post_receipt(self):
        created = self.client.post(
            "/api/retail/customer-receipts/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "treasury_account": self.treasury.pk,
                "receipt_date": str(self.today),
                "amount": "570",
                "allocations_input": [{"invoice": self.invoice.pk, "amount": "570"}],
            },
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.content)
        return CustomerReceipt.objects.get(pk=created.data["id"])

    def _ar_ledger(self):
        return sum(
            line.debit - line.credit
            for entry in JournalEntry.objects.filter(company=self.company, status__in=("POSTED", "REVERSED"))
            for line in entry.lines.filter(account=self.ar)
        )

    def _aging_total(self):
        return Decimal(str(ar_aging(self.company, self.today)["total"]))

    def test_reverse_receipt_moves_document_and_ledger_together(self):
        journal = self.receipt.treasury_transaction.journal_entry
        self.assertEqual(self.receipt.status, CustomerReceipt.Status.POSTED)
        self.assertEqual(self._ar_ledger(), Decimal("0.00"))
        self.assertEqual(self._aging_total(), Decimal("0.00"))
        self.treasury.refresh_from_db()
        self.assertEqual(self.treasury.current_balance, Decimal("570.00"))

        resp = self.client.post(f"/api/retail/customer-receipts/{self.receipt.pk}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

        self.receipt.refresh_from_db()
        journal.refresh_from_db()
        self.treasury.refresh_from_db()
        self.assertEqual(self.receipt.status, CustomerReceipt.Status.REVERSED)
        self.assertIsNotNone(self.receipt.reversal_entry)
        self.assertEqual(journal.status, JournalEntry.Status.REVERSED)
        # الذمة والأعمار والخزينة تعود كما كانت قبل التحصيل.
        self.assertEqual(self._ar_ledger(), Decimal("570.00"))
        self.assertEqual(self._aging_total(), Decimal("570.00"))
        self.assertEqual(self.treasury.current_balance, Decimal("0.00"))
        # التخصيص يبقى للسجل، والفاتورة ما زالت مرحّلة.
        self.assertEqual(ReceiptAllocation.objects.filter(receipt=self.receipt).count(), 1)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.status, SalesInvoice.Status.POSTED)

    def test_reverse_receipt_twice_refused(self):
        self.client.post(f"/api/retail/customer-receipts/{self.receipt.pk}/reverse/", {}, format="json")
        resp = self.client.post(f"/api/retail/customer-receipts/{self.receipt.pk}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("معكوس بالفعل", str(resp.data["detail"]))
        self.treasury.refresh_from_db()
        self.assertEqual(self.treasury.current_balance, Decimal("0.00"))

    def test_journal_screen_refuses_receipt_journal(self):
        journal = self.receipt.treasury_transaction.journal_entry
        resp = self.client.post(f"/api/accounting/journals/{journal.pk}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("شاشته", str(resp.data["detail"]))
        journal.refresh_from_db()
        self.receipt.refresh_from_db()
        self.assertEqual(journal.status, JournalEntry.Status.POSTED)
        self.assertEqual(self.receipt.status, CustomerReceipt.Status.POSTED)
        self.assertEqual(self._ar_ledger(), Decimal("0.00"))
