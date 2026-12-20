"""بند ١٠٠ (عالية): فشل النسخة الثانية لا يُفشل نسخة أساسية ناجحة.

كان: فشل الوجهة الثانية يُسجّل FAILED على التشغيل كله، فيُعاد pg_dump
كاملا كل ساعة، والتقليم لا يعمل لأن التشغيل «فاشل». صار: الحالة PARTIAL،
وإعادة المحاولة على النسخ الخارجي وحده، وبعد نفاد المحاولات يتوقف
التكرار ويظهر تنبيه ظاهر للمالك.
"""

import hashlib
import os
import shutil
import tempfile
import time
from datetime import time as dtime
from datetime import timedelta
from pathlib import Path
from unittest import mock

from django.test import TestCase
from django.utils import timezone

from alerts.services import collect_alerts
from backup import services
from backup.models import BackupRun, BackupSchedule, RestoreRequest
from core.models import User
from backup.services import backup_dir, retry_secondary_copy, run_scheduled_backup
from retail.tests import make_company


class PartialSecondaryRetryTests(TestCase):
    def setUp(self):
        self.company, _branch, _user = make_company()
        self.schedule = BackupSchedule.objects.create(
            company=self.company,
            frequency=BackupSchedule.FREQUENCY_DAILY,
            time_of_day=dtime(0, 0),
            keep_n=2,
            is_active=True,
        )
        self.filename = services.backup_filename_now(prefix=services.SCHEDULED_BACKUP_PREFIX, company=self.company)
        self.primary = backup_dir() / self.filename
        self.primary.write_bytes(b"ENCRYPTED-FAKE")
        self.addCleanup(self.primary.unlink, True)

    def _partial_run(self, attempts=1, retry_at=None):
        run = BackupRun.objects.create(
            company=self.company,
            schedule=self.schedule,
            status=BackupRun.STATUS_PARTIAL,
            filename=self.filename,
            size_bytes=self.primary.stat().st_size,
            secondary_status="FAILED",
            secondary_error="القرص الثاني غير متاح",
            secondary_attempts=attempts,
            secondary_retry_at=retry_at or (timezone.now() - timedelta(minutes=1)),
            error="النسخة الأساسية نجحت، لكن النسخة الثانية فشلت: القرص الثاني غير متاح",
            finished_at=timezone.now(),
        )
        self.schedule.last_status = BackupRun.STATUS_PARTIAL
        self.schedule.last_error = run.error
        self.schedule.next_retry_at = run.secondary_retry_at
        self.schedule.save(update_fields=["last_status", "last_error", "next_retry_at"])
        return run

    def test_retry_copies_only_the_secondary_without_a_new_dump(self):
        run = self._partial_run()
        ok = {"configured": True, "ok": True, "path": "/mnt/second/x.dump", "error": "", "warning": None}
        with (
            mock.patch("backup.services.write_encrypted_backup", side_effect=AssertionError("pg_dump جديد!")),
            mock.patch("backup.services.copy_to_secondary", return_value=ok) as copy,
            mock.patch("backup.services.prune_scheduled_backups") as prune,
        ):
            result = run_scheduled_backup(self.schedule)
        copy.assert_called_once()
        prune.assert_called_once()
        self.assertEqual(result.pk, run.pk)
        run.refresh_from_db()
        self.assertEqual(run.status, BackupRun.STATUS_OK)
        self.assertEqual(run.secondary_status, "OK")
        self.assertIsNone(run.secondary_retry_at)
        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.last_status, BackupRun.STATUS_OK)
        self.assertIsNone(self.schedule.next_retry_at)
        self.assertEqual(self.schedule.consecutive_failures, 0)

    def test_retry_stops_after_the_cap_and_flags_the_owner(self):
        run = self._partial_run(attempts=0)
        failed = {"configured": True, "ok": False, "path": "", "error": "القرص الثاني غير متاح", "warning": None}
        with mock.patch("backup.services.copy_to_secondary", return_value=failed):
            for _attempt in range(services.BACKUP_SECONDARY_MAX_ATTEMPTS):
                run = retry_secondary_copy(self.schedule, run)
        run.refresh_from_db()
        self.schedule.refresh_from_db()
        self.assertEqual(run.secondary_attempts, services.BACKUP_SECONDARY_MAX_ATTEMPTS)
        self.assertTrue(run.secondary_retry_exhausted)
        self.assertIsNone(run.secondary_retry_at)
        self.assertIsNone(self.schedule.next_retry_at)
        self.assertIn("توقفت إعادة المحاولة", self.schedule.last_error)
        # الأساسية ما زالت موجودة ولم تُمسّ.
        self.assertTrue(self.primary.is_file())

    def test_retry_refused_when_the_primary_file_is_gone(self):
        run = self._partial_run()
        self.primary.unlink()
        with mock.patch("backup.services.copy_to_secondary") as copy:
            result = retry_secondary_copy(self.schedule, run)
        copy.assert_not_called()
        self.assertTrue(result.secondary_retry_exhausted)
        self.schedule.refresh_from_db()
        self.assertIn("لم تعد موجودة", self.schedule.last_error)

    def test_partial_state_raises_a_visible_alert(self):
        self._partial_run()
        alerts = collect_alerts(self.company)
        kinds = {alert["kind"] for alert in alerts["alerts"]}
        self.assertIn("backup_secondary_failed", kinds)


