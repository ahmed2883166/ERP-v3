# -*- coding: utf-8 -*-
"""الحساب الذي ينشئه المثبّت: مدير شركة لا مشرف عام (البند ٢ من المراجعة).

الحساب العام (`is_superuser=True`) يتخطى حدود الفروع والمستخدمين، وكان المثبّت
ينشئه بكلمة السر نفسها التي يعرفها العميل. هنا يُفحص أن المسار الافتراضي ينشئ
مدير شركة عبر نفس خدمات مسار الإعداد، وأن حساب الدعم صار اختياريًا ومقفولًا.
"""

import pathlib
import unittest

HERE = pathlib.Path(__file__).resolve().parents[1]
REPO = HERE.parents[1]
TEMPLATES = HERE / "templates"
INSTALLER = TEMPLATES / "install-admrail.ps1"
ANSWER = TEMPLATES / "install-answer.ini.example"
COMMAND = REPO / "backend" / "core" / "management" / "commands" / "create_company_admin.py"


def installer():
    return INSTALLER.read_bytes().decode("utf-8-sig")


def answer():
    return ANSWER.read_bytes().decode("utf-8-sig")


class CompanyAdminCommandTests(unittest.TestCase):
    def test_command_exists(self):
        self.assertTrue(COMMAND.is_file(), "أمر create_company_admin مفقود")

    def test_creates_a_company_admin_not_a_superuser(self):
        body = COMMAND.read_text(encoding="utf-8")
        self.assertIn("is_superuser=False", body)
        self.assertIn("role=User.Role.ADMIN", body)

    def test_uses_the_same_services_as_the_setup_view(self):
        body = COMMAND.read_text(encoding="utf-8")
        for call in (
            "create_company_with_setup",
            "seed_default_chart",
            "activate_core_modules",
            "activate_activity",
            "seed_default_roles",
            "assign_role",
            "seed_company_hr_defaults",
        ):
            with self.subTest(call=call):
                self.assertIn(call, body, "خدمة مفقودة من خطوات الإعداد: %s" % call)

    def test_installs_the_licence_only_after_success(self):
        body = COMMAND.read_text(encoding="utf-8")
        self.assertIn("entitlements.stage_key", body)
        self.assertIn("entitlements.commit_key(staged)", body)
        self.assertIn("entitlements.discard_key(staged)", body)
        # التثبيت بعد كتلة الإنشاء، لا قبلها
        self.assertGreater(body.index("entitlements.commit_key(staged)"), body.index("with transaction.atomic()"))

    def test_password_comes_from_stdin_or_file_not_argv(self):
        body = COMMAND.read_text(encoding="utf-8")
        self.assertIn("sys.stdin.readline()", body)
        self.assertNotIn("--admin-password ", body)
        self.assertIn("password_refusal", body)


class InstallerWiringTests(unittest.TestCase):
    def test_default_path_creates_a_company_admin(self):
        body = installer()
        self.assertIn('"create_company_admin"', body)
        # المسار الافتراضي لا ينشئ مشرفًا عامًا
        default_part = body[: body.index("if ($SupportAccount)")]
        self.assertNotIn('"createsuperuser"', default_part, "createsuperuser يجب أن يبقى في حساب الدعم فقط")

    def test_support_account_is_optional_and_off_by_default(self):
        body = installer()
        self.assertIn("[switch]$SupportAccount", body)
        self.assertIn("if ($SupportAccount) {", body)
        self.assertIn("$env:DJANGO_SUPERUSER_PASSWORD = $supportPassword", body)

    def test_support_password_is_generated_and_protected(self):
        body = installer()
        self.assertIn("RandomNumberGenerator", body)
        self.assertIn("support-password.txt", body)
        self.assertIn("Protect-SecretFile $supportFile", body)

    def test_licence_file_is_required_for_the_first_company(self):
        body = installer()
        self.assertIn('"--license-key-file"', body)
        self.assertIn("ملف الترخيص غير موجود", body)

    def test_answer_file_carries_company_and_licence(self):
        body = answer()
        for key in ("CompanyName=", "Activities=", "CurrencyCode=", "Country=", "LicenseKeyFile="):
            with self.subTest(key=key):
                self.assertIn(key, body)

    def test_answer_file_does_not_promise_a_superuser(self):
        body = answer()
        self.assertNotIn("superuser", body.lower())

    def test_installer_still_passes_the_encoding_gate(self):
        import sys

        sys.path.insert(0, str(HERE))
        import verify_package

        self.assertEqual(verify_package.check_script_encoding(TEMPLATES), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
