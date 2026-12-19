"""حالة «تالفة (مشطوبة)» للعربية — نهاية مسار شطب السيارة التالفة.

«ملغاة» تعني مستندًا أُلغي قبل الاستلام بلا أثر مخزون، وليست سيارة موجودة
تلفت بعد الاستلام: هذه تخرج من المخزون بقيد خسارة 5200/1200 وتبقى
مسجّلة بحالتها (CAR-4).
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("cartrade", "0003_vehiclereservation_reserved_from_and_more"),
    ]

    operations = [
        migrations.AlterField(
            model_name="vehicle",
            name="status",
            field=models.CharField(
                choices=[
                    ("AVAILABLE", "متاحة"),
                    ("RESERVED", "محجوزة"),
                    ("SOLD", "مباعة"),
                    ("CANCELLED", "ملغاة"),
                    ("DAMAGED", "تالفة (مشطوبة)"),
                ],
                default="AVAILABLE",
                max_length=16,
            ),
        ),
    ]