class SecondaryCopyIsolationTests(TestCase):
    """نسخة ثانية فاشلة لا تُلغي نسخة أساسية ناجحة على القرص."""

    def setUp(self):
        self.company, _branch, _user = make_company()

    def test_primary_file_survives_a_secondary_failure(self):
        work = Path(backup_dir()) / "secondary-test.dump"
        work.write_bytes(b"ENCRYPTED")
        self.addCleanup(work.unlink, True)
        settings_obj = services.get_backup_settings(self.company)
        if settings_obj is None:
            settings_obj = services.BackupSettings.objects.create(company=self.company)
        settings_obj.secondary_dir = str(Path(backup_dir()) / ".." / "outside-secondary")
        settings_obj.save(update_fields=["secondary_dir"])
        result = services.copy_to_secondary(self.company, work, prefix="erp-v3-", keep=1)
        self.assertFalse(result["ok"])
        self.assertTrue(work.is_file(), "النسخة الأساسية اتمحيت بعد فشل الثانية")
        shutil.rmtree(Path(backup_dir()) / ".." / "outside-secondary", ignore_errors=True)


class AtomicSecondaryCopyTests(TestCase):
    """بند ٩٩ — نسخ الوجهة الثانية ذرّي وببصمة، لا ملف نصف مكتوب."""

    def setUp(self):
        self.company, _branch, _user = make_company()
        self.source = Path(backup_dir()) / "atomic-source.dump"
        self.source.write_bytes(b"ENCRYPTED-PAYLOAD" * 100)
        self.addCleanup(self.source.unlink, True)
        self.secondary = Path(tempfile.mkdtemp(prefix="erp-v3-secondary-"))
        self.addCleanup(shutil.rmtree, self.secondary, True)
        self.dest = self.secondary / "dest"
        settings_obj = services.get_backup_settings(self.company) or services.BackupSettings.objects.create(
            company=self.company
        )
        settings_obj.secondary_dir = str(self.dest)
        settings_obj.save(update_fields=["secondary_dir"])
        # جذر الوجهة الثانية مقيّد في الإعدادات: يُوجَّه إلى مجلد التست.
        root_patcher = mock.patch("backup.services.secondary_root", return_value=str(self.secondary))
        root_patcher.start()
        self.addCleanup(root_patcher.stop)
        # الملف هنا وهمي (لا يُشفَّر فعليًا): الفحص الأمني «ملف غير مشفر»
        # يُتجاوَز لأن موضوع التست هو الذرّية والبصمة لا التشفير.
        patcher = mock.patch("backup.services.crypto.is_encrypted_file", return_value=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_copy_is_verified_and_leaves_no_temp_file(self):
        result = services.copy_to_secondary(self.company, self.source, prefix="erp-v3-", keep=1)
        self.assertTrue(result["ok"], result["error"])
        self.assertEqual(result["sha256"], services._sha256_file(self.source))
        self.assertEqual(sorted(p.name for p in self.dest.iterdir()), [self.source.name])

    def test_interrupted_copy_leaves_no_partial_file(self):
        def broken_copy(source, dest, length=0):
            dest.write(b"HALF")
            raise OSError("انقطع النسخ")

        with mock.patch("backup.services.shutil.copyfileobj", side_effect=broken_copy):
            result = services.copy_to_secondary(self.company, self.source, prefix="erp-v3-", keep=1)
        self.assertFalse(result["ok"])
        self.assertEqual(list(self.dest.iterdir()), [], "بقي ملف نصف مكتوب في الوجهة الثانية")

    def test_mismatched_fingerprint_is_refused(self):
        real = services._sha256_file
        calls = {"n": 0}

        def flaky(path):
            calls["n"] += 1
            return "0" * 64 if calls["n"] == 2 else real(path)

        with mock.patch("backup.services._sha256_file", side_effect=flaky):
            result = services.copy_to_secondary(self.company, self.source, prefix="erp-v3-", keep=1)
        self.assertFalse(result["ok"])
        self.assertIn("بصمة", result["error"])
        self.assertEqual(list(self.dest.iterdir()), [])


class InFlightRestoreGuardTests(TestCase):
    """بند ٩٦ — تنظيف الحجوزات لا يحذف استعادة جارية."""

    def setUp(self):
        self.user = User.objects.create_superuser(
            username="restore-inflight", password="pass12345", email="i@example.test"
        )

    def _staging(self, used_at):
        work = Path(tempfile.mkdtemp(prefix=services.RESTORE_STAGING_PREFIX))
        self.addCleanup(shutil.rmtree, work, True)
        staged = work / "upload.dump"
        staged.write_bytes(b"x")
        old = time.time() - 7200
        os.utime(work, (old, old))
        RestoreRequest.objects.create(
            user=self.user,
            token_hash=services._hash_token(f"tok-{time.time_ns()}"),
            filename="upload.dump",
            staged_path=str(staged),
            size_bytes=1,
            sha256=hashlib.sha256(b"x").hexdigest(),
            database_name="erp_inflight",
            expires_at=timezone.now() + timedelta(minutes=10),
            used_at=used_at,
        )
        return work

    def test_running_restore_directory_survives_the_sweep(self):
        work = self._staging(used_at=timezone.now())
        services.prune_stale_restore_staging()
        self.assertTrue(work.exists(), "ملف استعادة جارية اتمحى تحت قدميها")

    def test_abandoned_reservation_is_swept(self):
        work = self._staging(used_at=timezone.now() - timedelta(hours=3))
        services.prune_stale_restore_staging()
        self.assertFalse(work.exists(), "حجز مهجور لم يُنظف")


class OrphanSweepTests(TestCase):
    """بند ١٢٠ — يتامى القتل/الكهرباء: RUNNING أبدي ونص صريح بلا كنس."""

    def setUp(self):
        self.company, _branch, _user = make_company()

    def test_stale_running_run_is_closed_as_failed(self):
        run = BackupRun.objects.create(company=self.company, status=BackupRun.STATUS_RUNNING)
        BackupRun.objects.filter(pk=run.pk).update(started_at=timezone.now() - timedelta(hours=8))
        services.sweep_backup_orphans()
        run.refresh_from_db()
        self.assertEqual(run.status, BackupRun.STATUS_FAILED)
        self.assertIn("انقطعت العملية", run.error)
        self.assertIsNotNone(run.finished_at)

    def test_fresh_running_run_is_left_alone(self):
        run = BackupRun.objects.create(company=self.company, status=BackupRun.STATUS_RUNNING)
        services.sweep_backup_orphans()
        run.refresh_from_db()
        self.assertEqual(run.status, BackupRun.STATUS_RUNNING)

    def test_orphan_plaintext_directory_is_removed(self):
        work = Path(backup_dir()) / f".erp-v3-plain-{time.time_ns()}"
        work.mkdir(parents=True)
        (work / "plain.dump").write_bytes(b"PLAINTEXT")
        old = time.time() - 8 * 3600
        os.utime(work, (old, old))
        services.sweep_backup_orphans()
        self.assertFalse(work.exists(), "مجلد نص صريح يتيم بقي على القرص")
