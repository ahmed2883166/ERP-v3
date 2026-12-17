"""fixes29 G8: مرتجع الشراء المرتبط بفاتورة يطابق شركتها وفرعها ومورّدها."""

import datetime
from decimal import Decimal

from django.test import TestCase

from core.models import Branch
from core.services import create_company_with_setup
from partners.services import create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine, PurchaseReturn, PurchaseReturnLine
from purchasing.serializers import PurchaseReturnSerializer
from purchasing.services import post_purchase_return
from purchasing.tests import make_company
from retail.models import Product


class PurchaseReturnInvoiceMatchTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.supplier = create_supplier_with_opening(company=cls.company, name="أحمد", opening_balance=0)
        cls.other_supplier = create_supplier_with_opening(company=cls.company, name="محمد", opening_balance=0)
        cls.other_branch = Branch.objects.create(company=cls.company, name="فرع ثانٍ")
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="G8-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            cost_method="FIFO",
        )
        cls.invoice = PurchaseInvoice.objects.create(
            company=cls.company,
            branch=cls.branch,
            supplier=cls.supplier,
            number="PI-G8",
            invoice_date=datetime.date.today(),
            total=Decimal("10000"),
            # فاتورة مرحّلة: مرتجع الشراء لا يكون على مسودة (دفعة 10: A2).
            status=PurchaseInvoice.Status.POSTED,
        )
        cls.invoice_line = PurchaseInvoiceLine.objects.create(
            invoice=cls.invoice, product=cls.product, quantity=Decimal("100"), unit_cost=Decimal("100")
        )

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.invoice.refresh_from_db()
        self.invoice_line.refresh_from_db()
        self.other_branch.refresh_from_db()
        self.other_supplier.refresh_from_db()
        self.product.refresh_from_db()
        self.supplier.refresh_from_db()

    def _return(self, number, supplier=None, branch=None, invoice=None, invoice_line=None):
        pr = PurchaseReturn.objects.create(
            company=self.company,
            branch=branch or self.branch,
            supplier=supplier or self.supplier,
            purchase_invoice=invoice,
            number=number,
            return_date=datetime.date.today(),
        )
        PurchaseReturnLine.objects.create(
            purchase_return=pr,
            product=self.product,
            invoice_line=invoice_line,
            quantity=Decimal("1"),
            unit_cost=Decimal("100"),
        )
        return pr

    def _serializer(self, supplier, branch, invoice):
        return PurchaseReturnSerializer(
            data={
                "branch": branch.pk,
                "supplier": supplier.pk,
                "purchase_invoice": invoice.pk if invoice else None,
                "return_date": str(datetime.date.today()),
                "lines": [
                    {
                        "product": self.product.pk,
                        "invoice_line": self.invoice_line.pk,
                        "quantity": "1",
                        "unit_cost": "100",
                        "tax_rate": "0",
                    }
                ],
            },
            context={"company": self.company},
        )

    def test_serializer_rejects_supplier_mismatch(self):
        serializer = self._serializer(self.other_supplier, self.branch, self.invoice)
        self.assertFalse(serializer.is_valid())
        self.assertIn("مورّد المرتجع لا يطابق", str(serializer.errors))

    def test_serializer_rejects_branch_mismatch(self):
        serializer = self._serializer(self.supplier, self.other_branch, self.invoice)
        self.assertFalse(serializer.is_valid())
        self.assertIn("فرع المرتجع لا يطابق", str(serializer.errors))

    def test_serializer_accepts_matching_invoice(self):
        serializer = self._serializer(self.supplier, self.branch, self.invoice)
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_service_rejects_supplier_mismatch_before_posting(self):
        pr = self._return("PR-G8-S", supplier=self.other_supplier, invoice=self.invoice)
        with self.assertRaisesMessage(ValueError, "مورّد المرتجع لا يطابق"):
            post_purchase_return(pr, user=self.user)
        pr.refresh_from_db()
        self.assertEqual(pr.status, PurchaseReturn.Status.DRAFT)
        self.assertIsNone(pr.journal_entry_id)

    def test_service_rejects_branch_mismatch_via_line_only(self):
        pr = self._return("PR-G8-B", branch=self.other_branch, invoice_line=self.invoice_line)
        with self.assertRaisesMessage(ValueError, "فرع المرتجع لا يطابق"):
            post_purchase_return(pr, user=self.user)

    def test_service_rejects_company_mismatch(self):
        other_company = create_company_with_setup(name="شركة أخرى")
        other_branch = other_company.branches.filter(is_main=True).first()
        other_supplier = create_supplier_with_opening(company=other_company, name="غريب", opening_balance=0)
        foreign_invoice = PurchaseInvoice.objects.create(
            company=other_company,
            branch=other_branch,
            supplier=other_supplier,
            number="PI-G8-F",
            invoice_date=datetime.date.today(),
        )
        pr = self._return("PR-G8-C", invoice=foreign_invoice)
        with self.assertRaisesMessage(ValueError, "لا تنتمي إلى شركة المرتجع"):
            post_purchase_return(pr, user=self.user)
