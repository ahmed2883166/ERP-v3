"""حزم الضرائب والتأمينات حسب البلد — سجل النواة.

كل بلد له حزمة مستقلة (data pack): إضافة بلد جديد = إضافة مدخل هنا
+ بذرة جدول ضريبي إن كان للبلد ضريبة دخل — بلا أي تعديل في محرك
المرتبات. المحرك يختار الحزمة من بلد الشركة، ويرفض الاحتساب بصوت
عالٍ إن لم توجد حزمة للبلد أو لم يوجد إصدار سارٍ لتاريخ الدورة.

مصر: ضريبة دخل بشرائح (قانون 7/2024) + تأمينات اجتماعية
(موظف 11% / صاحب عمل 18.75%، قاعدة 2700–16700 — إعدادات 2026).
السعودية: لا ضريبة دخل على الرواتب إطلاقًا؛ اشتراكات GOSI بدلًا منها
(سعودي: موظف 9.75% / صاحب عمل 11.75%، قاعدة حتى 45000 ريال؛
غير سعودي: صاحب العمل 2% أخطار مهنية فقط، والموظف صفر).
الزكاة شأن تجاري وليست من المرتبات.
"""

from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from core.clock import today as clock_today

COUNTRY_PACKS = {
    "EG": {
        "code": "EG",
        "name_ar": "مصر",
        "has_income_tax": True,
        "tax_table_code": "EG_INCOME_TAX",
        "tax_table_name_ar": "ضريبة الدخل — قانون 7 لسنة 2024",
        "tax_law_reference": "قانون 7 لسنة 2024",
        # سجل مؤرخ لأرقام التأمينات: كل إصدار بمداه وتاريخه. الحساب يقرأ
        # الإصدار الساري في تاريخ الدورة، لا أرقامًا واحدة تُستخدم للأبد.
        "insurance_history": [
            {
                "valid_from": "2026-01-01",
                "valid_to": "2026-12-31",
                "confirmed": True,
                "source": "قانون التأمينات الاجتماعية — أرقام ٢٠٢٦",
                "min_base": "2700",
                "max_base": "16700",
                "employee_rate": "11",
                "employer_rate": "18.75",
            },
        ],
        # إصدار حزمة التأمينات: يتغيّر وحده حين تتغيّر الأرقام القانونية،
        # فتُقارَن به مجموعة قواعد كل شركة قائمة ويظهر تنبيه إن كانت قديمة.
        "insurance_version": "2026-01-01",
        # أنواع العقود التي يُبنى عليها نطاق قرار زيادة الراتب (قانون العمل
        # المصري). «أخرى» ليست فلترًا تلقائيًا: المستخدم يعلّم الموظفين بنفسه،
        # والاختيار محصور في من نوعه خارج الأنواع الثلاثة المسماة.
        "contract_types": [
            {"code": "permanent", "name_ar": "دائم"},
            {"code": "fixed", "name_ar": "محدد المدة"},
            {"code": "temporary", "name_ar": "موقت"},
            {"code": "other", "name_ar": "أخرى", "manual": True},
        ],
    },
    "SA": {
        "code": "SA",
        "name_ar": "السعودية",
        "has_income_tax": False,
        "tax_table_code": None,
        "tax_table_name_ar": "",
        "tax_law_reference": "لا ضريبة دخل على الرواتب — GOSI",
        # سعودي (النظام القائم): معاش 9% + أخطار 2% (صاحب عمل) + ساند 0.75%.
        # الأخطار المهنية ٢%: حدها الأدنى 1500 للخاضعين للمعاش (GOSI FAQ10)،
        # و400 لغير الخاضعين فقط (حزمة المقيمين أدناه).
        "insurance_history": [
            {
                "valid_from": "2026-01-01",
                "valid_to": "2026-12-31",
                "confirmed": True,
                "source": "GOSI — حدود ٢٠٢٦",
                "min_base": "1500",
                "max_base": "45000",
                "employee_rate": "9.75",
                "employer_rate": "11.75",
                "hazard_rate": "2",
                "hazard_min_base": "1500",
                "hazard_max_base": "45000",
            },
        ],
        # إصدار الحزمة الأساسية (شريحة المعاش تُحسب بتاريخ الدورة لا هنا).
        "insurance_version": "2026-01-01",
        # غير سعودي: أخطار مهنية 2% من صاحب العمل فقط.
        "insurance_expat": {
            "min_base": "400",
            "max_base": "45000",
            "employee_rate": "0",
            "employer_rate": "2",
            "hazard_rate": "2",
            "hazard_min_base": "400",
            "hazard_max_base": "45000",
        },
        # لا أنواع عقود معرّفة للسعودية بعد: شاشة قرار الزيادة لا تعرض
        # فلتر نوع العقد لشركة سعودية، ولا تُقبل فيها أنواع مصرية. تُضاف
        # حزمة السعودية هنا حين تُعرَّف أنواعها.
    },
}


