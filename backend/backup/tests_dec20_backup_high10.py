"""بند ١٢٩ (ثغرة): مفتاح تشفير النسخ كان داخل مجلد النسخ نفسه.

`crypto.key_file_path()` كان بيرجّع `BASE_DIR/backups/backup_encryption.key`،
و`services.backup_dir()` بيرجّع نفس المجلد. يعني أي شخص ياخد مجلد النسخ —
أو نسخة منه على فلاشة أو مشترك شبكة — بياخد النسخ المشفّرة **ومفتاحها**
مع بعض، والتشفير كله بلا معنى بلا أي خطأ ظاهر.

الإصلاح: المفتاح في `BASE_DIR/keys/`، والمفتاح القديم يُنقل مرة واحدة
(نفس النص، ففك النسخ القديمة يفضل شغال)، وأي مسار مفتاح جوّه مجلد النسخ
يُرفض برسالة صريحة.
"""

import base64
import os
import tempfile
from pathlib import Path
from unittest import mock

from django.test import SimpleTestCase, override_settings

from backup import crypto


def _key_text():
    return base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")


class KeyLocationTests(SimpleTestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)
        (self.base / "backups").mkdir()

    def test_default_key_is_outside_the_backup_dir(self):
        with override_settings(BASE_DIR=self.base, BACKUP_ENCRYPTION_KEY_FILE="", BACKUP_DIR=""):
            path = crypto.key_file_path()
        self.assertNotIn(self.base / "backups", path.parents, "المفتاح جوّه مجلد النسخ")
        self.assertEqual(path.parent, self.base / "keys")

    def test_explicit_key_inside_the_backup_dir_is_refused(self):
        inside = self.base / "backups" / "my.key"
        with override_settings(BASE_DIR=self.base, BACKUP_DIR=""):
            with self.assertRaises(crypto.BackupCryptoError) as caught:
                crypto.assert_key_outside_backups(inside)
        self.assertIn("داخل مجلد النسخ", str(caught.exception))

    def test_configured_backup_dir_is_checked_too(self):
        other = self.base / "elsewhere"
        other.mkdir()
        with override_settings(BASE_DIR=self.base, BACKUP_DIR=str(other)):
            with self.assertRaises(crypto.BackupCryptoError):
                crypto.assert_key_outside_backups(other / "backup_encryption.key")

    def test_legacy_key_is_moved_out_and_kept(self):
        legacy = self.base / "backups" / "backup_encryption.key"
        text = _key_text()
        legacy.write_text(text + "\n", encoding="utf-8")
        with override_settings(BASE_DIR=self.base, BACKUP_ENCRYPTION_KEY_FILE="", BACKUP_DIR=""):
            with mock.patch.object(crypto, "record_key_file_in_env") as recorded:
                moved = crypto.migrate_legacy_key_file()
            self.assertEqual(moved, self.base / "keys" / "backup_encryption.key")
            self.assertFalse(legacy.exists(), "المفتاح القديم لسه جوّه مجلد النسخ")
            self.assertEqual(
                moved.read_text(encoding="utf-8").strip(), text, "نص المفتاح تغيّر — النسخ القديمة هتبقى غير قابلة للفك"
            )
            recorded.assert_called_once()

    def test_legacy_configured_path_is_relocated_on_load(self):
        """التثبيتات القائمة تحمل المسار القديم صريحًا في .env."""
        legacy = self.base / "backups" / "backup_encryption.key"
        text = _key_text()
        legacy.write_text(text + "\n", encoding="utf-8")
        with override_settings(
            BASE_DIR=self.base,
            BACKUP_ENCRYPTION_KEY="",
            BACKUP_ENCRYPTION_KEY_FILE=str(legacy),
            BACKUP_DIR="",
            BACKUP_ENCRYPTION_KEY_PREVIOUS="",
        ):
            with mock.patch.object(crypto, "record_key_file_in_env"):
                current, _keys = crypto.load_keys()
        self.assertTrue(current)
        self.assertFalse(legacy.exists(), "المفتاح المضبوط داخل مجلد النسخ لم يُنقل")

    def test_custom_key_inside_backups_is_refused_on_load(self):
        custom = self.base / "backups" / "custom.key"
        custom.write_text(_key_text() + "\n", encoding="utf-8")
        with override_settings(
            BASE_DIR=self.base,
            BACKUP_ENCRYPTION_KEY="",
            BACKUP_ENCRYPTION_KEY_FILE=str(custom),
            BACKUP_DIR="",
        ):
            with self.assertRaises(crypto.BackupCryptoError) as caught:
                crypto.load_keys()
        self.assertIn("داخل مجلد النسخ", str(caught.exception))

    def test_new_key_is_created_outside_and_with_private_mode(self):
        with override_settings(
            BASE_DIR=self.base, BACKUP_ENCRYPTION_KEY="", BACKUP_ENCRYPTION_KEY_FILE="", BACKUP_DIR=""
        ):
            with mock.patch.object(crypto, "record_key_file_in_env"):
                text, created = crypto.ensure_backup_key()
            self.assertTrue(created)
            path = self.base / "keys" / "backup_encryption.key"
            self.assertTrue(path.is_file())
            self.assertEqual(path.read_text(encoding="utf-8").strip(), text)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_ensure_backup_key_also_upgrades_a_legacy_configured_install(self):
        """نفس التثبيت القائم، لكن أول لمسة للمفتاح من ensure_backup_key."""
        legacy = self.base / "backups" / "backup_encryption.key"
        text = _key_text()
        legacy.write_text(text + "\n", encoding="utf-8")
        with override_settings(
            BASE_DIR=self.base,
            BACKUP_ENCRYPTION_KEY="",
            BACKUP_ENCRYPTION_KEY_FILE=str(legacy),
            BACKUP_DIR="",
        ):
            with mock.patch.object(crypto, "record_key_file_in_env"):
                prepared, created = crypto.ensure_backup_key()
        self.assertFalse(created, "مفتاح موجود اتعمل بدله")
        self.assertEqual(prepared.strip(), text, "نص المفتاح تغيّر — النسخ القديمة هتبقى غير قابلة للفك")
        self.assertFalse(legacy.exists(), "المفتاح لسه جوّه مجلد النسخ بعد ensure_backup_key")

    def test_conflicting_legacy_and_new_keys_warn_loudly(self):
        """مفتاحان بنصّين مختلفين: النسخ القديمة مش هتتفك — لازم تحذير."""
        legacy = self.base / "backups" / "backup_encryption.key"
        legacy.write_text(_key_text() + "\n", encoding="utf-8")
        new = self.base / "keys" / "backup_encryption.key"
        new.parent.mkdir(parents=True)
        new.write_text(_key_text() + "\n", encoding="utf-8")
        with override_settings(BASE_DIR=self.base, BACKUP_ENCRYPTION_KEY_FILE="", BACKUP_DIR=""):
            with self.assertLogs("backup.crypto", level="WARNING") as logs:
                moved = crypto.migrate_legacy_key_file()
        self.assertIsNone(moved)
        self.assertTrue(any("مفتاحا نسخ مختلفان" in line for line in logs.output), logs.output)
        # بند ٤١: القديم لا يبقى داخل مجلد النسخ ولا يُمسح — يُنقل
        # لمجلد المفاتيح باسم legacy مميّز ببصمته.
        self.assertFalse(legacy.exists(), "المفتاح القديم لسه جوّه مجلد النسخ")
        preserved = list((self.base / "keys").glob("backup_encryption.legacy-*.key"))
        self.assertEqual(len(preserved), 1)
