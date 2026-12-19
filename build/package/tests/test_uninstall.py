# -*- coding: utf-8 -*-
"""إلغاء التثبيت (البند ٣٦): البرنامج يُزال، والبيانات لا تُمس إلا بطلب صريح.

القواعد التي يفحصها هذا الملف:
- الإلغاء الافتراضي لا يحذف قاعدة البيانات ولا النسخ الاحتياطية ولا الترخيص ولا .env.
- حذف قاعدة البيانات خيار منفصل، يُطلب بكتابة اسم قاعدة البيانات نفسه.
- لا حذف بلا نسخة احتياطية مقروءة، ولا حذف في وضع صامت.
- مهمة النسخ المجدولة وقاعدة جدار الحماية تُزالان مع البرنامج.
"""

import pathlib
import unittest

TEMPLATES = pathlib.Path(__file__).resolve().parents[1] / "templates"
PS1 = TEMPLATES / "uninstall-admrail.ps1"
CMD = TEMPLATES / "Uninstall-Admrail.cmd"


def text():
    return PS1.read_bytes().decode("utf-8-sig")


class UninstallScriptTests(unittest.TestCase):
    def test_ps1_has_bom_and_arabic(self):
        raw = PS1.read_bytes()
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"), "PowerShell 5.1 يقرأ العربي بلا BOM خطأ")
        body = raw.decode("utf-8-sig")
        self.assertIn("إلغاء تثبيت", body)
        self.assertIn("[Console]::OutputEncoding", body)

    def test_cmd_launcher_is_ascii_without_bom(self):
        raw = CMD.read_bytes()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))
        self.assertTrue(all(byte < 128 for byte in raw))
        self.assertIn("chcp 65001", raw.decode("ascii").lower())
        self.assertIn("uninstall-admrail.ps1", raw.decode("ascii"))

    def test_default_path_never_touches_the_database(self):
        body = text()
        self.assertIn("if ($DropDatabase) {", body)
        # كل ما يحذف بيانات يقع داخل الفرع الصريح فقط
        drop_index = body.index("DROP DATABASE")
        branch = body.index("if ($DropDatabase) {")
        self.assertGreater(drop_index, branch, "حذف القاعدة لازم يكون داخل -DropDatabase فقط")

    def test_destructive_step_requires_the_database_name(self):
        body = text()
        self.assertIn("اكتب اسم قاعدة البيانات نفسه", body)
        self.assertRegex(body, r"if \(\$typed -ne \$database\.Database\)")
        self.assertIn("البيانات ستضيع نهائيًا", body)
        self.assertIn("الطريق الوحيد للرجوع", body)

    def test_refuses_without_a_readable_backup(self):
        body = text()
        self.assertIn("Test-BackupExists", body)
        # الفحص يسبق أي إزالة: قبل إيقاف البرنامج وقبل حذف الملفات
        check = body.index("if ($DropDatabase -and -not (Test-BackupExists $backupDir))")
        self.assertLess(check, body.index("# ---------- 1) إيقاف البرنامج"))
        self.assertLess(check, body.index("Remove-Item -LiteralPath $item.FullName"))

    def test_silent_drop_is_refused(self):
        body = text()
        self.assertIn("if ($DropDatabase -and $Silent) {", body)
        self.assertIn("لا يمكن حذف قاعدة البيانات بلا تأكيد مكتوب", body)

    def test_never_deletes_backups_license_or_env(self):
        body = text()
        keep = body[body.index("$keep = @(") : body.index("$removed = 0")]
        for kept in ('"backups"', '"license"', '".env"'):
            self.assertIn(kept, keep, "%s لازم يكون في قائمة ما يبقى" % kept)
        # لا حذف مباشر لمجلد النسخ أو الترخيص أو ملف .env في أي مكان
        for forbidden in (
            "Remove-Item -LiteralPath $backupDir",
            "Remove-Item -LiteralPath $licenseDir",
            "Remove-Item -LiteralPath $envPath",
        ):
            self.assertNotIn(forbidden, body)

    def test_removes_scheduled_task_and_firewall_rule(self):
        body = text()
        self.assertIn('$TaskName = "ERP-v3 Scheduled Backups"', body)
        self.assertIn("Unregister-ScheduledTask", body)
        self.assertIn('"ERP-v3 (TCP " + $port + ")"', body)
        self.assertIn("Remove-NetFirewallRule", body)
        # فشل الإزالة (صلاحية مدير) لا يُسكت: يقول الأمر الذي يُشغَّل يدويًا
        self.assertIn("شغّل كمسؤول", body)

    def test_no_infinite_wait_and_no_recursive_delete_of_root(self):
        body = text()
        self.assertNotRegex(body, r"while\s*\(\s*\$true\s*\)")
        self.assertNotIn("Remove-Item -LiteralPath $Root", body)

    def test_shipped_and_required_by_the_builder(self):
        client = (TEMPLATES.parent / "package_client.py").read_text(encoding="utf-8")
        self.assertIn('"Uninstall-Admrail.cmd"', client)
        self.assertIn('"uninstall-admrail.ps1"', client)
        verifier = (TEMPLATES.parent / "verify_package.py").read_text(encoding="utf-8")
        self.assertIn('("Uninstall-Admrail.cmd"', verifier)
        self.assertIn('("uninstall-admrail.ps1"', verifier)

    def test_install_page_documents_it(self):
        page = (TEMPLATES / "README-INSTALL-AR.txt").read_bytes().decode("utf-8-sig")
        self.assertIn("Uninstall-Admrail.cmd", page)
        self.assertIn("-DropDatabase", page)
        self.assertIn("down -v", page, "تحذير أحجام Docker مطلوب في صفحة التثبيت")


if __name__ == "__main__":
    unittest.main(verbosity=2)
