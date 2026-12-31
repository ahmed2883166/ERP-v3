# رقم فاتورة المورّد على فاتورة الشراء — عمود «رقم الفاتورة» في شيت
# مشتريات إقرار القيمة المضافة. رقم البرنامج (PI-…) رقمنا الداخلي،
# والبوابة تطابق برقم المورّد.

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("purchasing", "0034_supplierexchange_supplierexchangeline_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="purchaseinvoice",
            name="supplier_invoice_number",
            field=models.CharField(blank=True, max_length=64, verbose_name="رقم فاتورة المورّد"),
        ),
    ]
