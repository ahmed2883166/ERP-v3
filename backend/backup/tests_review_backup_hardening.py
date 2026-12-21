"""تصلّب النسخ الاحتياطي: تحقق بعد النسخة، إصدارات الأدوات، المجلد المؤقت،
والتدوير بالعمر وفحص المساحة.

بنود مراجعة ١٨/١٢/٢٠٢٦:
- [١٩/م-٤] تحقق بعد النسخة (pg_restore -l + بصمة SHA-256)، وفشل الوجهة
  الثانية يُعرض فشلًا لا نجاحًا.
- [١٨] فحص إصدار pg_dump/pg_restore مقابل الخادم قبل النسخ/الاستعادة.
- [١٦/٢٥] ملف النص الصريح في مجلد 0700 باسم عشوائي، وحذف مضمون.
- [٣٤] فحص مساحة القرص، والتدوير بالعمر لا بالعدد وحده.
"""

import json
import os
import shutil
import time
from datetime import time as dtime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.test import TestCase, override_settings

from backup import services
from backup.models import BackupRun, BackupSchedule
from backup.services import BackupError
from retail.tests import make_company


class PgVersionGuardTests(TestCase):
    """[١٨] أداة أقدم من الخادم تُرفض برسالة تذكر الإصدارين."""

    def test_older_client_is_refused_with_both_versions(self):
        with patch.object(services, "pg_tool_version", return_value=("pg_dump (PostgreSQL) 15.4", 15)):
            with patch.object(services, "server_version", return_value=("16.2", 16)):
                with self.assertRaises(BackupError) as caught:
                    services.assert_pg_versions_compatible("pg_dump")
        message = str(caught.exception)
        self.assertIn("15.4", message)
        self.assertIn("16.2", message)

    def test_same_major_version_passes(self):
        with patch.object(services, "pg_tool_version", return_value=("pg_dump (PostgreSQL) 16.2", 16)):
            with patch.object(services, "server_version", return_value=("16.2", 16)):
                client, server = services.assert_pg_versions_compatible("pg_dump")
        self.assertIn("16.2", client)
        self.assertEqual(server, "16.2")

    def test_dump_is_refused_before_writing_when_versions_disagree(self):
        with TemporaryDirectory() as work:
            target = Path(work) / "x.dump"
            with patch.object(services, "pg_tool_version", return_value=("pg_dump (PostgreSQL) 15.4", 15)):
                with patch.object(services, "server_version", return_value=("16.2", 16)):
                    with patch("backup.services.subprocess.run") as run:
                        with self.assertRaises(BackupError):
                            services.run_pg_dump(target)
            self.assertFalse(run.called)
            self.assertFalse(target.exists())


class DiskSpaceGuardTests(TestCase):
    """[٣٤] لا نسخة على قرص لا يتسع لها."""

    def test_low_disk_is_refused_before_dump(self):
        with TemporaryDirectory() as work:
            target = Path(work) / "x.dump"
            real = shutil.disk_usage(work)
            with patch("backup.services.shutil.disk_usage", return_value=real):
                with self.assertRaises(BackupError) as caught:
                    services.assert_disk_space(target, required_bytes=real.free + 1)
            self.assertIn("المساحة الحرة", str(caught.exception))

    @override_settings(BACKUP_MIN_FREE_BYTES=10**18)
    def test_write_encrypted_backup_stops_before_pg_dump(self):
        with TemporaryDirectory() as work:
            target = Path(work) / "x.dump"
            with patch("backup.services.run_pg_dump") as dump:
                with self.assertRaises(BackupError):
                    services.write_encrypted_backup(target)
            self.assertFalse(dump.called)
            self.assertFalse(target.exists())


