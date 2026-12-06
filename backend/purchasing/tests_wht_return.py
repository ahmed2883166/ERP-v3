"""BUG-019: مرتجع شراء محلي بخصم منبع يعكس 2130 والذمة بالصافي."""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import effective_journal_lines
from partners.services import create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine, PurchaseReturn, PurchaseReturnLine
from purchasing.services import post_purchase_invoice, post_purchase_return
from purchasing.tests import make_company
from retail.models import Product


class PurchaseReturnWhtTests(TestCase):
    def test_return_reverses_wht_payable(self):
        company, branch, user = make_company()
        supplier = create_supplier_with_opening(company=company, name="مورّد", opening_balance=0)
        product = Product.objects.create(
            company=company,
            name="صنف",
            sku="WHT-RET",
            purchase_price=Decimal("1000"),
            sale_price=Decimal("1500"),
            cost_method="FIFO",
        )
        invoice = PurchaseInvoice.objects.create(
            company=company,
            branch=branch,
            supplier=supplier,
            number="PI-WHT",
            invoice_date=datetime.date.today(),
            wht_rate=Decimal("3"),
        )
        line = PurchaseInvoiceLine.objects.create(
            invoice=invoice, product=product, quantity=Decimal("1"), unit_cost=Decimal("1000"), tax_rate=Decimal("0")
        )
        post_purchase_invoice(invoice, user=user)
        pr = PurchaseReturn.objects.create(
            company=company,
            branch=branch,
            supplier=supplier,
            purchase_invoice=invoice,
            number="PR-WHT",
            return_date=datetime.date.today(),
        )
        PurchaseReturnLine.objects.create(
            purchase_return=pr,
            product=product,
            invoice_line=line,
            quantity=Decimal("1"),
            unit_cost=Decimal("1000"),
            tax_rate=Decimal("0"),
        )
        post_purchase_return(pr, user=user)

        def gl(code):
            lines = effective_journal_lines(company).filter(account__code=code)
            return sum((row.debit - row.credit for row in lines), Decimal("0"))

        self.assertEqual(gl("2000"), Decimal("0"))
        self.assertEqual(gl("2130"), Decimal("0"))
        self.assertEqual(gl("1200"), Decimal("0"))
