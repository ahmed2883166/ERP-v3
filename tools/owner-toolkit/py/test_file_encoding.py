#!/usr/bin/env python3
"""ترميز ملفات ويندوز: BOM للنصوص العربية، وCRLF لملفات الأوامر.

PowerShell 5.1 يقرأ `.ps1` بلا BOM بترميز النظام (ANSI)، فالنص العربي يتشوّه
ويُفسد المسارات والرسائل. و`cmd.exe` مع سطر LF فقط قد يقرأ الأمر ناقصًا.
الفحص هنا يمنع رجوع المشكلة بصمت.

التشغيل:
    python tools/owner-toolkit/py/test_file_encoding.py
"""

from __future__ import annotations

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SKIP_DIRS = {"node_modules", ".git", ".venv", "dist-package", "frontend/dist"}


def _files(suffix: str):
    for path in ROOT.rglob(f"*{suffix}"):
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.is_file():
            yield path


def _has_arabic(text: str) -> bool:
    return any("\u0600" <= char <= "\u06ff" for char in text)


class EncodingTests(unittest.TestCase):
    def test_arabic_scripts_have_utf8_bom(self):
        missing = []
        for path in _files(".ps1"):
            raw = path.read_bytes()
            if not _has_arabic(raw.decode("utf-8-sig")):
                continue
            if not raw.startswith(b"\xef\xbb\xbf"):
                missing.append(str(path.relative_to(ROOT)))
        self.assertEqual(missing, [], "ملفات .ps1 عربية بلا BOM تتشوه على PowerShell 5.1")

    def test_command_files_use_crlf(self):
        broken = []
        for suffix in (".cmd", ".bat"):
            for path in _files(suffix):
                raw = path.read_bytes()
                if raw.count(b"\n") != raw.count(b"\r\n"):
                    broken.append(str(path.relative_to(ROOT)))
        self.assertEqual(broken, [], "ملفات الأوامر لازم تكون CRLF")

    def test_command_files_have_no_bom(self):
        """`cmd.exe` يقرأ BOM في أول سطر كأمر — فيفشل الملف."""
        broken = []
        for suffix in (".cmd", ".bat"):
            for path in _files(suffix):
                if path.read_bytes().startswith(b"\xef\xbb\xbf"):
                    broken.append(str(path.relative_to(ROOT)))
        self.assertEqual(broken, [], "ملفات الأوامر لا تحمل BOM")

    def test_shell_scripts_have_no_bom(self):
        """`#!/bin/sh` بعد BOM لا يُنفَّذ على لينكس."""
        broken = []
        for path in _files(".sh"):
            if path.read_bytes().startswith(b"\xef\xbb\xbf"):
                broken.append(str(path.relative_to(ROOT)))
        self.assertEqual(broken, [], "سكربتات .sh لا تحمل BOM")

    def test_no_replacement_characters(self):
        damaged = []
        for suffix in (".ps1", ".cmd", ".bat", ".md"):
            for path in _files(suffix):
                try:
                    text = path.read_bytes().decode("utf-8-sig")
                except UnicodeDecodeError:
                    damaged.append(f"{path.relative_to(ROOT)} (ليس UTF-8)")
                    continue
                if "\ufffd" in text:
                    damaged.append(str(path.relative_to(ROOT)))
        self.assertEqual(damaged, [], "ملفات فيها نص تالف")


if __name__ == "__main__":
    unittest.main(verbosity=2)
