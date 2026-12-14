"""fixes29 wave6 — backup: اسم قاعدة البيانات والمضيف لا يظهران لحامل
backup:view وحده."""

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import User
from core.services import create_company_with_setup
from modules.services import activate_core_modules
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role, seed_default_roles

STATUS_URL = "/api/backup/status/"


class BackupStatusExposureTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة النسخ", currency_code="EGP", country="EG")
        activate_core_modules(self.company)
        self.roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.admin = User.objects.create_user(
            username="bk_admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(self.admin, self.roles["admin"], self.company, self.branch)
        viewer_role = Role.objects.create(company=self.company, code="bk_viewer", name_ar="عارض نسخ")
        RolePermission.objects.create(
            role=viewer_role, permission=Permission.objects.get(module__code="backup", action="view")
        )
        self.viewer = User.objects.create_user(
            username="bk_viewer", password="x", role=User.Role.VIEWER, company=self.company, branch=self.branch
        )
        assign_role(self.viewer, viewer_role, self.company, self.branch)
        self.client = APIClient()

    def test_viewer_does_not_see_database_or_host(self):
        self.client.force_authenticate(user=self.viewer)
        resp = self.client.get(STATUS_URL)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertNotIn("database", resp.data)
        self.assertNotIn("host", resp.data)
        # حجم القاعدة وأدوات pg_dump بيانات بنية داخلية مثل الاسم والمضيف:
        # تُعرض لمن يدير النسخ على مستوى الشركة وحده (دفعة 6).
        self.assertNotIn("size_bytes", resp.data)
        self.assertNotIn("pg_tools", resp.data)

    def test_manager_sees_database_and_host(self):
        self.client.force_authenticate(user=self.admin)
        resp = self.client.get(STATUS_URL)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIn("database", resp.data)
        self.assertIn("host", resp.data)
        self.assertIn("size_bytes", resp.data)
        self.assertIn("pg_tools", resp.data)
