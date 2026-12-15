"""منح الصلاحيات الحساسة وإدارة إسناد المدير: المسارين المسدودين.

1) دور قائم يحمل صلاحية حساسة (بيانات مرتبات/إدارة الصلاحيات) لا يُسند
   إلا من المدير العام — في الإسناد المباشر وفي إنشاء مستخدم بدور.
2) إسناد دور مدير الشركة لا يعدّله غير مدير آخر، ولا يُخفض آخر إسناد
   يمنح الإدارة في الشركة.
"""

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from modules.services import activate_activity, activate_core_modules
from permissions.models import Permission, Role, RolePermission, UserRole
from permissions.services import assign_role, seed_default_roles


class SensitiveGrantGuardTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = create_company_with_setup(name="شركة الحساس")
        seed_default_chart(cls.company)
        activate_core_modules(cls.company)
        activate_activity(cls.company, "retail")
        cls.roles = seed_default_roles(cls.company)
        cls.branch = cls.company.branches.filter(is_main=True).first()
        # مدير مفوّض: يملك كل صلاحيات العرض + إدارة الصلاحيات + بيانات
        # المرتبات — أي يملك الحساسة بنفسه، والفارق الوحيد أنه ليس admin.
        all_view = list(Permission.objects.filter(action="view").values_list("module__code", "action"))
        cls.delegate_role = cls._role(
            "delegate",
            "مدير مفوض",
            all_view
            + [
                ("core", "manage"),
                ("permissions", "manage"),
                ("permissions", "create"),
                ("permissions", "edit"),
                ("permissions", "delete"),
                ("reports", "view_payroll"),
            ],
        )
        # دور قائم يحمل صلاحية مرتبات حساسة.
        cls.payroll_role = cls._role(
            "payroll_reader", "قارئ مرتبات", [("reports", "view"), ("reports", "view_payroll")]
        )
        cls.admin = cls._user("company_admin", cls.roles["admin"])
        cls.delegate = cls._user("delegate", cls.delegate_role)
        cls.victim = cls._user("victim", cls.roles["viewer"])

    @classmethod
    def _role(cls, code, name_ar, pairs):
        role = Role.objects.create(company=cls.company, code=code, name_ar=name_ar)
        for module_code, action in pairs:
            RolePermission.objects.create(
                role=role, permission=Permission.objects.get(module__code=module_code, action=action)
            )
        return role

    @classmethod
    def _user(cls, username, role):
        user = User.objects.create_user(
            username=username, password="pass1234", role="viewer", company=cls.company, branch=cls.branch
        )
        assign_role(user, role, cls.company, cls.branch)
        return user

    def setUp(self):
        self.client = APIClient()

    def test_delegate_cannot_assign_an_existing_sensitive_role(self):
        self.client.force_authenticate(user=self.delegate)
        resp = self.client.post(
            "/api/permissions/user-roles/",
            {"user": self.victim.pk, "role": self.payroll_role.pk, "branch": self.branch.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("مقصور على المدير العام", resp.json()["detail"])
        self.assertFalse(UserRole.objects.filter(user=self.victim, role=self.payroll_role).exists())

    def test_delegate_cannot_create_a_user_with_a_sensitive_role(self):
        self.client.force_authenticate(user=self.delegate)
        resp = self.client.post(
            "/api/core/users/",
            {
                "username": "new_payroll_user",
                "password": "Str0ng-Pass!2026",
                "role": "payroll_reader",
                "branch": self.branch.pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertFalse(User.objects.filter(username="new_payroll_user").exists())

    def test_admin_can_still_assign_the_sensitive_role(self):
        self.client.force_authenticate(user=self.admin)
        resp = self.client.post(
            "/api/permissions/user-roles/",
            {"user": self.victim.pk, "role": self.payroll_role.pk, "branch": self.branch.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_non_admin_cannot_downgrade_the_company_admin_assignment(self):
        admin_assignment = UserRole.objects.get(user=self.admin, role=self.roles["admin"])
        self.client.force_authenticate(user=self.delegate)
        resp = self.client.patch(
            f"/api/permissions/user-roles/{admin_assignment.pk}/",
            {"role": self.roles["viewer"].pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        admin_assignment.refresh_from_db()
        self.assertEqual(admin_assignment.role_id, self.roles["admin"].pk)

    def test_second_admin_can_be_downgraded_but_the_last_one_cannot(self):
        first_assignment = UserRole.objects.get(user=self.admin, role=self.roles["admin"])
        second_admin = self._user("second_admin", self.roles["admin"])
        # مديران: الثاني يخفض إسناد الأول (يبقى هو مديرًا).
        self.client.force_authenticate(user=second_admin)
        resp = self.client.patch(
            f"/api/permissions/user-roles/{first_assignment.pk}/",
            {"role": self.roles["viewer"].pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        # الإسناد الباقي هو آخر إسناد إدارة: مدير مفوّض لا يخفضه.
        last_assignment = UserRole.objects.get(user=second_admin, role=self.roles["admin"])
        delegate = self._user("delegate2", self.delegate_role)
        self.client.force_authenticate(user=delegate)
        resp = self.client.patch(
            f"/api/permissions/user-roles/{last_assignment.pk}/",
            {"role": self.roles["viewer"].pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("آخر إسناد يمنح الإدارة", resp.json()["detail"])
        last_assignment.refresh_from_db()
        self.assertEqual(last_assignment.role_id, self.roles["admin"].pk)
