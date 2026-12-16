"""بنود النظام المرتبطة بالبلد — المصدر الوحيد للحقيقة.

بعض البنود تخص بلدًا أو مجموعة بلاد، لا كل الشركات: ضريبة الزكاة (السعودية
والخليج)، إقرار القيمة المضافة المصري وخصم المنبع (مصر)، والفاتورة
الإلكترونية بجهتيها (مصلحة الضرائب المصرية ETA / هيئة الزكاة والضريبة
والجمارك السعودية ZATCA). هذه القاعدة تُعرَّف هنا مرة واحدة، ويشير إليها
الجميع بدلًا من شروط بلد متفرقة:

  * القوائم: بيان الموديول (MODULE_META) يحمل على البند
    ``{"feature": "zakat"}``، و``modules.services.get_company_menus``
    يُسقط كل بند ليس من بلد الشركة (``visible_menus`` أدناه).
  * الموديولات: ``MODULE_META["countries"]`` يقصر موديولًا على بلاد بعينها،
    و``modules.services.activate_module`` يرفض تفعيله لبلد آخر على السيرفر.
  * الواجهات: ``core.api_guards.CountryFeatureViewMixin`` يرفض أي طلب على
    بند ليس من بلد الشركة — إخفاء الواجهة وحده ليس حماية.

إضافة بلد جديد: أضف كوده إلى ``COUNTRY_NAMES`` هنا وإلى
``Company.Country``، وأضف حزمة ضرائبه في ``hr/tax_packs.py``، ثم ضعه في
مجموعات البنود التي تخصه. لا شرط بلد آخر في أي مكان.

البلاد المعروفة هنا أوسع من بلاد ``Company.Country`` الحالية (مصر
والسعودية): مجموعات الخليج مكتوبة كاملة حتى يعمل البند فور إضافة بلد
خليجي، لا حتى يُضاف شرط جديد له.
"""

# مجموعات البلاد — تُستخدم في تعريف البنود أدناه.
EGYPT = ("EG",)
GULF = ("SA", "AE", "KW", "QA", "BH", "OM")

# الاسم العربي لكل بلد معروف في النظام (يُستخدم في رسائل الرفض).
COUNTRY_NAMES = {
    "EG": "مصر",
    "SA": "السعودية",
    "AE": "الإمارات",
    "KW": "الكويت",
    "QA": "قطر",
    "BH": "البحرين",
    "OM": "عُمان",
}

# البنود المرتبطة بالبلد: الكود ← الاسم والبلاد التي يظهر لها.
# البند غير المذكور هنا بند عام يظهر لكل البلاد.
FEATURES = {
    "zakat": {
        "name_ar": "ضريبة الزكاة",
        "countries": GULF,
        "note_ar": "الزكاة على الوعاء الزكوي للشركات في السعودية ودول الخليج.",
    },
    "vat_return": {
        "name_ar": "إقرار القيمة المضافة",
        "countries": EGYPT,
        "note_ar": "الإقرار المنفَّذ إقرار مصلحة الضرائب المصرية؛ لا يوجد إقرار قيمة مضافة سعودي بعد.",
    },
    "withholding": {
        "name_ar": "خصم المنبع (خصم وإضافة)",
        "countries": EGYPT,
        "note_ar": "النسب المبذورة نسب مصلحة الضرائب المصرية.",
    },
    "eg_standard_tax_codes": {
        "name_ar": "الأكواد الضريبية القياسية المصرية",
        "countries": EGYPT,
        "note_ar": "أكواد القيمة المضافة المصرية (14% / جدول 5% / صفر / معفاة).",
    },
    "saudi_payroll": {
        "name_ar": "قواعد الأجور السعودية (الجنسية وGOSI)",
        "countries": ("SA",),
        "note_ar": "«سعودي الجنسية» ونظام GOSI الجديد واشتراكات الوافدين تخص الشركات السعودية.",
    },
    "egypt_payroll": {
        "name_ar": "قواعد الأجور المصرية (ضريبة كسب العمل والتأمينات)",
        "countries": EGYPT,
        "note_ar": "جدول ضريبة الدخل (قانون 7/2024) والتأمينات الاجتماعية المصرية.",
    },
    "eta_einvoice": {
        "name_ar": "الفاتورة الإلكترونية — مصلحة الضرائب المصرية (ETA)",
        "countries": EGYPT,
        "note_ar": "منظومة الفاتورة الإلكترونية المصرية.",
    },
    "zatca_einvoice": {
        "name_ar": "الفاتورة الإلكترونية — هيئة الزكاة والضريبة والجمارك (ZATCA)",
        "countries": ("SA",),
        "note_ar": "منظومة فاتورة ZATCA السعودية.",
    },
}