class TempDirHardeningTests(TestCase):
    """[١٦/٢٥] مجلد 0700 باسم عشوائي، واسم ملف فريد، وحذف مضمون."""

    def test_plain_dump_lives_in_private_random_dir_and_is_removed_on_failure(self):
        with TemporaryDirectory() as work:
            target = Path(work) / "x.dump"
            seen = {}

            def fake_dump(path):
                path = Path(path)
                seen["name"] = path.name
                seen["dir"] = path.parent
                seen["mode"] = path.parent.stat().st_mode & 0o777
                seen["file_mode"] = path.stat().st_mode & 0o777
                raise BackupError("فشل متعمد")

            with patch("backup.services.run_pg_dump", side_effect=fake_dump):
                with self.assertRaises(BackupError):
                    services.write_encrypted_backup(target)

            self.assertEqual(seen["mode"], 0o700)
            self.assertEqual(seen["file_mode"], 0o600)
            # اسم عشوائي غير متوقع، لا اسم النسخة نفسه.
            self.assertNotEqual(seen["name"], f"{target.name}.plain")
            self.assertRegex(seen["name"], r"^plain-\d+-[0-9a-f]{16}\.dump$")
            self.assertFalse(seen["dir"].exists())

    def test_two_backups_use_different_temp_names(self):
        names = []

        def fake_dump(path):
            names.append(Path(path).name)
            raise BackupError("توقف")

        with TemporaryDirectory() as work:
            target = Path(work) / "x.dump"
            with patch("backup.services.run_pg_dump", side_effect=fake_dump):
                for _ in range(2):
                    with self.assertRaises(BackupError):
                        services.write_encrypted_backup(target)
        self.assertEqual(len(set(names)), 2)


@override_settings(BACKUP_VERIFY_AFTER_CREATE=True)
class VerifyAfterBackupTests(TestCase):
    """[١٩/م-٤] نسخة لا تُقرأ = فشل صريح، ولا ملف يُترك للمستخدم."""

    def test_unreadable_dump_fails_and_leaves_no_file(self):
        with TemporaryDirectory() as work:
            target = Path(work) / "x.dump"
            with patch("backup.services.run_pg_dump", side_effect=lambda p: Path(p).write_bytes(b"PGDMP-FAKE")):
                with self.assertRaises(BackupError) as caught:
                    services.write_encrypted_backup(target)
            self.assertIn("لم تجتز التحقق", str(caught.exception))
            self.assertFalse(target.exists())
            self.assertFalse(services.backup_checksum_path(target).exists())

    def test_real_backup_records_sha256_and_detects_change(self):
        with TemporaryDirectory() as work:
            target = Path(work) / "x.dump"
            services.write_encrypted_backup(target)
            sidecar = services.backup_checksum_path(target)
            self.assertTrue(sidecar.exists())
            # السطر الأول البصمة وحدها؛ السطر الثاني ملخص الحزمة (مرفقات/
            # مفاتيح/ترخيص) — البصمة تُقرأ من السطر الأول لا من الملف كله.
            lines = sidecar.read_text(encoding="utf-8").splitlines()
            digest = lines[0].strip()
            self.assertEqual(digest, services._sha256_file(target))
            self.assertEqual(len(lines), 2, "ملخص الحزمة يجب أن يُسجَّل بجوار النسخة")
            self.assertTrue(json.loads(lines[1])["format"].startswith("erp-v3-backup-package"))
            self.assertEqual(services.assert_backup_checksum(target), digest)
            # تعديل بايت واحد بعد الكتابة يُكتشف.
            raw = bytearray(target.read_bytes())
            raw[-1] ^= 0xFF
            target.write_bytes(bytes(raw))
            with self.assertRaises(BackupError):
                services.assert_backup_checksum(target)


