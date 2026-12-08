from decimal import ROUND_HALF_UP, Decimal

from django.db import migrations, models


def backfill_total_cost(apps, schema_editor):
    Line = apps.get_model("retail", "DeliveryNoteLine")
    for line in Line.objects.all().iterator():
        # البنود القائمة لم تحفظ الإجمالي الفعلي؛ أفضل متاح هو
        # الكمية × تكلفة الوحدة المحفوظة، مقربًا لقرش.
        line.total_cost = (line.quantity * line.unit_cost).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        line.save(update_fields=["total_cost"])


class Migration(migrations.Migration):
    dependencies = [("retail", "0021_salesinvoiceline_uniq_invoice_product")]

    operations = [
        migrations.AddField(
            model_name="deliverynoteline",
            name="total_cost",
            field=models.DecimalField(
                decimal_places=2,
                default=Decimal("0"),
                max_digits=14,
                verbose_name="إجمالي تكلفة التسليم الفعلية",
            ),
        ),
        migrations.RunPython(backfill_total_cost, migrations.RunPython.noop),
    ]
