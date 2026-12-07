"""بند 70: سجل البريد PENDING أولًا، ثم SENT بعد النجاح أو FAILED عند الفشل."""

from unittest.mock import patch

from django.test import TestCase

from notifications.models import EmailLog
from notifications.services import send_notification_email
from notifications.tests import make_company


class EmailLogPendingTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()

    def test_default_status_is_pending(self):
        log = EmailLog.objects.create(company=self.company, to="a@example.com", subject="s")
        self.assertEqual(log.status, EmailLog.Status.PENDING)

    def test_log_is_pending_during_send_then_sent(self):
        seen = {}

        def fake_send(*args, **kwargs):
            seen["status"] = EmailLog.objects.get(company=self.company).status

        with patch("notifications.services.send_mail", side_effect=fake_send):
            sent = send_notification_email(company=self.company, to="a@example.com", subject="s", body="b")
        self.assertTrue(sent)
        self.assertEqual(seen["status"], EmailLog.Status.PENDING)
        self.assertEqual(EmailLog.objects.get(company=self.company).status, EmailLog.Status.SENT)

    def test_failed_send_marks_failed(self):
        with patch("notifications.services.send_mail", side_effect=RuntimeError("smtp down")):
            sent = send_notification_email(company=self.company, to="a@example.com", subject="s", body="b")
        self.assertFalse(sent)
        log = EmailLog.objects.get(company=self.company)
        self.assertEqual(log.status, EmailLog.Status.FAILED)
        self.assertIn("smtp down", log.error)
