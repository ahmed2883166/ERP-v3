"""اختبارات محرك الموديولات: السجل، التفعيل حسب النشاط، القوائم."""

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import accounting_settings, get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.models import CompanyModule, Module
from modules.registry import ACTIVITIES, MODULE_APPS, REGISTRY, REGISTRY_BY_CODE
from modules.services import (
    activate_activity,
    activate_core_modules,
    activate_module,
    deactivate_module,
    get_company_menus,
)
from permissions.services import assign_role, seed_default_roles


def make_company():
    company = create_company_with_setup(name=unique_company_name())
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    # بند ٣٢: استلام الشيك الوارد المؤجل يُرحّل «مدين أوراق قبض (1120) /
    # دائن العميل»، فالشركة الاختبارية تربط الحساب كأن دليل حساباتها اتظبط،
    # وإلا كل تست بيفعّل الشيك المؤجل بيفشل على ربط لا يخصه.
    settings_row = accounting_settings(company)
    settings_row.notes_receivable_account = get_account(company, "1120")
    settings_row.save(update_fields=["notes_receivable_account"])
    activate_core_modules(company)
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin",
        password="pass1234",
        role=User.Role.ADMIN,
        company=company,
        branch=branch,
    )
    assign_role(user, roles["admin"], company, branch)
    return company, user


class RegistryTests(TestCase):
    def test_every_app_has_manifest(self):
        # كل تطبيق في MODULE_APPS يحمل MODULE_META بكود مطابق لاسم التطبيق
        self.assertEqual(len(REGISTRY), len(MODULE_APPS))
        self.assertEqual(
            {m["code"] for m in REGISTRY},
            set(MODULE_APPS),
        )
        for entry in REGISTRY:
            self.assertIn("name_ar", entry)
            self.assertIn("menus", entry)
            self.assertIn("version", entry)

    def test_registry_synced_to_db(self):
        # المزامنة التلقائية (post_migrate) أنشأت كل الموديولات في قاعدة البيانات
        codes = set(Module.objects.values_list("code", flat=True))
        self.assertEqual(codes, set(MODULE_APPS))
        # المثال الحيّ: المطعم موجود كموديول قابل للتفعيل
        self.assertIn("restaurant", codes)
        self.assertIn("permissions", codes)
        self.assertIn("retail", REGISTRY_BY_CODE)

    def test_activities_cover_modules(self):
        activity_codes = {a["code"] for a in ACTIVITIES}
        module_activities = {m["activity"] for m in REGISTRY if m["activity"]}
        self.assertEqual(module_activities, activity_codes)

    def test_restaurant_activity_blurb_does_not_promise_cogs(self):
        """RES-11: المطعم يرحّل بيعًا وضريبة وخزينة فقط — لا مخزون ولا تكلفة بضاعة.

        وصف النشاط يصل للمالك عبر ``sync_registry`` ← ``ActivityType``، فادعاؤه
        «تكلفة بضاعة في الدفاتر» كان يَعِد بقيد لا يُرحَّل أبدًا:
        ``post_restaurant_order`` لا يمسّ 1200 ولا 5000.
        """
        blurb = next(a for a in ACTIVITIES if a["code"] == "restaurant")["description_ar"]
        self.assertNotIn("تكلفة بضاعة في الدفاتر", blurb)
        self.assertIn("بلا مخزون", REGISTRY_BY_CODE["restaurant"]["description_ar"])


class ActivationTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_activate_retail_activity(self):
        activate_activity(self.company, "retail")
        active = set(
            CompanyModule.objects.filter(company=self.company, is_active=True).values_list("module__code", flat=True)
        )
        self.assertIn("retail", active)
        # الاعتمادات تُفعّل معه (المحاسبة والخزينة والشركاء من النواة أصلًا)
        self.assertIn("accounting", active)
        self.assertIn("treasury", active)
        self.assertIn("partners", active)

    def test_activate_restaurant_activity(self):
        # إثبات عملي: نشاط جديد يُفعّل ويظهر في القوائم دون أي تعديل آخر
        activate_activity(self.company, "restaurant")
        menus = get_company_menus(self.company)
        paths = {m["path"] for m in menus}
        self.assertIn("/restaurant/menu-items", paths)
        self.assertIn("/restaurant/orders", paths)

    def test_deactivate_core_refused(self):
        with self.assertRaises(ValueError):
            deactivate_module(self.company, "accounting")

    def test_sync_registry_activates_new_core_module_for_old_company(self):
        # شركة أُنشئت قبل موديول نواة جديد (محاكاة: حذف تفعيل backup)
        # — مزامنة السجل تفعّله لها، فتظهر قائمته.
        from modules.services import sync_registry

        CompanyModule.objects.filter(
            company=self.company,
            module__code="backup",
        ).delete()
        paths = {m["path"] for m in get_company_menus(self.company)}
        self.assertNotIn("/backup", paths)
        sync_registry()
        paths = {m["path"] for m in get_company_menus(self.company)}
        self.assertIn("/backup", paths)

    def test_activate_activity_resyncs_flushed_registry(self):
        # محاكاة تفريغ جداول السجل (بعد TransactionTestCase في CI):
        # التفعيل يعيد مزامنة السجل بدل الصمت، فلا تُرفض الواجهات 403.
        CompanyModule.objects.all().delete()
        Module.objects.all().delete()
        activate_core_modules(self.company)
        activate_activity(self.company, "retail")
        active = set(
            CompanyModule.objects.filter(company=self.company, is_active=True).values_list("module__code", flat=True)
        )
        self.assertIn("retail", active)
        self.assertIn("purchasing", active)
        self.assertIn("accounting", active)

    def test_deactivate_activity_module(self):
        activate_module(self.company, "retail")
        deactivate_module(self.company, "retail")
        self.assertFalse(CompanyModule.objects.get(company=self.company, module__code="retail").is_active)

    def test_direct_activation_rejects_unavailable_module(self):
        Module.objects.filter(code="price_lists").update(is_available=False)

        with self.assertRaisesRegex(ValueError, "غير متاح.*price_lists"):
            activate_module(self.company, "price_lists")
        self.assertFalse(CompanyModule.objects.filter(company=self.company, module__code="price_lists").exists())

    def test_direct_activation_rejects_unavailable_dependency(self):
        Module.objects.filter(code="retail").update(is_available=False)

        with self.assertRaisesRegex(ValueError, "غير متاح.*retail"):
            activate_module(self.company, "price_lists")
        self.assertFalse(
            CompanyModule.objects.filter(company=self.company, module__code__in=["price_lists", "retail"]).exists()
        )

    def test_available_api_lists_restaurant(self):
        resp = self.client.get("/api/modules/available/")
        self.assertEqual(resp.status_code, 200)
        codes = {m["code"] for m in resp.data}
        self.assertIn("restaurant", codes)
        self.assertIn("retail", codes)
        self.assertIn("permissions", codes)

    def test_my_menus_only_active_modules(self):
        resp = self.client.get("/api/modules/my-menus/")
        paths = {m["path"] for m in resp.data}
        self.assertNotIn("/retail/products", paths)  # التجزئة غير مفعّلة بعد
        trial_balance_menus = [m for m in resp.data if m["path"] == "/accounting/trial-balance"]
        self.assertEqual(len(trial_balance_menus), 1)
        self.assertEqual(trial_balance_menus[0]["module"], "reports")
        # الأصول الثابتة من النواة (المرحلة 5): قوائمها ظاهرة لكل شركة.
        self.assertIn("/assets/register", paths)
        self.assertIn("/assets/depreciation", paths)
        self.assertIn("/assets/reports", paths)
        activate_activity(self.company, "retail")
        resp = self.client.get("/api/modules/my-menus/")
        paths = {m["path"] for m in resp.data}
        self.assertIn("/retail/products", paths)
        self.assertIn("/retail/pos", paths)
