"""بذر نوعَي مكافأة جاهزين (أداء، عيد) في الشركات القائمة.

قرار أحمد: نوع المكافأة يفضل بند مرتبات (لا كيان مستقل)، خاضع للضريبة
افتراضيًا، وبذر نوعين فقط. «نهاية الخدمة» لا تُبذر لاختلاف معاملتها
القانونية. الشركات الجديدة تأخذها من `seed_company_hr_defaults`، وهذه
الهجرة تغطي الشركات الموجودة قبل الإضافة.
"""

from decimal import Decimal

from django.db import migrations


BONUS_TYPES = (
    # (الكود، الاسم، طريقة الاحتساب)
    ("BONUS-PERF", "مكافأة أداء", "percent_basic"),
    ("BONUS-EID", "مكافأة عيد", "fixed"),
)


def seed_bonus_types(apps, schema_editor):
    Company = apps.get_model("core", "Company")
    PayrollComponent = apps.get_model("hr", "PayrollComponent")
    ChartOfAccount = apps.get_model("accounting", "ChartOfAccount")

    for company in Company.objects.all():
        expense = (
            ChartOfAccount.objects.filter(company=company, code="6200").first()
            or ChartOfAccount.objects.filter(company=company, code__startswith="62").order_by("code").first()
        )
        for code, name, method in BONUS_TYPES:
            if PayrollComponent.objects.filter(company=company, code=code).exists():
                continue
            PayrollComponent.objects.create(
                company=company,
                code=code,
                name_ar=name,
                kind="earning",
                method=method,
                base="basic",
                default_value=Decimal("0"),
                affects_taxable_base=True,
                affects_insurance_base=False,
                expense_account=expense,
            )


def unseed_bonus_types(apps, schema_editor):
    PayrollComponent = apps.get_model("hr", "PayrollComponent")
    PayrollComponent.objects.filter(code__in=[code for code, _name, _method in BONUS_TYPES]).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("hr", "0032_bonus_run_target_period_pair"),
        ("accounting", "0025_merge_20261219_0810"),
        ("core", "0028_company_require_cost_center"),
    ]

    operations = [migrations.RunPython(seed_bonus_types, unseed_bonus_types)]
