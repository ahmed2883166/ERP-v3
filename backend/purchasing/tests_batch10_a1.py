"""دفعة 10 — مرتجع شراء بسعر/ضريبة حرّين (A1) وفاتورة مسودة/معكوسة (A2).

A1: سعر بند المرتجع وضريبته يعكسان الفاتورة. سعر أعلى من الفاتورة
كان يخفّض ذمة المورّد بأكثر مما اشترى، ويفتح إيرادًا وهميًا على 4200.
A2: مرتجع على فاتورة مسودة أو معكوسة يُرفض برسالة واضحة.
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase

from accounting.services import effective_journal_lines
from partners.services import create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine, PurchaseReturn, PurchaseReturnLine
from purchasing.services import post_purchase_invoice, post_purchase_return, reverse_purchase_invoice
from purchasing.tests import make_company
from retail.models import Product, Stock


class PurchaseReturnFreePriceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد سعر حر", opening_balance=0)
        cls.today = datetime.date.today()

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.supplier.refresh_from_db()

    def _gl(self, code):
        agg = (
            effective_journal_lines(self.company).filter(account__code=code).aggregate(d=Sum("debit"), c=Sum("credit"))
        )
        return (agg["d"] or Decimal("0")) - (agg["c"] or Decimal("0"))

    def _product(self, sku, method="AVG"):
        return Product.objects.create(
            company=self.company,
            name=f"صنف {sku}",
            sku=sku,
            purchase_price=Decimal("100"),
            sale_price=Decimal("200"),
            cost_method=method,
        )

    def _buy(self, product, number, qty="10", unit_cost="100", tax_rate="0"):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number=number,
            invoice_date=self.today,
        )
        line = PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=product,
            quantity=Decimal(qty),
            unit_cost=Decimal(unit_cost),
            tax_rate=Decimal(tax_rate),
        )
        post_purchase_invoice(invoice, user=self.user)
        return invoice, line

    def _return(self, invoice, invoice_line, product, qty, unit_cost, tax_rate="0"):
        pr = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_invoice=invoice,
            number=f"PR-{invoice.number}",
            return_date=self.today,
        )
        PurchaseReturnLine.objects.create(
            purchase_return=pr,
            product=product,
            invoice_line=invoice_line,
            quantity=Decimal(qty),
            unit_cost=Decimal(unit_cost),
            tax_rate=Decimal(tax_rate),
        )
        return pr

    def test_return_price_above_invoice_does_not_over_credit_supplier(self):
        product = self._product("FREE-PRICE")
        invoice, line = self._buy(product, "PI-FREE-1", qty="10", unit_cost="100")
        self.assertEqual(self._gl("2000"), Decimal("-1000"))
        pr = self._return(invoice, line, product, "4", "250")
        with self.assertRaises(ValueError):
            post_purchase_return(pr, user=self.user)
        # لا أثر محاسبي: لا خصم ذمة أكبر من المشتريات ولا إيراد وهمي.
        self.assertEqual(self._gl("2000"), Decimal("-1000"))
        self.assertEqual(self._gl("4200"), Decimal("0"))
        self.assertEqual(self._gl("1200"), Decimal("1000"))
        self.assertEqual(Stock.objects.get(branch=self.branch, product=product).quantity, Decimal("10"))

    def test_return_tax_rate_above_invoice_does_not_over_credit_supplier(self):
        product = self._product("FREE-TAX")
        invoice, line = self._buy(product, "PI-FREE-2", qty="10", unit_cost="100", tax_rate="14")
        self.assertEqual(self._gl("2000"), Decimal("-1140"))
        pr = self._return(invoice, line, product, "4", "100", tax_rate="100")
        with self.assertRaises(ValueError):
            post_purchase_return(pr, user=self.user)
        self.assertEqual(self._gl("2000"), Decimal("-1140"))
        self.assertEqual(self._gl("2100"), Decimal("140"))

    def test_return_on_draft_invoice_is_refused(self):
        product = self._product("DRAFT-RET")
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PI-DRAFT-1",
            invoice_date=self.today,
        )
        line = PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        pr = self._return(invoice, line, product, "2", "100")
        with self.assertRaises(ValueError) as ctx:
            post_purchase_return(pr, user=self.user)
        self.assertIn("مسودة", str(ctx.exception))

    def test_return_on_reversed_invoice_is_refused(self):
        product = self._product("REV-RET")
        invoice, line = self._buy(product, "PI-REV-1", qty="10", unit_cost="100")
        reverse_purchase_invoice(invoice, user=self.user)
        pr = self._return(invoice, line, product, "2", "100")
        with self.assertRaises(ValueError) as ctx:
            post_purchase_return(pr, user=self.user)
        self.assertIn("معكوس", str(ctx.exception))
