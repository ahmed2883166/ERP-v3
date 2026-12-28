"""مفتاح نسخ مفقود لا يُستبدل بمفتاح جديد صامت (تدقيق ٢٨/١٢/٢٠٢٦).

`ensure_backup_key` كانت تولّد مفتاحًا جديدًا في أي مسار مفقود، ولو كان
المسار مضبوطًا صراحةً في BACKUP_ENCRYPTION_KEY_FILE — أي أن مفتاحًا ضاع
(تحديث حذف مجلد keys، أو قرص تالف) كان يُستبدل بمفتاح جديد بلا كلمة:
النسخ الجديدة تُشفَّر بالمفتاح الجديد، وكل نسخة قديمة تُرفض عند الاستعادة
برسالة «مفتاح غير مطابق» بلا سبب مفهوم. هنا يُرفض التوليد بخطأ صريح
ويحتاج force_new=True من صاحبه وهو يعلم أنه يبدأ مفاتيح جديدة.
"""

import base64
import tempfile
from pathlib import Path

from django.test import TestCase, override_settings

from backup import crypto

KEY_A = base64.urlsafe_b64encode(b"a" * 32).decode()


class MissingConfiguredKeyTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.key_file = self.root / "keys" / "backup_encryption.key"
        self.key_file.parent.mkdir(parents=True, exist_ok=True)

    def _settings(self, **extra):
        values = dict(
            BACKUP_ENCRYPTION_KEY="",
            BACKUP_ENCRYPTION_KEY_FILE=str(self.key_file),
            BACKUP_ENCRYPTION_KEY_PREVIOUS="",
            BACKUP_DIR=str(self.root / "backups"),
            BASE_DIR=str(self.root),
        )
        values.update(extra)
        return override_settings(**values)

    def test_missing_configured_key_is_refused_not_replaced(self):
        with self._settings():
            with self.assertRaises(crypto.BackupCryptoError) as ctx:
                crypto.ensure_backup_key()
        self.assertIn("BACKUP_ENCRYPTION_KEY_FILE", str(ctx.exception))
        self.assertFalse(self.key_file.exists(), "لا يُكتب مفتاح جديد مكان المفقود بلا قرار صريح")

    def test_force_new_creates_key_when_owner_accepts(self):
        with self._settings():
            text, created = crypto.ensure_backup_key(force_new=True)
        self.assertTrue(created)
        self.assertTrue(self.key_file.is_file())
        self.assertEqual(self.key_file.read_text(encoding="utf-8").strip(), text)

    def test_existing_key_is_returned_untouched(self):
        self.key_file.write_text(KEY_A + "\n", encoding="utf-8")
        with self._settings():
            text, created = crypto.ensure_backup_key()
        self.assertFalse(created)
        self.assertEqual(text, KEY_A)

    def test_env_key_still_wins(self):
        with self._settings(BACKUP_ENCRYPTION_KEY=KEY_A):
            text, created = crypto.ensure_backup_key()
        self.assertFalse(created)
        self.assertEqual(text, KEY_A)

    def test_first_install_without_configured_path_still_creates_key(self):
        # تثبيت جديد: .env بلا BACKUP_ENCRYPTION_KEY_FILE — التجهيز الأول لازم ينجح.
        with self._settings(BACKUP_ENCRYPTION_KEY_FILE=""):
            text, created = crypto.ensure_backup_key()
        self.assertTrue(created)
        self.assertTrue((self.root / "keys" / "backup_encryption.key").is_file())
        self.assertTrue(text)