# الحزمة الحية = أحدث إصدار في السجل المؤرخ. مصدر واحد للأرقام:
# لا تُكتب الأرقام مرتين (في السجل وفي "insurance") فتختلفا يوم التحديث.
for _pack in COUNTRY_PACKS.values():
    _history = _pack.get("insurance_history") or []
    if _history:
        _pack["insurance"] = {
            key: value
            for key, value in _history[-1].items()
            if key not in ("valid_from", "valid_to", "confirmed", "source")
        }


# شريحة المعاش المتصاعدة (النظام الجديد لـ GOSI — أول تسجيل في 3 يوليو
# 2024 أو بعده، مرسوم ملكي م/273): ترتفع 0.5% لكل طرف في كل يوليو من
# 9% حتى 11% في 2028. النظام القديم (تسجيل قبل 3 يوليو 2024) ثابت 9%.
# الموظف: معاش + ساند 0.75%. صاحب العمل: معاش + أخطار 2% + ساند 0.75%.
GOSI_PENSION_STEPS = [
    ("2024-07-03", "9"),  # أول سنة: 18% إجمالي.
    ("2025-07-01", "9.5"),  # 19% إجمالي.
    ("2026-07-01", "10"),  # 20% إجمالي.
    ("2027-07-01", "10.5"),  # 21% إجمالي.
    ("2028-07-01", "11"),  # 22% إجمالي — النهاية.
]

GOSI_OLD_PENSION_RATE = "9"


def contract_types_for_country(country):
    """أنواع العقود المعرّفة لبلد — قائمة فارغة لبلد بلا تعريف."""
    pack = COUNTRY_PACKS.get(country) or {}
    return [dict(item) for item in (pack.get("contract_types") or [])]


def contract_type_entry(country, code):
    """مدخل نوع العقد في حزمة البلد — None إن لم يكن معرّفًا هناك."""
    for item in contract_types_for_country(country):
        if item["code"] == code:
            return item
    return None


def named_contract_type_codes(country):
    """أنواع العقود المسماة (كل ما ليس «أخرى» يدويًا)."""
    return [item["code"] for item in contract_types_for_country(country) if not item.get("manual")]


def get_tax_pack(country):
    """حزمة البلد — ترفض بصوت عالٍ إن لم توجد حزمة لهذا البلد."""
    pack = COUNTRY_PACKS.get(country)
    if pack is None:
        raise ValidationError(f"لا توجد حزمة ضرائب وتأمينات للبلد ({country})؛ أضف حزمة البلد قبل احتساب أي مرتبات.")
    return pack


def gosi_pension_rate(on_date, is_new_law: bool) -> str:
    """نسبة معاش GOSI السارية في تاريخ ما.

    النظام القديم: 9% ثابتة. النظام الجديد: الشريحة السارية في التاريخ
    (9.5% من يوليو 2025، 10% من يوليو 2026، 10.5% من يوليو 2027،
    11% من يوليو 2028). قبل يوليو 2024: 9%.
    """
    import datetime

    if not is_new_law:
        return GOSI_OLD_PENSION_RATE
    if isinstance(on_date, str):
        on_date = datetime.date.fromisoformat(on_date)
    rate = GOSI_OLD_PENSION_RATE
    for valid_from, step_rate in GOSI_PENSION_STEPS:
        if on_date >= datetime.date.fromisoformat(valid_from):
            rate = step_rate
    return rate


