#!/usr/bin/env python3
"""اختبارات حارس مجلد الحزمة: المسارات الخطرة تُرفض قبل أي مسح.

التشغيل:
    python build/package/test_guard.py
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import package_client  # noqa: E402


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)

    def refused(self, path: Path) -> bool:
        try:
            package_client.assert_output_path(path)
        except package_client.OutputPathError:
            return True
        return False

    def test_inside_repo_other_path_refused(self):
        """داخل المستودع: مسار واحد مسموح فقط (مخرج البناء الافتراضي)."""
        for relative in ("docs", "frontend/src", "dist-package/other", "dist-package"):
            with self.subTest(relative=relative):
                self.assertTrue(self.refused(package_client.ROOT / relative))

    def test_default_build_dir_allowed(self):
        allowed = package_client.ROOT / "dist-package" / "ERP-v3"
        self.assertEqual(package_client.assert_output_path(allowed), allowed.resolve())

    def test_drive_root_refused(self):
        self.assertTrue(self.refused(Path("/")))

    def test_home_refused(self):
        self.assertTrue(self.refused(Path.home()))

    def test_repo_root_refused(self):
        self.assertTrue(self.refused(package_client.ROOT))

    def test_ancestor_of_repo_refused(self):
        self.assertTrue(self.refused(package_client.ROOT.parent))

    def test_folder_with_backend_refused(self):
        target = self.base / "ERP-v3"
        (target / "backend").mkdir(parents=True)
        (target / "backend" / "manage.py").write_text("# manage", encoding="utf-8")
        self.assertTrue(self.refused(target))

    def test_folder_with_data_refused(self):
        target = self.base / "old"
        (target / "data" / "media").mkdir(parents=True)
        self.assertTrue(self.refused(target))

    def test_folder_with_env_refused(self):
        target = self.base / "old"
        target.mkdir()
        (target / ".env").write_text("SECRET_KEY=x", encoding="utf-8")
        self.assertTrue(self.refused(target))

    def test_folder_with_backups_refused(self):
        target = self.base / "old"
        (target / "backups").mkdir(parents=True)
        self.assertTrue(self.refused(target))

    def test_unknown_non_empty_folder_refused(self):
        target = self.base / "photos"
        target.mkdir()
        (target / "IMG_1.jpg").write_bytes(b"\xff\xd8")
        self.assertTrue(self.refused(target))

    def test_refused_folder_is_not_deleted(self):
        target = self.base / "old"
        (target / "data").mkdir(parents=True)
        keep = target / "data" / "invoice.pdf"
        keep.write_bytes(b"%PDF")
        self.assertTrue(self.refused(target))
        self.assertTrue(keep.is_file(), "المجلد اتمسح رغم الرفض")

    def test_empty_folder_allowed(self):
        target = self.base / "new-package"
        target.mkdir()
        self.assertEqual(package_client.assert_output_path(target), target.resolve())

    def test_missing_folder_allowed(self):
        target = self.base / "does-not-exist"
        self.assertEqual(package_client.assert_output_path(target), target.resolve())

    def test_previous_package_allowed(self):
        target = self.base / "ERP-v3"
        (target / "system").mkdir(parents=True)
        (target / "system" / "client.json").write_text("{}", encoding="utf-8")
        (target / "VERSION.txt").write_text("ERP-v3\n", encoding="utf-8")
        self.assertTrue(package_client.looks_like_package(target))
        self.assertEqual(package_client.assert_output_path(target), target.resolve())

    def test_unknown_folder_allowed_only_with_replace(self):
        target = self.base / "old"
        target.mkdir()
        (target / "notes.txt").write_text("x", encoding="utf-8")
        self.assertTrue(self.refused(target))
        self.assertEqual(package_client.assert_output_path(target, allow_replace=True), target.resolve())

    def test_data_markers_still_refused_with_replace(self):
        """--replace لا يفتح بابًا على مجلد فيه برنامج أو بيانات."""
        target = self.base / "old"
        (target / "backend").mkdir(parents=True)
        with self.assertRaises(package_client.OutputPathError):
            package_client.assert_output_path(target, allow_replace=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
