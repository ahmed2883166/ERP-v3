"""بند ١٦ — أرقام الشركة المالية بصلاحية صريحة، لا بصلاحية التقارير العامة.

كانت `/api/reports/dashboard-summary/` تعمل بـ`reports:view`، ودور «مشاهدة
فقط» يأخذ كل إجراءات العرض، فيقرأ الخزينة والإيراد والمصروف وصافي الشهر
وأعمار العملاء كاملة (200). الآن الصلاحية `reports:view_financials`:
تُمنح للأدوار المالية صراحةً، ولا تأتي مع حزمة العرض العامة.

ونفس الصلاحية على التقارير المالية الصريحة: قائمة الدخل، الميزانية، أعمار
العملاء والموردين، ميزان المراجعة، دفتر الأستاذ، والتدفقات النقدية —
«اللي مالوش حق في أرقام الشركة المالية مايشوفهاش»، واللوحة وحدها لا تكفي.
"""

import datetime
from decimal import Decimal

from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from permissions.models import Role
from permissions.services import assign_role, get_user_permissions
from reports.tests_tax import TaxReportBase

User = get_user_model()

URL = "/api/reports/dashboard-summary/"

# التقارير المالية الصريحة: نفس صلاحية اللوحة.
FINANCIAL_REPORTS = [
    ("/api/reports/income-statement/", {}),
    ("/api/reports/balance-sheet/", {}),
    ("/api/reports/ar-aging/", {}),
    ("/api/reports/ap-aging/", {}),
    ("/api/accounting/trial-balance/", {}),
    ("/api/reports/general-ledger/", {"account": "1100"}),
    ("/api/reports/cash-flow/", {}),
    ("/api/reports/cash-flow-indirect/", {}),
]


class DashboardFinancialPermissionTests(TaxReportBase):
    def setUp(self):
        super().setUp()
        self.today = datetime.date.today()

    def _user(self, role_code, username=None):
        user = User.objects.create_user(
            username=username or f"u-{role_code}",
            password="<redacted>",
            company=self.company,
            branch=self.branch,
        )
        assign_role(user, Role.objects.get(company=self.company, code=role_code), self.company, self.branch)
        return user

    def _get(self, user, url=URL, **params):
        client = APIClient()
        client.force_authenticate(user=user)
        return client.get(url, {"company": self.company.pk, **params})

    def test_viewer_is_denied_financial_dashboard(self):
        viewer = self._user("viewer")
        # الدور يرى التقارير عمومًا…
        self.assertIn("reports:view", get_user_permissions(viewer, self.company))
        # …ولا يملك الأرقام المالية.
        self.assertNotIn("reports:view_financials", get_user_permissions(viewer, self.company))
        resp = self._get(viewer)
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertNotIn("today_revenue", resp.data)

    def test_financial_roles_keep_the_dashboard(self):
        for role_code in ("accountant", "senior_accountant", "finance_manager"):
            with self.subTest(role=role_code):
                user = self._user(role_code)
                self.assertIn("reports:view_financials", get_user_permissions(user, self.company))
                resp = self._get(user)
                self.assertEqual(resp.status_code, 200, resp.content)
                self.assertIn("today_revenue", resp.data)
                self.assertIn("treasury_total", resp.data)

    def test_owner_admin_keeps_the_dashboard(self):
        self.assertIn("reports:view_financials", get_user_permissions(self.user, self.company))
        resp = self._get(self.user)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Decimal(resp.data["today_revenue"]), Decimal("0.00"))

    def test_sales_role_is_denied_financial_dashboard(self):
        """المبيعات لها reports:view ولا أرقام مالية: اللوحة 403."""
        sales = self._user("sales")
        self.assertIn("reports:view", get_user_permissions(sales, self.company))
        self.assertEqual(self._get(sales).status_code, 403)

    def test_viewer_keeps_other_reports(self):
        """الفصل يخص اللوحة المالية: بقية التقارير على حالها للمشاهد."""
        viewer = self._user("viewer")
        resp = self._get(viewer, "/api/reports/control-account-gaps/", as_of=str(self.today))
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_viewer_is_denied_every_financial_report(self):
        viewer = self._user("viewer")
        for url, extra in FINANCIAL_REPORTS:
            with self.subTest(url=url):
                resp = self._get(
                    viewer,
                    url,
                    date_from=str(self.today.replace(day=1)),
                    date_to=str(self.today),
                    as_of=str(self.today),
                    **extra,
                )
                self.assertEqual(resp.status_code, 403, f"{url}: {resp.content}")

    def test_financial_roles_keep_every_financial_report(self):
        for role_code in ("accountant", "finance_manager"):
            user = self._user(role_code)
            for url, extra in FINANCIAL_REPORTS:
                with self.subTest(role=role_code, url=url):
                    resp = self._get(
                        user,
                        url,
                        date_from=str(self.today.replace(day=1)),
                        date_to=str(self.today),
                        as_of=str(self.today),
                        **extra,
                    )
                    self.assertEqual(resp.status_code, 200, f"{role_code} {url}: {resp.content}")
