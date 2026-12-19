# -*- coding: utf-8 -*-
"""فحص ثابت لترميز وعرض شاشة أداة المالك (Admrail-Console.ps1).

العطل الذي ظهر عند المالك: العربي في نافذة الأوامر يظهر مبعوجًا أو معكوسًا.
الأسباب المحتملة أربعة، وهذا الفحص يثبّت أيها مُغطّى في الملفات:

1. صفحة ترميز النافذة ليست UTF-8        -> Owner-Toolkit-Console.cmd يعمل chcp 65001
2. ترميز خرج PowerShell غير مضبوط        -> Admrail-Console.ps1 يضبط Console.OutputEncoding
3. خط/تشكيل النافذة القديمة لا يعرض العربي -> إعادة التشغيل في Windows Terminal + تنبيه
4. الملف مكتوب بترميز قديم               -> UTF-8 مع BOM لكل .ps1 فيه عربي

هذه فحوص نصية تعمل على أي نظام؛ التشغيل الفعلي على ويندوز يحتاج جهاز ويندوز.
"""
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
CONSOLE = ROOT / "Admrail-Console.ps1"
LAUNCHER = ROOT / "Owner-Toolkit-Console.cmd"
GUI_LAUNCHER = ROOT / "Start-Owner-Toolkit.cmd"


def read_ps1(path):
    """يقرأ الملف كما يقرأه Windows PowerShell: UTF-8 مع BOM."""
    raw = path.read_bytes()
    return raw, raw.decode("utf-8-sig")


class ConsoleEncodingTests(unittest.TestCase):
    def test_console_script_is_utf8_with_bom(self):
        raw, _ = read_ps1(CONSOLE)
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"),
                        "Admrail-Console.ps1 يحتاج BOM وإلا قرأه PowerShell 5.1 بترميز ANSI")

    def test_console_script_sets_net_output_encoding(self):
        _, text = read_ps1(CONSOLE)
        self.assertIn("[Console]::OutputEncoding", text,
                      "بدون ضبط Console.OutputEncoding يكتب .NET بترميز صفحة الترميز وقت الإقلاع")
        self.assertRegex(text, r"UTF8Encoding\(\s*\$?false\s*\)",
                         "يجب UTF8Encoding($false) بلا BOM في الخرج")
        self.assertIn("$OutputEncoding", text,
                      "يجب ضبط $OutputEncoding أيضًا لأنابيب PowerShell")

    def test_console_script_sets_input_encoding(self):
        _, text = read_ps1(CONSOLE)
        self.assertIn("[Console]::InputEncoding", text,
                      "إدخال العربي (أسماء، ملاحظات) يحتاج InputEncoding=UTF8")

    def test_console_prefers_windows_terminal(self):
        _, text = read_ps1(CONSOLE)
        self.assertIn("WT_SESSION", text, "يجب كشف Windows Terminal بـ WT_SESSION")
        self.assertIn("wt.exe", text, "يجب تشغيل الأداة داخل Windows Terminal عند توفره")
        # منع حلقة إعادة التشغيل: المعامل يُمرَّر في التشغيل الجديد
        self.assertRegex(text, r"(?s)param\(.*?\[switch\]\s*\$NoRelaunch")
        self.assertIn('"-NoRelaunch"', text,
                      "التشغيل الجديد داخل Windows Terminal يجب أن يمرّر -NoRelaunch")

    def test_relaunch_failure_falls_back_instead_of_looping(self):
        """wt.exe موجود لكن التشغيل فشل: لا حلقة، ولا نافذة فارغة، ونكمل هنا."""
        _, text = read_ps1(CONSOLE)
        # التشغيل الجديد يعلن جاهزيته بملف إشارة، والأصل ينتظره قبل أن يغلق نفسه.
        self.assertRegex(text, r"\[string\]\$ReadyMarker")
        self.assertIn("Set-Content -LiteralPath $ReadyMarker", text)
        self.assertRegex(text, r"Test-Path -LiteralPath \$marker")
        # الانتظار محدود بعدد محاولات، لا حلقة مفتوحة.
        self.assertRegex(text, r"for \(\$i = 0; \$i -lt \d+; \$i\+\+\)")
        self.assertNotRegex(text, r"while \(\$true\)")
        # عند الفشل: رسالة صريحة ثم المتابعة، لا exit قبل التنبيه.
        fail_line = text.index("تعذّر فتح Windows Terminal")
        notice = text.index("لا تعرض الحروف العربية موصولة")
        self.assertLess(fail_line, notice, "رسالة فشل Windows Terminal تسبق التنبيه")
        self.assertNotIn("exit 0", text[fail_line:notice],
                         "لا يجوز الخروج بعد فشل التشغيل — نكمل في النافذة الحالية")

    def test_console_says_plainly_when_arabic_cannot_render(self):
        _, text = read_ps1(CONSOLE)
        self.assertIn("Start-Owner-Toolkit.cmd", text,
                      "عند غياب Windows Terminal يجب توجيه المالك للواجهة الرسومية صراحةً")
        self.assertIn("لا تعرض الحروف العربية", text,
                      "يجب قول الحقيقة: نافذة الأوامر القديمة لا تعرض العربي موصولًا")

    def test_console_still_defines_its_menu_flow(self):
        """التغيير في الرأس فقط: بقية الأداة كما هي."""
        _, text = read_ps1(CONSOLE)
        for name in ("Write-Line", "Connect-AdminConsole", "Update-ConsoleRole"):
            self.assertRegex(text, r"(?m)^function\s+%s\b" % re.escape(name))

    def test_launcher_sets_code_page_and_has_no_bom(self):
        raw, text = read_ps1(LAUNCHER)
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"),
                         "ملف .cmd بترميز BOM يفسد أول سطر (@echo off)")
        self.assertIn("chcp 65001", text.lower(), "لازم صفحة ترميز UTF-8 قبل تشغيل PowerShell")
        self.assertIn("Admrail-Console.ps1", text)

    def test_gui_launcher_exists_as_the_fallback(self):
        self.assertTrue(GUI_LAUNCHER.is_file(),
                        "التوجيه البديل عند فشل عرض العربي هو الواجهة الرسومية")

    def test_console_does_not_translate_to_english(self):
        """قاعدة المالك: لا نترجم الشاشة للإنجليزي كحل بديل."""
        _, text = read_ps1(CONSOLE)
        self.assertIn("اختر", text, "قائمة الأداة تبقى عربية")


if __name__ == "__main__":
    unittest.main(verbosity=2)
