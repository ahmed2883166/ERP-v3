# Generated for M-035: حد اعتماد القيد اليدوي على مستوى الشركة.

from decimal import Decimal

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0028_company_require_cost_center"),
    ]

    operations = [
        migrations.AddField(
            model_name="company",
            name="manual_journal_approval_threshold",
            field=models.DecimalField(
                decimal_places=2,
                default=Decimal("10000"),
                max_digits=15,
                verbose_name="حد اعتماد القيد اليدوي",
            ),
        ),
    ]
