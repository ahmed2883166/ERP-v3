"""حارس الموديولات على التقارير وقوائمها.

العيب (بلاغ المالك ٢٦/١٢): شركة موديول النقل معطّل عندها كانت تفتح
«ربحية أصحاب العربيات» وتقرأ بياناتها. السبب: كل تقارير التطبيق تعلن
صلاحية ``reports:view`` وحدها — وهي موديول نواة مفعّل دائمًا — فتعطيل
موديول النشاط لم يكن يمسّها، وبند القائمة كان يُصفّى بالنشاط لا بالموديول،
فشركة أنشطتها تتضمن النقل وموديوله متوقف ترى التقرير وتقرأه.

الإصلاح: بند القائمة يعلن موديوله المالك (``"module"``)، والتعريف الواحد
يُخفي البند من القوائم ويرفض واجهته 403 — فلا شرط مكرَّر في كل view،
وتقرير جديد يدخل الحارس بإعلان موديوله في قائمته.
"""

from django.test import TestCase
from rest_framework.test import APIClient

from reports import urls as reports_urls

from core.activity_scope import screen_module_for_path
from modules.models import CompanyModule, Module
from modules.services import activate_module, get_company_menus
from permissions.services import invalidate_module_cache
from retail.tests import make_company

MENUS_URL = "/api/modules/my-menus/"
OWNER_PROFIT_URL = "/api/reports/owner-profitability/"
PROJECT_PROFIT_URL = "/api/reports/project-profitability/"
SALES_BY_PRODUCT_URL = "/api/reports/sales-by-product/"


class ReportModuleGuardTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = make_company()
        cls.company.activities = ["retail", "logistics", "contracting"]
        cls.company.save(update_fields=["activities"])

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    # ————— أدوات —————
    def _set_module(self, code, is_active):
        CompanyModule.objects.update_or_create(
            company=self.company,
            module=Module.objects.get(code=code),
            defaults={"is_active": is_active},
        )
        invalidate_module_cache()

    def _get(self, url):
        return self.client.get(url, format="json")

    def _menu_paths(self):
        return {menu["path"] for menu in get_company_menus(self.company, user=self.admin)}

    # ————— الحالة المبلَّغ عنها: تقرير النقل —————
    def test_owner_profitability_report_rejected_when_logistics_module_disabled(self):
        self._set_module("logistics", False)
        resp = self._get(OWNER_PROFIT_URL)
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("غير مفعّلة", str(resp.data.get("detail", "")))
        self.assertNotIn("rows", resp.data)

    def test_owner_profitability_menu_hidden_when_logistics_module_disabled(self):
        self._set_module("logistics", False)
        self.assertNotIn("/reports/owner-profitability", self._menu_paths())

    def test_owner_profitability_report_and_menu_return_when_module_activated(self):
        self._set_module("logistics", False)
        self.assertEqual(self._get(OWNER_PROFIT_URL).status_code, 403)
        activate_module(self.company, "logistics")
        invalidate_module_cache()
        self.assertEqual(self._get(OWNER_PROFIT_URL).status_code, 200)
        self.assertIn("/reports/owner-profitability", self._menu_paths())

    # ————— موديولان آخران —————
    def test_contracting_report_follows_contracting_module(self):
        self._set_module("contracting", False)
        self.assertEqual(self._get(PROJECT_PROFIT_URL).status_code, 403)
        self.assertNotIn("/reports/project-profitability", self._menu_paths())

    def test_retail_report_follows_retail_module(self):
        self._set_module("retail", False)
        self.assertEqual(self._get(SALES_BY_PRODUCT_URL).status_code, 403)
        self.assertNotIn("/reports/sales-by-product", self._menu_paths())

    def test_module_enabled_but_activity_missing_still_rejected(self):
        """الشرط موديول لا نشاط: موديول مفعّل لنشاط غير مفعّل يبقى مرفوضًا."""
        self.company.activities = ["retail"]
        self.company.save(update_fields=["activities"])
        activate_module(self.company, "logistics")
        invalidate_module_cache()
        self.assertGreaterEqual(self._get(OWNER_PROFIT_URL).status_code, 400)

    # ————— عدم كسر شركة مفعّل عندها كل حاجة —————
    def test_fully_enabled_company_keeps_its_reports(self):
        for code in ("retail", "logistics", "contracting"):
            activate_module(self.company, code)
        invalidate_module_cache()
        for url in (OWNER_PROFIT_URL, PROJECT_PROFIT_URL, SALES_BY_PRODUCT_URL):
            self.assertEqual(self._get(url).status_code, 200, url)
        paths = self._menu_paths()
        # «المبيعات حسب المنتج» اندمجت في «تحليل المبيعات» (١ يناير) وبقت
        # هي بند قائمة المبيعات الوحيد؛ المسار القديم لسه بيرد 200 (فوق).
        for path in ("/reports/owner-profitability", "/reports/project-profitability", "/reports/sales-analysis"):
            self.assertIn(path, paths)

    # ————— الحماية من تقرير جديد بلا إعلان —————
    def test_every_activity_scoped_report_resolves_to_a_real_module(self):
        """تقرير نشاط جديد بلا موديول مالك يفشل هذا الاختبار.

        الموديول يُحسم من بند القائمة (``module``) أو من نشاط الشاشة نفسه؛
        وكلاهما يجب أن يشير إلى موديول حقيقي غير نواة — وإلا صار التقرير
        بابًا خلفيًا يفتح على موديول معطّل.
        """
        from modules.models import Module

        codes = set(Module.objects.values_list("code", flat=True))
        core = set(Module.objects.filter(is_core=True).values_list("code", flat=True))
        unresolved = []
        for pattern in reports_urls.urlpatterns:
            view_class = getattr(pattern.callback, "view_class", None)
            if view_class is None or not getattr(view_class, "required_activity", None):
                continue
            owning = screen_module_for_path("/reports/" + str(pattern.pattern)) or view_class.required_activity
            if owning not in codes or owning in core:
                unresolved.append((view_class.__name__, owning))
        self.assertEqual(unresolved, [], f"تقارير نشاط بلا موديول مالك حقيقي: {unresolved}")
