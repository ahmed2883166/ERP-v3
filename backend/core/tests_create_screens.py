"""شاشات الإضافة: الشركة المرسلة مع الحفظ لا ترفض الطلب، والعزل قائم.

كل شاشة إضافة في الواجهة (عميل، مورد، صنف) ترسل `company` مع الحفظ،
والمزيج العام كان يرفض كل حقل للقراءة فقط برسالة «company: هذا الحقل
للقراءة فقط ولا يُقبل عند الإدخال» — فما كان يمكن إنشاء عميل ولا مورد
ولا صنف من الواجهة أصلًا، والاختبارات الخلفية لم تلتقطه لأنها تنشئ
الصفوف مباشرة أو ترسل الحمولة بلا `company`.

الاختبارات الأولى هنا تفشل على الكود قبل الإصلاح وتمر بعده، وأخيرًا
تبقى القيمة المخالفة (شركة أخرى) مرفوضة: الإسقاط للقيمة المطابقة فقط.
"""

from django.test import TestCase
from rest_framework.test import APIClient

from core.services import create_company_with_setup
from core.tests_branch_scoping import make_company
from partners.models import Customer, Supplier
from retail.models import Product


class CreateScreensAcceptCompanyEchoTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_customer_create_accepts_own_company(self):
        r = self.client.post(
            "/api/partners/customers/",
            {
                "company": self.company.pk,
                "name": "عميل جديد",
                "phone": "01000000000",
                "credit_limit": 0,
                "opening_balance": 0,
            },
            format="json",
        )
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(Customer.objects.filter(company=self.company, name="عميل جديد").count(), 1)

    def test_supplier_create_accepts_own_company(self):
        r = self.client.post(
            "/api/partners/suppliers/",
            {"company": self.company.pk, "name": "مورد جديد"},
            format="json",
        )
        self.assertEqual(r.status_code, 201, r.data)
        self.assertTrue(Supplier.objects.filter(company=self.company, name="مورد جديد").exists())

    def test_product_create_with_sku_unit_and_service_flag(self):
        r = self.client.post(
            "/api/retail/products/",
            {
                "company": self.company.pk,
                "name": "خدمة تركيب",
                "sku": "SRV-1",
                "unit": "خدمة",
                "is_service": True,
                "sale_price": "500",
                "purchase_price": "0",
                "tax_rate": "14",
                "tracking_mode": "NONE",
            },
            format="json",
        )
        self.assertEqual(r.status_code, 201, r.data)
        product = Product.objects.get(company=self.company, sku="SRV-1")
        self.assertTrue(product.is_service)
        self.assertEqual(product.unit, "خدمة")

    def test_product_without_sku_is_refused_with_field_error(self):
        r = self.client.post(
            "/api/retail/products/",
            {"company": self.company.pk, "name": "صنف بلا كود", "sale_price": "10"},
            format="json",
        )
        self.assertEqual(r.status_code, 400)
        self.assertIn("sku", r.data)

    def test_create_with_foreign_company_still_refused(self):
        other = create_company_with_setup(name="شركة أخرى", currency_code="EGP", country="EG")
        r = self.client.post(
            "/api/partners/customers/",
            {"company": other.pk, "name": "عميل في شركة أخرى"},
            format="json",
        )
        self.assertEqual(r.status_code, 400)
        self.assertIn("company", r.data)
        self.assertFalse(Customer.objects.filter(company=other).exists())

    def test_update_accepts_unchanged_company_echo(self):
        customer = Customer.objects.create(company=self.company, name="عميل قائم")
        r = self.client.put(
            f"/api/partners/customers/{customer.pk}/",
            {"company": self.company.pk, "name": "عميل معدل", "opening_balance": 0},
            format="json",
        )
        self.assertEqual(r.status_code, 200, r.data)
        customer.refresh_from_db()
        self.assertEqual(customer.name, "عميل معدل")

    def test_update_refuses_changing_company(self):
        customer = Customer.objects.create(company=self.company, name="عميل قائم")
        other = create_company_with_setup(name="شركة ثالثة", currency_code="EGP", country="EG")
        r = self.client.patch(
            f"/api/partners/customers/{customer.pk}/",
            {"company": other.pk},
            format="json",
        )
        self.assertEqual(r.status_code, 400)
        self.assertIn("company", r.data)
        customer.refresh_from_db()
        self.assertEqual(customer.company_id, self.company.pk)

    def test_blank_read_only_field_is_dropped(self):
        r = self.client.post(
            "/api/partners/suppliers/",
            {"company": None, "name": "مورد بشركة فارغة"},
            format="json",
        )
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(Supplier.objects.get(name="مورد بشركة فارغة").company_id, self.company.pk)

    def test_product_company_cannot_be_smuggled_in_extra_field(self):
        r = self.client.post(
            "/api/retail/products/",
            {
                "company": self.company.pk,
                "name": "صنف",
                "sku": "X1",
                "sale_price": "10",
                "company_id": 99999,
            },
            format="json",
        )
        self.assertEqual(r.status_code, 400)
        self.assertIn("company_id", r.data)


