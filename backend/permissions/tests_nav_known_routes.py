"""كل بند قائمة يعيده الخادم لازم يكون مسجّلًا في KNOWN_ROUTES بالواجهة.

`nav.ts` يخفي أي مسار غير مسجّل في `KNOWN_ROUTES`، فبند موجود في
`module_meta` ومساره مبني في `App.tsx` كان يختفي من القائمة بلا أي خطأ:
حصل مع «الأقساط» و«المبادلات» (تجارة السيارات) و«فقد المواد» و«تكاليف
الموارد» (المقاولات). الاختبار يقارن قوائم السجل نفسه بالقائمة المسجّلة،
فأي بند جديد يُنسى تسجيله يسقط هنا بدل ما يختفي من شاشة المستخدم.
"""

import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

from modules.registry import REGISTRY

FRONTEND = Path(settings.BASE_DIR).parent / "frontend" / "src"
NAV_TS = FRONTEND / "nav.ts"
APP_TSX = FRONTEND / "App.tsx"

# مسارات مسجّلة في KNOWN_ROUTES ولها Route في App.tsx، لكنها عمدًا ليست بندًا
# في القائمة: شاشة فرعية تُفتح من داخل شاشة أم، أو شاشة إنشاء/تفاصيل، أو صفحة
# المستخدم. تُضاف هنا بعد مراجعة، لا لتسكيت الفحص.
SUBPAGES = {
    "/contracting/material-issue-returns",  # شاشة فرعية من صرفيات المواد
    "/foreigntrade/lcs/new",  # شاشة إنشاء اعتماد
    "/foreigntrade/shipments/new",  # شاشة إنشاء شحنة
    "/logistics/waybills/from-shipment",  # إنشاء بوليصة من شحنة
    "/me",  # صفحة المستخدم
    "/prepaid/scenarios",  # سيناريوهات المصروف المقدم
    # تقارير المقارنة خيار داخل القوائم المالية، لا بندًا مستقلًا.
    "/reports/balance-sheet-comparison",
    "/reports/income-statement-comparison",
    "/reports/trial-balance-comparison",
    # يبقى هنا حتى يدخل بند «سداد تأمينات الموظفين» في module_meta (PR #798).
    "/hr/insurance-settlements",
    # شاشات تصل من تاب «التقارير» جوه الموديول نفسه (٢٩/١٢): بدل المكافآت
    # والعطلات وكشوف التوقيعات وتقارير المرتبات — بند مستقل لكل واحدة كان
    # بيكررها في مجموعة «التقارير» العليا.
    "/hr/holiday-allowances",
    "/reports/bonus-report",
    "/reports/overtime-sheet",  # كشف الإضافي — من تاب التقارير
    "/reports/allowance-sheet",  # كشف الجمع — من تاب التقارير
    "/reports/insurance-wage-report",
    "/reports/payroll-cycle-report",
    "/reports/salary-increase-report",
    "/reports/signature-sheets",
    # يدخلان كبنود مع فرع feat/foreigntrade-menu-items؛ يُحذفان من هنا بعده.
    "/foreigntrade/lc-margins",
    "/foreigntrade/cost-payments",
    # شاشات اتوحّدت أو بقت تابّات (٢٧/١٢): المسار فضل حيّ كتحويل للشاشة
    # الجديدة (App.tsx) عشان الإشارات المرجعية، فمفيش له بند قائمة مستقل.
    "/reports/ar-aging",  # ← «أعمار موحدة» (/reports/unified-aging)
    "/reports/ap-aging",  # ← «أعمار موحدة» (/reports/unified-aging)
    "/retail/stock",  # ← «تقرير المخزون» (/reports/stock) في تاب تقارير المخازن
    "/retail/stock-movements",  # ← «دفتر حركة المخزون» (/reports/stock-ledger)
    # «المبيعات حسب المنتج/العميل/الفترة» ما بقوش بنود قائمة (١ يناير): الأرقام
    # كلها في «تحليل المبيعات» (/reports/sales-analysis) بنفس الأعمدة وزيادة.
    "/reports/sales-by-product",
    "/reports/sales-by-customer",
    "/reports/sales-by-period",
    "/contracting/cost-report",  # ← «ربحية المشاريع» بفلتر المشروع
    "/hr/annual-ledger",  # ← «كشف حساب» بنوع الطرف: موظف
    # شاشات إعدادات المرتبات الخمس بقت تابات داخل «إعدادات المرتبات»
    # (قرار أحمد ٢٨/١٢): المسارات فضلت شغالة للإشارات المرجعية، وبند القائمة
    # الوحيد هو /hr/payroll-settings.
    "/hr/payroll-components",
    "/hr/payroll-components/assign",
    "/hr/rules",
    "/hr/insurance",
    "/hr/tax-settings",
}


class NavKnownRoutesTests(SimpleTestCase):
    def test_every_menu_path_is_registered_in_known_routes(self):
        source = NAV_TS.read_text(encoding="utf-8")
        # جسم KNOWN_ROUTES وحده: من `new Set([` إلى أول `]);` بعده.
        body = source.split("export const KNOWN_ROUTES", 1)[1].split("]);", 1)[0]
        known = set(re.findall(r'"(/[^"]*)"', body))
        self.assertIn("/", known, "تعذّر قراءة KNOWN_ROUTES من nav.ts")

        hidden = sorted(
            f"{entry['code']}: {menu['path']}"
            for entry in REGISTRY
            for menu in (entry.get("menus") or [])
            if menu.get("path") and menu["path"] not in known
        )
        self.assertEqual(
            hidden,
            [],
            "بند قائمة غير مسجّل في KNOWN_ROUTES يختفي من القائمة الجانبية: " + ", ".join(hidden),
        )

    def test_every_registered_screen_has_a_menu_item(self):
        """الاتجاه الآخر: شاشة مسجّلة ولها Route — لازم يكون لها بند يوصلها."""
        source = NAV_TS.read_text(encoding="utf-8")
        body = source.split("export const KNOWN_ROUTES", 1)[1].split("]);", 1)[0]
        known = set(re.findall(r'"(/[^"]*)"', body))
        routes = set(re.findall(r'<Route\s+path="([^"]+)"', APP_TSX.read_text(encoding="utf-8")))
        menu_paths = {menu["path"] for entry in REGISTRY for menu in (entry.get("menus") or []) if menu.get("path")}
        orphans = sorted(known & routes - menu_paths - SUBPAGES)
        self.assertEqual(
            orphans,
            [],
            "شاشة مسجّلة وموجودة بلا بند قائمة يوصلها: " + ", ".join(orphans),
        )
