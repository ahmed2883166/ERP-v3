from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("purchasing", "0011_paymentallocation_carrying_settled"),
    ]

    operations = [
        migrations.AddField(
            model_name="purchaseinvoiceline",
            name="nonrec_tax_applied_to_stock",
            field=models.DecimalField(
                blank=True,
                decimal_places=2,
                max_digits=14,
                null=True,
                verbose_name="ضريبة غير قابلة مطبقة على المخزون",
            ),
        ),
        migrations.AddField(
            model_name="purchaseinvoiceline",
            name="nonrec_tax_applied_quantity",
            field=models.DecimalField(
                blank=True,
                decimal_places=3,
                max_digits=14,
                null=True,
                verbose_name="كمية توزيع الضريبة غير القابلة",
            ),
        ),
    ]