class OptionalTextFieldsAcceptNullTests(TestCase):
    """الحقول النصية الاختيارية تقبل null و"" من شاشات الإضافة.

    شاشة العميل ترسل `email: email || null`، والبريد اختياري فيها؛
    كان الخادم يرفض null برسالة «email: لا يمكن لهذا الحقل أن يكون
    فارغاً null» فيتوقف حفظ العميل كله. القاعدة الآن: أي حقل نصي
    اختياري في الموديل (blank=True) يقبل null و""، ويُحوَّل null إلى ""
    عند الحفظ. الحقول المطلوبة تبقى مرفوضة.
    """

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_customer_create_with_null_optional_fields(self):
        r = self.client.post(
            "/api/partners/customers/",
            {
                "company": self.company.pk,
                "name": "عميل بلا بيانات اتصال",
                "phone": None,
                "email": None,
                "address": None,
                "tax_number": None,
            },
            format="json",
        )
        self.assertEqual(r.status_code, 201, r.data)
        customer = Customer.objects.get(name="عميل بلا بيانات اتصال")
        self.assertEqual(customer.email, "")
        self.assertEqual(customer.phone, "")
        self.assertEqual(customer.address, "")
        self.assertEqual(customer.tax_number, "")

    def test_supplier_create_with_null_optional_fields(self):
        r = self.client.post(
            "/api/partners/suppliers/",
            {
                "company": self.company.pk,
                "name": "مورد بلا بيانات اتصال",
                "phone": None,
                "email": None,
                "address": None,
                "tax_number": None,
            },
            format="json",
        )
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(Supplier.objects.get(name="مورد بلا بيانات اتصال").email, "")

    def test_customer_email_empty_string_accepted(self):
        r = self.client.post(
            "/api/partners/customers/",
            {"company": self.company.pk, "name": "عميل ببريد فارغ", "email": ""},
            format="json",
        )
        self.assertEqual(r.status_code, 201, r.data)

    def test_customer_email_update_to_null_clears_it(self):
        customer = Customer.objects.create(company=self.company, name="عميل", email="old@example.com")
        r = self.client.patch(
            f"/api/partners/customers/{customer.pk}/",
            {"email": None},
            format="json",
        )
        self.assertEqual(r.status_code, 200, r.data)
        customer.refresh_from_db()
        self.assertEqual(customer.email, "")

    def test_invalid_email_still_rejected(self):
        r = self.client.post(
            "/api/partners/customers/",
            {"company": self.company.pk, "name": "عميل", "email": "not-an-email"},
            format="json",
        )
        self.assertEqual(r.status_code, 400)
        self.assertIn("email", r.data)

    def test_required_name_still_rejected_when_null(self):
        r = self.client.post(
            "/api/partners/customers/",
            {"company": self.company.pk, "name": None},
            format="json",
        )
        self.assertEqual(r.status_code, 400)
        self.assertIn("name", r.data)
