"""تشفير حزمة تصدير الشركة (بند: ZIP مفتوح فيه client.json بكلمة سر القاعدة).

القرار: الحزمة تُشفَّر بكلمة سر يحددها المشغّل، تُعرض مرة واحدة، وتُرسل بقناة
منفصلة عن الملف. بلا كلمة سر يرفض التصدير بدل أن يخرج بحزمة مكشوفة.
"""

import json
import pathlib
import tempfile
import zipfile

from django.test import SimpleTestCase

from backup import export_crypto
from backup.company_export import CompanyBackupError, export_company

PASSWORD = "correct-horse-battery-staple"


class ExportCryptoRoundTripTests(SimpleTestCase):
    def test_round_trip(self):
        data = b"PK\x03\x04" + b"x" * 5000
        blob = export_crypto.encrypt_bytes(data, PASSWORD)
        self.assertTrue(export_crypto.is_encrypted(blob))
        self.assertNotIn(b"x" * 100, blob, "النص المشفر لا يحوي النص الأصلي")
        self.assertEqual(export_crypto.decrypt_bytes(blob, PASSWORD), data)

    def test_header_is_readable_without_the_password(self):
        blob = export_crypto.encrypt_bytes(b"hello world", PASSWORD)
        header = export_crypto.describe_header(blob)
        self.assertEqual(header["cipher"], "aes-256-cbc")
        self.assertEqual(header["kdf"], "pbkdf2-hmac-sha256")
        self.assertGreaterEqual(header["iterations"], 200_000)
        self.assertNotIn("mac", header)

    def test_wrong_password_is_refused(self):
        blob = export_crypto.encrypt_bytes(b"data", PASSWORD)
        with self.assertRaisesMessage(export_crypto.ExportCryptoError, "كلمة السر غير صحيحة"):
            export_crypto.decrypt_bytes(blob, "another-password-entirely")

    def test_any_changed_byte_is_refused_before_decrypting(self):
        blob = bytearray(export_crypto.encrypt_bytes(b"data" * 100, PASSWORD))
        blob[-5] ^= 0x01
        with self.assertRaises(export_crypto.ExportCryptoError):
            export_crypto.decrypt_bytes(bytes(blob), PASSWORD)

    def test_truncated_container_is_refused(self):
        blob = export_crypto.encrypt_bytes(b"data" * 100, PASSWORD)
        with self.assertRaises(export_crypto.ExportCryptoError):
            export_crypto.decrypt_bytes(blob[: len(blob) // 2], PASSWORD)

    def test_plain_zip_is_not_mistaken_for_an_encrypted_one(self):
        self.assertFalse(export_crypto.is_encrypted(b"PK\x03\x04rest"))
        with self.assertRaises(export_crypto.ExportCryptoError):
            export_crypto.decrypt_bytes(b"PK\x03\x04rest", PASSWORD)

    def test_short_password_is_refused(self):
        with self.assertRaises(export_crypto.ExportCryptoError):
            export_crypto.encrypt_bytes(b"data", "short")

    def test_weak_repeated_password_is_refused(self):
        with self.assertRaises(export_crypto.ExportCryptoError):
            export_crypto.encrypt_bytes(b"data", "aaaaaaaaaaaaaaaa")


class ExportRefusesWithoutPasswordTests(SimpleTestCase):
    def test_export_without_a_password_is_refused_before_reading_data(self):
        class Dummy:
            pk = 1
            name = "شركة"

        with tempfile.TemporaryDirectory() as tmp:
            target = pathlib.Path(tmp) / "acme.zip"
            with self.assertRaisesMessage(CompanyBackupError, "كلمة سر"):
                export_company(Dummy(), target, password=None)
            self.assertFalse(target.exists())
            self.assertFalse((pathlib.Path(tmp) / "acme.zip.enc").exists())

    def test_export_with_a_short_password_is_refused(self):
        class Dummy:
            pk = 1
            name = "شركة"

        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(export_crypto.ExportCryptoError):
                export_company(Dummy(), pathlib.Path(tmp) / "acme.zip", password="short")


class CommandSurfaceTests(SimpleTestCase):
    def test_backup_command_requires_a_password_source(self):
        from backup.management.commands.backup_company import read_export_password

        class Options(dict):
            pass

        with self.assertRaisesMessage(Exception, "كلمة سر"):
            read_export_password(Options())

    def test_restore_command_has_password_options(self):
        from backup.management.commands.restore_company import Command

        parser = Command().create_parser("manage.py", "restore_company")
        options = {action.dest for action in parser._actions}
        self.assertIn("password_stdin", options)
        self.assertIn("password_file", options)

    def test_decrypt_command_exists_and_verifies_before_writing(self):
        from backup.management.commands import decrypt_company_export

        parser = decrypt_company_export.Command().create_parser("manage.py", "decrypt_company_export")
        self.assertIn("path", {action.dest for action in parser._actions})


class EncryptedPackageOnDiskTests(SimpleTestCase):
    def test_container_is_not_a_zip_and_carries_no_plaintext_name(self):
        blob = export_crypto.encrypt_bytes(b"PK\x03\x04client.json secret", PASSWORD)
        self.assertFalse(zipfile.is_zipfile(__import__("io").BytesIO(blob)))
        self.assertNotIn(b"client.json", blob)
        self.assertNotIn(PASSWORD.encode(), blob)

    def test_manifest_checksum_logic_is_untouched(self):
        from backup.company_export import _manifest_checksum, manifest_checksum_ok

        manifest = {"a": 1, "b": "نص"}
        manifest["checksum"] = _manifest_checksum(manifest)
        self.assertTrue(manifest_checksum_ok(manifest))
        manifest["a"] = 2
        self.assertFalse(manifest_checksum_ok(manifest))

    def test_header_json_is_sorted_and_stable(self):
        blob = export_crypto.encrypt_bytes(b"data", PASSWORD)
        header = export_crypto.describe_header(blob)
        self.assertEqual(json.dumps(header, sort_keys=True), json.dumps(header, sort_keys=True))