def insurance_history_for(country):
    """سجل إصدارات أرقام التأمينات المؤرخة لبلد (نسخة لا تُعدَّل)."""
    pack = COUNTRY_PACKS.get(country) or {}
    return [dict(entry) for entry in (pack.get("insurance_history") or [])]


def insurance_entry_for_date(country, on_date=None):
    """الإصدار الساري في تاريخ وحالته: confirmed أو carried_forward.

    carried_forward = التاريخ بعد آخر إصدار مؤكد، فالأرقام المستخدمة هي
    أرقام السنة السابقة. الحساب يكمل (إيقاف الرواتب أول يناير ضرر أكبر)
    لكن الحالة تُرجع صريحة لتظهر على الكشف بدل أن تمرّ صامتة.
    """
    if on_date is None:
        on_date = clock_today()
    if isinstance(on_date, str):
        on_date = date.fromisoformat(on_date)
    history = insurance_history_for(country)
    if not history:
        raise ValidationError(f"لا يوجد سجل مؤرخ لأرقام تأمينات البلد ({country}).")
    for entry in history:
        start = date.fromisoformat(str(entry["valid_from"]))
        end = date.fromisoformat(str(entry["valid_to"])) if entry.get("valid_to") else None
        if on_date >= start and (end is None or on_date <= end):
            return entry, "confirmed"
    last = history[-1]
    last_end = date.fromisoformat(str(last["valid_to"])) if last.get("valid_to") else None
    if last_end is not None and on_date > last_end:
        return last, "carried_forward"
    raise ValidationError(f"تاريخ {on_date} يسبق أول إصدار مؤرخ لأرقام تأمينات البلد ({country}).")


def pack_insurance_config(country, is_saudi_national=True, on_date=None, is_new_law=False):
    """إعدادات التأمينات الافتراضية للبلد (من الحزمة).

    للسعودية: يراعي تاريخ الدورة (on_date) ونظام الموظف (قديم/جديد)
    في شريحة المعاش المتصاعدة؛ بلا تاريخ يُحسب على اليوم.
    """

    pack = get_tax_pack(country)
    if country == "SA" and not is_saudi_national:
        return dict(pack["insurance_expat"])
    if country == "SA" and is_saudi_national:
        on_date = on_date or clock_today()
        pension = gosi_pension_rate(on_date, is_new_law)
        config = dict(insurance_entry_for_date(country, on_date)[0])
        config.pop("valid_from", None)
        config.pop("valid_to", None)
        config.pop("confirmed", None)
        config.pop("source", None)
        config["employee_rate"] = str(Decimal(pension) + Decimal("0.75"))  # معاش + ساند
        config["employer_rate"] = str(Decimal(pension) + Decimal("2") + Decimal("0.75"))  # معاش + أخطار + ساند
        return config
    entry = insurance_entry_for_date(country, on_date)[0]
    return {key: value for key, value in entry.items() if key not in ("valid_from", "valid_to", "confirmed", "source")}


def insurance_uses_live_pack(country):
    """هل يقرأ محرك الاحتساب حزمة التأمينات الحية بدل إعدادات الشركة المخزنة؟

    السعودية: النسب تتبع جنسية الموظف وشريحة المعاش بتاريخ الدورة، فيقرأ
    المحرك الحزمة لحظة الاحتساب ولا يقرأ configuration الشركة. مصر: إعدادات
    الشركة المخزنة هي المرجع (الحزمة تُنسخ وقت البذر ويُنبَّه عند تغيّرها).
    """
    return country == "SA"


def insurance_pack_version(country):
    """إصدار حزمة التأمينات لبلد (None إن لم توجد حزمة)."""
    pack = COUNTRY_PACKS.get(country) or {}
    return pack.get("insurance_version")


def insurance_valid_until(country):
    """آخر يوم تسري فيه أرقام حزمة التأمينات لبلد (None إن لم تُحدَّد)."""
    history = insurance_history_for(country)
    raw = history[-1].get("valid_to") if history else (COUNTRY_PACKS.get(country) or {}).get("insurance_valid_until")
    if not raw:
        return None
    return date.fromisoformat(str(raw)) if isinstance(raw, str) else raw
