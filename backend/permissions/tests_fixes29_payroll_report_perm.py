"""fixes29 — صلاحية reports:view_payroll: تقريرا الرواتب والتأمينات
يحتاجان إجراءً مستقلاً فوق reports:view، وباقي التقارير تفضل على view."""

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import User
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role, role_permission_codes, seed_default_roles
from purchasing.tests import make_company

PAYROLL_URL = "/api/reports/payroll-tax/"
INSURANCE_URL = "/api/reports/social-insurance/"
# تقرير عادي بصلاحية reports:view وحدها — قائمة الدخل بقت تحت
# reports:view_financials (قرار ٢/١) فما تصلحش ضابطًا هنا.
NORMAL_REPORT_URL = "/api/reports/stock/"
ROLES_URL = "/api/permissions/roles/"


class PayrollReportPermissionTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.admin = make_company()
        self.roles = seed_default_roles(self.company)
        self.client = APIClient()

    def _user(self, username, role, role_field=User.Role.ACCOUNTANT):
        user = User.objects.create_user(
            username=username, password="x", role=role_field, company=self.company, branch=self.branch
        )
        assign_role(user, role, self.company, self.branch)
        return user

    def _role_with(self, code, pairs):
        role = Role.objects.create(company=self.company, code=code, name_ar=code)
        for module_code, action in pairs:
            RolePermission.objects.create(
                role=role, permission=Permission.objects.get(module__code=module_code, action=action)
            )
        return role

    def test_accountant_has_reports_view_but_not_payroll(self):
        accountant = self._user("acc", self.roles["accountant"])
        self.client.force_authenticate(user=accountant)
        for url in (PAYROLL_URL, INSURANCE_URL):
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 403, (url, resp.content))
        resp = self.client.get(NORMAL_REPORT_URL)
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_new_permission_grants_both_reports(self):
        role = self._role_with("payroll_reader", [("core", "view"), ("reports", "view"), ("reports", "view_payroll")])
        reader = self._user("reader", role)
        self.client.force_authenticate(user=reader)
        for url in (PAYROLL_URL, INSURANCE_URL):
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 200, (url, resp.content))

    def test_admin_has_the_new_permission(self):
        self.client.force_authenticate(user=self.admin)
        for url in (PAYROLL_URL, INSURANCE_URL):
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 200, (url, resp.content))

    def test_finance_manager_sees_payroll_and_financial_reports(self):
        manager = self._user("fin_mgr", self.roles["finance_manager"])
        self.client.force_authenticate(user=manager)
        for url in (PAYROLL_URL, INSURANCE_URL, NORMAL_REPORT_URL):
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 200, (url, resp.content))
        # قراءة مالية بلا ترحيل ولا حذف.
        perms = {
            f"{rp.permission.module.code}:{rp.permission.action}"
            for rp in self.roles["finance_manager"].role_permissions.select_related("permission__module")
        }
        self.assertIn("accounting:view", perms)
        self.assertNotIn("accounting:post", perms)
        self.assertNotIn("accounting:delete", perms)
        self.assertIn("reports:view_payroll", perms)

    def test_only_admin_can_grant_view_payroll(self):
        # مدير مالي يملك الصلاحية وpermissions:edit — لا يمنحها لغيره.
        manager_role = self.roles["finance_manager"]
        for module_code, action in (
            ("permissions", "view"),
            ("permissions", "edit"),
            ("permissions", "create"),
        ):
            RolePermission.objects.get_or_create(
                role=manager_role, permission=Permission.objects.get(module__code=module_code, action=action)
            )
        manager = self._user("fin_mgr2", manager_role)
        self.client.force_authenticate(user=manager)
        resp = self.client.post(
            ROLES_URL,
            {
                "code": "payroll_reader_2",
                "name_ar": "قارئ رواتب",
                "permission_codes": ["core:view", "reports:view", "reports:view_payroll"],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("المدير العام", str(resp.json()["detail"]))
        self.assertFalse(Role.objects.filter(company=self.company, code="payroll_reader_2").exists())

    def test_admin_can_grant_view_payroll(self):
        self.client.force_authenticate(user=self.admin)
        resp = self.client.post(
            ROLES_URL,
            {
                "code": "payroll_reader_3",
                "name_ar": "قارئ رواتب",
                "permission_codes": ["core:view", "reports:view", "reports:view_payroll"],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_viewer_does_not_get_payroll_reports(self):
        viewer = self._user("viewer", self.roles["viewer"], role_field=User.Role.VIEWER)
        self.client.force_authenticate(user=viewer)
        resp = self.client.get(PAYROLL_URL)
        self.assertEqual(resp.status_code, 403, resp.content)
        resp = self.client.get(NORMAL_REPORT_URL)
        self.assertEqual(resp.status_code, 200, resp.content)


class AdminOnlyGrantDeltaTests(TestCase):
    """fixes29 (ملحق) — حارس المنح الحساس على **الفرق** لا على كل أكواد الدور.

    دور فيه reports:view_payroll أصلاً (finance_manager) لازم يفضل قابلاً
    للتعديل وإعادة التسمية من صاحب permissions:edit؛ الممنوع هو إضافة
    الصلاحية لدور لا يملكها.
    """

    def setUp(self):
        self.company, self.branch, self.admin = make_company()
        self.roles = seed_default_roles(self.company)
        self.client = APIClient()
        manager_role = self.roles["finance_manager"]
        for module_code, action in (("permissions", "view"), ("permissions", "edit"), ("permissions", "create")):
            RolePermission.objects.get_or_create(
                role=manager_role, permission=Permission.objects.get(module__code=module_code, action=action)
            )
        self.manager_role = manager_role
        self.manager = User.objects.create_user(
            username="fin_mgr_delta", password="x", role=User.Role.ACCOUNTANT, company=self.company, branch=self.branch
        )
        assign_role(self.manager, manager_role, self.company, self.branch)
        self.client.force_authenticate(user=self.manager)

    def test_role_that_already_has_payroll_stays_editable_by_non_admin(self):
        resp = self.client.patch(
            f"{ROLES_URL}{self.manager_role.pk}/",
            {"name_ar": "المدير المالي (معدّل)"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.manager_role.refresh_from_db()
        self.assertEqual(self.manager_role.name_ar, "المدير المالي (معدّل)")

    def test_non_admin_still_cannot_add_payroll_to_another_role(self):
        # دور مكوّن من صلاحيات يملكها المدير المالي فعلًا، فالحارس الوحيد
        # اللي يقف في الطريق هو حارس المنح الحساس.
        target = Role.objects.create(company=self.company, code="plain_reader", name_ar="قارئ")
        for module_code, action in (("core", "view"), ("reports", "view")):
            RolePermission.objects.create(
                role=target, permission=Permission.objects.get(module__code=module_code, action=action)
            )
        codes = sorted(role_permission_codes(target)) + ["reports:view_payroll"]
        resp = self.client.patch(
            f"{ROLES_URL}{target.pk}/",
            {"permission_codes": codes},
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("المدير العام", str(resp.json()["detail"]))
        self.assertNotIn("reports:view_payroll", role_permission_codes(target))
