"""مراجعة 14/12/2026 — الدفعة 8: حارس الإسناد العام.

12) تعديل/سحب إسناد دور عام (بلا فرع) كان يفحص permissions:edit بدل
    permissions:manage — من يملك تعديل الأدوار دون صلاحية الإسناد
    كان يغيّر إسنادًا على مستوى الشركة كلها.
"""

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from modules.services import activate_core_modules
from permissions.models import Permission, Role, RolePermission, UserRole
from permissions.services import seed_default_roles


class CompanyWideAssignmentGuardTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة الصلاحيات")
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        self.roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()

        # دور عام (بلا فرع) يملك permissions:edit وview فقط — بلا manage
        self.role = Role.objects.create(company=self.company, code="editor", name_ar="محرر")
        for code in (("permissions", "view"), ("permissions", "edit")):
            permission = Permission.objects.get(module__code=code[0], action=code[1])
            RolePermission.objects.create(role=self.role, permission=permission)
        self.editor = User.objects.create_user(
            username="editor",
            password="<redacted>",
            company=self.company,
            branch=self.branch,
        )
        UserRole.objects.create(user=self.editor, role=self.role, company=self.company, branch=None)

        # إسناد دور عام لمستخدم آخر على مستوى الشركة
        self.target = User.objects.create_user(
            username="target",
            password="<redacted>",
            company=self.company,
            branch=self.branch,
        )
        self.assignment = UserRole.objects.create(
            user=self.target, role=self.roles["viewer"], company=self.company, branch=None
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.editor)

    def test_editing_a_company_wide_assignment_needs_the_assign_permission(self):
        resp = self.client.patch(
            f"/api/permissions/user-roles/{self.assignment.pk}/",
            {"role": self.roles["accountant"].pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assignment.refresh_from_db()
        self.assertEqual(self.assignment.role_id, self.roles["viewer"].pk)

    def test_deleting_a_company_wide_assignment_needs_the_assign_permission(self):
        resp = self.client.delete(f"/api/permissions/user-roles/{self.assignment.pk}/")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertTrue(UserRole.objects.filter(pk=self.assignment.pk).exists())
