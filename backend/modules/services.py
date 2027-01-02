"""خدمات محرك الموديولات: المزامنة، التفعيل، القوائم."""

from django.db import transaction
from django.utils import timezone

from core import entitlements
from core.activity_scope import menu_owning_module, visible_menus_for_company
from core.country_features import (
    CountryFeatureError,
    assert_module_supports_country,
    module_supports_country,
)

from .models import ActivityType, CompanyModule, Module
from .registry import ACTIVITIES, REGISTRY, REGISTRY_BY_CODE, VALID_ACTIVITIES

__all__ = [
    "VALID_ACTIVITIES",
    "sync_registry",
    "activate_module",
    "deactivate_module",
    "activate_activity",
    "activate_core_modules",
    "get_active_modules",
    "get_company_menus",
]


def sync_registry(**kwargs):
    """مزامنة سجل الموديولات (registry.py) إلى قاعدة البيانات.
    تُستدعى تلقائيًا بعد كل migrate عبر post_migrate."""
    for activity in ACTIVITIES:
        ActivityType.objects.update_or_create(
            code=activity["code"],
            defaults={
                "name_ar": activity["name_ar"],
                "name_en": activity["name_en"],
                "description_ar": activity.get("description_ar", ""),
            },
        )
    for entry in REGISTRY:
        activity = None
        if entry.get("activity"):
            activity = ActivityType.objects.filter(code=entry["activity"]).first()
        Module.objects.update_or_create(
            code=entry["code"],
            defaults={
                "name_ar": entry["name_ar"],
                "name_en": entry["name_en"],
                "activity": activity,
                "version": entry["version"],
                "description_ar": entry.get("description_ar", ""),
                "is_core": entry.get("is_core", False),
                "dependencies": entry.get("dependencies", []),
                "menus": entry.get("menus", []),
                "is_available": True,
            },
        )

    # موديولات النواة مفعّلة دائمًا لكل شركة — فعّل أي موديول نواة جديد
    # (مثل backup) للشركات القائمة التي أُنشئت قبله؛ الشركات الجديدة
    # تُفعَّل عند إنشائها عبر activate_core_modules. بلا هذا كانت قائمة
    # موديول نواة جديد لا تظهر إلا للشركات المنشأة بعده.
    from django.apps import apps as django_apps

    Company = django_apps.get_model("core", "Company")
    CompanyModule = django_apps.get_model("modules", "CompanyModule")
    core_modules = Module.objects.filter(is_core=True, is_available=True)
    for company in Company.objects.all():
        for module in core_modules:
            CompanyModule.objects.update_or_create(
                company=company,
                module=module,
                defaults={"is_active": True},
            )


def _activity_label(activity_code: str) -> str:
    row = ActivityType.objects.filter(code=activity_code).first()
    return row.name_ar if row is not None else activity_code


def _activate_with_deps(company, module, _seen=None, *, covered_by=None):
    """تفعيل موديول مع كل اعتماداته (تكرار آمن).

    covered_by: النشاط الذي يغطي ترخيص هذه الشجرة — يُمرَّر لموديولات
    ``bundled_modules`` وما تحتها فقط. الموديول المُحزَّم (مثل المشتريات
    مع المطعم) يأتي ضمن نشاط النشاط المُرَخَّص نفسه، فلا يُطالب العميل
    بترخيص نشاط آخر ليعمل نشاطه.
    """
    _seen = _seen or set()
    if module.code in _seen:
        return
    if not module.is_available:
        raise ValueError(f"الموديول غير متاح: {module.name_ar} ({module.code})")
    # موديول نشاط غير مرخّص لا يُفعّل — التفعيل المباشر للموديول طريق
    # آخر لفتح نشاط خارج الترخيص غير مسار «تفعيل النشاط».
    if module.activity_id:
        code = covered_by or module.activity.code
        entitlements.assert_activity_allowed(code, label=_activity_label(code))
    _seen.add(module.code)
    for dep_code in module.dependencies:
        dep = Module.objects.filter(code=dep_code).first()
        if dep is not None:
            _activate_with_deps(company, dep, _seen, covered_by=covered_by)
    # موديولات الحزمة: ما يلزم النشاط ليعمل من أول يوم (بند ٢٩ — المطعم
    # لا يشتري مكوناته بلا مشتريات). تُفعَّل بترخيص النشاط نفسه.
    bundle_cover = covered_by or (module.activity.code if module.activity_id else None)
    for bundled_code in (REGISTRY_BY_CODE.get(module.code) or {}).get("bundled_modules") or []:
        bundled = Module.objects.filter(code=bundled_code).first()
        if bundled is not None:
            _activate_with_deps(company, bundled, _seen, covered_by=bundle_cover)
    CompanyModule.objects.update_or_create(
        company=company,
        module=module,
        defaults={"is_active": True, "activated_at": timezone.now()},
    )


