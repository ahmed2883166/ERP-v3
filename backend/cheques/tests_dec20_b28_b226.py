"""بند ٢٨: الاستبدال يحفظ amount_fc · بند ٢٢٦: الأصل المستبدَل خارج الأعمار."""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from core.services import create_fiscal_year
from modules.tests import make_company
from partners.models import Supplier
from treasury.models import TreasuryAccount

from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
from purchasing.services import post_purchase_invoice
from retail.costing import receive_stock
from retail.models import Product

from .models import Cheque, ChequeAllocation
from .services import bounce_cheque, cheque_aging, create_cheque, replace_cheque


class ReplacementAllocationAndAgingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.user = make_company()
        cls.today = datetime.date.today()
        create_fiscal_year(cls.company, cls.today.year)
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="بنك بند ٢٨",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            opening_balance=Decimal("100000"),
            current_balance=Decimal("100000"),
        )
        cls.supplier = Supplier.objects.create(
            company=cls.company, name="مورّد بند ٢٨", opening_balance=Decimal("10000")
        )

    def _cheque(self, number="CH-B28", amount="10000"):
        return create_cheque(
            company=self.company,
            kind=Cheque.Kind.ISSUED,
            cheque_number=number,
            bank_name="بنك مصر",
            amount=Decimal(amount),
            issue_date=self.today - datetime.timedelta(days=10),
            due_date=self.today - datetime.timedelta(days=5),
            supplier=self.supplier,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )

    def test_replacement_copies_the_foreign_allocation_amount(self):
        product = Product.objects.create(
            company=self.company,
            name="صنف بند ٢٨",
            sku="P-B28",
            purchase_price=Decimal("100"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("200"),
            unit_cost=Decimal("100"),
            source_type="test",
            source_id="b28",
        )
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PI-B28",
            invoice_date=self.today - datetime.timedelta(days=20),
            status=PurchaseInvoice.Status.DRAFT,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=product,
            quantity=Decimal("100"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        cheque = self._cheque()
        ChequeAllocation.objects.create(
            cheque=cheque,
            invoice_id=invoice.pk,
            amount=Decimal("10000"),
            amount_fc=Decimal("500"),
        )
        bounce_cheque(cheque, user=self.user, reason="رصيد غير كافٍ")
        replacement = replace_cheque(
            cheque,
            cheque_number="CH-B28-R",
            amount=Decimal("10000"),
            issue_date=self.today,
            due_date=self.today + datetime.timedelta(days=10),
            user=self.user,
        )
        row = replacement.allocations.get()
        self.assertEqual(row.amount, Decimal("10000.00"))
        self.assertEqual(row.amount_fc, Decimal("500.00"))

    def test_aging_counts_only_the_replacement_after_substitution(self):
        cheque = self._cheque(number="CH-B28-A")
        bounce_cheque(cheque, user=self.user, reason="رصيد غير كافٍ")
        # المرتد بلا بديل يبقى في الأعمار (ورقة لم تُسدَّد).
        before = cheque_aging(self.company, as_of_date=self.today)
        self.assertEqual(before["grand_total"], Decimal("10000"))
        self.assertEqual(before["open_count"], 1)

        replacement = replace_cheque(
            cheque,
            cheque_number="CH-B28-A-R",
            amount=Decimal("10000"),
            issue_date=self.today,
            due_date=self.today + datetime.timedelta(days=10),
            user=self.user,
        )
        after = cheque_aging(self.company, as_of_date=self.today)
        # واحد فقط في التقرير: البديل — لا الأصل والبديل معًا.
        self.assertEqual(after["grand_total"], Decimal("10000"))
        self.assertEqual(after["open_count"], 1)
        counted = Cheque.objects.filter(pk__in=[cheque.pk, replacement.pk])
        self.assertEqual(counted.count(), 2)
