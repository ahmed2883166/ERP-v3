"""القوائم المالية بصلاحية `reports:view_financials`، لا بصلاحية التقارير العامة.

كانت الميزانية وقائمة الدخل وحقوق الملكية والتدفقات النقدية وميزان المراجعة
المقارن تُفتح بـ`reports:view`، ودور «مشاهدة فقط» يأخذ كل إجراءات العرض،
فيقرأ أرقام الشركة كاملة. الآن هذه الشاشات تحتاج الصلاحية المالية الصريحة،
ودور المشاهدة لا يملكها.
"""

from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from permissions.models import Role
from permissions.services import assign_role, get_user_permissions
from reports.tests_tax import TaxReportBase

User = get_user_model()

STATEMENTS = (
    "/api/reports/income-statement/",
    "/api/reports/balance-sheet/",
    "/api/reports/equity-statement/",
    "/api/reports/cash-flow/",
    "/api/reports/trial-balance/",
)


class FinancialStatementsPermissionTests(TaxReportBase):
    def _user(self, role_code, username=None):
        user = User.objects.create_user(
            username=username or f"u-{role_code}",
            password="<redacted>",
            company=self.company,
            branch=self.branch,
        )
        assign_role(user, Role.objects.get(company=self.company, code=role_code), self.company, self.branch)
        return user

    def _get(self, user, url):
        client = APIClient()
        client.force_authenticate(user=user)
        return client.get(url, {"company": self.company.pk})

    def test_viewer_is_denied_every_financial_statement(self):
        viewer = self._user("viewer")
        self.assertIn("reports:view", get_user_permissions(viewer, self.company))
        self.assertNotIn("reports:view_financials", get_user_permissions(viewer, self.company))
        for url in STATEMENTS:
            with self.subTest(url=url):
                resp = self._get(viewer, url)
                self.assertEqual(resp.status_code, 403, resp.content)

    def test_financial_roles_keep_the_statements(self):
        for role_code in ("accountant", "finance_manager"):
            user = self._user(role_code)
            self.assertIn("reports:view_financials", get_user_permissions(user, self.company))
            for url in STATEMENTS:
                with self.subTest(role=role_code, url=url):
                    resp = self._get(user, url)
                    self.assertEqual(resp.status_code, 200, resp.content)
