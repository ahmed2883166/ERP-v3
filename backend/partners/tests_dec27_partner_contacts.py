"""ه١٥ — جهات اتصال متعددة للشريك (عميل/مورّد) مع جهة أساسية واحدة.

الحقل القديم (اسم/تليفون/بريد على الشريك) يبقى شغالًا كما هو، وجهات
الاتصال إضافة تُقرأ مع الشريك وتُدار من `/api/partners/contacts/`.
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_core_modules
from partners.models import PartnerContact
from partners.serializers import CustomerSerializer, SupplierSerializer
from partners.services import create_customer_with_opening, create_supplier_with_opening
from permissions.services import assign_role, seed_default_roles


def make_company(username="admin"):
    company = create_company_with_setup(name=unique_company_name())
    seed_default_chart(company)
    activate_core_modules(company)
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username=username,
        password="x",
        role=User.Role.ADMIN,
        company=company,
        branch=branch,
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


class PartnerContactTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.customer = create_customer_with_opening(
            company=self.company, name="عميل جهات", opening_balance=Decimal("0"), phone="022222", email="c@x.com"
        )
        self.supplier = create_supplier_with_opening(
            company=self.company, name="مورّد جهات", opening_balance=Decimal("0")
        )

    def _contact(self, **kwargs):
        data = {"customer": self.customer, "name": "محمد المشتريات"}
        data.update(kwargs)
        return PartnerContact.objects.create(**data)

    def test_only_one_primary_contact_per_partner(self):
        first = self._contact(name="الأول", is_primary=True)
        second = self._contact(name="الثاني", is_primary=True)

        first.refresh_from_db()
        second.refresh_from_db()
        self.assertFalse(first.is_primary)
        self.assertTrue(second.is_primary)
        self.assertEqual(PartnerContact.objects.filter(customer=self.customer, is_primary=True).count(), 1)

    def test_customer_serializer_lists_contacts_primary_first(self):
        self._contact(name="فرع", job_title="استلام")
        self._contact(name="المدير", job_title="مشتريات", is_primary=True)

        data = CustomerSerializer(self.customer).data

        self.assertEqual([row["name"] for row in data["contacts"]], ["المدير", "فرع"])
        # الحقل القديم باقٍ كما هو (توافق خلفي).
        self.assertEqual(data["phone"], "022222")
        self.assertEqual(data["email"], "c@x.com")

    def test_supplier_serializer_lists_its_contacts(self):
        PartnerContact.objects.create(supplier=self.supplier, name="مندوب المورّد", is_primary=True)

        data = SupplierSerializer(self.supplier).data

        self.assertEqual([row["name"] for row in data["contacts"]], ["مندوب المورّد"])

    def test_api_creates_and_filters_contacts_by_partner(self):
        response = self.client.post(
            "/api/partners/contacts/",
            {"customer": self.customer.pk, "name": "جهة API", "mobile": "0100000", "is_primary": True},
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["company"], self.company.pk)

        listed = self.client.get(f"/api/partners/contacts/?customer={self.customer.pk}")
        self.assertEqual(listed.status_code, 200)
        rows = listed.data["results"] if isinstance(listed.data, dict) else listed.data
        self.assertEqual([row["name"] for row in rows], ["جهة API"])

    def test_contact_must_belong_to_exactly_one_side(self):
        both = self.client.post(
            "/api/partners/contacts/",
            {"customer": self.customer.pk, "supplier": self.supplier.pk, "name": "الاثنان"},
            format="json",
        )
        self.assertEqual(both.status_code, 400)

        neither = self.client.post("/api/partners/contacts/", {"name": "بلا شريك"}, format="json")
        self.assertEqual(neither.status_code, 400)


class PartnerContactCompanyIsolationTests(TestCase):
    """ثغرة عبور الشركات المقيسة: جهة اتصال تُكتب من شركة على شريك شركة أخرى.

    قبل الإصلاح: طلب من مستخدم الشركة (أ) على عميل الشركة (ب) يرجّع 201،
    والسطر يُخزَّن `company=أ` مع `customer=عميل ب`، فيظهر عميل (ب) داخل
    بيانات (أ). الآن: 400/404، ولا جهة اتصال تُكتب.
    """

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.other_company, _other_branch, _other_user = make_company(username="admin-other")
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.foreign_customer = create_customer_with_opening(
            company=self.other_company, name="عميل الشركة التانية", opening_balance=Decimal("0")
        )
        self.foreign_supplier = create_supplier_with_opening(
            company=self.other_company, name="مورّد الشركة التانية", opening_balance=Decimal("0")
        )
        PartnerContact.objects.create(
            company=self.other_company, customer=self.foreign_customer, name="جهة سرية", is_primary=True
        )
        self.customer = create_customer_with_opening(
            company=self.company, name="عميل شركتي", opening_balance=Decimal("0")
        )

    def test_cannot_create_contact_on_foreign_company_customer(self):
        response = self.client.post(
            "/api/partners/contacts/",
            {"customer": self.foreign_customer.pk, "name": "تسلل"},
            format="json",
        )

        self.assertIn(response.status_code, (400, 404), response.data)
        self.assertFalse(PartnerContact.objects.filter(name="تسلل").exists())

    def test_cannot_create_contact_on_foreign_company_supplier(self):
        response = self.client.post(
            "/api/partners/contacts/",
            {"supplier": self.foreign_supplier.pk, "name": "تسلل مورد"},
            format="json",
        )

        self.assertIn(response.status_code, (400, 404), response.data)
        self.assertFalse(PartnerContact.objects.filter(name="تسلل مورد").exists())

    def test_contact_list_does_not_leak_other_company_contacts(self):
        listed = self.client.get("/api/partners/contacts/")
        self.assertEqual(listed.status_code, 200)
        rows = listed.data["results"] if isinstance(listed.data, dict) else listed.data
        self.assertNotIn("جهة سرية", [row["name"] for row in rows])

    def test_partner_payload_does_not_leak_foreign_contacts(self):
        """كشف العميل لا يرجّع جهة اتصال كُتبت من شركة أخرى على نفس الشريك."""
        PartnerContact.objects.create(
            company=self.company,
            customer=self.foreign_customer,
            name="جهة عابرة",
            is_primary=False,
        )

        payload = CustomerSerializer(self.foreign_customer).data

        names = [row["name"] for row in payload["contacts"]]
        # جهة الاتصال الخاصة بشريك الشركة التانية تظهر له، والعابرة من شركة
        # أخرى لا تظهر — الكشف يُفلتر بشركة الشريك نفسه.
        self.assertNotIn("جهة عابرة", names)
        self.assertIn("جهة سرية", names)

    def test_backfill_turns_legacy_phone_and_email_into_primary_contact(self):
        import importlib

        from django.apps import apps as django_apps

        # اسم الميجريشن يبدأ برقم، فلا يُستورد بـ from ... import.
        backfill_partner_contacts = importlib.import_module(
            "partners.migrations.0006_partner_contacts"
        ).backfill_partner_contacts

        legacy = create_customer_with_opening(
            company=self.company,
            name="عميل قديم",
            opening_balance=Decimal("0"),
            phone="01000000000",
            email="old@x.com",
        )
        empty = create_customer_with_opening(company=self.company, name="عميل بلا بيانات", opening_balance=Decimal("0"))
        PartnerContact.objects.all().delete()

        backfill_partner_contacts(django_apps, None)

        created = PartnerContact.objects.get(customer=legacy)
        self.assertTrue(created.is_primary)
        self.assertEqual((created.name, created.phone, created.email), ("عميل قديم", "01000000000", "old@x.com"))
        self.assertFalse(PartnerContact.objects.filter(customer=empty).exists())
        legacy.refresh_from_db()
        self.assertEqual((legacy.phone, legacy.email), ("01000000000", "old@x.com"))
