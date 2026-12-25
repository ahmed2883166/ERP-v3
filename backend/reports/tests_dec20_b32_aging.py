"""بند ٣٢: الشيك الوارد المؤجل المستلَم يسدّد الفاتورة في الأعمار."""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase

from accounting.models import JournalLine
from accounting.services import EFFECTIVE_STATUSES, accounting_settings, get_account
from core.services import create_fiscal_year
from modules.tests import make_company
from partners.services import create_customer_with_opening
from reports.services import ar_aging
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, SalesInvoiceLine
from retail.services import post_sales_invoice
from treasury.models import TreasuryAccount

from cheques.models import Cheque
from cheques.services import bounce_cheque, create_cheque

NOTES = "1120"


class PostDatedReceivedAgingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.user = make_company()
        cls.today = datetime.date.today()
        create_fiscal_year(cls.company, cls.today.year)
        create_fiscal_year(cls.company, cls.today.year + 1)
        cls.company.post_dated_cheques_enabled = True
        cls.company.save(update_fields=["post_dated_cheques_enabled"])
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="بنك أعمار ٣٢",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            opening_balance=Decimal("50000"),
            current_balance=Decimal("50000"),
        )
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل أعمار ٣٢", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف أعمار ٣٢",
            sku="P-B32A",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("500"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="b32a",
        )
        settings_row = accounting_settings(cls.company)
        settings_row.notes_receivable_account = get_account(cls.company, NOTES)
        settings_row.save(update_fields=["notes_receivable_account"])

    def _balance(self, code):
        account = get_account(self.company, code)
        agg = JournalLine.objects.filter(account=account, entry__status__in=EFFECTIVE_STATUSES).aggregate(
            debit=Sum("debit"), credit=Sum("credit")
        )
        return (agg["debit"] or Decimal("0")) - (agg["credit"] or Decimal("0"))

    def _invoice(self, number="SI-B32A"):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number=number,
            invoice_date=self.today - datetime.timedelta(days=20),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("100"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(invoice, created_by=self.user)
        invoice.refresh_from_db()
        return invoice

    def _received(self, number="CH-B32A"):
        return create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            allocate_to_balance=True,
            cheque_number=number,
            bank_name="بنك مصر",
            amount=Decimal("10000"),
            issue_date=self.today,
            due_date=self.today + datetime.timedelta(days=30),
            customer=self.customer,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )

    def test_received_post_dated_cheque_settles_the_invoice_in_aging(self):
        self._invoice()
        self.assertEqual(Decimal(ar_aging(self.company, self.today)["total"]), Decimal("10000.00"))

        self._received()
        after = ar_aging(self.company, self.today)
        # الأعمار تقول صفر، و1100 في الدفتر صفر كذلك — الرقمان متطابقان.
        self.assertEqual(Decimal(after["total"]), Decimal("0.00"))
        self.assertEqual(self._balance("1100"), Decimal("0"))
        self.assertEqual(self._balance(NOTES), Decimal("10000"))

    def test_bounced_cheque_reopens_the_invoice_in_aging(self):
        self._invoice("SI-B32A-B")
        cheque = self._received("CH-B32A-B")
        self.assertEqual(Decimal(ar_aging(self.company, self.today)["total"]), Decimal("0.00"))

        bounce_cheque(cheque, user=self.user, reason="رصيد غير كافٍ")
        reopened = ar_aging(self.company, self.today)
        self.assertEqual(Decimal(reopened["total"]), Decimal("10000.00"))
        self.assertEqual(self._balance("1100"), Decimal("10000"))