@transaction.atomic
def activate_module(company, code: str):
    """تفعيل موديول لشركة (مع اعتماداته). يرفع ValueError للكود غير المعروف
    أو للموديول غير المتاح أو الذي يخص بلدًا غير بلد الشركة."""
    module = Module.objects.filter(code=code).first()
    if module is None:
        raise ValueError(f"موديول غير معروف: {code}")
    _assert_module_country(company, module)
    _activate_with_deps(company, module)
    # تفعيل موديول النقل وحده (من شاشة الوحدات) مسار تفعيل آخر: يربط
    # حسابات البوليصة كما يفعل تفعيل النشاط، وإلا توقف أول تسليم.
    if module.code == "logistics":
        _bind_logistics_defaults(company)
    return module


def _assert_module_country(company, module):
    """حارس البلد: الموديول المخصص لبلاد أخرى لا يُفعّل على السيرفر.

    البيان من السجل (registry) لا من صف قاعدة البيانات، فالسجل هو المصدر
    الوحيد لتعريف الموديول. البند بلا ``countries`` موديول عام.
    """
    meta = REGISTRY_BY_CODE.get(module.code) or {}
    try:
        assert_module_supports_country(company.country, meta)
    except CountryFeatureError as exc:
        raise ValueError(str(exc)) from None


@transaction.atomic
def deactivate_module(company, code: str):
    """إيقاف موديول لشركة. موديولات النواة لا يمكن إيقافها.

    الموديولات التي تعتمد عليه (`Module.dependencies`) تُفحص كما في
    التفعيل: إيقاف موديول تحتاجه موديولات نشطة يتركها تعمل بواجهاتها على
    بيانات ناقصة، وهو نفس ما يمنعه مسار التفعيل.
    """
    module = Module.objects.filter(code=code).first()
    if module is None:
        raise ValueError(f"موديول غير معروف: {code}")
    if module.is_core:
        raise ValueError("لا يمكن إيقاف موديولات النواة.")
    dependents = [
        dependent.code
        for dependent in Module.objects.filter(dependencies__contains=[module.code])
        if CompanyModule.objects.filter(company=company, module=dependent, is_active=True).exists()
    ]
    if dependents:
        raise ValueError("لا يمكن إيقاف الموديول: موديولات نشطة تعتمد عليه (" + "، ".join(sorted(dependents)) + ").")
    CompanyModule.objects.update_or_create(company=company, module=module, defaults={"is_active": False})
    return module


def _ensure_registry():
    """ضمان وجود صفوف السجل قبل التفعيل.

    بذرها الأصلي عبر post_migrate؛ وغيابها (قاعدة فُرّغت جداولها
    كما يحدث بعد اختبار TransactionTestCase) كان يجعل التفعيل
    لا يفعل شيئًا بصمت، فتُرفض واجهات النشاط 403 رغم تفعيله.
    """
    if not Module.objects.exists():
        sync_registry()


@transaction.atomic
def activate_activity(company, activity_code: str):
    """تفعيل كل موديولات نشاط معيّن (مثلاً retail → retail)."""
    if activity_code not in VALID_ACTIVITIES:
        raise ValueError(f"نشاط غير معروف: {activity_code}")
    entitlements.assert_activity_allowed(activity_code, label=_activity_label(activity_code))
    _ensure_registry()
    modules = Module.objects.filter(activity__code=activity_code, is_available=True)
    activated_codes = set()
    for module in modules:
        # نشاط فيه موديول مخصص لبلد آخر (مستقبلًا): لا يُفعّل بالخطأ.
        if not module_supports_country(company.country, REGISTRY_BY_CODE.get(module.code) or {}):
            continue
        _activate_with_deps(company, module)
        activated_codes.add(module.code)
    if "foreigntrade" in activated_codes:
        _bind_foreigntrade_defaults(company)
    if "logistics" in activated_codes:
        _bind_logistics_defaults(company)
    # الحقل هو مصدر ترخيص النشاط (انظر core.activity_scope): تفعيل النشاط
    # من أي مسار يسجّله، وإلا بقيت الشركة «بلا أنشطة» فتُستنبط أنشطتها من
    # الموديولات المفعّلة — وهي تشمل موديولات جرّتها الاعتمادات.
    current = list(company.activities or [])
    if activity_code not in current:
        company.activities = [*current, activity_code]
        company.save(update_fields=["activities"])


