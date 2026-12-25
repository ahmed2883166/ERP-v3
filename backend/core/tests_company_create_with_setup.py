"""اختبارات شاشة «إضافة شركة جديدة»: الإعداد الكامل، التراجع، والصلاحية.

القاعدة (قرار أحمد ١٣/١٢/٢٠٢٦): الإنشاء للمشرف العام وحده — نفس حارس
CompanyViewSet، فلا يُنشأ صف شركة يتيم من أي مسار.
"""

from unittest.mock import patch

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import ChartOfAccount
from accounting.services import DEFAULT_CHART, accounting_settings, seed_default_chart
from audit.models import AuditLog
from core.models import Branch, Company, FiscalYear, User
from core.services import create_company_with_setup
from modules.models import CompanyModule, Module
from permissions.models import Role, UserRole
from tax.models import TaxCode, WithholdingTaxRate

URL = "/api/core/companies/create-with-setup/"


def _payload(**overrides):
    data = {
        "name": "شركة الإضافة",
        "currency_code": "EGP",
        "country": "EG",
        "tax_number": "123456789",
        "phone": "01000000000",
        "email": "info@example.com",
        "address": "طنطا",
        "activities": ["retail"],
        "prevent_self_approval": True,
        "manager_data": {"username": "newadmin", "password": "Pass-1234-x", "first_name": "مدير"},
    }
    data.update(overrides)
    return data


