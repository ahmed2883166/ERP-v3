from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("retail", "0018_salesinvoice_retail_sale_company_8640f1_idx_and_more"),
        ("warehouses", "0003_warehouse_roles"),
    ]

    operations = [
        migrations.AddField(
            model_name="deliverynote",
            name="warehouse",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="delivery_notes",
                to="warehouses.warehouse",
                verbose_name="مستودع الصرف",
            ),
        ),
    ]
