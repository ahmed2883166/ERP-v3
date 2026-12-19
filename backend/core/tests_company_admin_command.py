# -*- coding: utf-8 -*-
"""أمر create_company_admin: مدير شركة لا مشرف عام، بنفس خدمات مسار الإعداد.

المثبّت الصامت كان ينشئ createsuperuser بكلمة السر نفسها التي يعرفها العميل،
فيتخطى حدود الفروع والمستخدمين، ولا يدخل بكلمة السر أصلًا (المشرف العام بلا
جهاز يرجع تحدي تسجيل MFA). هنا يُفحص المسار الجديد فعليًا على قاعدة الاختبار:
الحساب، والدليل والموديولات، وسجل التدقيق، وقواعد كلمة السر.
"""

from io import StringIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from core.models import Company

PASSWORD = "Verify-Admin-Pass-123!"
USERNAME = "verify_owner"


class CreateCompanyAdminTests(TestCase):
    def run_command(self, **overrides):
        stdin_text = overrides.pop("stdin_text", PASSWORD)
        options = {
            "company_name": "شركة التحقق",
            "currency_code": "EGP",
            "country": "EG",
            "activities": "",
            "admin_username": USERNAME,
            "admin_email": "verify_owner@localhost",
            "admin_first_name": "",
            "admin_password_file": "",
            "no_self_approval_block": False,
        }
        options.update(overrides)
        out = StringIO()
        stdin = StringIO(stdin_text + "\n")
        with patch("sys.stdin", stdin):
            call_command("create_company_admin", stdout=out, **options)
        return out.getvalue()

    def test_creates_a_company_admin_not_a_superuser(self):
        self.run_command()
        user = get_user_model().objects.get(username=USERNAME)
        company = Company.objects.get()
        self.assertFalse(user.is_superuser)
        self.assertTrue(user.is_staff)
        self.assertEqual(user.role, get_user_model().Role.ADMIN)
        self.assertEqual(user.company_id, company.id)
        self.assertEqual(company.owner_id, user.id)
        self.assertTrue(user.has_usable_password())

    def test_company_gets_roles_chart_and_modules(self):
        self.run_command()
        company = Company.objects.get()
        from permissions.models import Role

        self.assertTrue(company.branches.filter(is_main=True).exists())
        self.assertTrue(Role.objects.filter(company=company).exists())

        from accounting.models import ChartOfAccount

        self.assertTrue(
            ChartOfAccount.objects.filter(company=company).exists(),
            "دليل الحسابات لم يُنشأ (seed_default_chart)",
        )

        from modules.models import CompanyModule

        self.assertTrue(
            CompanyModule.objects.filter(company=company, is_active=True).exists(),
            "موديولات الشركة غير مفعّلة (activate_core_modules)",
        )

    def test_writes_the_setup_audit_trail(self):
        self.run_command()
        from audit.models import AuditLog

        company = Company.objects.get()
        kinds = set(AuditLog.objects.filter(company=company).values_list("resource_type", flat=True))
        self.assertTrue({"branch", "user", "user_role"} <= kinds, kinds)

    def test_second_run_is_refused(self):
        self.run_command()
        with self.assertRaises(CommandError):
            self.run_command()

    def test_duplicate_username_is_refused(self):
        get_user_model().objects.create_user(username=USERNAME, password=PASSWORD)
        with self.assertRaises(CommandError):
            self.run_command()
        self.assertFalse(Company.objects.exists())

    def test_weak_password_is_refused(self):
        with self.assertRaises(CommandError):
            self.run_command(stdin_text="12345678")
        self.assertFalse(get_user_model().objects.filter(username=USERNAME).exists())

    def test_password_too_close_to_the_username_is_refused(self):
        with self.assertRaises(CommandError):
            self.run_command(stdin_text=USERNAME + "2026")
        self.assertFalse(get_user_model().objects.filter(username=USERNAME).exists())

    def test_missing_password_is_refused(self):
        with self.assertRaises(CommandError):
            self.run_command(stdin_text="")
        self.assertFalse(get_user_model().objects.filter(username=USERNAME).exists())
