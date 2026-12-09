"""إعادة محاولة النسخ المجدولة + تنبيه المدير + حالة المجدول."""

import datetime
from datetime import time as dtime
from pathlib import Path
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from alerts.services import collect_alerts
from backup.models import BackupRun, BackupSchedule
from backup.services import BackupError, run_scheduled_backup, scheduler_status
from retail.tests import make_company


@override_settings(BACKUP_RETRY_DELAY_SECONDS=0)
class SchedulerRetryTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.schedule = BackupSchedule.objects.create(
            company=self.company,
            frequency=BackupSchedule.FREQUENCY_DAILY,
            time_of_day=dtime(0, 0),
            keep_n=3,
            is_active=True,
        )

    def test_retry_succeeds_on_third_attempt(self):
        calls = {"n": 0}

        def flaky(path):
            calls["n"] += 1
            if calls["n"] < 3:
                raise BackupError("فشل مؤقت")
            Path(path).write_bytes(b"PGDMP-FAKE")

        with patch("backup.services.run_pg_dump", side_effect=flaky):
            run = run_scheduled_backup(self.schedule)
        self.assertEqual(run.status, BackupRun.STATUS_OK)
        self.assertEqual(run.attempts, 3)
        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.consecutive_failures, 0)
        self.assertIsNone(self.schedule.next_retry_at)
        self.assertIsNotNone(self.schedule.last_success_at)
        self.assertFalse(self.schedule.is_due(timezone.now()))

    def test_failure_retries_same_day_and_alerts_manager(self):
        with patch("backup.services.run_pg_dump", side_effect=BackupError("pg_dump مفقود")):
            run = run_scheduled_backup(self.schedule)
        self.assertEqual(run.status, BackupRun.STATUS_FAILED)
        self.assertEqual(run.attempts, 3)
        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.consecutive_failures, 1)
        self.assertIn("pg_dump مفقود", self.schedule.last_error)
        # إعادة بعد ساعة في نفس اليوم، لا انتظار لليوم التالي.
        self.assertIsNotNone(self.schedule.next_retry_at)
        self.assertFalse(self.schedule.is_due(timezone.now()))
        self.assertTrue(self.schedule.is_due(self.schedule.next_retry_at + datetime.timedelta(minutes=1)))
        # تنبيه واضح للمدير في مركز التنبيهات.
        kinds = [a["kind"] for a in collect_alerts(self.company)["alerts"]]
        self.assertIn("backup_failed", kinds)
        # حالة المجدول في API.
        resp = self.client.get("/api/backup/status/")
        self.assertEqual(resp.status_code, 200)
        sched = resp.data["scheduler"]
        self.assertTrue(sched["configured"])
        self.assertFalse(sched["setup_ok"])
        self.assertEqual(sched["failed_schedules"], 1)
        self.assertIsNotNone(sched["next_due_at"])
        # الأمر يخرج بخطأ عند الفشل (يظهر في Task Scheduler).
        self.schedule.next_retry_at = timezone.now() - datetime.timedelta(minutes=1)
        self.schedule.save(update_fields=["next_retry_at"])
        with patch("backup.services.run_pg_dump", side_effect=BackupError("pg_dump مفقود")):
            with self.assertRaises(CommandError):
                call_command("run_scheduled_backups")

    def test_overdue_scheduler_alert_and_check(self):
        # مستحق منذ ساعات ولم يُنفَّذ أبدًا → المجدول الخارجي لا يعمل.
        self.schedule.time_of_day = (timezone.localtime() - datetime.timedelta(hours=5)).time()
        # الجدول قائم قبل الموعد الفائت، حتى لو عبر حساب الوقت منتصف الليل.
        self.schedule.created_at = timezone.now() - datetime.timedelta(days=2)
        self.schedule.save(update_fields=["time_of_day", "created_at"])
        self.assertTrue(self.schedule.is_overdue())
        kinds = [a["kind"] for a in collect_alerts(self.company)["alerts"]]
        self.assertIn("backup_scheduler_overdue", kinds)
        st = scheduler_status(self.company)
        self.assertTrue(st["overdue"])
        self.assertFalse(st["setup_ok"])
        with self.assertRaises(CommandError):
            call_command("run_scheduled_backups", "--check")

    def test_missed_weekly_and_daily_occurrences_stay_due_and_overdue(self):
        # الأربعاء ظهرًا: موعد الثلاثاء الأسبوعي فات بلا نجاح أو محاولة،
        # فلا ينتظر النظام الثلاثاء التالي ولا يختفي تنبيه التأخر.
        now = timezone.make_aware(datetime.datetime(2026, 12, 9, 12, 0))
        weekly = BackupSchedule.objects.create(
            company=self.company,
            frequency=BackupSchedule.FREQUENCY_WEEKLY,
            weekday=1,
            time_of_day=dtime(2, 0),
            keep_n=3,
            is_active=True,
        )
        weekly.created_at = timezone.make_aware(datetime.datetime(2026, 12, 1, 12, 0))
        weekly.save(update_fields=["created_at"])
        self.assertTrue(weekly.is_due(now))
        self.assertEqual(weekly.next_due_at(now), timezone.make_aware(datetime.datetime(2026, 12, 8, 2, 0)))
        self.assertTrue(weekly.is_overdue(now))

        # اليومية التي فاتت أمس تظل مستحقة قبل موعد اليوم أيضًا.
        daily = BackupSchedule.objects.create(
            company=self.company,
            frequency=BackupSchedule.FREQUENCY_DAILY,
            time_of_day=dtime(23, 0),
            keep_n=3,
            is_active=True,
            last_success_at=timezone.make_aware(datetime.datetime(2026, 12, 7, 23, 5)),
        )
        daily.created_at = timezone.make_aware(datetime.datetime(2026, 12, 1, 12, 0))
        daily.save(update_fields=["created_at"])
        self.assertTrue(daily.is_due(now))
        self.assertEqual(daily.next_due_at(now), timezone.make_aware(datetime.datetime(2026, 12, 8, 23, 0)))
        self.assertTrue(daily.is_overdue(now))

    def test_check_ok_after_success(self):
        with patch("backup.services.run_pg_dump", side_effect=lambda p: Path(p).write_bytes(b"x")):
            run_scheduled_backup(self.schedule)
        call_command("run_scheduled_backups", "--check")  # لا استثناء
        st = scheduler_status(self.company)
        self.assertTrue(st["setup_ok"])
        self.assertIsNotNone(st["last_success_at"])
        self.assertIsNotNone(st["next_due_at"])
