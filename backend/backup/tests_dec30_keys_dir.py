"""مجلد المفاتيح خارج مجلد البرنامج (قرار ٣٠/١٢/٢٠٢٦).

المشكلة: مفتاح النسخ ومفتاح الحقول كانا في `BASE_DIR/keys`، ومجلد البرنامج
يُستبدل في كل تحديث أو إعادة فتح حزمة — فحذفه يمحو المفتاحين. هنا:

  * `keys_dir()` يعيد مكانًا ثابتًا: ERP_KEYS_DIR، ثم %ProgramData%\\Admrail\\keys
    على ويندوز، ثم ~/.local/share/admrail/keys على لينكس.
  * `migrate_install_keys_dir()` ينقل مجلد البرنامج مرة واحدة: المفتاح
    الحالي، المفاتيح السابقة، مفتاح الحقول، ملف حالة التدوير وتقاريره،
    ويحدّث مسار المفتاحين في .env.
  * لا يُستبدل مفتاح موجود أبدًا: الملف المطابق يُحذف من القديم، والمختلف
    يبقى في مكانه ويُسجَّل «تعارض» صريح.
"""

import os
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings

from backup import crypto


class KeysDirTests(SimpleTestCase):
    def test_explicit_setting_wins(self):
        target = Path(tempfile.mkdtemp()) / "keys"
        with override_settings(ERP_KEYS_DIR=str(target)):
            self.assertEqual(crypto.keys_dir(), target)

    def test_environment_variable_wins_over_setting(self):
        env_dir = Path(tempfile.mkdtemp()) / "env-keys"
        with override_settings(ERP_KEYS_DIR="/somewhere/else"), patch.dict(os.environ, {"ERP_KEYS_DIR": str(env_dir)}):
            self.assertEqual(crypto.keys_dir(), env_dir)

    def test_windows_default_is_programdata(self):
        with patch.object(os, "name", "nt"), patch.dict(os.environ, {"PROGRAMDATA": r"C:\ProgramData"}):
            self.assertEqual(crypto.default_keys_dir_text(), r"C:\ProgramData\Admrail\keys")

    def test_windows_default_without_programdata(self):
        with patch.object(os, "name", "nt"), patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PROGRAMDATA", None)
            self.assertEqual(crypto.default_keys_dir_text(), r"C:\ProgramData\Admrail\keys")

    def test_linux_default_uses_xdg_data_home(self):
        with patch.dict(os.environ, {"XDG_DATA_HOME": "/tmp/xdg-test"}):
            self.assertEqual(crypto.default_keys_dir_text(), "/tmp/xdg-test/admrail/keys")

    def test_linux_default_is_user_data_dir(self):
        with patch.dict(os.environ, {"HOME": "/home/client"}), patch.dict(os.environ, {}, clear=False):
            os.environ.pop("XDG_DATA_HOME", None)
            self.assertTrue(crypto.default_keys_dir_text().endswith("/.local/share/admrail/keys"))

    def test_key_file_path_follows_keys_dir(self):
        target = Path(tempfile.mkdtemp()) / "keys"
        with override_settings(ERP_KEYS_DIR=str(target), BACKUP_ENCRYPTION_KEY_FILE=""):
            self.assertEqual(crypto.key_file_path(), target / crypto.KEY_FILE_NAME)


