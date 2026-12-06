from decimal import Decimal

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("retail", "0015_deliverynoteline_layer_breakdown_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="productbatch",
            name="unit_cost",
            field=models.DecimalField(
                decimal_places=4,
                default=Decimal("0"),
                max_digits=14,
                verbose_name="تكلفة الوحدة",
            ),
        ),
    ]
