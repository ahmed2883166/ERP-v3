from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("purchasing", "0016_supplierpayment_draft_status"),
    ]

    operations = [
        migrations.AddField(
            model_name="purchaseinvoiceline",
            name="price_variance",
            field=models.DecimalField(
                blank=True,
                decimal_places=2,
                max_digits=14,
                null=True,
                verbose_name="فرق سعر الشراء على 5100",
            ),
        ),
    ]
