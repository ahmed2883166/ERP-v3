from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0030_company_customs_transit_account"),
    ]

    operations = [
        migrations.AddField(
            model_name="company",
            name="post_dated_cheques_enabled",
            field=models.BooleanField(
                default=False,
                verbose_name="ترحيل الشيكات الصادرة المؤجلة عند الإصدار",
            ),
        ),
    ]
