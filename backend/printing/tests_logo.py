"""Tests: company logo upload + print header (logo & contacts) on sheets."""

import base64
import datetime
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from modules.services import activate_core_modules, activate_module
from permissions.services import assign_role, seed_default_roles

TODAY = datetime.date(2026, 12, 1)
# PNG صغير صالح (1×1) — لا يحتاج Pillow لاختبار مسار الرفع.
PNG_1PX = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8AAAwAB/wD/6GDmAAAAAElFTkSuQmCC"
)


def make_company():
    company = create_company_with_setup(name="شركة الشعار", currency_code="EGP", country="EG")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    for code in ("retail",):
        activate_module(company, code)
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="logo-admin", password="<redacted>", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


class CompanyLogoPrintTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.company.tax_number = "512-345-678"
        cls.company.phone = "040-333-2211"
        cls.company.email = "info@example.com"
        cls.company.address = "طنطا"
        cls.company.save()

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _upload(self, content=PNG_1PX, content_type="image/png", name="logo.png"):
        upload = SimpleUploadedFile(name, content, content_type=content_type)
        return self.client.post(
            f"/api/core/companies/{self.company.pk}/logo/",
            {"file": upload},
            format="multipart",
            HTTP_X_COMPANY=str(self.company.pk),
        )

    def _fresh_client(self):
        """عميل بمستخدم مقروء من القاعدة — force_authenticate يحتفظ بنسخة
        قديمة في الذاكرة لا تحمل الشعار المرفوع في نفس الاختبار."""
        fresh = User.objects.get(pk=self.user.pk)
        client = APIClient()
        client.force_authenticate(user=fresh)
        return client

    def test_logo_upload_stores_file(self):
        response = self._upload()
        self.assertEqual(response.status_code, 200, response.content)
        self.company.refresh_from_db()
        self.assertTrue(self.company.logo)
        self.assertGreater(self.company.logo.size, 0)

    def test_logo_upload_rejects_non_image(self):
        response = self._upload(content=b"not an image", content_type="text/plain", name="notes.txt")
        self.assertEqual(response.status_code, 400)
        self.company.refresh_from_db()
        self.assertFalse(self.company.logo)

    def test_logo_upload_rejects_oversized_file(self):
        response = self._upload(content=b"\x89PNG" + b"0" * (1024 * 1024 + 10))
        self.assertEqual(response.status_code, 400)

    def test_logo_can_be_removed(self):
        self._upload()
        response = self.client.delete(f"/api/core/companies/{self.company.pk}/logo/")
        self.assertEqual(response.status_code, 200, response.content)
        self.company.refresh_from_db()
        self.assertFalse(self.company.logo)

    def test_company_header_returns_logo_as_data_uri_and_contacts(self):
        self._upload()
        response = self._fresh_client().get("/api/printing/company-header/", {"company": self.company.pk})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.data["tax_number"], "512-345-678")
        self.assertEqual(response.data["phone"], "040-333-2211")
        self.assertEqual(response.data["email"], "info@example.com")
        self.assertEqual(response.data["address"], "طنطا")
        self.assertTrue(response.data["logo"].startswith("data:image/png;base64,"), response.data)

    def test_company_header_without_logo_returns_empty_string(self):
        response = self.client.get("/api/printing/company-header/", {"company": self.company.pk})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["logo"], "")

    def test_printed_sheet_carries_logo_and_contacts(self):
        from partners.models import Customer
        from retail.models import SalesQuotation

        self._upload()
        customer = Customer.objects.create(company=self.company, name="عميل")
        quotation = SalesQuotation.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            number="QT-LOGO",
            quotation_date=TODAY,
            status="DRAFT",
            subtotal=Decimal("10"),
            discount_total=Decimal("0"),
            tax_total=Decimal("0"),
            total=Decimal("10"),
        )
        response = self._fresh_client().get(
            f"/api/printing/documents/sales_quotation/{quotation.pk}/", {"company": self.company.pk}
        )
        self.assertEqual(response.status_code, 200, response.content)
        company = response.data["company"]
        self.assertTrue(company["logo"].startswith("data:image/png;base64,"), company)
        self.assertEqual(company["phone"], "040-333-2211")
        self.assertEqual(company["email"], "info@example.com")
        self.assertEqual(company["address"], "طنطا")
        self.assertEqual(company["tax_number"], "512-345-678")
