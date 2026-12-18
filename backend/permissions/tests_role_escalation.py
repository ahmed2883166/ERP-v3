"""حارس تصعيد الصلاحيات: إسناد الأدوار وتعديل صلاحياتها.

القاعدة المحمية: من يسند دورًا لا يمنح ما لا يملك، ولا يعدّل إسناد نفسه،
ودور admin محمي من غير admin آخر، ولا تُزال صلاحية الإسناد من آخر دور
يمنحها.
"""

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from modules.services import activate_activity, activate_core_modules
from permissions.models import Permission, Role, RolePermission
from permissions.services import (
    PermissionEscalation,
    assign_role,
    assert_keeps_assign_permission,
    seed_default_roles,
)


class RoleEscalationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = create_company_with_setup(name="شركة التصعيد")
        seed_default_chart(cls.company)
        activate_core_modules(cls.company)
        activate_activity(cls.company, "retail")
        cls.roles = seed_default_roles(cls.company)
        cls.branch = cls.company.branches.filter(is_main=True).first()

        # مدير مستخدمين: يدير المستخدمين (core:manage) لكنه بلا صلاحية الإسناد.
        cls.user_admin_role = cls._make_role(
            "user_admin",
            "مدير مستخدمين",
            [("core", "view"), ("core", "manage"), ("permissions", "view")],
        )
        # مسند أدوار: يملك permissions:manage وبعض الصلاحيات — لا كلها.
        cls.assigner_role = cls._make_role(
            "role_assigner",
            "مسند أدوار",
            [
                ("core", "view"),
                ("permissions", "view"),
                ("permissions", "manage"),
                ("permissions", "create"),
                ("permissions", "edit"),
                ("permissions", "delete"),
                ("retail", "view"),
            ],
        )
        # دور أصغر: عرض تجزئة فقط — إسناده مسموح للمسند.
        cls.small_role = cls._make_role("retail_viewer", "عارض تجزئة", [("retail", "view")])

        cls.user_admin = cls._make_user("user_admin", cls.user_admin_role)
        cls.assigner = cls._make_user("assigner", cls.assigner_role)
        cls.target = cls._make_user("target", cls.small_role)
        cls.admin = cls._make_user("company_admin", cls.roles["admin"])

    @classmethod
    def _make_role(cls, code, name_ar, pairs):
        role = Role.objects.create(company=cls.company, code=code, name_ar=name_ar)
        for module_code, action in pairs:
            permission = Permission.objects.get(module__code=module_code, action=action)
            RolePermission.objects.create(role=role, permission=permission)
        return role

    @classmethod
    def _make_user(cls, username, role):
        user = User.objects.create_user(
            username=username,
            password="pass1234",
            role="viewer",
            company=cls.company,
            branch=cls.branch,
        )
        assign_role(user, role, cls.company, cls.branch)
        return user

    def _client(self, user):
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    def _assign(self, actor, user, role):
        return self._client(actor).post(
            "/api/permissions/user-roles/",
            {"user": user.pk, "role": role.pk, "branch": self.branch.pk},
            format="json",
        )

    # ── 1) صلاحية الإسناد منفصلة عن إدارة المستخدمين ──────────────────
    def test_user_manager_without_assign_permission_is_refused(self):
        resp = self._assign(self.user_admin, self.target, self.small_role)
        self.assertEqual(resp.status_code, 403, resp.content)
        # الصلاحية موجودة في البذرة ويمنحها دور admin — الفصل عن core:manage هو الحارس
        self.assertTrue(Permission.objects.filter(module__code="permissions", action="manage").exists())

    def test_viewer_without_any_permission_is_refused(self):
        viewer = User.objects.create_user(
            username="plain_viewer", password="pass1234", role="viewer", company=self.company, branch=self.branch
        )
        assign_role(viewer, self.roles["viewer"], self.company, self.branch)
        resp = self._assign(viewer, self.target, self.small_role)
        self.assertEqual(resp.status_code, 403, resp.content)

    # ── 2) لا إسناد لدور أعلى من المُسنِد ────────────────────────────
    def test_assigning_higher_role_is_refused_with_clear_message(self):
        resp = self._assign(self.assigner, self.target, self.roles["admin"])
        self.assertEqual(resp.status_code, 403, resp.content)
        detail = resp.data["detail"]
        self.assertIn("أعلى من دورك", detail)
        self.assertIn("accounting:post", detail)  # صلاحية في admin لا يملكها المسند

    def test_assigning_allowed_role_passes(self):
        newcomer = User.objects.create_user(
            username="assignee", password="pass1234", role="viewer", company=self.company, branch=self.branch
        )
        resp = self._assign(self.assigner, newcomer, self.small_role)
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertTrue(newcomer.user_roles.filter(role=self.small_role, company=self.company).exists())

    # ── 3) لا تعديل ذاتي ─────────────────────────────────────────────
    def test_cannot_assign_a_role_to_self(self):
        resp = self._assign(self.assigner, self.assigner, self.small_role)
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("بنفسك", resp.data["detail"])

    def test_cannot_delete_own_assignment(self):
        own = self.assigner.user_roles.get(role=self.assigner_role, company=self.company)
        resp = self._client(self.assigner).delete(f"/api/permissions/user-roles/{own.pk}/")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("بنفسك", resp.data["detail"])
        self.assertTrue(self.assigner.user_roles.filter(pk=own.pk).exists())

    # ── 4) تعديل صلاحيات دور: لا منح ما لا تملك، ولا سحب ما تعتمد عليه ──
    def test_cannot_add_permission_above_actor_to_a_role(self):
        resp = self._client(self.assigner).patch(
            f"/api/permissions/roles/{self.small_role.pk}/",
            {"permission_codes": ["retail:view", "accounting:post"]},
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("accounting:post", resp.data["detail"])
        self.assertEqual(
            sorted(rp.permission.code for rp in self.small_role.role_permissions.select_related("permission__module")),
            ["retail:view"],
        )

    def test_cannot_strip_a_permission_from_own_role(self):
        resp = self._client(self.assigner).patch(
            f"/api/permissions/roles/{self.assigner_role.pk}/",
            {"permission_codes": ["core:view", "permissions:view", "permissions:manage"]},
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("دورك أنت", resp.data["detail"])
        self.assertIn("retail:view", resp.data["detail"])

    # ── 5) دور admin محمي ───────────────────────────────────────────
    def test_non_admin_cannot_edit_admin_role(self):
        # الرفض هو المقيس: أي حارس يرد 403 مقبول، وصياغته تتغيّر مع الترتيب.
        resp = self._client(self.assigner).patch(
            f"/api/permissions/roles/{self.roles['admin'].pk}/",
            {"name_ar": "اسم جديد"},
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_non_admin_cannot_delete_admin_role(self):
        resp = self._client(self.assigner).delete(f"/api/permissions/roles/{self.roles['admin'].pk}/")
        # دور admin مُسند لمالك الشركة بلا فرع (create_company_with_setup)،
        # فحارس نطاق الفرع يسبق حماية admin عمدًا: اللي برّه فرعك ما يشوفش
        # إن الدور admin من نص الرسالة. الرفض نفسه هو المطلوب هنا.
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_admin_role_protection_speaks_to_a_branch_all_actor(self):
        """مستخدم بصلاحية كل الفروع (لا يملك الدور) يرى حماية admin صريحة."""
        branch_all_role = self._make_role(
            "branch_auditor",
            "مدقق كل الفروع",
            [("core", "view"), ("core", "branch_all"), ("permissions", "view"), ("permissions", "delete")],
        )
        auditor = self._make_user("branch_auditor", branch_all_role)
        resp = self._client(auditor).delete(f"/api/permissions/roles/{self.roles['admin'].pk}/")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("admin محمي", resp.data["detail"])

    def test_another_admin_can_still_edit_admin_role(self):
        resp = self._client(self.admin).patch(
            f"/api/permissions/roles/{self.roles['admin'].pk}/",
            {"description": "وصف محدث"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_cannot_delete_role_you_hold(self):
        resp = self._client(self.assigner).delete(f"/api/permissions/roles/{self.assigner_role.pk}/")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("تملكه أنت", resp.data["detail"])

    # ── 6) لا إزالة لصلاحية الإسناد من آخر دور يمنحها ─────────────────
    def test_last_assign_permission_cannot_be_removed(self):
        # اجعل دور المسند الوحيد الذي يمنح permissions:manage
        RolePermission.objects.filter(
            role=self.roles["admin"], permission__module__code="permissions", permission__action="manage"
        ).delete()
        self.assertFalse(
            RolePermission.objects.filter(
                permission__module__code="permissions",
                permission__action="manage",
                role__company=self.company,
            )
            .exclude(role=self.assigner_role)
            .exists()
        )
        with self.assertRaises(PermissionEscalation) as ctx:
            assert_keeps_assign_permission(self.assigner, self.company, self.assigner_role, [])
        self.assertIn("آخر دور", str(ctx.exception))

    # ── 7) مسار الشركة الإداري المعتاد لا يُقفل ──────────────────────
    def test_company_admin_can_still_assign_any_role(self):
        newcomer = User.objects.create_user(
            username="newcomer", password="pass1234", role="viewer", company=self.company, branch=self.branch
        )
        resp = self._assign(self.admin, newcomer, self.roles["accountant"])
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_superuser_can_assign_any_role(self):
        boss = User.objects.create_superuser(username="root", password="pass1234", email="root@example.com")
        newcomer = User.objects.create_user(
            username="newcomer2", password="pass1234", role="viewer", company=self.company, branch=self.branch
        )
        client = APIClient()
        client.force_authenticate(user=boss)
        resp = client.post(
            f"/api/permissions/user-roles/?company={self.company.pk}",
            {"user": newcomer.pk, "role": self.roles["admin"].pk, "branch": self.branch.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