class InstallKeysMigrationTests(SimpleTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name) / "install"
        self.base.mkdir()
        self.keys = Path(self.tmp.name) / "data" / "keys"
        self.old = self.base / "keys"
        self.old.mkdir()
        self.env = self.base.parent / ".env"
        self.env.write_text(
            "SECRET_KEY=x\n"
            f"BACKUP_ENCRYPTION_KEY_FILE={self.old / 'backup_encryption.key'}\n"
            f"FIELD_ENCRYPTION_KEY_FILE={self.old / 'field_encryption.key'}\n",
            encoding="utf-8",
        )
        self.override = override_settings(ERP_KEYS_DIR=str(self.keys), BASE_DIR=str(self.base))
        self.override.enable()
        self.addCleanup(self.override.disable)

    def _write_install_keys(self):
        (self.old / "backup_encryption.key").write_text("BACKUP-KEY\n", encoding="utf-8")
        (self.old / "field_encryption.key").write_text("FIELD-KEY\n", encoding="utf-8")
        (self.old / "backup_encryption.previous").write_text("OLD-KEY\n", encoding="utf-8")
        (self.old / "backup_key_rotation.json").write_text("{}", encoding="utf-8")
        (self.old / "rotation-reports").mkdir()
        (self.old / "rotation-reports" / "r1.json").write_text("{}", encoding="utf-8")

    def test_moves_every_key_artifact_and_removes_old_dir(self):
        self._write_install_keys()
        report = crypto.migrate_install_keys_dir(base=self.base, env_path=self.env)
        self.assertEqual(
            sorted(report["moved"]),
            [
                "backup_encryption.key",
                "backup_encryption.previous",
                "backup_key_rotation.json",
                "field_encryption.key",
                "rotation-reports",
            ],
        )
        self.assertFalse(self.old.exists(), "المجلد القديم داخل البرنامج لازم يختفي بعد النقل")
        self.assertEqual((self.keys / "backup_encryption.key").read_text(encoding="utf-8").strip(), "BACKUP-KEY")
        self.assertEqual((self.keys / "field_encryption.key").read_text(encoding="utf-8").strip(), "FIELD-KEY")
        self.assertTrue((self.keys / "rotation-reports" / "r1.json").is_file())
        self.assertEqual(report["conflicts"], [])

    def test_env_points_to_new_location(self):
        self._write_install_keys()
        report = crypto.migrate_install_keys_dir(base=self.base, env_path=self.env)
        text = self.env.read_text(encoding="utf-8")
        self.assertIn(str(self.keys / "backup_encryption.key"), text)
        self.assertIn(str(self.keys / "field_encryption.key"), text)
        self.assertNotIn(str(self.old), text)
        self.assertEqual(report["env"]["BACKUP_ENCRYPTION_KEY_FILE"], str(self.keys / "backup_encryption.key"))

    def test_second_run_is_a_no_op(self):
        self._write_install_keys()
        crypto.migrate_install_keys_dir(base=self.base, env_path=self.env)
        again = crypto.migrate_install_keys_dir(base=self.base, env_path=self.env)
        self.assertEqual(again["moved"], [])
        self.assertEqual(again["env"], {})

    def test_custom_env_path_is_not_rewritten(self):
        # مسار مفتاح اختاره المشغّل خارج مجلد البرنامج لا يُمسّ.
        custom = Path(self.tmp.name) / "custom" / "my.key"
        custom.parent.mkdir()
        custom.write_text("CUSTOM\n", encoding="utf-8")
        self.env.write_text(f"BACKUP_ENCRYPTION_KEY_FILE={custom}\n", encoding="utf-8")
        crypto.migrate_install_keys_dir(base=self.base, env_path=self.env)
        self.assertIn(str(custom), self.env.read_text(encoding="utf-8"))

    def test_conflict_keeps_destination_and_reports(self):
        (self.keys).mkdir(parents=True)
        (self.keys / "backup_encryption.key").write_text("NEWER\n", encoding="utf-8")
        (self.old / "backup_encryption.key").write_text("OLDER\n", encoding="utf-8")
        report = crypto.migrate_install_keys_dir(base=self.base, env_path=self.env)
        self.assertEqual((self.keys / "backup_encryption.key").read_text(encoding="utf-8").strip(), "NEWER")
        self.assertTrue((self.old / "backup_encryption.key").is_file(), "القديم المختلف لا يُحذف تلقائيًا")
        self.assertIn("backup_encryption.key", report["conflicts"])

    def test_identical_duplicate_is_removed_from_old_dir(self):
        (self.keys).mkdir(parents=True)
        (self.keys / "backup_encryption.key").write_text("SAME\n", encoding="utf-8")
        (self.old / "backup_encryption.key").write_text("SAME\n", encoding="utf-8")
        report = crypto.migrate_install_keys_dir(base=self.base, env_path=self.env)
        self.assertFalse((self.old / "backup_encryption.key").exists())
        self.assertIn("backup_encryption.key", report["duplicates"])

    def test_no_install_keys_dir_is_a_no_op(self):
        report = crypto.migrate_install_keys_dir(base=self.base, env_path=self.env)
        self.assertEqual(report["moved"], [])
        self.assertFalse(self.keys.exists(), "لا يُنشأ مجلد مفاتيح لمجرد الفحص")

    def test_field_key_resolution_uses_new_dir(self):
        from core.encryption_key import key_file_path

        with override_settings(ERP_KEYS_DIR=str(self.keys), FIELD_ENCRYPTION_KEY_FILE=""):
            self.assertEqual(key_file_path(), self.keys / "field_encryption.key")
