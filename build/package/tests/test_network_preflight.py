# -*- coding: utf-8 -*-
"""فحص ثابت للفحص المسبق للشبكة والمنافذ في مثبّت العميل (البند ٣٧).

العطل الأصلي: التثبيت يمشي كاملًا ثم ينتهي ببرنامج لا يفتح، لأن المنفذ محتجز
(IIS/HTTP.sys) أو PostgreSQL لا يعمل — بلا تشخيص. المطلوب: فحص قبل أي تغيير،
ورسالة تقول من يحتل المنفذ وكيف يُحل.
"""

import pathlib
import re
import unittest

TEMPLATES = pathlib.Path(__file__).resolve().parents[1] / "templates"
INSTALLER = TEMPLATES / "install-admrail.ps1"


def text():
    return INSTALLER.read_bytes().decode("utf-8-sig")


class NetworkPreflightTests(unittest.TestCase):
    def test_helpers_exist(self):
        t = text()
        for fn in ("Get-PortOwner", "Test-TcpPort", "Get-DatabaseEndpoint", "Test-Preflight"):
            with self.subTest(function=fn):
                self.assertRegex(t, r"(?m)^function\s+%s\b" % re.escape(fn))

    def test_preflight_runs_before_any_change(self):
        t = text()
        preflight = t.index("Test-Preflight -AppPort")
        migrate = t.index("migrate")
        self.assertLess(preflight, migrate, "الفحص المسبق لازم يسبق migrate — التثبيت لا يبدأ قبل أن يمر")

    def test_busy_port_names_the_owner_and_http_sys(self):
        t = text()
        self.assertIn("HTTP.sys", t, "لازم تشخيص خاص لـ IIS/HTTP.sys على المنفذ")
        self.assertIn("IIS Manager", t, "لازم خطوة عملية: أوقف الموقع من IIS أو غيّر المنفذ")
        self.assertIn("install-answer.ini", t)
        # المنفذ المشغول يوقف التثبيت برسالة، لا مجرد تنبيه في النهاية
        self.assertRegex(t, r'if \(\$owner -eq "System"\) \{\s*Fail')

    def test_reinstall_while_running_is_not_a_hard_failure(self):
        """إعادة التثبيت فوق نسخة تعمل: المنفذ مشغول بالبرنامج نفسه — تنبيه ومتابعة."""
        t = text()
        self.assertIn("[switch]$AllowBusyPort", t)
        self.assertIn("-AllowBusyPort:$envExists", t, "السماح بالمنفذ المشغول مرتبط بوجود .env (نسخة مثبّتة سابقًا)")
        self.assertRegex(t, r"\$owner -and \$AllowBusyPort")

    def test_database_reachability_is_checked_with_short_timeout(self):
        t = text()
        self.assertIn("ConnectAsync", t)
        self.assertRegex(t, r"task\.Wait\(\s*\d+\s*\)", "لازم مهلة محددة لا انتظار مفتوح")
        self.assertIn("postgres", t.lower())
        self.assertIn("postgresql://user:pass@host:port/db", t, "لو الصيغة غير مفهومة: تنبيه وتخطٍّ، لا فشل")

    def test_default_database_port_is_5432(self):
        t = text()
        self.assertRegex(t, r"\$port = 5432")

    def test_no_infinite_wait(self):
        t = text()
        self.assertNotRegex(t, r"while\s*\(\s*\$true\s*\)")


if __name__ == "__main__":
    unittest.main(verbosity=2)
