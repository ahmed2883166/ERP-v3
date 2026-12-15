"""fixes78: إعدادات الربط (الفاتورة الإلكترونية) للشركة كلها — لا يعدّلها
دور فرعي، والقراءة تبقى بصلاحية tax:view."""

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from permissions.services import assign_role, get_user_permissions, seed_default_roles


class IntegrationSettingsPermissionTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        activate_activity(self.company, "retail")
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()

        self.admin = User.objects.create_user(
            username="admin",
            password="x",
            role=User.Role.ADMIN,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.admin, roles["admin"], self.company, self.branch)

        self.accountant = User.objects.create_user(
            username="acc",
            password="x",
            role=User.Role.ACCOUNTANT,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.accountant, roles["accountant"], self.company, self.branch)

        self.client = APIClient()

    def test_branch_accountant_has_tax_manage_but_not_branch_all(self):
        perms = get_user_permissions(self.accountant, self.company, self.branch)
        self.assertIn("tax:manage", perms)
        self.assertNotIn("core:branch_all", perms)

    def test_branch_accountant_can_read_settings(self):
        self.client.force_authenticate(user=self.accountant)
        resp = self.client.get("/api/integrations/settings/")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_branch_accountant_cannot_patch_settings(self):
        self.client.force_authenticate(user=self.accountant)
        resp = self.client.patch(
            "/api/integrations/settings/",
            {"authority": "eta", "enabled": True, "client_id": "cid"},
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        # الإعداد لم يتغير.
        self.client.force_authenticate(user=self.admin)
        data = self.client.get("/api/integrations/settings/").data
        self.assertFalse(data["enabled"])

    def test_company_admin_can_patch_settings(self):
        self.client.force_authenticate(user=self.admin)
        resp = self.client.patch(
            "/api/integrations/settings/",
            {"authority": "eta", "enabled": True, "client_id": "cid"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(resp.data["enabled"])
