"""اختبارات إصلاحات تدقيق النسخ والاسترجاع — ٢٤ ديسمبر ٢٠٢٦.

تدقيق على الكود الفعلي لمسارات النسخ/الاستعادة/التشفير. كل اختبار هنا
يثبت عيبًا كان قائمًا: مفتاح الحقول داخل مجلد النسخ، بصمة النسخة لا تسافر
إلى الوجهة الثانية، حذف تلقائي لقواعد الرجوع، واسم مؤقت ثابت لمؤشر التقدم.
"""

import os
import stat
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase, override_settings

from backup import crypto, services


class RestoredPackageRootTests(SimpleTestCase):
    """مفاتيح الحزمة المستعادة تُحفظ خارج مجلد النسخ."""

    def test_root_is_outside_backup_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            with override_settings(BASE_DIR=base, BACKUP_DIR=str(base / "backups")):
                root = services.restored_package_root()
            backups = (base / "backups").resolve()
            self.assertNotEqual(root.resolve(), backups)
            self.assertNotIn(backups, root.resolve().parents)

    def test_falls_back_to_temp_when_keys_dir_is_inside_backups(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            # BACKUP_DIR يغطي البرنامج كله: مجلد keys بقى داخل مجلد النسخ.
            with override_settings(BASE_DIR=base, BACKUP_DIR=str(base)):
                root = services.restored_package_root()
            self.assertNotIn(Path(base).resolve(), root.resolve().parents)

    def test_stage_bundle_extras_writes_outside_backups(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            keys_src = base / "package" / "keys"
            license_src = base / "package" / "license"
            keys_src.mkdir(parents=True)
            license_src.mkdir(parents=True)
            (keys_src / "field_encryption.key").write_text("k" * 44, encoding="utf-8")
            (license_src / "license.json").write_text("{}", encoding="utf-8")
            bundle = SimpleNamespace(keys_dir=keys_src, license_dir=license_src)
            with override_settings(BASE_DIR=base, BACKUP_DIR=str(base / "backups")):
                result = services.stage_bundle_extras(bundle)
            self.assertTrue(result["keys_dir"])
            staged = Path(result["keys_dir"]).resolve()
            backups = (base / "backups").resolve()
            self.assertNotIn(backups, staged.parents)
            self.assertTrue((staged / "field_encryption.key").is_file())


class SecondaryChecksumTests(SimpleTestCase):
    """البصمة (.sha256) تنسخ مع النسخة إلى الوجهة الثانية."""

    def test_sidecar_is_copied_with_the_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            primary_dir = root / "primary"
            secondary_root = root / "secondary"
            primary_dir.mkdir()
            secondary_root.mkdir()
            src = primary_dir / "erp-v3-scheduled-backup-20261224_120000-deadbeef.dump"
            src.write_bytes(b"payload")
            key = bytes(range(32))
            # ملف مشفّر حقيقي: القيد على الوجهة الثانية يرفض أي ملف غير مشفّر.
            plain = primary_dir / "plain.bin"
            plain.write_bytes(b"dump-bytes")
            crypto.encrypt_file(plain, src, key=key)
            services.write_backup_checksum(src)
            fake = SimpleNamespace(
                secondary_dir=str(secondary_root),
                last_secondary_status="",
                last_secondary_error="",
                last_secondary_at=None,
                save=lambda **kwargs: None,
            )
            with (
                override_settings(BACKUP_SECONDARY_ROOT=str(secondary_root)),
                mock.patch.object(services, "get_backup_settings", return_value=fake),
                mock.patch.object(services, "pending_reset_backups", return_value=set()),
                mock.patch.object(services, "secondary_drive_warning", return_value=None),
            ):
                result = services.copy_to_secondary(None, src, prefix="erp-v3-scheduled-backup-", keep=5)
            self.assertTrue(result["ok"], result.get("error"))
            dest = Path(result["path"])
            self.assertTrue(dest.is_file())
            self.assertTrue(services.backup_checksum_path(dest).is_file())
            self.assertEqual(
                services.backup_checksum_path(dest).read_text(encoding="utf-8").splitlines()[0],
                services.read_backup_checksum(src),
            )


class PreviousDatabasesReportTests(SimpleTestCase):
    """قواعد الرجوع القديمة تُذكر ولا تُحذف."""

    def test_reports_all_but_the_newest_without_dropping(self):
        names = ["erp_prev_1", "erp_prev_2", "erp_prev_3"]
        with (
            mock.patch.object(services, "_previous_databases", return_value=names),
            mock.patch.object(services, "_drop_database_quiet") as drop,
        ):
            leftover = services.report_previous_databases("erp", protect="erp_prev_3")
        self.assertEqual(leftover, ["erp_prev_1", "erp_prev_2"])
        drop.assert_not_called()

    def test_keeps_the_protected_database(self):
        with (
            mock.patch.object(services, "_previous_databases", return_value=["a", "b"]),
            mock.patch.object(services, "_drop_database_quiet") as drop,
        ):
            leftover = services.report_previous_databases("erp", protect="b")
        self.assertEqual(leftover, [])
        drop.assert_not_called()


class ProgressFileTests(SimpleTestCase):
    """مؤشر التقدم لا يستخدم اسمًا مؤقتًا ثابتًا في مجلد مشترك."""

    def test_no_fixed_temp_file_and_private_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "progress.json"
            with mock.patch.object(services, "progress_path", return_value=target):
                services.write_backup_progress("dump", kind="full")
            self.assertTrue(target.is_file())
            self.assertFalse(target.with_suffix(".tmp").exists())
            leftovers = [p.name for p in Path(tmp).iterdir() if p.name.startswith(".erp-v3-progress-")]
            self.assertEqual(leftovers, [])
            if os.name == "posix":
                mode = stat.S_IMODE(target.stat().st_mode)
                self.assertEqual(mode, 0o600)
