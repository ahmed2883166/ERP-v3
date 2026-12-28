"""حراسة أوامر الزرع: ترفض قاعدة فيها بيانات إلا بـ--force، وكلمة السر عشوائية تُطبع مرة واحدة.

الأوامر المعنية: `seed_statement_demo` و`seed_legacy_check` (اللي بينشئوا مستخدمين)،
و`seed_demo` كمرجع للحراسة القائمة اللي ما اتغيّرتش.
"""

import re
from io import StringIO
from pathlib import Path

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from core.models import Company, Currency, User

COMMANDS_DIR = Path(__file__).resolve().parent / "management" / "commands"
PRINTED_PASSWORD = re.compile(r"\(تُعرض مرة واحدة\): (\S+)")


def run_command(name, **options):
    out = StringIO()
    call_command(name, stdout=out, stderr=StringIO(), **options)
    return out.getvalue()


def printed_password(output):
    match = PRINTED_PASSWORD.search(output)
    return match.group(1) if match else ""


def make_company(name="شركة موجودة"):
    currency, _ = Currency.objects.get_or_create(code="EGP", defaults={"name_ar": "جنيه مصري"})
    return Company.objects.create(name=name, currency=currency)


class SeedStatementDemoGuardTests(TestCase):
    def test_prints_a_random_password_that_actually_works(self):
        output = run_command("seed_statement_demo", verbosity=0)
        password = printed_password(output)
        self.assertTrue(password, "الأمر لازم يطبع كلمة السر مرة واحدة")
        user = User.objects.get(username="demo_admin")
        self.assertTrue(user.check_password(password))
        self.assertFalse(user.check_password("demo1234"))

    def test_refuses_a_database_that_already_has_a_company(self):
        make_company()
        with self.assertRaises(CommandError):
            run_command("seed_statement_demo", verbosity=0)
        self.assertFalse(Company.objects.filter(name="شركة العرض").exists())

    def test_rerun_on_the_demo_database_stays_allowed(self):
        """شركة العرض نفسها مش «بيانات»: إعادة التشغيل تفضل شغالة وبدون تكرار."""
        run_command("seed_statement_demo", verbosity=0)
        output = run_command("seed_statement_demo", verbosity=0)
        self.assertIn("موجودة بالفعل", output)
        self.assertEqual(Company.objects.filter(name="شركة العرض").count(), 1)

    def test_force_runs_on_a_database_that_has_a_company(self):
        make_company()
        output = run_command("seed_statement_demo", verbosity=0, force=True)
        self.assertIn("تجاوزت الحراسة", output)
        self.assertTrue(Company.objects.filter(name="شركة العرض").exists())
        password = printed_password(output)
        self.assertTrue(User.objects.get(username="demo_admin").check_password(password))


class SeedLegacyCheckGuardTests(TestCase):
    def test_prints_a_random_password_for_the_superuser(self):
        output = run_command("seed_legacy_check", verbosity=0)
        password = printed_password(output)
        self.assertTrue(password, "الأمر لازم يطبع كلمة السر مرة واحدة")
        root = User.objects.get(username="root")
        self.assertTrue(root.is_superuser)
        self.assertTrue(root.check_password(password))
        self.assertTrue(User.objects.get(username="legacy_admin").check_password(password))
        self.assertFalse(root.check_password("<redacted>"))

    def test_refuses_a_database_that_already_has_a_company(self):
        make_company()
        with self.assertRaises(CommandError):
            run_command("seed_legacy_check", verbosity=0)
        self.assertFalse(Company.objects.filter(name="شركة فحص الهجرة").exists())

    def test_force_runs_on_a_database_that_has_a_company(self):
        make_company()
        output = run_command("seed_legacy_check", verbosity=0, force=True)
        self.assertIn("تجاوزت الحراسة", output)
        self.assertTrue(Company.objects.filter(name="شركة فحص الهجرة").exists())


class SeedDemoStillGuardedTests(TestCase):
    """`seed_demo` لم يتغيّر: حارسه قائم، ومفيش كلمة سر افتراضية."""

    def test_refuses_a_database_that_already_has_a_company(self):
        make_company()
        with self.assertRaises(CommandError) as caught:
            run_command("seed_demo", verbosity=0)
        self.assertIn("شركة", str(caught.exception))

    def test_needs_an_explicit_password(self):
        with self.assertRaises(CommandError) as caught:
            run_command("seed_demo", verbosity=0)
        self.assertIn("كلمة سر", str(caught.exception))


class NoFixedPasswordsInSeedCommandsTests(TestCase):
    def test_seed_commands_have_no_written_password(self):
        for name in ("seed_statement_demo.py", "seed_legacy_check.py"):
            text = (COMMANDS_DIR / name).read_text(encoding="utf-8")
            self.assertNotIn("demo1234", text, name)
            self.assertNotIn("<redacted>", text, name)
