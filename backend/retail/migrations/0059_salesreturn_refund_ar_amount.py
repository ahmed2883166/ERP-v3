from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("retail", "0058_customeradvance_source_receipt"),
    ]

    operations = [
        migrations.AddField(
            model_name="salesreturn",
            name="refund_ar_amount",
            field=models.DecimalField(
                blank=True,
                decimal_places=2,
                max_digits=14,
                null=True,
                verbose_name="المخصوم من الذمة عند الترحيل",
            ),
        ),
    ]
