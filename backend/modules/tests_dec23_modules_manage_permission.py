"""فصل «عرض الموديولات» عن «تفعيلها وإيقافها» (قرار المالك، ٢٣ ديسمبر ٢٠٢٦).

كانت شاشة الصلاحيات تعرض `modules:view` وحدها: مسارات التفعيل الثلاثة
تحرسها `core:manage`، فلا صلاحية مستقلة للموديول نفسه، والمالك — وهو من
يفعّل ويوقف — لا يجد في قائمته إلا «عرض الموديولات».

الآن:
  * `modules:view` للعرض وحده (الشاشة تُقرأ بها بلا أي تفعيل)،
  * `modules:manage` للتفعيل والإيقاف وتفعيل الأنشطة،
  * المشرف العام يملكها دائمًا، ومنحها مقصور على المدير العام (دور admin)،
  * وكل دور كان يفعّل فعليًا قبل الفصل (يملك `core:manage`) يأخذها بالهجرة،
    فلا تُسحب قدرة من دور قائم.
"""

from __future__ import annotations

import importlib

from django.apps import apps as django_apps
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from core.models import User
from modules.models import Module
from modules.tests import make_company
from permissions.models import Permission, Role, RolePermission
from permissions.services import (
    PermissionEscalation,
    assert_admin_only_grants,
    assign_role,
    role_permission_codes,
)

VIEW_ONLY = [("core", "view"), ("core", "branch_all"), ("modules", "view")]
MANAGE_HOLDER = [("core", "view"), ("core", "branch_all"), ("modules", "view"), ("modules", "manage")]


def _role(company, code, pairs, name_ar="دور اختبار"):
    role = Role.objects.create(company=company, code=code, name_ar=name_ar)
    for module_code, action in pairs:
        permission = Permission.objects.get(module__code=module_code, action=action)
        RolePermission.objects.create(role=role, permission=permission)
    return role


def _activity_module(activity="retail"):
    module = Module.objects.filter(activity__code=activity, is_core=False).order_by("code").first()
    assert module is not None, f"لا موديول للنشاط {activity}"
    return module.code


