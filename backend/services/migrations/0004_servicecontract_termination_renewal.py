"""MH-009 — تجديد بسعر جديد وإنهاء منتصف فترة بتسوية.

`renewed_from` يحفظ سلسلة التجديد (عقد جديد بسعر جديد بدل تعديل سعر
عقد قائم)، و`TERMINATED` + `termination_date` يحفظان إنهاءً منتصف
الفترة بتسوية إشعار دائن على الأيام غير المستخدمة.
"""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("services", "0003_serviceorder_bill_outside_subscription"),
    ]

    operations = [
        migrations.AddField(
            model_name="servicecontract",
            name="renewed_from",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="renewals",
                to="services.servicecontract",
                verbose_name="مجدد عن عقد",
            ),
        ),
        migrations.AddField(
            model_name="servicecontract",
            name="termination_date",
            field=models.DateField(blank=True, null=True, verbose_name="تاريخ الإنهاء"),
        ),
        migrations.AlterField(
            model_name="servicecontract",
            name="status",
            field=models.CharField(
                choices=[
                    ("DRAFT", "مسودة"),
                    ("ACTIVE", "نشط"),
                    ("COMPLETED", "مكتمل"),
                    ("CANCELLED", "ملغي"),
                    ("TERMINATED", "منتهٍ بتسوية"),
                ],
                default="DRAFT",
                max_length=12,
                verbose_name="الحالة",
            ),
        ),
    ]
