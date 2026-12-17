"""مراجعة 2026-12-13 — القسم الخامس/أولًا، البند 5:
عكس فاتورة شراء مباشرة عليها مرتجع مرحَّل يخصم الكمية مرتين.

حارس المرتجع موجود في مسار إذن الاستلام وحده؛ المسار المباشر يسحب
كمية الفاتورة كاملة بعد أن خصم المرتجع نصيبه، فينقص المخزون عن 1200
(أو يُرفض بسالبية مخزون) بدل أن يمنع العكس حتى يُعكس المرتجع أولًا.
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase

from accounting.models import JournalLine
from accounting.services import get_account
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine, PurchaseReturn, PurchaseReturnLine
from purchasing.services import post_purchase_invoice, post_purchase_return, reverse_purchase_invoice
from purchasing.tests import make_company
from retail.costing import stock_value
from retail.models import Product
from partners.services import create_supplier_with_opening


class ReversePurchaseInvoiceWithPostedReturnTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف شراء",
            sku="BUY-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="AVG",
            tax_rate=Decimal("0"),
        )
        cls.today = datetime.date.today()

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.product.refresh_from_db()
        self.supplier.refresh_from_db()

    def _buy(self, number, qty, unit_cost="50"):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number=number,
            invoice_date=self.today,
        )
        line = PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal(qty),
            unit_cost=Decimal(unit_cost),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        return invoice, line

    def _return(self, invoice, line, qty):
        pr = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_invoice=invoice,
            return_date=self.today,
        )
        PurchaseReturnLine.objects.create(
            purchase_return=pr,
            product=self.product,
            invoice_line=line,
            quantity=Decimal(qty),
            unit_cost=line.unit_cost,
            tax_rate=Decimal("0"),
        )
        post_purchase_return(pr, user=self.user)
        return pr

    def _gl(self, code):
        return JournalLine.objects.filter(
            entry__company=self.company, account=get_account(self.company, code)
        ).aggregate(net=Sum("debit") - Sum("credit"))["net"] or Decimal("0")

    def test_reverse_invoice_with_posted_return_is_refused(self):
        invoice, line = self._buy("PI-1", "10")
        self._return(invoice, line, "4")
        # فاتورة ثانية ترفع الرصيد فلا يكون النقص ناتجًا عن نقص مخزون.
        self._buy("PI-2", "10")
        stock_before = stock_value(self.company, self.branch, self.product)
        gl_before = self._gl("1200")
        self.assertEqual(stock_before, Decimal("800.00"))  # 16 × 50
        self.assertEqual(gl_before, Decimal("800.00"))

        with self.assertRaises(ValueError):
            reverse_purchase_invoice(invoice, user=self.user)

        # لا حركة ولا قيد: العكس رُفض قبل أي أثر.
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, PurchaseInvoice.Status.POSTED)
        self.assertEqual(stock_value(self.company, self.branch, self.product), stock_before)
        self.assertEqual(self._gl("1200"), gl_before)

    def test_reverse_invoice_without_return_still_works(self):
        invoice, _line = self._buy("PI-3", "10")
        reverse_purchase_invoice(invoice, user=self.user)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, PurchaseInvoice.Status.REVERSED)
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("0"))
        self.assertEqual(self._gl("1200"), Decimal("0"))
