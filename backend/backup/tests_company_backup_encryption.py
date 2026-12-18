"""نسخة الشركة مشفّرة على القرص — وقراءتها القديمة غير المشفرة تبقى تعمل.

بند تدقيق ١٨/١٢/٢٠٢٦: ملف ZIP لنسخة الشركة كان يُخزَّن صريحًا على السيرفر،
وفيه كل صفوف الشركة ومرفقاتها، ويُقرأ بأي أداة ضغط. صار يُشفَّر بنفس مفتاح
نسخ القاعدة، والقارئ يفكّه بشفافية.
"""

import base64
import tempfile
from pathlib import Path

from django.test import TestCase, override_settings

from backup import company_restore, crypto, services
from retail.tests import make_company

KEY = base64.urlsafe_b64encode(b"company-backup-key".ljust(32, b"_")[:32]).decode()


@override_settings(BACKUP_ENCRYPTION_KEY=KEY, BACKUP_ENCRYPTION_KEY_PREVIOUS="")
class CompanyBackupEncryptionTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.override = override_settings(BACKUP_DIR=str(Path(self.tmp.name) / "backups"))
        self.override.enable()
        self.addCleanup(self.override.disable)

    def test_stored_file_is_encrypted_and_contains_no_zip(self):
        _record, path = services.create_company_backup(self.company, actor=self.user)
        raw = path.read_bytes()
        self.assertTrue(crypto.is_encrypted_file(path), "نسخة الشركة لازم تكون مشفّرة على القرص")
        self.assertFalse(raw.startswith(b"PK"), "الملف ما يبدأش كـZIP صريح")
        self.assertNotIn(b"manifest.json", raw[:8192])

    def test_restore_reader_decrypts_transparently(self):
        _record, path = services.create_company_backup(self.company, actor=self.user)
        package = company_restore.BackupPackage(path)
        try:
            self.assertEqual(package.manifest["company"]["id"], self.company.pk)
            self.assertIn("data/core.User.jsonl", package.zip.namelist())
        finally:
            package.close()
        # مجلد الفك المؤقت اتحذف بعد الإغلاق.
        self.assertFalse(Path(package.path).exists())

    def test_legacy_plaintext_package_still_reads(self):
        _record, path = services.create_company_backup(self.company, actor=self.user)
        plain = Path(self.tmp.name) / "legacy.zip"
        _key, keys = crypto.load_keys()
        crypto.decrypt_file(path, plain, keys)
        self.assertTrue(plain.read_bytes().startswith(b"PK"))
        package = company_restore.BackupPackage(plain)
        try:
            self.assertEqual(package.manifest["company"]["id"], self.company.pk)
        finally:
            package.close()

    def test_failed_open_leaves_no_plaintext_zip_behind(self):
        """أي فشل بعد فك التشفير لا يترك ZIP شركة صريحًا في مجلد مؤقت."""
        import tempfile as tf

        _record, path = services.create_company_backup(self.company, actor=self.user)
        key, keys = crypto.load_keys()
        plain = Path(self.tmp.name) / "plain.zip"
        crypto.decrypt_file(path, plain, keys)
        broken = Path(self.tmp.name) / "broken.zip.enc"
        plain.write_bytes(b"PK\x03\x04" + b"\x00" * 64)  # zip مبتور بلا manifest
        crypto.encrypt_file(plain, broken, key)

        before = set(Path(tf.gettempdir()).glob(".erp-v3-company-restore-*"))
        with self.assertRaises(company_restore.CompanyBackupError):
            company_restore.BackupPackage(broken)
        after = set(Path(tf.gettempdir()).glob(".erp-v3-company-restore-*"))
        self.assertEqual(after - before, set(), "مجلد فك التشفير المؤقت لازم يتشال عند الفشل")

    def test_confirmation_code_is_stable_for_the_stored_file(self):
        _record, path = services.create_company_backup(self.company, actor=self.user)
        first = company_restore.confirmation_code(path, self.company.pk)
        second = company_restore.confirmation_code(path, self.company.pk)
        self.assertEqual(first, second)
        self.assertEqual(len(first), 8)
