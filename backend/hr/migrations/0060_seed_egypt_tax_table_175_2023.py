"""بذر إصدار جدول ضريبة الدخل المصري لقانون 175 لسنة 2023.

الفترة: 2023-10-31 (اليوم التالي لنشر القانون في الجريدة الرسمية) حتى
2024-02-29 (آخر يوم قبل سريان قانون 7 لسنة 2024 على المرتبات، وهو أول
الشهر التالي لنشره في 21 فبراير 2024). الإصدار الحالي (7/2024) لا يُمسّ:
كل قانون إصدار مؤرَّخ مستقل.
"""

from django.db import migrations

from hr.tax_data import (
    EGYPT_LAW_175_2023_BRACKET_GROUPS,
    EGYPT_LAW_175_2023_EXEMPTION,
    EGYPT_LAW_175_2023_VALID_FROM,
    EGYPT_LAW_175_2023_VALID_TO,
    EGYPT_LAW_7_2024_BRACKET_GROUPS,
    EGYPT_LAW_7_2024_EXEMPTION,
    EGYPT_LAW_7_2024_VALID_FROM,
)


def seed_egypt_tax_table_175_2023(apps, schema_editor):
    TaxTable = apps.get_model("hr", "TaxTable")
    TaxTableVersion = apps.get_model("hr", "TaxTableVersion")
    table, _ = TaxTable.objects.get_or_create(
        code="EG_INCOME_TAX",
        defaults={
            "country": "EG",
            "name_ar": "ضريبة الدخل على المرتبات",
            "law_reference": "قانون رقم 91 لسنة 2005 وتعديلاته",
        },
    )
    # الإصداران يُبذران معًا وبترتيب زمني واضح: بعض القواعد وصلت إليها
    # hr.0002 مسجّلة كمنفَّذة بلا صفوف (قاعدة بُنيت قبل وجود البذر أو
    # فُرّغت)، فكان التنصيب يبقى بلا إصدار سارٍ من 2024-03-01 ويمتنع احتساب
    # المرتبات. get_or_create يجعل التكرار آمنًا حيث الصف موجود.
    TaxTableVersion.objects.get_or_create(
        tax_table=table,
        valid_from=EGYPT_LAW_175_2023_VALID_FROM,
        defaults={
            "valid_to": EGYPT_LAW_175_2023_VALID_TO,
            "annual_personal_exemption": EGYPT_LAW_175_2023_EXEMPTION,
            "bracket_groups": EGYPT_LAW_175_2023_BRACKET_GROUPS,
        },
    )
    TaxTableVersion.objects.get_or_create(
        tax_table=table,
        valid_from=EGYPT_LAW_7_2024_VALID_FROM,
        defaults={
            "valid_to": None,
            "annual_personal_exemption": EGYPT_LAW_7_2024_EXEMPTION,
            "bracket_groups": EGYPT_LAW_7_2024_BRACKET_GROUPS,
        },
    )


def noop(apps, schema_editor):
    pass


class Migration(migrations.Migration):
    dependencies = [
        ("hr", "0059_rename_statutory_components"),
    ]

    operations = [
        migrations.RunPython(seed_egypt_tax_table_175_2023, noop),
    ]
