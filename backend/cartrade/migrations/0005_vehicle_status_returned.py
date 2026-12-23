"""حالة «مرتجعة للمورّد» لسجل العربية — مرتجع الشراء يخرج السيارة من القائمة.

مرتجع شراء سيارة كان يخرجها من المخزون بقيمتها (والسيريال يصير RETURNED)
وسجل العربية يبقى AVAILABLE قابلًا للحجز والبيع — أي حجز عربية غير موجودة.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("cartrade", "0004_vehicle_status_damaged"),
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
                    ("RETURNED", "مرتجعة للمورّد"),
                ],
                default="AVAILABLE",
                max_length=16,
            ),
        ),
    ]
