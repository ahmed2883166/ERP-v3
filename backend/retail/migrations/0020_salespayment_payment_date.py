from django.db import migrations, models
import django.utils.timezone


def backfill(apps, schema_editor):
    SalesPayment = apps.get_model("retail", "SalesPayment")
    for pay in SalesPayment.objects.select_related("invoice").iterator():
        pay.payment_date = pay.invoice.invoice_date
        pay.save(update_fields=["payment_date"])


class Migration(migrations.Migration):
    dependencies = [("retail", "0019_deliverynote_warehouse")]
    operations = [
        migrations.AddField(
            model_name="salespayment",
            name="payment_date",
            field=models.DateField(default=django.utils.timezone.localdate, verbose_name="تاريخ الدفع"),
        ),
        migrations.RunPython(backfill, migrations.RunPython.noop),
    ]
