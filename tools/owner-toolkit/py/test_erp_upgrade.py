#!/usr/bin/env python3
"""اختبارات تحديث التثبيت والرجوع — بلا Django وبلا قاعدة بيانات.

التشغيل:
    python tools/owner-toolkit/py/test_erp_upgrade.py
"""

from __future__ import annotations

import json
import subprocess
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


class UpgradeJournalTests(unittest.TestCase):
    """بند ١٠٢: انقطاع في منتصف نسخ الملفات كان يترك كودًا مختلطًا بلا أثر."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.install = make_source_install(base / "install", version="v5", code="old")
        self.source = make_source_install(base / "package", version="v6", code="new")
        (self.source / ".env").unlink()
        (self.source / "license" / "license.json").unlink()
        (self.source / "backend" / "media" / "invoice.pdf").unlink()
        self.versions = base / "versions"

    def tearDown(self):
        self.tmp.cleanup()

    def _interrupt(self):
        """تحديث انقطع في منتصفه: بعض الملفات جديدة وبعضها قديم، والسجل مفتوح."""
        erp_upgrade._write_journal(
            self.install,
            {"state": "in-progress", "started_at": "2026-12-20T10:00:00", "source": str(self.source)},
        )
        (self.install / "backend" / "settings.py").write_text("# new\n", encoding="utf-8")
        return erp_upgrade.read_journal(self.install)

    def test_successful_update_records_done(self):
        erp_upgrade.apply_update(self.install, self.source)
        journal = erp_upgrade.read_journal(self.install)
        self.assertIsNotNone(journal, "التحديث الناجح لازم يسجّل نفسه")
        self.assertEqual(journal["state"], "done")
        self.assertIsNone(erp_upgrade._interrupted(self.install))

    def test_interrupted_update_blocks_the_next_apply(self):
        self._interrupt()
        with self.assertRaises(erp_upgrade.UpgradeError) as caught:
            erp_upgrade.apply_update(self.install, self.source)
        message = str(caught.exception)
        self.assertIn("انقطع", message)
        self.assertIn("recover", message)

    def test_journal_lives_outside_code_files(self):
        """السجل في مجلد النسخ المحفوظ: لا يُنسخ في اللقطة ولا يُحذف كملف قديم."""
        erp_upgrade.apply_update(self.install, self.source)
        path = erp_upgrade.journal_path(self.install)
        self.assertEqual(path.parent, self.install / "backend" / "backups")
        report = erp_upgrade.apply_update(self.install, self.source)
        self.assertNotIn(str(path.relative_to(self.install)).replace("\\", "/"), report["stale_in_install"])

    def test_recover_restores_the_snapshot_and_closes_the_journal(self):
        snap = erp_upgrade.snapshot(self.install, self.versions, keep=1, label="قبل التحديث")
        self._interrupt()
        erp_upgrade.apply_update  # noqa: B018 — لا نكمل فوق كود مختلط
        report = erp_upgrade.recover(self.install, Path(snap["snapshot"]))
        self.assertEqual(report["state"], "recovered")
        self.assertIn("old", (self.install / "backend" / "settings.py").read_text(encoding="utf-8"))
        self.assertEqual(erp_upgrade.read_journal(self.install)["state"], "recovered")
        # بعد الرجوع يقدر التحديث يكمل
        erp_upgrade.apply_update(self.install, self.source)
        self.assertIn("new", (self.install / "backend" / "settings.py").read_text(encoding="utf-8"))

    def test_recover_without_a_journal_is_refused(self):
        with self.assertRaises(erp_upgrade.UpgradeError) as caught:
            erp_upgrade.recover(self.install)
        self.assertIn("لا يوجد سجل", str(caught.exception))

    def test_recover_uses_the_snapshot_recorded_in_the_journal(self):
        snap = erp_upgrade.snapshot(self.install, self.versions, keep=1)
        erp_upgrade._write_journal(
            self.install,
            {"state": "in-progress", "started_at": "2026-12-20T10:00:00", "snapshot": snap["snapshot"]},
        )
        (self.install / "backend" / "settings.py").write_text("# half copied\n", encoding="utf-8")
        report = erp_upgrade.recover(self.install)
        self.assertEqual(report["state"], "recovered")
        self.assertIn("old", (self.install / "backend" / "settings.py").read_text(encoding="utf-8"))

    def test_cli_apply_records_the_snapshot_and_recover_reads_it(self):
        snap = erp_upgrade.snapshot(self.install, self.versions, keep=1)
        code = erp_upgrade.main(
            [
                "apply",
                "--install",
                str(self.install),
                "--source",
                str(self.source),
                "--snapshot",
                snap["snapshot"],
            ]
        )
        self.assertEqual(code, 0)
        journal = erp_upgrade.read_journal(self.install)
        self.assertEqual(journal["snapshot"], snap["snapshot"])



class PowerShellWiringTests(unittest.TestCase):
    """الغياب مطلوب أيضًا: مساعد التحديث صحيح لكن الـPS1 لا يمرّر اللقطة = لا إرجاع."""

    def setUp(self):
        self.ps1 = (Path(__file__).resolve().parents[1] / "lib" / "Admrail-Upgrade.ps1").read_text(
            encoding="utf-8-sig"
        )

    def test_apply_passes_the_snapshot_to_the_helper(self):
        line = next((l for l in self.ps1.splitlines() if '"apply", "--install"' in l), "")
        self.assertTrue(line, "لم يُعثر على نداء apply في الـPS1")
        self.assertIn('"--snapshot"', line, "التحديث لا يمرّر اللقطة — سجل التحديث يبقى بلا مرجع إرجاع")
        self.assertIn("$snapshot.snapshot", line)

    def test_snapshot_is_taken_before_the_code_is_copied(self):
        body = self.ps1
        snap_at = body.index('"snapshot", "--install"')
        apply_at = body.index('"apply", "--install"')
        self.assertLess(snap_at, apply_at, "النسخ قبل اللقطة = لا شبكة أمان")



class RollbackOrderTests(unittest.TestCase):
    """بند ١٠٤: ترتيب الرجوع — قاعدة أولًا ثم كود، والتبديل محمي برجوع الاسم."""

    def setUp(self):
        self.ps1 = (Path(__file__).resolve().parents[1] / "lib" / "Admrail-Upgrade.ps1").read_text(
            encoding="utf-8-sig"
        )
        self.undo = self.ps1[self.ps1.index("function Undo-ErpInstall") :]

    def test_database_swap_happens_before_code_restore(self):
        swap_at = self.undo.index('Say "تبديل القاعدتين')
        code_at = self.undo.index('"restore", "--install"')
        self.assertLess(
            swap_at,
            code_at,
            "الكود يُرجَع قبل القاعدة: فشل التبديل يترك كودًا قديمًا على قاعدة جديدة",
        )

    def test_failed_swap_renames_the_database_back(self):
        """الغياب الأخطر: تبديل بنصفين — الشوط الأول نجح والثاني فشل."""
        self.assertIn("Rename-PgDatabase -OldName $dbSetAside -NewName $parts.Database", self.undo)
        catch_at = self.undo.index("فشل تبديل قاعدة الرجوع")
        self.assertIn("لم يُرجَع الكود", self.undo[catch_at : catch_at + 200])

    def test_swap_is_wrapped_in_a_single_guard(self):
        swap_at = self.undo.index('Say "تبديل القاعدتين')
        guard_at = self.undo.index("try {", swap_at)
        self.assertLess(swap_at, guard_at)
        self.assertLess(guard_at, self.undo.index('"restore", "--install"'))



class MigrationEvidenceTests(unittest.TestCase):
    """دليل الترقية: عدد الترحيلات قبل/بعد، لوج محفوظ، وتقرير لآخر تحديث."""

    def setUp(self):
        self.ps1 = (Path(__file__).resolve().parents[1] / "lib" / "Admrail-Upgrade.ps1").read_text(
            encoding="utf-8-sig"
        )

    def test_migration_count_read_before_and_after(self):
        self.assertIn('"--migrations"', self.ps1, "عدد الترحيلات يُقرأ من django_migrations لا من عدد الملفات")
        self.assertGreaterEqual(self.ps1.count("Get-ErpMigrationCount"), 3, "يُقرأ قبل الترحيل وبعده")

    def test_summary_line_has_both_cases(self):
        self.assertIn("لا توجد ترحيلات جديدة", self.ps1)
        self.assertIn('" → "', self.ps1, "سطر «قبل → بعد» مطلوب")

    def test_update_log_is_saved_and_path_reported(self):
        self.assertIn("update.log", self.ps1)
        self.assertIn("لوج التحديث محفوظ في", self.ps1)

    def test_update_report_is_saved_for_the_button(self):
        self.assertIn("update-report.json", self.ps1)
        self.assertIn("function Get-LastUpdateReport", self.ps1)
        self.assertIn("function Format-UpdateReport", self.ps1)

    def test_report_includes_the_four_facts(self):
        report = self.ps1[self.ps1.index("function Format-UpdateReport") :]
        for phrase in ("وقت التحديث", "الترحيلات", "ميزان المراجعة", "النتيجة"):
            self.assertIn(phrase, report, f"تقرير آخر تحديث ناقص: {phrase}")


class ArchiveAndPickerTests(unittest.TestCase):
    """أرشيف دائم للتقارير + اختيار الحزمة بالنقر لا بالكتابة."""

    def setUp(self):
        root = Path(__file__).resolve().parents[1]
        self.ps1 = (root / "lib" / "Admrail-Upgrade.ps1").read_text(encoding="utf-8-sig")
        self.ui = (root / "Admrail-Owner-Toolkit.ps1").read_text(encoding="utf-8-sig")

    def test_reports_archive_is_used_and_named_by_date(self):
        self.assertIn('Join-Path $ArchiveRoot "reports"', self.ps1)
        self.assertIn('"update-" + $stamp + ".json"', self.ps1)
        self.assertIn('"update-" + $stamp + ".log"', self.ps1)

    def test_archive_is_read_before_snapshots(self):
        reader = self.ps1[self.ps1.index("function Get-LastUpdateReport") : self.ps1.index("function Format-UpdateReport")]
        self.assertLess(reader.index('"reports"'), reader.index("Get-ErpUpgradeHistory"), "الأرشيف الدائم يُقرأ أولًا")

    def test_report_points_to_archived_log_when_snapshot_is_gone(self):
        formatter = self.ps1[self.ps1.index("function Format-UpdateReport") :]
        self.assertIn("ChangeExtension", formatter, "لوج داخل لقطة مدوّرة لازم يتحول لنسخة الأرشيف")

    def test_package_picker_has_both_browsers(self):
        picker = self.ui[self.ui.index("function Show-PackagePicker") :]
        picker = picker[: picker.index("function Show-BackupKeyNoteUi")]
        self.assertIn("OpenFileDialog", picker)
        self.assertIn("FolderBrowserDialog", picker)
        self.assertIn('|*.zip|', picker)
        self.assertIn("$pathBox.Text = $browser.FileName", picker)
        self.assertIn("$pathBox.Text = $browser.SelectedPath", picker)

    def test_update_flow_uses_the_picker_not_typing(self):
        self.assertIn("$package = Show-PackagePicker", self.ui)
        self.assertNotIn('Show-InputDialog -Title "تحديث البرنامج"', self.ui, "المسار لا يُكتب باليد")


class SnapshotSecretsTests(unittest.TestCase):
    """بند ١٠٥: أسرار اللقطة — تشفير .env في الشكلين، وغياب المسار الصريح."""

    def setUp(self):
        self.ps1 = (Path(__file__).resolve().parents[1] / "lib" / "Admrail-Upgrade.ps1").read_text(
            encoding="utf-8-sig"
        )
        self.protect = self.ps1[self.ps1.index("function Protect-ErpSnapshotSecrets") :]
        self.protect = self.protect[: self.protect.index("function Restore-ErpSnapshotSecrets")]

    def test_both_env_shapes_are_sealed(self):
        # المسار يُبنى بـJoin-Path لا بنص فيه شرطة خلفية: نفس الكود على ويندوز ولينكس.
        self.assertIn('(Join-Path "install" ".env")', self.protect)
        self.assertIn('(Join-Path (Join-Path "install" "system") ".env")', self.protect, "‏.env الحزمة المترجمة يبقى صريحًا في اللقطة")
        self.assertIn("-BackupKey $snapshotKey", self.protect, "التشفير بمفتاح التثبيت المستهدف لا مفتاح أداة المالك")

    def test_plain_env_is_deleted_after_sealing(self):
        self.assertIn("Remove-Item -LiteralPath $envFile -Force", self.protect)

    def test_restore_accepts_both_sealed_shapes(self):
        restore = self.ps1[self.ps1.index("function Restore-ErpSnapshotSecrets") :]
        self.assertIn('(Join-Path (Join-Path $Version "install") ".env.enc")', restore)
        self.assertIn('(Join-Path (Join-Path (Join-Path $Version "install") "system") ".env.enc")', restore)

    def test_snapshot_is_protected_before_any_code_change(self):
        protect_at = self.ps1.index("Protect-ErpSnapshotSecrets -Snapshot")
        apply_at = self.ps1.index('"apply", "--install"')
        self.assertLess(protect_at, apply_at, "اللقطة تُحمى بعد نسخ الكود = نافذة انكشاف")



class RecoverCompletenessTests(unittest.TestCase):
    """مراجعة خارجية على دفعة ٨: الرجوع كان يترك ملفات الإصدار الأحدث."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.install = make_source_install(base / "install", version="v5", code="old")
        self.source = make_source_install(base / "package", version="v6", code="new")
        (self.source / ".env").unlink()
        (self.source / "license" / "license.json").unlink()
        (self.source / "backend" / "media" / "invoice.pdf").unlink()
        (self.source / "backend" / "backups" / "erp-v3-backup-1.dump").unlink()
        (self.source / "backend" / "module_added_in_v6.py").write_text("# new module\n", encoding="utf-8")
        self.versions = base / "versions"

    def tearDown(self):
        self.tmp.cleanup()

    def _interrupt_half_updated(self, snapshot):
        """تحديث انقطع بعد نسخ ملفات الإصدار الجديد."""
        erp_upgrade._write_journal(
            self.install,
            {"state": "in-progress", "started_at": "2026-12-20T10:00:00", "snapshot": snapshot},
        )
        (self.install / "backend" / "settings.py").write_text("# new\n", encoding="utf-8")
        (self.install / "backend" / "module_added_in_v6.py").write_text("# new module\n", encoding="utf-8")

    def test_recover_removes_files_added_by_the_newer_version(self):
        snap = erp_upgrade.snapshot(self.install, self.versions, keep=1)
        self._interrupt_half_updated(snap["snapshot"])
        report = erp_upgrade.recover(self.install)
        added = self.install / "backend" / "module_added_in_v6.py"
        self.assertFalse(added.is_file(), "الرجوع خلّى ملف الإصدار الأحدث = كود مختلط")
        self.assertIn("backend/module_added_in_v6.py", report["removed"])
        self.assertIn("old", (self.install / "backend" / "settings.py").read_text(encoding="utf-8"))

    def test_recover_keeps_client_data(self):
        snap = erp_upgrade.snapshot(self.install, self.versions, keep=1)
        self._interrupt_half_updated(snap["snapshot"])
        erp_upgrade.recover(self.install)
        self.assertTrue((self.install / ".env").is_file())
        self.assertTrue((self.install / "backend" / "media" / "invoice.pdf").is_file())
        self.assertTrue((self.install / "backend" / "backups" / "erp-v3-backup-1.dump").is_file())

    def test_plain_restore_still_leaves_extras_unless_asked(self):
        """السلوك الافتراضي محفوظ: الحذف يحتاج طلبًا صريحًا."""
        snap = erp_upgrade.snapshot(self.install, self.versions, keep=1)
        erp_upgrade.apply_update(self.install, self.source, snapshot_path=Path(snap["snapshot"]))
        added = self.install / "backend" / "module_added_in_v6.py"
        erp_upgrade.restore(self.install, Path(snap["snapshot"]))
        self.assertTrue(added.is_file())