def _bind_logistics_defaults(company):
    """ربط حسابات البوليصة الافتراضية عند تفعيل نشاط النقل.

    تسليم أول بوليصة لشركة جديدة كان يُرفض «اربط حساب تكلفة النقل من دليل
    الحسابات» قبل أن يوجد في البرنامج ما يربطه، فيتوقف المالك عند أول بوليصة
    (بند الربط المجمع ٢). التفعيل يربط حسابات مسار التسليم الأربعة على أرصدة
    قياسية، وكل ربط يبقى قابلًا للتغيير من ربط الحسابات المحاسبية. الربط
    اليدوي القائم لا يُستبدل.
    """
    from accounting.services import TRANSPORT_COST_CODE, accounting_settings, get_or_create_account

    defaults = (
        ("transport_cost_account", TRANSPORT_COST_CODE),
        ("unbilled_revenue_account", "4010"),
        ("unbilled_receivable_account", "1230"),
        ("owner_payable_account", "2000"),
    )
    settings_row = accounting_settings(company)
    changed = []
    for field, code in defaults:
        if getattr(settings_row, f"{field}_id", None):
            continue
        try:
            account = get_or_create_account(company, code)
        except ValueError:
            # دليل حسابات الشركة لا يحمل الحساب (دليل مخصّص أو شركة قديمة):
            # الربط تحسين لا شرط للتفعيل — تفعيل النشاط لا يسقط بسببه.
            continue
        setattr(settings_row, field, account)
        changed.append(field)
    if changed:
        settings_row.save(update_fields=[*changed, "updated_at"])


def _bind_foreigntrade_defaults(company):
    """ربط الحسابات الافتراضية لنشاط التجارة الخارجية عند تفعيله.

    * الرسوم الجمركية العابرة (1235): أول بيان جمركي لشركة جديدة كان يُرفض
      «اربطه من إعدادات الشركة» ولا طريق في البرنامج لربطه (بند ١٣).
    * مصروفات التصدير (6110): تسليم شحنة تصدير بمصروفات في شركة جديدة
      بنشاط تجارة خارجية كان يُرفض «حساب «مصروفات التصدير» غير مربوط لهذه
      الشركة» (بند ٢٠ / البند ٦ في مراجعة ٢٦ ديسمبر) — الربط اليدوي من
      إعدادات الشركة هو المسار الوحيد، وشركة جديدة لا تعرف أنها تحتاجه
      قبل أن تفشل أول شحنة تصدير.

    الربط على حسابات الدليل الافتراضي (يُنشأ الحساب إن لم يكن)، ويبقى
    قابلًا للتغيير من إعدادات الشركة.
    """
    from accounting.models import AccountingSettings
    from accounting.services import EXPORT_COST_CODE, get_or_create_account

    updated = []
    if not getattr(company, "customs_transit_account_id", None):
        company.customs_transit_account = get_or_create_account(company, "1235")
        updated.append("customs_transit_account")
    if updated:
        company.save(update_fields=updated)
    settings_row = AccountingSettings.objects.filter(company=company).first()
    if settings_row is not None and settings_row.export_cost_account_id is None:
        settings_row.export_cost_account = get_or_create_account(company, EXPORT_COST_CODE)
        settings_row.save(update_fields=["export_cost_account"])


@transaction.atomic
def activate_core_modules(company):
    """تفعيل كل موديولات النواة لشركة جديدة."""
    _ensure_registry()
    for module in Module.objects.filter(is_core=True, is_available=True):
        # موديول نواة مخصص لبلد آخر (مستقبلًا) لا يُفعّل تلقائيًا لغير بلده.
        if not module_supports_country(company.country, REGISTRY_BY_CODE.get(module.code) or {}):
            continue
        _activate_with_deps(company, module)


