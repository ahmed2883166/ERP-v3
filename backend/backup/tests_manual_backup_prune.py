"""تقليم نسخ أداة المالك اليدوية — الأسماء الحقيقية اللي الأداة بتنتجها.

بند تدقيق ١٨/١٢/٢٠٢٦ (أ): `_prune_dir` يطابق بادئات نسخ البرنامج وحدها
(`erp-v3-auto-backup-*` و`erp-v3-scheduled-backup-*`)، أما الأداة فتكتب
`erp-v3-<قاعدة>-<yyyyMMdd-HHmmss>.dump` (Admrail-Backup.ps1 سطر ٤٥٤) — فما
كانش فيه أي تقليم لنسخها: ملف عمره ٤٠ يومًا يبقى مهما ضُبطت سياسة الاحتفاظ.
"""

import os
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from django.test import SimpleTestCase, override_settings

from backup import services


def _touch(directory, name, age_days):
    path = Path(directory) / name
    path.write_bytes(b"dump")
    stamp = time.time() - (age_days * 86400)
    os.utime(path, (stamp, stamp))
    return path


class ManualBackupNameTests(SimpleTestCase):
    def test_toolkit_names_are_recognised(self):
        self.assertTrue(services.is_manual_backup_filename("erp-v3-erp_v3-20261218-190000.dump"))
        self.assertTrue(services.is_manual_backup_filename("erp-v3-admrail-20260101-000000.dump"))

    def test_program_backup_names_are_not_manual(self):
        for name in (
            "erp-v3-auto-backup-c3-20261218_190000_000000-abcd1234.dump",
            "erp-v3-scheduled-backup-c3-20261218_190000_000000-abcd1234.dump",
            "erp-v3-backup-20261218_190000_000000-abcd1234.dump",
        ):
            self.assertFalse(services.is_manual_backup_filename(name), name)


class ManualBackupPruneTests(SimpleTestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    @override_settings(BACKUP_RETENTION_DAYS=30)
    def test_old_toolkit_backup_is_removed_and_the_newest_kept(self):
        old = _touch(self.dir, "erp-v3-erp_v3-20261101-090000.dump", 40)
        older = _touch(self.dir, "erp-v3-erp_v3-20261001-090000.dump", 70)
        newest = _touch(self.dir, "erp-v3-erp_v3-20261218-190000.dump", 0)
        removed = services.prune_manual_backups(self.dir)
        self.assertEqual(removed, 2)
        self.assertFalse(old.exists())
        self.assertFalse(older.exists())
        self.assertTrue(newest.exists())

    @override_settings(BACKUP_RETENTION_DAYS=30)
    def test_the_newest_backup_is_never_removed(self):
        # كل النسخ أقدم من النافذة: الأحدث تبقى شبكة الأمان الأخيرة.
        _touch(self.dir, "erp-v3-erp_v3-20260101-090000.dump", 400)
        _touch(self.dir, "erp-v3-erp_v3-20260102-090000.dump", 399)
        removed = services.prune_manual_backups(self.dir)
        remaining = sorted(p.name for p in self.dir.glob("*.dump"))
        self.assertEqual(remaining, ["erp-v3-erp_v3-20260102-090000.dump"])
        self.assertEqual(removed, 1)

    @override_settings(BACKUP_RETENTION_DAYS=30)
    def test_program_backups_are_left_alone(self):
        auto = _touch(self.dir, "erp-v3-auto-backup-c3-20260101_090000_000000-abcd1234.dump", 400)
        scheduled = _touch(self.dir, "erp-v3-scheduled-backup-c3-20260101_090000_000000-abcd1234.dump", 400)
        _touch(self.dir, "erp-v3-erp_v3-20261218-190000.dump", 0)
        services.prune_manual_backups(self.dir)
        self.assertTrue(auto.exists())
        self.assertTrue(scheduled.exists())

    @override_settings(BACKUP_RETENTION_DAYS=30)
    def test_checksum_sibling_goes_with_the_backup(self):
        old = _touch(self.dir, "erp-v3-erp_v3-20261001-090000.dump", 70)
        checksum = services.backup_checksum_path(old)
        checksum.write_text("deadbeef")
        _touch(self.dir, "erp-v3-erp_v3-20261218-190000.dump", 0)
        services.prune_manual_backups(self.dir)
        self.assertFalse(old.exists())
        self.assertFalse(checksum.exists())

    @override_settings(BACKUP_RETENTION_DAYS=0)
    def test_zero_retention_days_means_count_only(self):
        """صفر = احتفظ بالعدد وحده بلا حد عمر (نفس معنى _prune_dir)."""
        _touch(self.dir, "erp-v3-erp_v3-20260101-090000.dump", 400)
        newest = _touch(self.dir, "erp-v3-erp_v3-20261218-190000.dump", 400)
        removed = services.prune_manual_backups(self.dir, keep=1)
        self.assertEqual(removed, 1)
        self.assertEqual(sorted(p.name for p in self.dir.glob("*.dump")), [newest.name])

    def test_none_retention_days_means_count_only(self):
        _touch(self.dir, "erp-v3-erp_v3-20260101-090000.dump", 400)
        newest = _touch(self.dir, "erp-v3-erp_v3-20261218-190000.dump", 400)
        services.prune_manual_backups(self.dir, keep=1, keep_days=None)
        self.assertEqual(sorted(p.name for p in self.dir.glob("*.dump")), [newest.name])
