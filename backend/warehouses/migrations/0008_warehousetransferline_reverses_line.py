from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("warehouses", "0007_warehousetransferline_source_layer_dates"),
    ]

    operations = [
        migrations.AddField(
            model_name="warehousetransferline",
            name="reverses_line",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="reversal_lines",
                to="warehouses.warehousetransferline",
                verbose_name="بند التحويل المعكوس",
            ),
        ),
    ]