def get_active_modules(company):
    """قائمة الموديولات المفعّلة لشركة (كائنات Module)."""
    return Module.objects.filter(
        company_activations__company=company,
        company_activations__is_active=True,
        is_available=True,
    ).distinct()


def _module_menus_visible(company, module, purchased) -> bool:
    """هل تظهر قوائم هذا الموديول للشركة؟

    موديول قد يكون مفعّلًا كناقل بيانات لنشاط آخر لا كنشاط مشترًى: عميل
    المطعم يحتاج المشتريات (وهي موديول نشاط «تجارة» لأنها تشتري مخزونًا)،
    لكنه لا يشتري شاشات التجزئة نفسها (نقطة بيع/فواتير بيع/عروض أسعار).
    فالموديول الذي يعلن hidden_for_activities تُخفى قوائمه لشركة نشاطها
    من تلك القائمة ولم تشترِ نشاط الموديول نفسه. البيانات تعمل، والشاشات
    لا تُعرض. والشركة التي نشاطها فارغ (بيانات قديمة) لا يُخفى عنها شيء.
    """
    hidden_for = (REGISTRY_BY_CODE.get(module.code) or {}).get("hidden_for_activities") or []
    if not hidden_for or not purchased:
        return True
    own_activity = module.activity.code if module.activity_id else None
    if own_activity and own_activity in purchased:
        return True
    return not (set(hidden_for) & purchased)


def _view_modules_for_user(company, user):
    """أكواد الموديلات التي يملك المستخدم صلاحية عرضها — استعلامان لا استعلام لكل موديول.

    L-015: القائمة كانت تُبنى للشركة بلا المستخدم: أي مسجّل يقرأ أسماء
    كل شاشات الشركة المفعّلة ولو لم يملك صلاحية واحدة فيها (التضييق كان
    في الواجهة وحدها، وهي ليست حاجزًا).

    يعيد (الموديلات المعروفة، المسموحة): الموديول الذي لا صلاحية عرض له
    في جدول الصلاحيات لا يُخفى (وإلا اختفت شاشاته من الجميع بلا سبب)،
    فالتصفية على ما يُعرَف وحده. والمشرف العام يرى الكل.
    """
    from permissions.models import Permission
    from permissions.services import get_user_permissions

    known = set(Permission.objects.filter(action="view").values_list("module__code", flat=True))
    if user is None or getattr(user, "is_superuser", False):
        return known, known
    granted = get_user_permissions(user, company)
    return known, {code for code in known if f"{code}:view" in granted}


def _company_data_flags(company):
    """أعلام بيانات الشركة لتصفية تقارير موديولات النواة (٢٨/١٢).

    تقارير الإهلاك/المرتبات/العهد كانت تظهر لكل شركة ولو مالهاش أصول ولا
    موظفين ولا عهد — بنود فاضية في القائمة. البند يحمل ``requires_data``
    ويظهر بس لو العلم بتاعه True. استعلام واحد لكل علم، ويُحسب مرة واحدة
    لكل بناء قوائم (مش لكل بند).
    """
    from assets.models import Asset
    from custody.models import Custody
    from hr.models import Employee
    from petty_cash.models import PettyCashFund

    return {
        "assets": Asset.objects.filter(company=company).exists(),
        "employees": Employee.objects.filter(company=company).exists(),
        # «أعمار العهد والنثريات» يغطي الاثنين: عهدة موظف أو صندوق نثريات.
        "custody": (
            Custody.objects.filter(company=company).exists() or PettyCashFund.objects.filter(company=company).exists()
        ),
    }


