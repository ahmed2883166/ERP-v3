"""ب33: هجرة 0028 تنشئ قالب «موظف تجارة خارجية» في الشركات القائمة.

البذرة في `seed_default_roles` تعمل عند إنشاء الشركة فقط، فأي شركة قائمة
قبل الهجرة (ومنها شركة أحمد وكل عميل) ما كانتش هتشوف الدور. الهجرة 0028
تمشي على كل الشركات بنفس قواعد 0025: لا تلمس دورًا قائمًا، ولا تكرر.
"""

import importlib

from django.test import TestCase

from core.services import create_company_with_setup
from permissions.models import Role, RolePermission

migration = importlib.import_module("permissions.migrations.0028_foreigntrade_staff_role")


class ForeignTradeRoleMigrationTests(TestCase):
    def setUp(self):
        # شركة «قديمة»: أُنشئت وبذرة أدوارها عملت، لكن قبل هجرة 0028 — فدور
        # موظف التجارة الخارجية غير موجود فيها (هذا هو وضع كل شركة قائمة).
        self.company = create_company_with_setup(name="شركة قديمة قبل الهجرة")
        Role.objects.filter(company=self.company, code="foreigntrade_staff").delete()
        self.assertFalse(Role.objects.filter(company=self.company, code="foreigntrade_staff").exists())

    def _run(self):
        migration.seed_foreigntrade_role(__import__("django.apps", fromlist=["apps"]).apps, None)

    def test_existing_company_gets_the_template_with_its_permissions(self):
        self._run()
        role = Role.objects.get(company=self.company, code="foreigntrade_staff")
        self.assertTrue(role.is_default)
        codes = {row.permission.code for row in role.role_permissions.select_related("permission__module")}
        self.assertIn("foreigntrade:post", codes)
        self.assertIn("foreigntrade:create", codes)
        self.assertNotIn("foreigntrade:reverse", codes)
        self.assertNotIn("foreigntrade:delete", codes)
        self.assertNotIn("foreigntrade:approve", codes)

    def test_running_twice_is_idempotent(self):
        self._run()
        before = RolePermission.objects.filter(role__code="foreigntrade_staff").count()
        self._run()
        self.assertEqual(Role.objects.filter(company=self.company, code="foreigntrade_staff").count(), 1)
        self.assertEqual(RolePermission.objects.filter(role__code="foreigntrade_staff").count(), before)

    def test_existing_role_with_the_same_code_is_left_untouched(self):
        custom = Role.objects.create(
            company=self.company, code="foreigntrade_staff", name_ar="دور المالك", is_default=False
        )
        self._run()
        custom.refresh_from_db()
        self.assertEqual(custom.name_ar, "دور المالك")
        self.assertFalse(custom.is_default)
        self.assertEqual(custom.role_permissions.count(), 0)
