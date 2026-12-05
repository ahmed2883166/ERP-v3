"""بذر جدول ضريبة الدخل المصري — قانون 7 لسنة 2024 (ساري من 2024-03-01).

الجدول ليس نصًا صلبًا في الكود؛ يعيش كإصدار مؤرَّخ في قاعدة البيانات.
إذا تغيّر القانون، يُضاف إصدار جديد — لا يُكتب فوق هذا أبدًا.
"""

from django.db import migrations

from hr.tax_data import (
    EGYPT_LAW_7_2024_BRACKET_GROUPS,
    EGYPT_LAW_7_2024_EXEMPTION,
    EGYPT_LAW_7_2024_VALID_FROM,
)


def seed_egypt_tax_table(apps, schema_editor):
    TaxTable = apps.get_model("hr", "TaxTable")
    TaxTableVersion = apps.get_model("hr", "TaxTableVersion")
    table, _ = TaxTable.objects.get_or_create(
        code="EG_INCOME_TAX",
        defaults={
            "country": "EG",
            "name_ar": "ضريبة الدخل على المرتبات — قانون 7 لسنة 2024",
            "law_reference": "قانون رقم 7 لسنة 2024",
        },
    )
    TaxTableVersion.objects.get_or_create(
        tax_table=table,
        valid_from=EGYPT_LAW_7_2024_VALID_FROM,
        valid_to=None,
        defaults={
            "annual_personal_exemption": EGYPT_LAW_7_2024_EXEMPTION,
            "bracket_groups": EGYPT_LAW_7_2024_BRACKET_GROUPS,
        },
    )


def noop(apps, schema_editor):
    pass


class Migration(migrations.Migration):
    dependencies = [
        ("hr", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(seed_egypt_tax_table, noop),
    ]
