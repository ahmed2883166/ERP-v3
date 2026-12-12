# مكتوبة يدويًا — نقطة تفتيش الترخيص (شاهد ضد رجوع ساعة الجهاز).
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = []

    operations = [
        migrations.CreateModel(
            name="LicenseCheckpoint",
            fields=[
                (
                    "id",
                    models.PositiveSmallIntegerField(
                        default=1,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("last_seen", models.DateTimeField(verbose_name="آخر لحظة مسجَّلة")),
                (
                    "first_seen",
                    models.DateTimeField(blank=True, null=True, verbose_name="أول لحظة مسجَّلة"),
                ),
                (
                    "seen_count",
                    models.PositiveIntegerField(default=0, verbose_name="عدد مرات التشغيل المسجَّلة"),
                ),
                ("updated_at", models.DateTimeField(auto_now=True, verbose_name="وقت التحديث")),
            ],
            options={
                "verbose_name": "نقطة تفتيش الترخيص",
                "verbose_name_plural": "نقاط تفتيش الترخيص",
            },
        ),
    ]