# جهات الفاتورة الإلكترونية في نموذج الربط ← البند الذي تتبعه.
EINVOICE_AUTHORITY_FEATURES = {
    "eta": "eta_einvoice",
    "zatca": "zatca_einvoice",
}


class CountryFeatureError(ValueError):
    """بند لا يخص بلد الشركة (أو بند غير معروف)."""


def country_name(code):
    """الاسم العربي للبلد — الكود نفسه إن لم يكن معروفًا."""
    code = (code or "").strip().upper()
    return COUNTRY_NAMES.get(code, code)


def is_known_country(code):
    return (code or "").strip().upper() in COUNTRY_NAMES


def feature(code):
    """بيان بند — يرفض الكود غير المعروف بصوت عالٍ."""
    meta = FEATURES.get((code or "").strip())
    if meta is None:
        raise CountryFeatureError(f"بند غير معروف: {code}")
    return meta


def feature_countries(code):
    return feature(code)["countries"]


def is_feature_available(country, code):
    """هل يخص هذا البند بلد الشركة؟ البند غير المعروف = غير متاح (رفض آمن)."""
    try:
        countries = feature_countries(code)
    except CountryFeatureError:
        return False
    return (country or "").strip().upper() in countries


def country_feature_reason(country, code):
    """الرسالة العربية الموحدة لرفض بند ليس من بنود بلد الشركة."""
    meta = feature(code)
    allowed = "، ".join(country_name(c) for c in meta["countries"])
    return f"«{meta['name_ar']}» يخص {allowed} فقط — شركة {country_name(country)} لا تستخدمه."


def assert_feature_available(country, code):
    """يرفع CountryFeatureError برسالة عربية واضحة إن لم يكن البند من بنود البلد."""
    if is_feature_available(country, code):
        return
    raise CountryFeatureError(country_feature_reason(country, code))


def assert_item_country(company_country, item_country, label_ar="هذا البند"):
    """بند/بيانات تخص بلدًا معينًا: لا تُقرأ ولا تُستخدم من شركة بلد آخر.

    مثال: جدول ضريبة الدخل المصري لا يُقرأ لشركة سعودية. الرسالة عربية
    وتسمّي البلدين، والقاعدة هنا وحدها (لا شرط في كل شاشة).
    """
    company_country = (company_country or "").strip().upper()
    item_country = (item_country or "").strip().upper()
    if company_country and item_country and company_country != item_country:
        raise CountryFeatureError(
            f"{label_ar} يخص {country_name(item_country)} فقط — شركة {country_name(company_country)} لا تستخدمه."
        )


def menu_visible(country, menu):
    """هل يظهر بند القائمة لبلد الشركة؟

    ``feature`` على البند يحيل إلى جدول البنود أعلاه (وإن كان البند يحمل
    ``countries`` مباشرة فيُستخدم). بلا أي منهما البند عام.
    """
    menu = menu or {}
    code = menu.get("feature")
    if code:
        return is_feature_available(country, code)
    countries = menu.get("countries")
    if countries:
        return (country or "").strip().upper() in tuple(countries)
    return True


def visible_menus(country, menus):
    """بنود القوائم التي تظهر لبلد الشركة، بالترتيب."""
    return [menu for menu in (menus or []) if menu_visible(country, menu)]


def module_supports_country(country, meta):
    """هل يصلح موديول لبلد الشركة؟ (``MODULE_META["countries"]`` — الغياب = كل البلاد.)"""
    countries = (meta or {}).get("countries")
    if not countries:
        return True
    return (country or "").strip().upper() in tuple(countries)


def assert_module_supports_country(country, meta):
    """يرفع CountryFeatureError إن كان الموديول مخصصًا لبلاد أخرى."""
    if module_supports_country(country, meta):
        return
    meta = meta or {}
    allowed = "، ".join(country_name(c) for c in meta.get("countries") or ())
    raise CountryFeatureError(
        f"موديول «{meta.get('name_ar') or meta.get('code') or ''}» يخص {allowed} فقط — "
        f"شركة {country_name(country)} لا تفعّله."
    )


def einvoice_authority_for_country(country):
    """جهة الفاتورة الإلكترونية الافتراضية لبلد الشركة."""
    if is_feature_available(country, "zatca_einvoice"):
        return "zatca"
    return "eta"
