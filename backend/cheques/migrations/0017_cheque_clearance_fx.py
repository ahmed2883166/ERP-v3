import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("cheques", "0016_cheque_amount_fc_cheque_currency_and_more"),
        ("treasury", "0016_treasury_daily_closing"),
    ]

    operations = [
        migrations.AddField(
            model_name="cheque",
            name="clearance_rate",
            field=models.DecimalField(
                blank=True,
                decimal_places=6,
                max_digits=18,
                null=True,
                verbose_name="سعر صرف التحصيل",
            ),
        ),
        migrations.AddField(
            model_name="cheque",
            name="clearance_fx_transaction",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="cheque_clearance_fx",
                to="treasury.treasurytransaction",
                verbose_name="حركة فرق صرف التحصيل",
            ),
        ),
    ]
