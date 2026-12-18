"""M-029: دور فيه core:branch_all يُسند على مستوى الشركة، لا على فرع.

العيب قبل الإصلاح: core:branch_all تعمل على الشركة كلها (صاحبها غير مقيّد
بفرع، وأدواره كلها تُحتسب في أي فرع)، فإسناد دور يحملها على فرع واحد كان
يوهم بقيد غير موجود — الإسناد يقول «فرع» والصلاحية تعمل على كل الفروع.

الإصلاح هنا على مسار المستخدم وحده:
- assign_role ترفض (برسالة عربية) إسناد دور فيه core:branch_all على فرع،
  وتطلب إسناده بلا فرع.
- واجهة إسناد الأدوار ترفض الحالة نفسها بـ403 قبل الحفظ.
- هجرة permissions.0021 تنقل الإسنادات القائمة من فرع إلى بلا فرع بنفس
  النطاق الفعلي (لا فقدان وصول).

حساب الصلاحيات نفسه (get_user_permissions/can_view_all_branches) لم يتغير
عمدًا: المعنى لم يكن المشكلة، الإسناد الذي يوهم بالقيد هو المشكلة.
"""

from importlib import import_module

from django.apps import apps as global_apps
from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.models import Branch, User
from core.permissions import can_view_all_branches
from core.services import create_company_with_setup
from modules.services import activate_core_modules
from permissions.models import UserRole
from permissions.services import PermissionEscalation, assign_role, role_permission_codes, seed_default_roles

USER_ROLES_URL = "/api/permissions/user-roles/"


class BranchAllAssignmentTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = create_company_with_setup(name="شركة كل الفروع")
        seed_default_chart(cls.company)
        activate_core_modules(cls.company)
        cls.roles = seed_default_roles(cls.company)
        cls.main = cls.company.branches.filter(is_main=True).first()
        cls.second = Branch.objects.create(company=cls.company, name="فرع ثانٍ")
        # مالك الشركة: حامل دور admin بإسناد على مستوى الشركة، وهو من يسند الأدوار.
        cls.owner = User.objects.create_user(
            username="owner",
            password="pass12345",
            role=User.Role.ADMIN,
            company=cls.company,
            branch=cls.main,
        )
        assign_role(cls.owner, cls.roles["admin"], cls.company, None)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.owner)

    def _user(self, username, branch):
        user = User.objects.create_user(
            username=username,
            password="pass12345",
            role=User.Role.VIEWER,
            company=self.company,
            branch=branch,
        )
        assign_role(user, self.roles["viewer"], self.company, branch)
        return user

    # ── طبقة الخدمة ────────────────────────────────────────────────
    def test_service_rejects_branch_scoped_branch_all_role(self):
        """إسناد دور فيه branch_all على فرع يُرفض ولا يُنشئ إسنادًا."""
        target = self._user("branch-clerk", self.second)
        with self.assertRaises(PermissionEscalation) as ctx:
            assign_role(target, self.roles["admin"], self.company, self.second, actor=self.owner)
        self.assertIn("بلا فرع", str(ctx.exception))
        self.assertFalse(UserRole.objects.filter(user=target, role=self.roles["admin"]).exists())

    def test_service_allows_company_wide_branch_all_role(self):
        """الإسناد على مستوى الشركة (بلا فرع) يمر وينشئ إسنادًا عامًا."""
        target = self._user("company-ops", self.second)
        assignment = assign_role(target, self.roles["admin"], self.company, None, actor=self.owner)
        self.assertIsNone(assignment.branch_id)
        self.assertTrue(can_view_all_branches(target, self.company))

    def test_service_allows_branch_scoped_role_without_branch_all(self):
        """دور بلا branch_all يُسند على فرع كالمعتاد — الحارس على branch_all وحده."""
        target = self._user("accountant-branch", self.second)
        assignment = assign_role(target, self.roles["accountant"], self.company, self.second, actor=self.owner)
        self.assertEqual(assignment.branch_id, self.second.pk)

    # ── مسار الواجهة ───────────────────────────────────────────────
    def test_api_rejects_branch_scoped_branch_all_assignment(self):
        target = self._user("api-branch-clerk", self.second)
        resp = self.client.post(
            USER_ROLES_URL,
            {"user": target.pk, "role": self.roles["admin"].pk, "branch": self.second.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("بلا فرع", str(resp.data["detail"]))
        self.assertFalse(UserRole.objects.filter(user=target, role=self.roles["admin"]).exists())

    def test_api_allows_company_wide_branch_all_assignment(self):
        target = self._user("api-company-ops", self.second)
        resp = self.client.post(
            USER_ROLES_URL,
            {"user": target.pk, "role": self.roles["admin"].pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertIsNone(UserRole.objects.get(pk=resp.data["id"]).branch_id)

    def test_new_company_admin_assignment_is_company_wide(self):
        """إنشاء شركة جديدة: إسناد مديرها على مستوى الشركة، لا على الفرع الرئيسي."""
        from core.services import create_company_with_full_setup

        result = create_company_with_full_setup(
            name="شركة جديدة بلا فرع إسناد",
            manager_data={"username": "new-company-manager", "password": "pass12345"},
        )
        company = result["company"]
        admin_assignment = (
            UserRole.objects.filter(company=company, role__company=company, role__code="admin", user__company=company)
            .order_by("pk")
            .first()
        )
        self.assertIsNotNone(admin_assignment)
        self.assertIsNone(admin_assignment.branch_id)

    def test_role_assigned_on_branch_cannot_gain_branch_all(self):
        """إضافة core:branch_all لدور مسند على فرع تُرفض برسالة تطلب نقل الإسنادات."""
        role = self.roles["accountant"]
        holder = self._user("branch-accountant", self.second)
        assign_role(holder, role, self.company, self.second, actor=self.owner)
        self.assertTrue(UserRole.objects.filter(role=role, branch__isnull=False).exists())
        codes = sorted(role_permission_codes(role) | {"core:branch_all"})
        resp = self.client.patch(f"/api/permissions/roles/{role.pk}/", {"permission_codes": codes}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("بلا فرع", str(resp.data))

    # ── البيانات القائمة ───────────────────────────────────────────
    def test_legacy_branch_scoped_assignment_still_grants_all_branches(self):
        """إسناد قديم أُنشئ داخليًا (بلا actor) يبقى بنفس النطاق حتى تُنقله الهجرة."""
        target = self._user("legacy-ops", self.main)
        UserRole.objects.create(user=target, role=self.roles["admin"], company=self.company, branch=self.main)
        self.assertTrue(can_view_all_branches(target, self.company))

    def test_migration_moves_branch_all_assignment_to_company_wide(self):
        """الهجرة تنقل الإسناد إلى مستوى الشركة وتُبقي النطاق الفعلي كما هو."""
        target = self._user("migrated-ops", self.main)
        assignment = UserRole.objects.create(
            user=target, role=self.roles["admin"], company=self.company, branch=self.main
        )
        self.assertEqual(assignment.branch_id, self.main.pk)

        migration = import_module("permissions.migrations.0021_branch_all_assignments_company_wide")
        migration.forwards(global_apps, None)

        assignment.refresh_from_db()
        self.assertIsNone(assignment.branch_id)
        self.assertTrue(can_view_all_branches(target, self.company))

    def test_migration_drops_duplicate_branch_row_when_company_wide_exists(self):
        """لو الإسناد العام موجودًا، الإسناد الفرعي المكرر يُحذف لا يُكرَّر."""
        target = self._user("dup-ops", self.main)
        assign_role(target, self.roles["admin"], self.company, None)
        UserRole.objects.create(user=target, role=self.roles["admin"], company=self.company, branch=self.main)

        migration = import_module("permissions.migrations.0021_branch_all_assignments_company_wide")
        migration.forwards(global_apps, None)

        self.assertFalse(UserRole.objects.filter(user=target, role=self.roles["admin"], branch__isnull=False).exists())
        self.assertEqual(
            UserRole.objects.filter(user=target, role=self.roles["admin"], branch__isnull=True).count(),
            1,
        )
