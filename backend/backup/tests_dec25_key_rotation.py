"""تدوير مفتاح تشفير النسخ الاحتياطي (تدقيق ٢٥/١٢/٢٠٢٦ — الفجوة الثانية).

المطلوب المُثبت هنا:
  - تدوير مع نسخ قديمة: كل نسخة تُعاد تشفيرها بالمفتاح الجديد، وتُفك
    بالجديد وحده بعد ذلك، والقديم يُحفظ للقراءة.
  - انقطاع في النص: ما دُوّر يبقى سليمًا، وما لم يُدوَّر يبقى بالقديم،
    والاستعادة تعمل بالمفتاحين أثناء التدوير، وإعادة التشغيل تكمل.
  - نسخة تالفة أثناء التدوير: تفشل بأمان — الملف لا يُمسّ ولا يُحذف،
    والقديم يبقى صالحًا، والتقرير يقول أي ملف فشل.
"""

import base64
import os
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.test import TestCase, override_settings

from backup import crypto, rotation, services
from core.models import Company, Currency

KEY_A = base64.urlsafe_b64encode(b"a" * 32).decode()
KEY_B = base64.urlsafe_b64encode(b"b" * 32).decode()


class RotationTestBase(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.backups = self.root / "backups"
        self.backups.mkdir()
        self.override = override_settings(
            BACKUP_ENCRYPTION_KEY=KEY_A,
            BACKUP_ENCRYPTION_KEY_PREVIOUS="",
            BACKUP_ENCRYPTION_KEY_FILE="",
            BACKUP_DIR=str(self.backups),
            BASE_DIR=str(self.root),
        )
        self.override.enable()
        self.addCleanup(self.override.disable)
        currency = Currency.objects.get_or_create(code="EGP", defaults={"name_ar": "جنيه مصري", "symbol": "ج.م"})[0]
        self.company = Company.objects.create(name="شركة التدوير", currency=currency)

    def _backup(self, name, *, key=KEY_A, payload=None):
        plain = self.root / f"plain-{name}.bin"
        plain.write_bytes(payload or (b"PGDMP" + name.encode() * 20))
        path = self.backups / name
        raw = base64.urlsafe_b64decode(key)
        crypto.encrypt_file(plain, path, raw)
        services.write_backup_checksum(path)
        return path

    def _new_key(self):
        state = rotation.read_state()
        return state["new_key"] if state else None


class RotationSuccessTests(RotationTestBase):
    def test_rotation_reencrypts_old_backups_and_keeps_old_key_readable(self):
        first = self._backup("erp-v3-scheduled-backup-c1-20261220_010000-aaaa.dump")
        second = self._backup("erp-v3-scheduled-backup-c1-20261221_010000-bbbb.dump")
        crypto.decrypt_file(first, self.root / "a.plain")
        plain_a = (self.root / "a.plain").read_bytes()
        crypto.decrypt_file(second, self.root / "b.plain")
        plain_b = (self.root / "b.plain").read_bytes()

        report = rotation.rotate()

        self.assertEqual(report["failed"], 0, report)
        self.assertEqual(report["rotated"], 2)
        new_key_text = report["new_key"]
        new_key = base64.urlsafe_b64decode(new_key_text)
        # كل ملف صار بالجديد: يُفك بالمفتاح الجديد وحده.
        for path, expected in ((first, plain_a), (second, plain_b)):
            self.assertEqual(crypto.file_key_id(path), crypto.key_id(new_key))
            out = self.root / f"check-{path.name}"
            crypto.decrypt_file(path, out, keys=[new_key])
            self.assertEqual(out.read_bytes(), expected)
            # البصمة الجديدة تطابق الملف الجديد (لا بصمة قديمة عالقة).
            self.assertEqual(services.read_backup_checksum(path), services._sha256_file(path))
        # القديم محفوظ للقراءة، والجديد هو الحالي.
        self.assertIn(KEY_A, crypto.previous_key_file().read_text(encoding="utf-8"))
        current, accepted = crypto.load_keys()
        self.assertEqual(current, new_key)
        self.assertIn(base64.urlsafe_b64decode(KEY_A), accepted)

    def test_rotation_with_key_file_finalizes_and_clears_state(self):
        """بلا مفتاح في البيئة: المفتاح الجديد يُكتب في ملف المفاتيح وتنتهي الحالة."""
        key_path = self.root / "keys" / "backup_encryption.key"
        key_path.parent.mkdir(parents=True, exist_ok=True)
        key_path.write_text(KEY_A + "\n", encoding="utf-8")
        path = self._backup("erp-v3-scheduled-backup-c1-20261222_010000-cccc.dump")
        with override_settings(BACKUP_ENCRYPTION_KEY="", BACKUP_ENCRYPTION_KEY_FILE=str(key_path)):
            report = rotation.rotate()
            self.assertEqual(report["failed"], 0, report)
            self.assertTrue(report["finalized"])
            self.assertFalse(rotation.state_path().exists())
            new_text = key_path.read_text(encoding="utf-8").strip()
            self.assertNotEqual(new_text, KEY_A)
            self.assertEqual(crypto.file_key_id(path), crypto.key_id(base64.urlsafe_b64decode(new_text)))
            # القديم ما زال مقبولًا للفك (نسخ لم تُدوَّر، مثل نسخة وجهة قديمة).
            _current, accepted = crypto.load_keys()
            self.assertIn(base64.urlsafe_b64decode(KEY_A), accepted)


class RotationInterruptionTests(RotationTestBase):
    def test_interrupted_rotation_keeps_both_keys_and_resumes(self):
        first = self._backup("erp-v3-scheduled-backup-c1-20261220_020000-dddd.dump")
        second = self._backup("erp-v3-scheduled-backup-c1-20261221_020000-eeee.dump")
        real = rotation.reencrypt_file
        calls = {"count": 0}

        def flaky(path, *, old_keys, new_key):
            calls["count"] += 1
            if calls["count"] == 2:
                # انقطاع في منتصف العملية: الملف الثاني لم يُمسّ.
                return {
                    "file": Path(path).name,
                    "path": str(path),
                    "status": "failed",
                    "error": "انقطع التيار أثناء إعادة التشفير",
                    "seconds": 0,
                }
            return real(path, old_keys=old_keys, new_key=new_key)

        with patch.object(rotation, "reencrypt_file", side_effect=flaky):
            report = rotation.rotate()
        self.assertEqual(report["failed"], 1)
        self.assertEqual(report["rotated"], 1)
        self.assertTrue(rotation.state_path().exists())
        # الأولى صارت بالجديد، والثانية باقية بالقديم — والاثنتان تُفكان الآن.
        new_key = base64.urlsafe_b64decode(report["new_key"])
        self.assertEqual(crypto.file_key_id(first), crypto.key_id(new_key))
        self.assertEqual(crypto.file_key_id(second), crypto.key_id(base64.urlsafe_b64decode(KEY_A)))
        for path in (first, second):
            self.assertGreater(len(crypto.decrypt_file(path, self.root / f"x-{path.name}").read_bytes()), 0)
        # إعادة التشغيل تكمل من حيث توقفت.
        second_report = rotation.rotate()
        self.assertEqual(second_report["failed"], 0, second_report)
        self.assertEqual(crypto.file_key_id(second), crypto.key_id(new_key))
        self.assertEqual(second_report["new_key"], report["new_key"])

    def test_corrupted_backup_fails_safely_without_losing_the_file(self):
        good = self._backup("erp-v3-scheduled-backup-c1-20261223_030000-ffff.dump")
        broken = self._backup("erp-v3-scheduled-backup-c1-20261224_030000-gggg.dump")
        raw = bytearray(broken.read_bytes())
        raw[-5] ^= 0xFF  # بايت معدَّل داخل آخر قطعة
        broken.write_bytes(bytes(raw))
        before = broken.read_bytes()
        report = rotation.rotate()
        self.assertEqual(report["failed"], 1)
        self.assertEqual(report["rotated"], 1)
        failed = [item for item in report["files"] if item["status"] == "failed"]
        self.assertEqual(len(failed), 1)
        self.assertIn(broken.name, failed[0]["file"])
        # الملف التالف لم يُمسّ ولم يُحذف، والقديم ما زال مقبولًا.
        self.assertEqual(broken.read_bytes(), before)
        self.assertTrue(broken.is_file())
        _current, accepted = crypto.load_keys()
        self.assertIn(base64.urlsafe_b64decode(KEY_A), accepted)
        self.assertEqual(crypto.file_key_id(good), crypto.key_id(base64.urlsafe_b64decode(report["new_key"])))
        # لا إنهاء مع فشل: المفتاح القديم يبقى في الاستخدام ولا يُمسح.
        self.assertFalse(report["finalized"])

    def test_rotation_command_reports_status_and_failure(self):
        from django.core.management import call_command
        from django.core.management.base import CommandError

        self._backup("erp-v3-scheduled-backup-c1-20261225_040000-hhhh.dump")
        call_command("rotate_backup_key", "--status", stdout=open(os.devnull, "w"))
        call_command("rotate_backup_key", stdout=open(os.devnull, "w"))
        broken = self._backup("erp-v3-scheduled-backup-c1-20261226_040000-iiii.dump")
        raw = bytearray(broken.read_bytes())
        raw[-3] ^= 0xFF
        broken.write_bytes(bytes(raw))
        with self.assertRaises(CommandError):
            call_command("rotate_backup_key", stdout=open(os.devnull, "w"), stderr=open(os.devnull, "w"))
