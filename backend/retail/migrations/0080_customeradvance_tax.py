"""ضريبة المخرجات على الدفعة المقدمة: تُستحق يوم القبض لا يوم الفاتورة.

قانون ٦٧/٢٠١٦ م.١ (يعد بيعًا أداء الثمن كله أو بعضه) + م.٥ ⇒ قبض دفعة
مقدمة واقعة استحقاق. الحقلان افتراضهما صفر، فكل سجل سابق يبقى بسلوكه
القديم (بلا ضريبة على القبض) حتى يُصحَّح بقيد تسوية يدوي.
"""

from decimal import Decimal

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("retail", "0079_stocktransfer_reversal"),
    ]

    operations = [
        migrations.AddField(
            model_name="customeradvance",
            name="tax_rate",
            field=models.DecimalField("نسبة ضريبة المخرجات %", max_digits=5, decimal_places=2, default=Decimal("0")),
        ),
        migrations.AddField(
            model_name="customeradvance",
            name="tax_amount",
            field=models.DecimalField("ضريبة المخرجات المستحقة", max_digits=14, decimal_places=2, default=Decimal("0")),
        ),
    ]
