"""حارس آخر إسناد دور، وحارس حذف دور ما زال مصدر صلاحيات حقل الدور القديم.

بند 5: حذف آخر إسناد لمستخدم لم يكن له حارس؛ get_user_permissions يسقط عندها
إلى احتياطي User.role فيمنح صلاحيات غير مسندة بصمت.

بند 15: حذف الدور كان يمنع الإسنادات القائمة فقط، فيبقى من لا إسناد له وحقل
دوره يحمل كود الدور على صلاحيات قديمة بعد حذفه — بلا دور في النظام يقابلها.
"""

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_core_modules
from permissions.models import Permission, Role, RolePermission, UserRole
from permissions.services import (
    PermissionEscalation,
    assign_role,
    get_user_permissions,
    seed_default_roles,
)

PASSWORD = "Secret-123-x"


def make_company():
    company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    activate_core_modules(company)
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    admin = User.objects.create_user(
        username="admin",
        password=PASSWORD,
        role=User.Role.ADMIN,
        company=company,
        branch=branch,
    )
    assign_role(admin, roles["admin"], company, branch)
    return company, branch, admin, roles


def make_role(company, code, name_ar, pairs):
    role = Role.objects.create(company=company, code=code, name_ar=name_ar)
    for module_code, action in pairs:
        RolePermission.objects.create(
            role=role,
            permission=Permission.objects.get(module__code=module_code, action=action),
        )
    return role


class LastAssignmentGuardTests(TestCase):
    """بند 5: لا يُحذف آخر إسناد دور لمستخدم داخل شركته."""

    def setUp(self):
        self.company, self.branch, self.admin, self.roles = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)
        self.clerk = User.objects.create_user(
            username="clerk",
            password=PASSWORD,
            role=User.Role.VIEWER,
            company=self.company,
            branch=self.branch,
        )
        self.assignment = assign_role(self.clerk, self.roles["viewer"], self.company, self.branch)

    def test_deleting_last_assignment_is_refused(self):
        response = self.client.delete(f"/api/permissions/user-roles/{self.assignment.pk}/")
        self.assertEqual(response.status_code, 403, response.content)
        self.assertIn("آخر إسناد", str(response.data["detail"]))
        self.assertTrue(UserRole.objects.filter(pk=self.assignment.pk).exists())
        # الصلاحيات لم تتغيّر: لا سقوط إلى احتياطي الحقل القديم.
        self.assertNotEqual(get_user_permissions(self.clerk, self.company, self.branch), set())

    def test_model_delete_guard_blocks_last_assignment(self):
        """حارس المصدر: أي مسار حذف — لا الواجهة وحدها."""
        with self.assertRaises(PermissionEscalation):
            self.assignment.delete()
        self.assertTrue(UserRole.objects.filter(pk=self.assignment.pk).exists())

    def test_assignment_can_be_deleted_when_another_role_remains(self):
        extra_role = make_role(self.company, "auditor_x", "مدقق", [("audit", "view")])
        extra = assign_role(self.clerk, extra_role, self.company, self.branch)
        response = self.client.delete(f"/api/permissions/user-roles/{self.assignment.pk}/")
        self.assertEqual(response.status_code, 204, response.content)
        self.assertTrue(UserRole.objects.filter(pk=extra.pk).exists())
        self.assertEqual(get_user_permissions(self.clerk, self.company, self.branch), {"audit:view"})

    def test_guard_is_per_company(self):
        """حذف إسناد في شركة لا يبيح حذف إسناد في أخرى — كل شركة على حدة."""
        response = self.client.delete(f"/api/permissions/user-roles/{self.assignment.pk}/")
        self.assertEqual(response.status_code, 403, response.content)
        self.assertTrue(UserRole.objects.filter(pk=self.assignment.pk).exists())


