"""مراجعة 15/12 — B3: تعديل/حذف كود ضريبي مستخدم يغيّر إقرارات سابقة.

نسبة الضريبة المخزنة على السطر هي مصدر حسابها، لكن «قابلية الاسترداد»
تُقرأ من بطاقة الكود الحية عند إعداد الإقرار. فتغييرها — أو حذف الكود
(حذف رابط السطر SET_NULL) — يعيد تصنيف ضريبة فواتير مرحّلة ويغيّر
إقرارات شهور أُعدّت، بلا قيد ولا أثر. الحارس: الكود المستخدم في مستندات
مرحّلة أو أصناف لا تُغيَّر معالجته ولا يُحذف — يُوقف ويُنشأ كود جديد.
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from modules.tests import make_company
from partners.models import Supplier
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
from retail.models import Product
from tax.models import TaxCode


class TaxCodeUsageGuardTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.admin = make_company()
        cls.branch = cls.company.branches.filter(is_main=True).first()
        # كود جديد غير مرتبط بأي صنف — مستخدم في بند فاتورة مرحّلة وحده.
        cls.code = TaxCode.objects.create(
            company=cls.company,
            code="B3-7",
            name="كود اختبار 7%",
            rate=Decimal("7"),
            category=TaxCode.Category.GENERAL,
            is_recoverable=True,
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف اختبار",
            sku="P-B3",
            unit="قطعة",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            tax_rate=Decimal("7"),
        )
        cls.supplier = Supplier.objects.create(company=cls.company, name="مورد اختبار")
        cls.invoice = PurchaseInvoice.objects.create(
            company=cls.company,
            branch=cls.branch,
            supplier=cls.supplier,
            invoice_date="2026-01-10",
            status=PurchaseInvoice.Status.POSTED,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=cls.invoice,
            product=cls.product,
            quantity=Decimal("1"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("7"),
            tax_code=cls.code,
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def test_recoverable_change_on_used_code_is_refused(self):
        response = self.client.patch(f"/api/tax/tax-codes/{self.code.pk}/", {"is_recoverable": False}, format="json")
        self.assertEqual(response.status_code, 400, response.data)
        self.code.refresh_from_db()
        self.assertTrue(self.code.is_recoverable)

    def test_deleting_used_code_is_refused(self):
        response = self.client.delete(f"/api/tax/tax-codes/{self.code.pk}/")
        self.assertEqual(response.status_code, 400, response.data)
        self.assertTrue(TaxCode.objects.filter(pk=self.code.pk).exists())

    def test_renaming_and_deactivating_used_code_is_allowed(self):
        response = self.client.patch(
            f"/api/tax/tax-codes/{self.code.pk}/", {"name": "اسم معدّل", "is_active": False}, format="json"
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.code.refresh_from_db()
        self.assertEqual(self.code.name, "اسم معدّل")
        self.assertFalse(self.code.is_active)

    def test_unused_code_can_be_deleted(self):
        free = TaxCode.objects.create(company=self.company, code="FREE-B3", name="غير مستخدم", rate=Decimal("5"))
        response = self.client.delete(f"/api/tax/tax-codes/{free.pk}/")
        self.assertEqual(response.status_code, 204, response.data)
