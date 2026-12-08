from decimal import Decimal

from django.db import migrations, models
from django.db.models import Count


def merge_duplicates(apps, schema_editor):
    Line = apps.get_model("retail", "SalesInvoiceLine")
    ReturnLine = apps.get_model("retail", "SalesReturnLine")
    LineSerial = apps.get_model("retail", "InvoiceLineSerial")
    groups = Line.objects.values("invoice_id", "product_id", "batch_id").annotate(n=Count("id")).filter(n__gt=1)
    for group in groups:
        lines = list(
            Line.objects.filter(
                invoice_id=group["invoice_id"],
                product_id=group["product_id"],
                batch_id=group["batch_id"],
            ).order_by("id")
        )
        keep, extras = lines[0], lines[1:]
        quantity = sum((line.quantity for line in lines), Decimal("0"))
        discount = sum((line.discount_amount for line in lines), Decimal("0"))
        total = sum((line.line_total for line in lines), Decimal("0"))
        keep.quantity = quantity
        keep.discount_amount = discount
        if quantity:
            keep.unit_price = ((total + discount) / quantity).quantize(Decimal("0.01"))
        keep.line_total = total
        keep.cogs_amount = sum((line.cogs_amount for line in lines), Decimal("0"))
        keep.delivered_quantity = sum((line.delivered_quantity for line in lines), Decimal("0"))
        keep.delivered_cogs = sum((line.delivered_cogs for line in lines), Decimal("0"))
        if quantity:
            keep.unit_cost = (keep.cogs_amount / quantity).quantize(Decimal("0.0001"))
        breakdown = []
        for line in lines:
            breakdown.extend(line.layer_breakdown or [])
        keep.layer_breakdown = breakdown
        keep.save()
        for extra in extras:
            ReturnLine.objects.filter(invoice_line=extra).update(invoice_line=keep)
            LineSerial.objects.filter(invoice_line=extra).update(invoice_line=keep)
            extra.delete()


class Migration(migrations.Migration):
    dependencies = [("retail", "0020_salespayment_payment_date")]
    operations = [
        migrations.RunPython(merge_duplicates, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name="salesinvoiceline",
            constraint=models.UniqueConstraint(
                condition=models.Q(batch__isnull=True),
                fields=("invoice", "product"),
                name="uniq_invoice_product",
            ),
        ),
        migrations.AddConstraint(
            model_name="salesinvoiceline",
            constraint=models.UniqueConstraint(
                condition=models.Q(batch__isnull=False),
                fields=("invoice", "product", "batch"),
                name="uniq_invoice_product_batch",
            ),
        ),
    ]
