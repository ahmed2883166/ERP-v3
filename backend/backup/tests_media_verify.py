"""بصمة المرفقات داخل حزمة النسخة، والتحقق منها عند الاستعادة.

قبل هذه الإصلاحات كان البيان يسجّل حجم كل مرفق فقط: مرفق تلف محتواه
بنفس الطول كان يمر ويُكتب فوق المرفق الصحيح، ونسخ المرفقات عند الاستعادة
لم يكن يُتحقق منه بعد الكتابة أصلًا. هنا يُثبت أن البصمة تُسجَّل، وأن
حزمة معدَّلة تُرفض، وأن كل ملف مستعاد يُطابق بيانه.
"""

import hashlib
import io
import json
import shutil
import tarfile
import tempfile
from pathlib import Path

from django.test import SimpleTestCase, override_settings

from backup import package, services


def _rewrite_tar(source, target, *, manifest_edit=None, media_edit=None):
    """إعادة كتابة حزمة tar مع تعديل عضو أو البيان (لمحاكاة تلاعب)."""
    with tarfile.open(source, "r:") as src, tarfile.open(target, "w", format=tarfile.PAX_FORMAT) as dst:
        for member in src:
            data = src.extractfile(member).read() if member.isfile() else None
            if data is not None and manifest_edit and member.name == package.MANIFEST_NAME:
                manifest = json.loads(data)
                manifest = manifest_edit(manifest) or manifest
                data = json.dumps(manifest, ensure_ascii=False).encode("utf-8")
            if data is not None and media_edit:
                data = media_edit(member.name, data) or data
            info = tarfile.TarInfo(member.name)
            info.mode = member.mode
            info.mtime = member.mtime
            if data is None:
                dst.addfile(info)
            else:
                info.size = len(data)
                dst.addfile(info, io.BytesIO(data))


