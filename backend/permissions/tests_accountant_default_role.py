"""دور المحاسب الافتراضي: تقليم الصلاحيات التشغيلية، وهجرة آمنة للقائم.

بند 7: كان الدور يمنح صلاحيات موارد بشرية (إنشاء/تعديل/ترحيل/عكس/اعتماد)،
وإدارة العملة والموازنات، وكل صلاحيات الطبي والنقل والخدمات — لا يحتاجها
محاسب. البذرة صُححت، والهجرة 0013 تطبّق التقليم على الأدوار القائمة.
"""

from importlib import import_module

from django.apps import apps as django_apps
from django.test import TestCase

from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_core_modules
from permissions.models import Permission, Role, RolePermission
from permissions.services import get_user_permissions, seed_default_roles

# الأزواج التي أُزيلت من دور المحاسب الافتراضي.
TRIMMED = [
    ("hr", "create"),
    ("hr", "edit"),
    ("hr", "post"),
    ("hr", "reverse"),
    ("hr", "approve"),
    ("currency", "manage"),
    ("budgets", "manage"),
    ("medical", "view"),
    ("medical", "create"),
    ("medical", "edit"),
    ("medical", "post"),
    ("medical", "reverse"),
    ("medical", "approve"),
    ("services", "view"),
    ("services", "create"),
    ("services", "edit"),
    ("services", "post"),
    ("logistics", "view"),
    ("logistics", "create"),
    ("logistics", "edit"),
    ("logistics", "post"),
    ("logistics", "reverse"),
    ("logistics", "approve"),
]

# ما يحتاجه المحاسب فعلًا ويجب أن يبقى.
KEPT = [
    ("accounting", "view"),
    ("accounting", "create"),
    ("accounting", "edit"),
    ("accounting", "post"),
    ("accounting", "reverse"),
    ("accounting", "approve"),
    ("treasury", "post"),
    ("purchasing", "approve"),
    ("cheques", "reverse"),
    ("tax", "manage"),
    ("hr", "view"),
    ("currency", "view"),
    ("budgets", "view"),
    ("reports", "view"),
]


def make_company():
    company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    activate_core_modules(company)
    roles = seed_default_roles(company)
    return company, roles


def _grant(role, module_code, action):
    permission = Permission.objects.get(module__code=module_code, action=action)
    RolePermission.objects.get_or_create(role=role, permission=permission)


def _role_codes(role):
    return set(role.role_permissions.values_list("permission__module__code", "permission__action"))


class AccountantDefaultRoleTests(TestCase):
    def setUp(self):
        self.company, self.roles = make_company()
        self.accountant = self.roles["accountant"]

    def test_trimmed_permissions_are_not_seeded(self):
        granted = _role_codes(self.accountant)
        for module_code, action in TRIMMED:
            with self.subTest(module=module_code, action=action):
                self.assertNotIn((module_code, action), granted)

    def test_accounting_permissions_are_kept(self):
        granted = _role_codes(self.accountant)
        for module_code, action in KEPT:
            with self.subTest(module=module_code, action=action):
                self.assertIn((module_code, action), granted)

    def test_accountant_no_longer_sees_operational_modules(self):
        granted = _role_codes(self.accountant)
        for module_code in ("medical", "logistics", "services"):
            with self.subTest(module=module_code):
                self.assertFalse({row for row in granted if row[0] == module_code})

    def test_legacy_role_field_grants_nothing_without_assignment(self):
        """بعد 0017: حقل User.role تسمية فقط، والصلاحيات من الإسناد وحده.

        هجرة 0017 تحوّل كل دور مخزّن إلى إسناد صريح لكل من كان الاحتياطي
        يخدمه (admin, accountant, finance_manager, hr, sales, viewer)،
        وتنشئ صف الدور الناقص إن لم يكن مزروعًا — مثبتًا في
        permissions.tests_legacy_role_migration_0017. فمن ينشأ بعدها بحقل
        role بلا إسناد لا يأخذ شيئًا: لا قناة صلاحيات ثانية غير ظاهرة.
        مسار إنشاء المستخدم من الشاشة ينشئ الإسناد مع المستخدم
        (core.serializers.UserSerializer.create).
        """
        legacy = User.objects.create_user(
            username="legacy_accountant",
            password="Secret-123-x",
            role=User.Role.ACCOUNTANT,
            company=self.company,
        )
        permissions = get_user_permissions(legacy, self.company)
        self.assertEqual(set(permissions), set())


class TrimAccountantMigrationTests(TestCase):
    """الهجرة 0013: تقلّم الأدوار القائمة ولا تمسّ الأدوار المخصصة."""

    def setUp(self):
        self.company, self.roles = make_company()
        self.migration = import_module("permissions.migrations.0013_trim_accountant_role")

    def test_migration_removes_old_grants_from_default_role(self):
        role = self.roles["accountant"]
        # محاكاة تثبيت قائم: المنح القديمة موجودة على الدور الافتراضي.
        for module_code, action in TRIMMED:
            _grant(role, module_code, action)
        self.assertIn(("hr", "post"), _role_codes(role))

        self.migration.trim_accountant_roles(django_apps, None)

        granted = _role_codes(role)
        for module_code, action in TRIMMED:
            with self.subTest(module=module_code, action=action):
                self.assertNotIn((module_code, action), granted)
        self.assertIn(("accounting", "post"), granted)

    def test_migration_leaves_custom_roles_untouched(self):
        custom = Role.objects.create(company=self.company, code="accountant_custom", name_ar="محاسب مخصص")
        _grant(custom, "hr", "post")
        self.migration.trim_accountant_roles(django_apps, None)
        self.assertIn(("hr", "post"), _role_codes(custom))

    def test_reverse_does_not_broaden_permissions(self):
        """عكس الهجرة لا يمنح ما أزاله التثبيت قبل الترقية."""
        role = self.roles["accountant"]
        for module_code, action in TRIMMED:
            _grant(role, module_code, action)
        self.migration.trim_accountant_roles(django_apps, None)
        self.migration.restore_accountant_roles(django_apps, None)
        granted = _role_codes(role)
        for module_code, action in TRIMMED:
            with self.subTest(module=module_code, action=action):
                self.assertNotIn((module_code, action), granted)
        # ولم تُمسّ الصلاحيات التي يحتاجها المحاسب.
        self.assertIn(("accounting", "post"), granted)
