# شكل الدفعة الرابعة: صورة الصنف + مرجع PO العميل والبائع وشروط فاتورة البيع.
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("retail", "0073_inventoryvaluationassessment_serial"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="product",
            name="image",
            field=models.FileField(blank=True, upload_to="product-images/", verbose_name="صورة الصنف"),
        ),
        migrations.AddField(
            model_name="salesinvoice",
            name="po_reference",
            field=models.CharField(blank=True, max_length=64, verbose_name="مرجع أمر شراء العميل"),
        ),
        migrations.AddField(
            model_name="salesinvoice",
            name="terms",
            field=models.TextField(blank=True, verbose_name="الشروط"),
        ),
        migrations.AddField(
            model_name="salesinvoice",
            name="salesman",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=models.SET_NULL,
                related_name="sales_invoices_as_salesman",
                to=settings.AUTH_USER_MODEL,
                verbose_name="البائع",
            ),
        ),
    ]
