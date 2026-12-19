"""MH-008 — عقد الخدمة على الدفعة المقدمة.

مقدمة عقد خدمة كانت تُستهلك تلقائيًا FIFO على أي فاتورة آجلة للعميل في
نفس الفرع، فتُسدد بها فاتورة عقد آخر ويبقى عقدها بلا سداد. الحقل يربط
المقدمة بعقدها، والاستهلاك التلقائي يقف داخل العقد وحده.
"""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("retail", "0053_stock_movement_damage_kind"),
        ("services", "0003_serviceorder_bill_outside_subscription"),
    ]

    operations = [
        migrations.AddField(
            model_name="customeradvance",
            name="contract",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="customer_advances",
                to="services.servicecontract",
                verbose_name="عقد الخدمة",
            ),
        ),
    ]