class PackageMediaHashTests(SimpleTestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="erp-v3-pkg-test-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.media = self.root / "media"
        (self.media / "invoices").mkdir(parents=True)
        (self.media / "a.txt").write_bytes(b"alpha" * 1000)
        (self.media / "invoices" / "b.pdf").write_bytes(b"beta" * 2000)
        self.db = self.root / "db.dump"
        self.db.write_bytes(b"PGDMP" + b"x" * 500)
        self.tar = self.root / "package.tar"
        self.manifest = package.build_package(
            self.tar,
            db_dump=self.db,
            media_root=self.media,
            license_file=None,
            keys={"field_encryption.key": "k"},
            database="test",
            app_version="test",
        )

    def test_manifest_records_sha256_per_media_file(self):
        items = self.manifest["parts"]["media"]["items"]
        self.assertEqual(len(items), 2)
        for rel, size, digest in items:
            self.assertEqual(len(digest), 64)
            self.assertEqual(digest, hashlib.sha256((self.media / rel).read_bytes()).hexdigest())
            self.assertEqual(size, (self.media / rel).stat().st_size)

    def test_clean_package_has_no_problems(self):
        _manifest, problems = package.inspect(self.tar)
        self.assertEqual(problems, [])

    def test_same_size_tampered_media_is_rejected(self):
        tampered = self.root / "tampered.tar"

        def edit(name, data):
            return b"omega" * 1000 if name == f"{package.MEDIA_DIR}/a.txt" else None

        _rewrite_tar(self.tar, tampered, media_edit=edit)
        # الحجم كما هو تمامًا — الحجم وحده ما كان يكشف هذا.
        _manifest, problems = package.inspect(tampered)
        self.assertTrue(problems)
        self.assertIn("بصمة", problems[0])

    def test_extract_refuses_tampered_media(self):
        tampered = self.root / "tampered.tar"

        def edit(name, data):
            return b"omega" * 1000 if name == f"{package.MEDIA_DIR}/a.txt" else None

        _rewrite_tar(self.tar, tampered, media_edit=edit)
        with self.assertRaises(package.PackageError):
            package.extract(tampered, self.root / "out-tampered")

    def test_extract_restores_files_byte_identical(self):
        package.extract(self.tar, self.root / "out")
        for rel in ("a.txt", "invoices/b.pdf"):
            self.assertEqual(
                (self.root / "out" / package.MEDIA_DIR / rel).read_bytes(), (self.media / rel).read_bytes()
            )

    def test_legacy_manifest_without_hash_still_accepted(self):
        """حزمة قديمة (اسم وحجم فقط) تبقى مقروءة — لا تكسر النسخ الموجودة."""

        def edit(manifest):
            manifest["parts"]["media"]["items"] = [[rel, size] for rel, size, _d in manifest["parts"]["media"]["items"]]
            return manifest

        legacy = self.root / "legacy.tar"
        _rewrite_tar(self.tar, legacy, manifest_edit=edit)
        _manifest, problems = package.inspect(legacy)
        self.assertEqual(problems, [])
        package.extract(legacy, self.root / "out-legacy")


class RestoreMediaVerificationTests(SimpleTestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="erp-v3-media-restore-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.bundle_dir = self.root / "bundle"
        (self.bundle_dir / package.MEDIA_DIR).mkdir(parents=True)
        (self.bundle_dir / package.MEDIA_DIR / "a.txt").write_bytes(b"alpha" * 100)
        (self.bundle_dir / package.MEDIA_DIR / "sub").mkdir()
        (self.bundle_dir / package.MEDIA_DIR / "sub" / "b.bin").write_bytes(b"beta" * 200)
        self.target = self.root / "media-root"

    def _bundle(self, *, bad_hash=False):
        items = []
        for rel in ("a.txt", "sub/b.bin"):
            data = (self.bundle_dir / package.MEDIA_DIR / rel).read_bytes()
            digest = hashlib.sha256(data).hexdigest()
            if bad_hash and rel == "a.txt":
                digest = "0" * 64
            items.append([rel, len(data), digest])
        manifest = {"parts": {"media": {"included": True, "items": items}}}
        return services.BackupBundle(self.bundle_dir, manifest)

    def test_every_restored_file_is_verified(self):
        report = services.restore_bundle_media(self._bundle(), target=self.target)
        self.assertEqual(report["files"], 2)
        self.assertEqual(report["verified"], 2)
        self.assertEqual(report["mismatches"], [])
        self.assertEqual((self.target / "a.txt").read_bytes(), b"alpha" * 100)

    def test_hash_mismatch_is_reported(self):
        report = services.restore_bundle_media(self._bundle(bad_hash=True), target=self.target)
        # الملف المخالف لا يُنسخ أصلًا: النسخ يقع بعد التحقق لا قبله.
        self.assertEqual(report["files"], 1)
        self.assertEqual(report["verified"], 1)
        self.assertFalse((self.target / "a.txt").exists())
        self.assertEqual(len(report["mismatches"]), 1)
        self.assertEqual(report["mismatches"][0]["file"], "a.txt")

    def test_file_missing_from_manifest_is_reported(self):
        (self.bundle_dir / package.MEDIA_DIR / "extra.txt").write_bytes(b"extra")
        report = services.restore_bundle_media(self._bundle(), target=self.target)
        self.assertEqual(len(report["mismatches"]), 1)
        self.assertEqual(report["mismatches"][0]["file"], "extra.txt")

    def test_tampered_bundle_file_never_overwrites_good_attachment(self):
        """التحقق قبل النسخ: ملف تالف في الحزمة لا يدوس المرفق السليم."""
        good = b"alpha" * 100
        (self.target).mkdir(parents=True, exist_ok=True)
        (self.target / "a.txt").write_bytes(good)
        # البيان يُبنى من محتوى سليم، ثم يُستبدل ملف الحزمة بنفس الطول.
        bundle = self._bundle()
        (self.bundle_dir / package.MEDIA_DIR / "a.txt").write_bytes(b"omega" * 100)
        report = services.restore_bundle_media(bundle, target=self.target)
        self.assertEqual((self.target / "a.txt").read_bytes(), good)
        self.assertEqual(report["verified"], 1)  # sub/b.bin فقط
        self.assertEqual(len(report["mismatches"]), 1)
        self.assertEqual(report["mismatches"][0]["file"], "a.txt")

    def test_file_listed_in_manifest_but_missing_is_reported(self):
        """حزمة ناقصة كانت «تُستعيد بنجاح» لأن المشي على الموجود وحده."""
        bundle = self._bundle()
        (self.bundle_dir / package.MEDIA_DIR / "sub" / "b.bin").unlink()
        report = services.restore_bundle_media(bundle, target=self.target)
        self.assertEqual(report["verified"], 1)
        reasons = {item["file"]: item["reason"] for item in report["mismatches"]}
        self.assertIn("sub/b.bin", reasons)
        self.assertIn("غير موجود", reasons["sub/b.bin"])

    @override_settings(MEDIA_ROOT="")
    def test_no_media_root_raises(self):
        with self.assertRaises(services.BackupError):
            services.restore_bundle_media(self._bundle())
