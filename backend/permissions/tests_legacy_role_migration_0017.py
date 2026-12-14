"""هجرة 0017: لا يبقى مستخدم بحقل دور وبلا إسناد داخل شركته.

السؤال الذي تحرسه هذه الاختبارات: بعد إزالة احتياطي `User.role`، هل كل من
كان يأخذ صلاحيات من الحقل صار له إسناد صريح — بما في ذلك من شركته بلا
صفوف أدوار مزروعة، ومن يحمل كودًا خارج قائمة Choices في الحقل؟
"""

from importlib import import_module

from django.apps import apps as django_apps
from django.test import TestCase

from core.models import User
from core.services import create_company_with_setup
from modules.services import activate_core_modules
from permissions.models import Role, UserRole
from permissions.services import get_user_permissions, seed_default_roles

migration = import_module("permissions.migrations.0017_legacy_roles_to_assignments")


def _make_company(name):
    company = create_company_with_setup(name=name, currency_code="EGP", country="EG")
    activate_core_modules(company)
    seed_default_roles(company)
    return company


def _user(username, role, company, **extra):
    return User.objects.create_user(
        username=username,
        password="Secret-123-x",
        role=role,
        company=company,
        **extra,
    )


def _leftovers():
    """كل مستخدم بحقل دور وبلا إسناد داخل شركته (غير المشرف العام)."""
    return [
        user.pk
        for user in User.objects.filter(company__isnull=False, role__in=migration.LEGACY_ROLE_CODES).exclude(
            is_superuser=True
        )
        if not UserRole.objects.filter(user_id=user.pk, company_id=user.company_id).exists()
    ]


class LegacyRoleMigrationTests(TestCase):
    def setUp(self):
        self.company = _make_company("شركة الهجرة")

    def test_every_role_holder_gets_an_assignment(self):
        users = [
            _user("legacy_accountant", User.Role.ACCOUNTANT, self.company),
            _user("legacy_hr", User.Role.HR, self.company),
            _user("legacy_sales", User.Role.SALES, self.company),
            _user("legacy_viewer", User.Role.VIEWER, self.company),
            _user("legacy_admin", User.Role.ADMIN, self.company),
        ]
        migration.legacy_roles_to_assignments(django_apps, None)
        for user in users:
            with self.subTest(user=user.username):
                self.assertTrue(UserRole.objects.filter(user=user, company=self.company).exists())

    def test_legacy_user_keeps_the_permissions_the_fallback_gave(self):
        user = _user("legacy_accountant", User.Role.ACCOUNTANT, self.company)
        migration.legacy_roles_to_assignments(django_apps, None)
        permissions = get_user_permissions(user, self.company)
        self.assertIn("accounting:post", permissions)
        self.assertIn("treasury:post", permissions)

    def test_company_without_seeded_roles_gets_them_created(self):
        company = _make_company("شركة بلا أدوار")
        Role.objects.filter(company=company).delete()
        user = _user("orphan_accountant", User.Role.ACCOUNTANT, company)

        migration.legacy_roles_to_assignments(django_apps, None)

        self.assertTrue(UserRole.objects.filter(user=user, company=company).exists())
        self.assertTrue(Role.objects.filter(company=company, code="accountant").exists())
        self.assertIn("accounting:post", get_user_permissions(user, company))

    def test_role_code_outside_the_choices_is_covered_too(self):
        user = _user("legacy_finance_manager", User.Role.VIEWER, self.company)
        # كود كان الاحتياطي يخدمه فعلًا لكنه خارج قائمة Choices في الحقل.
        User.objects.filter(pk=user.pk).update(role="finance_manager")

        migration.legacy_roles_to_assignments(django_apps, None)

        self.assertTrue(UserRole.objects.filter(user=user, company=self.company).exists())
        self.assertTrue(get_user_permissions(user, self.company))

    def test_user_with_existing_assignment_is_left_alone(self):
        user = _user("already_assigned", User.Role.VIEWER, self.company)
        role = Role.objects.get(company=self.company, code="accountant")
        UserRole.objects.create(user=user, role=role, company=self.company)

        migration.legacy_roles_to_assignments(django_apps, None)

        self.assertEqual(UserRole.objects.filter(user=user, company=self.company).count(), 1)
        self.assertEqual(UserRole.objects.get(user=user, company=self.company).role_id, role.pk)

    def test_superuser_and_companyless_users_are_skipped(self):
        superuser = _user("legacy_super", User.Role.ADMIN, self.company, is_superuser=True, is_staff=True)
        companyless = _user("no_company", User.Role.ACCOUNTANT, None)

        migration.legacy_roles_to_assignments(django_apps, None)

        self.assertFalse(UserRole.objects.filter(user=superuser).exists())
        self.assertFalse(UserRole.objects.filter(user=companyless).exists())

    def test_no_role_holder_is_left_without_an_assignment(self):
        """الشبكة النهائية: الاستعلام الذي يثبت صفر حالة مفلتة."""
        _user("legacy_accountant", User.Role.ACCOUNTANT, self.company)
        _user("legacy_admin", User.Role.ADMIN, self.company)
        other = _make_company("شركة تانية")
        Role.objects.filter(company=other).delete()
        _user("other_hr", User.Role.HR, other)
        _user("legacy_super", User.Role.ADMIN, self.company, is_superuser=True, is_staff=True)

        migration.legacy_roles_to_assignments(django_apps, None)

        self.assertEqual(_leftovers(), [])