class RoleDeleteLegacyFallbackGuardTests(TestCase):
    """بند 15: حذف الدور لا يترك مستخدميه على صلاحيات الحقل القديم."""

    def setUp(self):
        self.company, self.branch, self.admin, self.roles = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def test_role_used_by_legacy_field_user_is_not_deleted(self):
        """دور افتراضي ما زال حقل الدور القديم لمستخدمين يشير إليه."""
        role = self.roles["accountant"]
        legacy = User.objects.create_user(
            username="legacy",
            password=PASSWORD,
            role=User.Role.ACCOUNTANT,
            company=self.company,
            branch=self.branch,
        )
        # مستخدم بلا أي إسناد: حقل الدور القديم لا يمنح صلاحيات (هجرة 0017)،
        # والحارس يبقى: حذف الدور يُبقي حقلًا يشير إلى كود بلا دور.
        self.assertEqual(get_user_permissions(legacy, self.company, self.branch), set())
        response = self.client.delete(f"/api/permissions/roles/{role.pk}/")
        self.assertEqual(response.status_code, 403, response.content)
        self.assertIn("حقل الدور القديم", str(response.data["detail"]))
        self.assertTrue(Role.objects.filter(pk=role.pk).exists())
        with self.assertRaises(PermissionEscalation):
            role.delete()
        self.assertTrue(Role.objects.filter(pk=role.pk).exists())

    def test_custom_role_code_has_no_legacy_map_so_delete_passes(self):
        """كود مخصص لا تقابله خريطة احتياطية: حذف دوره لا يترك صلاحيات قديمة."""
        role = make_role(self.company, "legacy_clerk", "دور قديم", [("retail", "view")])
        legacy = User.objects.create_user(
            username="legacy_custom",
            password=PASSWORD,
            role="legacy_clerk",
            company=self.company,
            branch=self.branch,
        )
        self.assertEqual(get_user_permissions(legacy, self.company, self.branch), set())
        response = self.client.delete(f"/api/permissions/roles/{role.pk}/")
        self.assertEqual(response.status_code, 204, response.content)

    def test_role_assigned_inside_own_branch_is_not_deleted(self):
        """دور يعمل به مستخدم في فرع الفاعل نفسه: الحارس يمنعه لا يمرّره."""
        role = make_role(self.company, "branch_clerk", "دور فرعي", [("retail", "view")])
        clerk = User.objects.create_user(
            username="branch_clerk_user",
            password=PASSWORD,
            role=User.Role.VIEWER,
            company=self.company,
            branch=self.branch,
        )
        assign_role(clerk, role, self.company, self.branch)
        response = self.client.delete(f"/api/permissions/roles/{role.pk}/")
        self.assertEqual(response.status_code, 403, response.content)
        self.assertIn("مسند إلى", str(response.data["detail"]))
        self.assertTrue(UserRole.objects.filter(user=clerk, role=role).exists())

    def test_unused_role_without_legacy_users_is_deleted(self):
        role = make_role(self.company, "temp_x", "دور مؤقت", [("retail", "view")])
        response = self.client.delete(f"/api/permissions/roles/{role.pk}/")
        self.assertEqual(response.status_code, 204, response.content)
        self.assertFalse(Role.objects.filter(pk=role.pk).exists())

    def test_role_with_explicit_assignment_for_legacy_code_user_can_be_deleted(self):
        """بعد إسناد دور صريح للمستخدم، لم يبق حقل دوره مصدرًا للصلاحيات."""
        role = make_role(self.company, "legacy_clerk2", "دور قديم ٢", [("retail", "view")])
        legacy = User.objects.create_user(
            username="legacy2",
            password=PASSWORD,
            role=User.Role.ACCOUNTANT,
            company=self.company,
            branch=self.branch,
        )
        assign_role(legacy, self.roles["viewer"], self.company, self.branch)
        response = self.client.delete(f"/api/permissions/roles/{role.pk}/")
        self.assertEqual(response.status_code, 204, response.content)
