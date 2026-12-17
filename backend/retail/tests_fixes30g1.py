"""fixes30 G1: مرتجع عميل عُكس قيده مباشرة لا يخصم من رصيد العميل."""

from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from accounting.models import JournalEntry, JournalLine
from accounting.services import effective_journal_lines, get_account
from partners.services import create_customer_with_opening
from purchasing.tests import make_company
from reports.services import ar_aging
from retail.models import SalesInvoice, SalesReturn
from retail.services import (
    customer_outstanding,
    invoice_remaining_for_allocation,
    sales_invoice_payment_map,
)


class ReversedCustomerReturnJournalTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        cls.today = timezone.localdate()
        cls.invoice = SalesInvoice.objects.create(
            company=cls.company,
            branch=cls.branch,
            customer=cls.customer,
            number="SI-G30",
            invoice_date=cls.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            total=Decimal("10000"),
            status=SalesInvoice.Status.POSTED,
        )
        cls._journal(
            cls, "JE-SI-G30", JournalEntry.Status.POSTED, debit_code="1100", credit_code="4000", amount="10000"
        )

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.customer.refresh_from_db()
        self.invoice.refresh_from_db()

    def _journal(self, number, status, *, debit_code, credit_code, amount):
        journal = JournalEntry.objects.create(
            company=self.company,
            branch=self.branch,
            number=number,
            entry_date=self.today,
            status=status,
        )
        JournalLine.objects.create(
            entry=journal,
            account=get_account(self.company, debit_code),
            debit=Decimal(amount),
            credit=Decimal("0"),
        )
        JournalLine.objects.create(
            entry=journal,
            account=get_account(self.company, credit_code),
            debit=Decimal("0"),
            credit=Decimal(amount),
        )
        return journal

    def _return(self, number, journal_status, linked=False):
        journal = self._journal(f"JE-{number}", journal_status, debit_code="4000", credit_code="1100", amount="2000")
        if journal_status == JournalEntry.Status.REVERSED:
            # قيد العكس المرحّل يلغي أثر قيد المرتجع في الأستاذ.
            self._journal(
                f"JE-{number}-REV", JournalEntry.Status.POSTED, debit_code="1100", credit_code="4000", amount="2000"
            )
        return SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=self.invoice if linked else None,
            number=number,
            return_date=self.today,
            total=Decimal("2000"),
            status=SalesReturn.Status.POSTED,
            journal_entry=journal,
        )

    def _gl_1100(self):
        lines = effective_journal_lines(self.company).filter(account__code="1100")
        return sum((row.debit - row.credit for row in lines), Decimal("0"))

    def test_reversed_unlinked_return_excluded_everywhere(self):
        self._return("SR-G30-A", JournalEntry.Status.REVERSED)
        self.assertEqual(self._gl_1100(), Decimal("10000"))
        self.assertEqual(customer_outstanding(self.company, self.customer), Decimal("10000.00"))
        aging = ar_aging(self.company, self.today)
        self.assertEqual(aging["total"], "10000.00")
        payment_map = sales_invoice_payment_map(self.company, [self.invoice])
        self.assertEqual(payment_map[self.invoice.pk]["remaining_amount"], Decimal("10000.00"))

    def test_reversed_linked_return_excluded_from_allocation(self):
        self._return("SR-G30-B", JournalEntry.Status.REVERSED, linked=True)
        self.assertEqual(customer_outstanding(self.company, self.customer), Decimal("10000.00"))
        self.assertEqual(invoice_remaining_for_allocation(self.company, self.invoice), Decimal("10000.00"))
        payment_map = sales_invoice_payment_map(self.company, [self.invoice])
        self.assertEqual(payment_map[self.invoice.pk]["remaining_amount"], Decimal("10000.00"))

    def test_posted_journal_return_still_deducts(self):
        self._return("SR-G30-C", JournalEntry.Status.POSTED)
        self.assertEqual(self._gl_1100(), Decimal("8000"))
        self.assertEqual(customer_outstanding(self.company, self.customer), Decimal("8000.00"))
        aging = ar_aging(self.company, self.today)
        self.assertEqual(aging["total"], "8000.00")
