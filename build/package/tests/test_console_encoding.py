# -*- coding: utf-8 -*-
"""فحص ثابت: كل سكربت يُشغَّل في نافذة أوامر ويطبع عربيًا يضبط ترميز الطرفية.

العطل: نافذة الأوامر على ويندوز تعمل بصفحة ترميز غير UTF-8 (1256/437/936)،
و.NET يكتب بترميز الصفحة وقت الإقلاع. النتيجة عربي مبعوج عند العميل.
العلاج: Console.OutputEncoding = UTF8 في رأس السكربت.
"""

import pathlib
import re
import unittest

TEMPLATES = pathlib.Path(__file__).resolve().parents[1] / "templates"
ARABIC = re.compile(r"[\u0600-\u06FF]")
# السكربتات التي تُشغَّل في نافذة أوامر وتطبع رسائل للمستخدم.
CONSOLE_SCRIPTS = ["install-admrail.ps1", "start-admrail.ps1"]


class ConsoleEncodingTests(unittest.TestCase):
    def test_shipped_console_scripts_set_output_encoding(self):
        for name in CONSOLE_SCRIPTS:
            with self.subTest(script=name):
                path = TEMPLATES / name
                self.assertTrue(path.is_file(), "%s مفقود في القالب" % name)
                text = path.read_bytes().decode("utf-8-sig")
                self.assertTrue(ARABIC.search(text), "%s لا يطبع عربيًا؟" % name)
                self.assertIn("[Console]::OutputEncoding", text, "%s يطبع عربيًا بلا ضبط ترميز الطرفية" % name)
                self.assertRegex(
                    text, r"UTF8Encoding|\[System\.Text\.Encoding\]::UTF8", "%s يحتاج UTF8 صريحًا لا ترميز النظام" % name
                )
                # يبقى صامتًا عند الفشل: التثبيت لا يتوقف لأن الكونسول رفض الضبط.
                self.assertRegex(text, r"try\s*\{[^}]*\[Console\]::OutputEncoding")

    def test_scripts_keep_utf8_bom(self):
        """PowerShell 5.1 يقرأ .ps1 بلا BOM بترميز ANSI فتفسد النصوص العربية."""
        for name in CONSOLE_SCRIPTS:
            with self.subTest(script=name):
                raw = (TEMPLATES / name).read_bytes()
                self.assertTrue(raw.startswith(b"\xef\xbb\xbf"), "%s يحتاج BOM" % name)

    def test_installer_does_not_relaunch_a_terminal(self):
        """المثبّت يعمل بلا تفاعل (CI/سكربت) — لا إعادة تشغيل في Windows Terminal."""
        text = (TEMPLATES / "install-admrail.ps1").read_bytes().decode("utf-8-sig")
        self.assertNotIn("wt.exe", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
