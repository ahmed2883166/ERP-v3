"""تنبيهات النسخ الاحتياطي خارج الشاشة (تدقيق ٢٥/١٢/٢٠٢٦ — الفجوة الثالثة).

المطلوب المُثبت هنا:
  - إرسال ناجح على SMTP وعلى webhook (بتوقيع HMAC).
  - فشل SMTP لا يكسر النسخة الاحتياطية ولا يرفع استثناءً، ويُسجَّل.
  - منع التكرار: نفس التنبيه لا يُرسل مرتين داخل النافذة، ويُعاد بعدها.
  - إعادة المحاولة بعد فشل، ثم التوقف بعد نفاد المحاولات.
  - تنبيه «آخر نسخة أقدم من ٧ أيام».
"""

import hashlib
import hmac
import json
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.utils import timezone

from backup import alerting, services
from backup.models import BackupAlertDelivery, BackupRun, BackupSchedule
from retail.tests import make_company


class AlertBase(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.override = override_settings(
            BACKUP_DIR=str(Path(self.tmp.name) / "backups"),
            BASE_DIR=self.tmp.name,
            BACKUP_ALERT_DEDUPE_HOURS=24,
            BACKUP_ALERT_RETRY_MINUTES=30,
            BACKUP_ALERT_MAX_ATTEMPTS=3,
        )
        self.override.enable()
        self.addCleanup(self.override.disable)
        self.company, self.branch, self.user = make_company()
        self.settings_obj = services.get_backup_settings(self.company)
        self.settings_obj.notify_enabled = True
        self.settings_obj.smtp_enabled = True
        self.settings_obj.smtp_host = "smtp.example.test"
        self.settings_obj.smtp_port = 587
        self.settings_obj.smtp_user = "erp"
        self.settings_obj.smtp_password = "secret"
        self.settings_obj.smtp_from = "erp@example.test"
        self.settings_obj.notify_to = "owner@example.test"
        self.settings_obj.save()

    def _failing_schedule(self):
        return BackupSchedule.objects.create(
            company=self.company,
            frequency=BackupSchedule.FREQUENCY_DAILY,
            time_of_day="02:00",
            keep_n=7,
            is_active=True,
            consecutive_failures=2,
            last_status=BackupRun.STATUS_FAILED,
            last_error="pg_dump: command not found",
        )


class DispatchTests(AlertBase):
    def test_successful_send_then_dedupe(self):
        self._failing_schedule()
        sent = []
        with patch.object(alerting, "_send_email", side_effect=lambda s, **kw: sent.append(kw["subject"])):
            first = alerting.dispatch(self.company)
            second = alerting.dispatch(self.company)
        self.assertEqual(first["sent"], 1, first)
        self.assertEqual(len(sent), 1)
        self.assertEqual(second["skipped"], 1)
        self.assertEqual(len(sent), 1)  # لا رسالة ثانية في نفس النافذة
        delivery = BackupAlertDelivery.objects.get(company=self.company, kind="backup_failed")
        self.assertEqual(delivery.status, BackupAlertDelivery.STATUS_SENT)

    def test_dedupe_expires_after_window(self):
        self._failing_schedule()
        with patch.object(alerting, "_send_email", return_value=None) as sender:
            alerting.dispatch(self.company)
            later = timezone.now() + timezone.timedelta(hours=25)
            alerting.dispatch(self.company, now=later)
        self.assertEqual(sender.call_count, 2)

    def test_smtp_failure_is_logged_and_retried_then_stops(self):
        self._failing_schedule()
        with patch.object(alerting, "_send_email", side_effect=RuntimeError("SMTP down")):
            first = alerting.dispatch(self.company)
            second = alerting.dispatch(self.company, now=timezone.now() + timezone.timedelta(minutes=31))
        self.assertEqual(first["failed"], 1)
        self.assertEqual(second["failed"], 1)
        delivery = BackupAlertDelivery.objects.get(company=self.company, kind="backup_failed")
        self.assertEqual(delivery.attempts, 2)
        self.assertEqual(delivery.status, BackupAlertDelivery.STATUS_FAILED)
        self.assertIn("SMTP down", delivery.error)
        # المحاولة الثالثة تُرسل (الحد ٣)، والرابعة تتوقف بعد نفاد المحاولات.
        with patch.object(alerting, "_send_email", side_effect=RuntimeError("SMTP down")):
            third = alerting.dispatch(self.company, now=timezone.now() + timezone.timedelta(minutes=120))
        self.assertEqual(third["failed"], 1)
        with patch.object(alerting, "_send_email") as sender:
            fourth = alerting.dispatch(self.company, now=timezone.now() + timezone.timedelta(minutes=200))
        self.assertEqual(fourth["failed"], 0)
        sender.assert_not_called()

    def test_smtp_failure_does_not_break_backup(self):
        """فشل الإشعار لا يمنع أخذ النسخة ولا يفشلها."""
        self._failing_schedule()
        path = Path(self.tmp.name) / "backups"
        path.mkdir(parents=True, exist_ok=True)
        backup_file = path / "erp-v3-auto-backup-c1-20261225_010000-zzzz.dump"
        backup_file.write_bytes(b"encrypted-bytes")

        def fake_backup(output_path):
            Path(output_path).write_bytes(b"encrypted-bytes")
            return Path(output_path)

        with (
            patch.object(services, "write_encrypted_backup", side_effect=fake_backup),
            patch.object(alerting, "_send_email", side_effect=RuntimeError("SMTP down")),
        ):
            result = services.create_auto_backup(self.company)
            summary = alerting.dispatch(self.company)
        self.assertTrue(Path(services.safe_backup_path(result["filename"])).is_file())
        self.assertEqual(summary["failed"], 1)

    def test_webhook_payload_and_signature(self):
        self.settings_obj.smtp_enabled = False
        self.settings_obj.webhook_enabled = True
        self.settings_obj.webhook_url = "https://hooks.example.test/erp"
        self.settings_obj.webhook_secret = "topsecret"
        self.settings_obj.save()
        self._failing_schedule()
        captured = {}

        class FakeResponse:
            status = 200

            def read(self):
                return b"ok"

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def fake_urlopen(request, timeout=20):
            captured["body"] = request.data
            captured["signature"] = request.headers.get("X-erp-signature")
            return FakeResponse()

        with patch("backup.alerting.urllib.request.urlopen", side_effect=fake_urlopen):
            summary = alerting.dispatch(self.company)
        self.assertEqual(summary["sent"], 1, summary)
        payload = json.loads(captured["body"].decode())
        self.assertEqual(payload["kind"], "backup_failed")
        self.assertEqual(payload["company_id"], self.company.pk)
        expected = "sha256=" + hmac.new(b"topsecret", captured["body"], hashlib.sha256).hexdigest()
        self.assertEqual(captured["signature"], expected)

    def test_stale_backup_alert_after_seven_days(self):
        schedule = BackupSchedule.objects.create(
            company=self.company,
            frequency=BackupSchedule.FREQUENCY_DAILY,
            time_of_day="02:00",
            keep_n=7,
            is_active=True,
            last_success_at=timezone.now() - timezone.timedelta(days=10),
            last_status=BackupRun.STATUS_OK,
        )
        del schedule
        kinds = {alert["kind"] for alert in alerting.collect_backup_alerts(self.company)}
        self.assertIn("backup_stale", kinds)

    def test_no_channel_means_no_attempt(self):
        self.settings_obj.smtp_enabled = False
        self.settings_obj.webhook_enabled = False
        self.settings_obj.save()
        self._failing_schedule()
        with patch.object(alerting, "_send_email") as sender:
            summary = alerting.dispatch(self.company)
        self.assertEqual(summary["companies"], 0)
        sender.assert_not_called()

    def test_test_notification_uses_channels_immediately(self):
        with patch.object(alerting, "_send_email", return_value=None) as sender:
            result = alerting.send_test(self.settings_obj)
            again = alerting.send_test(self.settings_obj)
        self.assertTrue(result["ok"], result)
        self.assertTrue(again["ok"])
        self.assertEqual(sender.call_count, 2)  # الاختبار لا يمر بمنع التكرار
        self.assertEqual(BackupAlertDelivery.objects.filter(kind="test").count(), 2)

    def test_run_scheduled_backups_dispatches_alerts_without_failing(self):
        from django.core.management import call_command

        self._failing_schedule()
        with patch.object(alerting, "_send_email", return_value=None) as sender:
            call_command("send_backup_alerts", stdout=open("/dev/null", "w"))
        self.assertEqual(sender.call_count, 1)
