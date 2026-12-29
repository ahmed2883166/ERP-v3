"""تدوير المفتاح: الإنهاء بعد تحديث .env (تدقيق ٢٨/١٢/٢٠٢٦).

المشكلة المُثبتة: بعد تدوير ناجح والمفتاح في البيئة، تُكتب حالة
`env_pending` وتُطلب من المالك خطوة تحديث .env. لكن الملف لم يكن يُغلق
بعد تنفيذ الخطوة: كل تشغيل تالٍ يعيد المفتاح نفسه ويبقى `env_pending`
أبدًا، فالتدوير الثاني للمفتاح مستحيل، و`rotation_key_pair` يظل يتقدّم
على المفتاح المضبوط، والأمر يطبع «اكتمل التدوير» والبرنامج ما زال يشفّر
بالقديم.

هذه الاختبارات تُثبت: بعد أن يحمل .env المفتاح الجديد يُغلق التدوير
(الحالة DONE وملف الحالة يُحذف)، والتدوير التالي يولّد مفتاحًا جديدًا فعلًا.
"""

import base64
import tempfile
from pathlib import Path

from django.test import TestCase, override_settings

from backup import rotation

KEY_A = base64.urlsafe_b64encode(b"a" * 32).decode()
KEY_B = base64.urlsafe_b64encode(b"b" * 32).decode()


class RotationEnvFinalizeTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "keys").mkdir(parents=True, exist_ok=True)
        (self.root / "keys" / "backup_encryption.key").write_text(KEY_A + "\n", encoding="utf-8")
        self.override = override_settings(
            BACKUP_ENCRYPTION_KEY=KEY_A,
            BACKUP_ENCRYPTION_KEY_PREVIOUS="",
            BACKUP_ENCRYPTION_KEY_FILE="",
            BACKUP_DIR=str(self.root / "backups"),
            BASE_DIR=str(self.root),
        )
        self.override.enable()
        self.addCleanup(self.override.disable)

    def _rotate(self):
        # لا نسخ على القرص في هذه الحالة: التدوير نفسه هو موضوع الاختبار.
        from unittest.mock import patch

        with patch.object(rotation, "backup_files", return_value=[]):
            return rotation.rotate(report_dir=self.root / "reports")

    def test_env_pending_until_env_holds_the_new_key(self):
        first = self._rotate()
        self.assertEqual(first["phase"], rotation.PHASE_ENV_PENDING)
        self.assertTrue(rotation.state_path().exists())
        self.assertIsNotNone(rotation.rotation_key_pair())

        new_key = first["new_key"]
        with override_settings(BACKUP_ENCRYPTION_KEY=new_key):
            second = self._rotate()

        self.assertEqual(second["phase"], rotation.PHASE_DONE)
        self.assertFalse(rotation.state_path().exists(), "ملف حالة التدوير يجب أن يُغلق بعد تحديث .env")
        self.assertIsNone(rotation.rotation_key_pair())

    def test_second_rotation_is_possible_after_env_update(self):
        first = self._rotate()
        with override_settings(BACKUP_ENCRYPTION_KEY=first["new_key"]):
            self._rotate()
            third = self._rotate()

        self.assertNotEqual(third["new_key"], first["new_key"], "تدوير تالٍ لازم يولد مفتاحًا جديدًا لا يعيد القديم")
        self.assertIn(third["phase"], (rotation.PHASE_ENV_PENDING, rotation.PHASE_DONE))

    def test_env_untouched_keeps_rotation_open(self):
        first = self._rotate()
        again = self._rotate()
        self.assertEqual(again["phase"], rotation.PHASE_ENV_PENDING)
        self.assertEqual(again["new_key"], first["new_key"])
        self.assertTrue(rotation.state_path().exists())

    def test_standard_base64_encoding_of_new_key_also_closes(self):
        # نفس المفتاح بصيغة base64 قياسية (+/ بدل -_) يجب أن يُطابق أيضًا:
        # المقارنة بالمفتاح لا بالنص، وإلا بقي التدوير مفتوحًا أبدًا.
        with override_settings(BACKUP_ENCRYPTION_KEY=KEY_A):
            first = self._rotate()
        raw = base64.urlsafe_b64decode(first["new_key"])
        with override_settings(BACKUP_ENCRYPTION_KEY=base64.b64encode(raw).decode()):
            self.assertEqual(self._rotate()["phase"], rotation.PHASE_DONE)
