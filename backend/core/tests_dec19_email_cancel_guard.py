"""L-010 — إلغاء تغيير بريد معلّق يمر بحارس حساب المدير.

كان ``cancel-email-change`` مفتوحًا لكل من يملك ``core:manage``: مدير فرع
يلغي تغيير بريد مدير الشركة (فيعود بريده القديم هو الفعّال ويُقفل تصحيح
بريده الجديد)، أو يلغي تغيير بريد مدير آخر — بينما تصفير كلمة المرور
وإيقاف الحساب على المسار نفسه يمرّان بحارس حساب المدير. الحارس نفسه الآن
على الإلغاء، بلا حارس «آخر مدير» (الإلغاء لا يُنقص عدد المديرين).
"""

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import User
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role, seed_default_roles
from retail.tests import make_company


def _grant(company, code, pairs, user, branch):
    """دور مخصص بصلاحيات محددة — لدور لا يمنح ما لا نريد."""
    role = Role.objects.create(company=company, code=code, name_ar=code)
    for module_code, action in pairs:
        RolePermission.objects.create(
            role=role,
            permission=Permission.objects.get(module__code=module_code, action=action),
        )
    assign_role(user, role, company, branch)
    return role


def _admin_user(company, branch, username):
    user = User.objects.create_user(
        username=username,
        password="pass1234",
        role=User.Role.ADMIN,
        company=company,
        branch=branch,
    )
    assign_role(user, seed_default_roles(company)["admin"], company, branch)
    return user


class PendingEmailChangeAdminGuardTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin_user = make_company()

    def setUp(self):
        self.client = APIClient()

    def _pending_admin_target(self):
        target = _admin_user(self.company, self.branch, "boss")
        target.pending_email = "new-boss@example.com"
        target.save(update_fields=["pending_email"])
        return target

    def _branch_manager(self):
        """مدير فرع بصلاحية core:manage وحدها — بلا دور admin."""
        user = User.objects.create_user(
            username="branch-manager",
            password="pass1234",
            company=self.company,
            branch=self.branch,
        )
        _grant(self.company, "branch-manager", [("core", "manage")], user, self.branch)
        return user

    def test_branch_manager_cannot_cancel_a_company_admin_email_change(self):
        target = self._pending_admin_target()
        self.client.force_authenticate(user=self._branch_manager())
        resp = self.client.post(f"/api/core/users/{target.pk}/cancel-email-change/", {}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        target.refresh_from_db()
        self.assertEqual(target.pending_email, "new-boss@example.com")

    def test_another_company_admin_can_cancel(self):
        target = self._pending_admin_target()
        other_admin = _admin_user(self.company, self.branch, "admin2")
        self.client.force_authenticate(user=other_admin)
        resp = self.client.post(f"/api/core/users/{target.pk}/cancel-email-change/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        target.refresh_from_db()
        self.assertEqual(target.pending_email, "")

    def test_cancelling_a_plain_user_email_change_still_works(self):
        """الحارس على حساب المدير وحده — موظف عادي لا يتغير مساره."""
        employee = User.objects.create_user(
            username="employee",
            password="pass1234",
            company=self.company,
            branch=self.branch,
        )
        employee.pending_email = "emp-new@example.com"
        employee.save(update_fields=["pending_email"])
        self.client.force_authenticate(user=self._branch_manager())
        resp = self.client.post(f"/api/core/users/{employee.pk}/cancel-email-change/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        employee.refresh_from_db()
        self.assertEqual(employee.pending_email, "")
