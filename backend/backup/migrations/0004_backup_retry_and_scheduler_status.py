from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("backup", "0003_backupsettings_backuprun_secondary"),
    ]

    operations = [
        migrations.AddField(
            model_name="backuprun",
            name="attempts",
            field=models.PositiveIntegerField(default=1, verbose_name="عدد المحاولات"),
        ),
        migrations.AddField(
            model_name="backupschedule",
            name="consecutive_failures",
            field=models.PositiveIntegerField(default=0, verbose_name="فشل متتالٍ"),
        ),
        migrations.AddField(
            model_name="backupschedule",
            name="last_error",
            field=models.TextField(blank=True, default="", verbose_name="آخر خطأ"),
        ),
        migrations.AddField(
            model_name="backupschedule",
            name="last_status",
            field=models.CharField(blank=True, default="", max_length=10, verbose_name="آخر حالة"),
        ),
        migrations.AddField(
            model_name="backupschedule",
            name="last_success_at",
            field=models.DateTimeField(blank=True, null=True, verbose_name="آخر نسخة ناجحة"),
        ),
        migrations.AddField(
            model_name="backupschedule",
            name="next_retry_at",
            field=models.DateTimeField(blank=True, null=True, verbose_name="إعادة المحاولة التالية"),
        ),
        migrations.AlterField(
            model_name="backupschedule",
            name="last_run_at",
            field=models.DateTimeField(blank=True, null=True, verbose_name="آخر محاولة تشغيل"),
        ),
    ]
