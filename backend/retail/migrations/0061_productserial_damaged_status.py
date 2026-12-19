"""حالة «تالف (مشطوب)» للسيريال — شطب الوحدة التالفة من المخزون.

قبلها كانت الوحدة التالفة تبقى AVAILABLE: التسوية الكمية ترفض الأصناف
المتتبعة بالسيريال، فلا مسار لشطبها، فتبقى في الجرد وتقييم المخزون
كأنها قابلة للبيع بلا مصروف تلف (CAR-4). الشطب يمرّ من
`cartrade.services.write_off_damaged_vehicle` (ولأي موديول آخر) بقيد
مدين 5200 / دائن 1200، ثم تُوسم الوحدة DAMAGED فلا تُباع ولا تُحجز.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("retail", "0060_stockcostlayer_serial"),
    ]

    operations = [
        migrations.AlterField(
            model_name="productserial",
            name="status",
            field=models.CharField(
                choices=[
                    ("AVAILABLE", "متاح"),
                    ("SOLD", "مباع"),
                    ("RETURNED", "مرتجع للمورّد"),
                    ("IN_TRANSIT", "في الطريق (تحويل لم يُستلم)"),
                    ("DAMAGED", "تالف (مشطوب)"),
                ],
                default="AVAILABLE",
                max_length=16,
                verbose_name="الحالة",
            ),
        ),
    ]
