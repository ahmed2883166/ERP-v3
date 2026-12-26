"""أمر التقاط «الصورة الذهبية» لسلوك بلد قبل تحويله إلى حزمة.

الغرض: إثبات **صفر تغيير سلوك**. الأمر يطبع JSON فيه كل رقم وتسمية
يستخدمها البرنامج اليوم لبلد معيّن، مقروءة من الكود القائم نفسه (لا من
الحزمة). الصورة تُحفظ في المستودع قبل أي تعديل، وبعد التحويل يقارنها
التست بمخرجات الحزمة: أي فرق في قرش أو في حرف عربي = تغيير سلوك.

الاستخدام:
    python manage.py dump_country_baseline --country EG --out /tmp/eg.json
    python manage.py dump_country_baseline --country EG > /tmp/eg.json
"""

import json
from datetime import date
from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError

# تواريخ القراءة الثابتة في الصورة: قبل إصدار التأمينات، وأوله، ووسط السنة،
# وبعد آخر إصدار مؤكد (لاختبار حالة carried_forward).
INSURANCE_DATES = ("2025-06-30", "2026-01-01", "2026-07-01", "2027-01-01")
# رواتب شهرية تغطي كل مجموعات الشرائح (من تحت الإعفاء إلى أعلى شريحة).
SALARY_SAMPLES = ("3000", "10000", "25000", "60000", "200000")


