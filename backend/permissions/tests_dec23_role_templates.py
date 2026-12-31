"""قوالب الأدوار الجاهزة (بند ٧ — تحسينات البيع، ٢٢/٢٣ ديسمبر ٢٠٢٦).

المطلوب من أحمد: «بدل ما تعمل دور من الصفر وتعلّم عليه صلاحية صلاحية، البرنامج
يديك أدوار جاهزة بصلاحياتها ... تختار الموظف وتحطّه في الدور، ويشتغل على طول.
وتقدر تعدّل صلاحية جوّه الدور لو حبيت».

المثبَّت هنا:
- القوالب الأربعة الجديدة (محاسب أول، كاشير، أمين مخزن، موظف طبي) تُبذر لكل
  شركة جديدة، وهجرة 0025 تُنشئها للشركات القائمة بلا لمس دور قائم.
- كل زوج (موديول، إجراء) في القوالب صلاحية مزروعة فعلًا — لا كود مكتوب بخطأ.
- حدود كل قالب: ما يملكه وما لا يملكه (لا عكس، لا حذف، لا تكلفة، لا رواتب،
  لا نسخ احتياطي، لا إدارة صلاحيات) — الحارس على السلوك لا على الأكواد وحدها.
- القرارات المسجلة محفوظة: المحاسب بلا فتح إقرار المقاصة، والمحاسب الأول ومدير
  مالي به، وتقارير الرواتب لمدير مالي وحده.
"""

from importlib import import_module

from django.apps import apps as django_apps
from django.test import TestCase

from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from permissions.models import Permission, Role, RolePermission
from permissions.services import (
    DEFAULT_ROLE_PERMISSIONS,
    DEFAULT_ROLES,
    assign_role,
    get_user_permissions,
    seed_default_roles,
)

TEMPLATE_CODES = ("senior_accountant", "cashier", "storekeeper", "medical_staff")


def make_company(*, activities=("retail", "medical", "restaurant")):
    company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    activate_core_modules(company)
    for code in activities:
        activate_activity(company, code)
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    return company, branch, roles


def make_user(username, role, company, branch):
    user = User.objects.create_user(
        username=username,
        password="pass1234",
        role=User.Role.VIEWER,
        company=company,
        branch=branch,
    )
    assign_role(user, role, company, branch)
    return user


def role_pairs(role):
    return set(role.role_permissions.values_list("permission__module__code", "permission__action"))


class RoleTemplateSeedTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.roles = make_company()

    def test_every_template_is_seeded_as_a_default_role_with_a_description(self):
        for code, name_ar, description in DEFAULT_ROLES:
            with self.subTest(code=code):
                role = Role.objects.get(company=self.company, code=code)
                self.assertTrue(role.is_default)
                self.assertEqual(role.name_ar, name_ar)
                # الوصف يظهر في الشاشة: قالب بلا شرح يخلي المالك يعلّم صلاحياته بإيده.
                self.assertTrue(role.description.strip())

    def test_new_templates_are_seeded_for_a_new_company(self):
        for code in TEMPLATE_CODES:
            with self.subTest(code=code):
                self.assertTrue(Role.objects.filter(company=self.company, code=code, is_default=True).exists())

    def test_every_template_permission_pair_is_a_registered_permission(self):
        """خطأ إملائي في زوج (موديول، إجراء) يترك قالبًا ناقصًا بلا أي إشارة."""
        registered = set(Permission.objects.values_list("module__code", "action"))
        unknown = sorted(
            f"{code}: {module}:{action}"
            for code, pairs in DEFAULT_ROLE_PERMISSIONS.items()
            for module, action in pairs
            if (module, action) not in registered
        )
        self.assertEqual(unknown, [])

    def test_templates_never_grant_payroll_reports_backups_or_role_administration(self):
        """الصلاحيات الحساسة تبقى خارج القوالب: منحها قرار مدير عام لا قالب.

        hr:view_payroll ليست في القائمة: المحاسب يحملها أصلًا منذ فصل الصلاحيات
        (0018)، والمحاسب الأول مرآته — أما **تقارير** الرواتب والتأمينات
        (reports:view_payroll) فلمدير مالي وحده، وهي هنا.
        """
        sensitive = {
            "reports:view_payroll",
            "backup:view",
            "backup:manage",
            "backup:download",
            "backup:restore",
            "permissions:manage",
            "core:manage",
            "core:branch_all",
        }
        for code in TEMPLATE_CODES:
            with self.subTest(code=code):
                granted = {f"{module}:{action}" for module, action in role_pairs(self.roles[code])}
                self.assertEqual(granted & sensitive, set())


class CashierTemplateTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.roles = make_company()
        cls.cashier = make_user("till", cls.roles["cashier"], cls.company, cls.branch)

    def test_cashier_sells_and_posts_his_own_shift(self):
        permissions = get_user_permissions(self.cashier, self.company, self.branch)
        for code in ("retail:view", "retail:create", "retail:post", "treasury:view", "partners:create"):
            with self.subTest(code=code):
                self.assertIn(code, permissions)

    def test_cashier_cannot_reverse_delete_approve_or_read_the_cost(self):
        permissions = get_user_permissions(self.cashier, self.company, self.branch)
        for code in (
            "retail:reverse",
            "retail:delete",
            "retail:approve",
            "retail:view_cost",
            "reports:view",
            "hr:view_payroll",
        ):
            with self.subTest(code=code):
                self.assertNotIn(code, permissions)

    def test_cashier_reaches_the_till_and_is_refused_the_income_statement(self):
        from rest_framework.test import APIClient

        client = APIClient()
        client.force_authenticate(user=self.cashier)
        self.assertEqual(client.get(f"/api/retail/products/?company={self.company.pk}").status_code, 200)
        self.assertEqual(client.get(f"/api/reports/income-statement/?company={self.company.pk}").status_code, 403)


class StorekeeperTemplateTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.roles = make_company()
        cls.keeper = make_user("store", cls.roles["storekeeper"], cls.company, cls.branch)

    def test_storekeeper_moves_stock_and_prepares_receipts(self):
        permissions = get_user_permissions(self.keeper, self.company, self.branch)
        for code in (
            "retail:view",
            "retail:create",
            "retail:edit",
            "retail:post",
            "warehouses:view",
            "warehouses:create",
            "warehouses:post",
            "purchasing:view",
            "purchasing:create",
        ):
            with self.subTest(code=code):
                self.assertIn(code, permissions)

    def test_storekeeper_cannot_post_purchases_pay_suppliers_or_approve_counts(self):
        permissions = get_user_permissions(self.keeper, self.company, self.branch)
        for code in (
            "purchasing:post",
            "purchasing:reverse",
            "purchasing:approve",
            "retail:approve",
            "retail:reverse",
            "retail:view_cost",
        ):
            with self.subTest(code=code):
                self.assertNotIn(code, permissions)


class MedicalStaffTemplateTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.roles = make_company()
        cls.staff = make_user("clinic", cls.roles["medical_staff"], cls.company, cls.branch)

    def test_medical_staff_serves_patients_and_dispenses(self):
        permissions = get_user_permissions(self.staff, self.company, self.branch)
        for code in ("medical:view", "medical:create", "medical:edit", "medical:post", "partners:create"):
            with self.subTest(code=code):
                self.assertIn(code, permissions)

    def test_medical_staff_cannot_reverse_delete_or_approve(self):
        permissions = get_user_permissions(self.staff, self.company, self.branch)
        for code in ("medical:reverse", "medical:delete", "medical:approve"):
            with self.subTest(code=code):
                self.assertNotIn(code, permissions)


class SeniorAccountantTemplateTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.roles = make_company()

    def test_senior_accountant_keeps_everything_the_accountant_has(self):
        accountant = role_pairs(self.roles["accountant"])
        senior = role_pairs(self.roles["senior_accountant"])
        self.assertEqual(accountant - senior, set())

    def test_only_senior_and_finance_manager_may_reopen_a_closed_vat_offset(self):
        """قرار ٢٠/١٢: فتح إقرار مقاصة أُقفل قرار محاسب أول/مدير مالي — لا المحاسب."""
        self.assertIn(("tax", "vat_reopen_offset"), role_pairs(self.roles["senior_accountant"]))
        self.assertIn(("tax", "vat_reopen_offset"), role_pairs(self.roles["finance_manager"]))
        self.assertNotIn(("tax", "vat_reopen_offset"), role_pairs(self.roles["accountant"]))

    def test_senior_accountant_does_not_gain_delete_or_payroll_reports(self):
        """المحاسب الأول مرآة المحاسب: لا حذف، ولا تقارير رواتب (لمدير مالي)."""
        senior = {f"{module}:{action}" for module, action in role_pairs(self.roles["senior_accountant"])}
        for code in ("accounting:delete", "treasury:delete", "reports:view_payroll", "backup:restore"):
            with self.subTest(code=code):
                self.assertNotIn(code, senior)
        # hr:view_payroll يبقى كما عند المحاسب (فصل 0018)، لا يزيد عليه.
        accountant = {f"{module}:{action}" for module, action in role_pairs(self.roles["accountant"])}
        self.assertEqual(senior - accountant, {"tax:vat_reopen_offset"})


class ExistingCompanyMigrationTests(TestCase):
    """هجرة 0025: القوالب تصل الشركات القائمة، ولا تلمس دورًا بُني بيد المالك."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.roles = make_company()

    def _run_migration(self):
        module = import_module("permissions.migrations.0025_role_templates")
        module.seed_role_templates(django_apps, None)

    def _drop_new_templates(self):
        Role.objects.filter(company=self.company, code__in=TEMPLATE_CODES).delete()

    def test_migration_creates_the_missing_templates_with_their_permissions(self):
        self._drop_new_templates()
        self.assertFalse(Role.objects.filter(company=self.company, code__in=TEMPLATE_CODES).exists())

        self._run_migration()

        for code in TEMPLATE_CODES:
            with self.subTest(code=code):
                role = Role.objects.get(company=self.company, code=code)
                self.assertTrue(role.is_default)
                self.assertGreater(role.role_permissions.count(), 0)

    def test_migration_is_idempotent(self):
        self._drop_new_templates()
        self._run_migration()
        before = RolePermission.objects.filter(role__company=self.company).count()
        self._run_migration()
        self.assertEqual(RolePermission.objects.filter(role__company=self.company).count(), before)

    def test_migration_leaves_a_custom_role_with_the_same_code_alone(self):
        self._drop_new_templates()
        custom = Role.objects.create(
            company=self.company,
            code="cashier",
            name_ar="كاشير الفرع الشرقي",
            is_default=False,
        )
        custom.role_permissions.create(permission=Permission.objects.get(module__code="retail", action="view"))

        self._run_migration()

        custom.refresh_from_db()
        self.assertFalse(custom.is_default)
        self.assertEqual(custom.name_ar, "كاشير الفرع الشرقي")
        self.assertEqual(role_pairs(custom), {("retail", "view")})
