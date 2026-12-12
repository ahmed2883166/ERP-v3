"""fixes29 wave5 — فشل حفظ سجل البريد بعد إرسال ناجح لا يكسر الإجراء المستدعي."""

from unittest import mock

from django.test import TestCase

from notifications.models import EmailLog
from notifications.services import send_notification_email


class NotificationSaveFailureTests(TestCase):
    def test_save_failure_after_send_does_not_raise(self):
        log = mock.Mock()
        log.save.side_effect = RuntimeError("db down")
        with (
            mock.patch.object(EmailLog.objects, "create", return_value=log),
            mock.patch("notifications.services.send_mail"),
        ):
            # الرسالة أُرسلت فعلًا: الفشل في حفظ الحالة لا يرفع استثناء.
            self.assertTrue(send_notification_email(company=None, to="a@b.test", subject="s", body="b"))

    def test_save_failure_on_send_error_does_not_raise(self):
        log = mock.Mock()
        log.save.side_effect = RuntimeError("db down")
        with (
            mock.patch.object(EmailLog.objects, "create", return_value=log),
            mock.patch("notifications.services.send_mail", side_effect=RuntimeError("smtp down")),
        ):
            self.assertFalse(send_notification_email(company=None, to="a@b.test", subject="s", body="b"))
