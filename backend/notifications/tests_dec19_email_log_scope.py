"""L-011 — سجل البريد وإرسال الاختبار يحتاجان دورًا عامًا (بلا فرع).

`EmailLog` بلا حقل فرع، فدور مقيّد بفرع كان يقرأ بريد كل الفروع ويرسل
اختبار SMTP باسم الشركة من داخل فرعه.
"""

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from permissions.services import assign_role, seed_default_roles


class EmailLogScopeTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name())
        self.branch = self.company.branches.filter(is_main=True).first()
        roles = seed_default_roles(self.company)
        # مدير على مستوى الشركة (بلا فرع): `create_company_with_setup` لا
        # ينشئ مستخدمًا ولا يضع `owner`، فكان `force_authenticate(None)` يرجّع
        # 401 قبل أن يصل الطلب إلى فحص النطاق — والتست كان يقيس المصادقة لا
        # الصلاحية.
        self.admin = User.objects.create_user(
            username="company-admin", password="x", role=User.Role.ADMIN, company=self.company, branch=None
        )
        assign_role(self.admin, roles["admin"], self.company, None)
        self.branch_viewer = User.objects.create_user(
            username="branch-viewer", password="x", company=self.company, branch=self.branch
        )
        assign_role(self.branch_viewer, roles["viewer"], self.company, self.branch)
        self.client = APIClient()

    def test_branch_scoped_user_cannot_read_the_company_email_log(self):
        self.client.force_authenticate(user=self.branch_viewer)
        resp = self.client.get("/api/notifications/logs/", format="json")
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_company_wide_admin_can_read_the_log(self):
        self.client.force_authenticate(user=self.admin)
        resp = self.client.get("/api/notifications/logs/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_branch_scoped_user_cannot_send_a_test_email(self):
        self.client.force_authenticate(user=self.branch_viewer)
        resp = self.client.post("/api/notifications/logs/send-test/", {"to": "x@example.com"}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
