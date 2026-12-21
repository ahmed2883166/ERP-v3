# إجازات-7 (دفعة إصلاح 3): نسبة أجر المرضية بين 0 و100٪ حصرًا —
# نسبة 150٪ كانت تجعل الاستقطاع سالبًا فيزيد الصافي فوق الأجر.

from decimal import Decimal

import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("hr", "0043_payroll_cycle_rule_snapshot"),
    ]

    operations = [
        migrations.AlterField(
            model_name="leavepolicy",
            name="sick_first_rate",
            field=models.DecimalField(
                decimal_places=2,
                default=Decimal("75"),
                max_digits=5,
                validators=[
                    django.core.validators.MinValueValidator(Decimal("0")),
                    django.core.validators.MaxValueValidator(Decimal("100")),
                ],
                verbose_name="نسبة أجر الشريحة الأولى (٪)",
            ),
        ),
        migrations.AlterField(
            model_name="leavepolicy",
            name="sick_second_rate",
            field=models.DecimalField(
                decimal_places=2,
                default=Decimal("85"),
                max_digits=5,
                validators=[
                    django.core.validators.MinValueValidator(Decimal("0")),
                    django.core.validators.MaxValueValidator(Decimal("100")),
                ],
                verbose_name="نسبة أجر الشريحة الثانية (٪)",
            ),
        ),
        migrations.AddConstraint(
            model_name="leavepolicy",
            constraint=models.CheckConstraint(
                condition=models.Q(sick_first_rate__gte=0, sick_first_rate__lte=100),
                name="ck_leave_policy_sick_first_rate_range",
            ),
        ),
        migrations.AddConstraint(
            model_name="leavepolicy",
            constraint=models.CheckConstraint(
                condition=models.Q(sick_second_rate__gte=0, sick_second_rate__lte=100),
                name="ck_leave_policy_sick_second_rate_range",
            ),
        ),
    ]
