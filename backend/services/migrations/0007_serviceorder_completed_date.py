from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("services", "0006_service_wip_reclass"),
    ]

    operations = [
        migrations.AddField(
            model_name="serviceorder",
            name="completed_date",
            field=models.DateField(blank=True, null=True, verbose_name="تاريخ الإنجاز المحاسبي"),
        ),
    ]
