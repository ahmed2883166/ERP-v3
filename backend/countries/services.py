"""خدمات حزم البلدان — نقطة القراءة الوحيدة لأرقام البلد.

كل من يحتاج رقمًا بلديًا يقرأه من هنا بتاريخه، لا من ثابت في الكود:

    pack = get_pack("EG", on_date=cycle_end)
    insurance = insurance_config("EG", on_date=cycle_end)

القواعد:
  * الحزمة السارية في تاريخ = حالة `active` وتاريخها يشمل التاريخ.
  * تاريخ بعد آخر إصدار مؤكد = نكمل بأرقام آخر إصدار ونعلن الحالة
    `carried_forward` (إيقاف الرواتب أول يناير ضرر أكبر من رقم سنة سابقة
    معلن). تاريخ قبل أول إصدار = رفض صريح.
  * لا توجد حزمة لبلد = رفض بصوت عالٍ، لا صفر ولا تخمين.
"""

from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db.models import Q

from core.clock import today as clock_today

from .models import (
    Country,
    CountryPack,
    CurrencyFormat,
    PackChartAccount,
    PackEInvoiceProfile,
    PackInsuranceVersion,
    PackPayrollRule,
    PackReport,
    PackTaxCode,
    PackWhtRate,
)


def _num(value):
    """نص رقم بلا أصفار زائدة — نفس شكل أرقام حزمة المرتبات القائمة ("11" لا "11.000")."""
    text = format(Decimal(str(value)), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def _as_date(value):
    """تاريخ من تاريخ أو نص ISO أو None (= اليوم)."""
    if value is None:
        return clock_today()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


# ------------------------------------------------------------------ البلدان


def country(code):
    """البلد بكوده (None إن لم يكن معروفًا)."""
    code = (code or "").strip().upper()
    if not code:
        return None
    return Country.objects.filter(code=code).first()


def is_known_country(code):
    """هل الكود بلد معروف في الجدول؟"""
    return country(code) is not None


def country_name(code):
    """الاسم العربي للبلد — الكود نفسه إن لم يكن معروفًا."""
    row = country(code)
    return row.name_ar if row is not None else (code or "").strip().upper()


def selectable_countries(on_date=None):
    """البلدان القابلة للاختيار في شاشة الشركة.

    بلد متاح (`is_active`) وله حزمة سارية في التاريخ. بلد بلا حزمة لا
    يُختار: شركة بلا قواعد ضرائب ومرتبات لا تعمل، فالاختيار نفسه هو الوعد
    بأن الحزمة موجودة.
    """
    day = _as_date(on_date)
    packed = CountryPack.objects.filter(
        status=CountryPack.Status.ACTIVE,
        effective_from__lte=day,
    ).filter(Q(effective_to__isnull=True) | Q(effective_to__gte=day))
    return Country.objects.filter(is_active=True, id__in=packed.values("country_id")).order_by("sort_order", "code")


# ------------------------------------------------------------------ الحزم


def active_pack(country_code, on_date=None):
    """الحزمة السارية لبلد في تاريخ (None إن لم توجد)."""
    day = _as_date(on_date)
    code = (country_code or "").strip().upper()
    return (
        CountryPack.objects.filter(
            country__code=code,
            status=CountryPack.Status.ACTIVE,
            effective_from__lte=day,
        )
        .filter(Q(effective_to__isnull=True) | Q(effective_to__gte=day))
        .order_by("-effective_from")
        .first()
    )


def get_pack(country_code, on_date=None):
    """الحزمة السارية لبلد — ترفض بصوت عالٍ إن لم توجد."""
    pack = active_pack(country_code, on_date)
    if pack is None:
        raise ValidationError(
            f"لا توجد حزمة سارية لبلد ({country_name(country_code)}) في {_as_date(on_date)}؛ "
            "أضف حزمة البلد قبل قراءة أي رقم يخصه."
        )
    return pack


# ------------------------------------------------------------------ التأمينات


def _insurance_rows(pack):
    return PackInsuranceVersion.objects.filter(pack=pack).order_by("valid_from")


def insurance_version(country_code, on_date=None):
    """إصدار التأمينات الساري وحالته: (الصف، "confirmed" أو "carried_forward")."""
    day = _as_date(on_date)
    pack = get_pack(country_code, day)
    rows = list(_insurance_rows(pack))
    if not rows:
        raise ValidationError(f"لا يوجد سجل مؤرخ لأرقام تأمينات البلد ({country_code}).")
    for row in rows:
        if row.valid_from <= day and (row.valid_to is None or day <= row.valid_to):
            return row, "confirmed"
    last = rows[-1]
    if last.valid_to is not None and day > last.valid_to:
        return last, "carried_forward"
    raise ValidationError(f"تاريخ {day} يسبق أول إصدار مؤرخ لأرقام تأمينات البلد ({country_code}).")


def insurance_config(country_code, on_date=None):
    """أرقام التأمينات كقاموس جاهز للمحرك، بنفس شكل `hr.tax_packs`.

    مصر: الحد الأدنى/الأقصى والنسب. السعودية: تُضاف أرقام الأخطار المهنية
    وأرقام المقيمين من صفوف الحزمة نفسها (بلا شرط بلد في الكود).
    """
    row, _state = insurance_version(country_code, on_date)
    config = {
        "min_base": _num(row.min_base),
        "max_base": _num(row.max_base),
        "employee_rate": _num(row.employee_rate),
        "employer_rate": _num(row.employer_rate),
    }
    if row.hazard_rate is not None:
        config["hazard_rate"] = _num(row.hazard_rate)
    if row.hazard_min_base is not None:
        config["hazard_min_base"] = _num(row.hazard_min_base)
    if row.hazard_max_base is not None:
        config["hazard_max_base"] = _num(row.hazard_max_base)
    return config


# ------------------------------------------------------------------ الضرائب


def tax_codes(country_code, on_date=None):
    """أكواد الضريبة القياسية لبلد في تاريخ (كائنات الحزمة)."""
    pack = get_pack(country_code, on_date)
    return PackTaxCode.objects.filter(pack=pack).order_by("rate", "code")


def wht_rates(country_code, on_date=None):
    """نسب خصم المنبع القياسية لبلد في تاريخ."""
    pack = get_pack(country_code, on_date)
    return PackWhtRate.objects.filter(pack=pack).order_by("rate", "name")


# ------------------------------------------------------------------ الحسابات


def chart_accounts(country_code, on_date=None):
    """دليل الحسابات الافتراضي لبلد (مرتبًا بالكود)."""
    pack = get_pack(country_code, on_date)
    return PackChartAccount.objects.filter(pack=pack).order_by("code")


# ------------------------------------------------------------------ قواعد المرتبات


def payroll_rule(country_code, key, on_date=None, default=None):
    """قيمة قاعدة مرتبات/عمل في تاريخ (أحدث إصدار ساري).

    الغياب يرجع `default` — والحزمة الكاملة تغطي المفاتيح التي يقرأها
    المحرك، والغياب يعني أن القاعدة لا تخص البلد.
    """
    day = _as_date(on_date)
    pack = active_pack(country_code, day)
    if pack is None:
        return default
    row = (
        PackPayrollRule.objects.filter(pack=pack, key=key, valid_from__lte=day)
        .filter(Q(valid_to__isnull=True) | Q(valid_to__gte=day))
        .order_by("-valid_from")
        .first()
    )
    return row.value if row is not None else default


# ------------------------------------------------------------------ التقارير


def report(country_code, report_key, on_date=None):
    """تقرير بلدي (None = البلد لا يستخدم هذا التقرير)."""
    pack = active_pack(country_code, on_date)
    if pack is None:
        return None
    return PackReport.objects.filter(pack=pack, report_key=report_key, enabled=True).first()


def report_enabled(country_code, report_key, on_date=None):
    return report(country_code, report_key, on_date) is not None


# ------------------------------------------------------------------ الفاتورة الإلكترونية


def einvoice_profile(country_code, on_date=None):
    """ملف الفاتورة الإلكترونية لبلد (None = لا فاتورة إلكترونية)."""
    pack = active_pack(country_code, on_date)
    if pack is None:
        return None
    return PackEInvoiceProfile.objects.filter(pack=pack).order_by("authority_code").first()


# ------------------------------------------------------------------ العملة


def currency_format(currency_code):
    """شكل عرض العملة (خانات عشرية وصيغ نطق) — أو None."""
    return CurrencyFormat.objects.filter(currency__code=(currency_code or "").strip().upper()).first()


def decimal_places(currency_code, default=2):
    """عدد الخانات العشرية للعرض والطباعة — 2 إن لم يُعرَّف شكل للعملة."""
    row = currency_format(currency_code)
    return row.decimal_places if row is not None else default


# ------------------------------------------------------------------ واجهة الحزمة للمحرك
#
# نفس أسماء الدوال التي يستوردها محرك المرتبات والتقارير، ومصدرها صفوف
# الحزمة في قاعدة البيانات وحدها. **لا جسر إلى ثوابت في الكود**: بلد بلا
# حزمة يُرفض بصوت عالٍ أو يُرجع «لا شيء» صريحًا، فلا يُحتسب راتب ولا يُطبع
# مستند بأرقام من كود قد يكون تغيّر.


def get_tax_pack(country_code):
    """حزمة البلد بالشكل الذي يتوقعه المحرك (اسم البلد، ضريبة الدخل، التأمينات).

    `has_income_tax` تُقرأ من وجود قاعدة `income_tax_table` في الحزمة: بلد
    بلا ضريبة دخل على الرواتب (السعودية) لا قاعدة له، فلا شرط على كوده في
    المحرك.
    """
    code = (country_code or "").strip().upper()
    pack = active_pack(code)
    if pack is None:
        # نفس نص الرفض القديم بالحرف (الصورة الذهبية لمصر تقارنه نصًّا).
        raise ValidationError(f"لا توجد حزمة ضرائب وتأمينات للبلد ({code})؛ أضف حزمة البلد قبل احتساب أي مرتبات.")
    table_rule = payroll_rule(code, "income_tax_table") or {}
    has_income_tax = bool(table_rule.get("code"))
    pack_dict = {
        "code": code,
        "name_ar": pack.country.name_ar,
        "has_income_tax": has_income_tax,
        "tax_table_code": table_rule.get("code") if has_income_tax else None,
        "tax_table_name_ar": table_rule.get("name_ar", "") if has_income_tax else "",
        # المرجع القانوني يُعاد ولو لم يكن على الرواتب ضريبة دخل: نص «لا ضريبة
        # دخل على الرواتب — GOSI» أوضح للمستخدم من حقل فاضٍ يقرأه كبيانات ناقصة.
        "tax_law_reference": table_rule.get("law_reference", ""),
        "insurance": insurance_config(code),
        "insurance_version": insurance_pack_version(code),
    }
    # تأمينات الوافدين: تُعاد من الحزمة لمن يعرّف فئة غير وطنية، فلا يحتاج
    # المحرك ولا بذرة قواعد الشركة رقمًا في الكود.
    if _insurance_population(code, {"is_national": False})[0] is not None:
        pack_dict["insurance_expat"] = pack_insurance_config(code, is_saudi_national=False)
    return pack_dict


def has_income_tax(country_code):
    """هل على رواتب البلد ضريبة دخل؟ (من الحزمة، بلا شرط على كود البلد)."""
    return bool((payroll_rule(country_code, "income_tax_table") or {}).get("code"))


def _insurance_entry_dict(row):
    """صف إصدار تأمينات بالشكل الذي يتوقعه المحرك (نصوص، لا Decimal)."""
    return {
        "valid_from": row.valid_from.isoformat(),
        "valid_to": row.valid_to.isoformat() if row.valid_to else None,
        "confirmed": bool(row.confirmed),
        "source": row.source or "",
        "min_base": _num(row.min_base),
        "max_base": _num(row.max_base),
        "employee_rate": _num(row.employee_rate),
        "employer_rate": _num(row.employer_rate),
        **({"hazard_rate": _num(row.hazard_rate)} if row.hazard_rate is not None else {}),
        **({"hazard_min_base": _num(row.hazard_min_base)} if row.hazard_min_base is not None else {}),
        **({"hazard_max_base": _num(row.hazard_max_base)} if row.hazard_max_base is not None else {}),
    }


def insurance_history_for(country_code):
    """سجل إصدارات أرقام التأمينات المؤرخة لبلد (من الحزمة)."""
    pack = get_pack(country_code)
    return [_insurance_entry_dict(row) for row in PackInsuranceVersion.objects.filter(pack=pack).order_by("valid_from")]


def insurance_entry_for_date(country_code, on_date=None):
    """الإصدار الساري وحالته (confirmed / carried_forward) — من الحزمة."""
    row, state = insurance_version(country_code, on_date)
    return _insurance_entry_dict(row), state


def _component_rate(component, day, flags):
    """نسبة مكوّن تأمين في تاريخ: رقم ثابت، أو جدول شرائح مؤرَّخ.

    شكل المكوّن المؤرَّخ: ``{"old_rate": "9", "law_flag": "new_law",
    "steps": [{"valid_from": "2024-07-03", "rate": "9"}, ...]}`` — النظام
    القديم يأخذ `old_rate` أبدًا، والنظام الجديد يأخذ الشريحة السارية في
    التاريخ. الشكل نفسه يصلح لأي بلد يزيد نسبته تدريجيًا.
    """
    if not isinstance(component, dict):
        return Decimal(str(component or 0))
    if "rate" in component and not component.get("steps"):
        # مكوّن بنسبة ثابتة مع وصفه: {"name_ar": "ساند", "rate": "0.75"}.
        return Decimal(str(component.get("rate") or 0))
    steps = component.get("steps") or []
    law_flag = component.get("law_flag")
    rate = Decimal(str(component.get("old_rate") or 0))
    if law_flag and not flags.get(law_flag):
        return rate
    for step in steps:
        if day >= date.fromisoformat(str(step["valid_from"])):
            rate = Decimal(str(step["rate"]))
    return rate


def _insurance_population(country_code, flags):
    """فئة المؤمَّن عليه وقاعدة تركيبها — من قاعدة الحزمة، أو (None, {}).

    الحزمة تقول: أي فئة تنطبق على أي أعلام، وأي مكوّنات تُجمع للموظف ولصاحب
    العمل، وأي حدود تُستبدل. الغياب = البلد لا يفصل فئات (مصر)، فتُقرأ
    أرقام الحزمة كما هي.
    """
    rule = payroll_rule(country_code, "insurance_components") or {}
    components = rule.get("components") or {}
    for entry in rule.get("populations") or []:
        when = entry.get("when") or {}
        if all(bool(flags.get(key)) == bool(value) for key, value in when.items()):
            return entry, components
    return None, components


def insurance_component_rate(country_code, component_key, on_date=None, **flags):
    """نسبة مكوّن تأمين مسمّى في حزمة البلد (None إن لم يُعرَّف المكوّن)."""
    _population, components = _insurance_population(country_code, {key: bool(value) for key, value in flags.items()})
    component = components.get(component_key)
    if component is None:
        return None
    return _component_rate(component, _as_date(on_date), flags)


def pack_insurance_config(country_code, is_saudi_national=True, on_date=None, is_new_law=False):
    """إعدادات التأمينات الافتراضية للبلد كما يحسب بها المحرك.

    الحدود الأساسية من صف إصدار التأمينات الساري، والنسب من مكوّنات الحزمة
    للفئة التي تنطبق على أعلام الموظف (جنسية/نظام). بلد بلا قاعدة تركيب
    يُرجع صف الحزمة كما هو — وهو مسار مصر بلا أي تغيير.
    """
    code = (country_code or "").strip().upper()
    day = _as_date(on_date)
    flags = {"is_national": bool(is_saudi_national), "new_law": bool(is_new_law)}
    config = dict(insurance_config(code, on_date=day))
    population, components = _insurance_population(code, flags)
    if population is None:
        return config
    for key in ("min_base", "max_base", "hazard_min_base", "hazard_max_base"):
        if population.get(key) is not None:
            config[key] = _num(population[key])
    employee_rate = sum(
        (_component_rate(components[name], day, flags) for name in population.get("employee_components") or []),
        Decimal("0"),
    )
    employer_rate = sum(
        (_component_rate(components[name], day, flags) for name in population.get("employer_components") or []),
        Decimal("0"),
    )
    config["employee_rate"] = _num(employee_rate)
    config["employer_rate"] = _num(employer_rate)
    hazard = components.get("hazard")
    if hazard is not None:
        config["hazard_rate"] = _num(_component_rate(hazard, day, flags))
    return config


def insurance_uses_live_pack(country_code):
    """هل يقرأ المحرك الحزمة لحظة الاحتساب بدل إعدادات الشركة المخزنة؟

    يحددها صف في الحزمة (`insurance_live_pack`)، والغياب = لا: أرقام الشركة
    المخزنة هي المرجع، والحزمة تُنبّه عند تغيّرها.
    """
    return bool(payroll_rule(country_code, "insurance_live_pack", default=False))


def insurance_pack_version(country_code):
    """إصدار حزمة التأمينات (أحدث تاريخ سريان في الحزمة)."""
    pack = get_pack(country_code)
    row = PackInsuranceVersion.objects.filter(pack=pack).order_by("-valid_from").first()
    return row.valid_from.isoformat() if row is not None else None


def insurance_valid_until(country_code):
    """آخر يوم تسري فيه أرقام تأمينات البلد (None إن لم تُحدَّد)."""
    pack = get_pack(country_code)
    row = PackInsuranceVersion.objects.filter(pack=pack).order_by("-valid_from").first()
    if row is None or row.valid_to is None:
        return None
    return row.valid_to


def contract_types_for_country(country_code):
    """أنواع العقود المعرّفة لبلد (قائمة فارغة لبلد بلا تعريف)."""
    return [dict(item) for item in (payroll_rule(country_code, "contract_types") or [])]


def contract_type_entry(country_code, entry_code):
    """مدخل نوع العقد في حزمة البلد — None إن لم يكن معرّفًا هناك."""
    for item in contract_types_for_country(country_code):
        if item["code"] == entry_code:
            return item
    return None


def named_contract_type_codes(country_code):
    """أنواع العقود المسماة (كل ما ليس «أخرى» يدويًا)."""
    return [item["code"] for item in contract_types_for_country(country_code) if not item.get("manual")]


# ------------------------------------------------------------------ شجرة الحسابات للبذر


def chart_for_seed(country_code):
    """دليل الحسابات الافتراضي للبذر: [(كود، اسم، نوع)] بترتيب الإعلان.

    الحزمة هي المصدر، وبلد بلا حزمة سارية يبقى على `DEFAULT_CHART` كما هو
    اليوم: البذر شبكة أمان لا تقرير أرقام — لو رفضنا هنا، أي شركة على قاعدة
    بلا صف حزمة (تنصيب جديد، أو قاعدة بُنيت بلا بذر) تبقى بلا دليل حسابات
    أصلًا، فتصير الشاشة كلها بلا مرجع. قراءة **الأرقام** تبقى صارمة عبر
    `get_pack` كما هي. الترتيب هو ترتيب الإعلان (`sort_order`) لا ترتيب الأكواد.
    """
    code = (country_code or "").strip().upper()
    if active_pack(code) is None:
        from accounting.services import DEFAULT_CHART

        return list(DEFAULT_CHART)
    pack = get_pack(code)
    rows = PackChartAccount.objects.filter(pack=pack).order_by("sort_order", "code")
    return [(row.code, row.name_ar, row.kind) for row in rows]


# ------------------------------------------------------------------ أرقام التحقق والتسميات


def tax_number_length(country_code):
    """طول الرقم الضريبي الرسمي للبلد (من ملف الفاتورة الإلكترونية أو قواعد الحزمة)."""
    code = (country_code or "").strip().upper()
    profile = einvoice_profile(code)
    if profile is not None and profile.tax_number_length:
        return profile.tax_number_length
    value = payroll_rule(code, "tax_number_length")
    return int(value) if value else None


def iban_length(country_code):
    """طول الآيبان الرسمي للبلد (من قواعد الحزمة)."""
    value = payroll_rule(country_code, "iban_length")
    return int(value) if value else None


def einvoice_authority(country_code):
    """(كود الجهة، تسمية رمز الفاتورة) أو None لبلد بلا فاتورة إلكترونية."""
    profile = einvoice_profile(country_code)
    if profile is not None and profile.authority_code:
        return profile.authority_code, profile.qr_label_ar
    return None


def insurance_report_label(country_code):
    """اسم جهة التأمينات كما يظهر في تقريرها (من الحزمة)."""
    row = report(country_code, "insurance")
    if row is not None and row.label_ar:
        return row.label_ar
    return "التأمينات الاجتماعية"


def insurance_authority_name(country_code):
    """الاسم الافتراضي لجهة التأمينات التي تُسدَّد لها المستحقات."""
    value = payroll_rule(country_code, "insurance_authority_name")
    if value:
        return str(value)
    from hr.insurance_settlement import DEFAULT_AUTHORITY_NAME

    return DEFAULT_AUTHORITY_NAME


# ------------------------------------------------------------------ اختيار البلد


def is_selectable_country(country_code):
    """هل يُقبل إنشاء شركة على هذا البلد؟

    البلد المتاح للاختيار وله حزمة سارية. لا استثناء في الكود: بلد جديد
    يُفتح بإضافة حزمته صفًّا في القاعدة، لا بتعديل شرط هنا.
    """
    code = (country_code or "").strip().upper()
    row = country(code)
    if row is None or not row.is_active:
        return False
    return active_pack(code) is not None


def selectable_country_options(on_date=None):
    """قائمة البلدان القابلة للاختيار لعرضها في الشاشة."""
    rows = []
    for row in Country.objects.filter(is_active=True).order_by("sort_order", "code"):
        if not is_selectable_country(row.code):
            continue
        rows.append(
            {
                "code": row.code,
                "name_ar": row.name_ar,
                "name_en": row.name_en,
                "currency_code": row.default_currency.code if row.default_currency_id else "",
            }
        )
    return rows
