"""ربط سجل إعادة التعيين بالسجل السابق (M-059).

الرقم القومي فريد بين السجلات المفتوحة فقط: إعادة تعيين شخص انتهت خدمته
تُنشئ سجلًا جديدًا بنفس الرقم، ويشير الحقل الجديد للسجل القديم فتبقى فترات
الخدمة متصلة في تقرير واحد.
"""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("hr", "0019_fill_liability_account")]

    operations = [
        migrations.AddField(
            model_name="employee",
            name="previous_employee",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="rehired_employees",
                to="hr.employee",
                verbose_name="السجل السابق (إعادة تعيين)",
            ),
        ),
    ]
