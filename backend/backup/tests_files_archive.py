"""أرشيف المرفقات: يُكتب مع النسخة المجدولة، يُستخرج سليمًا، ولا يغيّر صيغة النسخ."""

import os
import tempfile
import time
from datetime import time as dtime
from pathlib import Path
from unittest import skipUnless
from unittest.mock import patch

from django.test import TestCase, override_settings

from backup import files_archive
from backup.models import BackupRun, BackupSchedule
from backup.services import run_scheduled_backup
from retail.tests import make_company


class FilesArchiveUnitTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.media = self.root / "media"
        self.media.mkdir()
        self.override = override_settings(MEDIA_ROOT=self.media, BACKUP_DIR=str(self.root / "backups"))
        self.override.enable()
        self.addCleanup(self.override.disable)

    def _write(self, name: str, payload: bytes) -> Path:
        path = self.media / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
        return path

    def test_archive_is_encrypted_and_restores_exact_bytes(self):
        self._write("invoice.pdf", b"%PDF-1.4 first")
        self._write("sub/logo.png", b"\x89PNG")
        result = files_archive.create_files_archive()
        self.assertFalse(result["skipped"])
        archive = Path(files_archive.backups_dir()) / result["filename"]
        self.assertTrue(archive.is_file())
        self.assertTrue(files_archive.crypto.is_encrypted_file(archive), "الأرشيف لازم يكون مشفّرًا")

        target = self.root / "restored"
        restored = files_archive.restore_files(archive, target)
        self.assertEqual(restored["restored"], 2)
        self.assertEqual((target / "invoice.pdf").read_bytes(), b"%PDF-1.4 first")
        self.assertEqual((target / "sub" / "logo.png").read_bytes(), b"\x89PNG")

    def test_unchanged_media_is_skipped(self):
        self._write("invoice.pdf", b"same")
        first = files_archive.create_files_archive()
        second = files_archive.create_files_archive()
        self.assertFalse(first["skipped"])
        self.assertTrue(second["skipped"])
        self.assertEqual(len(files_archive.list_files_archives()), 1)

    def test_change_creates_new_archive_and_newest_is_listed_first(self):
        path = self._write("invoice.pdf", b"v1")
        first = files_archive.create_files_archive()
        path.write_bytes(b"v2-changed")
        second = files_archive.create_files_archive()
        self.assertFalse(second["skipped"])
        self.assertEqual(len(files_archive.list_files_archives()), 2)
        self.assertEqual(files_archive.list_files_archives()[0].name, second["filename"])
        self.assertNotEqual(first["filename"], second["filename"])

    def test_size_cap_falls_back_to_weekly(self):
        self._write("big.bin", b"x" * 4096)
        with override_settings(BACKUP_FILES_MAX_BYTES=1024, BACKUP_FILES_WEEKLY_WEEKDAY=0):
            # 2026-12-18 جمعة (4) — ليس يوم الأرشيف الأسبوعي
            import datetime

            friday = datetime.datetime(2026, 12, 18, 10, 0, 0)
            result = files_archive.create_files_archive(now=friday)
        self.assertTrue(result["skipped"])
        self.assertIn("أسبوعية", result["reason"])
        self.assertEqual(files_archive.list_files_archives(), [])

    def test_keep_prunes_oldest(self):
        for index in range(4):
            self._write("file.bin", f"v{index}".encode() * 10)
            files_archive.create_files_archive(force=True)
        with override_settings(BACKUP_FILES_KEEP=2):
            files_archive.prune_files_archives()
        self.assertEqual(len(files_archive.list_files_archives()), 2)

    def test_restore_refuses_path_traversal(self):
        import io
        import tarfile

        archive = self.root / "evil.tar.gz"
        with tarfile.open(archive, "w:gz") as tar:
            info = tarfile.TarInfo("../evil.txt")
            info.size = 1
            tar.addfile(info, io.BytesIO(b"x"))
        with self.assertRaises(files_archive.FilesArchiveError):
            files_archive.restore_files(archive, self.root / "evil")

    def test_restore_refuses_non_empty_target_without_force(self):
        self._write("invoice.pdf", b"x")
        result = files_archive.create_files_archive()
        archive = Path(files_archive.backups_dir()) / result["filename"]
        target = self.root / "busy"
        target.mkdir()
        (target / "keep.txt").write_text("x", encoding="utf-8")
        with self.assertRaises(files_archive.FilesArchiveError):
            files_archive.restore_files(archive, target)
        self.assertEqual(files_archive.restore_files(archive, target, force=True)["restored"], 1)

    @skipUnless(os.name != "nt", "الروابط الرمزية بتتطلب صلاحية على ويندوز")
    def test_symlinks_are_skipped(self):
        self._write("invoice.pdf", b"real")
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "secret.txt").write_bytes(b"secret")
        (self.media / "link.txt").symlink_to(outside / "secret.txt")
        (self.media / "linkdir").symlink_to(outside, target_is_directory=True)

        result = files_archive.create_files_archive()
        archive = Path(files_archive.backups_dir()) / result["filename"]
        target = self.root / "restored"
        restored = files_archive.restore_files(archive, target)

        self.assertEqual(restored["restored"], 1, "المطلوب ملف واحد فقط: الأصلي بلا الروابط")
        self.assertEqual((target / "invoice.pdf").read_bytes(), b"real")
        self.assertFalse((target / "link.txt").exists())
        self.assertFalse((target / "linkdir").exists())

    def test_files_keep_follows_database_retention_unless_explicit(self):
        from backup import services as backup_services

        with override_settings(BACKUP_FILES_KEEP=None):
            self.assertEqual(
                files_archive.files_keep(),
                max(1, backup_services.AUTO_BACKUP_KEEP),
                "بلا إعداد صريح، تدوير الأرشيف يتبع تدوير نسخ القاعدة",
            )
        with override_settings(BACKUP_FILES_KEEP=9):
            self.assertEqual(files_archive.files_keep(), 9)

    def test_nearest_archive_reports_without_touching_media(self):
        self.assertFalse(files_archive.nearest_archive()["available"])

        self._write("invoice.pdf", b"x")
        result = files_archive.create_files_archive()
        before = sorted(str(path) for path in self.media.rglob("*"))

        report = files_archive.nearest_archive()

        self.assertTrue(report["available"])
        self.assertEqual(report["filename"], result["filename"])
        self.assertIsInstance(report["delta_minutes"], int)
        self.assertEqual(sorted(str(path) for path in self.media.rglob("*")), before, "العرض مبيلمسش المرفقات")

    def test_unsafe_member_names_are_rejected(self):
        # فحص مستقل عن المنصة: نفس الحكم على لينكس وويندوز.
        for bad in ("C:/evil.txt", "C:\\evil.txt", "..\\evil.txt", "dir\\evil.txt", "/etc/passwd", "../x"):
            self.assertTrue(files_archive.unsafe_member_name(bad), bad)
        for good in ("invoice.pdf", "sub/logo.png", "مرفقات/فاتورة.pdf"):
            self.assertFalse(files_archive.unsafe_member_name(good), good)

    def test_locked_file_is_skipped_not_fatal(self):
        self._write("open.pdf", b"locked")
        self._write("closed.pdf", b"ok")
        real_add = files_archive.tarfile.TarFile.add

        def flaky_add(self, name, arcname=None, **kwargs):
            if str(arcname or "").endswith("open.pdf"):
                raise PermissionError("الملف مفتوح في برنامج آخر")
            return real_add(self, name, arcname=arcname, **kwargs)

        with patch.object(files_archive.tarfile.TarFile, "add", flaky_add):
            result = files_archive.create_files_archive()
        self.assertFalse(result["skipped"])
        self.assertEqual(result["skipped_files"], ["open.pdf"])

    def test_stale_workdirs_are_cleaned(self):
        stale = Path(files_archive.backups_dir()) / ".erp-v3-files-old"
        stale.mkdir(parents=True)
        (stale / "media.tar.gz").write_bytes(b"x")
        old = time.time() - (48 * 3600)
        os.utime(stale, (old, old))
        self.assertEqual(files_archive.cleanup_stale_workdirs(), 1)
        self.assertFalse(stale.exists())


class ScheduledBackupFilesTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.media = self.root / "media"
        self.media.mkdir()
        (self.media / "invoice.pdf").write_bytes(b"%PDF-1.4 attachment")
        self.override = override_settings(MEDIA_ROOT=self.media, BACKUP_DIR=str(self.root / "backups"))
        self.override.enable()
        self.addCleanup(self.override.disable)
        self.schedule = BackupSchedule.objects.create(
            company=self.company,
            frequency=BackupSchedule.FREQUENCY_DAILY,
            time_of_day=dtime(0, 0),
            keep_n=3,
            is_active=True,
        )

    def test_scheduled_run_writes_dump_and_files_archive(self):
        with patch("backup.services.run_pg_dump", side_effect=lambda path: Path(path).write_bytes(b"PGDMP-FAKE")):
            run = run_scheduled_backup(self.schedule)
        self.assertEqual(run.status, BackupRun.STATUS_OK)
        directory = Path(files_archive.backups_dir())
        self.assertTrue(list(directory.glob("*.dump")), "نسخة قاعدة البيانات لازم تكون موجودة")
        archives = files_archive.list_files_archives()
        self.assertEqual(len(archives), 1, "لازم يتكتب أرشيف مرفقات مع النسخة المجدولة")
        restored = files_archive.restore_files(archives[0], self.root / "restored")
        self.assertEqual(restored["restored"], 1)
        self.assertEqual((self.root / "restored" / "invoice.pdf").read_bytes(), b"%PDF-1.4 attachment")

    def test_files_failure_does_not_fail_the_database_backup(self):
        with patch("backup.services.run_pg_dump", side_effect=lambda path: Path(path).write_bytes(b"PGDMP-FAKE")):
            with patch.object(
                files_archive, "create_files_archive", side_effect=files_archive.FilesArchiveError("تعذّر")
            ):
                run = run_scheduled_backup(self.schedule)
        self.assertEqual(run.status, BackupRun.STATUS_OK)
        self.assertIn("أرشيف المرفقات", run.error)