class ChartPathParityTests(TestCase):
    """مسارا إنشاء الدليل: seed_default_chart وحده، والشركة من شاشة الإضافة.

    العيب: اختبار الدليل كان يثبّت رقمًا (58) فيتخلف عن DEFAULT_CHART كلما
    أُضيف حساب، وشاشة الإضافة كانت تُتّهم بأنها لا تنشئ 2190. الحقيقة أن
    المسارين يمرّان على seed_default_chart نفسه؛ هذا الاختبار يثبّت ذلك
    بالمقارنة لا بالرقم.
    """

    @classmethod
    def setUpTestData(cls):
        cls.superuser = User.objects.create_superuser(username="root2", password="Pass-1234-x")

    def test_seed_path_and_screen_path_produce_the_same_default_chart(self):
        seeded = create_company_with_setup(name="شركة البذرة", currency_code="EGP", country="EG")
        seed_default_chart(seeded)
        seeded_codes = set(ChartOfAccount.objects.filter(company=seeded).values_list("code", flat=True))

        client = APIClient()
        client.force_authenticate(user=self.superuser)
        resp = client.post(
            URL,
            _payload(name="شركة الشاشة", manager_data={"username": "mgr2", "password": "Pass-1234-x"}),
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        screen = Company.objects.get(name="شركة الشاشة")
        screen_codes = set(ChartOfAccount.objects.filter(company=screen).values_list("code", flat=True))

        default_codes = {code for code, _name, _kind in DEFAULT_CHART}
        self.assertEqual(default_codes - seeded_codes, set())
        self.assertEqual(default_codes - screen_codes, set())
        # المقارنة بين المسارين نفسيهما: مسار يضيف حسابًا زيادة يبان هنا.
        # الفرق الوحيد المسموح: 1156 ينشئه بذر الموارد البشرية/الزكاة في
        # الإعداد الكامل، لا seed_default_chart — فأي كود آخر فرقُه عيب.
        self.assertEqual(seeded_codes - screen_codes, set())
        self.assertEqual(screen_codes - seeded_codes, {"1156"})
        # والدور الرقابي على 2190 في المسارين، لا في البذرة وحدها.
        for company in (seeded, screen):
            self.assertEqual(ChartOfAccount.objects.get(company=company, code="2190").control_role, "2190")

        for company in (seeded, screen):
            settings = accounting_settings(company)
            self.assertEqual(settings.leave_provision_account.code, "2125")
            self.assertEqual(settings.leave_provision_account.kind, ChartOfAccount.Kind.LIABILITY)
            self.assertEqual(settings.leave_provision_expense_account.code, "6215")
            self.assertEqual(settings.leave_provision_expense_account.kind, ChartOfAccount.Kind.EXPENSE)
            self.assertEqual(settings.lc_margin_account.code, "1260")
            self.assertEqual(settings.lc_margin_account.kind, ChartOfAccount.Kind.ASSET)

    def test_reseeding_preserves_existing_leave_and_margin_choices(self):
        company = create_company_with_setup(name="شركة بدليل قائم")
        seed_default_chart(company)
        settings = accounting_settings(company)
        settings.leave_provision_account = ChartOfAccount.objects.get(company=company, code="2120")
        settings.leave_provision_expense_account = None
        settings.lc_margin_account = None
        settings.save()
        seed_default_chart(company)
        settings.refresh_from_db()
        self.assertEqual(settings.leave_provision_account.code, "2120")
        self.assertIsNone(settings.leave_provision_expense_account)
        self.assertIsNone(settings.lc_margin_account)


class CompanyCreateWithSetupTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.superuser = User.objects.create_superuser(username="root", password="Pass-1234-x")

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.superuser)

    def test_creates_company_with_full_setup(self):
        resp = self.client.post(URL, _payload(), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)

        company = Company.objects.get(name="شركة الإضافة")
        self.assertEqual(company.currency.code, "EGP")
        self.assertEqual(company.country, "EG")
        self.assertEqual(company.activities, ["retail"])

        # الفرع الرئيسي
        branch = Branch.objects.get(company=company, is_main=True)
        self.assertEqual(branch.name, "الفرع الرئيسي")

        # السنة المالية وفتراتها
        fiscal_year = FiscalYear.objects.get(company=company)
        self.assertEqual(fiscal_year.periods.count(), 12)

        # دليل الحسابات: فحص محتوى لا رقم ثابت — كل أكواد الدليل الافتراضي
        # موجودة، وأي حساب إضافي مشروع ما يكسرش التست، مع تأكيد صريح على
        # 2190 «قبض غير مصنّف» اللي الباتش ده بيثبته.
        seeded_codes = set(ChartOfAccount.objects.filter(company=company).values_list("code", flat=True))
        self.assertLessEqual({code for code, _n, _k in DEFAULT_CHART}, seeded_codes)
        self.assertIn("2190", seeded_codes)
        self.assertEqual(ChartOfAccount.objects.get(company=company, code="2190").control_role, "2190")

        # موديولات النواة + النشاط المختار
        active = set(
            CompanyModule.objects.filter(company=company, is_active=True).values_list("module__code", flat=True)
        )
        core_codes = set(Module.objects.filter(is_core=True).values_list("code", flat=True))
        self.assertTrue(core_codes <= active, f"النواة غير مفعّلة: {core_codes - active}")
        self.assertIn("retail", active)

        # بذرة الضرائب والمرتبات
        self.assertTrue(TaxCode.objects.filter(company=company).exists())
        self.assertTrue(WithholdingTaxRate.objects.filter(company=company).exists())

        # المدير الجديد مربوط بالشركة والفرع وبإسناد دور المدير
        manager = User.objects.get(username="newadmin")
        self.assertEqual(manager.company_id, company.pk)
        self.assertEqual(manager.branch_id, branch.pk)
        self.assertEqual(manager.role, User.Role.ADMIN)
        self.assertTrue(manager.is_staff)
        self.assertTrue(UserRole.objects.filter(company=company, user=manager, role__code="admin").exists())
        # الأدوار الافتراضية العشرة
        # 11 بعد دور موظف foreigntrade (permissions/0028، بند ٣٣) — الدور الجديد مسمّى هنا فلا يمرّ العدد وحده.
        self.assertEqual(Role.objects.filter(company=company).count(), 11)
        self.assertTrue(Role.objects.filter(company=company, code="foreigntrade_staff").exists())

        # الرد يحمل ملخص ما أُنشئ
        self.assertEqual(resp.data["company"]["name"], "شركة الإضافة")
        self.assertEqual(resp.data["branch"]["id"], branch.pk)
        self.assertEqual(resp.data["manager"]["username"], "newadmin")
        self.assertTrue(resp.data["manager"]["created"])
        self.assertEqual(resp.data["fiscal_year"]["periods"], 12)
        # الرد يعلن عدد ما أُنشئ فعلاً، لا رقمًا ثابتًا يتخلف عن الدليل.
        self.assertEqual(resp.data["accounts"], ChartOfAccount.objects.filter(company=company).count())
        self.assertGreaterEqual(resp.data["accounts"], len(DEFAULT_CHART))
        self.assertIn("retail", resp.data["modules"])

        # التدقيق: سطر إنشاء الشركة + سطور البنية
        events = set(AuditLog.objects.filter(company=company).values_list("details__event", flat=True))
        self.assertIn("company_create", events)
        self.assertIn("company_setup_main_branch", events)
        self.assertIn("company_setup_manager_created", events)
        self.assertTrue(AuditLog.objects.filter(company=company, resource_type="user_role").exists())

    def test_existing_user_without_company_is_linked_as_manager(self):
        candidate = User.objects.create_user(username="solo", password="Pass-1234-x", role=User.Role.VIEWER)

        resp = self.client.post(
            URL,
            _payload(manager_data=None, manager={"user_id": candidate.pk}),
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)

        company = Company.objects.get(name="شركة الإضافة")
        candidate.refresh_from_db()
        self.assertEqual(candidate.company_id, company.pk)
        self.assertEqual(candidate.role, User.Role.ADMIN)
        self.assertEqual(User.objects.filter(username="solo").count(), 1)
        self.assertFalse(resp.data["manager"]["created"])
        self.assertTrue(UserRole.objects.filter(company=company, user=candidate, role__code="admin").exists())

    def test_failure_midway_rolls_back_everything(self):
        """فشل أي خطوة لا يترك شركة يتيمة ولا مستخدمًا ولا سطر تدقيق."""
        before_users = User.objects.count()
        with patch("accounting.services.seed_default_chart", side_effect=RuntimeError("تعطّل الدليل")):
            with self.assertRaises(RuntimeError):
                self.client.post(URL, _payload(), format="json")

        self.assertEqual(Company.objects.count(), 0)
        self.assertEqual(Branch.objects.count(), 0)
        self.assertEqual(FiscalYear.objects.count(), 0)
        self.assertEqual(User.objects.count(), before_users)
        self.assertFalse(User.objects.filter(username="newadmin").exists())
        self.assertEqual(AuditLog.objects.count(), 0)

    def test_non_superuser_admin_is_denied(self):
        from retail.tests import make_company

        company, _, admin = make_company()
        client = APIClient()
        client.force_authenticate(user=admin)

        resp = client.post(URL, _payload(name="شركة تانية"), format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertEqual(Company.objects.count(), 1)
        self.assertEqual(Company.objects.get().pk, company.pk)

    def test_anonymous_is_denied(self):
        resp = APIClient().post(URL, _payload(), format="json")
        self.assertIn(resp.status_code, (401, 403))

    def test_duplicate_name_is_rejected(self):
        from retail.tests import make_company

        company, _, _ = make_company()
        # نفس اسم الشركة القائمة (بعد trim/lower) يُرفض بقيد الوحدة.
        resp = self.client.post(URL, _payload(name=company.name), format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("name", resp.data)
        self.assertEqual(Company.objects.count(), 1)

    def test_unknown_currency_is_rejected(self):
        resp = self.client.post(URL, _payload(currency_code="XYZ"), format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("currency_code", resp.data)
        self.assertEqual(Company.objects.count(), 0)

    def test_invalid_tax_number_is_rejected(self):
        resp = self.client.post(URL, _payload(tax_number="12345"), format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("tax_number", resp.data)

        resp = self.client.post(URL, _payload(tax_number="12AB56789"), format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("tax_number", resp.data)
        self.assertEqual(Company.objects.count(), 0)

    def test_unknown_activity_is_rejected(self):
        resp = self.client.post(URL, _payload(activities=["retail", "space"]), format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("activities", resp.data)

    def test_manager_already_in_another_company_is_rejected(self):
        from retail.tests import make_company

        _, _, admin = make_company()
        resp = self.client.post(
            URL,
            _payload(manager_data=None, manager={"user_id": admin.pk}),
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("manager", resp.data)
        self.assertEqual(Company.objects.count(), 1)

    def test_missing_manager_is_rejected(self):
        resp = self.client.post(URL, _payload(manager_data=None), format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("manager", resp.data)

    def test_duplicate_manager_username_is_rejected(self):
        from retail.tests import make_company

        make_company()  # ينشئ مستخدم admin
        resp = self.client.post(
            URL,
            _payload(manager_data={"username": "admin", "password": "Pass-1234-x"}),
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("manager_username", resp.data)

    def test_weak_manager_password_is_rejected(self):
        resp = self.client.post(
            URL,
            _payload(manager_data={"username": "weakuser", "password": "123"}),
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("manager_password", resp.data)
        self.assertEqual(Company.objects.count(), 0)

    def test_eligible_managers_lists_only_users_without_company(self):
        User.objects.create_user(username="free1", password="Pass-1234-x")
        User.objects.create_user(username="free2", password="Pass-1234-x")
        from retail.tests import make_company

        _, _, busy = make_company()

        resp = self.client.get("/api/core/companies/eligible-managers/")
        self.assertEqual(resp.status_code, 200, resp.content)
        usernames = {row["username"] for row in resp.data}
        self.assertEqual(usernames, {"free1", "free2"})
        self.assertNotIn(busy.username, usernames)
        self.assertNotIn("root", usernames)

    def test_eligible_managers_denied_for_company_admin(self):
        from retail.tests import make_company

        _, _, admin = make_company()
        client = APIClient()
        client.force_authenticate(user=admin)
        resp = client.get("/api/core/companies/eligible-managers/")
        self.assertEqual(resp.status_code, 403, resp.content)
