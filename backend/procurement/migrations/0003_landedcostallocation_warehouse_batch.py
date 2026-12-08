from decimal import Decimal

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("procurement", "0002_roles"),
        ("warehouses", "0003_warehouse_roles"),
    ]

    operations = [
        migrations.AddField(
            model_name="landedcostallocation",
            name="warehouse",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="landed_cost_allocations",
                to="warehouses.warehouse",
                verbose_name="مخزن الاستلام",
            ),
        ),
        migrations.AddField(
            model_name="landedcostallocation",
            name="batch_number",
            field=models.CharField(blank=True, max_length=64, verbose_name="رقم التشغيلة"),
        ),
        migrations.AddField(
            model_name="landedcostallocation",
            name="batch_unit_delta",
            field=models.DecimalField(
                decimal_places=4,
                default=Decimal("0"),
                max_digits=14,
                verbose_name="رفع تكلفة وحدة التشغيلة",
            ),
        ),
    ]
