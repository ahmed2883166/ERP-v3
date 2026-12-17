"""مركز التكلفة على الموظف ولقطة النتيجة (مراجعة 16 ديسمبر، البند 15/87).

الاعتماد على عقدة الدمج 0013 وحدها — التعارض بين 0010 و0012 محلول على main.
"""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("cost_centers", "0001_initial"),
        ("hr", "0013_merge_20261217"),
    ]

    operations = [
        migrations.AddField(
            model_name="employee",
            name="cost_center",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="employees",
                to="cost_centers.costcenter",
                verbose_name="مركز التكلفة",
            ),
        ),
        migrations.AddField(
            model_name="payrollresult",
            name="cost_center",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="payroll_results",
                to="cost_centers.costcenter",
                verbose_name="مركز التكلفة وقت الاحتساب",
            ),
        ),
    ]