class ModulesManagePermissionTests(TestCase):
    def setUp(self):
        self.company, self.admin = make_company()
        self.branch = self.company.branches.filter(is_main=True).first()
        self.client = APIClient()
        self.code = _activity_module("retail")

    # ---- أدوات ----
    def _owner_with(self, pairs, username="owner"):
        """مالك الشركة نفسه بدور محدَّد الصلاحيات: يعزل أثر الصلاحية وحدها."""
        user = User.objects.create_user(
            username=username,
            password="Pass-1234-owner",
            role=User.Role.VIEWER,
            company=self.company,
            branch=self.branch,
        )
        assign_role(user, _role(self.company, f"role_{username}", pairs), self.company, self.branch)
        self.company.owner = user
        self.company.save(update_fields=["owner"])
        self.client.force_authenticate(user)
        return user

    def _activate(self, code=None):
        return self.client.post(
            f"/api/modules/activate/?company={self.company.pk}",
            {"company": self.company.pk, "code": code or self.code},
            format="json",
        )

    def _deactivate(self, code=None):
        return self.client.post(
            f"/api/modules/deactivate/?company={self.company.pk}",
            {"company": self.company.pk, "code": code or self.code},
            format="json",
        )

    # ---- ١) العرض وحده لا يفعّل ----
    def test_view_only_owner_cannot_activate_a_module(self):
        self._owner_with(VIEW_ONLY)
        resp = self._activate()
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("modules:manage", str(resp.data["detail"]))

    def test_view_only_owner_cannot_deactivate_a_module(self):
        self._owner_with(VIEW_ONLY, username="owner2")
        resp = self._deactivate()
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_view_only_owner_cannot_activate_an_activity(self):
        self._owner_with(VIEW_ONLY, username="owner3")
        resp = self.client.post(
            f"/api/modules/activate-activity/?company={self.company.pk}",
            {"company": self.company.pk, "activity": "restaurant"},
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_view_only_owner_still_reads_the_modules_screen(self):
        self._owner_with(VIEW_ONLY, username="owner4")
        resp = self.client.get(f"/api/modules/available/?company={self.company.pk}")
        self.assertEqual(resp.status_code, 200, resp.content)

    # ---- ٢) صاحب manage يفعّل ويوقف ----
    @override_settings(LICENSE_ENFORCEMENT=False)
    def test_manage_holder_can_activate_and_deactivate(self):
        self._owner_with(MANAGE_HOLDER, username="manager_owner")
        from modules.services import is_module_active

        resp = self._activate()
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(is_module_active(self.company, self.code))
        resp = self._deactivate()
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertFalse(is_module_active(self.company, self.code))

    @override_settings(LICENSE_ENFORCEMENT=False)
    def test_manage_holder_can_activate_an_activity(self):
        self._owner_with(MANAGE_HOLDER, username="activity_owner")
        resp = self.client.post(
            f"/api/modules/activate-activity/?company={self.company.pk}",
            {"company": self.company.pk, "activity": "restaurant"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)

    @override_settings(LICENSE_ENFORCEMENT=False)
    def test_manage_is_the_gate_not_core_manage(self):
        """manage وحدها تكفي: لم يعد core:manage شرطًا للتفعيل."""
        self._owner_with(MANAGE_HOLDER, username="no_core_manage")
        self.assertNotIn("core:manage", role_permission_codes(Role.objects.get(code="role_no_core_manage")))
        self.assertEqual(self._activate().status_code, 200)

    # ---- ٣) المشرف العام دائمًا ----
    @override_settings(LICENSE_ENFORCEMENT=False)
    def test_superuser_always_has_it(self):
        superuser = User.objects.create_superuser(username="root-modules", password="Pass-1234-root")
        self.client.force_authenticate(superuser)
        self.assertEqual(self._activate().status_code, 200)

    # ---- ٤) البذر والترقية ----
    def test_admin_role_is_seeded_with_modules_manage(self):
        admin_role = Role.objects.get(company=self.company, code="admin")
        self.assertIn("modules:manage", role_permission_codes(admin_role))
        self.assertIn("modules:view", role_permission_codes(admin_role))

    def test_viewer_role_stays_view_only(self):
        viewer = Role.objects.get(company=self.company, code="viewer")
        codes = role_permission_codes(viewer)
        self.assertIn("modules:view", codes)
        self.assertNotIn("modules:manage", codes)

    def test_migration_grants_manage_to_every_role_that_had_core_manage(self):
        """الأدوار القائمة لا تفقد قدرة: من كان يملك core:manage يأخذ manage."""
        migration = importlib.import_module("permissions.migrations.0026_modules_manage_permission")
        legacy = _role(self.company, "legacy_ops", [("core", "view"), ("core", "manage")])
        untouched = _role(self.company, "legacy_read", [("core", "view")])

        migration.grant_modules_manage(django_apps, None)

        self.assertIn("modules:manage", role_permission_codes(legacy))
        self.assertNotIn("modules:manage", role_permission_codes(untouched))

    def test_migration_is_idempotent(self):
        migration = importlib.import_module("permissions.migrations.0026_modules_manage_permission")
        migration.grant_modules_manage(django_apps, None)
        migration.grant_modules_manage(django_apps, None)
        self.assertEqual(
            Permission.objects.filter(module__code="modules", action="manage").count(),
            1,
        )

    # ---- ٥) منحها للمدير العام وحده ----
    def test_only_the_general_manager_may_grant_it(self):
        role = _role(self.company, "grants_roles", [("permissions", "manage")])
        holder = User.objects.create_user(
            username="perm_admin",
            password="Pass-1234-perm",
            role=User.Role.VIEWER,
            company=self.company,
            branch=self.branch,
        )
        assign_role(holder, role, self.company, self.branch)
        with self.assertRaises(PermissionEscalation) as ctx:
            assert_admin_only_grants(holder, self.company, ["modules:manage"])
        self.assertIn("modules:manage", str(ctx.exception))

    def test_general_manager_may_grant_it(self):
        admin_role = Role.objects.get(company=self.company, code="admin")
        holder = User.objects.create_user(
            username="gm",
            password="Pass-1234-gm",
            role=User.Role.ADMIN,
            company=self.company,
            branch=self.branch,
        )
        assign_role(holder, admin_role, self.company, self.branch)
        assert_admin_only_grants(holder, self.company, ["modules:manage"])
