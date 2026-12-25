"""بند ١٨٢ — المسار الخامس: كشف المورّد التاريخي يرى الاستهلاك قبل عكسه."""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, post_journal, reverse_journal
from partners.services import create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine, SupplierAdvance, SupplierAdvanceConsumption
from reports.services import partner_statement
from retail.costing import receive_stock
from retail.models import Product
from retail.tests import make_company
from treasury.models import TreasuryAccount

DAY0 = datetime.date.today() - datetime.timedelta(days=30)
DAY1 = datetime.date.today() - datetime.timedelta(days=10)
TODAY = datetime.date.today()


class SupplierStatementConsumptionHistoryTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد كشف ١٨٢", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف كشف ١٨٢",
            sku="P-ST182",
            purchase_price=Decimal("100"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("5000"),
            unit_cost=Decimal("100"),
            source_type="test",
            source_id="st182",
        )
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك كشف ١٨٢",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            opening_balance=Decimal("500000"),
            current_balance=Decimal("500000"),
        )
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PI-ST182",
            invoice_date=DAY0,
            status=PurchaseInvoice.Status.DRAFT,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("1000"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        from purchasing.services import post_purchase_invoice

        post_purchase_invoice(invoice, user=self.user)
        self.invoice = invoice

    def test_statement_before_reversal_still_shows_the_consumption(self):
        advance = SupplierAdvance.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.bank,
            advance_date=DAY0,
            amount=Decimal("60000"),
            status=SupplierAdvance.Status.PARTIALLY_CONSUMED,
        )
        entry = post_journal(
            company=self.company,
            entry_date=DAY1,
            description="استهلاك دفعة مقدمة",
            lines=[
                {"account": get_account(self.company, "2000"), "debit": Decimal("60000"), "credit": Decimal("0")},
                {"account": get_account(self.company, "2140"), "debit": Decimal("0"), "credit": Decimal("60000")},
            ],
            created_by=self.user,
        )
        SupplierAdvanceConsumption.objects.create(
            advance=advance,
            invoice=self.invoice,
            amount=Decimal("60000"),
            consumption_date=DAY1,
            journal_entry=entry,
        )
        before = partner_statement(self.company, "supplier", self.supplier, DAY0, TODAY - datetime.timedelta(days=1))
        labels = str(before["lines"])
        self.assertIn("استهلاك دفعة مقدمة", labels)
        self.assertEqual(Decimal(str(before["closing_balance"])), Decimal("40000.00"))

        # تاريخ العكس مثبَّت صراحةً — نفس سبب b181: افتراضي `clock_today()`
        # بتوقيت القاهرة يقدر يسبق `date.today()` بتوقيت الـrunner بساعات.
        reverse_journal(entry, created_by=self.user, entry_date=TODAY)
        # كشف فترته (قبل تاريخ العكس) لا يتغيّر بعد العكس.
        after_reversal = partner_statement(
            self.company, "supplier", self.supplier, DAY0, TODAY - datetime.timedelta(days=1)
        )
        self.assertIn("استهلاك دفعة مقدمة", str(after_reversal["lines"]))
        self.assertEqual(Decimal(str(after_reversal["closing_balance"])), Decimal("40000.00"))
        # ومن تاريخ العكس: الاستهلاك سقط، فالذمة ترجع 100,000.
        self.assertEqual(
            Decimal(str(partner_statement(self.company, "supplier", self.supplier, DAY0, TODAY)["closing_balance"])),
            Decimal("100000.00"),
        )
