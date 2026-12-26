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

    مصدران يتكاملان ولا يتناقضان: حقل ``Company.activities`` (يضبطه مسار
    تفعيل النشاط)، وموديولات النشاط المفعّلة فعلًا في ``CompanyModule``
    (سجل الموديولات نفسه: ``MODULE_META["activity"]``). الثاني يغطي
    التفعيل الذي تم من مسار الموديولات أو من بيانات قديمة، فلا يظهر بند
    نشاط لشركة نشاطها مفعّل، ولا يمر بند نشاط غير مفعّل.
    """
    if company is None or not getattr(company, "pk", None):
        return {code for code in (getattr(company, "activities", None) or []) if code}
    codes = {code for code in (company.activities or []) if code}
    from modules.models import CompanyModule

    # موديول «حزمة» يُفعَّل بترخيص نشاط آخر (المشتريات مع الطبي/الاستيراد)
    # لا يُحسب نشاطه نشاطًا للشركة: كان يفتح شاشات التجزئة لعميل طبي.
    bundled_only = _bundle_only_module_codes()
    codes |= {
        activity_code
        for module_code, activity_code in CompanyModule.objects.filter(
            company=company,
            is_active=True,
            module__activity__isnull=False,
        ).values_list("module__code", "module__activity__code")
        if module_code not in bundled_only
    }
    return codes


def _bundle_only_module_codes():
    """موديولات تظهر في ``bundled_modules`` لموديول نشاط آخر."""
    from modules.registry import REGISTRY_BY_CODE

    codes = set()
    for meta in REGISTRY_BY_CODE.values():
        for code in (meta or {}).get("bundled_modules") or []:
            codes.add(code)
    return codes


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
