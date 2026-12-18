# -*- coding: utf-8 -*-
"""نظافة التثبيت: البوابة لا تُفتح من ملف العميل، والأسرار على القرص محمية.

البنود من المراجعة المستقلة:
١) `.env` ملك العميل: `LICENSE_ENFORCEMENT=off` أو `DEBUG=true` فيه لا يفتح
   البوابة — ملف التشغيل يضبط `ERP_CLIENT_PACKAGE=1` والكود يفرض الفحص.
٣) `.env` فيه أسرار: يُقيَّد بـicacls، و`install-answer.ini` (فيه كلمتا سر)
   يُحذف في آخر التثبيت.
٦) كلمة سر المدير تُفحص بقواعد الواجهة نفسها، ولا قيمة CHANGE_ME افتراضية.
"""

import pathlib
import sys
import unittest

HERE = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

import verify_package  # noqa: E402

TEMPLATES = HERE / "templates"


def installer():
    return (TEMPLATES / "install-admrail.ps1").read_bytes().decode("utf-8-sig")


def starter():
    return (TEMPLATES / "start-admrail.ps1").read_bytes().decode("utf-8-sig")


class ClientPackageGateTests(unittest.TestCase):
    def test_launchers_mark_the_run_as_a_client_package(self):
        for name, body in (("install-admrail.ps1", installer()), ("start-admrail.ps1", starter())):
            with self.subTest(script=name):
                self.assertIn('$env:ERP_CLIENT_PACKAGE = "1"', body)

    def test_gate_reads_the_marker(self):
        gate = (HERE.parents[1] / "backend" / "core" / "license_gate.py").read_text(encoding="utf-8")
        self.assertIn("ERP_CLIENT_PACKAGE", gate)
        self.assertIn("def client_package()", gate)

    def test_debug_is_not_a_skip_switch_anymore(self):
        gate = (HERE.parents[1] / "backend" / "core" / "license_gate.py").read_text(encoding="utf-8")
        skip = gate[gate.index("def skip_reason()") : gate.index("def license_file_path()")]
        self.assertNotIn('"debug"', skip, "DEBUG لم يبق مفتاح تخطي")

    def test_entitlements_enforced_in_a_client_package(self):
        ent = (HERE.parents[1] / "backend" / "core" / "entitlements.py").read_text(encoding="utf-8")
        body = ent[ent.index("def enforcement_on()") : ent.index("def _decode_key_text")]
        self.assertIn("client_package()", body)

    def test_env_check_refuses_an_off_switch(self):
        problems = verify_package.check_env({"LICENSE_ENFORCEMENT": "off", "DATABASE_URL": "postgresql://x@h/db"})
        self.assertTrue(any("LICENSE_ENFORCEMENT" in p for p in problems), problems)


class SecretHygieneTests(unittest.TestCase):
    def test_env_gets_restricted_permissions(self):
        body = installer()
        self.assertIn("function Protect-SecretFile", body)
        self.assertIn("icacls", body.lower())
        self.assertIn("/inheritance:r", body)
        # يُطبَّق على .env بعد كتابته مباشرة
        write_index = body.index("Protect-SecretFile $envPath")
        env_write = body.index("[System.IO.File]::WriteAllLines($envPath")
        self.assertGreater(write_index, env_write, "التقييد بعد كتابة الملف")

    def test_answer_file_is_deleted_at_the_end(self):
        body = installer()
        self.assertIn("Remove-Item -LiteralPath $iniPath", body)
        delete_index = body.index("Remove-Item -LiteralPath $iniPath")
        success_index = body.index("تم. البرنامج جاهز للتشغيل.")
        self.assertLess(delete_index, success_index, "الحذف قبل رسالة النجاح، في آخر التثبيت")

    def test_example_values_are_refused(self):
        body = installer()
        self.assertIn('$DatabaseUrl -match "CHANGE_ME"', body)
        self.assertIn('$AdminPassword -match "CHANGE_ME"', body)


class AdminPasswordPolicyTests(unittest.TestCase):
    def test_installer_checks_the_password_with_the_backend_command(self):
        body = installer()
        self.assertIn("function Test-AdminPassword", body)
        self.assertIn('"check_password"', body)
        self.assertIn("Test-AdminPassword $AdminPassword", body)

    def test_password_goes_through_stdin_not_the_command_line(self):
        body = installer()
        self.assertRegex(
            body,
            r"\$Password \| & \$script:AppExe \"check_password\"",
            "كلمة السر تُمرَّر على المدخل، لا كوسيط في سطر الأوامر",
        )

    def test_backend_command_exists_and_uses_the_shared_policy(self):
        command = HERE.parents[1] / "backend" / "core" / "management" / "commands" / "check_password.py"
        self.assertTrue(command.is_file(), "أمر check_password مفقود")
        body = command.read_text(encoding="utf-8")
        self.assertIn("from core.password_policy import password_refusal", body)
        self.assertIn("sys.stdin.readline()", body)
        self.assertNotIn("--password ", body, "لا كلمة سر في سطر الأوامر")

    def test_builder_has_no_change_me_default(self):
        client = (HERE / "package_client.py").read_text(encoding="utf-8")
        self.assertNotIn("CHANGE_ME@", client, "لا عنوان قاعدة نائب افتراضيًا")
        self.assertIn("يحتاج --database-url صريحًا", client)


class InstallerEncodingStillHoldsTests(unittest.TestCase):
    def test_installer_is_utf8_with_bom(self):
        raw = (TEMPLATES / "install-admrail.ps1").read_bytes()
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))

    def test_no_arabic_in_the_batch_files(self):
        for path in TEMPLATES.glob("*.cmd"):
            with self.subTest(file=path.name):
                self.assertTrue(all(byte < 128 for byte in path.read_bytes()), "العربي مكانه PowerShell")


if __name__ == "__main__":
    unittest.main(verbosity=2)
