"""بنود الأنشطة — مصدر واحد لخريطة «موديول ← نشاط» و«بند قائمة ← نشاط».

بعض الشاشات تخص نشاطًا معينًا لا كل الشركات: أعمار ذمم المرضى (طبي)،
أعمار ذمم مقاولي الباطن (مقاولات)، تقارير المبيعات والمخزون (تجارة)،
التكاليف الإضافية (مشتريات). كانت تعيش في موديولات النواة (reports /
procurement / warehouses) المفعّلة لكل شركة، فتظهر لشركة نشاطها مختلف
أو بلا نشاط أصلًا.

القاعدة هنا مرة واحدة:
  * الموديول: نشاطه في ``MODULE_META["activity"]`` (يُفعّل ويُوقف مع النشاط).
  * بند القائمة: ``{"activity": "medical"}`` يعني «لا يظهر إلا لشركة
    مفعّل عندها هذا النشاط».
  * السيرفر: ``core.api_guards.ActivityGateViewMixin`` يرفض الطلب على
    شاشة نشاط غير مفعّل — الإخفاء في الواجهة ليس حماية.

تصفية القوائم تجمع شرطي البلد والنشاط معًا (انظر ``visible_menus_for_company``).
"""


class ActivityScopeError(ValueError):
    """بند يخص نشاطًا غير مفعّل لشركة (أو نشاط غير معروف)."""


def company_activities(company):
    """رموز أنشطة الشركة المفعّلة.

    المصدر الرسمي حقل ``Company.activities`` (يضبطه مسار تفعيل النشاط).
    موديول يُفعَّل تبعًا لنشاط آخر — اعتمادًا أو حزمة (المشتريات مع الطبي،
    وموديول التجزئة الذي تعتمد عليه المشتريات) — لا يمنح نشاطه للشركة،
    وإلا ظهرت شاشات التجزئة لعميل طبي أو لمطعم. للشركات القديمة التي بلا
    حقل أنشطة نستنبط من موديولات النشاط المفعّلة كما كان.
    """
    if company is None or not getattr(company, "pk", None):
        return {code for code in (getattr(company, "activities", None) or []) if code}
    codes = {code for code in (company.activities or []) if code}
    if codes:
        # الحقل هو المصدر الرسمي للترخيص: موديول يُفعَّل كاعتماد أو حزمة
        # (المشتريات مع الطبي، والتجزئة تحتها) لا يمنح نشاطه للشركة.
        return codes
    from modules.models import CompanyModule

    # شركة قديمة بلا حقل أنشطة: نستنبط من الموديولات المفعّلة كما كان.
    return set(
        CompanyModule.objects.filter(
            company=company,
            is_active=True,
            module__activity__isnull=False,
        ).values_list("module__activity__code", flat=True)
    )


def company_has_activity(company, activity):
    """هل نشاط البند مفعّل للشركة؟ بلا نشاط = بند عام."""
    if not activity:
        return True
    return activity in company_activities(company)


def assert_activity_active(company, activity):
    """يرفع ActivityScopeError برسالة عربية إن كان نشاط البند غير مفعّل."""
    if company_has_activity(company, activity):
        return
    from modules.registry import ACTIVITIES

    name = next((a.get("name_ar") for a in ACTIVITIES if a["code"] == activity), activity)
    raise ActivityScopeError(f"هذه الشاشة تخص نشاط «{name}» — فعّل النشاط للشركة أولًا.")


def menu_visible_for_company(company, menu):
    """بند القائمة يظهر لشركة إن كان من بلدها وإن كان نشاطه مفعّلًا عندها."""
    from core.country_features import menu_visible

    if not menu_visible(getattr(company, "country", None), menu):
        return False
    return company_has_activity(company, (menu or {}).get("activity"))


def visible_menus_for_company(company, menus, activities=None):
    """بنود القوائم التي تظهر لشركة: بلدها ونشاطاتها المفعّلة فقط.

    activities: أنشطة الشركة محسوبة مسبقًا. قائمة الموديولات تمرّ على كل
    موديول، فحسابها لكل موديول كان استعلامًا إضافيًا لكل صف.
    """
    from core.country_features import menu_visible

    country = getattr(company, "country", None)
    if activities is None:
        activities = company_activities(company)
    visible = []
    for menu in menus or []:
        menu = menu or {}
        if not menu_visible(country, menu):
            continue
        activity = menu.get("activity")
        if activity and activity not in activities:
            continue
        visible.append(menu)
    return visible


# خريطة «مسار شاشة ← الموديول المالك» — تُبنى من بيانات القوائم نفسها.
#
# بند القائمة يحمل ``"module": "<code>"`` حين تخص الشاشة موديولًا غير
# الموديول الذي يعرض البند (تقرير النقل داخل موديول «التقارير» النواة،
# مثلًا). التعريف الواحد يكفي لشيئين: إخفاء البند من القوائم، ورفض
# واجهته على السيرفر — فلا يُكرَّر الشرط في كل view.
_SCREEN_MODULE_MAP = None


def normalize_screen_path(path):
    """مسار الشاشة بصيغة القوائم: بلا ``/api`` وبلا شرطة أخيرة."""
    path = (path or "").split("?", 1)[0].rstrip("/")
    if path.startswith("/api/"):
        path = path[len("/api") :]
    return path


def _screen_module_map():
    global _SCREEN_MODULE_MAP
    if _SCREEN_MODULE_MAP is None:
        from modules.registry import REGISTRY

        mapping = {}
        for module in REGISTRY:
            for menu in module.get("menus") or []:
                menu = menu or {}
                code = menu.get("module")
                path = menu.get("path")
                if code and path:
                    mapping[normalize_screen_path(path)] = code
        _SCREEN_MODULE_MAP = mapping
    return _SCREEN_MODULE_MAP


def screen_module_for_path(path):
    """كود الموديول المالك لشاشة من مسارها، أو None لشاشة النواة."""
    return _screen_module_map().get(normalize_screen_path(path))


def menu_owning_module(menu):
    """الموديول المالك لبند قائمة (أو None لبند الموديول نفسه)."""
    return (menu or {}).get("module")