def _num(value):
    """نص رقم بلا أصفار زائدة: Decimal("14.00") ← "14"."""
    text = format(Decimal(str(value)), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def build_baseline(country="EG"):
    """قاموس الصورة الذهبية لبلد — مقروء من الكود القائم."""
    from accounting.services import DEFAULT_CHART
    from accounting.statement_class import derive_statement_class
    from core.views import CompanyViewSet
    from hr.models import LeavePolicy
    from hr.payslips import IBAN_LENGTHS
    from hr.services import annual_income_tax, annual_taxable_base
    from hr.tax_data import EGYPT_LAW_7_2024_BRACKET_GROUPS, EGYPT_LAW_7_2024_EXEMPTION, EGYPT_LAW_7_2024_VALID_FROM
    from hr.tax_packs import insurance_entry_for_date, insurance_history_for, pack_insurance_config
    from printing.documents import EINVOICE_AUTHORITY_LABELS

    from countries.models import CountryPack, PackTaxCode, PackWhtRate

    country = (country or "EG").strip().upper()

    chart = [
        {
            "code": code,
            "name_ar": name,
            "kind": str(kind),
            "statement_class": derive_statement_class(kind, [name], [code])[0],
        }
        for code, name, kind in DEFAULT_CHART
    ]

    # الأكواد والنسب من حزمة البلد (كانت ثوابت في `tax.models`)، بترتيب
    # ثابت بالكود وبالاسم حتى تُقارن الصورة بالحرف مع الملف المحفوظ.
    pack = CountryPack.objects.filter(country__code=country).order_by("-effective_from").first()
    tax_codes = [
        {
            "code": row.code,
            "name_ar": row.name_ar,
            "rate": _num(row.rate),
            "category": str(row.category),
            "is_recoverable": bool(row.is_recoverable),
        }
        for row in PackTaxCode.objects.filter(pack=pack).order_by("code")
    ]
    wht_rates = [
        {"name": row.name, "rate": _num(row.rate)} for row in PackWhtRate.objects.filter(pack=pack).order_by("name")
    ]

    income_tax_versions = [
        {
            "valid_from": EGYPT_LAW_7_2024_VALID_FROM,
            "annual_personal_exemption": _num(EGYPT_LAW_7_2024_EXEMPTION),
            "bracket_groups": EGYPT_LAW_7_2024_BRACKET_GROUPS,
        }
    ]

    insurance_history = []
    for entry in insurance_history_for(country):
        insurance_history.append(
            {
                "valid_from": str(entry.get("valid_from")),
                "valid_to": str(entry.get("valid_to")) if entry.get("valid_to") else None,
                "confirmed": bool(entry.get("confirmed")),
                "min_base": _num(entry["min_base"]),
                "max_base": _num(entry["max_base"]),
                "employee_rate": _num(entry["employee_rate"]),
                "employer_rate": _num(entry["employer_rate"]),
            }
        )

    insurance_config = {}
    insurance_state = {}
    for raw in INSURANCE_DATES:
        day = date.fromisoformat(raw)
        try:
            config = pack_insurance_config(country, on_date=day)
            insurance_config[raw] = {key: _num(value) for key, value in sorted(config.items())}
            insurance_state[raw] = insurance_entry_for_date(country, day)[1]
        except Exception as exc:  # تاريخ يسبق أول إصدار: الصورة تسجّل الرفض نفسه
            insurance_config[raw] = {"error": str(exc)}
            insurance_state[raw] = "error"

    tax_config = {
        "annual_personal_exemption": _num(EGYPT_LAW_7_2024_EXEMPTION),
        "annual_bracket_groups": EGYPT_LAW_7_2024_BRACKET_GROUPS,
    }
    exemption = Decimal(str(EGYPT_LAW_7_2024_EXEMPTION))
    income_tax = {}
    for raw in SALARY_SAMPLES:
        base = annual_taxable_base(Decimal(raw), exemption)
        income_tax[raw] = {
            "annual_taxable": _num(base),
            "annual_tax": _num(annual_income_tax(base, tax_config)),
        }

    leave_defaults = {
        "annual_days": _num(LeavePolicy._meta.get_field("annual_days").default),
        "sick_days": _num(LeavePolicy._meta.get_field("sick_days").default),
        "emergency_days": _num(LeavePolicy._meta.get_field("emergency_days").default),
        "long_service_years": int(LeavePolicy._meta.get_field("long_service_years").default),
        "long_service_annual_days": _num(LeavePolicy._meta.get_field("long_service_annual_days").default),
        "long_service_age": int(LeavePolicy._meta.get_field("long_service_age").default),
        "sick_paid_days_first": int(LeavePolicy._meta.get_field("sick_paid_days_first").default),
        "sick_first_rate": _num(LeavePolicy._meta.get_field("sick_first_rate").default),
        "sick_paid_days_second": int(LeavePolicy._meta.get_field("sick_paid_days_second").default),
        "sick_second_rate": _num(LeavePolicy._meta.get_field("sick_second_rate").default),
    }

    einvoice = EINVOICE_AUTHORITY_LABELS.get(country)
    verification = {
        "tax_number_length": CompanyViewSet.TAX_NUMBER_LENGTHS.get(country),
        "iban_length": IBAN_LENGTHS.get(country),
        "einvoice_authority": einvoice[0] if einvoice else None,
        "einvoice_label": einvoice[1] if einvoice else None,
    }

    return {
        "country": country,
        "chart": chart,
        "tax_codes": tax_codes,
        "wht_rates": wht_rates,
        "income_tax_versions": income_tax_versions,
        "insurance_history": insurance_history,
        "insurance_config": insurance_config,
        "insurance_state": insurance_state,
        "income_tax": income_tax,
        "leave_defaults": leave_defaults,
        "verification": verification,
    }


class Command(BaseCommand):
    help = "يطبع صورة JSON لسلوك بلد في الكود القائم (أساس تست صفر تغيير سلوك)."

    def add_arguments(self, parser):
        parser.add_argument("--country", default="EG", help="كود البلد (افتراضي EG).")
        parser.add_argument("--out", default="", help="مسار ملف الإخراج (افتراضي: الشاشة).")

    def handle(self, *args, **options):
        country = (options["country"] or "EG").strip().upper()
        try:
            payload = build_baseline(country)
        except Exception as exc:
            raise CommandError(f"تعذر بناء الصورة الذهبية للبلد {country}: {exc}") from exc
        text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False)
        out = (options.get("out") or "").strip()
        if out:
            with open(out, "w", encoding="utf-8") as handle:
                handle.write(text + "\n")
            self.stdout.write(f"كُتبت الصورة في {out}")
        else:
            self.stdout.write(text)
