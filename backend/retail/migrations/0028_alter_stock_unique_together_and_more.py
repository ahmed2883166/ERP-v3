# قيد فريد جزئي على Stock بحسب وجود المخزن.
#
# كان unique_together (branch, warehouse, product)، وPostgres يعتبر كل
# NULL مختلفًا — فصفان لنفس (فرع، منتج) بلا مخزن كانا يمرّان، ويولّدهما
# سباق get_or_create في costing._get_stock ثم يرمي أي .get() بعدهما
# MultipleObjectsReturned.
#
# قبل إضافة القيدين: الصفوف المكررة القائمة تُدمج في أقدم صف (مجموع
# الكميات، ومتوسط تكلفة مرجح بالكمية) مع حدث تدقيق لكل دمج — لا حذف
# صامت. الترتيب مهم: التنظيف ثم القيد، وإلا فشلت الهجرة على قاعدة
# فيها تكرار.
from decimal import Decimal

from django.db import migrations, models
from django.db.models import Count


def _merge_duplicate_stock(apps, schema_editor):
    Stock = apps.get_model("retail", "Stock")
    AuditLog = apps.get_model("audit", "AuditLog")
    groups = list(
        Stock.objects.values("branch_id", "warehouse_id", "product_id").annotate(rows=Count("id")).filter(rows__gt=1)
    )
    for group in groups:
        rows = list(
            Stock.objects.filter(
                branch_id=group["branch_id"],
                warehouse_id=group["warehouse_id"],
                product_id=group["product_id"],
            ).order_by("id")
        )
        keep, duplicates = rows[0], rows[1:]
        total = sum((row.quantity for row in rows), Decimal("0"))
        average = keep.average_cost
        if total > 0:
            average = (sum((row.quantity * row.average_cost for row in rows), Decimal("0")) / total).quantize(
                Decimal("0.0001")
            )
        keep.quantity = total
        keep.average_cost = average
        keep.average_cost_initialized = any(row.average_cost_initialized for row in rows)
        keep.save(update_fields=["quantity", "average_cost", "average_cost_initialized"])
        AuditLog.objects.create(
            company_id=keep.company_id,
            action="update",
            resource_type="stock",
            object_id=keep.pk,
            branch_id=keep.branch_id,
            label=f"دمج صفوف مخزون مكررة — صف {keep.pk}"[:120],
            details={
                "action": "merge_duplicates",
                "merged_ids": [row.pk for row in duplicates],
                "warehouse": group["warehouse_id"],
                "quantity": str(total),
                "average_cost": str(average),
            },
        )
        Stock.objects.filter(pk__in=[row.pk for row in duplicates]).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("audit", "0010_auditlog_branch"),
        ("core", "0020_mfachallenge_mfarecoverycode_mfadevice"),
        ("retail", "0027_customerreceipt_reversal_entry_and_more"),
        ("warehouses", "0004_warehousetransferline_ck_wh_transfer_line_quantity_positive"),
    ]

    operations = [
        migrations.AlterUniqueTogether(
            name="stock",
            unique_together=set(),
        ),
        migrations.RunPython(_merge_duplicate_stock, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name="stock",
            constraint=models.UniqueConstraint(
                condition=models.Q(("warehouse__isnull", False)),
                fields=("branch", "warehouse", "product"),
                name="uniq_stock_branch_warehouse_product",
            ),
        ),
        migrations.AddConstraint(
            model_name="stock",
            constraint=models.UniqueConstraint(
                condition=models.Q(("warehouse__isnull", True)),
                fields=("branch", "product"),
                name="uniq_stock_branch_product_no_warehouse",
            ),
        ),
    ]
