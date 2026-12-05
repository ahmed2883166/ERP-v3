from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("backup", "0002_scheduled_backups"),
        ("core", "0008_company_count_counter_company_delivery_counter_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="backuprun",
            name="secondary_status",
            field=models.CharField(blank=True, default="", max_length=16, verbose_name="حالة النسخة الثانية"),
        ),
        migrations.AddField(
            model_name="backuprun",
            name="secondary_error",
            field=models.TextField(blank=True, default="", verbose_name="خطأ النسخة الثانية"),
        ),
        migrations.CreateModel(
            name="BackupSettings",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "secondary_dir",
                    models.CharField(blank=True, default="", max_length=512, verbose_name="مجلد النسخة الثانية"),
                ),
                (
                    "last_secondary_status",
                    models.CharField(blank=True, default="", max_length=16, verbose_name="آخر حالة نسخة ثانية"),
                ),
                ("last_secondary_error", models.TextField(blank=True, default="", verbose_name="آخر خطأ نسخة ثانية")),
                ("last_secondary_at", models.DateTimeField(blank=True, null=True, verbose_name="آخر نسخة ثانية")),
                ("updated_at", models.DateTimeField(auto_now=True, verbose_name="آخر تحديث")),
                (
                    "company",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="backup_settings",
                        to="core.company",
                        verbose_name="الشركة",
                    ),
                ),
            ],
            options={
                "verbose_name": "إعدادات النسخ الاحتياطي",
                "verbose_name_plural": "إعدادات النسخ الاحتياطي",
            },
        ),
    ]