def get_company_menus(company, user=None):
    """قوائم التنقل للشركة — من الموديولات المفعّلة فقط، وببنود بلدها وحدها.

    تصفية البلد هنا وحدها: البند الذي يحمل ``feature`` ليس من بنود بلد
    الشركة لا يصل للواجهة إطلاقًا (ضريبة الزكاة لشركة مصر مثلًا).

    وتمرير ``user`` يضيف تصفية الصلاحية (L-015): كل مستخدم يستلم قوائمه
    هو، لا قوائم الشركة كلها. منادات بلا مستخدم تُبقي السلوك القديم
    (أدوات داخلية وتستات تبني القائمة للشركة).
    """
    from permissions.services import user_has_permission

    menus = []
    data_flags = None
    known_view_modules, allowed_view_modules = _view_modules_for_user(company, user)
    purchased = {code for code in (getattr(company, "activities", None) or []) if code}
    active_modules = list(get_active_modules(company).order_by("is_core", "code"))
    active_codes = {module.code for module in active_modules}
    for module in active_modules:
        if not _module_menus_visible(company, module, purchased):
            continue
        for menu in visible_menus_for_company(company, module.menus or []):
            # تقرير يشترط بيانات موجودة (أصول/موظفين/عهد): يتخطّى لو الشركة
            # مالهاش البيانات دي، بدل ما يظهر فاضي في القائمة.
            need = menu.get("requires_data")
            if need:
                if data_flags is None:
                    data_flags = _company_data_flags(company)
                if not data_flags.get(need):
                    continue
            # موديولات البند: المالك المعلن (أو موديول التطبيق) ثم بدائله.
            # بند شاشة يخص موديولًا آخر (تقرير النقل داخل «التقارير»):
            # تعطيل ذلك الموديول يُخفيه من القائمة، والسيرفر يرفضه.
            owners = [menu_owning_module(menu) or module.code]
            owners += list(menu.get("modules_any") or [])
            if not any(code in active_codes for code in owners):
                continue
            # L-015: لا تُرسل أسماء شاشات لا يملك المستخدم عرضها — ويكفي
            # أن يملك view على أحد موديولات البند (إيصال عميل يظهر لمن
            # يملك partners:view أو retail:view).
            # صلاحية صريحة على البند (م١١): بند يعلن ``permission`` مثل
            # "core:manage" لا يظهر لمن لا يملكها — الحجب في الـAPI وحده
            # يترك بندًا ظاهرًا يفتح على رفض.
            declared = menu.get("permission")
            if declared and user is not None:
                module_code, _, action = declared.partition(":")
                if not user_has_permission(user, company, module_code, action or "view"):
                    continue
            known_owners = [code for code in owners if code in known_view_modules]
            if known_owners and not any(code in allowed_view_modules for code in known_owners):
                continue
            menus.append(
                {
                    "key": menu.get("key"),
                    "label_ar": menu.get("label_ar"),
                    # وصف سطر واحد تحت الاسم (اختياري): يفرّق بين الشاشات
                    # المتشابهة الأسماء — البنود بلا وصف تظهر كما كانت.
                    "description_ar": menu.get("description_ar", ""),
                    "path": menu.get("path"),
                    "icon": menu.get("icon", ""),
                    "module": module.code,
                    # موديولات بديلة تُقبل لفتح الشاشة (حارس المسارات في
                    # الواجهة يقرأها) — بديل إضافي لا استبدال.
                    "modules_any": list(menu.get("modules_any") or []),
                }
            )
    return menus


def is_module_active(company, code: str) -> bool:
    """هل موديول معيّن مفعّل لهذه الشركة؟"""
    return CompanyModule.objects.filter(company=company, module__code=code, is_active=True).exists()


def get_inactive_menu_paths(company):
    """مسارات شاشات موديولات غير مفعّلة في الشركة — للتوجيه في الواجهة.

    القائمة لا ترسل شاشات الموديولات المفعّلة، فمن يفتح رابطًا مباشرًا لشاشة
    موديول غير مفعّل كانت الشاشة تُعرض فارغة وبانر «الوحدة غير مفعّلة» من
    رد الـAPI. الواجهة تحتاج تعرف أن المسار ده يخص موديولًا غير مفعّل
    لتحوّل الزائر إلى صفحة واضحة بدل شاشة فاضية.

    ترجع المسارات فقط (بلا بيانات) — معلومة توجيه، لا محتوى.
    """
    if company is None:
        return []
    active_codes = {module.code for module in get_active_modules(company)}
    purchased = {code for code in (getattr(company, "activities", None) or []) if code}
    paths = []
    seen = set()
    for code, entry in REGISTRY_BY_CODE.items():
        if code in active_codes:
            continue
        module = Module.objects.filter(code=code).first()
        if module is not None and not _module_menus_visible(company, module, purchased):
            continue
        for menu in entry.get("menus") or []:
            path = menu.get("path") or ""
            if not path or path in seen:
                continue
            seen.add(path)
            paths.append({"path": path, "module": code, "label_ar": menu.get("label_ar", "")})
    return paths
