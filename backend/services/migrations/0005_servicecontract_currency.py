"""MH-096 — عملة العقد: خدمة بعملة أجنبية.

العقد يحمل عملته، وفاتورة الخدمة ترثها مع سعر الصرف الفعّال في تاريخ
الفاتورة. NULL = عملة الشركة الأساسية (سلوك كل العقود القائمة كما هو).
"""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("services", "0004_servicecontract_termination_renewal"),
    ]

    operations = [
        migrations.AddField(
            model_name="servicecontract",
            name="currency",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="service_contracts",
                to="core.currency",
                verbose_name="العملة",
            ),
        ),
    ]
