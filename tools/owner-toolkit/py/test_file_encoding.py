#!/usr/bin/env python3
"""ترميز ملفات ويندوز: BOM للنصوص العربية، وCRLF لملفات الأوامر — وتفسيرها.

PowerShell 5.1 يقرأ `.ps1` بلا BOM بترميز النظام (ANSI)، فالنص العربي يتشوّه
ويُفسد المسارات والرسائل. و`cmd.exe` مع سطر LF فقط قد يقرأ الأمر ناقصًا.
الفحص هنا يمنع رجوع المشكلة بصمت.

والترميز السليم مش كفاية: ملف ممكن يكون UTF-8 بـBOM ومش بيتفسر — قوس `}`
ناقص، أو `$var:` بيتقري كمتغيّر بـscope، أو `\"` جوه نص مزدوج. PowerShell
بيوقف عند أول خطأ Parse قبل ما ينفّذ سطر واحد، فالسكربت «موجود وسليم الترميز»
وهو ميت. حصل فعلًا: مثبّت حزمة العميل (‎#418) وباني حزمة أداة المالك. الفحص
الأخير بيسأل محلّل PowerShell نفسه عن كل ملف.

التشغيل:
    python tools/owner-toolkit/py/test_file_encoding.py
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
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


# ---------------------------------------------------------------------------
# التفسير: محلّل PowerShell نفسه هو الحكم — أي فحص نصي بديل هيكرر قواعده ويغلط.

# المسارات تتنقل في ملف مش على سطر الأوامر: سطر ويندوز محدود الطول، والقايمة
# بتكبر مع المستودع.
PARSER_SCRIPT = r"""
try { [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false) } catch { }
$bad = 0
foreach ($path in (Get-Content -LiteralPath $env:ERP_PS_LIST -Encoding UTF8)) {
    if (-not $path) { continue }
    $tokens = $null
    $errors = $null
    [System.Management.Automation.Language.Parser]::ParseFile($path, [ref]$tokens, [ref]$errors) | Out-Null
    foreach ($item in $errors) {
        $bad++
        Write-Output ($path + ":" + $item.Extent.StartLineNumber + ": " + $item.Message)
    }
}
exit $bad
"""


def _powershell() -> str:
    """pwsh (7) أو powershell (5.1) — اللي موجود."""
    for name in ("pwsh", "powershell"):
        found = shutil.which(name)
        if found:
            return found
    return ""


class ScriptSyntaxTests(unittest.TestCase):
    def test_every_powershell_file_parses(self):
        """كل `.ps1`/`.psm1` في المستودع بيتفسر بلا أخطاء Parse."""
        shell = _powershell()
        if not shell:
            self.skipTest(
                "مفيش PowerShell على هذا الجهاز — الفحص بيتشغّل في CI "
                "(ubuntu-latest عليه pwsh، ورنرات ويندوز عليها powershell)."
            )
        files = [str(path) for suffix in (".ps1", ".psm1") for path in _files(suffix)]
        self.assertTrue(files, "مفيش ملفات PowerShell في المستودع؟")
        with tempfile.TemporaryDirectory() as tmp:
            listing = Path(tmp) / "powershell-files.txt"
            listing.write_text("\n".join(files), encoding="utf-8")
            environment = dict(os.environ, ERP_PS_LIST=str(listing))
            result = subprocess.run(
                [shell, "-NoProfile", "-NonInteractive", "-Command", PARSER_SCRIPT],
                capture_output=True,
                env=environment,
                check=False,
            )
        output = result.stdout.decode("utf-8", errors="replace")
        problems = [line for line in output.splitlines() if line.strip()]
        self.assertEqual(
            result.returncode,
            0,
            "ملفات PowerShell مش بتتفسر (PowerShell بيوقف قبل أول سطر):\n" + "\n".join(problems),
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
