"""اختبارات البريد الإلكتروني — الإرسال + السجل + رسالة الاختبار + إشعار الاعتماد."""

from django.core import mail
from django.test import TestCase
from rest_framework.test import APIClient

from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_core_modules
from notifications.models import EmailLog
from notifications.services import send_notification_email
from permissions.services import assign_role, seed_default_roles


def make_company():
    company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    activate_core_modules(company)
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin",
        password="<redacted>",
        email="admin@example.com",
        role=User.Role.ADMIN,
        company=company,
        branch=branch,
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


class SendEmailTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()

    def test_send_logs_sent_and_delivers_to_outbox(self):
        sent = send_notification_email(
            company=self.company,
            to="user@example.com",
            subject="موضوع",
            body="نص",
            event="test",
        )
        self.assertTrue(sent)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["user@example.com"])
        log = EmailLog.objects.get(company=self.company)
        self.assertEqual(log.status, EmailLog.Status.SENT)
        self.assertEqual(log.to, "user@example.com")
        self.assertEqual(log.event, "test")

    def test_send_without_recipient_returns_false_and_logs_nothing(self):
        sent = send_notification_email(company=self.company, to="", subject="x", body="y")
        self.assertFalse(sent)
        self.assertEqual(EmailLog.objects.count(), 0)


class EmailLogApiTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_list_logs(self):
        send_notification_email(company=self.company, to="a@example.com", subject="s", body="b")
        resp = self.client.get("/api/notifications/logs/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(len(resp.data["results"]), 1)
        self.assertEqual(resp.data["results"][0]["status"], "SENT")

    def test_send_test_endpoint(self):
        resp = self.client.post("/api/notifications/logs/send-test/", {"to": "t@example.com"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(EmailLog.objects.filter(event="test").count(), 1)

    def test_send_test_rejects_bad_email(self):
        resp = self.client.post("/api/notifications/logs/send-test/", {"to": "not-an-email"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(EmailLog.objects.count(), 0)
