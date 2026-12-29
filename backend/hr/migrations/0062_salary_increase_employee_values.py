"""قيمة زيادة لكل موظف لوحده في قرار الزيادة (قرار أحمد ٢٨/١٢/٢٠٢٦)."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("hr", "0061_seed_egypt_tax_versions_again"),
    ]

    operations = [
        migrations.AddField(
            model_name="salaryincreasedecision",
            name="employee_values",
            field=models.JSONField(blank=True, default=dict, verbose_name="قيم الزيادة لكل موظف"),
        ),
    ]
