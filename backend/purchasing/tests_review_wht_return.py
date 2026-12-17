"""مراجعة 2026-12-13 — القسم الأول، البند 9:
مرتجع شراء بخصم منبع يجعل المستحق الفرعي أقل من الدفتر.

المرتجع يعكس نصيب خصم المنبع أيضًا، فقيده يخصم من 2000 صافي المرتجع
بعد الخصم. طرح إجمالي المرتجع من المستحق الفرعي كان يترك فرقًا بقدر
خصم المنبع المرتجع (الدفتر 565 والمستحق 560).
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase

from accounting.models import JournalLine
from accounting.services import get_account
from partners.services import create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine, PurchaseReturn, PurchaseReturnLine
from purchasing.services import post_purchase_invoice, post_purchase_return, supplier_outstanding
from purchasing.tests import make_company
from retail.models import Product


class PurchaseReturnWhtSubledgerTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="WHT-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            cost_method="AVG",
            tax_rate=Decimal("14"),
        )
        cls.today = datetime.date.today()

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.product.refresh_from_db()
        self.supplier.refresh_from_db()

    def _gl(self, code):
        return JournalLine.objects.filter(
            entry__company=self.company, account=get_account(self.company, code)
        ).aggregate(net=Sum("credit") - Sum("debit"))["net"] or Decimal("0")

    def _invoice(self, qty="10"):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            invoice_date=self.today,
            wht_rate=Decimal("1"),
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal(qty),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("14"),
        )
        post_purchase_invoice(invoice, user=self.user)
        return invoice

    def _return(self, invoice, qty):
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
            invoice_line=invoice.lines.get(),
            quantity=Decimal(qty),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("14"),
        )
        post_purchase_return(pr, user=self.user)
        return pr

    def test_outstanding_matches_ledger_after_wht_return(self):
        invoice = self._invoice()
        self.assertEqual(invoice.total, Decimal("1140.00"))
        self.assertEqual(invoice.wht_amount, Decimal("10.00"))
        self._return(invoice, "5")
        # الدفتر: 1,130 − 565 = 565
        self.assertEqual(self._gl("2000"), Decimal("565.00"))
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("565.00"))

    def test_full_return_zeroes_outstanding_with_wht(self):
        invoice = self._invoice()
        self._return(invoice, "10")
        self.assertEqual(self._gl("2000"), Decimal("0.00"))
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("0.00"))

    def test_outstanding_without_returns_still_matches(self):
        self._invoice()
        self.assertEqual(self._gl("2000"), Decimal("1130.00"))
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("1130.00"))
