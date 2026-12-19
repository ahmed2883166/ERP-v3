from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("retail", "0051_stockadjustment_reversal"),
    ]

    operations = [
        migrations.AlterField(
            model_name="stockcountsession",
            name="status",
            field=models.CharField(
                choices=[
                    ("DRAFT", "مسودة"),
                    ("COUNTING", "جارٍ العدّ"),
                    ("REVIEW", "بانتظار المراجعة"),
                    ("APPROVED", "معتمد"),
                    ("CANCELLED", "ملغي"),
                    ("REVERSED", "معكوس"),
                ],
                default="DRAFT",
                max_length=12,
                verbose_name="الحالة",
            ),
        ),
    ]
