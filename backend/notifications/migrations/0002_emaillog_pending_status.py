from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("notifications", "0001_initial"),
    ]

    operations = [
        migrations.AlterField(
            model_name="emaillog",
            name="status",
            field=models.CharField(
                choices=[("PENDING", "قيد الإرسال"), ("SENT", "أُرسلت"), ("FAILED", "فشلت")],
                default="PENDING",
                max_length=16,
                verbose_name="الحالة",
            ),
        ),
    ]
