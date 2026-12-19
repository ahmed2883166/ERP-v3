from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("medical", "0009_visitinvoice_insurance_snapshot"),
    ]

    operations = [
        migrations.AddField(
            model_name="visitinvoiceline",
            name="insurance_coverage_pct",
            field=models.DecimalField(
                blank=True,
                decimal_places=2,
                default=None,
                max_digits=5,
                null=True,
                verbose_name="نسبة تغطية التأمين للبند %",
            ),
        ),
    ]
