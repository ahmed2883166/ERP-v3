# -*- coding: utf-8 -*-
"""بوابة الترميز على مستوى الشجرة: لا سكربت يُشحن بترميز يسقط على ويندوز.

الحادثة: رن ويندوز `50324591123` على `e27b353` سقط في `install-admrail.ps1`
لأن الملف وصل بلا BOM، فقرأه PowerShell 5.1 بترميز النظام وسقط عند أول نص عربي.
البوابة القديمة كانت تفحص الحزمة وقت الفحص اليدوي فقط، وتتساهل مع .ps1 إنجليزي
بلا BOM. هنا تُفحص **مصادر** الحزمة نفسها، وكل ملف على حدة، بقواعد صارمة:

- .ps1 : UTF-8 مع BOM دائمًا.
- .cmd/.bat : ASCII بلا BOM (العربي يُطبع من PowerShell المجاور).
- .sh : بلا BOM.
"""

import pathlib
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parents[1]  # build/package
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))

import verify_package  # noqa: E402

SCAN_ROOTS = (HERE, REPO / "build" / "nuitka", REPO / "tools" / "owner-toolkit")
# ملفات جذرية ليست في الشجرة أعلاه لكنها تُشغَّل على ويندوز بنقرة مزدوجة.
EXTRA_SCRIPTS = (REPO / "run-lan.bat",)


def source_scripts():
    for root in SCAN_ROOTS:
        for path in sorted(root.rglob("*")):
            if path.is_file() and path.suffix.lower() in {".ps1", ".cmd", ".bat", ".sh"}:
                yield path
    for path in EXTRA_SCRIPTS:
        if path.is_file():
            yield path


class SourceTreeEncodingTests(unittest.TestCase):
    def test_every_powershell_file_has_a_bom(self):
        missing = []
        for path in source_scripts():
            if path.suffix.lower() != ".ps1":
                continue
            if not path.read_bytes().startswith(b"\xef\xbb\xbf"):
                missing.append(str(path.relative_to(REPO)))
        self.assertEqual(missing, [], "ملفات .ps1 بلا BOM: %s" % missing)

    def test_every_powershell_file_is_valid_utf8_after_bom(self):
        for path in source_scripts():
            if path.suffix.lower() != ".ps1":
                continue
            with self.subTest(file=str(path.relative_to(REPO))):
                path.read_bytes()[3:].decode("utf-8")

    def test_batch_files_are_ascii_without_bom(self):
        for path in source_scripts():
            if path.suffix.lower() not in {".cmd", ".bat"}:
                continue
            raw = path.read_bytes()
            with self.subTest(file=str(path.relative_to(REPO))):
                self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), "BOM يكسر أول سطر")
                self.assertTrue(all(byte < 128 for byte in raw), "العربي مكانه سكربت PowerShell")

    def test_shell_scripts_have_no_bom(self):
        for path in source_scripts():
            if path.suffix.lower() != ".sh":
                continue
            with self.subTest(file=str(path.relative_to(REPO))):
                self.assertFalse(path.read_bytes().startswith(b"\xef\xbb\xbf"))

    def test_the_shipped_templates_pass_the_gate(self):
        problems = verify_package.check_script_encoding(HERE / "templates")
        self.assertEqual(problems, [])


class GateRuleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)

    def _write(self, name, content):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def test_ps1_without_bom_fails_even_if_english(self):
        self._write("plain.ps1", b"Write-Host 'hello'")
        problems = verify_package.check_script_encoding(self.root)
        self.assertTrue(any("PowerShell" in p for p in problems), problems)

    def test_ps1_nested_deep_in_the_tree_is_checked(self):
        self._write("backend/tools/deep/helper.ps1", "Write-Host 'مرحبا'".encode("utf-8"))
        problems = verify_package.check_script_encoding(self.root)
        self.assertTrue(any("helper.ps1" in p for p in problems), problems)

    def test_batch_with_arabic_fails(self):
        self._write("run.cmd", "echo مرحبا\n".encode("utf-8"))
        problems = verify_package.check_script_encoding(self.root)
        self.assertTrue(any("دفعي" in p for p in problems), problems)

    def test_compliant_tree_passes(self):
        self._write("run.ps1", b"\xef\xbb\xbf" + "Write-Host 'مرحبا'".encode("utf-8"))
        self._write("run.cmd", b"@echo off\nchcp 65001 >nul\n")
        self._write("run.sh", b"#!/bin/bash\necho hi\n")
        self.assertEqual(verify_package.check_script_encoding(self.root), [])


class BuildGateTests(unittest.TestCase):
    def test_builder_refuses_to_ship_a_bad_encoding(self):
        """البوابة في البناء نفسه، لا في فحص يدوي يمكن نسيانه."""
        source = (HERE / "package_client.py").read_text(encoding="utf-8")
        self.assertIn("check_script_encoding(out)", source)
        self.assertIn("التجميع أُوقف: سكربت في الحزمة يُقرأ بترميز خطأ على ويندوز.", source)

    def test_builder_copies_every_launcher_it_validates(self):
        source = (HERE / "package_client.py").read_text(encoding="utf-8")
        for name in (
            "Start-Admrail.cmd",
            "start-admrail.ps1",
            "Install-Admrail.cmd",
            "install-admrail.ps1",
            "Check-Package.cmd",
            "Check-Package.ps1",
            "Uninstall-Admrail.cmd",
            "uninstall-admrail.ps1",
            "start-erp.sh",
        ):
            with self.subTest(file=name):
                self.assertIn('"%s"' % name, source)


if __name__ == "__main__":
    unittest.main(verbosity=2)
