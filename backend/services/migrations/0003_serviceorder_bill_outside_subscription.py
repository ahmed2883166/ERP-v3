from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("services", "0002_servicebillingcycle_serviceworkordermaterial_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="serviceorder",
            name="bill_outside_subscription",
            field=models.BooleanField(default=False, verbose_name="خارج نطاق الاشتراك — يُفوتر بقيمته منفصلًا"),
        ),
    ]
