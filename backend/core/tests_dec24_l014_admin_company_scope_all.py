"""L-014 (الشق الأول): لوحة Django admin تفتح شركات أخرى.

العيب كما ورد في الفهرس: «مدير شركة `is_staff=True` ولوحة Django admin
بلا تضييق شركة (فارغة اليوم، ومنح صلاحية نموذج يفتح كل الشركات)».

إصلاح ١٨ ديسمبر قيّد ستة تسجيلات في `core` وحدها (Company/Branch/User/
FiscalYear/Period)، وبقي ١٣٤ تسجيلًا لموديلات فيها حقل `company` بلا أي
تصفية: موظف إداري في شركة يمنحه المدير صلاحية نموذج واحد (عملاء، مخزون،
فواتير) يقرأ صفوف الشركات كلها من اللوحة.

هذا الملف يثبت أن التضييق صار على كل الموديلات لا الستة: عميل شركة أخرى
لا يظهر في القائمة، وصفحته لا تُفتح، والمشرف العام يرى الكل كما كان.
"""

from django.contrib.auth.models import Permission as DjangoPermission
from django.core import checks
from django.test import TestCase, override_settings

from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from partners.services import create_customer_with_opening
from retail.tests import make_company

CUSTOMERS_ADMIN_URL = "/admin/partners/customer/"


@override_settings(
    STORAGES={
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }
)
class AllModelsAdminCompanyScopeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = make_company()
        cls.other_company = create_company_with_setup(name=unique_company_name())
        cls.own_customer = create_customer_with_opening(company=cls.company, name="عميل شركتنا", opening_balance=0)
        cls.other_customer = create_customer_with_opening(
            company=cls.other_company, name="عميل الشركة التانية", opening_balance=0
        )
        # موظف إداري: يفتح اللوحة، ويملك صلاحية عرض العملاء وحدها.
        cls.staff = User.objects.create_user(
            username="staff-customers",
            password="pass12345",
            company=cls.company,
            branch=cls.branch,
            is_staff=True,
            is_superuser=False,
        )
        cls.staff.user_permissions.add(DjangoPermission.objects.get(codename="view_customer"))

    def test_staff_sees_only_his_company_customers(self):
        self.client.force_login(self.staff)
        resp = self.client.get(CUSTOMERS_ADMIN_URL)

        self.assertEqual(resp.status_code, 200, resp.content)
        rows = list(resp.context_data["cl"].result_list)
        self.assertTrue(rows)
        self.assertEqual({row.company_id for row in rows}, {self.company.pk})

    def test_other_company_customer_page_is_not_reachable(self):
        self.client.force_login(self.staff)
        resp = self.client.get(f"{CUSTOMERS_ADMIN_URL}{self.other_customer.pk}/change/")

        # 302 لأن Django admin يحوّل «غير موجود» إلى رسالة خطأ في الفهرس.
        self.assertIn(resp.status_code, (302, 404), resp.content)

    def test_superuser_still_sees_every_company(self):
        superuser = User.objects.create_superuser(
            username="root-admin", password="pass12345", company=self.company, branch=self.branch
        )
        self.client.force_login(superuser)
        resp = self.client.get(CUSTOMERS_ADMIN_URL)

        self.assertEqual(resp.status_code, 200, resp.content)
        rows = list(resp.context_data["cl"].result_list)
        self.assertIn(self.other_company.pk, {row.company_id for row in rows})

    def test_ci_check_reports_the_scope_as_installed(self):
        """حارس CI: التضييق المركزي مركّب، ولا تسجيل بلا تضييق."""
        problems = [check for check in checks.run_checks() if getattr(check, "id", "") in ("core.E001", "core.W001")]
        self.assertEqual(problems, [])
