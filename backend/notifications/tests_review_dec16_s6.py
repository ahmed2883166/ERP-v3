"""مراجعة 16 ديسمبر — القسم 6، البند 23أ (95أ): بريد الاختبار كان يُرسل
لأي عنوان بلا حدّ معدل وبلا حدث تدقيق فاعل.
"""

from unittest import mock

from django.test import TestCase
from rest_framework.test import APIClient, APIRequestFactory

from accounting.services import seed_default_chart
from audit.models import AuditLog
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_core_modules
from notifications.views import EmailLogViewSet, TestEmailThrottle
from permissions.services import assign_role, seed_default_roles

SEND_URL = "/api/notifications/logs/send-test/"


class TestEmailAuditAndThrottleTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.admin = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(self.admin, roles["admin"], self.company, self.branch)
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def test_sending_a_test_email_is_audited(self):
        from rest_framework.test import force_authenticate

        view = EmailLogViewSet.as_view({"post": "send_test"})
        request = APIRequestFactory().post(SEND_URL, {"to": "ops@example.com"}, format="json")
        force_authenticate(request, user=self.admin)
        with mock.patch("notifications.views.send_notification_email", return_value=True):
            resp = view(request)
        resp.render() if hasattr(resp, "render") else None
        self.assertEqual(resp.status_code, 200, getattr(resp, "data", resp))
        log = AuditLog.objects.filter(company=self.company, resource_type="notification_test_email").first()
        self.assertIsNotNone(log)
        self.assertEqual(log.details.get("to"), "ops@example.com")

    def test_test_email_action_is_rate_limited(self):
        view = EmailLogViewSet()
        view.action = "send_test"
        throttles = view.get_throttles()
        self.assertTrue(any(isinstance(t, TestEmailThrottle) for t in throttles), throttles)


class NotificationsRoutingTests(TestCase):
    """`notifications` كان غير مربوط في أي URLconf (404 لكل مساراته)،
    والواجهة تنادي `/notifications/logs/` فعلًا. الربط بشرط أن كل view
    محمي بصلاحية: من لا يملك `notifications:view` يحصل على 403 لا 200."""

    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.admin = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(self.admin, roles["admin"], self.company, self.branch)
        self.nobody = User.objects.create_user(
            username="nobody", password="x", role=User.Role.VIEWER, company=self.company, branch=self.branch
        )
        # دور مخصص بلا أي صلاحية: أضيق حالة ممكنة (الأدوار المزروعة
        # تمنح notifications:view لأغلبها).
        from permissions.models import Role

        empty_role = Role.objects.create(company=self.company, code="empty", name_ar="بلا صلاحيات")
        assign_role(self.nobody, empty_role, self.company, self.branch)

    def test_email_log_is_routed_and_gated(self):
        client = APIClient()
        client.force_authenticate(user=self.nobody)
        resp = client.get("/api/notifications/logs/")
        self.assertEqual(resp.status_code, 403, resp.content)

        client.force_authenticate(user=self.admin)
        resp = client.get("/api/notifications/logs/")
        self.assertEqual(resp.status_code, 200, resp.content)
