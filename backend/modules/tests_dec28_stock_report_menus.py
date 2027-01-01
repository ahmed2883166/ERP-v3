"""تقارير المخزون السبعة في القائمة — تظهر لأي شركة عندها مخزون.

قرار أحمد (٢٨ ديسمبر ٢٠٢٦): «طيب مهو ممكن يكون تجاري بس» — شركته تجارية،
وتقارير المخزون مايصحّش تبقى مربوطة بالتجزئة وحدها. البنود السبعة بقت
بتقبل صلاحية المخازن كمان (`modules_any: ["warehouses", "retail"]`)، فمستخدم
عنده `warehouses:view` بلا `retail:view` يشوفها.

ملاحظة مثبَّتة بالكود: النشاط التجاري في السجل هو `retail` نفسه واسمه
«تجارة وتجزئة» (`modules/registry.py:99-100` + `retail/module_meta.py:2-5`)،
والمخزون (الأصناف/الطبقات/الجرد) كله في تطبيق `retail`. فشركة «تجاري»
بتفعّل نشاط `retail` وموديول `retail`، وده اللي يخلي المخزون يشتغل.
"""

from django.test import TestCase

from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.registry import REGISTRY_BY_CODE
from modules.services import activate_activity, activate_core_modules, get_company_menus

STOCK_REPORT_PATHS = {
    "/reports/stock",
    "/reports/stock-ledger",
    "/reports/dead-stock",
    "/reports/inventory-turnover",
    "/reports/batch-reconciliation",
    "/reports/reorder-suggestions",
    "/reports/inventory-book-value-reconciliation",
}


def make_company(activity: str | None):
    company = create_company_with_setup(name=unique_company_name())
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    activate_core_modules(company)
    if activity:
        activate_activity(company, activity)
    company.refresh_from_db()
    return company


class StockReportMenusTests(TestCase):
    def test_trading_company_sees_the_seven_stock_reports(self):
        """شركة تجارية (نشاط retail + موديول retail) تشوف السبعة."""
        company = make_company("retail")
        paths = {menu["path"] for menu in get_company_menus(company)}
        self.assertEqual(STOCK_REPORT_PATHS - paths, set(), "تقارير مخزون ناقصة لشركة تجارية")

    def test_company_without_inventory_activity_does_not_see_them(self):
        """شركة خدمات بلا مخزون: البنود السبعة ما توصلش للقائمة."""
        company = make_company("services")
        paths = {menu["path"] for menu in get_company_menus(company)}
        self.assertEqual(STOCK_REPORT_PATHS & paths, set(), "تقارير مخزون ظهرت لشركة بلا مخزون")

    def test_stock_reports_accept_warehouses_permission(self):
        """البنود السبعة تقبل موديول المخازن كمان، لا retail وحده."""
        menus = {menu["key"]: menu for menu in REGISTRY_BY_CODE["reports"]["menus"]}
        keys = [
            "stock-report",
            "stock-ledger",
            "dead-stock",
            "inventory-turnover",
            "batch-reconciliation",
            "reorder-suggestions",
            "inventory-book-value-reconciliation",
        ]
        for key in keys:
            menu = menus[key]
            owners = menu.get("modules_any") or []
            self.assertIn("warehouses", owners, f"{key}: لازم يقبل صلاحية المخازن")
            self.assertIn("retail", owners, f"{key}: لازم يفضل يقبل صلاحية التجزئة")


class PurchaseReportMenusTests(TestCase):
    """تقارير المشتريات تفتح بصلاحية المشتريات كمان (٢٨/١٢).

    كانت مالكها `retail`، فشركة مطعم/طبي/مقاولات بتشتري فعلًا (purchasing
    كوريث لـretail) ما كانتش تشوفها.
    """

    PURCHASE_PATHS = {
        "/reports/purchase-analytics",
        "/reports/purchase-price-variance",
        "/reports/top-suppliers",
    }

    def test_purchase_reports_accept_purchasing_permission(self):
        menus = {menu["key"]: menu for menu in REGISTRY_BY_CODE["reports"]["menus"]}
        for key in ("purchase-analytics", "purchase-price-variance", "top-suppliers"):
            owners = menus[key].get("modules_any") or []
            self.assertIn("purchasing", owners, f"{key}: لازم يقبل صلاحية المشتريات")
            self.assertIn("retail", owners, f"{key}: لازم يفضل يقبل صلاحية التجزئة")

    def test_purchase_reports_reach_a_restaurant_company(self):
        """شركة مطعم (بتشتري مكونات) تشوف تقارير المشتريات."""
        company = make_company("restaurant")
        paths = {menu["path"] for menu in get_company_menus(company)}
        self.assertEqual(self.PURCHASE_PATHS - paths, set(), "تقارير مشتريات ناقصة لشركة مطعم")


class CoreReportDataGateTests(TestCase):
    """تقارير الأصول/العهد تظهر بس لو الشركة عندها بياناتها.

    قرار ٢٨/١٢: تقارير الموارد البشرية (ضريبة كسب العمل / استحقاقات
    الموظفين / التأمينات) **ما تتخفيش أبدًا** حتى لو الشركة بلا موظفين —
    الاختفاء أسوأ من تقرير فاضي (أحمد شكّ إن بنود «مش موجودة» في القوائم).
    """

    GATED_PATHS = {
        "/reports/period-depreciation",
        "/reports/custody-petty-cash-aging",
    }

    HR_PATHS = {
        "/reports/payroll-tax",
        "/reports/employee-earnings",
        "/reports/social-insurance",
    }

    def test_gated_reports_carry_their_data_flag(self):
        menus = {menu["path"]: menu for menu in REGISTRY_BY_CODE["reports"]["menus"]}
        expected = {
            "/reports/period-depreciation": "assets",
            "/reports/custody-petty-cash-aging": "custody",
        }
        for path, flag in expected.items():
            self.assertEqual(menus[path].get("requires_data"), flag, path)

    def test_hr_reports_have_no_data_gate(self):
        menus = {menu["path"]: menu for menu in REGISTRY_BY_CODE["reports"]["menus"]}
        for path in self.HR_PATHS:
            self.assertNotIn("requires_data", menus[path], f"{path}: تقرير موارد بشرية اتقيّد ببيانات")

    def test_fresh_company_does_not_get_empty_core_reports(self):
        """شركة جديدة بلا أصول ولا عهد: تقارير الأصول/العهد ما تظهرش."""
        company = make_company("retail")
        paths = {menu["path"] for menu in get_company_menus(company)}
        self.assertEqual(self.GATED_PATHS & paths, set(), "تقارير نواة فاضية ظهرت لشركة جديدة")

    def test_fresh_company_still_sees_hr_reports(self):
        """شركة بلا موظفين: تقارير الموارد البشرية موجودة في القائمة."""
        company = make_company("retail")
        paths = {menu["path"] for menu in get_company_menus(company)}
        self.assertEqual(self.HR_PATHS - paths, set(), "تقارير موارد بشرية اختفت لشركة بلا موظفين")
