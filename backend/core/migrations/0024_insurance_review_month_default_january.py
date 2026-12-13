"""شهر مراجعة أجر التأمين الافتراضي = يناير (1) بدل يوليو (7).

الشركات التي عدّلت إعداد أجر التأمين يدويًا لها سطر تدقيق
``insurance_wage_settings_changed``، فتُستثنى من التحديث ويبقى شهرها كما
اختارته. الشركات الأخرى التي ما زالت على القيمة الافتراضية القديمة (7)
تُنقل إلى يناير.
"""

import django.core.validators
from django.db import migrations, models


def move_default_to_january(apps, schema_editor):
    Company = apps.get_model("core", "Company")
    AuditLog = apps.get_model("audit", "AuditLog")
    changed_by_hand = set(
        AuditLog.objects.filter(details__event="insurance_wage_settings_changed")
        .exclude(company_id=None)
        .values_list("company_id", flat=True)
    )
    Company.objects.filter(insurance_review_month=7).exclude(pk__in=changed_by_hand).update(insurance_review_month=1)


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0023_company_insurance_wage_policy"),
        ("audit", "0001_initial"),
    ]

    operations = [
        migrations.AlterField(
            model_name="company",
            name="insurance_review_month",
            field=models.PositiveSmallIntegerField(
                blank=True,
                default=1,
                null=True,
                validators=[
                    django.core.validators.MinValueValidator(1),
                    django.core.validators.MaxValueValidator(12),
                ],
                verbose_name="شهر مراجعة أجر التأمين (1-12)",
            ),
        ),
        migrations.RunPython(move_default_to_january, migrations.RunPython.noop),
    ]
