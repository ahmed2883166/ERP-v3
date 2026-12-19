"""مجموعة قواعد مرتبات افتراضية بنسب التأمينات للشركات التي بلا قواعد.

قرار ١٩ ديسمبر ٢٠٢٦: مسير المرتبات كان يخرج بصافي = الإجمالي بلا أي
استقطاع لأن مجموعة قواعد الشركة مفيهاش نسب تأمينات. شركة بلا مجموعة
قواعد نشطة تأخذ هنا مجموعة افتراضية بنسب حزمة بلدها (مصر ١١٪ / ١٨٫٧٥٪
بحد أدنى ٢٧٠٠ وأقصى ١٦٧٠٠، والسعودية ٩٫٧٥٪ / ١١٫٧٥٪ بحد أدنى ١٥٠٠
وأقصى ٤٥٠٠٠). الأرقام مجمّدة هنا عن قصد: الهجرة تحكي ما بُذر يومها،
وتحديث الحزمة لاحقًا لا يُعيد كتابة تاريخ.

الشركة التي لها مجموعة قواعد نشطة لا تُمسّ: أرقامها اختيار صاحبها،
و«حزمة قديمة» تُنبَّه بشاشة حالة حزمة التأمينات لا تُستبدل صامتة.
"""

from datetime import date

from django.db import migrations

PACKS = {
    "EG": {
        "name": "قواعد افتراضية — مصر",
        "insurance": {
            "min_base": "2700",
            "max_base": "16700",
            "employee_rate": "11",
            "employer_rate": "18.75",
        },
        "insurance_version": "2026-01-01",
    },
    "SA": {
        "name": "قواعد افتراضية — السعودية",
        "insurance": {
            "min_base": "1500",
            "max_base": "45000",
            "employee_rate": "9.75",
            "employer_rate": "11.75",
            "hazard_rate": "2",
            "hazard_min_base": "1500",
            "hazard_max_base": "45000",
        },
        "insurance_version": "2026-01-01",
    },
}


def seed_default_rulesets(apps, schema_editor):
    Company = apps.get_model("core", "Company")
    PayrollRuleSet = apps.get_model("hr", "PayrollRuleSet")
    FiscalYear = apps.get_model("core", "FiscalYear")

    for company in Company.objects.all():
        if PayrollRuleSet.objects.filter(company=company, is_active=True).exists():
            continue
        pack = PACKS.get(company.country)
        if pack is None:
            continue
        fiscal_year = FiscalYear.objects.filter(company=company).order_by("-start_date").first()
        effective_from = fiscal_year.start_date if fiscal_year else date(date.today().year, 1, 1)
        PayrollRuleSet.objects.create(
            company=company,
            country=company.country,
            name=pack["name"],
            effective_from=effective_from,
            effective_to=None,
            configuration={
                "insurance": dict(pack["insurance"]),
                "insurance_version": pack["insurance_version"],
            },
            retirement_age=60,
            is_active=True,
        )


class Migration(migrations.Migration):
    dependencies = [
        ("hr", "0033_seed_bonus_types"),
        ("core", "0028_company_require_cost_center"),
    ]

    operations = [
        migrations.RunPython(seed_default_rulesets, migrations.RunPython.noop),
    ]
