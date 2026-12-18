"""هجرة: خصم تعديل السعر اليدوي على فاتورة البيع (LM-001)."""

from decimal import Decimal

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("retail", "0058_backfill_pos_drawer_branch"),
    ]

    operations = [
        migrations.AddField(
            model_name="salesinvoice",
            name="manual_price_discount",
            field=models.DecimalField(
                decimal_places=2, default=Decimal("0"), max_digits=14, verbose_name="خصم تعديل السعر اليدوي"
            ),
        ),
    ]
