"""قفل النسخة المجدولة: عمليتان على الجدول نفسه — واحدة فقط تنفّذ.

واسم ملف النسخة فريد حتى لو بدأت عمليتان في الثانية نفسها.
"""

import tempfile
import threading
from datetime import time as dtime
from pathlib import Path
from unittest.mock import patch

from django.db import connection
from django.test import TransactionTestCase, override_settings

from backup.models import BackupRun, BackupSchedule
from backup.services import backup_filename_now, run_scheduled_backup
from backup.views import SAFE_FILENAME
from retail.tests import make_company


@override_settings(BACKUP_RETRY_DELAY_SECONDS=0)
class ScheduledBackupLockTests(TransactionTestCase):
    serialized_rollback = True

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.schedule = BackupSchedule.objects.create(
            company=self.company,
            frequency=BackupSchedule.FREQUENCY_DAILY,
            time_of_day=dtime(0, 0),
            keep_n=3,
            is_active=True,
        )
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_concurrent_runs_same_schedule_only_one_executes(self):
        dump_started = threading.Event()
        release_dump = threading.Event()
        calls = []
        results = {}
        errors = {}

        def slow_dump(path):
            calls.append(Path(path).name)
            if len(calls) == 1:
                dump_started.set()
                # نبقى داخل pg_dump حتى تنتهي المحاولة الثانية.
                release_dump.wait(timeout=30)
            Path(path).write_bytes(b"PGDMP-FAKE")

        def worker(name):
            try:
                schedule = BackupSchedule.objects.get(pk=self.schedule.pk)
                results[name] = run_scheduled_backup(schedule).status
            except Exception as exc:  # noqa: BLE001 - نتيجة الاختبار
                errors[name] = str(exc)
            finally:
                connection.close()

        with (
            override_settings(BACKUP_DIR=self.tmp.name),
            patch("backup.services.run_pg_dump", side_effect=slow_dump),
        ):
            first = threading.Thread(target=worker, args=("first",))
            first.start()
            self.assertTrue(dump_started.wait(timeout=30), "التشغيل الأول لم يصل إلى pg_dump")
            second = threading.Thread(target=worker, args=("second",))
            second.start()
            second.join(timeout=30)
            # الثانية ترجع فورًا SKIPPED بينما الأولى ما زالت داخل pg_dump.
            self.assertFalse(second.is_alive(), "التشغيل الثاني لم يرجع — القفل ينتظر بدل التخطي")
            release_dump.set()
            first.join(timeout=30)

            self.assertFalse(first.is_alive())
            self.assertEqual(errors, {})
            self.assertEqual(results, {"first": BackupRun.STATUS_OK, "second": BackupRun.STATUS_SKIPPED})
            # pg_dump نُفّذ مرة واحدة فقط، وملف واحد فقط على القرص.
            self.assertEqual(len(calls), 1)
            self.assertEqual(len(list(Path(self.tmp.name).glob("erp-v3-scheduled-backup-*.dump"))), 1)
            runs = list(BackupRun.objects.filter(schedule=self.schedule))
            self.assertEqual(sorted(r.status for r in runs), [BackupRun.STATUS_OK, BackupRun.STATUS_SKIPPED])
            skipped = next(r for r in runs if r.status == BackupRun.STATUS_SKIPPED)
            self.assertEqual(skipped.attempts, 0)
            self.assertEqual(skipped.filename, "")
            # التخطي ليس فشلًا ولا يمس حالة الجدول.
            self.schedule.refresh_from_db()
            self.assertEqual(self.schedule.last_status, BackupRun.STATUS_OK)
            self.assertEqual(self.schedule.consecutive_failures, 0)
            self.assertIsNone(self.schedule.next_retry_at)

            # القفل تحرر بعد الانتهاء: تشغيل لاحق ينفّذ عاديًا.
            run = run_scheduled_backup(BackupSchedule.objects.get(pk=self.schedule.pk))
            self.assertEqual(run.status, BackupRun.STATUS_OK)
            self.assertEqual(len(calls), 2)
            self.assertNotEqual(calls[0], calls[1])

    def test_backup_filenames_unique_within_same_second(self):
        names = {backup_filename_now(prefix="erp-v3-auto-backup-") for _ in range(200)}
        self.assertEqual(len(names), 200)
        for name in names:
            self.assertTrue(SAFE_FILENAME.match(name), name)
        # الأسماء القديمة بلا لاحقة تبقى صالحة للتنزيل.
        self.assertTrue(SAFE_FILENAME.match("erp-v3-auto-backup-20261208_220000.dump"))
