"""جدول «بماذا سُدِّدت» في تفاصيل فاتورة الشراء يشمل استهلاك الدفعة المقدمة.

فاتورة ٢,٠٠٠ سُدِّدت ١,٠٠٠ استهلاك سلفة + ١,٠٠٠ دفعة خزينة كانت الشاشة
تعرض ١,٠٠٠ فقط: `purchase_invoice_settlements` كان يقرأ تخصيصات الدفعات
وحده ولا يقرأ `SupplierAdvanceConsumption`، مع إن السلفة محسوبة في المسدَّد.
"""

import datetime
from decimal import Decimal

from accounting.services import get_account
from django.test import TestCase
from partners.services import create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
from purchasing.services import (
    create_supplier_advance,
    create_supplier_payment,
    post_purchase_invoice,
    purchase_invoice_settlements,
)
from purchasing.tests import make_approver, make_company
from retail.models import Product
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction

D = Decimal


class SettlementsIncludeAdvanceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.approver = make_approver(cls.company, cls.branch)
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد سلفة", opening_balance=0)
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=D("0"),
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="STL-1",
            purchase_price=D("100"),
            sale_price=D("150"),
            cost_method="FIFO",
        )
        cls.today = datetime.date.today()
        post_treasury_transaction(
            company=cls.company,
            treasury_account=cls.cash,
            kind="RECEIPT",
            amount=D("20000"),
            transaction_date=cls.today,
            description="تمويل الصندوق",
            created_by=cls.user,
        )

    def test_advance_consumption_appears_in_the_settlements_table(self):
        create_supplier_advance(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            amount=D("1000"),
            user=self.user,
        )
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PI-STL-1",
            invoice_date=self.today,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=D("20"),
            unit_cost=D("100"),
            tax_rate=D("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        # السلفة استُهلكت على الفاتورة: المتبقي ١,٠٠٠ — يُسدَّد دفعة خزينة.
        create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            payment_date=self.today,
            amount=D("1000"),
            user=self.user,
        )

        rows = purchase_invoice_settlements(invoice)
        self.assertEqual([row["source"] for row in rows], ["advance", "payment"])
        advance_row = rows[0]
        self.assertEqual(D(advance_row["amount"]), D("1000.00"))
        self.assertTrue(advance_row["number"])
        self.assertEqual(advance_row["date"], str(self.today))
        self.assertEqual(D(rows[1]["amount"]), D("1000.00"))
        # المجموع = إجمالي الفاتورة، فالشاشة تورّي السداد كاملًا.
        self.assertEqual(sum(D(row["amount"]) for row in rows), D("2000.00"))

    def test_void_invoice_without_advance_has_no_advance_rows(self):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PI-STL-2",
            invoice_date=self.today,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=D("5"),
            unit_cost=D("100"),
            tax_rate=D("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        self.assertEqual(purchase_invoice_settlements(invoice), [])
