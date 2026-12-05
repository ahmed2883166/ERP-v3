# ترحيل بيانات المخازن: إنشاء المخزن الافتراضي (MAIN) لكل فرع قائم،
# ونقل صفوف المخزون القديمة بلا مخزن (Stock/طبقات/حركات) إليه —
# فكل البيانات القديمة تستمر في المخزن الافتراضي لفرعها بلا تغيير
# في الإجماليات.
from django.db import migrations


def backfill_default_warehouses(apps, schema_editor):
    Branch = apps.get_model("core", "Branch")
    Warehouse = apps.get_model("warehouses", "Warehouse")
    Stock = apps.get_model("retail", "Stock")
    StockCostLayer = apps.get_model("retail", "StockCostLayer")
    StockMovement = apps.get_model("retail", "StockMovement")
    for branch in Branch.objects.all():
        warehouse, _ = Warehouse.objects.get_or_create(
            company_id=branch.company_id,
            branch=branch,
            code="MAIN",
            defaults={"name": "المخزن الرئيسي", "is_default": True, "is_active": True},
        )
        if not warehouse.is_default:
            Warehouse.objects.filter(
                branch=branch,
                is_default=True,
            ).exclude(pk=warehouse.pk).update(is_default=False)
            warehouse.is_default = True
            warehouse.save(update_fields=["is_default"])
        Stock.objects.filter(
            branch=branch,
            warehouse__isnull=True,
        ).update(warehouse=warehouse)
        StockCostLayer.objects.filter(
            branch=branch,
            warehouse__isnull=True,
        ).update(warehouse=warehouse)
        StockMovement.objects.filter(
            branch=branch,
            warehouse__isnull=True,
        ).update(warehouse=warehouse)


class Migration(migrations.Migration):
    dependencies = [
        ("retail", "0008_alter_stock_unique_together_stock_warehouse_and_more"),
        ("warehouses", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(backfill_default_warehouses, migrations.RunPython.noop),
    ]
