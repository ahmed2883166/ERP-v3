from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0033_company_fiscal_year_start_month"),
    ]

    operations = [
        migrations.AlterField(
            model_name="company",
            name="post_dated_cheques_enabled",
            field=models.BooleanField(
                default=True,
                verbose_name="ترحيل الشيكات الصادرة المؤجلة عند الإصدار",
            ),
        ),
    ]