class UndoDatabaseRollbackTests(unittest.TestCase):
    """مراجعة خارجية (ب): فشل إرجاع الكود بعد نجاح تبديل القاعدة."""

    def setUp(self):
        self.ps1 = (Path(__file__).resolve().parents[1] / "lib" / "Admrail-Upgrade.ps1").read_text(
            encoding="utf-8-sig"
        )
        self.undo = self.ps1[self.ps1.index("function Undo-ErpInstall") :]

    def test_code_restore_is_guarded_and_renames_the_database_back(self):
        restore_at = self.undo.index('"restore", "--install"')
        tail = self.undo[restore_at:]
        self.assertIn("catch {", tail, "إرجاع الكود بلا حماية")
        self.assertIn("Rename-PgDatabase -OldName $dbSetAside -NewName $parts.Database", tail)

    def test_undo_restore_deletes_newer_files(self):
        restore_at = self.undo.index('"restore", "--install"')
        self.assertIn('"--delete-extras"', self.undo[restore_at : restore_at + 300])


class ZipSourceTests(unittest.TestCase):
    """حزمة التحديث تأتي أرشيف ZIP كما ينزّلها المالك من GitHub، لا مجلدًا مفكوكًا."""

    def _zip_tree(self, archive: Path, tree: Path, *, prefix: str = "") -> Path:
        import zipfile

        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
            for path in sorted(tree.rglob("*")):
                if path.is_file():
                    relative = path.relative_to(tree).as_posix()
                    bundle.write(path, (prefix + relative) if prefix else relative)
        return archive

    def _package(self, root: Path, *, code: str = "new") -> Path:
        root.mkdir(parents=True, exist_ok=True)
        (root / "backend").mkdir(exist_ok=True)
        (root / "backend" / "manage.py").write_text("# manage\n", encoding="utf-8")
        (root / "backend" / "settings.py").write_text(f"# {code}\n", encoding="utf-8")
        (root / "requirements.txt").write_text("Django\n", encoding="utf-8")
        (root / "VERSION.txt").write_text(f"Admrail ERP v3 — run package {code}\n", encoding="utf-8")
        return root

    def test_zip_with_single_root_folder_updates(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            install = make_source_install(base / "install", code="old")
            package = self._package(base / "pkg", code="new")
            archive = self._zip_tree(base / "ERP-v3-abc.zip", package, prefix="ERP-v3-abc/")
            payload = erp_upgrade.apply_update(install, archive, delete_stale=True)
            self.assertEqual((install / "backend" / "settings.py").read_text(encoding="utf-8").strip(), "# new")
            self.assertEqual(payload["source_archive"], str(archive))
            self.assertIn("SECRET_KEY=abc", (install / ".env").read_text(encoding="utf-8"))

    def test_zip_without_wrapper_folder_updates(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            install = make_source_install(base / "install", code="old")
            package = self._package(base / "pkg", code="new")
            archive = self._zip_tree(base / "package.zip", package)
            erp_upgrade.apply_update(install, archive, delete_stale=True)
            self.assertEqual((install / "backend" / "settings.py").read_text(encoding="utf-8").strip(), "# new")

    def test_zip_leaves_no_temp_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            install = make_source_install(base / "install", code="old")
            package = self._package(base / "pkg")
            archive = self._zip_tree(base / "p.zip", package, prefix="ERP-v3-abc/")
            before = set(Path(tempfile.gettempdir()).glob("erp-update-*"))
            erp_upgrade.apply_update(install, archive)
            after = set(Path(tempfile.gettempdir()).glob("erp-update-*"))
            self.assertEqual(after - before, set(), "مجلد فك الأرشيف لم يُحذف بعد التحديث")

    def test_corrupt_zip_is_refused_before_any_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            install = make_source_install(base / "install", code="old")
            archive = base / "broken.zip"
            archive.write_bytes(b"this is not a zip archive at all")
            before = erp_upgrade.env_sha256(install)
            with self.assertRaises(erp_upgrade.UpgradeError):
                erp_upgrade.apply_update(install, archive, delete_stale=True)
            self.assertEqual(erp_upgrade.env_sha256(install), before)
            self.assertEqual((install / "backend" / "settings.py").read_text(encoding="utf-8").strip(), "# old")

    def test_zip_without_install_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            install = make_source_install(base / "install", code="old")
            junk = base / "junk"
            (junk / "docs").mkdir(parents=True)
            (junk / "docs" / "readme.txt").write_text("hello", encoding="utf-8")
            archive = self._zip_tree(base / "junk.zip", junk)
            with self.assertRaises(erp_upgrade.UpgradeError) as caught:
                erp_upgrade.apply_update(install, archive)
            self.assertIn("backend/manage.py", str(caught.exception))

    def test_zip_path_traversal_is_refused(self):
        import zipfile

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            install = make_source_install(base / "install", code="old")
            archive = base / "evil.zip"
            with zipfile.ZipFile(archive, "w") as bundle:
                bundle.writestr("backend/manage.py", "# manage\n")
                bundle.writestr("../../escaped.txt", "boom")
            with self.assertRaises(erp_upgrade.UpgradeError) as caught:
                erp_upgrade.apply_update(install, archive)
            self.assertIn("غير آمن", str(caught.exception))
            self.assertFalse((base / "escaped.txt").exists())

    def test_non_zip_file_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            install = make_source_install(base / "install", code="old")
            other = base / "package.rar"
            other.write_bytes(b"rar")
            with self.assertRaises(erp_upgrade.UpgradeError) as caught:
                erp_upgrade.apply_update(install, other)
            self.assertIn("ZIP", str(caught.exception))

    def test_zip_between_shapes_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            install = make_source_install(base / "install", code="old")
            client = base / "client"
            (client / "system").mkdir(parents=True)
            (client / "system" / "client.json").write_text('{"exe": "erp-backend.exe"}', encoding="utf-8")
            (client / "system" / "erp-backend.exe").write_bytes(b"MZ")
            archive = self._zip_tree(base / "client.zip", client)
            with self.assertRaises(erp_upgrade.UpgradeError):
                erp_upgrade.apply_update(install, archive)


class PackagePathResolutionTests(unittest.TestCase):
    """مسار الحزمة كما يُدخله المالك: علامات تنصيص، مسافات، مجلد backend، أو ZIP.

    المالك وقف عند الخطوة دي: اختار `...\backend` فطلع له «المجلد غير موجود»،
    وبعدها ظهر «حدث خطأ غير متوقع» بدل السبب. الاختيار الصح واحد، والأداة
    توصل له بنفسها وتقول ما فعلت.
    """

    def test_install_root_is_accepted_as_is(self):
        with tempfile.TemporaryDirectory() as tmp:
            install = make_source_install(Path(tmp) / "ERP-v3-abc")
            resolved = erp_upgrade.resolve_source(str(install))
            self.assertEqual(resolved["kind"], "folder")
            self.assertEqual(Path(resolved["root"]), install)
            self.assertEqual(resolved["shape"], "source")
            self.assertEqual(resolved["note"], "")

    def test_backend_folder_finds_the_root_above_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            install = make_source_install(Path(tmp) / "ERP-v3-abc")
            resolved = erp_upgrade.resolve_source(str(install / "backend"))
            self.assertEqual(Path(resolved["root"]), install)
            self.assertIn("الجذر الصح", resolved["note"], "الأداة تقول إنها صحّحت المسار")

    def test_manage_py_file_finds_the_root_above_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            install = make_source_install(Path(tmp) / "ERP-v3-abc")
            resolved = erp_upgrade.resolve_source(str(install / "backend" / "manage.py"))
            self.assertEqual(Path(resolved["root"]), install)
            self.assertEqual(resolved["kind"], "folder")

    def test_deep_folder_inside_the_install_still_resolves(self):
        with tempfile.TemporaryDirectory() as tmp:
            install = make_source_install(Path(tmp) / "ERP-v3-abc")
            resolved = erp_upgrade.resolve_source(str(install / "backend" / "media"))
            self.assertEqual(Path(resolved["root"]), install)

    def test_wrapper_folder_containing_the_install_resolves(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            install = make_source_install(base / "downloads" / "ERP-v3-abc")
            resolved = erp_upgrade.resolve_source(str(base / "downloads"))
            self.assertEqual(Path(resolved["root"]), install)
            self.assertIn("الجذر الصح", resolved["note"])

    def test_quotes_and_spaces_are_cleaned(self):
        with tempfile.TemporaryDirectory() as tmp:
            install = make_source_install(Path(tmp) / "ERP-v3-abc")
            for raw in (f'"{install}"', f"  {install}  ", f"{install}\\", f"& '{install}'", f"\u00a0{install}\u200f"):
                resolved = erp_upgrade.resolve_source(raw)
                self.assertEqual(Path(resolved["root"]), install, f"لم يُنظَّف: {raw!r}")

    def test_clean_user_path_keeps_a_drive_root(self):
        self.assertEqual(erp_upgrade.clean_user_path("  C:\\  "), "C:\\")

    def test_missing_path_says_what_to_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "missing-folder"
            with self.assertRaises(erp_upgrade.UpgradeError) as caught:
                erp_upgrade.resolve_source(str(missing))
            message = str(caught.exception)
            self.assertIn("المسار غير موجود", message)
            self.assertIn("ZIP", message, "الرسالة تقول إن الـZIP لازم يُفكّ أولًا")

    def test_folder_that_is_not_a_package_lists_what_it_found(self):
        with tempfile.TemporaryDirectory() as tmp:
            junk = Path(tmp) / "junk"
            (junk / "docs").mkdir(parents=True)
            with self.assertRaises(erp_upgrade.UpgradeError) as caught:
                erp_upgrade.resolve_source(str(junk))
            message = str(caught.exception)
            self.assertIn("backend", message)
            self.assertIn("docs", message, "الرسالة تعرض اللي جوه المجلد فعلًا")

    def test_non_zip_file_is_refused_with_a_plain_reason(self):
        with tempfile.TemporaryDirectory() as tmp:
            other = Path(tmp) / "package.rar"
            other.write_bytes(b"rar")
            with self.assertRaises(erp_upgrade.UpgradeError) as caught:
                erp_upgrade.resolve_source(str(other))
            self.assertIn("مش ZIP", str(caught.exception))

    def test_zip_resolves_without_extracting(self):
        import zipfile

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive = base / "ERP-v3-abc.zip"
            with zipfile.ZipFile(archive, "w") as bundle:
                bundle.writestr("ERP-v3-abc/backend/manage.py", "# manage\n")
                bundle.writestr("ERP-v3-abc/backend/settings.py", "# new\n")
            before = set(Path(tempfile.gettempdir()).glob("erp-update-*"))
            resolved = erp_upgrade.resolve_source(f'"{archive}"')
            after = set(Path(tempfile.gettempdir()).glob("erp-update-*"))
            self.assertEqual(resolved["kind"], "zip")
            self.assertEqual(resolved["root"], "ERP-v3-abc")
            self.assertEqual(resolved["shape"], "source")
            self.assertEqual(after - before, set(), "القراءة لا تفك الأرشيف")

    def test_zip_with_install_at_its_root(self):
        import zipfile

        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "package.zip"
            with zipfile.ZipFile(archive, "w") as bundle:
                bundle.writestr("backend/manage.py", "# manage\n")
            self.assertEqual(erp_upgrade.resolve_source(str(archive))["root"], "")

    def test_zip_with_two_installs_is_refused(self):
        import zipfile

        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "two.zip"
            with zipfile.ZipFile(archive, "w") as bundle:
                bundle.writestr("a/backend/manage.py", "# a\n")
                bundle.writestr("b/backend/manage.py", "# b\n")
            with self.assertRaises(erp_upgrade.UpgradeError) as caught:
                erp_upgrade.resolve_source(str(archive))
            self.assertIn("أكثر من تثبيت", str(caught.exception))

    def test_zip_without_an_install_is_refused(self):
        import zipfile

        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "junk.zip"
            with zipfile.ZipFile(archive, "w") as bundle:
                bundle.writestr("docs/readme.txt", "hello")
            with self.assertRaises(erp_upgrade.UpgradeError) as caught:
                erp_upgrade.resolve_source(str(archive))
            self.assertIn("backend/manage.py", str(caught.exception))

    def test_update_accepts_the_backend_folder_as_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            install = make_source_install(base / "install", code="old")
            package = base / "ERP-v3-new"
            (package / "backend").mkdir(parents=True)
            (package / "backend" / "manage.py").write_text("# manage\n", encoding="utf-8")
            (package / "backend" / "settings.py").write_text("# new\n", encoding="utf-8")
            erp_upgrade.apply_update(install, package / "backend", delete_stale=True)
            self.assertEqual((install / "backend" / "settings.py").read_text(encoding="utf-8").strip(), "# new")
            self.assertIn("SECRET_KEY=abc", (install / ".env").read_text(encoding="utf-8"))

    def test_cli_resolve_prints_the_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            install = make_source_install(Path(tmp) / "ERP-v3-abc")
            completed = subprocess.run(
                [sys.executable, str(Path(erp_upgrade.__file__)), "resolve", "--source", str(install / "backend")],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            payload = json.loads(completed.stdout)
            self.assertEqual(Path(payload["root"]), install)
            self.assertEqual(payload["kind"], "folder")

    def test_cli_resolve_fails_with_an_arabic_reason(self):
        completed = subprocess.run(
            [sys.executable, str(Path(erp_upgrade.__file__)), "resolve", "--source", "/no/such/package"],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(completed.returncode, 1)
        self.assertIn("المسار غير موجود", completed.stderr)


class PackagePathWiringTests(unittest.TestCase):
    """توصيل PowerShell: المسار يُفسَّر قبل التأكيد، والرسائل العربية تظهر كما هي.

    العيب اللي وصل للمالك كان في التوصيل لا في المنطق: رسالته العربية
    («المسار غير موجود») كانت تتحول إلى «حدث خطأ غير متوقع».
    """

    def setUp(self):
        root = Path(__file__).resolve().parents[1]
        self.ui = (root / "Admrail-Owner-Toolkit.ps1").read_text(encoding="utf-8-sig")
        self.upgrade = (root / "lib" / "Admrail-Upgrade.ps1").read_text(encoding="utf-8-sig")
        self.console = (root / "Admrail-Console.ps1").read_text(encoding="utf-8-sig")

    def test_arabic_errors_are_not_replaced_with_a_generic_message(self):
        function = self.ui[self.ui.index("function ConvertTo-ArabicError") : self.ui.index("function Show-UiError")]
        self.assertIn(r'if ($Message -match "[\u0600-\u06FF]") { return $Message.Trim() }', function)
        self.assertLess(function.index("u0600"), function.index("$rules"), "فحص العربي يسبق قواعد الترجمة")

    def test_update_dialog_resolves_the_path_before_confirming(self):
        flow = self.ui[self.ui.index("function Invoke-UpdateInstallUi") :]
        flow = flow[: flow.index("function Show-LastUpdateReportUi")]
        self.assertIn("Resolve-ErpPackageSource -Source $package", flow)
        self.assertIn("-Source $packagePath", flow)
        self.assertNotIn('throw ("المسار غير موجود: " + $package)', flow)

    def test_update_install_resolves_the_source_once(self):
        function = self.upgrade[self.upgrade.index("function Update-ErpInstall") :]
        self.assertIn("$package = Resolve-ErpPackageSource -Source $Source", function)
        self.assertIn('if ($package.Kind -eq "zip")', function)
        self.assertNotIn("الحزمة الجديدة غير موجودة", function)

    def test_console_accepts_zip_and_resolves_the_path(self):
        menu = self.console[self.console.index("function Update-InstallMenu") :]
        self.assertIn("Resolve-ErpPackageSource", menu)
        self.assertIn("ملف ZIP", menu)
        self.assertNotIn('"المجلد غير موجود."', menu)


class KeysSurviveUpdateTests(unittest.TestCase):
    """مجلد المفاتيح (keys) بيانات أسرار لا كود: التحديث لا يمسّه أبدًا.

    تدقيق ٢٨/١٢/٢٠٢٦: `PRESERVED_NAMES` لم تكن فيه «keys»، وأداة المالك
    تنفّذ التحديث بـ`--delete-stale` (Admrail-Upgrade.ps1). فكان تحديث واحد
    يحذف `backend/keys/backup_encryption.key` و`field_encryption.key`:
    البرنامج يولّد مفتاح حقول جديدًا صامتًا (أرقام الموظفين القومية لا تُفك)،
    وكل النسخ القديمة تصبح غير قابلة للاستعادة.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.install = make_source_install(base / "install", version="v5", code="old")
        self.package = make_source_install(base / "package", version="v6", code="new")
        for name in (".env", "license/license.json", "backend/media/invoice.pdf", "backend/backups/erp-v3-backup-1.dump"):
            (self.package / name).unlink()
        self.keys = self.install / "backend" / "keys"
        self.keys.mkdir(parents=True, exist_ok=True)
        self.backup_key = self.keys / "backup_encryption.key"
        self.backup_key.write_text("backup-key-text\n", encoding="utf-8")
        self.field_key = self.keys / "field_encryption.key"
        self.field_key.write_text("field-key-text\n", encoding="utf-8")
        # ملف كود قديم فعليًا: التحديث لازم يحذفه، فلا يكون الاختبار «لا حذف أبدًا».
        (self.install / "backend" / "module_removed_in_v6.py").write_text("# old\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_delete_stale_update_keeps_both_keys(self):
        result = erp_upgrade.apply_update(self.install, self.package, delete_stale=True)
        self.assertEqual(self.backup_key.read_text(encoding="utf-8"), "backup-key-text\n")
        self.assertEqual(self.field_key.read_text(encoding="utf-8"), "field-key-text\n")
        self.assertNotIn("backend/keys/backup_encryption.key", result["deleted"])
        self.assertNotIn("backend/keys/field_encryption.key", result["deleted"])
        self.assertFalse((self.install / "backend" / "module_removed_in_v6.py").exists())

    def test_keys_not_overwritten_by_package_copy(self):
        # حزمة جديدة فيها ملف بنفس الاسم لا يجوز أن يطمس المفتاح القائم.
        (self.package / "backend" / "keys").mkdir(parents=True, exist_ok=True)
        (self.package / "backend" / "keys" / "backup_encryption.key").write_text("from-package\n", encoding="utf-8")
        erp_upgrade.apply_update(self.install, self.package, delete_stale=True)
        self.assertEqual(self.backup_key.read_text(encoding="utf-8"), "backup-key-text\n")

    def test_snapshot_does_not_carry_keys(self):
        # اللقطة للكود و.env والترخيص: لا تنسخ مفاتيح ولا تلمسها.
        versions = Path(self.tmp.name) / "versions"
        result = erp_upgrade.snapshot(self.install, versions, keep=3)
        tree = Path(result["snapshot"]) / "install"
        self.assertFalse((tree / "backend" / "keys").exists())
        self.assertTrue(self.backup_key.is_file())

    def test_rollback_does_not_remove_keys(self):
        versions = Path(self.tmp.name) / "versions"
        snap = erp_upgrade.snapshot(self.install, versions, keep=3)
        erp_upgrade.apply_update(self.install, self.package, delete_stale=True)
        erp_upgrade.restore(self.install, Path(snap["snapshot"]), delete_extras=True)
        self.assertTrue(self.backup_key.is_file())
        self.assertTrue(self.field_key.is_file())




class ToolkitSelfUpdateTests(unittest.TestCase):
    """الأداة الشغالة من جوه التثبيت: التحديث ما يلمسش tools/owner-toolkit.

    العيب اللي اتصحح (٢ يناير): التحديث كان ينسخ الأداة فوق نفسها وهي شغالة
    (WinError 32 على erp_upgrade.py)، والفشل في النص كان ممكن يشيل/يبدّل ملف
    المساعد نفسه فيصير الرجوع مستحيلًا («مساعد التحديث مفقود»).
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.install = make_source_install(base / "install", code="old")
        toolkit = self.install / "tools" / "owner-toolkit"
        (toolkit / "py").mkdir(parents=True)
        (toolkit / "lib").mkdir(parents=True)
        (toolkit / "py" / "erp_upgrade.py").write_text("# old helper\n", encoding="utf-8")
        (toolkit / "lib" / "Admrail-Upgrade.ps1").write_text("# old lib\n", encoding="utf-8")
        self.source = make_source_install(base / "package", version="v6", code="new")
        src_toolkit = self.source / "tools" / "owner-toolkit"
        (src_toolkit / "py").mkdir(parents=True)
        (src_toolkit / "lib").mkdir(parents=True)
        (src_toolkit / "py" / "erp_upgrade.py").write_text("# NEW helper\n", encoding="utf-8")
        (src_toolkit / "lib" / "Admrail-Upgrade.ps1").write_text("# NEW lib\n", encoding="utf-8")
        self.versions = base / "versions"

    def tearDown(self):
        self.tmp.cleanup()

    def test_toolkit_paths_are_treated_as_client_data(self):
        self.assertTrue(erp_upgrade._preserved(Path("tools/owner-toolkit/py/erp_upgrade.py")))
        self.assertTrue(erp_upgrade._preserved(Path("tools/owner-toolkit/lib/Admrail-Upgrade.ps1")))

    def test_update_does_not_touch_the_running_toolkit(self):
        report = erp_upgrade.apply_update(self.install, self.source, delete_stale=True)
        self.assertTrue(report.get("toolkit_untouched"))
        helper = self.install / "tools" / "owner-toolkit" / "py" / "erp_upgrade.py"
        lib = self.install / "tools" / "owner-toolkit" / "lib" / "Admrail-Upgrade.ps1"
        self.assertEqual(helper.read_text(encoding="utf-8"), "# old helper\n")
        self.assertEqual(lib.read_text(encoding="utf-8"), "# old lib\n")
        # الكود الجديد نفسه اتنسخ فعلًا — الاستثناء على الأداة بس.
        self.assertIn("new", (self.install / "backend" / "settings.py").read_text(encoding="utf-8"))

    def test_restore_works_after_a_copy_failure_in_the_middle(self):
        snap = erp_upgrade.snapshot(self.install, self.versions, keep=1, label="قبل التحديث")
        original = erp_upgrade._copy_file
        calls = {"n": 0}

        def flaky(source, target):
            calls["n"] += 1
            if calls["n"] >= 1:
                raise OSError(32, "العملية غير ممكنة لأن الملف مشغول بعملية أخرى")
            return original(source, target)

        erp_upgrade._copy_file = flaky
        try:
            with self.assertRaises(erp_upgrade.UpgradeError):
                erp_upgrade.apply_update(self.install, self.source)
        finally:
            erp_upgrade._copy_file = original
        # الرجوع لازم يشتغل من اللقطة، والمساعد مش محتاج أي ملف جوّه الأداة.
        report = erp_upgrade.recover(self.install, Path(snap["snapshot"]))
        self.assertEqual(report["state"], "recovered")
        self.assertIn("old", (self.install / "backend" / "settings.py").read_text(encoding="utf-8"))
        self.assertTrue((self.install / "tools" / "owner-toolkit" / "py" / "erp_upgrade.py").is_file())


class SnapshotAtomicityTests(unittest.TestCase):
    """لقطة الإصدار ما تبقاش موجودة ناقصة أبدًا.

    العيب اللي اتصحح (٢ يناير): نسخ ملف مشغول أثناء إنشاء اللقطة كان يسيب
    مجلد لقطة بلا محتوى كامل، فالرجوع يقول «لقطة الإصدار غير صالحة» بعد فشل
    التحديث — أي إن اللقطة الوحيدة المتاحة ناقصة وقت الحاجة لها.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.install = make_source_install(base / "install", code="old")
        self.versions = base / "versions"

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_failed_snapshot_leaves_no_snapshot_folder(self):
        original = erp_upgrade._copy_file
        calls = {"n": 0}

        def flaky(source, target):
            calls["n"] += 1
            if calls["n"] == 2:
                raise OSError(32, "الملف مشغول بعملية أخرى")
            return original(source, target)

        erp_upgrade._copy_file = flaky
        try:
            with self.assertRaises(OSError):
                erp_upgrade.snapshot(self.install, self.versions, keep=3)
        finally:
            erp_upgrade._copy_file = original
        leftovers = [p.name for p in self.versions.iterdir()] if self.versions.exists() else []
        self.assertEqual(leftovers, [], f"فضلت مجلدات لقطة ناقصة: {leftovers}")

    def test_a_complete_snapshot_is_named_and_restorable(self):
        snap = erp_upgrade.snapshot(self.install, self.versions, keep=3)
        target = Path(snap["snapshot"])
        self.assertTrue(target.is_dir())
        self.assertTrue((target / "install" / "backend" / "manage.py").is_file())
        self.assertFalse(list(self.versions.glob("*.partial")), "مجلد .partial فضل بعد نجاح اللقطة")
        (self.install / "backend" / "settings.py").write_text("# broken\n", encoding="utf-8")
        erp_upgrade.restore(self.install, target)
        self.assertIn("old", (self.install / "backend" / "settings.py").read_text(encoding="utf-8"))

    def test_restore_refuses_an_incomplete_snapshot_with_a_clear_message(self):
        target = self.versions / "20260101-000000"
        (target / "install").mkdir(parents=True)
        with self.assertRaises(erp_upgrade.UpgradeError) as caught:
            erp_upgrade.restore(self.install, target)
        self.assertIn("ناقصة", str(caught.exception))




class ForcedReupdateTests(unittest.TestCase):
    """إعادة تحديث كاملة بعد فشل نصّي: تنسخ كل الملفات وتكمّل.

    العيب اللي اتصحح (٢ يناير): بعد فشل في النص، سجل التحديث المفتوح كان
    يمنع أي محاولة تانية، والرجوع كان مستحيلًا لأن اللقطة ناقصة — فيقف
    المستخدم بين حاجزين. الآن `force` يسجّل المحاولة القديمة كـsuperseded
    ويعيد نسخ كل الملفات (بلا اختصار «غير متغير») ويكمل ترحيلات وبناء.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.install = make_source_install(base / "install", code="old")
        self.source = make_source_install(base / "package", version="v6", code="new")
        self.versions = base / "versions"

    def tearDown(self):
        self.tmp.cleanup()

    def test_open_journal_blocks_a_plain_update(self):
        erp_upgrade._write_journal(
            self.install, {"state": "in-progress", "started_at": "2026-12-20T10:00:00"}
        )
        with self.assertRaises(erp_upgrade.UpgradeError) as caught:
            erp_upgrade.apply_update(self.install, self.source)
        self.assertIn("انقطع", str(caught.exception))

    def test_force_reupdate_completes_and_copies_every_file(self):
        erp_upgrade._write_journal(
            self.install, {"state": "in-progress", "started_at": "2026-12-20T10:00:00"}
        )
        # نص الكود اتنسخ في محاولة فاشلة: ملف واحد جديد والباقي قديم.
        (self.install / "backend" / "settings.py").write_text("# half copied\n", encoding="utf-8")
        report = erp_upgrade.apply_update(self.install, self.source, force=True)
        self.assertGreater(report["copied"], 0)
        self.assertEqual(report["unchanged"], 0, "الإعادة الكاملة ما تختصرش ملفات بحجة إنها متغيرة")
        self.assertIn("new", (self.install / "backend" / "settings.py").read_text(encoding="utf-8"))
        self.assertIn("readme new", (self.install / "README.md").read_text(encoding="utf-8"))
        journal = erp_upgrade.read_journal(self.install)
        self.assertEqual(journal["state"], "done")


if __name__ == "__main__":
    unittest.main(verbosity=2)
