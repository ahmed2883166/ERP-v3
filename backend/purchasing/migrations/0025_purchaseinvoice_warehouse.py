"""مخزن الاستلام على فاتورة الشراء المباشرة (MH-007).

فاتورة الشراء المباشرة (بلا إذن استلام) كانت تستلم دائمًا في المخزن
الافتراضي للفرع: لا حقل على المستند ولا طريق من الـAPI أو الشاشة لاختيار
مخزن آخر، فشركة بمخزنين لا تستطيع تسجيل شراء في الثاني.
"""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("purchasing", "0024_supplieradvance_source_payment"),
        ("warehouses", "0008_warehousetransferline_reverses_line"),
    ]

    operations = [
        migrations.AddField(
            model_name="purchaseinvoice",
            name="warehouse",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="purchase_invoices",
                to="warehouses.warehouse",
                verbose_name="مخزن الاستلام",
            ),
        ),
    ]
