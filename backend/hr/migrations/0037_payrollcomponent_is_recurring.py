"""HR-12ج: علامة «بدل مستمر» على بند المرتبات.

البند اليدوي متغيّر بطبيعته، فلا يدخل أجر نهاية الخدمة إلا بعلامة صريحة
(قرار ٢٠ ديسمبر ٢٠٢٦). الافتراضي False: لا يتغير رقم قائم لأي بند.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("hr", "0036_leave_policy_sa_thresholds")]
    operations = [
        migrations.AddField(
            model_name="payrollcomponent",
            name="is_recurring",
            field=models.BooleanField(default=False, verbose_name="بدل مستمر (يدخل أجر نهاية الخدمة)"),
        )
    ]
