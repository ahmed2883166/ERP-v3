"""fixes23 G17: حدود شركة الإسناد + محاسب بلا حذف."""

from django.core.exceptions import ValidationError
from django.test import TestCase

from core.models import Branch, User
from core.services import create_company_with_setup
from modules.services import activate_core_modules
from permissions.models import RolePermission, UserRole
from permissions.services import (
    DEFAULT_ROLE_PERMISSIONS,
    assign_role,
    get_user_permissions,
    seed_default_roles,
)


class Fixes23G17Tests(TestCase):
    def setUp(self):
        self.company_a = create_company_with_setup(name="شركة أ")
        self.company_b = create_company_with_setup(name="شركة ب")
        activate_core_modules(self.company_a)
        activate_core_modules(self.company_b)
        self.roles_a = seed_default_roles(self.company_a)
        self.roles_b = seed_default_roles(self.company_b)
        self.branch_a = self.company_a.branches.filter(is_main=True).first()
        self.branch_b = self.company_b.branches.filter(is_main=True).first()
        self.user_a = User.objects.create_user(
            username="user_a",
            password="x",
            role=User.Role.ACCOUNTANT,
            company=self.company_a,
            branch=self.branch_a,
        )

    def test_cross_company_role_grants_nothing(self):
        # إسناد دور مدير شركة ب لمستخدم شركة أ داخل شركة أ (تجاوز الخدمة)
        UserRole.objects.create(user=self.user_a, role=self.roles_b["admin"], company=self.company_a)
        self.assertEqual(get_user_permissions(self.user_a, self.company_a), set())

    def test_assign_role_refuses_cross_company(self):
        with self.assertRaises(ValueError):
            assign_role(self.user_a, self.roles_b["admin"], self.company_a)
        with self.assertRaises(ValueError):
            assign_role(self.user_a, self.roles_a["accountant"], self.company_a, self.branch_b)
        other = Branch.objects.create(company=self.company_b, name="فرع ب2")
        with self.assertRaises(ValueError):
            assign_role(self.user_a, self.roles_a["accountant"], self.company_b, other)

    def test_model_clean_refuses_cross_company(self):
        bad = UserRole(user=self.user_a, role=self.roles_b["admin"], company=self.company_a)
        with self.assertRaises(ValidationError):
            bad.full_clean()

    def test_valid_assignment_still_works(self):
        assign_role(self.user_a, self.roles_a["accountant"], self.company_a, self.branch_a)
        perms = get_user_permissions(self.user_a, self.company_a)
        self.assertIn("accounting:post", perms)
        self.assertFalse(any(p.endswith(":delete") for p in perms), perms)

    def test_accountant_seed_has_no_delete(self):
        self.assertFalse([p for p in DEFAULT_ROLE_PERMISSIONS["accountant"] if p[1] == "delete"])
        granted = RolePermission.objects.filter(role=self.roles_a["accountant"], permission__action="delete")
        self.assertEqual(granted.count(), 0)
        # باقي الأدوار الافتراضية غير المدير بلا حذف أيضًا
        for code in ("hr", "sales"):
            self.assertFalse([p for p in DEFAULT_ROLE_PERMISSIONS[code] if p[1] == "delete"], code)
