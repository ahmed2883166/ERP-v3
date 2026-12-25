from decimal import Decimal

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("services", "0007_serviceorder_completed_date")]

    operations = [
        migrations.AddField(
            model_name="servicecontract",
            name="wht_rate",
            field=models.DecimalField(
                decimal_places=2, default=Decimal("0"), max_digits=5, verbose_name="نسبة خصم المنبع %"
            ),
        ),
    ]
