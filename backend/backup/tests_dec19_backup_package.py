"""حزمة النسخة الكاملة: قاعدة البيانات + المرفقات + المفاتيح + الترخيص.

بند مراجعة ١٩/١٢/٢٠٢٦ (حرج): النسخة المجدولة كانت ``pg_dump`` وحده. لا
مرفقات (MEDIA_ROOT) ولا مفاتيح ولا ترخيص — فالعميل يأخذ نسخة تبدو ناجحة
ويوم الاستعادة يجد الفواتير والمستندات مفقودة، والحقول المشفّرة غير قابلة
للفك، والترخيص غير موجود.

هنا يُثبت:
  * الحزمة الكاملة تحمل الأجزاء الأربعة، وبيانها يقول إنها كاملة.
  * الحزمة الناقصة تسمّي ما غاب بنص عربي صريح — لا مرور بصمت.
  * الاستعادة تقرأ الحزمة كاملة، تستعيد القاعدة والمرفقات، وتضع المفاتيح
    والترخيص في مكان صريح.
  * الحزمة التالفة/المقطوعة تُرفض قبل أي مسح.
  * النسخة القديمة (pg_dump مباشرة) تبقى تُقرأ وتُستعاد كما كانت.
"""

import base64
import io
import json
import shutil
import tarfile
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.test import SimpleTestCase, TransactionTestCase, override_settings

from backup import crypto, package, services
from backup.services import BackupError
from backup.tests import _drop_scratch, _scratch_conn, _scratch_db
from retail.models import Product
from retail.tests import make_company


def _key(seed):
    return base64.urlsafe_b64encode(seed.ljust(32, b"_")[:32]).decode()


KEY_A = _key(b"package-key-a")

FIELD_KEY = "field-key-for-package-tests"


def _media_tree(root):
    """شجرة مرفقات صغيرة: ملفات في الجذر وفي مجلد فرعي."""
    root = Path(root)
    (root / "invoices").mkdir(parents=True, exist_ok=True)
    (root / "invoices" / "a.pdf").write_bytes(b"%PDF-1.4 invoice")
    (root / "invoices" / "b.pdf").write_bytes(b"%PDF-1.4 invoice two")
    (root / "photo.png").write_bytes(b"\x89PNG\r\n\x1a\n data")
    return root


