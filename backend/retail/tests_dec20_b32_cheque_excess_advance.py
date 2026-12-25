"""زيادة الشيك الوارد المؤجل عن المديونية = دفعة مقدمة للعميل."""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase

from accounting.models import JournalLine
from accounting.services import EFFECTIVE_STATUSES, accounting_settings, get_account
from core.services import create_fiscal_year
from modules.tests import make_company
from partners.services import create_customer_with_opening
from reports.services import ar_aging, partner_statement
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, SalesInvoiceLine
from retail.services import customer_outstanding, post_sales_invoice
from treasury.models import TreasuryAccount

from cheques.models import Cheque
from cheques.services import bounce_cheque, create_cheque


class PostDatedChequeExcessTests(TestCase):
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
            name="بنك الزيادة",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            opening_balance=Decimal("50000"),
            current_balance=Decimal("50000"),
        )
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل الزيادة", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف الزيادة",
            sku="P-EX1",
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
            source_id="ex1",
        )
        settings_row = accounting_settings(cls.company)
        settings_row.notes_receivable_account = get_account(cls.company, "1120")
        settings_row.save(update_fields=["notes_receivable_account"])

    def _invoice(self, amount):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="SI-EX1",
            invoice_date=self.today - datetime.timedelta(days=20),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=amount / Decimal("100"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(invoice, created_by=self.user)
        invoice.refresh_from_db()
        return invoice

    def _cheque(self, invoice):
        return create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            cheque_number="CH-EX1",
            bank_name="بنك مصر",
            amount=Decimal("10000"),
            issue_date=self.today,
            due_date=self.today + datetime.timedelta(days=30),
            customer=self.customer,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
            allocations=[{"invoice": invoice.pk, "amount": "10000"}],
        )

    def _gl(self, code):
        account = get_account(self.company, code)
        agg = JournalLine.objects.filter(account=account, entry__status__in=EFFECTIVE_STATUSES).aggregate(
            debit=Sum("debit"), credit=Sum("credit")
        )
        return (agg["debit"] or Decimal("0")) - (agg["credit"] or Decimal("0"))

    def _numbers(self):
        aging = ar_aging(self.company, self.today)
        statement = partner_statement(
            self.company, "customer", self.customer, self.today - datetime.timedelta(days=90), self.today
        )
        return {
            "gl_1100": self._gl("1100"),
            "outstanding": customer_outstanding(self.company, self.customer),
            "aging_net": Decimal(str(aging["net_total"])),
            "advances": Decimal(str(aging["advances"])),
            "statement": Decimal(str(statement["closing_balance"])),
        }

    def test_excess_becomes_a_customer_advance(self):
        invoice = self._invoice(Decimal("6000"))
        self._cheque(invoice)
        numbers = self._numbers()
        # الزيادة 4,000 رصيد لصالح العميل: تظهر دفعة مقدمة، والدفتر والمستحق
        # والأعمار والكشف كلهم -4,000 (دائن) — نفس الرقم مش أربع أرقام.
        self.assertEqual(numbers["advances"], Decimal("4000.00"))
        self.assertEqual(numbers["gl_1100"], Decimal("-4000.00"))
        self.assertEqual(numbers["outstanding"], Decimal("-4000.00"))
        self.assertEqual(numbers["aging_net"], Decimal("-4000.00"))
        self.assertEqual(numbers["statement"], Decimal("-4000.00"))

    def test_advance_is_consumed_by_the_next_invoice(self):
        invoice = self._invoice(Decimal("6000"))
        self._cheque(invoice)
        # فاتورة جديدة 2,500 ⇒ تُستهلك من المقدمة، ويبقى 1,500 رصيدًا لصالحه.
        second = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="SI-EX2",
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=second,
            product=self.product,
            quantity=Decimal("25"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(second, created_by=self.user)
        numbers = self._numbers()
        self.assertEqual(numbers["advances"], Decimal("1500.00"))
        self.assertEqual(numbers["outstanding"], Decimal("-1500.00"))
        self.assertEqual(numbers["gl_1100"], Decimal("-1500.00"))

    def test_bounce_removes_the_advance_and_restores_the_debt(self):
        invoice = self._invoice(Decimal("6000"))
        cheque = self._cheque(invoice)
        bounce_cheque(cheque, user=self.user, reason="رصيد غير كافٍ")
        numbers = self._numbers()
        self.assertEqual(numbers["advances"], Decimal("0.00"))
        self.assertEqual(numbers["outstanding"], Decimal("6000.00"))
        self.assertEqual(numbers["gl_1100"], Decimal("6000.00"))
        self.assertEqual(numbers["aging_net"], Decimal("6000.00"))
