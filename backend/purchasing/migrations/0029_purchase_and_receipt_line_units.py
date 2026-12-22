"""وحدة القياس ومعاملها على بنود أمر الشراء وإذن الاستلام.

قبل هذه الهجرة كانت الوحدات على فاتورة الشراء ومرتجع المورّد فقط؛ فأمر
الشراء يُدخل بالكرتونة بينما الاستلام والفاتورة بلا وحدة. الآن:

- `unit` و`unit_factor` على بند أمر الشراء وبند إذن الاستلام.
- الصفوف القائمة تُملأ بالوحدة الأساسية للصنف ومعامل ١ — أي **صفر تغيير**
  في أرقامها: الكمية كانت أصلًا بالوحدة الأساسية لأن الوحدة لم تكن موجودة.
"""

from decimal import Decimal

import django.db.models.deletion
from django.db import migrations, models


def fill_base_unit(apps, schema_editor):
    """الصفوف القائمة: الوحدة الأساسية للصنف ومعامل ١ (لا تغيير في الأرقام)."""
    for model_name in ("PurchaseOrderLine", "GoodsReceiptLine"):
        model = apps.get_model("purchasing", model_name)
        rows = model.objects.filter(unit__isnull=True).select_related("product")
        for row in rows.iterator(chunk_size=500):
            base_unit_id = getattr(row.product, "base_unit_id", None)
            if base_unit_id:
                row.unit_id = base_unit_id
                row.unit_factor = Decimal("1")
                row.save(update_fields=["unit", "unit_factor"])


def noop(apps, schema_editor):
    """الرجوع يترك العمودين يُحذفان — لا شيء يُعاد."""


class Migration(migrations.Migration):
    dependencies = [
        ("purchasing", "0028_alter_purchaseinvoice_wht_rate_and_more"),
        ("retail", "0069_units_of_measure"),
    ]

    operations = [
        migrations.AddField(
            model_name="purchaseorderline",
            name="unit",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to="retail.unitofmeasure",
                verbose_name="الوحدة",
            ),
        ),
        migrations.AddField(
            model_name="purchaseorderline",
            name="unit_factor",
            field=models.DecimalField(
                blank=True,
                decimal_places=6,
                default=None,
                max_digits=18,
                null=True,
                verbose_name="معامل الوحدة إلى الوحدة الأساسية",
            ),
        ),
        migrations.AddField(
            model_name="goodsreceiptline",
            name="unit",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to="retail.unitofmeasure",
                verbose_name="الوحدة",
            ),
        ),
        migrations.AddField(
            model_name="goodsreceiptline",
            name="unit_factor",
            field=models.DecimalField(
                blank=True,
                decimal_places=6,
                default=None,
                max_digits=18,
                null=True,
                verbose_name="معامل الوحدة إلى الوحدة الأساسية",
            ),
        ),
        migrations.AddField(
            model_name="goodsreceiptline",
            name="base_cost",
            field=models.DecimalField(
                blank=True,
                decimal_places=6,
                default=None,
                max_digits=18,
                null=True,
                verbose_name="تكلفة الوحدة الأساسية عند الاستلام",
            ),
        ),
        migrations.RunPython(fill_base_unit, noop),
    ]
