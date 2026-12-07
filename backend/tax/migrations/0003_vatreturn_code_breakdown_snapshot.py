from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("tax", "0002_tax_codes"),
    ]

    operations = [
        migrations.AddField(
            model_name="vatreturn",
            name="code_breakdown_snapshot",
            field=models.JSONField(blank=True, default=dict, verbose_name="لقطة تفصيلة الأكواد عند التقديم"),
        ),
    ]
