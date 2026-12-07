"""fixes17 — فرع آخر برقمه مرفوض، خريطة APIView باسم الطريقة، وقت الوردية."""

from datetime import time

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import Branch, User
from core.tests_branch_scoping import make_company
from integrations.services import get_attendance_settings
from permissions.models import Role
from permissions.services import assign_role


class Fixes17Tests(TestCase):
    def setUp(self):
        self.company, self.branch, self.admin = make_company()
        self.branch2 = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        self.sales = User.objects.create_user(
            username="sales17",
            password="x",
            role=User.Role.SALES,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.sales, Role.objects.get(company=self.company, code="sales"), self.company, self.branch)

    def _client(self, user):
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    def test_numeric_other_branch_denied_for_non_manager(self):
        resp = self._client(self.sales).get("/api/retail/stock/", HTTP_X_BRANCH=str(self.branch2.pk), format="json")
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_numeric_own_branch_and_manager_other_branch_ok(self):
        resp = self._client(self.sales).get("/api/retail/stock/", HTTP_X_BRANCH=str(self.branch.pk), format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self._client(self.admin).get("/api/retail/stock/", HTTP_X_BRANCH=str(self.branch2.pk), format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_report_apiview_method_key_permission(self):
        resp = self._client(self.admin).get(f"/api/reports/income-statement/?company={self.company.pk}", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_leave_policy_semantic_fallback(self):
        client = self._client(self.admin)
        resp = client.get("/api/hr/leave-policy/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_attendance_settings_times_are_time_objects(self):
        settings_obj = get_attendance_settings(self.company)
        self.assertEqual(settings_obj.shift_start, time(9, 0))
        self.assertEqual(settings_obj.shift_end, time(17, 0))
