"""fixes29 G10: فاتورة الشراء المباشرة تطابق أمر الشراء المرتبط."""

import datetime
from decimal import Decimal

from django.test import TestCase

from core.models import Branch
from core.services import create_company_with_setup
from partners.services import create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseOrder
from purchasing.services import post_purchase_invoice
from purchasing.tests import make_company
from retail.models import Product, Stock


class PurchaseInvoicePurchaseOrderMatchTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.supplier = create_supplier_with_opening(company=cls.company, name="المورّد الأصلي", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف أمر الشراء",
            sku="PO-MATCH",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        cls.today = datetime.date.today()

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.product.refresh_from_db()
        self.supplier.refresh_from_db()

    def _order(self, *, company, branch, supplier, number):
        order = PurchaseOrder.objects.create(
            company=company,
            branch=branch,
            supplier=supplier,
            number=number,
            order_date=self.today,
            status=PurchaseOrder.Status.APPROVED,
        )
        order.lines.create(
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            tax_rate=Decimal("0"),
        )
        return order

    def _invoice(self, order, number):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            number=number,
            invoice_date=self.today,
        )
        invoice.lines.create(
            product=self.product,
            purchase_order_line=order.lines.get(),
            quantity=Decimal("1"),
            unit_cost=Decimal("50"),
            tax_rate=Decimal("0"),
        )
        return invoice

    def _assert_refused(self, order, number):
        invoice = self._invoice(order, number)
        with self.assertRaisesMessage(ValueError, "أمر الشراء لا يطابق شركة الفاتورة وفرعها ومورّدها."):
            post_purchase_invoice(invoice, user=self.user)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, PurchaseInvoice.Status.DRAFT)
        self.assertFalse(Stock.objects.filter(company=self.company, product=self.product).exists())

    def test_direct_invoice_refuses_other_supplier_order(self):
        other_supplier = create_supplier_with_opening(company=self.company, name="مورّد آخر", opening_balance=0)
        order = self._order(
            company=self.company,
            branch=self.branch,
            supplier=other_supplier,
            number="PO-OTHER-SUPPLIER",
        )
        self._assert_refused(order, "PI-OTHER-SUPPLIER")

    def test_direct_invoice_refuses_other_branch_order(self):
        other_branch = Branch.objects.create(company=self.company, name="فرع آخر")
        order = self._order(
            company=self.company,
            branch=other_branch,
            supplier=self.supplier,
            number="PO-OTHER-BRANCH",
        )
        self._assert_refused(order, "PI-OTHER-BRANCH")

    def test_direct_invoice_refuses_other_company_order(self):
        other_company = create_company_with_setup(name="شركة أخرى")
        other_branch = other_company.branches.filter(is_main=True).first()
        other_supplier = create_supplier_with_opening(
            company=other_company, name="مورّد الشركة الأخرى", opening_balance=0
        )
        order = self._order(
            company=other_company,
            branch=other_branch,
            supplier=other_supplier,
            number="PO-OTHER-COMPANY",
        )
        self._assert_refused(order, "PI-OTHER-COMPANY")

    def test_direct_invoice_with_matching_order_posts(self):
        order = self._order(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PO-MATCHING",
        )
        invoice = self._invoice(order, "PI-MATCHING")

        post_purchase_invoice(invoice, user=self.user)

        invoice.refresh_from_db()
        self.assertEqual(invoice.status, PurchaseInvoice.Status.POSTED)
        # بند ورقة القرار ٢: بند مربوط بأمر لم تُستلم بضاعته لا يدخل المخزون؛
        # قيمته تُعلَّق على 2020 حتى إذن الاستلام.
        self.assertFalse(Stock.objects.filter(company=self.company, product=self.product).exists())
        from accounting.services import trial_balance

        gl = {
            row["code"]: str(row["closing_balance"]) for row in trial_balance(self.company, date_to=self.today)["rows"]
        }
        self.assertEqual(gl.get("2020", "0.00"), "50.00")
