"""بند 26 — دور «مشاهدة فقط» لا يقرأ سجل التدقيق من الـAPI.

كان المشاهد يأخذ كل صلاحيات العرض ومنها `audit:view`، فيقرأ من
`/api/audit/logs/` من عدّل ماذا ومتى (رواتب ومستندات وإعدادات) رغم أن
السجل بيانات إدارة لا بيانات تشغيل. المنح الافتراضي يستثني `audit`
الآن، وهجرة 0025 تسحبها من الأدوار القائمة.
"""

import datetime

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from audit.models import AuditLog
from core.models import User
from core.services import create_company_with_setup
from modules.services import activate_core_modules
from permissions.models import RolePermission
from permissions.services import assign_role, seed_default_roles


def _setup():
    company = create_company_with_setup(name=f"شركة سجل التدقيق {datetime.datetime.now():%H%M%S%f}")
    seed_default_chart(company)
    activate_core_modules(company)
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()

    def user_with(username, role_code):
        user = User.objects.create_user(
            username=username, password="x", role=User.Role.ACCOUNTANT, company=company, branch=branch
        )
        assign_role(user, roles[role_code], company, branch)
        return user

    admin = user_with(f"admin{company.pk}", "admin")
    accountant = user_with(f"accountant{company.pk}", "accountant")
    viewer = user_with(f"viewer{company.pk}", "viewer")
    return company, branch, admin, accountant, viewer, roles


class ViewerCannotReadAuditLogTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin, cls.accountant, cls.viewer, cls.roles = _setup()
        AuditLog.objects.create(
            company=cls.company,
            branch=cls.branch,
            user=cls.admin,
            action="update",
            resource_type="employee",
            object_id=1,
            label="موظف اختبار",
        )

    def _get(self, user):
        client = APIClient()
        client.force_authenticate(user=user)
        return client.get(f"/api/audit/logs/?company={self.company.pk}")

    def test_viewer_role_does_not_hold_audit_view(self):
        granted = set(
            RolePermission.objects.filter(role=self.roles["viewer"]).values_list(
                "permission__module__code", "permission__action"
            )
        )
        self.assertNotIn(("audit", "view"), granted)
        # بقية صلاحيات العرض باقية: السحب على سجل التدقيق وحده.
        self.assertIn(("accounting", "view"), granted)

    def test_viewer_gets_403_on_audit_log_api(self):
        resp = self._get(self.viewer)
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_accountant_still_reads_audit_log(self):
        resp = self._get(self.accountant)
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = resp.data["results"] if isinstance(resp.data, dict) and "results" in resp.data else resp.data
        self.assertTrue(rows, "المحاسب يجب أن يرى سجل التدقيق")
