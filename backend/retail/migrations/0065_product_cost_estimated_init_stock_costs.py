"""علامة التكلفة المقدَّرة + تهيئة تكلفة المخزون من الحركات التاريخية.

الرصيد الذي لم تُهيَّأ تكلفته كان يُصرَف بسعر الشراء الحالي؛ الهجرة
تبني المتوسط والطبقات من حركات الاستلام المسجّلة لمرة واحدة.
"""

from django.db import migrations, models


def initialize(apps, schema_editor):
    from retail.cost_initialization import initialize_stock_costs

    initialize_stock_costs()


class Migration(migrations.Migration):
    dependencies = [
        ("retail", "0064_backfill_manual_price_discount"),
    ]

    operations = [
        migrations.AddField(
            model_name="product",
            name="cost_estimated",
            field=models.BooleanField(default=False, verbose_name="تكلفة مقدَّرة (سعر شراء بديل)"),
        ),
        migrations.RunPython(initialize, migrations.RunPython.noop),
    ]
