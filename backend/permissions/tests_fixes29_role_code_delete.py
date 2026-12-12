"""fixes29 (ملحق) — كود الدور الافتراضي غير قابل للتعديل، وسباق حذف
الإسناد يرد 403 لا 500، وسجل الحذف يُكتب بعد نجاح الحذف بمعرّف صحيح."""

from unittest import mock

from django.test import TestCase
from rest_framework.test import APIClient

from audit.models import AuditLog
from core.models import User
from permissions.models import Role, UserRole
from permissions.services import PermissionEscalation, assign_role, seed_default_roles
from purchasing.tests import make_company

ROLES_URL = "/api/permissions/roles/"
USER_ROLES_URL = "/api/permissions/user-roles/"


class RoleCodeImmutableTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.admin = make_company()
        self.roles = seed_default_roles(self.company)
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def test_default_role_code_is_immutable(self):
        admin_role = self.roles["admin"]
        resp = self.client.patch(f"{ROLES_URL}{admin_role.pk}/", {"code": "admin_renamed"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        admin_role.refresh_from_db()
        self.assertEqual(admin_role.code, "admin")

    def test_default_role_name_stays_editable(self):
        admin_role = self.roles["admin"]
        resp = self.client.patch(f"{ROLES_URL}{admin_role.pk}/", {"name_ar": "المدير العام (معدّل)"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        admin_role.refresh_from_db()
        self.assertEqual(admin_role.name_ar, "المدير العام (معدّل)")

    def test_custom_role_code_stays_editable(self):
        role = Role.objects.create(company=self.company, code="custom_one", name_ar="دور مخصص")
        resp = self.client.patch(f"{ROLES_URL}{role.pk}/", {"code": "custom_two"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        role.refresh_from_db()
        self.assertEqual(role.code, "custom_two")


class AssignmentDeleteRaceTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.admin = make_company()
        self.roles = seed_default_roles(self.company)
        self.user = User.objects.create_user(
            username="acc_del", password="x", role=User.Role.ACCOUNTANT, company=self.company, branch=self.branch
        )
        self.assignment = assign_role(self.user, self.roles["accountant"], self.company, self.branch)
        # إسناد ثانٍ حتى لا يقع الحذف على «آخر إسناد».
        assign_role(self.user, self.roles["viewer"], self.company, self.branch)
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def test_delete_race_returns_403_not_500(self):
        with mock.patch.object(
            UserRole, "delete", side_effect=PermissionEscalation("لا يمكنك حذف آخر إسناد دور لمستخدم.")
        ):
            resp = self.client.delete(f"{USER_ROLES_URL}{self.assignment.pk}/")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertTrue(UserRole.objects.filter(pk=self.assignment.pk).exists())
        self.assertFalse(
            AuditLog.objects.filter(resource_type="user_role", action="delete").exists(),
            "سجل حذف كاذب بعد فشل الحذف",
        )

    def test_delete_logs_after_success_with_object_id(self):
        old_pk = self.assignment.pk
        resp = self.client.delete(f"{USER_ROLES_URL}{old_pk}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        self.assertFalse(UserRole.objects.filter(pk=old_pk).exists())
        row = AuditLog.objects.filter(resource_type="user_role", action="delete").order_by("-id").first()
        self.assertIsNotNone(row)
        self.assertEqual(row.object_id, old_pk)
