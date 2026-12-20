"""HR-19أ: شرائح أجر الإجازة المرضية على سياسة الإجازات.

قانون العمل المصري: ٧٥٪ من الأجر لأول ٩٠ يومًا مرضية، و٨٥٪ للـ٩٠ التالية،
وبعدها بلا أجر (قرار ٢٠ ديسمبر ٢٠٢٦). الافتراضيات لا تغيّر أي رقم قائم
لأن الاستقطاع لم يكن موجودًا أصلًا.
"""

from decimal import Decimal

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("hr", "0038_leavepolicy_cap_applies_to_settlement")]
    operations = [
        migrations.AddField(
            model_name="leavepolicy",
            name="sick_paid_days_first",
            field=models.PositiveSmallIntegerField(default=90, verbose_name="أيام المرضية بأجر الشريحة الأولى"),
        ),
        migrations.AddField(
            model_name="leavepolicy",
            name="sick_first_rate",
            field=models.DecimalField(
                decimal_places=2, default=Decimal("75"), max_digits=5, verbose_name="نسبة أجر الشريحة الأولى (٪)"
            ),
        ),
        migrations.AddField(
            model_name="leavepolicy",
            name="sick_paid_days_second",
            field=models.PositiveSmallIntegerField(default=90, verbose_name="أيام المرضية بأجر الشريحة الثانية"),
        ),
        migrations.AddField(
            model_name="leavepolicy",
            name="sick_second_rate",
            field=models.DecimalField(
                decimal_places=2, default=Decimal("85"), max_digits=5, verbose_name="نسبة أجر الشريحة الثانية (٪)"
            ),
        ),
    ]
