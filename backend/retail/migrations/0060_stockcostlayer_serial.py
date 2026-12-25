"""ربط طبقة التكلفة بالسيريال — تكلفة محددة بعينها للمنتج المتتبع بالسيريال.

قبل هذا العمود كانت طبقات الاستلام تُوسم بالتشغيلة وحدها، فالصرف يستهلك
أقدم طبقة في الصنف: بيع سيارة بـ٧٠٠ ألف يستهلك طبقة سيارة أخرى بـ٥٠٠ ألف،
فتقل تكلفة البضاعة المباعة ويعلو المخزون الختامي بالفارق. العمود يسمح
بتكلفة محددة بعينها: طبقة كل سيريال تُصرف عند بيع سيريالها وحده.
"""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("retail", "0059_salesreturn_refund_ar_amount"),
    ]

    operations = [
        migrations.AddField(
            model_name="stockcostlayer",
            name="serial",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="cost_layers",
                to="retail.productserial",
                verbose_name="السيريال",
            ),
        ),
        migrations.AddIndex(
            model_name="stockcostlayer",
            index=models.Index(fields=["serial"], name="stock_layer_serial_idx"),
        ),
    ]
