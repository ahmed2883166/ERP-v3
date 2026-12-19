from decimal import Decimal

from django.db import migrations, models


def backfill_book_value(apps, schema_editor):
    """تعبئة القيمة الدفترية لكل صف قائم = الكمية × المتوسط المقرَّب.

    الصفوف التي لا يطابق فيها هذا الناتج مجموع حركاتها تبقى كما هي: لا
    تُصحَّح تلقائيًا، ويُظهرها تقرير المطابقة للمراجعة.
    """
    Stock = apps.get_model("retail", "Stock")
    for stock in Stock.objects.all().iterator():
        value = (stock.quantity * stock.average_cost).quantize(Decimal("0.01"))
        Stock.objects.filter(pk=stock.pk).update(book_value=value)


class Migration(migrations.Migration):
    dependencies = [
        ("retail", "0056_stockadjustment_reason_kind_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="stock",
            name="book_value",
            field=models.DecimalField(
                decimal_places=2, default=Decimal("0"), max_digits=16, verbose_name="القيمة الدفترية"
            ),
        ),
        migrations.RunPython(backfill_book_value, migrations.RunPython.noop),
    ]
