"""بذر الإصدارات التاريخية لضريبة الدخل المصرية (بند 22).

قبل هذه الهجرة كان في الجدول إصدار واحد ساري من 2024-03-01، فأي دورة
مرتبات قبل مارس 2024 تُرفض «لا يوجد إصدار سارٍ» — فيتوقف الترحيل التاريخي
وإقفال السنوات القديمة. الإصدارات هنا مأخوذة من نصوص القوانين (روابط
المصادر في `hr/tax_data.py`) ومؤرخة بتواريخ سريانها.

الجدول ليس نصًا صلبًا: كل إصدار صف قابل للتعديل من الشاشة، والهجرة لا
تكتب فوق إصدار 2024 القائم.
"""

from django.db import migrations


def seed_historical_versions(apps, schema_editor):
    from hr.tax_data import (
        EGYPT_LAW_16_2020_BRACKET_GROUPS,
        EGYPT_LAW_16_2020_VALID_FROM,
        EGYPT_LAW_26_2020_PERSONAL_EXEMPTION,
        EGYPT_LAW_26_2020_VALID_FROM,
        EGYPT_LAW_82_2017_BRACKET_GROUPS,
        EGYPT_LAW_82_2017_PERSONAL_EXEMPTION,
        EGYPT_LAW_82_2017_VALID_FROM,
    )

    TaxTable = apps.get_model("hr", "TaxTable")
    TaxTableVersion = apps.get_model("hr", "TaxTableVersion")

    table = TaxTable.objects.filter(code="EG_INCOME_TAX").first()
    if table is None:
        return

    versions = [
        # قانون 82/2017: الإعفاء الشخصي 7000 (مادة 13 قبل تعديل 2020).
        (
            EGYPT_LAW_82_2017_VALID_FROM,
            "2020-03-03",
            EGYPT_LAW_82_2017_PERSONAL_EXEMPTION,
            EGYPT_LAW_82_2017_BRACKET_GROUPS,
        ),
        # قانون 16/2020: شرائح 8000 وخصم 85/45/7.5.
        (
            EGYPT_LAW_16_2020_VALID_FROM,
            "2020-06-30",
            EGYPT_LAW_82_2017_PERSONAL_EXEMPTION,
            EGYPT_LAW_16_2020_BRACKET_GROUPS,
        ),
        # قانون 26/2020: الإعفاء الشخصي 9000 من أول يوليو 2020.
        (
            EGYPT_LAW_26_2020_VALID_FROM,
            "2024-02-29",
            EGYPT_LAW_26_2020_PERSONAL_EXEMPTION,
            EGYPT_LAW_16_2020_BRACKET_GROUPS,
        ),
    ]
    for valid_from, valid_to, exemption, groups in versions:
        TaxTableVersion.objects.get_or_create(
            tax_table=table,
            valid_from=valid_from,
            defaults={
                "valid_to": valid_to,
                "annual_personal_exemption": exemption,
                "bracket_groups": groups,
            },
        )


def noop(apps, schema_editor):
    pass


class Migration(migrations.Migration):
    dependencies = [
        ("hr", "0045_insuranceauthority_insurancesettlement_and_more"),
    ]

    operations = [
        migrations.RunPython(seed_historical_versions, noop),
    ]
