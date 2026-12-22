"""حذف الدور وإدارة الأدوار المشتركة بين الفروع.

الثغرة الأولى: حذف دور مسند لمستخدمين كان مسموحًا؛ الإسناد يُحذف معه
(CASCADE) فيرجع المستخدم إلى حقل User.role القديم — احتياطي أوسع في حالات
كثيرة (admin قديم = كل الصلاحيات) — أي أن حذف دور كان يمنح صلاحيات.

الثغرة الثانية: مدير فرع يعدّل دورًا يعمل به فرع آخر (الدور كائن على
مستوى الشركة)، فتتغيّر صلاحيات فرع لا يديره.

المحمي هنا: حذف دور مسند مرفوض برسالة واضحة، والحذف لمسار آخر مسموح،
وتعديل دور مستخدم خارج فرع الفاعل يحتاج كل الفروع، والقراءة متاحة.
"""

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import Branch, User
from core.tests_branch_scoping import make_company
from permissions.models import Permission, Role, RolePermission, UserRole
from permissions.services import PermissionEscalation, assign_role, assert_role_unassigned

ROLE_MANAGER_PERMISSIONS = [
    ("core", "view"),
    ("permissions", "view"),
    ("permissions", "create"),
    ("permissions", "edit"),
    ("permissions", "delete"),
    ("permissions", "manage"),
    ("retail", "view"),
]


def _make_role(company, code, name_ar, pairs):
    role = Role.objects.create(company=company, code=code, name_ar=name_ar)
    for module_code, action in pairs:
        permission = Permission.objects.get(module__code=module_code, action=action)
        RolePermission.objects.create(role=role, permission=permission)
    return role


class RoleDeleteAssignedTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.admin = make_company()
        self.roles = {r.code: r for r in Role.objects.filter(company=self.company)}
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)
        self.clerk = User.objects.create_user(
            username="clerk-role",
            password="pass12345",
            role=User.Role.VIEWER,
            company=self.company,
            branch=self.branch,
        )

    def test_deleting_role_assigned_to_another_user_is_blocked(self):
        # كود غير محجوز: "cashier" صار دورًا افتراضيًا مبذورًا (بند 40).
        role = _make_role(self.company, "teller", "أمين خزينة", [("retail", "view")])
        assign_role(self.clerk, role, self.company, self.branch)
        resp = self.client.delete(f"/api/permissions/roles/{role.pk}/")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("مسند إلى", str(resp.data["detail"]))
        self.assertTrue(Role.objects.filter(pk=role.pk).exists())
        self.assertTrue(UserRole.objects.filter(user=self.clerk, role=role).exists())

    def test_deleting_unassigned_role_still_works(self):
        role = _make_role(self.company, "temp", "دور مؤقت", [("retail", "view")])
        resp = self.client.delete(f"/api/permissions/roles/{role.pk}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        self.assertFalse(Role.objects.filter(pk=role.pk).exists())

    def test_deleting_role_after_removing_assignment_works(self):
        role = _make_role(self.company, "cashier2", "أمين خزينة ٢", [("retail", "view")])
        assignment = assign_role(self.clerk, role, self.company, self.branch)
        # حارس آخر إسناد: يُسند للعميل دور آخر أولًا ثم يُحذف الإسناد.
        assign_role(self.clerk, self.roles["viewer"], self.company, self.branch)
        assignment.delete()
        resp = self.client.delete(f"/api/permissions/roles/{role.pk}/")
        self.assertEqual(resp.status_code, 204, resp.content)

    def test_model_delete_guard_blocks_assigned_role(self):
        """حارس المصدر: أي مسار حذف — لا الواجهة وحدها."""
        role = _make_role(self.company, "cashier3", "أمين خزينة ٣", [("retail", "view")])
        assign_role(self.clerk, role, self.company, self.branch)
        with self.assertRaises(PermissionEscalation):
            role.delete()
        self.assertTrue(Role.objects.filter(pk=role.pk).exists())
        with self.assertRaises(PermissionEscalation):
            assert_role_unassigned(role)

    def test_fallback_legacy_role_not_reachable_through_delete(self):
        """المستخدم لا يرجع لحقل الدور القديم بحذف دوره: الإسناد باقٍ."""
        role = _make_role(self.company, "cashier4", "أمين خزينة ٤", [("retail", "view")])
        assign_role(self.clerk, role, self.company, self.branch)
        self.clerk.role = User.Role.ADMIN
        self.clerk.save(update_fields=["role"])
        resp = self.client.delete(f"/api/permissions/roles/{role.pk}/")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertTrue(UserRole.objects.filter(user=self.clerk, role=role).exists())


class RoleSharedAcrossBranchesTests(TestCase):
    def setUp(self):
        self.company, self.main_branch, self.admin = make_company()
        self.branch2 = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        manager_role = _make_role(self.company, "role_manager", "مدير أدوار فرع", ROLE_MANAGER_PERMISSIONS)
        self.manager = User.objects.create_user(
            username="branch-role-manager",
            password="pass12345",
            role=User.Role.VIEWER,
            company=self.company,
            branch=self.branch2,
        )
        assign_role(self.manager, manager_role, self.company, self.branch2)
        self.manager_client = APIClient()
        self.manager_client.force_authenticate(user=self.manager)
        self.admin_client = APIClient()
        self.admin_client.force_authenticate(user=self.admin)

        self.own_user = User.objects.create_user(
            username="own-branch-user",
            password="pass12345",
            role=User.Role.VIEWER,
            company=self.company,
            branch=self.branch2,
        )
        self.other_user = User.objects.create_user(
            username="other-branch-user",
            password="pass12345",
            role=User.Role.VIEWER,
            company=self.company,
            branch=self.main_branch,
        )

    def test_branch_manager_cannot_edit_role_used_by_another_branch(self):
        shared = _make_role(self.company, "shared", "دور مشترك", [("retail", "view")])
        assign_role(self.other_user, shared, self.company, self.main_branch)
        resp = self.manager_client.patch(
            f"/api/permissions/roles/{shared.pk}/",
            {"permission_codes": ["retail:view", "core:view"]},
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("كل الفروع", str(resp.data["detail"]))
        self.assertEqual(
            sorted(rp.permission.code for rp in shared.role_permissions.select_related("permission__module")),
            ["retail:view"],
        )

    def test_branch_manager_can_edit_role_used_only_in_own_branch(self):
        local = _make_role(self.company, "local", "دور الفرع", [("retail", "view")])
        assign_role(self.own_user, local, self.company, self.branch2)
        resp = self.manager_client.patch(
            f"/api/permissions/roles/{local.pk}/",
            {"name_ar": "دور الفرع المعدل"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        local.refresh_from_db()
        self.assertEqual(local.name_ar, "دور الفرع المعدل")

    def test_branch_manager_cannot_edit_role_assigned_company_wide(self):
        shared = _make_role(self.company, "shared2", "دور بلا فرع", [("retail", "view")])
        assign_role(self.other_user, shared, self.company, None)
        resp = self.manager_client.patch(f"/api/permissions/roles/{shared.pk}/", {"name_ar": "اسم"}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_branch_manager_cannot_delete_role_used_by_another_branch(self):
        shared = _make_role(self.company, "shared3", "دور مشترك ٣", [("retail", "view")])
        assign_role(self.other_user, shared, self.company, self.main_branch)
        resp = self.manager_client.delete(f"/api/permissions/roles/{shared.pk}/")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertTrue(Role.objects.filter(pk=shared.pk).exists())

    def test_company_admin_can_edit_shared_role(self):
        shared = _make_role(self.company, "shared4", "دور مشترك ٤", [("retail", "view")])
        assign_role(self.other_user, shared, self.company, self.main_branch)
        resp = self.admin_client.patch(
            f"/api/permissions/roles/{shared.pk}/", {"description": "وصف جديد"}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_branch_manager_can_still_list_roles(self):
        resp = self.manager_client.get("/api/permissions/roles/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_other_company_role_is_invisible(self):
        from core.services import create_company_with_setup
        from permissions.services import seed_default_roles

        other = create_company_with_setup(name="شركة الأدوار الأخرى")
        seed_default_roles(other)
        other_role = Role.objects.filter(company=other).first()
        resp = self.admin_client.get(f"/api/permissions/roles/{other_role.pk}/", format="json")
        self.assertEqual(resp.status_code, 404, resp.content)
        resp = self.admin_client.patch(f"/api/permissions/roles/{other_role.pk}/", {"name_ar": "اسم"}, format="json")
        self.assertEqual(resp.status_code, 404, resp.content)
        resp = self.admin_client.delete(f"/api/permissions/roles/{other_role.pk}/")
        self.assertEqual(resp.status_code, 404, resp.content)
        self.assertTrue(Role.objects.filter(pk=other_role.pk).exists())
