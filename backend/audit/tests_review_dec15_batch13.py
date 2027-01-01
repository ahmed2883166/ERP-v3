"""مراجعة 15/12/2026 — الدفعة 13 (سجل التدقيق): أحداث الشركة العامة
(أدوار/نسخ/تصفير/إعدادات) لا تُعرض لمستخدم مقيّد بفرع.
"""

from django.test import TestCase
from rest_framework.test import APIClient

from audit.models import AuditLog
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_core_modules
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role, seed_default_roles


def make_company():
    company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    activate_core_modules(company)
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    return company, branch, roles


class AuditCompanyWideEventsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.roles = make_company()
        cls.other_branch = cls.company.branches.create(name="فرع ثانٍ")
        role = Role.objects.create(company=cls.company, code="branch-viewer", name_ar="قارئ فرع")
        RolePermission.objects.get_or_create(
            role=role, permission=Permission.objects.get(module__code="audit", action="view")
        )
        cls.user = User.objects.create_user(
            username="branch-user", password="x123456", company=cls.company, branch=cls.branch
        )
        assign_role(cls.user, role, cls.company, cls.branch)
        AuditLog.objects.create(
            company=cls.company, action="create", resource_type="role", label="دور مدير", branch=None
        )
        AuditLog.objects.create(company=cls.company, action="backup", resource_type="backup", label="نسخة", branch=None)
        AuditLog.objects.create(company=cls.company, action="reset", resource_type="reset", label="تصفير", branch=None)
        AuditLog.objects.create(
            company=cls.company, action="update", resource_type="company", label="إعدادات", branch=None
        )
        AuditLog.objects.create(
            company=cls.company,
            action="post",
            resource_type="sales_invoice",
            label="فاتورة فرعي",
            branch=cls.branch,
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_branch_user_does_not_see_company_wide_admin_events(self):
        resp = self.client.get("/api/audit/logs/")
        self.assertEqual(resp.status_code, 200, resp.content)
        types = {row["resource_type"] for row in resp.data["results"]}
        self.assertIn("sales_invoice", types)
        self.assertNotIn("role", types)
        self.assertNotIn("backup", types)
        self.assertNotIn("reset", types)
        self.assertNotIn("company", types)

    def test_company_wide_admin_still_sees_everything(self):
        admin_role = self.roles["admin"]
        admin = User.objects.create_user(
            username="company-admin", password="x123456", company=self.company, branch=self.branch
        )
        assign_role(admin, admin_role, self.company, self.branch)
        self.client.force_authenticate(user=admin)
        resp = self.client.get("/api/audit/logs/")
        self.assertEqual(resp.status_code, 200, resp.content)
        types = {row["resource_type"] for row in resp.data["results"]}
        self.assertTrue({"role", "backup", "reset", "company", "sales_invoice"} <= types, types)
