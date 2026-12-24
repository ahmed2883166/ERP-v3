"""نسخ أداة المالك اليدوية — تُذكر في تقرير وتحذير، ولا تُحذف تلقائيًا.

تحذير بدل حذف (قرار تشغيلي من مساعد المالك، متسق مع اتجاه المالك في عدم
الحذف التلقائي): نسخة عملها هو بيده من الأداة
(`erp-v3-<قاعدة>-<yyyyMMdd-HHmmss>.dump` — Admrail-Backup.ps1) لا تُحذف
تلقائيًا أبدًا. كان `prune_manual_backups` يحذف ما زاد عن الأحدث إذا
تجاوز `BACKUP_RETENTION_DAYS`، فنسخة أخذها المالك قبل تحديث أو تصفير كانت
تختفي في أول نسخة مجدولة تالية. الآن تُذكر بالاسم والحجم والعمر، والحذف
من تاب قاعدة البيانات بضغطته — نفس منطق قواعد الرجوع القديمة.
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


class ManualBackupReportTests(SimpleTestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    @override_settings(BACKUP_RETENTION_DAYS=30)
    def test_old_toolkit_backups_are_reported_and_kept(self):
        old = _touch(self.dir, "erp-v3-erp_v3-20261101-090000.dump", 40)
        older = _touch(self.dir, "erp-v3-erp_v3-20261001-090000.dump", 70)
        newest = _touch(self.dir, "erp-v3-erp_v3-20261218-190000.dump", 0)
        stale = services.report_manual_backups(self.dir)
        self.assertEqual([item["name"] for item in stale], [old.name, older.name])
        self.assertTrue(old.exists())
        self.assertTrue(older.exists())
        self.assertTrue(newest.exists())
        for item in stale:
            self.assertGreater(item["age_days"], 29)
            self.assertEqual(item["size_bytes"], 4)

    @override_settings(BACKUP_RETENTION_DAYS=30)
    def test_newest_backup_is_not_reported(self):
        _touch(self.dir, "erp-v3-erp_v3-20260101-090000.dump", 400)
        _touch(self.dir, "erp-v3-erp_v3-20260102-090000.dump", 399)
        stale = services.report_manual_backups(self.dir)
        self.assertEqual([item["name"] for item in stale], ["erp-v3-erp_v3-20260101-090000.dump"])
        self.assertEqual(len(list(self.dir.glob("*.dump"))), 2)

    @override_settings(BACKUP_RETENTION_DAYS=30)
    def test_program_backups_are_not_reported_nor_touched(self):
        _touch(self.dir, "erp-v3-auto-backup-c3-20260101_090000_000000-abcd1234.dump", 400)
        _touch(self.dir, "erp-v3-scheduled-backup-c3-20260101_090000_000000-abcd1234.dump", 400)
        _touch(self.dir, "erp-v3-erp_v3-20261218-190000.dump", 0)
        stale = services.report_manual_backups(self.dir)
        self.assertEqual(stale, [])
        self.assertEqual(len(list(self.dir.glob("*.dump"))), 3)

    @override_settings(BACKUP_RETENTION_DAYS=30)
    def test_checksum_sibling_is_left_in_place(self):
        old = _touch(self.dir, "erp-v3-erp_v3-20261001-090000.dump", 70)
        checksum = services.backup_checksum_path(old)
        checksum.write_text("deadbeef")
        _touch(self.dir, "erp-v3-erp_v3-20261218-190000.dump", 0)
        services.report_manual_backups(self.dir)
        self.assertTrue(old.exists())
        self.assertTrue(checksum.exists())

    @override_settings(BACKUP_RETENTION_DAYS=0)
    def test_zero_retention_days_reports_beyond_the_count(self):
        older = _touch(self.dir, "erp-v3-erp_v3-20260101-090000.dump", 400)
        newest = _touch(self.dir, "erp-v3-erp_v3-20261218-190000.dump", 400)
        stale = services.report_manual_backups(self.dir, keep=1)
        self.assertEqual([item["name"] for item in stale], [older.name])
        self.assertEqual(sorted(p.name for p in self.dir.glob("*.dump")), sorted([older.name, newest.name]))

    def test_none_retention_days_reports_beyond_the_count(self):
        older = _touch(self.dir, "erp-v3-erp_v3-20260101-090000.dump", 400)
        newest = _touch(self.dir, "erp-v3-erp_v3-20261218-190000.dump", 400)
        stale = services.report_manual_backups(self.dir, keep=1, keep_days=None)
        self.assertEqual([item["name"] for item in stale], [older.name])
        self.assertTrue(older.exists())
        self.assertTrue(newest.exists())

    @override_settings(BACKUP_RETENTION_DAYS=30)
    def test_legacy_prune_name_does_not_delete_anything(self):
        old = _touch(self.dir, "erp-v3-erp_v3-20261001-090000.dump", 70)
        _touch(self.dir, "erp-v3-erp_v3-20261218-190000.dump", 0)
        result = services.prune_manual_backups(self.dir)
        self.assertEqual([item["name"] for item in result], [old.name])
        self.assertTrue(old.exists())
