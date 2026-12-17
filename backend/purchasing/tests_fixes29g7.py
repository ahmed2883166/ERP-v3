"""fixes29 G7: مرتجع الشراء AVG/STD مسقوف بكمية بند الفاتورة الأصلية.

مورّد أول 10×10 ومورّد ثانٍ 10×20 والمخزون العام 20: مرتجع 15 على
فاتورة الأول كان يمر لأن السحب من الرصيد العام، فينقص المخزون 15
وتُخفَّض ذمة الأول 150 بدل 100. السقف = كمية بند الفاتورة ناقص
مرتجعات مرحّلة سابقة عليه.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from partners.services import create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine, PurchaseReturn, PurchaseReturnLine
from purchasing.services import post_purchase_invoice, post_purchase_return, supplier_outstanding
from purchasing.tests import make_company
from retail.models import Product, Stock


class PurchaseReturnInvoiceLineCapTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.supplier1 = create_supplier_with_opening(company=cls.company, name="مورّد أول", opening_balance=0)
        cls.supplier2 = create_supplier_with_opening(company=cls.company, name="مورّد ثانٍ", opening_balance=0)
        cls.today = datetime.date.today()
        cls._seq = 0

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.supplier1.refresh_from_db()
        self.supplier2.refresh_from_db()

    def _product(self, sku, method):
        return Product.objects.create(
            company=self.company,
            name=f"صنف {sku}",
            sku=sku,
            purchase_price=Decimal("10"),
            sale_price=Decimal("30"),
            cost_method=method,
            standard_cost=Decimal("10"),
        )

    def _buy(self, supplier, product, qty, unit_cost):
        self._seq += 1
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            number=f"PI-{self._seq}",
            invoice_date=self.today,
        )
        line = PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=product,
            quantity=Decimal(qty),
            unit_cost=Decimal(unit_cost),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        return invoice, line

    def _return(self, invoice, product, quantities, unit_cost="10"):
        self._seq += 1
        pr = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=invoice.supplier,
            purchase_invoice=invoice,
            number=f"PR-{self._seq}",
            return_date=self.today,
        )
        for qty in quantities:
            PurchaseReturnLine.objects.create(
                purchase_return=pr,
                product=product,
                invoice_line=invoice.lines.get(),
                quantity=Decimal(qty),
                unit_cost=Decimal(unit_cost),
                tax_rate=Decimal("0"),
            )
        return pr

    def _stock_qty(self, product):
        return Stock.objects.get(branch=self.branch, product=product).quantity

    def _two_suppliers(self, sku, method):
        product = self._product(sku, method)
        invoice1, _line1 = self._buy(self.supplier1, product, 10, 10)
        self._buy(self.supplier2, product, 10, 20)
        self.assertEqual(self._stock_qty(product), Decimal("20"))
        return product, invoice1

    def test_avg_return_capped_at_original_invoice_quantity(self):
        product, invoice1 = self._two_suppliers("AVG-CAP", "AVG")
        pr = self._return(invoice1, product, [15])
        with self.assertRaises(ValueError):
            post_purchase_return(pr, user=self.user)
        pr.refresh_from_db()
        self.assertEqual(pr.status, PurchaseReturn.Status.DRAFT)
        self.assertEqual(self._stock_qty(product), Decimal("20"))
        self.assertEqual(supplier_outstanding(self.company, self.supplier1), Decimal("100.00"))

    def test_std_return_capped_at_original_invoice_quantity(self):
        product, invoice1 = self._two_suppliers("STD-CAP", "STD")
        pr = self._return(invoice1, product, [15])
        with self.assertRaises(ValueError):
            post_purchase_return(pr, user=self.user)
        self.assertEqual(self._stock_qty(product), Decimal("20"))
        self.assertEqual(supplier_outstanding(self.company, self.supplier1), Decimal("100.00"))

    def test_prior_posted_returns_reduce_returnable_quantity(self):
        product, invoice1 = self._two_suppliers("AVG-PRIOR", "AVG")
        post_purchase_return(self._return(invoice1, product, [6]), user=self.user)
        self.assertEqual(self._stock_qty(product), Decimal("14"))
        # المتبقي القابل للإرجاع 4 فقط رغم أن المخزون العام 14.
        with self.assertRaises(ValueError):
            post_purchase_return(self._return(invoice1, product, [5]), user=self.user)
        post_purchase_return(self._return(invoice1, product, [4]), user=self.user)
        self.assertEqual(self._stock_qty(product), Decimal("10"))
        self.assertEqual(supplier_outstanding(self.company, self.supplier1), Decimal("0.00"))

    def test_duplicate_lines_on_same_invoice_line_are_aggregated(self):
        product, invoice1 = self._two_suppliers("AVG-DUP", "AVG")
        pr = self._return(invoice1, product, [6, 5])
        with self.assertRaises(ValueError):
            post_purchase_return(pr, user=self.user)
        self.assertEqual(self._stock_qty(product), Decimal("20"))
