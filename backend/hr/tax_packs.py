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
from django.core.exceptions import ValidationError

COUNTRY_PACKS = {
    "EG": {
        "code": "EG",
        "name_ar": "مصر",
        "has_income_tax": True,
        "tax_table_code": "EG_INCOME_TAX",
        "tax_table_name_ar": "ضريبة الدخل — قانون 7 لسنة 2024",
        "tax_law_reference": "قانون 7 لسنة 2024",
        "insurance": {
            "min_base": "2700", "max_base": "16700",
            "employee_rate": "11", "employer_rate": "18.75",
        },
    },
    "SA": {
        "code": "SA",
        "name_ar": "السعودية",
        "has_income_tax": False,
        "tax_table_code": None,
        "tax_table_name_ar": "",
        "tax_law_reference": "لا ضريبة دخل على الرواتب — GOSI",
        # سعودي (النظام القائم): معاش 9% + أخطار 2% (صاحب عمل) + ساند 0.75%.
        "insurance": {
            "min_base": "1500", "max_base": "45000",
            "employee_rate": "9.75", "employer_rate": "11.75",
        },
        # غير سعودي: أخطار مهنية 2% من صاحب العمل فقط.
        "insurance_expat": {
            "min_base": "400", "max_base": "45000",
            "employee_rate": "0", "employer_rate": "2",
        },
    },
}


def get_tax_pack(country):
    """حزمة البلد — ترفض بصوت عالٍ إن لم توجد حزمة لهذا البلد."""
    pack = COUNTRY_PACKS.get(country)
    if pack is None:
        raise ValidationError(
            f"لا توجد حزمة ضرائب وتأمينات للبلد ({country})؛ "
            "أضف حزمة البلد قبل احتساب أي مرتبات."
        )
    return pack


def pack_insurance_config(country, is_saudi_national=True):
    """إعدادات التأمينات الافتراضية للبلد (من الحزمة)."""
    pack = get_tax_pack(country)
    if country == "SA" and not is_saudi_national:
        return dict(pack["insurance_expat"])
    return dict(pack["insurance"])
