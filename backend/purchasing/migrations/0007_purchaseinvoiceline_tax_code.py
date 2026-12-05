# ربط بند فاتورة الشراء بالكود الضريبي (حزمة النواقص العشرة — بند 7).
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("purchasing", "0006_purchasereturnline_batch_and_more"),
        ("tax", "0002_tax_codes"),
    ]

    operations = [
        migrations.AddField(
            model_name="purchaseinvoiceline",
            name="tax_code",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="purchase_invoice_lines",
                to="tax.taxcode",
                verbose_name="الكود الضريبي",
            ),
        ),
    ]
