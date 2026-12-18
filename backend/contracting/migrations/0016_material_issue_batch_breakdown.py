from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("contracting", "0015_project_cost_center"),
    ]

    operations = [
        migrations.AddField(
            model_name="materialissue",
            name="batch_breakdown",
            field=models.JSONField(blank=True, default=list, verbose_name="تفصيل التشغيلات المصروفة"),
        ),
        migrations.AddField(
            model_name="materialissuereturn",
            name="batch_breakdown",
            field=models.JSONField(blank=True, default=list, verbose_name="تفصيل التشغيلات المُعادة"),
        ),
    ]
