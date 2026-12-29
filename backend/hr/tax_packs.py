"""حزمة الضرائب والتأمينات حسب البلد — **واجهة توافق فقط، بلا أي رقم بلد**.

كانت هذه الوحدة تحمل أرقام مصر والسعودية في الكود. بعد نقلها إلى حزمة
البلد في قاعدة البيانات (`countries.models` + `countries.services`) لم يبق
فيها رقم: كل دالة هنا تعيد توجيه النداء إلى الحزمة، فتبقى الاستيرادات
القديمة تعمل على المصدر الجديد نفسه بدل أن تنكسر.

القاعدة التي قامت عليها المرحلة: رقم بلد يُقرأ من الحزمة بتاريخه، ولا يوجد
في الكود. بلد بلا حزمة يُرفض بصوت عالٍ بدل أن يُحتسب برقم مخمَّن.
"""

from decimal import Decimal

from countries.services import (
    contract_type_entry,
    contract_types_for_country,
    get_tax_pack,
    has_income_tax,
    insurance_component_rate,
    insurance_entry_for_date,
    insurance_history_for,
    insurance_pack_version,
    insurance_uses_live_pack,
    insurance_valid_until,
    named_contract_type_codes,
    pack_insurance_config,
)

__all__ = [
    "contract_type_entry",
    "contract_types_for_country",
    "get_tax_pack",
    "gosi_pension_rate",
    "has_income_tax",
    "insurance_entry_for_date",
    "insurance_history_for",
    "insurance_pack_version",
    "insurance_uses_live_pack",
    "insurance_valid_until",
    "named_contract_type_codes",
    "pack_insurance_config",
]


def gosi_pension_rate(on_date, is_new_law: bool, country: str = "SA") -> str:
    """نسبة مكوّن المعاش السارية في تاريخ — من جدول شرائح حزمة البلد.

    النظام القديم (تسجيل قبل 3 يوليو 2024): نسبته الثابتة. النظام الجديد:
    الشريحة السارية في التاريخ (9.5% من يوليو 2025، 10% من يوليو 2026،
    10.5% من يوليو 2027، 11% من يوليو 2028). الأرقام في الحزمة لا هنا.
    """
    rate = insurance_component_rate(country, "pension", on_date, new_law=bool(is_new_law))
    if rate is None:
        raise ValueError(f"حزمة البلد ({country}) لا تعرّف مكوّن معاش.")
    text = format(Decimal(str(rate)), "f")
    return text.rstrip("0").rstrip(".") if "." in text else text