def _license_file(directory):
    path = Path(directory) / "license.json"
    path.write_text('{"company": "شركة الاختبار", "expires": "2027-12-31"}', encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# الحزمة نفسها (بلا قاعدة بيانات ولا Django settings)
# ---------------------------------------------------------------------------


class PackageBuildTests(SimpleTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.db = self.dir / "database.dump"
        self.db.write_bytes(b"PGDMP" + b"x" * 500)
        self.media = _media_tree(self.dir / "media")
        self.license = _license_file(self.dir)
        self.tar = self.dir / "package.tar"

    def test_full_package_has_all_four_parts_and_is_complete(self):
        manifest = package.build_package(
            self.tar,
            db_dump=self.db,
            media_root=self.media,
            license_file=self.license,
            keys={"field_encryption.key": FIELD_KEY},
            database="erp_v3",
            company_id=3,
        )
        self.assertTrue(manifest["complete"], manifest["missing"])
        self.assertEqual(manifest["missing"], [])
        for part in ("database", "media", "keys", "license"):
            self.assertTrue(manifest["parts"][part]["included"], part)
        self.assertEqual(manifest["parts"]["media"]["files"], 3)
        self.assertFalse(manifest["backup_key_included"])

        extracted = self.dir / "out"
        package.extract(self.tar, extracted)
        self.assertEqual((extracted / package.DB_MEMBER).read_bytes(), self.db.read_bytes())
        self.assertTrue((extracted / "media" / "invoices" / "a.pdf").is_file())
        self.assertTrue((extracted / "media" / "photo.png").is_file())
        self.assertEqual((extracted / "keys" / "field_encryption.key").read_text(encoding="utf-8"), FIELD_KEY)
        self.assertTrue((extracted / "license" / "license.json").is_file())
        # التحقق من البنية قبل الاستخراج: لا مشاكل.
        _manifest, problems = package.inspect(self.tar)
        self.assertEqual(problems, [])

    def test_incomplete_package_names_every_missing_part(self):
        manifest = package.build_package(
            self.tar,
            db_dump=self.db,
            media_root=self.dir / "no-such-media",
            license_file=None,
            keys={},
        )
        summary = package.summary(manifest)
        self.assertFalse(summary["complete"])
        text = "\n".join(summary["missing"])
        self.assertIn("المرفقات", text)
        self.assertIn("الترخيص", text)
        self.assertIn("المفاتيح", text)
        warning = package.warning_text(summary)
        self.assertIsNotNone(warning)
        self.assertIn("غير مكتملة", warning)
        # كل جزء ناقص يُسمّى في التحذير نفسه، لا سطر مبهم.
        for item in summary["missing"]:
            self.assertIn(item, warning)

    def test_complete_package_has_no_warning(self):
        manifest = package.build_package(
            self.tar,
            db_dump=self.db,
            media_root=self.media,
            license_file=self.license,
            keys={"field_encryption.key": FIELD_KEY},
        )
        self.assertIsNone(package.warning_text(package.summary(manifest)))

    def test_empty_media_folder_is_not_a_missing_part(self):
        """مجلد مرفقات موجود وفارغ ليس عيبًا: الشركة قد لا ترفع أي مرفق."""
        empty = self.dir / "empty-media"
        empty.mkdir()
        manifest = package.build_package(
            self.tar,
            db_dump=self.db,
            media_root=empty,
            license_file=self.license,
            keys={"field_encryption.key": FIELD_KEY},
        )
        self.assertTrue(manifest["complete"], manifest["missing"])
        self.assertEqual(manifest["parts"]["media"]["files"], 0)

    def test_truncated_package_is_refused(self):
        package.build_package(
            self.tar,
            db_dump=self.db,
            media_root=self.media,
            license_file=self.license,
            keys={"field_encryption.key": FIELD_KEY},
        )
        raw = self.tar.read_bytes()
        broken = self.dir / "broken.tar"
        broken.write_bytes(raw[: len(raw) // 3])
        with self.assertRaises(package.PackageError):
            package.extract(broken, self.dir / "out-broken")

    def test_missing_member_is_reported_before_extraction(self):
        """عضو مذكور في البيان وغير موجود = حزمة تالفة تُرفض، لا تُستخرج."""
        package.build_package(
            self.tar,
            db_dump=self.db,
            media_root=self.media,
            license_file=self.license,
            keys={"field_encryption.key": FIELD_KEY},
        )
        # إعادة بناء tar ناقص: كل الأعضاء عدا أحد المرفقات.
        cut = self.dir / "cut.tar"
        with tarfile.open(self.tar, "r:") as src, tarfile.open(cut, "w") as dst:
            for member in src:
                if member.name.endswith("photo.png"):
                    continue
                dst.addfile(member, src.extractfile(member))
        with self.assertRaises(package.PackageError) as caught:
            package.extract(cut, self.dir / "out-cut")
        self.assertIn("photo.png", str(caught.exception))


class PackageSafetyTests(SimpleTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def _tar_with(self, member_name, data=b"x", kind="file"):
        path = self.dir / "evil.tar"
        with tarfile.open(path, "w") as tar:
            manifest = {
                "format": package.FORMAT,
                "version": package.VERSION,
                "parts": {"database": {"included": True, "member": package.DB_MEMBER, "files": 1, "bytes": 1}},
                "missing": [],
                "complete": True,
            }
            raw = json.dumps(manifest).encode()
            info = tarfile.TarInfo(package.MANIFEST_NAME)
            info.size = len(raw)
            tar.addfile(info, io.BytesIO(raw))
            db = tarfile.TarInfo(package.DB_MEMBER)
            db.size = 1
            tar.addfile(db, io.BytesIO(b"x"))
            if kind == "file":
                member = tarfile.TarInfo(member_name)
                member.size = len(data)
                tar.addfile(member, io.BytesIO(data))
            elif kind == "symlink":
                member = tarfile.TarInfo(member_name)
                member.type = tarfile.SYMTYPE
                member.linkname = "/etc/passwd"
                tar.addfile(member)
        return path

    def test_member_escaping_the_extraction_dir_is_rejected(self):
        path = self._tar_with("../escape.txt")
        with self.assertRaises(package.PackageError):
            package.extract(path, self.dir / "out")
        self.assertFalse((self.dir / "escape.txt").exists())

    def test_symlink_member_is_rejected(self):
        path = self._tar_with("media/link", kind="symlink")
        with self.assertRaises(package.PackageError):
            package.extract(path, self.dir / "out")

    def test_non_package_file_is_rejected(self):
        junk = self.dir / "junk.bin"
        junk.write_bytes(b"PGDMP not a package")
        with self.assertRaises(package.PackageError):
            package.read_manifest(junk)


# ---------------------------------------------------------------------------
# النسخة الكاملة عبر services (pg_dump حقيقي)
# ---------------------------------------------------------------------------


@override_settings(
    BACKUP_ENCRYPTION_KEY=KEY_A,
    BACKUP_ENCRYPTION_KEY_PREVIOUS="",
    FIELD_ENCRYPTION_KEY=FIELD_KEY,
    FIELD_ENCRYPTION_KEY_SOURCE="env",
)
class EncryptedPackageTests(TransactionTestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        Product.objects.create(company=self.company, name="صنف أ", sku="A1")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.media = _media_tree(self.dir / "media")
        self.license = _license_file(self.dir)
        self.backups = self.dir / "backups"
        self.backups.mkdir()
        o = override_settings(
            MEDIA_ROOT=str(self.media),
            LICENSE_FILE=str(self.license),
            BACKUP_DIR=str(self.backups),
        )
        o.enable()
        self.addCleanup(o.disable)
        self.path = self.backups / "erp-v3-auto-backup-c1-20261219_000000_000000-abcdef01.dump"
        self.addCleanup(_drop_scratch)

    def test_backup_is_one_encrypted_file_holding_the_whole_package(self):
        services.write_encrypted_backup(self.path)
        raw = self.path.read_bytes()
        self.assertTrue(raw.startswith(crypto.MAGIC))
        self.assertNotIn(b"%PDF-1.4", raw)  # المرفقات مشفرة لا مكشوفة
        self.assertNotIn(FIELD_KEY.encode(), raw)

        with services.plain_backup(self.path) as payload:
            bundle = payload.bundle
            self.assertIsNotNone(bundle, "النسخة الجديدة يجب أن تكون حزمة لا pg_dump خامًا")
            self.assertEqual(bundle.missing, [])
            self.assertTrue(bundle.summary()["complete"])
            self.assertTrue((bundle.directory / package.DB_MEMBER).read_bytes().startswith(b"PGDMP"))
            self.assertTrue((bundle.media_dir / "invoices" / "a.pdf").is_file())
            self.assertEqual(
                (bundle.keys_dir / "field_encryption.key").read_text(encoding="utf-8").strip(),
                FIELD_KEY,
            )
            self.assertTrue(any(bundle.license_dir.iterdir()))

        # ملخص الحزمة مسجّل بجوار النسخة: الشاشة تعرف اكتمالها بلا فك تشفير.
        info = services.read_backup_package_info(self.path)
        self.assertIsNotNone(info)
        self.assertTrue(info["complete"])
        self.assertEqual(info["parts"]["media"]["files"], 3)
        # والبصمة كما هي في السطر الأول.
        self.assertEqual(services.read_backup_checksum(self.path), services._sha256_file(self.path))

    def test_package_restores_database_and_media(self):
        services.write_encrypted_backup(self.path)
        # مرفقات "السيرفر القديم": نمسحها ونستعيدها من الحزمة.
        shutil.rmtree(self.media)
        self.media.mkdir()

        swapped = {}

        def fake_swap(target, tmp_db, prev_db):
            swapped.update(target=target, tmp_db=tmp_db, prev_db=prev_db)

        with patch.object(services, "_swap_databases", side_effect=fake_swap):
            result = services.perform_restore(self.path, actor=self.user)
        self.addCleanup(services._drop_database_quiet, swapped["tmp_db"])

        self.assertIsNotNone(result["package"])
        self.assertTrue(result["package"]["complete"])
        self.assertEqual(result["media"]["files"], 3)
        self.assertTrue((self.media / "invoices" / "a.pdf").is_file())
        self.assertTrue((self.media / "photo.png").is_file())
        # هذه القاعدة بلا مستندات مرقّمة، فتحذير الترقيم لا يظهر — وقاعدة
        # الظهور/الغياب نفسها مُثبتة في tests_restore_warnings.
        self.assertEqual(result["numbering"]["sequences"], 0)
        self.assertEqual(result["warnings"], [])
        # المفاتيح والترخيص تُركا في مكان صريح لا فوق إعدادات السيرفر.
        self.assertTrue(Path(result["extras"]["keys_dir"]).is_dir())
        self.assertTrue(Path(result["extras"]["license"]).is_file())

        with _scratch_conn(swapped["tmp_db"]) as conn:
            self.assertEqual(conn.execute("SELECT name FROM core_company").fetchone()[0], self.company.name)
            self.assertEqual(conn.execute("SELECT count(*) FROM retail_product").fetchone()[0], 1)

    def test_legacy_raw_dump_is_still_read_and_restored(self):
        """صيغة ما قبل الحزم: النص المفكوك pg_dump مباشرة — تبقى تعمل."""
        plain = self.dir / "legacy-plain.dump"
        services.run_pg_dump(plain)
        legacy = self.dir / "legacy.dump"
        current, _keys = crypto.load_keys()
        crypto.encrypt_file(plain, legacy, current)

        ok, reason = services.validate_backup(legacy)
        self.assertTrue(ok, reason)
        with services.plain_backup(legacy) as payload:
            self.assertIsNone(payload.bundle)
            self.assertTrue(payload[0].read_bytes().startswith(b"PGDMP"))
        services.restore_to_database(legacy, _scratch_db())
        with _scratch_conn(_scratch_db()) as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM retail_product").fetchone()[0], 1)
        self.assertIsNone(services.read_backup_package_info(legacy))


@override_settings(
    BACKUP_ENCRYPTION_KEY=KEY_A,
    BACKUP_ENCRYPTION_KEY_PREVIOUS="",
    FIELD_ENCRYPTION_KEY=FIELD_KEY,
    FIELD_ENCRYPTION_KEY_SOURCE="env",
)
class IncompletePackageTests(TransactionTestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        Product.objects.create(company=self.company, name="صنف أ", sku="A1")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.backups = self.dir / "backups"
        self.backups.mkdir()
        # لا ترخيص على السيرفر، ولا مجلد مرفقات: حزمة ناقصة.
        o = override_settings(
            MEDIA_ROOT=str(self.dir / "no-such-media"),
            LICENSE_FILE="",
            BACKUP_DIR=str(self.backups),
        )
        o.enable()
        self.addCleanup(o.disable)
        self.path = self.backups / "erp-v3-auto-backup-c1-20261219_010000_000000-abcdef02.dump"
        self.addCleanup(_drop_scratch)

    def test_incomplete_package_is_recorded_and_warned_loudly(self):
        services.write_encrypted_backup(self.path)
        info = services.read_backup_package_info(self.path)
        self.assertFalse(info["complete"])
        text = "\n".join(info["missing"])
        self.assertIn("المرفقات", text)
        self.assertIn("الترخيص", text)

        swapped = {}

        def fake_swap(target, tmp_db, prev_db):
            swapped.update(target=target, tmp_db=tmp_db, prev_db=prev_db)

        with patch.object(services, "_swap_databases", side_effect=fake_swap):
            result = services.perform_restore(self.path, actor=self.user)
        self.addCleanup(services._drop_database_quiet, swapped["tmp_db"])

        self.assertFalse(result["package"]["complete"])
        warnings = "\n".join(result["warnings"])
        self.assertIn("المرفقات", warnings)
        self.assertIn("الترخيص", warnings)
        # الاستعادة نفسها تمت: القاعدة موجودة رغم نقص الحزمة.
        with _scratch_conn(swapped["tmp_db"]) as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM retail_product").fetchone()[0], 1)

    def test_snapshot_of_the_next_backup_says_what_is_missing(self):
        snapshot = services.package_snapshot(include_paths=True)
        self.assertFalse(snapshot["complete"])
        self.assertFalse(snapshot["includes"]["license"])
        self.assertIn("غير مكتملة", snapshot["warning"])
        self.assertEqual(snapshot["media_root"], str(self.dir / "no-such-media"))
        self.assertFalse(snapshot["backup_key_included"])

    def test_describe_package_before_restore(self):
        services.write_encrypted_backup(self.path)
        described = services.describe_backup_package(self.path)
        self.assertFalse(described["legacy"])
        self.assertFalse(described["complete"])
        self.assertTrue(described["parts"]["database"]["included"])


@override_settings(
    BACKUP_ENCRYPTION_KEY=KEY_A,
    BACKUP_ENCRYPTION_KEY_PREVIOUS="",
    FIELD_ENCRYPTION_KEY=FIELD_KEY,
    FIELD_ENCRYPTION_KEY_SOURCE="env",
)
class PackageInventoryTests(TransactionTestCase):
    """جرد النسخ وتقليمها: الحزمة تُعرَف من سجلها، والسجل يُحذف معها."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.media = _media_tree(self.dir / "media")
        self.license = _license_file(self.dir)
        self.backups = self.dir / "backups"
        self.backups.mkdir()
        o = override_settings(
            MEDIA_ROOT=str(self.media),
            LICENSE_FILE=str(self.license),
            BACKUP_DIR=str(self.backups),
        )
        o.enable()
        self.addCleanup(o.disable)

    def test_auto_backup_lists_its_package_and_pruning_removes_the_record(self):
        first = services.create_auto_backup(self.company)
        self.assertTrue(first["package"]["complete"], first["package"]["missing"])
        listed = services.list_auto_backups(company=self.company)
        self.assertEqual(len(listed), 1)
        self.assertTrue(listed[0]["package"]["complete"])
        self.assertEqual(listed[0]["package"]["parts"]["media"]["files"], 3)

        second = services.create_auto_backup(self.company)
        services.prune_auto_backups(keep=1, company=self.company)
        names = sorted(path.name for path in self.backups.glob("*.dump"))
        self.assertEqual(names, [second["filename"]])
        # بصمة النسخة القديمة وسجلها يُحذفان معها، لا يبقيان يتيمان.
        self.assertFalse(services.backup_checksum_path(self.backups / first["filename"]).exists())
        self.assertTrue(services.backup_checksum_path(self.backups / second["filename"]).exists())

    def test_tampered_package_is_refused_by_validate(self):
        path = self.backups / "erp-v3-auto-backup-c1-20261219_020000_000000-abcdef03.dump"
        services.write_encrypted_backup(path)
        raw = bytearray(path.read_bytes())
        raw[len(raw) // 2] ^= 0xFF
        path.write_bytes(bytes(raw))
        ok, reason = services.validate_backup(path)
        self.assertFalse(ok)
        with self.assertRaises(BackupError):
            services.perform_restore(path, actor=self.user)
