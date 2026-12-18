"""L-010: إلغاء تغيير بريد معلّق لحساب المدير بلا حارس حساب المدير.

العيب على الكود:
- `UserViewSet.reset_password` كان يمرّ بحارس حساب المدير
  (`_assert_admin_account_guard`)، لكن `cancel_email_change` — وهو تدخّل
  في بريد الحساب نفسه — كان يمرّ بصلاحية `core:manage` وحدها.
- حامل `core:manage` (مدير مستخدمين مقيّد بفرع) كان يقدر يلغي تغيير
  البريد المعلّق على حساب المدير: يقطع على المدير تصحيح بريده، ويُبقيه
  على عنوان قديم، ويقطع طريق استعادته إن كان العنوان القديم لا يصله.
- ونفس الثغرة على الحسابات على مستوى الشركة: مدير فرع يلغي تغيير بريد
  حساب عام فيؤثر في حساب يرى كل الفروع.

الإصلاح: نفس الحارس المستخدم في إعادة تعيين كلمة المرور
(`closing_account=False` لأن الإلغاء لا يُنقص عدد المديرين).
"""

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import User
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role, seed_default_roles
from retail.tests import make_company


class CancelEmailChangeGuardTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = make_company()
        cls.admin.email = "admin@example.com"
        cls.admin.save(update_fields=["email"])
        # مدير مستخدمين مقيّد بفرع: يملك core:manage وليس مديرًا فعليًا.
        manager_role = Role.objects.create(company=cls.company, code="users_manager", name_ar="مدير مستخدمين")
        RolePermission.objects.create(
            role=manager_role, permission=Permission.objects.get(module__code="core", action="manage")
        )
        RolePermission.objects.create(
            role=manager_role, permission=Permission.objects.get(module__code="core", action="view")
        )
        cls.users_manager = User.objects.create_user(
            username="users-manager",
            password="pass12345",
            role=User.Role.VIEWER,
            company=cls.company,
            branch=cls.branch,
        )
        assign_role(cls.users_manager, manager_role, cls.company, cls.branch)

    def _client(self, user):
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    def _pending_change(self, target, email="new-admin@example.com"):
        target.pending_email = email
        target.save(update_fields=["pending_email"])
        return email

    def _cancel(self, actor, target):
        return self._client(actor).post(f"/api/core/users/{target.pk}/cancel-email-change/", {}, format="json")

    def test_branch_users_manager_cannot_cancel_admin_pending_change(self):
        """حارس حساب المدير يمنع إلغاء تغيير بريده المعلّق بصلاحية core:manage."""
        self._pending_change(self.admin)

        resp = self._cancel(self.users_manager, self.admin)

        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("حساب المدير محمي", str(resp.data))
        self.admin.refresh_from_db()
        self.assertEqual(self.admin.pending_email, "new-admin@example.com")

    def test_branch_user_cannot_cancel_company_level_account(self):
        """حساب على مستوى الشركة (بلا فرع) لا يديره مستخدم مقيّد بفرع."""
        shared = User.objects.create_user(
            username="shared", password="pass12345", company=self.company, branch=None
        )
        self._pending_change(shared, email="shared@example.com")

        resp = self._cancel(self.users_manager, shared)

        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("على مستوى الشركة", str(resp.data))
        shared.refresh_from_db()
        self.assertEqual(shared.pending_email, "shared@example.com")

    def test_admin_can_still_cancel_a_regular_employee_change(self):
        """المدير يلغي تغيير بريد موظف عادي كما كان — الحارس لا يوسّع نفسه."""
        employee = User.objects.create_user(
            username="emp2",
            password="pass12345",
            email="emp2@example.com",
            company=self.company,
            branch=self.branch,
        )
        self._pending_change(employee, email="emp2-new@example.com")

        resp = self._cancel(self.admin, employee)

        self.assertEqual(resp.status_code, 200, resp.content)
        employee.refresh_from_db()
        self.assertEqual(employee.pending_email, "")
