"""إصلاحات الدفعة الأولى — حزمة العميل والنسخ (أنشطة/شاشات)."""

import os
import time
from datetime import time as dtime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from backup import package, services
from backup.models import BackupRun, BackupSchedule
from retail.tests import make_company


def _bundle(source, items):
    return SimpleNamespace(
        media_dir=str(source),
        manifest={"parts": {"media": {"items": items}}},
    )


class PreRestoreSnapshotTests(SimpleTestCase):
    def test_scan_media_excludes_pre_restore_snapshots(self):
        with TemporaryDirectory() as work:
            root = Path(work)
            (root / "a.txt").write_text("now")
            snap = root / ".pre-restore-20260101_000000-abcd"
            snap.mkdir()
            (snap / "a.txt").write_text("old")
            files, notes = package.scan_media(root)
            self.assertEqual([rel for rel, _ in files], ["a.txt"])
            self.assertEqual(notes, [])

    def test_restore_copies_original_and_prunes_older_snapshots(self):
        with TemporaryDirectory() as work:
            root = Path(work)
            source, target = root / "src", root / "media"
            source.mkdir()
            target.mkdir()
            (source / "a.txt").write_text("new!")
            (target / "a.txt").write_text("old")
            for stamp in ("20250101_000000-aaaa", "20250102_000000-bbbb"):
                old = target / f".pre-restore-{stamp}"
                old.mkdir()
                (old / "a.txt").write_text("older")
                past = time.time() - 86400
                os.utime(old, (past, past))
            result = services.restore_bundle_media(_bundle(source, [["a.txt", 4, ""]]), target=target)
            self.assertEqual((target / "a.txt").read_text(), "new!")
            self.assertEqual(result["snapshot_files"], 1)
            self.assertEqual(result["snapshot_pruned"], 1)
            snapshots = list(target.glob(".pre-restore-*"))
            self.assertEqual(len(snapshots), 2)
            self.assertIn("old", [(s / "a.txt").read_text() for s in snapshots])

    def test_failed_replacement_keeps_original_in_place(self):
        with TemporaryDirectory() as work:
            root = Path(work)
            source, target = root / "src", root / "media"
            source.mkdir()
            target.mkdir()
            (source / "a.txt").write_text("new!")
            (target / "a.txt").write_text("old")
            real_copy2 = services.shutil.copy2

            def flaky(src, dst, *args, **kwargs):
                if "restore-tmp" in str(dst):
                    raise OSError("disk full")
                return real_copy2(src, dst, *args, **kwargs)

            with mock.patch.object(services.shutil, "copy2", side_effect=flaky):
                result = services.restore_bundle_media(_bundle(source, [["a.txt", 4, ""]]), target=target)
            self.assertEqual(len(result["errors"]), 1)
            self.assertEqual((target / "a.txt").read_text(), "old")


class PruneAndStageTests(SimpleTestCase):
    def test_age_prune_never_deletes_within_keep_window(self):
        # بند ٣٤ (دفعة ٣): العمر لا يمحو نافذة العدد — ٣ نسخ ضمن
        # keep=7 تبقى كلها مهما قدمت، لا الأحدث وحدها.
        with TemporaryDirectory() as work:
            directory = Path(work)
            for index in range(3):
                path = directory / f"{services.SCHEDULED_BACKUP_PREFIX}2026010{index}_000000.dump"
                path.write_bytes(b"x")
                stamp = time.time() - (400 - index) * 86400
                os.utime(path, (stamp, stamp))
            with mock.patch.object(services, "pending_reset_backups", return_value=set()):
                services._prune_dir(directory, services.SCHEDULED_BACKUP_PREFIX, keep=7, keep_days=30)
            remaining = sorted(p.name for p in directory.glob("*.dump"))
            self.assertEqual(len(remaining), 3)

    def test_stage_upload_rejects_oversize_before_writing(self):
        upload = SimpleNamespace(size=services.MAX_UPLOAD_BYTES + 1, chunks=lambda: iter([b"x"]))
        with self.assertRaises(services.BackupError):
            services.stage_restore_upload(upload)


class PartialRunProtectionTests(TestCase):
    def setUp(self):
        self.company, _branch, _user = make_company()
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.override = override_settings(BACKUP_DIR=self.tmp.name)
        self.override.enable()
        self.addCleanup(self.override.disable)

    def _partial(self):
        filename = "erp-v3-scheduled-backup-c1-20261220_000000.dump"
        (Path(self.tmp.name) / filename).write_bytes(b"primary")
        return BackupRun.objects.create(
            company=self.company,
            status=BackupRun.STATUS_PARTIAL,
            filename=filename,
            secondary_status="FAILED",
            error="secondary failed",
            finished_at=timezone.now(),
        )

    def test_only_partial_run_cannot_be_deleted(self):
        run = self._partial()
        with self.assertRaises(ValueError):
            services.delete_backup_run(run)
        self.assertTrue(BackupRun.objects.filter(pk=run.pk).exists())

    def test_scheduler_status_flags_partial_as_not_setup_ok(self):
        BackupSchedule.objects.create(
            company=self.company,
            frequency=BackupSchedule.FREQUENCY_DAILY,
            time_of_day=dtime(2, 0),
            is_active=True,
        )
        self._partial()
        status = services.scheduler_status(self.company)
        self.assertFalse(status["setup_ok"])
        self.assertTrue(status["secondary_failed"])
        self.assertIsNotNone(status["last_success_at"])
