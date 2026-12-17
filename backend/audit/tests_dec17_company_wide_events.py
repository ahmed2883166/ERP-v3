"""بند 4/7 — سجل التدقيق لا يعرض أحداث إدارة الشركة لمستخدم فرعي.

القائمة البيضاء كانت الأدوار والنسخ والشركة فقط؛ أحداث إعدادات المحاسبة
والمستخدمين وسياسة الدخول والسنة المالية وإعدادات النسخ تبقى ظاهرة بقاعدة
الصف بلا فرع. القرارات على مستوى الشركة كلها تُحجب عن المستخدم المقيّد
بفرع، وحركة فرعه تبقى ظاهرة له.
"""

from django.test import TestCase
from rest_framework.test import APIClient

from audit.services import log_action
from core.models import User
from permissions.models import Role
from permissions.services import assign_role
from retail.tests import make_company

COMPANY_WIDE = (
    "accounting_settings",
    "backup_settings",
    "user",
    "login_security",
    "fiscal_year",
    "company_module",
    "company_activity",
    "discount_approval_policy",
    "tax_settings",
    "insurance_settings",
)


def rows(resp):
    return resp.data["results"] if isinstance(resp.data, dict) and "results" in resp.data else resp.data


class CompanyWideAuditEventsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = make_company()
        cls.accountant_role = Role.objects.get(company=cls.company, code="accountant")
        cls.accountant = User.objects.create_user(
            username="acc-cw", password="x", role=User.Role.ACCOUNTANT, company=cls.company, branch=cls.branch
        )
        assign_role(cls.accountant, cls.accountant_role, cls.company, cls.branch)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.accountant)
        self.admin_client = APIClient()
        self.admin_client.force_authenticate(user=self.admin)

    def _event(self, resource_type, branch=None):
        return log_action(
            user=self.admin,
            company=self.company,
            action="update",
            resource_type=resource_type,
            label=resource_type,
            branch=branch,
        )

    def test_branch_user_does_not_see_company_wide_events(self):
        for resource_type in COMPANY_WIDE:
            self._event(resource_type)
        visible = self._event("branch", branch=self.branch)
        resp = self.client.get("/api/audit/logs/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        types = {row["resource_type"] for row in rows(resp)}
        self.assertIn("branch", types)
        for resource_type in COMPANY_WIDE:
            self.assertNotIn(resource_type, types)
        ids = {row["id"] for row in rows(resp)}
        self.assertIn(visible.pk, ids)

    def test_company_wide_admin_still_sees_them(self):
        for resource_type in COMPANY_WIDE:
            self._event(resource_type)
        resp = self.admin_client.get("/api/audit/logs/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        types = {row["resource_type"] for row in rows(resp)}
        for resource_type in COMPANY_WIDE:
            self.assertIn(resource_type, types)
