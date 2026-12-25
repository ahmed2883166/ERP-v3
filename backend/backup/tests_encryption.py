"""تشفير النسخ الاحتياطية: تشفير/فك، رفض الملف المعدَّل، رفض المفتاح الخطأ،
توافق النسخ القديمة غير المشفرة، وعدم وصول نص صريح لأي وجهة."""

import base64
import os
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase, TransactionTestCase, override_settings

from backup import crypto, services
from backup.services import BackupError
from backup.tests import SCRATCH_DB, _drop_scratch, _scratch_conn
from retail.models import Product
from retail.tests import make_company


def _key(seed):
    return base64.urlsafe_b64encode(seed.ljust(32, b"_")[:32]).decode()


KEY_A = _key(b"key-a")
KEY_B = _key(b"key-b")


class CryptoFormatTests(SimpleTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.src = self.dir / "plain.bin"
        self.enc = self.dir / "file.enc"
        self.out = self.dir / "out.bin"
        # قطع صغيرة (64 بايت) لتجربة عدة قطع بلا ملفات ضخمة.
        patcher = patch.object(crypto, "CHUNK_SIZE", 64)
        patcher.start()
        self.addCleanup(patcher.stop)
        o = override_settings(BACKUP_ENCRYPTION_KEY=KEY_A, BACKUP_ENCRYPTION_KEY_PREVIOUS="")
        o.enable()
        self.addCleanup(o.disable)

    def _enc(self, data):
        self.src.write_bytes(data)
        crypto.encrypt_file(self.src, self.enc)

    def test_roundtrip_sizes(self):
        # فارغ، أقل من قطعة، قطعة كاملة بالضبط، مضاعف قطعة، عدة قطع.
        for size in (0, 1, 63, 64, 65, 128, 1000):
            data = os.urandom(size)
            self._enc(data)
            crypto.verify_encrypted_file(self.enc)
            crypto.decrypt_file(self.enc, self.out)
            self.assertEqual(self.out.read_bytes(), data, size)

    def test_ciphertext_hides_content_and_is_randomized(self):
        data = b"SECRET-PAYROLL-ROW " * 20
        self._enc(data)
        first = self.enc.read_bytes()
        self.assertTrue(first.startswith(crypto.MAGIC))
        self.assertNotIn(b"SECRET-PAYROLL-ROW", first)
        crypto.encrypt_file(self.src, self.enc)
        self.assertNotEqual(first, self.enc.read_bytes())  # ملح عشوائي

    def test_file_mode_is_private_and_no_partial_left(self):
        self._enc(b"x" * 100)
        self.assertEqual(self.enc.stat().st_mode & 0o777, 0o600)
        self.assertEqual([p.name for p in self.dir.iterdir() if p.name.endswith(".part")], [])

    def test_any_flipped_byte_is_rejected(self):
        self._enc(os.urandom(300))
        raw = self.enc.read_bytes()
        # بايت في الرأس، في بصمة المفتاح، في أول قطعة، في الوسط، في آخر بايت.
        for pos in (3, 12, 30, crypto._HEADER_LEN + 5, crypto._PREAMBLE_LEN + 7, len(raw) // 2, len(raw) - 1):
            bad = bytearray(raw)
            bad[pos] ^= 0x01
            self.enc.write_bytes(bytes(bad))
            with self.assertRaises(crypto.BackupCryptoError, msg=f"pos={pos}"):
                crypto.decrypt_file(self.enc, self.out)
            self.assertFalse(self.out.exists(), "لا يبقى نص صريح جزئي بعد الرفض")

    def test_truncation_append_and_reorder_rejected(self):
        self._enc(os.urandom(64 * 4 + 10))
        raw = self.enc.read_bytes()
        frame = 64 + crypto.TAG_SIZE
        body = raw[crypto._PREAMBLE_LEN :]
        pre = raw[: crypto._PREAMBLE_LEN]
        cases = {
            "drop-last-chunk": pre + body[: -(10 + crypto.TAG_SIZE)],
            "drop-tail-bytes": raw[:-5],
            "append-bytes": raw + b"\x00",
            "append-frame": raw + os.urandom(frame),
            "swap-chunks": pre + body[frame : 2 * frame] + body[:frame] + body[2 * frame :],
            "only-header": pre,
            "empty": b"",
        }
        for name, data in cases.items():
            self.enc.write_bytes(data)
            with self.assertRaises(crypto.BackupCryptoError, msg=name):
                crypto.verify_encrypted_file(self.enc)

    def test_wrong_key_is_distinct_from_tampering(self):
        self._enc(b"hello" * 50)
        with override_settings(BACKUP_ENCRYPTION_KEY=KEY_B):
            with self.assertRaises(crypto.WrongKeyError):
                crypto.verify_encrypted_file(self.enc)

    def test_previous_key_still_decrypts(self):
        self._enc(b"old-data" * 30)
        with override_settings(BACKUP_ENCRYPTION_KEY=KEY_B, BACKUP_ENCRYPTION_KEY_PREVIOUS=KEY_A):
            crypto.decrypt_file(self.enc, self.out)
            self.assertEqual(self.out.read_bytes(), b"old-data" * 30)
            # والنسخ الجديدة تُشفَّر بالحالي فقط.
            crypto.encrypt_file(self.src, self.enc)
            self.assertEqual(crypto.key_id(crypto.load_keys()[0]), self.enc.read_bytes()[9:17])

    def test_missing_or_bad_key_refused(self):
        for value in ("", "not-base64!!", base64.urlsafe_b64encode(b"short").decode()):
            with override_settings(BACKUP_ENCRYPTION_KEY=value, BACKUP_ENCRYPTION_KEY_FILE=""):
                with self.assertRaises(crypto.BackupCryptoError):
                    crypto.load_keys()

    def test_key_must_be_independent_of_app_keys(self):
        with override_settings(BACKUP_ENCRYPTION_KEY=KEY_A, FIELD_ENCRYPTION_KEY=KEY_A):
            with self.assertRaises(crypto.BackupCryptoError):
                crypto.load_keys()
        with override_settings(BACKUP_ENCRYPTION_KEY=KEY_A, SECRET_KEY=KEY_A):
            with self.assertRaises(crypto.BackupCryptoError):
                crypto.load_keys()

    def test_key_from_file(self):
        keyfile = self.dir / "backup.key"
        keyfile.write_text(KEY_B + "\n")
        with override_settings(BACKUP_ENCRYPTION_KEY="", BACKUP_ENCRYPTION_KEY_FILE=str(keyfile)):
            self.assertEqual(crypto.load_keys()[0], base64.urlsafe_b64decode(KEY_B))


@override_settings(BACKUP_ENCRYPTION_KEY=KEY_A, BACKUP_ENCRYPTION_KEY_PREVIOUS="")
class EncryptedBackupRealDumpTests(TransactionTestCase):
    """pg_dump حقيقي → تشفير → فك → استعادة في قاعدة مؤقتة."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        Product.objects.create(company=self.company, name="صنف أ", sku="A1")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.enc = self.dir / "erp-v3-backup-20261209_000000_000000-abcdef01.dump"

    def tearDown(self):
        _drop_scratch()

    def _assert_restores(self, path):
        services.restore_to_database(path, SCRATCH_DB)
        with _scratch_conn(SCRATCH_DB) as conn:
            self.assertEqual(conn.execute("SELECT name FROM core_company").fetchone()[0], self.company.name)
            self.assertEqual(conn.execute("SELECT count(*) FROM retail_product").fetchone()[0], 1)

    def test_encrypt_then_restore_and_no_plaintext_left(self):
        services.write_encrypted_backup(self.enc)
        raw = self.enc.read_bytes()
        self.assertTrue(raw.startswith(crypto.MAGIC))
        self.assertFalse(raw.startswith(b"PGDMP"))
        # الملف الخام لا يفهمه pg_restore (ليس نسخة قابلة للقراءة بلا المفتاح).
        import subprocess

        r = subprocess.run([services._pg_tool("pg_restore"), "-l", str(self.enc)], capture_output=True)
        self.assertNotEqual(r.returncode, 0)
        # لا مجلد نص صريح مؤقت متبقٍّ بجوار الملف — فقط النسخة وبصمتها المسجّلة.
        self.assertEqual(
            sorted(p.name for p in self.dir.iterdir()),
            sorted([self.enc.name, services.backup_checksum_path(self.enc).name]),
        )
        ok, reason = services.validate_backup(self.enc)
        self.assertTrue(ok, reason)
        self._assert_restores(self.enc)

    def test_tampered_file_rejected_before_any_restore(self):
        services.write_encrypted_backup(self.enc)
        bad = bytearray(self.enc.read_bytes())
        bad[len(bad) // 2] ^= 0xFF
        self.enc.write_bytes(bytes(bad))
        ok, reason = services.validate_backup(self.enc)
        self.assertFalse(ok)
        self.assertIn("معدَّل", reason)
        with self.assertRaises(BackupError):
            services.restore_to_database(self.enc, SCRATCH_DB)
        with self.assertRaises(BackupError):
            services.perform_restore(self.enc, actor=self.user)
        # لم تُنشأ قاعدة مؤقتة.
        with services._maintenance_conn() as conn:
            n = conn.execute("SELECT count(*) FROM pg_database WHERE datname = %s", (SCRATCH_DB,)).fetchone()[0]
        self.assertEqual(n, 0)

    def test_truncated_file_rejected(self):
        services.write_encrypted_backup(self.enc)
        raw = self.enc.read_bytes()
        self.enc.write_bytes(raw[: len(raw) - 1000])
        ok, _ = services.validate_backup(self.enc)
        self.assertFalse(ok)

    def test_wrong_key_rejected(self):
        services.write_encrypted_backup(self.enc)
        with override_settings(BACKUP_ENCRYPTION_KEY=KEY_B):
            ok, reason = services.validate_backup(self.enc)
            self.assertFalse(ok)
            self.assertIn("لا يطابق", reason)
            with self.assertRaises(BackupError):
                services.restore_to_database(self.enc, SCRATCH_DB)
        # والمفتاح الصحيح ما زال يعمل.
        self._assert_restores(self.enc)

    def test_no_key_means_no_backup_file(self):
        with override_settings(BACKUP_ENCRYPTION_KEY="", BACKUP_ENCRYPTION_KEY_FILE=""):
            with self.assertRaises(BackupError) as cm:
                services.write_encrypted_backup(self.enc)
        self.assertIn("BACKUP_ENCRYPTION_KEY", str(cm.exception))
        self.assertEqual(list(self.dir.iterdir()), [])

    def test_failed_dump_leaves_nothing(self):
        with patch("backup.services.run_pg_dump", side_effect=BackupError("boom")):
            with self.assertRaises(BackupError):
                services.write_encrypted_backup(self.enc)
        self.assertEqual(list(self.dir.iterdir()), [])

    def test_legacy_unencrypted_dump_refused_by_default(self):
        # السياسة الافتراضية صارت الرفض (قرار 2026-12-14): لا استعادة لملف
        # بلا تشفير إلا بعلم صريح يضبطه مالك السيرفر.
        legacy = self.dir / "legacy.dump"
        services.run_pg_dump(legacy)
        self.assertTrue(legacy.read_bytes().startswith(b"PGDMP"))
        with self.assertRaises(BackupError) as cm:
            services.restore_to_database(legacy, SCRATCH_DB)
        self.assertIn("غير مشفرة", str(cm.exception))

    @override_settings(BACKUP_ALLOW_UNENCRYPTED_RESTORE=True)
    def test_legacy_unencrypted_dump_restores_with_the_explicit_flag(self):
        legacy = self.dir / "legacy.dump"
        services.run_pg_dump(legacy)
        self._assert_restores(legacy)

    def test_legacy_unencrypted_dump_refused_when_policy_off(self):
        legacy = self.dir / "legacy.dump"
        services.run_pg_dump(legacy)
        with override_settings(BACKUP_ALLOW_UNENCRYPTED_RESTORE=False):
            ok, reason = services.validate_backup(legacy)
            # التحقق من الملف نفسه لا يتغير؛ الرفض عند الاستعادة.
            with self.assertRaises(BackupError) as cm:
                services.restore_to_database(legacy, SCRATCH_DB)
            self.assertIn("غير مشفرة", str(cm.exception))
            # ولا تُرفض النسخ المشفرة بسبب هذا الخيار.
            services.write_encrypted_backup(self.enc)
            self._assert_restores(self.enc)

    def test_garbage_still_rejected_as_before(self):
        junk = self.dir / "junk.dump"
        junk.write_bytes(b"not a backup")
        ok, reason = services.validate_backup(junk)
        self.assertFalse(ok)
        self.assertIn("pg_dump", reason)


@override_settings(BACKUP_ENCRYPTION_KEY=KEY_A, BACKUP_ENCRYPTION_KEY_PREVIOUS="")
class SecondaryDestinationEncryptedTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.primary = Path(self.tmp.name) / "primary"
        self.secondary = Path(self.tmp.name) / "secondary"
        self.primary.mkdir()
        self.secondary.mkdir()
        o = override_settings(BACKUP_DIR=str(self.primary), BACKUP_SECONDARY_ROOT=str(self.tmp.name))
        o.enable()
        self.addCleanup(o.disable)
        from backup.models import BackupSettings

        BackupSettings.objects.update_or_create(company=self.company, defaults={"secondary_dir": str(self.secondary)})

    def test_secondary_gets_the_encrypted_file_only(self):
        def fake_dump(path):
            Path(path).write_bytes(b"PGDMP-SECRET-PAYROLL")

        with patch("backup.services.run_pg_dump", side_effect=fake_dump):
            data = services.create_auto_backup(self.company)
        name = data["filename"]
        primary = (self.primary / name).read_bytes()
        secondary = (self.secondary / name).read_bytes()
        self.assertTrue(data["secondary"]["ok"])
        self.assertEqual(primary, secondary)
        for blob in (primary, secondary):
            self.assertTrue(blob.startswith(crypto.MAGIC))
            self.assertNotIn(b"SECRET-PAYROLL", blob)
        # لا ملفات صريحة أو مؤقتة متبقية في أي من الوجهتين — الوجهة
        # الأساسية تحمل بصمة SHA-256 المسجّلة مع النسخة.
        checksum_name = services.backup_checksum_path(self.primary / name).name
        self.assertEqual(sorted(p.name for p in self.primary.iterdir()), sorted([name, checksum_name]))
        # **تغيير سلوك مقصود (٢٤ ديسمبر ٢٠٢٦):** البصمة (.sha256) بقت تنسخ مع
        # النسخة إلى الوجهة الثانية — بلاها الاستعادة من الوجهة الثانية تفقد
        # التحقق، وما ينفعش إثبات إن النسخة الثانية ما اتغيرتش بعد نسخها.
        # التست يفضل يرفض أي ملف تالت: مش نسخة صريحة ولا مؤقت ولا زيادة.
        self.assertEqual(sorted(p.name for p in self.secondary.iterdir()), sorted([name, checksum_name]))

    def test_secondary_refuses_plaintext_file(self):
        plain = self.primary / "erp-v3-backup-20261209_000000_000000-abcdef01.dump"
        plain.write_bytes(b"PGDMP-plain")
        result = services.copy_to_secondary(self.company, plain, prefix="erp-v3-backup-", keep=3)
        self.assertTrue(result["configured"])
        self.assertFalse(result["ok"])
        self.assertEqual(list(self.secondary.iterdir()), [])
