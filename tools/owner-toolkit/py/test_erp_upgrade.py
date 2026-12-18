#!/usr/bin/env python3
"""اختبارات تحديث التثبيت والرجوع — بلا Django وبلا قاعدة بيانات.

التشغيل:
    python tools/owner-toolkit/py/test_erp_upgrade.py
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import erp_upgrade  # noqa: E402


def make_source_install(root: Path, *, version: str = "v5", code: str = "old") -> Path:
    """تثبيت بشكل المصدر: backend/manage.py + .env + license + مرفقات + نسخ."""
    (root / "backend").mkdir(parents=True, exist_ok=True)
    (root / "backend" / "manage.py").write_text("# manage\n", encoding="utf-8")
    (root / "backend" / "settings.py").write_text(f"# {code}\n", encoding="utf-8")
    (root / "requirements.txt").write_text("Django\n", encoding="utf-8")
    (root / "README.md").write_text(f"# readme {code}\n", encoding="utf-8")
    (root / ".env").write_text("SECRET_KEY=abc\nBACKUP_ENCRYPTION_KEY=xyz\n", encoding="utf-8")
    (root / "license").mkdir(exist_ok=True)
    (root / "license" / "license.json").write_text('{"id": 1}', encoding="utf-8")
    (root / "backend" / "media").mkdir(parents=True, exist_ok=True)
    (root / "backend" / "media" / "invoice.pdf").write_bytes(b"%PDF-1.4 attachment")
    (root / "backend" / "backups").mkdir(parents=True, exist_ok=True)
    (root / "backend" / "backups" / "erp-v3-backup-1.dump").write_bytes(b"backup")
    (root / "backend" / "staticfiles").mkdir(parents=True, exist_ok=True)
    (root / "backend" / "staticfiles" / "app.css").write_text("body{}", encoding="utf-8")
    (root / "logs").mkdir(exist_ok=True)
    (root / "logs" / "server.log").write_text("log line\n", encoding="utf-8")
    (root / "VERSION.txt").write_text(f"Admrail ERP v3 — run package {version}\n", encoding="utf-8")
    return root


def make_client_install(root: Path, *, version: str = "3.0.0") -> Path:
    (root / "system").mkdir(parents=True, exist_ok=True)
    (root / "system" / "client.json").write_text('{"exe": "erp-backend.exe"}', encoding="utf-8")
    (root / "system" / "erp-backend.exe").write_bytes(b"MZ fake exe")
    (root / "system" / ".env").write_text("SECRET_KEY=client\n", encoding="utf-8")
    (root / "system" / "license").mkdir(parents=True, exist_ok=True)
    (root / "system" / "license" / "license.json").write_text('{"id": 2}', encoding="utf-8")
    (root / "system" / "data" / "media").mkdir(parents=True, exist_ok=True)
    (root / "system" / "data" / "media" / "photo.jpg").write_bytes(b"\xff\xd8jpeg")
    (root / "system" / "VERSION.txt").write_text(f"Admrail ERP v3 — {version}\n", encoding="utf-8")
    return root


class ShapeTests(unittest.TestCase):
    def test_source_shape(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_source_install(Path(tmp) / "install")
            self.assertEqual(erp_upgrade.detect_shape(root), "source")

    def test_client_shape(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_client_install(Path(tmp) / "install")
            self.assertEqual(erp_upgrade.detect_shape(root), "client")

    def test_unknown_shape_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "empty"
            root.mkdir()
            with self.assertRaises(erp_upgrade.UpgradeError):
                erp_upgrade.assert_install(root, role="التثبيت")


class ApplyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.install = make_source_install(base / "install", version="v5", code="old")
        self.source = make_source_install(base / "package", version="v6", code="new")
        # الحزمة الجديدة لا تحمل بيانات عميل: لا .env ولا ترخيص ولا مرفقات.
        (self.source / ".env").unlink()
        (self.source / "license" / "license.json").unlink()
        (self.source / "backend" / "media" / "invoice.pdf").unlink()
        (self.source / "backend" / "backups" / "erp-v3-backup-1.dump").unlink()
        self.env_before = erp_upgrade.env_sha256(self.install)

    def tearDown(self):
        self.tmp.cleanup()

    def test_update_copies_code_and_keeps_client_data(self):
        result = erp_upgrade.apply_update(self.install, self.source)
        self.assertGreater(result["copied"], 0)
        # الكود الجديد حل مكان القديم
        self.assertIn("new", (self.install / "backend" / "settings.py").read_text(encoding="utf-8"))
        self.assertIn("v6", (self.install / "VERSION.txt").read_text(encoding="utf-8"))
        # بيانات العميل كما هي
        self.assertTrue((self.install / ".env").is_file())
        self.assertEqual(erp_upgrade.env_sha256(self.install), self.env_before)
        self.assertTrue((self.install / "license" / "license.json").is_file())
        self.assertEqual((self.install / "backend" / "media" / "invoice.pdf").read_bytes(), b"%PDF-1.4 attachment")
        self.assertTrue((self.install / "backend" / "backups" / "erp-v3-backup-1.dump").is_file())
        self.assertTrue((self.install / "logs" / "server.log").is_file())

    def test_update_does_not_delete_extra_old_files(self):
        extra = self.install / "backend" / "module_removed_in_v6.py"
        extra.write_text("# old module\n", encoding="utf-8")
        result = erp_upgrade.apply_update(self.install, self.source)
        self.assertTrue(extra.is_file())
        self.assertIn("backend/module_removed_in_v6.py", result["stale_in_install"])

    def test_dry_run_changes_nothing(self):
        before = (self.install / "backend" / "settings.py").read_text(encoding="utf-8")
        result = erp_upgrade.apply_update(self.install, self.source, dry_run=True)
        self.assertTrue(result["dry_run"])
        self.assertEqual((self.install / "backend" / "settings.py").read_text(encoding="utf-8"), before)
        self.assertIn("v5", (self.install / "VERSION.txt").read_text(encoding="utf-8"))

    def test_same_path_refused(self):
        with self.assertRaises(erp_upgrade.UpgradeError):
            erp_upgrade.apply_update(self.install, self.install)

    def test_nested_path_refused(self):
        with self.assertRaises(erp_upgrade.UpgradeError):
            erp_upgrade.apply_update(self.install, self.install / "package")

    def test_shape_mismatch_refused(self):
        client = make_client_install(Path(self.tmp.name) / "client")
        with self.assertRaises(erp_upgrade.UpgradeError):
            erp_upgrade.apply_update(client, self.source)

    def test_client_shape_update_keeps_media_and_license(self):
        client = make_client_install(Path(self.tmp.name) / "client")
        new_package = make_client_install(Path(self.tmp.name) / "client-new", version="3.1.0")
        (new_package / "system" / ".env").unlink()
        (new_package / "system" / "license" / "license.json").unlink()
        (new_package / "system" / "data" / "media" / "photo.jpg").unlink()
        result = erp_upgrade.apply_update(client, new_package)
        self.assertEqual(result["shape"], "client")
        self.assertTrue((client / "system" / ".env").is_file())
        self.assertTrue((client / "system" / "license" / "license.json").is_file())
        self.assertTrue((client / "system" / "data" / "media" / "photo.jpg").is_file())
        self.assertIn("3.1.0", (client / "system" / "VERSION.txt").read_text(encoding="utf-8"))


class StaleCodeTests(unittest.TestCase):
    """حذف ملفات الكود الزائدة: يمنع الكود المختلط، ولا يمس بيانات العميل."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.install = make_source_install(base / "install", version="v5", code="old")
        self.package = make_source_install(base / "package", version="v6", code="new")
        for name in (
            ".env",
            "license/license.json",
            "backend/media/invoice.pdf",
            "backend/backups/erp-v3-backup-1.dump",
        ):
            (self.package / name).unlink()
        self.stale = self.install / "backend" / "module_removed_in_v6.py"
        self.stale.write_text("# old module\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_stale_code_removed_when_asked(self):
        result = erp_upgrade.apply_update(self.install, self.package, delete_stale=True)
        self.assertFalse(self.stale.exists(), "ملف كود قديم باقٍ = كود مختلط")
        self.assertEqual(result["deleted_count"], 1)

    def test_client_data_never_deleted(self):
        erp_upgrade.apply_update(self.install, self.package, delete_stale=True)
        self.assertTrue((self.install / ".env").is_file())
        self.assertTrue((self.install / "license" / "license.json").is_file())
        self.assertTrue((self.install / "backend" / "media" / "invoice.pdf").is_file())
        self.assertTrue((self.install / "backend" / "backups" / "erp-v3-backup-1.dump").is_file())
        self.assertTrue((self.install / "logs" / "server.log").is_file())

    def test_stale_kept_by_default(self):
        erp_upgrade.apply_update(self.install, self.package)
        self.assertTrue(self.stale.is_file())
        self.assertEqual(erp_upgrade.apply_update(self.install, self.package)["deleted_count"], 0)


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.install = make_source_install(base / "install")
        self.versions = base / "versions"

    def tearDown(self):
        self.tmp.cleanup()

    def test_snapshot_keeps_code_env_license_and_skips_media(self):
        result = erp_upgrade.snapshot(self.install, self.versions, keep=3, label="v5")
        tree = Path(result["snapshot"]) / "install"
        self.assertTrue((tree / "backend" / "manage.py").is_file())
        self.assertTrue((tree / ".env").is_file())
        self.assertTrue((tree / "license" / "license.json").is_file())
        self.assertFalse((tree / "backend" / "media").exists())
        self.assertFalse((tree / "backend" / "backups").exists())
        self.assertFalse((tree / "logs").exists())
        meta = json.loads((Path(result["snapshot"]) / "upgrade.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["label"], "v5")
        self.assertEqual(meta["env_sha256"], erp_upgrade.env_sha256(self.install))

    def test_snapshot_refuses_versions_inside_install(self):
        with self.assertRaises(erp_upgrade.UpgradeError):
            erp_upgrade.snapshot(self.install, self.install / "versions")

    def test_prune_keeps_newest(self):
        names = []
        for index in range(4):
            target = self.versions / f"2026010{index}-000000"
            target.mkdir(parents=True)
            (target / "upgrade.json").write_text("{}", encoding="utf-8")
            names.append(target.name)
        removed = erp_upgrade.prune(self.versions, keep=3)
        self.assertEqual(removed, [names[0]])
        remaining = sorted(p.name for p in self.versions.iterdir())
        self.assertEqual(remaining, names[1:])

    def test_restore_brings_back_old_code_and_env(self):
        snapshot = erp_upgrade.snapshot(self.install, self.versions, keep=3)
        # تحديث يغيّر الكود، ثم رجوع
        new_package = make_source_install(Path(self.tmp.name) / "package", version="v6", code="new")
        (new_package / ".env").unlink()
        (new_package / "license" / "license.json").unlink()
        (new_package / "backend" / "media" / "invoice.pdf").unlink()
        (new_package / "backend" / "backups" / "erp-v3-backup-1.dump").unlink()
        erp_upgrade.apply_update(self.install, new_package)
        self.assertIn("new", (self.install / "backend" / "settings.py").read_text(encoding="utf-8"))

        result = erp_upgrade.restore(self.install, Path(snapshot["snapshot"]))
        self.assertGreater(result["restored"], 0)
        self.assertIn("old", (self.install / "backend" / "settings.py").read_text(encoding="utf-8"))
        self.assertIn("v5", (self.install / "VERSION.txt").read_text(encoding="utf-8"))
        self.assertTrue((self.install / ".env").is_file())
        self.assertIn("v5", result["meta"]["version"])

    def test_restore_refuses_bad_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(erp_upgrade.UpgradeError):
                erp_upgrade.restore(self.install, Path(tmp))

    def test_list_versions_newest_first(self):
        for name in ("20260101-000000", "20260102-000000"):
            target = self.versions / name
            target.mkdir(parents=True)
            (target / "upgrade.json").write_text("{}", encoding="utf-8")
        payload = erp_upgrade.list_versions(self.versions)
        self.assertEqual([item["name"] for item in payload["versions"]], ["20260102-000000", "20260101-000000"])


class PruneProtectionTests(unittest.TestCase):
    """التدوير لا يمسح اللقطة الجاري الرجوع إليها."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.install = make_source_install(Path(self.tmp.name) / "install")
        self.versions = Path(self.tmp.name) / "versions"

    def tearDown(self):
        self.tmp.cleanup()

    def _make(self, name: str) -> Path:
        target = self.versions / name
        target.mkdir(parents=True)
        (target / "upgrade.json").write_text("{}", encoding="utf-8")
        return target

    def test_snapshot_protects_rollback_target_from_pruning(self):
        self.versions.mkdir()
        rollback_target = self._make("20260101-000000")
        self._make("20260102-000000")
        self._make("20260103-000000")
        # keep=1: التدوير كان سيمسح كل القديم، ومنهم لقطة الرجوع
        erp_upgrade.snapshot(self.install, self.versions, keep=1, protect=(rollback_target.name,))
        names = sorted(path.name for path in self.versions.iterdir())
        self.assertIn(rollback_target.name, names, "لقطة الرجوع انمسحت في التدوير")
        self.assertEqual(len(names), 2, names)

    def test_prune_still_removes_unprotected_old(self):
        self.versions.mkdir()
        self._make("20260101-000000")
        keep = self._make("20260102-000000")
        removed = erp_upgrade.prune(self.versions, keep=1, protect=(keep.name,))
        self.assertEqual(removed, ["20260101-000000"])


class VerifyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.install = make_source_install(Path(self.tmp.name) / "install")

    def tearDown(self):
        self.tmp.cleanup()

    def test_verify_ok(self):
        payload = erp_upgrade.verify(self.install, expected_env=erp_upgrade.env_sha256(self.install))
        self.assertTrue(payload["ok"], payload["problems"])

    def test_verify_flags_missing_env(self):
        (self.install / ".env").unlink()
        payload = erp_upgrade.verify(self.install)
        self.assertFalse(payload["ok"])
        self.assertTrue(any(".env" in problem for problem in payload["problems"]))

    def test_verify_flags_changed_env(self):
        payload = erp_upgrade.verify(self.install, expected_env="deadbeef")
        self.assertFalse(payload["ok"])
        self.assertTrue(any("بصمة .env" in problem for problem in payload["problems"]))

    def test_verify_flags_missing_license_as_warning(self):
        (self.install / "license" / "license.json").unlink()
        payload = erp_upgrade.verify(self.install)
        self.assertTrue(payload["ok"], payload["problems"])
        self.assertTrue(any("ترخيص" in warning for warning in payload["warnings"]))

    def test_inspect_reports_install_shape(self):
        payload = erp_upgrade.inspect(self.install)
        self.assertEqual(payload["shape"], "source")
        self.assertTrue(payload["env"])
        self.assertEqual(payload["license"], ["license.json"])
        self.assertTrue(payload["backup_dir_in_install"].endswith("backups"))


class ClientShapeEnvTests(unittest.TestCase):
    """تثبيت الحزمة يضع .env في system/ — التحديث لازم يلاقيه ويحفظه ويرجّعه."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.install = make_client_install(base / "install")
        self.package = make_client_install(base / "package", version="3.1.0")
        (self.package / "system" / ".env").unlink()
        (self.package / "system" / "license" / "license.json").unlink()
        (self.package / "system" / "data" / "media" / "photo.jpg").unlink()
        self.versions = base / "versions"

    def tearDown(self):
        self.tmp.cleanup()

    def test_env_path_points_inside_system(self):
        self.assertEqual(erp_upgrade.env_path(self.install), self.install / "system" / ".env")
        self.assertTrue(erp_upgrade.env_sha256(self.install))

    def test_verify_succeeds_for_client_install(self):
        payload = erp_upgrade.verify(self.install, expected_env=erp_upgrade.env_sha256(self.install))
        self.assertTrue(payload["ok"], payload["problems"])

    def test_snapshot_keeps_system_env_and_restore_brings_it_back(self):
        snapshot = erp_upgrade.snapshot(self.install, self.versions)
        tree = Path(snapshot["snapshot"]) / "install"
        self.assertTrue((tree / "system" / ".env").is_file(), "اللقطة لازم تحفظ system/.env")
        self.assertFalse((tree / "system" / "data").exists(), "المرفقات لا تُنسخ في اللقطة")

        erp_upgrade.apply_update(self.install, self.package)
        self.assertEqual(
            erp_upgrade.verify(self.install, expected_env=snapshot["meta"]["env_sha256"])["ok"],
            True,
            "التحديث على تثبيت حزمة لازم يعدّي الفحص",
        )
        (self.install / "system" / "erp-backend.exe").write_bytes(b"MZ broken")

        erp_upgrade.restore(self.install, Path(snapshot["snapshot"]))
        self.assertTrue((self.install / "system" / ".env").is_file(), "الرجوع لازم يرجّع system/.env")
        self.assertEqual((self.install / "system" / "erp-backend.exe").read_bytes(), b"MZ fake exe")
        self.assertTrue((self.install / "system" / "data" / "media" / "photo.jpg").is_file())


if __name__ == "__main__":
    unittest.main(verbosity=2)
