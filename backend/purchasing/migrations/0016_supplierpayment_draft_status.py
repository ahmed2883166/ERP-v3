from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("purchasing", "0015_purchaseinvoice_purchasing__company_c95bc6_idx"),
    ]

    operations = [
        migrations.AlterField(
            model_name="supplierpayment",
            name="status",
            field=models.CharField(
                choices=[("DRAFT", "مسودة"), ("POSTED", "مرحّلة"), ("REVERSED", "معكوسة")],
                default="POSTED",
                max_length=12,
                verbose_name="الحالة",
            ),
        ),
    ]