@override_settings(BACKUP_RETRY_DELAY_SECONDS=0)
class SecondaryFailureIsFailureTests(TestCase):
    """[١٩/م-٤] فشل الوجهة الثانية يُسجَّل فشلًا ويُعيد المحاولة."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.schedule = BackupSchedule.objects.create(
            company=self.company,
            frequency=BackupSchedule.FREQUENCY_DAILY,
            time_of_day=dtime(0, 0),
            keep_n=3,
            is_active=True,
        )

    def test_secondary_failure_marks_the_run_failed(self):
        def fake_write(path):
            Path(path).write_bytes(b"ENCRYPTED-FAKE")
            return Path(path)

        failed = {"configured": True, "ok": False, "path": "", "error": "القرص الثاني غير متاح", "warning": None}
        with patch("backup.services.write_encrypted_backup", side_effect=fake_write):
            with patch("backup.services.copy_to_secondary", return_value=failed):
                run = services.run_scheduled_backup(self.schedule)

        # (بند ١٠٠) الأساسية نجحت: الحالة «جزئية»، وإعادة المحاولة تخصّ
        # النسخة الثانية وحدها (بلا pg_dump جديد) وتبقى مجدولة.
        self.assertEqual(run.status, BackupRun.STATUS_PARTIAL)
        self.assertEqual(run.secondary_status, "FAILED")
        self.assertIn("النسخة الثانية فشلت", run.error)
        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.last_status, BackupRun.STATUS_PARTIAL)
        self.assertIsNotNone(self.schedule.next_retry_at)
        self.assertIsNotNone(run.secondary_retry_at)
        self.assertEqual(run.secondary_attempts, 1)


class AgeRetentionTests(TestCase):
    """[٣٤] العمر لا يمحو نافذة العدد: أحدث keep نسخة تبقى مهما قدمت."""

    def test_old_files_are_kept_within_keep_count(self):
        with TemporaryDirectory() as work:
            directory = Path(work)
            old = directory / "erp-v3-scheduled-backup-20200101_000000_000000-aaaaaaaa.dump"
            recent = directory / "erp-v3-scheduled-backup-20261218_000000_000000-bbbbbbbb.dump"
            for path in (old, recent):
                path.write_bytes(b"x")
                services.backup_checksum_path(path).write_text("digest\n", encoding="utf-8")
            stale = time.time() - 90 * 86400
            os.utime(old, (stale, stale))

            removed = services._prune_dir(directory, services.SCHEDULED_BACKUP_PREFIX, keep=10, keep_days=30)

            # ضمن نافذة العدد (2 من 10): العمر وحده لا يحذف.
            self.assertEqual(removed, 0)
            self.assertTrue(old.exists())
            self.assertTrue(services.backup_checksum_path(old).exists())
            self.assertTrue(recent.exists())
            self.assertTrue(services.backup_checksum_path(recent).exists())

    def test_count_retention_still_keeps_the_newest(self):
        with TemporaryDirectory() as work:
            directory = Path(work)
            paths = []
            for index in range(4):
                path = directory / f"erp-v3-scheduled-backup-2026120{index}_000000_000000-{index:08x}.dump"
                path.write_bytes(b"x")
                os.utime(path, (time.time() - index * 60, time.time() - index * 60))
                paths.append(path)
            services._prune_dir(directory, services.SCHEDULED_BACKUP_PREFIX, keep=2, keep_days=0)
            self.assertTrue(paths[0].exists())
            self.assertTrue(paths[1].exists())
            self.assertFalse(paths[2].exists())
            self.assertFalse(paths[3].exists())


@override_settings(BACKUP_ENCRYPTION_KEY="", BACKUP_ENCRYPTION_KEY_FILE="")
class KeyProvisioningTests(TestCase):
    """[٢٣/م-٥] مسار يجهّز مفتاح النسخ في تثبيت نظيف — بلا طباعة المفتاح."""

    def test_ensure_key_creates_private_key_file(self):
        from backup import crypto

        with TemporaryDirectory() as work:
            target = Path(work) / "keys" / "backup.key"
            text, created = crypto.ensure_backup_key(path=target)
            self.assertTrue(created)
            self.assertEqual(target.stat().st_mode & 0o777, 0o600)
            self.assertEqual(target.read_text(encoding="utf-8").strip(), text)
            # المفتاح الناتج صالح فعلًا: يُفك إلى 32 بايت.
            crypto._decode_key(text, "BACKUP_ENCRYPTION_KEY")

    def test_existing_key_is_never_replaced(self):
        from backup import crypto

        with TemporaryDirectory() as work:
            target = Path(work) / "backup.key"
            first, created = crypto.ensure_backup_key(path=target)
            self.assertTrue(created)
            second, created_again = crypto.ensure_backup_key(path=target)
            self.assertFalse(created_again)
            self.assertEqual(first, second)

    def test_key_file_path_is_recorded_in_env_without_the_key(self):
        from backup import crypto

        with TemporaryDirectory() as work:
            target = Path(work) / "backup.key"
            env_file = Path(work) / ".env"
            env_file.write_text("SECRET_KEY=x\n", encoding="utf-8")
            text, _created = crypto.ensure_backup_key(path=target, env_path=env_file)
            content = env_file.read_text(encoding="utf-8")
            self.assertIn(f"BACKUP_ENCRYPTION_KEY_FILE={target}", content)
            self.assertNotIn(text, content)

    def test_management_command_prepares_the_key(self):
        from io import StringIO

        from django.core.management import call_command

        with TemporaryDirectory() as work:
            target = Path(work) / "backup.key"
            out = StringIO()
            call_command("init_backup_key", "--path", str(target), stdout=out)
            self.assertTrue(target.exists())
            printed = out.getvalue()
            self.assertIn("أُنشئ مفتاح نسخ جديد", printed)
            # المفتاح نفسه لا يُطبع في أي مخرج.
            self.assertNotIn(target.read_text(encoding="utf-8").strip(), printed)
            again = StringIO()
            call_command("init_backup_key", "--path", str(target), stdout=again)
            self.assertIn("موجود وصالح", again.getvalue())
