"""بند ٣/٢ من تقرير ١٧ ديسمبر — مرتجع شراء أجنبي ببند فقط.

مرتجع يربط بنوده ببنود فاتورة شراء أجنبية دون ربط رأسه بالفاتورة كان
يُحسب بسعر صرف ١: مدين 2000 يصير 400 (مبلغ الفاتورة بعملتها) بدل
20,000 (قيمته بالأساسي)، فيبقى 19,600 معلّقًا على المورّد في الدفتر.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import effective_journal_lines
from core.services import get_or_create_currency
from currency.models import ExchangeRate
from partners.services import create_supplier_with_opening
from purchasing.models import (
    PurchaseInvoice,
    PurchaseInvoiceLine,
    PurchaseReturn,
    PurchaseReturnLine,
)
from purchasing.services import post_purchase_invoice, post_purchase_return
from purchasing.tests import make_company
from retail.models import Product

DAY = datetime.date(2026, 3, 2)


def gl(company, code):
    lines = effective_journal_lines(company).filter(account__code=code)
    return sum((row.debit - row.credit for row in lines), Decimal("0"))


class ForeignPurchaseReturnLineOnlyTests(TestCase):
    """فاتورة 400 دولار بسعر 50 = 20,000 — مرتجعها الكامل بلا فاتورة على الرأس."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.usd = get_or_create_currency("USD")
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=DAY, rate=Decimal("50"))
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد تصدير", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="بضاعة مستوردة",
            sku="IMP-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("200"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
        )
        self.invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PI-FX",
            invoice_date=DAY,
            status=PurchaseInvoice.Status.DRAFT,
            currency=self.usd,
            exchange_rate=Decimal("50"),
        )
        self.line = PurchaseInvoiceLine.objects.create(
            invoice=self.invoice,
            product=self.product,
            quantity=Decimal("4"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(self.invoice, user=self.user)
        self.invoice.refresh_from_db()

    def test_invoice_books_the_payable_at_the_invoice_rate(self):
        self.assertEqual(self.invoice.total, Decimal("20000.00"))
        self.assertEqual(gl(self.company, "2000"), Decimal("-20000.00"))
        self.assertEqual(gl(self.company, "1200"), Decimal("20000.00"))

    def test_line_only_foreign_return_reduces_the_payable_by_its_base_value(self):
        ret = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            return_date=DAY,
        )
        PurchaseReturnLine.objects.create(
            purchase_return=ret,
            product=self.product,
            invoice_line=self.line,
            quantity=Decimal("4"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_purchase_return(ret, user=self.user)
        ret.refresh_from_db()
        self.assertIsNotNone(ret.journal_entry_id)

        payable = [row for row in ret.journal_entry.lines.all() if row.account.code == "2000"]
        self.assertEqual(len(payable), 1)
        # 400 دولار × 50 = 20,000 — لا 400.
        self.assertEqual(payable[0].debit, Decimal("20000.00"))
        self.assertEqual(payable[0].credit, Decimal("0.00"))

        debits = sum((row.debit for row in ret.journal_entry.lines.all()), Decimal("0"))
        credits = sum((row.credit for row in ret.journal_entry.lines.all()), Decimal("0"))
        self.assertEqual(debits, credits)

        # ارتجاع كامل: 2000 و1200 يعودان صفرًا.
        self.assertEqual(gl(self.company, "2000"), Decimal("0.00"))
        self.assertEqual(gl(self.company, "1200"), Decimal("0.00"))

    def test_header_linked_foreign_return_is_unchanged(self):
        """المرجع: نفس المرتجع بربط رأسه بالفاتورة — كان سليمًا ويبقى سليمًا."""
        ret = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_invoice=self.invoice,
            return_date=DAY,
        )
        PurchaseReturnLine.objects.create(
            purchase_return=ret,
            product=self.product,
            invoice_line=self.line,
            quantity=Decimal("4"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_purchase_return(ret, user=self.user)
        ret.refresh_from_db()
        payable = [row for row in ret.journal_entry.lines.all() if row.account.code == "2000"]
        self.assertEqual(payable[0].debit, Decimal("20000.00"))
        self.assertEqual(gl(self.company, "2000"), Decimal("0.00"))
