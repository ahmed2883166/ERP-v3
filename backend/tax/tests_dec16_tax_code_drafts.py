"""بند ١٥ (تقرير ١٦ ديسمبر): حذف/تغيير معالجة كود ضريبي مستخدم في مسودات فقط.

سطر المسودة يحمل الكود، ومعالجة الكود (قابلية الاسترداد/الفئة) تُقرأ
وقت الترحيل وإعداد الإقرار. فحذف الكود أو قلب قابليته للاسترداد بين
إنشاء المسودة وترحيلها يغيّر تصنيف ضريبتها بعد أن اعتُمد في الشاشة،
وكان الحارس يعدّ السطور المرحّلة والأصناف فقط فيمرّ التغيير.
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from modules.tests import make_company
from partners.models import Supplier
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
from retail.models import Product, SalesInvoice, SalesInvoiceLine
from tax.models import TaxCode
from tax.services import assert_tax_code_treatment_editable, tax_code_usage


class TaxCodeDraftUsageGuardTests(TestCase):
    def setUp(self):
        self.company, self.admin = make_company()
        self.branch = self.company.branches.filter(is_main=True).first()
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)
        self.code = TaxCode.objects.create(
            company=self.company,
            code="D16-5",
            name="كود مسودات ٥٪",
            rate=Decimal("5"),
            category=TaxCode.Category.GENERAL,
            is_recoverable=True,
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف مسودة",
            sku="P-D16",
            unit="قطعة",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            tax_rate=Decimal("5"),
        )
        self.supplier = Supplier.objects.create(company=self.company, name="مورد مسودة")
        self.invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            invoice_date="2026-01-10",
            status=PurchaseInvoice.Status.DRAFT,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=self.invoice,
            product=self.product,
            quantity=Decimal("1"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("5"),
            tax_code=self.code,
        )

    def test_usage_counts_draft_lines(self):
        usage = tax_code_usage(self.code)
        self.assertEqual(usage["draft_purchase_lines"], 1)
        self.assertEqual(usage["purchase_lines"], 0)

    def test_treatment_change_on_draft_only_code_is_refused(self):
        with self.assertRaisesMessage(ValueError, "مسودة"):
            assert_tax_code_treatment_editable(self.code, changes_treatment=True)

    def test_deleting_draft_only_code_is_refused(self):
        with self.assertRaisesMessage(ValueError, "مسودة"):
            assert_tax_code_treatment_editable(self.code, changes_treatment=False)

    def test_api_refuses_recoverability_flip_and_delete(self):
        response = self.client.patch(f"/api/tax/tax-codes/{self.code.pk}/", {"is_recoverable": False}, format="json")
        self.assertEqual(response.status_code, 400, response.data)
        self.code.refresh_from_db()
        self.assertTrue(self.code.is_recoverable)
        response = self.client.delete(f"/api/tax/tax-codes/{self.code.pk}/")
        self.assertEqual(response.status_code, 400, response.data)
        self.assertTrue(TaxCode.objects.filter(pk=self.code.pk).exists())

    def test_draft_sales_line_counts_too(self):
        customer_code = TaxCode.objects.create(
            company=self.company,
            code="D16-6",
            name="كود بيع مسودة",
            rate=Decimal("5"),
            category=TaxCode.Category.GENERAL,
        )
        from partners.services import create_customer_with_opening

        customer = create_customer_with_opening(company=self.company, name="عميل مسودة", opening_balance=0)
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            invoice_date="2026-01-10",
            status=SalesInvoice.Status.DRAFT,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("1"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("5"),
            tax_code=customer_code,
        )
        self.assertEqual(tax_code_usage(customer_code)["draft_sales_lines"], 1)
        with self.assertRaises(ValueError):
            assert_tax_code_treatment_editable(customer_code, changes_treatment=True)
