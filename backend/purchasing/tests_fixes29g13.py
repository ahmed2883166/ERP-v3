"""fixes29 G13: مرتجع شراء عُكس قيده مباشرة لا يخصم من رصيد المورد."""

from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from accounting.models import JournalEntry
from partners.services import create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseReturn
from purchasing.services import supplier_outstanding
from purchasing.tests import make_company
from reports.services import ap_aging


class ReversedReturnJournalTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.supplier = create_supplier_with_opening(company=self.company, name="مورد", opening_balance=0)
        self.today = timezone.localdate()
        self.invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PI-G13",
            invoice_date=self.today,
            total=Decimal("10000"),
            status=PurchaseInvoice.Status.POSTED,
        )

    def _return(self, number, total, journal_status, linked=True):
        journal = JournalEntry.objects.create(
            company=self.company,
            branch=self.branch,
            number=f"JE-{number}",
            entry_date=self.today,
            status=journal_status,
        )
        return PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_invoice=self.invoice if linked else None,
            number=number,
            return_date=self.today,
            total=Decimal(total),
            status=PurchaseReturn.Status.POSTED,
            journal_entry=journal,
        )

    def test_reversed_journal_return_excluded(self):
        self._return("PR-G13-A", "2000", JournalEntry.Status.REVERSED)
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("10000.00"))
        aging = ap_aging(self.company, self.today)
        self.assertEqual(aging["total"], "10000.00")

    def test_posted_journal_return_still_deducts(self):
        self._return("PR-G13-B", "2000", JournalEntry.Status.POSTED)
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("8000.00"))

    def test_reversed_unlinked_return_excluded(self):
        self._return("PR-G13-C", "2000", JournalEntry.Status.REVERSED, linked=False)
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("10000.00"))
        aging = ap_aging(self.company, self.today)
        self.assertEqual(aging["total"], "10000.00")
