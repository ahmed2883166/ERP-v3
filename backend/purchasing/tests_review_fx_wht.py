"""مراجعة 2026-12-13 — القسم الأول، البندان 3 و18.

18: تقرير خصم المنبع يتجاهل المرتجعات (صفحة 2 من التقرير).
(البند 3 له اختبار مستقل في ملف آخر؛ هنا تقرير خصم المنبع فقط.)
"""

import datetime
from decimal import Decimal

from django.test import TestCase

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
from tax.services import withholding_tax_report


class WithholdingReportReturnsTests(TestCase):
    """البند 18: التقرير يعكس المرتجعات مثل الدفتر."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="WHT-R",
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

    def _invoice(self):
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
            quantity=Decimal("10"),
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

    def _report(self):
        return withholding_tax_report(
            self.company, self.today - datetime.timedelta(days=1), self.today + datetime.timedelta(days=1)
        )

    def test_report_before_return(self):
        self._invoice()
        report = self._report()
        suppliers = report["suppliers"] if isinstance(report, dict) and "suppliers" in report else report[0]
        self.assertEqual(Decimal(str(suppliers[0]["base"])), Decimal("1000.00"))
        self.assertEqual(Decimal(str(suppliers[0]["wht_amount"])), Decimal("10.00"))

    def test_report_nets_posted_returns(self):
        invoice = self._invoice()
        self._return(invoice, "5")
        report = self._report()
        suppliers = report["suppliers"] if isinstance(report, dict) and "suppliers" in report else report[0]
        self.assertEqual(Decimal(str(suppliers[0]["base"])), Decimal("500.00"))
        self.assertEqual(Decimal(str(suppliers[0]["wht_amount"])), Decimal("5.00"))
