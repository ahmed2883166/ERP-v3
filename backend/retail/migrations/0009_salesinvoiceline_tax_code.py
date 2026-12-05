# ربط بند فاتورة البيع بالكود الضريبي (حزمة النواقص العشرة — بند 7).
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("retail", "0008_alter_stock_unique_together_stock_warehouse_and_more"),
        ("tax", "0002_tax_codes"),
    ]

    operations = [
        migrations.AddField(
            model_name="salesinvoiceline",
            name="tax_code",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="sales_invoice_lines",
                to="tax.taxcode",
                verbose_name="الكود الضريبي",
            ),
        ),
    ]
