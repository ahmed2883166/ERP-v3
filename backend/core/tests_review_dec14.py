"""مراجعة 14/12/2026 — استيلاء مدير فرع على حساب عام.

الثغرة: الصفوف بلا فرع تظهر في نطاق كل فرع (قاعدة المشروع)، فكان مدير
فرع يجد حسابًا على مستوى الشركة في قائمته ويصفّر كلمة مروره (أو يعدّل
بطاقته) فيدخل به ويرى كل الفروع. الآن: إدارة الحساب العام لمدير الشركة.
"""

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import User
from core.tests_branch_scoping import make_company
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role

BRANCH_MANAGER_PERMISSIONS = [("core", "view"), ("core", "manage")]


def _make_role(company, code, name_ar, pairs):
    role = Role.objects.create(company=company, code=code, name_ar=name_ar)
    for module_code, action in pairs:
        RolePermission.objects.create(
            role=role,
            permission=Permission.objects.get(module__code=module_code, action=action),
        )
    return role


class CompanyWideAccountTakeoverTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = make_company()
        role = _make_role(cls.company, "branch_manager", "مدير فرع", BRANCH_MANAGER_PERMISSIONS)
        cls.manager = User.objects.create_user(
            username="branch-manager",
            password="pass12345",
            role=User.Role.VIEWER,
            company=cls.company,
            branch=cls.branch,
        )
        assign_role(cls.manager, role, cls.company, cls.branch)
        # حساب على مستوى الشركة (بلا فرع) — يظهر في نطاق كل فرع.
        cls.company_user = User.objects.create_user(
            username="company-wide",
            password="OriginalPass!2026",
            role=User.Role.ACCOUNTANT,
            company=cls.company,
            branch=None,
        )
        assign_role(cls.company_user, role, cls.company, None)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.manager)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.company_user.refresh_from_db()

    def test_branch_manager_cannot_reset_company_wide_password(self):
        resp = self.client.post(
            f"/api/core/users/{self.company_user.pk}/reset-password/",
            {"password": "Hijack!2026x"},
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        self.company_user.refresh_from_db()
        self.assertTrue(self.company_user.check_password("OriginalPass!2026"))

    def test_branch_manager_cannot_edit_company_wide_account(self):
        resp = self.client.patch(
            f"/api/core/users/{self.company_user.pk}/",
            {"is_active": False},
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        self.company_user.refresh_from_db()
        self.assertTrue(self.company_user.is_active)

    def test_branch_manager_cannot_pull_branch_all_account_into_his_branch(self):
        """الربط بفرع المدير كان خطوة أولى للاستيلاء: بعدها يصبح الحساب
        داخل نطاقه فيصفّر كلمة مروره ويدخل به بصلاحية كل الفروع."""
        ops_role = _make_role(self.company, "ops_all", "كل الفروع", [("core", "view"), ("core", "branch_all")])
        ops = User.objects.create_user(
            username="ops-all",
            password="OpsPass!2026",
            role=User.Role.VIEWER,
            company=self.company,
            branch=None,
        )
        assign_role(ops, ops_role, self.company, None)
        resp = self.client.patch(f"/api/core/users/{ops.pk}/", {"branch": self.branch.pk}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        ops.refresh_from_db()
        self.assertIsNone(ops.branch_id)
        # ولا يكتمل الاستيلاء بتصفير كلمة المرور بعدها.
        resp = self.client.post(
            f"/api/core/users/{ops.pk}/reset-password/",
            {"password": "Hijack!2026x"},
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        ops.refresh_from_db()
        self.assertTrue(ops.check_password("OpsPass!2026"))

    def test_branch_manager_can_complete_assignment_within_his_scope(self):
        """الاستثناء المقصود يبقى: حساب عام بصلاحيات لا تزيد على صلاحيات
        المدير يُربط بفرعه (استكمال التعيين) بلا كسب صلاحية."""
        resp = self.client.patch(f"/api/core/users/{self.company_user.pk}/", {"branch": self.branch.pk}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.company_user.refresh_from_db()
        self.assertEqual(self.company_user.branch_id, self.branch.pk)
