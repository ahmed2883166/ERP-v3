# -*- coding: utf-8 -*-
"""بصمة الحزمة: تُكتب عند البناء، ويفحصها العميل بلا Python.

البند ٤٠: لا بصمة تحقق للحزمة. لا يوجد توقيع رقمي (شهادة مدفوعة)، فالبصمة هي
ما يثبت أن الملفات التي وصلت العميل هي نفسها التي أرسلها المورّد.
"""

import pathlib
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

import verify_package  # noqa: E402

TEMPLATES = HERE / "templates"


class FingerprintTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        for name, content in (
            ("backend/erp-backend.exe", b"exe"),
            ("frontend/dist/index.html", b"<html></html>"),
            ("README-AR.txt", b"readme"),
        ):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)

    def test_write_then_check_is_clean(self):
        target = verify_package.write_fingerprint(self.root)
        self.assertTrue(target.is_file())
        self.assertEqual(verify_package.check_fingerprint(self.root), [])
        self.assertEqual(len(verify_package.read_fingerprint(self.root)), 3)

    def test_fingerprint_file_excludes_itself(self):
        verify_package.write_fingerprint(self.root)
        digests = verify_package.compute_fingerprint(self.root)
        self.assertNotIn(verify_package.FINGERPRINT_NAME, digests)
        # إعادة الكتابة لا تغيّر المحتوى (لا بصمة للبصمة)
        first = (self.root / verify_package.FINGERPRINT_NAME).read_bytes()
        verify_package.write_fingerprint(self.root)
        self.assertEqual(first, (self.root / verify_package.FINGERPRINT_NAME).read_bytes())

    def test_changed_file_is_reported(self):
        verify_package.write_fingerprint(self.root)
        (self.root / "README-AR.txt").write_bytes(b"readme tampered")
        problems = verify_package.check_fingerprint(self.root)
        self.assertTrue(any("تغيّر بعد البصمة" in p and "README-AR.txt" in p for p in problems), problems)

    def test_added_file_is_reported(self):
        verify_package.write_fingerprint(self.root)
        (self.root / "extra.bin").write_bytes(b"new")
        problems = verify_package.check_fingerprint(self.root)
        self.assertTrue(any("ملف غير موجود في البصمة" in p and "extra.bin" in p for p in problems), problems)

    def test_missing_file_is_reported(self):
        verify_package.write_fingerprint(self.root)
        (self.root / "README-AR.txt").unlink()
        problems = verify_package.check_fingerprint(self.root)
        self.assertTrue(any("مفقود من الحزمة" in p for p in problems), problems)

    def test_cli_exit_codes(self):
        verify_package.write_fingerprint(self.root)
        self.assertEqual(verify_package.main(["--dir", str(self.root), "--check-fingerprint"]), 0)
        (self.root / "README-AR.txt").write_bytes(b"changed")
        self.assertEqual(verify_package.main(["--dir", str(self.root), "--check-fingerprint"]), 1)

    def test_cli_without_fingerprint_reports_absence(self):
        self.assertEqual(verify_package.main(["--dir", str(self.root), "--check-fingerprint"]), 2)


class ClientCheckScriptTests(unittest.TestCase):
    """أداة العميل نفسها: PowerShell بلا Python."""

    def test_scripts_are_shipped_templates(self):
        for name in ("Check-Package.ps1", "Check-Package.cmd"):
            with self.subTest(file=name):
                self.assertTrue((TEMPLATES / name).is_file(), "%s مفقود في القوالب" % name)

    def test_ps1_has_bom_and_arabic(self):
        raw = (TEMPLATES / "Check-Package.ps1").read_bytes()
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"), "PowerShell 5.1 يحتاج BOM لقراءة العربي")
        text = raw.decode("utf-8-sig")
        self.assertIn("Get-FileHash", text)
        self.assertIn("PACKAGE-FINGERPRINT.txt", text)
        self.assertIn("فحص بصمة الحزمة", text)

    def test_ps1_excludes_its_own_fingerprint_file(self):
        text = (TEMPLATES / "Check-Package.ps1").read_bytes().decode("utf-8-sig")
        self.assertIn("Where-Object { $_.FullName -ne", text, "لو حسب السكربت بصمة ملف البصمة نفسه لما طابقت أبدًا")

    def test_cmd_has_no_bom_and_sets_code_page(self):
        raw = (TEMPLATES / "Check-Package.cmd").read_bytes()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), "BOM يفسد أول سطر في .cmd")
        self.assertTrue(all(byte < 128 for byte in raw), "ملف .cmd يبقى ASCII")
        self.assertIn("chcp 65001", raw.decode("ascii").lower())

    def test_builder_copies_the_client_checker(self):
        text = (HERE / "package_client.py").read_text(encoding="utf-8")
        self.assertIn('"Check-Package.cmd"', text)
        self.assertIn('"Check-Package.ps1"', text)
        self.assertIn("write_fingerprint", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
