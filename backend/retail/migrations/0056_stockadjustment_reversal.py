from django.db import migrations, models
import django.db.models.deletion


def fill_line_warehouse(apps, schema_editor):
    """تعبئة مخزن بند التسوية من حركات المستند نفسه (بندات تاريخية).

    المستند القديم وُسم حركته بمصدره (المعرّف أو الرقم)؛ نأخذ مخزن أول
    حركة لذلك الصنف. بند بلا حركة يبقى NULL ويُعامل بالسلوك القديم.
    """
    StockAdjustment = apps.get_model("retail", "StockAdjustment")
    StockMovement = apps.get_model("retail", "StockMovement")
    for adjustment in StockAdjustment.objects.all().iterator():
        keys = [str(adjustment.pk)]
        if adjustment.number:
            keys.append(adjustment.number)
        for line in adjustment.lines.all():
            if line.warehouse_id is not None:
                continue
            movement = (
                StockMovement.objects.filter(
                    company_id=adjustment.company_id,
                    branch_id=adjustment.branch_id,
                    product_id=line.product_id,
                    source_type="stock_adjustment",
                    source_id__in=keys,
                )
                .order_by("id")
                .first()
            )
            if movement is not None and movement.warehouse_id is not None:
                line.warehouse_id = movement.warehouse_id
                line.save(update_fields=["warehouse"])


class Migration(migrations.Migration):
    dependencies = [
        ("retail", "0055_salespayment_retail_sale_treasur_69d0dd_idx"),
    ]

    operations = [
        migrations.AddField(
            model_name="stockadjustment",
            name="reversal_of",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="reversals",
                to="retail.stockadjustment",
                verbose_name="عكس التسوية",
            ),
        ),
        migrations.AddField(
            model_name="stockadjustment",
            name="reversal_reason",
            field=models.CharField(blank=True, default="", max_length=255, verbose_name="سبب العكس"),
        ),
        migrations.AddField(
            model_name="stockadjustmentline",
            name="warehouse",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="adjustment_lines",
                to="warehouses.warehouse",
                verbose_name="مخزن التطبيق",
            ),
        ),
        migrations.AddField(
            model_name="stockadjustmentline",
            name="consumed_breakdown",
            field=models.JSONField(blank=True, default=list, verbose_name="تفصيل شرائح العجز"),
        ),
        migrations.RunPython(fill_line_warehouse, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name="stockadjustment",
            constraint=models.UniqueConstraint(
                condition=models.Q(("reversal_of__isnull", False)),
                fields=("reversal_of",),
                name="uq_retail_stockadjustment_reversal_once",
            ),
        ),
        migrations.AlterField(
            model_name="stockadjustment",
            name="status",
            field=models.CharField(
                choices=[("DRAFT", "مسودة"), ("POSTED", "مرحّل"), ("REVERSED", "معكوس")],
                default="DRAFT",
                max_length=10,
                verbose_name="الحالة",
            ),
        ),
    ]
