"""إدارة الشركة كلها (فروع، سنوات مالية، إعدادات محاسبية، موديولات، الفرع النشط).

الثغرة: هذه الواجهات كانت تكفيها صلاحية عادية — core:create/edit/delete،
accounting:edit/post، core:manage — فمدير فرع واحد يغيّر ما يعمل به كل
فرع: ينشئ فرعًا أو يعدّله، يفتح سنة مالية ويقفلها، يربط حسابات الشركة
المحاسبية، يفعّل موديولات، أو يختار لنفسه أي فرع (وحساب بلا فرع يختار
أي فرع في الشركة).

المحمي هنا: كل إجراء على مستوى الشركة يحتاج صلاحية كل الفروع
(core:branch_all)، والقراءة تبقى متاحة، والمدير يعمل كما كان، ومستخدم
شركة أخرى يُمنع.
"""

import datetime

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import Branch, User
from core.services import create_company_with_setup
from core.tests_branch_scoping import make_company
from modules.services import activate_core_modules
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role, seed_default_roles

BRANCH_ADMIN_PERMISSIONS = [
    ("core", "view"),
    ("core", "create"),
    ("core", "edit"),
    ("core", "delete"),
    ("core", "manage"),
    ("accounting", "view"),
    ("accounting", "create"),
    ("accounting", "edit"),
    ("accounting", "delete"),
    ("accounting", "post"),
    ("modules", "view"),
    # modules:manage (٢٣/١٢): بوابة التفعيل صارت صلاحية الموديول نفسه لا
    # core:manage. الدور هنا يملكها عمدًا ليبقى الحارس المفحوص هو نطاق الشركة
    # (assert_company_wide_admin) ورسالته «كل الفروع».
    ("modules", "manage"),
]


def _make_role(company, code, name_ar, pairs):
    role = Role.objects.create(company=company, code=code, name_ar=name_ar)
    for module_code, action in pairs:
        permission = Permission.objects.get(module__code=module_code, action=action)
        RolePermission.objects.create(role=role, permission=permission)
    return role


class CompanyWideAdminTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.main_branch, cls.admin = make_company()
        cls.branch2 = Branch.objects.create(company=cls.company, name="فرع ثانٍ")
        # مدير فرع: كل صلاحيات الإدارة العادية داخل فرعه — وبلا core:branch_all.
        role = _make_role(cls.company, "branch_admin", "مدير فرع", BRANCH_ADMIN_PERMISSIONS)
        cls.branch_admin = User.objects.create_user(
            username="branch-admin",
            password="pass12345",
            role=User.Role.VIEWER,
            company=cls.company,
            branch=cls.branch2,
        )
        assign_role(cls.branch_admin, role, cls.company, cls.branch2)

    def setUp(self):
        self.branch_client = APIClient()
        self.branch_client.force_authenticate(user=self.branch_admin)
        self.admin_client = APIClient()
        self.admin_client.force_authenticate(user=self.admin)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.branch_admin.refresh_from_db()

    # ── الفروع ────────────────────────────────────────────────────
    def test_branch_admin_cannot_create_branch(self):
        resp = self.branch_client.post("/api/core/branches/", {"name": "فرع جديد"}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("كل الفروع", str(resp.data["detail"]))
        self.assertFalse(Branch.objects.filter(company=self.company, name="فرع جديد").exists())

    def test_branch_admin_cannot_edit_or_delete_branch(self):
        resp = self.branch_client.patch(f"/api/core/branches/{self.branch2.pk}/", {"name": "اسم معدل"}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        resp = self.branch_client.delete(f"/api/core/branches/{self.main_branch.pk}/")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertTrue(Branch.objects.filter(pk=self.main_branch.pk).exists())

    def test_branch_admin_can_still_read_branches(self):
        resp = self.branch_client.get("/api/core/branches/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_admin_can_create_and_edit_branch(self):
        resp = self.admin_client.post("/api/core/branches/", {"name": "فرع ثالث"}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        branch_id = resp.data["id"]
        resp = self.admin_client.patch(f"/api/core/branches/{branch_id}/", {"name": "فرع ثالث م"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.admin_client.delete(f"/api/core/branches/{branch_id}/")
        self.assertEqual(resp.status_code, 204, resp.content)

    # ── السنوات المالية (إنشاء، تعديل، حذف، إقفال، إعادة فتح) ────────
    def _new_fiscal_year_body(self, name="سنة 2031"):
        return {"name": name, "start_date": "2031-01-01", "end_date": "2031-12-31"}

    def test_branch_admin_cannot_create_fiscal_year(self):
        resp = self.branch_client.post("/api/core/fiscal-years/", self._new_fiscal_year_body(), format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("كل الفروع", str(resp.data["detail"]))

    def test_branch_admin_cannot_edit_or_delete_fiscal_year(self):
        fy = self.company.fiscal_years.first()
        resp = self.branch_client.patch(f"/api/core/fiscal-years/{fy.pk}/", {"name": "اسم"}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        resp = self.branch_client.delete(f"/api/core/fiscal-years/{fy.pk}/")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertTrue(self.company.fiscal_years.filter(pk=fy.pk).exists())

    def test_branch_admin_cannot_close_or_reopen_fiscal_year(self):
        fy = self.company.fiscal_years.first()
        resp = self.branch_client.post(f"/api/core/fiscal-years/{fy.pk}/close/", {}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("كل الفروع", str(resp.data["detail"]))
        resp = self.branch_client.post(f"/api/core/fiscal-years/{fy.pk}/reopen/", {}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_admin_can_create_fiscal_year(self):
        resp = self.admin_client.post("/api/core/fiscal-years/", self._new_fiscal_year_body(), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertTrue(resp.data["id"])

    def test_branch_admin_can_still_read_fiscal_years(self):
        resp = self.branch_client.get("/api/core/fiscal-years/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

    # ── الإعدادات المحاسبية ─────────────────────────────────────────
    def test_branch_admin_cannot_patch_accounting_settings(self):
        resp = self.branch_client.patch("/api/accounting/account-settings/", {}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("كل الفروع", str(resp.data["detail"]))

    def test_branch_admin_can_still_read_accounting_settings(self):
        resp = self.branch_client.get("/api/accounting/account-settings/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_admin_can_patch_accounting_settings(self):
        resp = self.admin_client.patch("/api/accounting/account-settings/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

    # ── الموديولات والأنشطة ────────────────────────────────────────
    def test_branch_admin_cannot_activate_module(self):
        resp = self.branch_client.post("/api/modules/activate/", {"code": "assets"}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("كل الفروع", str(resp.data["detail"]))

    def test_branch_admin_cannot_deactivate_module(self):
        resp = self.branch_client.post("/api/modules/deactivate/", {"code": "retail"}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_branch_admin_cannot_activate_activity(self):
        resp = self.branch_client.post("/api/modules/activate-activity/", {"activity": "medical"}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_admin_can_activate_module(self):
        resp = self.admin_client.post("/api/modules/activate/", {"code": "assets"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(resp.data["is_active"])

    # ── الفرع النشط (set-branch) ───────────────────────────────────
    def test_branch_admin_cannot_move_itself_to_another_branch(self):
        resp = self.branch_client.post("/api/core/users/set-branch/", {"branch": self.main_branch.pk}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.branch_admin.refresh_from_db()
        self.assertEqual(self.branch_admin.branch_id, self.branch2.pk)

    def test_branchless_user_cannot_pick_a_branch(self):
        """حساب بلا فرع كان يختار أي فرع في الشركة بلا branch:all."""
        role = _make_role(self.company, "branchless", "بلا فرع", [("core", "view")])
        user = User.objects.create_user(
            username="branchless",
            password="pass12345",
            role=User.Role.VIEWER,
            company=self.company,
            branch=None,
        )
        assign_role(user, role, self.company, None)
        client = APIClient()
        client.force_authenticate(user=user)
        resp = client.post("/api/core/users/set-branch/", {"branch": self.branch2.pk}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("غير مرتبط بفرع", str(resp.data["detail"]))
        user.refresh_from_db()
        self.assertIsNone(user.branch_id)

    def test_branch_admin_can_keep_its_own_branch(self):
        resp = self.branch_client.post("/api/core/users/set-branch/", {"branch": self.branch2.pk}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.branch_admin.refresh_from_db()
        self.assertEqual(self.branch_admin.branch_id, self.branch2.pk)

    def test_admin_can_switch_branch_and_back_to_all(self):
        resp = self.admin_client.post("/api/core/users/set-branch/", {"branch": self.branch2.pk}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.admin.refresh_from_db()
        self.assertEqual(self.admin.branch_id, self.branch2.pk)
        resp = self.admin_client.post("/api/core/users/set-branch/", {"branch": "all"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.admin.refresh_from_db()
        self.assertIsNone(self.admin.branch_id)


class OtherCompanyDeniedTests(TestCase):
    """مستخدم شركة أخرى: لا يرى ولا يعدّل ولا يفعّل شيئًا في هذه الشركة."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.main_branch, cls.admin = make_company()
        cls.branch2 = Branch.objects.create(company=cls.company, name="فرع ثانٍ")
        cls.fy = cls.company.fiscal_years.first()
        cls.other_company = create_company_with_setup(name="شركة أخرى")
        activate_core_modules(cls.other_company)
        other_roles = seed_default_roles(cls.other_company)
        cls.other_branch = cls.other_company.branches.filter(is_main=True).first()
        cls.other_admin = User.objects.create_user(
            username="other-admin",
            password="pass12345",
            role=User.Role.ADMIN,
            company=cls.other_company,
            branch=cls.other_branch,
        )
        assign_role(cls.other_admin, other_roles["admin"], cls.other_company, cls.other_branch)

    def setUp(self):
        self.other_client = APIClient()
        self.other_client.force_authenticate(user=self.other_admin)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.other_company.refresh_from_db()

    def test_other_company_cannot_see_or_touch_branches(self):
        resp = self.other_client.get("/api/core/branches/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual({row["company"] for row in resp.data}, {self.other_company.pk})
        resp = self.other_client.patch(f"/api/core/branches/{self.branch2.pk}/", {"name": "اختراق"}, format="json")
        self.assertEqual(resp.status_code, 404, resp.content)
        resp = self.other_client.delete(f"/api/core/branches/{self.main_branch.pk}/")
        self.assertEqual(resp.status_code, 404, resp.content)

    def test_other_company_cannot_touch_fiscal_year(self):
        resp = self.other_client.get(f"/api/core/fiscal-years/{self.fy.pk}/", format="json")
        self.assertEqual(resp.status_code, 404, resp.content)
        resp = self.other_client.post(f"/api/core/fiscal-years/{self.fy.pk}/close/", {}, format="json")
        self.assertEqual(resp.status_code, 404, resp.content)

    def test_other_company_cannot_activate_module_here(self):
        """?company= لا يحوّل الإجراء لشركة أخرى: يبقى في شركة المستخدم."""
        from modules.models import CompanyModule

        def state(company):
            return (
                CompanyModule.objects.filter(company=company, module__code="assets")
                .values_list("is_active", flat=True)
                .first()
            )

        before = state(self.company)
        resp = self.other_client.post(
            f"/api/modules/activate/?company={self.company.pk}", {"code": "assets"}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(state(self.company), before)
        self.assertTrue(state(self.other_company))

    def test_other_company_activates_its_own_module(self):
        resp = self.other_client.post("/api/modules/activate/", {"code": "assets"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_branch_list_is_its_own(self):
        resp = self.other_client.get("/api/core/branches/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertNotIn(self.main_branch.pk, {row["id"] for row in resp.data})


class FiscalYearDatesSanityTests(TestCase):
    """حماية من انزلاق التاريخ في اختبارات هذه الوحدة."""

    def test_future_year_used_in_tests_is_still_future(self):
        self.assertGreater(datetime.date(2031, 1, 1), datetime.date.today())
