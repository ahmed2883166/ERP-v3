"""مفتاح تشفير الحقول خارج مجلد النسخ (بند ٢٥/١٢/٢٠٢٦).

الافتراضي القديم كان `BACKUP_DIR/field_encryption.key`: مجلد النسخ هو ما
يُنسخ إلى قرص آخر أو سحابة، فمفتاح فك الرقم القومي والحساب البنكي يسافر مع
النسخ المشفّرة نفسها. هذه الاختبارات تثبّت المكان الجديد، ونقل المفتاح
القديم بلا فقدان قيمته، وبقاء المسار الصريح شغّالًا.
"""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings

from core.encryption_key import _backup_dir_key_path, key_file_path, resolve_field_encryption_key

LEGACY_KEY = "L" * 44
NEW_KEY = "N" * 44


class FieldKeyLocationTests(SimpleTestCase):
    def _settings(self, tmp):
        base = Path(tmp) / "app"
        base.mkdir()
        backups = Path(tmp) / "backups"
        backups.mkdir()
        return base, backups, override_settings(BASE_DIR=base, BACKUP_DIR=str(backups), FIELD_ENCRYPTION_KEY_FILE="")

    def test_default_path_is_outside_backup_dir(self):
        with TemporaryDirectory() as tmp:
            base, backups, over = self._settings(tmp)
            with over:
                path = key_file_path()
            self.assertEqual(path, base / "keys" / "field_encryption.key")
            self.assertNotIn(backups, path.parents)

    def test_generated_key_lands_outside_backup_dir(self):
        with TemporaryDirectory() as tmp:
            base, backups, over = self._settings(tmp)
            with over:
                key, origin = resolve_field_encryption_key("")
                path = key_file_path()
                self.assertEqual(origin, "generated")
                self.assertTrue(path.is_file())
                self.assertEqual(path.read_text(encoding="utf-8").strip(), key)
                self.assertFalse((backups / "field_encryption.key").exists())

    def test_legacy_key_is_moved_out_with_same_value(self):
        with TemporaryDirectory() as tmp:
            base, backups, over = self._settings(tmp)
            legacy = backups / "field_encryption.key"
            legacy.write_text(LEGACY_KEY + "\n", encoding="utf-8")
            with over:
                key, origin = resolve_field_encryption_key("")
                path = key_file_path()
                self.assertEqual((key, origin), (LEGACY_KEY, "file"))
                self.assertTrue(path.is_file())
                self.assertEqual(path.read_text(encoding="utf-8").strip(), LEGACY_KEY)
                self.assertFalse(legacy.exists())
                self.assertEqual(_backup_dir_key_path(), legacy)

    def test_duplicate_legacy_key_is_removed(self):
        with TemporaryDirectory() as tmp:
            base, backups, over = self._settings(tmp)
            new = base / "keys" / "field_encryption.key"
            new.parent.mkdir(parents=True)
            new.write_text(NEW_KEY + "\n", encoding="utf-8")
            legacy = backups / "field_encryption.key"
            legacy.write_text(NEW_KEY + "\n", encoding="utf-8")
            with over:
                key, origin = resolve_field_encryption_key("")
            self.assertEqual((key, origin), (NEW_KEY, "file"))
            self.assertFalse(legacy.exists())
            self.assertTrue(new.is_file())

    def test_conflicting_legacy_key_is_kept_and_warned(self):
        with TemporaryDirectory() as tmp:
            base, backups, over = self._settings(tmp)
            new = base / "keys" / "field_encryption.key"
            new.parent.mkdir(parents=True)
            new.write_text(NEW_KEY + "\n", encoding="utf-8")
            legacy = backups / "field_encryption.key"
            legacy.write_text(LEGACY_KEY + "\n", encoding="utf-8")
            with over, self.assertLogs("core.encryption_key", level="WARNING"):
                key, _origin = resolve_field_encryption_key("")
            self.assertEqual(key, NEW_KEY)
            self.assertTrue(legacy.is_file(), "لا يُحذف مفتاح مختلف على عمى")

    def test_failed_move_uses_key_another_process_moved(self):
        """نقل فشل لأن عملية أخرى سبقتنا: يُستخدم مفتاحها، ولا يُولَّد مفتاح ثانٍ."""
        with TemporaryDirectory() as tmp:
            base, backups, over = self._settings(tmp)
            legacy = backups / "field_encryption.key"
            legacy.write_text(LEGACY_KEY + "\n", encoding="utf-8")
            path = base / "keys" / "field_encryption.key"

            def _lost_race(src, dst):
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_text(LEGACY_KEY + "\n", encoding="utf-8")
                raise OSError("سبقتنا عملية أخرى")

            with over, patch("core.encryption_key._move_file", side_effect=_lost_race):
                key, origin = resolve_field_encryption_key("")
            self.assertEqual((key, origin), (LEGACY_KEY, "file"))
            # المكان الجديد يحمل مفتاح العملية الأخرى كما هو — لم يُكتب فوقه
            # مفتاح مولَّد جديد.
            self.assertEqual(path.read_text(encoding="utf-8").strip(), LEGACY_KEY)
            # والقديم باقٍ: تشغيل تالٍ يحذفه كنسخة مكررة (نفس القيمة).
            self.assertTrue(legacy.is_file())

    def test_explicit_path_is_used_and_legacy_left_alone(self):
        with TemporaryDirectory() as tmp:
            base, backups, _over = self._settings(tmp)
            explicit = Path(tmp) / "vault" / "my_field.key"
            explicit.parent.mkdir()
            explicit.write_text(NEW_KEY + "\n", encoding="utf-8")
            legacy = backups / "field_encryption.key"
            legacy.write_text(LEGACY_KEY + "\n", encoding="utf-8")
            with override_settings(BASE_DIR=base, BACKUP_DIR=str(backups), FIELD_ENCRYPTION_KEY_FILE=str(explicit)):
                key, origin = resolve_field_encryption_key("")
                self.assertEqual(key_file_path(), explicit)
            self.assertEqual((key, origin), (NEW_KEY, "file"))
            self.assertTrue(legacy.is_file())

    def test_explicit_path_inside_backup_dir_warns(self):
        with TemporaryDirectory() as tmp:
            base, backups, _over = self._settings(tmp)
            inside = backups / "field_encryption.key"
            inside.write_text(NEW_KEY + "\n", encoding="utf-8")
            with (
                override_settings(BASE_DIR=base, BACKUP_DIR=str(backups), FIELD_ENCRYPTION_KEY_FILE=str(inside)),
                self.assertLogs("core.encryption_key", level="WARNING"),
            ):
                resolve_field_encryption_key("")
