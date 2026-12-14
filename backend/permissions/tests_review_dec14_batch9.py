"""مراجعة 14/12/2026 — الدفعة 9: حارس آخر دور يمنح الإسناد.

دور يملك permissions:manage لكنه غير مسند لأي مستخدم لا يفتح باب الإسناد
لأحد؛ احتسابه كان يسمح بإزالة الصلاحية من آخر دور مستخدم فعلًا فيُقفل
الباب بلا رجعة.
"""

from django.test import TestCase

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from modules.services import activate_activity, activate_core_modules
from permissions.models import Permission, Role, RolePermission
from permissions.services import (
    PermissionEscalation,
    assert_keeps_assign_permission,
    assign_role,
    seed_default_roles,
)


class AssignGuardTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = create_company_with_setup(name="شركة الإسناد")
        seed_default_chart(cls.company)
        activate_core_modules(cls.company)
        activate_activity(cls.company, "retail")
        seed_default_roles(cls.company)
        cls.branch = cls.company.branches.filter(is_main=True).first()
        permission = Permission.objects.get(module__code="permissions", action="manage")

        cls.holder = Role.objects.create(company=cls.company, code="assigner", name_ar="مسند")
        RolePermission.objects.create(role=cls.holder, permission=permission)
        cls.user = User.objects.create_user(
            username="assigner", password="pass1234", role="viewer", company=cls.company, branch=cls.branch
        )
        assign_role(cls.user, cls.holder, cls.company, cls.branch)

        # دور يمنح الصلاحية نفسها لكنه غير مسند لأحد.
        cls.ghost = Role.objects.create(company=cls.company, code="ghost", name_ar="شبح")
        RolePermission.objects.create(role=cls.ghost, permission=permission)

    def test_unassigned_role_does_not_keep_the_door_open(self):
        with self.assertRaises(PermissionEscalation):
            assert_keeps_assign_permission(self.user, self.company, self.holder, [])

    def test_role_assigned_to_active_user_keeps_the_door_open(self):
        second = User.objects.create_user(
            username="second", password="pass1234", role="viewer", company=self.company, branch=self.branch
        )
        assign_role(second, self.ghost, self.company, self.branch)
        assert_keeps_assign_permission(self.user, self.company, self.holder, [])
