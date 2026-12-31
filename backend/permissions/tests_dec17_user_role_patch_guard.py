"""بند 4/2 — تبديل مستخدم إسناد الدور بـPATCH يتجاوز حارس التعديل الذاتي.

الحارس كان على المستخدم الوارد في الطلب وحده. مستخدم له إسناد واحد يبدّل
حقل user في الإسناد إلى شخص آخر، فيخرج من الإسناد بلا المرور بحرّاس الحذف
(لا تعديل ذاتي، لا آخر إسناد)، ويمكن نقل إسناد شخص آخر إلى ثالث. الإسناد
لا يُنقل بين المستخدمين: نقله حذفٌ ضمني ثم إنشاء، والمسار الصحيح حذفه
وإنشاء إسناد جديد.
"""

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_core_modules
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role, seed_default_roles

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
        username="admin", password=PASSWORD, role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(admin, roles["admin"], company, branch)
    return company, branch, admin, roles


def make_role(company, code, pairs):
    role = Role.objects.create(company=company, code=code, name_ar=code)
    for module_code, action in pairs:
        RolePermission.objects.create(
            role=role,
            permission=Permission.objects.get(module__code=module_code, action=action),
        )
    return role


class UserRolePatchGuardTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.admin, self.roles = make_company()
        self.manager_role = make_role(self.company, "perm_manager", [("permissions", "manage"), ("core", "view")])
        self.manager = User.objects.create_user(
            username="manager", password=PASSWORD, role=User.Role.VIEWER, company=self.company, branch=self.branch
        )
        self.assignment = assign_role(self.manager, self.manager_role, self.company, self.branch)
        self.other = User.objects.create_user(
            username="other", password=PASSWORD, role=User.Role.VIEWER, company=self.company, branch=self.branch
        )
        assign_role(self.other, self.roles["viewer"], self.company, self.branch)
        self.client = APIClient()
        self.client.force_authenticate(user=self.manager)

    def _patch(self, payload):
        return self.client.patch(f"/api/permissions/user-roles/{self.assignment.pk}/", payload, format="json")

    def test_cannot_move_own_assignment_to_another_user(self):
        resp = self._patch({"user": self.other.pk, "role": self.roles["viewer"].pk})
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assignment.refresh_from_db()
        self.assertEqual(self.assignment.user_id, self.manager.pk)
        self.assertEqual(self.assignment.role_id, self.manager_role.pk)

    def test_cannot_move_another_users_assignment_to_a_third_user(self):
        admin_assignment = self.other.user_roles.get(company=self.company)
        resp = self.client.patch(
            f"/api/permissions/user-roles/{admin_assignment.pk}/",
            {"user": self.manager.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        admin_assignment.refresh_from_db()
        self.assertEqual(admin_assignment.user_id, self.other.pk)

    def test_cannot_edit_own_assignment_role(self):
        resp = self._patch({"role": self.roles["viewer"].pk})
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assignment.refresh_from_db()
        self.assertEqual(self.assignment.role_id, self.manager_role.pk)

    def test_duplicate_assignment_is_400_not_500(self):
        """إسناد قائم بنفس (مستخدم + دور + نطاق): 400 صريحة لا 500."""
        admin_client = APIClient()
        admin_client.force_authenticate(user=self.admin)
        resp = admin_client.post(
            "/api/permissions/user-roles/",
            {"user": self.other.pk, "role": self.roles["viewer"].pk, "branch": self.branch.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
