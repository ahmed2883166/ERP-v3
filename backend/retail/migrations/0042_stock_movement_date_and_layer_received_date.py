"""تاريخ الحركة وتاريخ استلام الطبقة — من تاريخ المستند لا تاريخ الإنشاء.

يُضاف حقلان فارغان ثم يُعبَّأ القديم بتاريخ الإنشاء المحلي: نفس الرقم
الذي كان الدفتر يعرضه قبل الإصلاح، فلا يتغير رقم حركة واحدة قائمة.
"""

from django.db import migrations, models
from django.utils import timezone


def _local_date(value):
    if value is None:
        return None
    if timezone.is_aware(value):
        return timezone.localtime(value).date()
    return value.date()


def backfill(apps, schema_editor):
    StockMovement = apps.get_model("retail", "StockMovement")
    StockCostLayer = apps.get_model("retail", "StockCostLayer")
    batch = []
    for movement in StockMovement.objects.filter(movement_date__isnull=True).only("id", "created_at").iterator():
        movement.movement_date = _local_date(movement.created_at)
        batch.append(movement)
        if len(batch) >= 2000:
            StockMovement.objects.bulk_update(batch, ["movement_date"])
            batch = []
    if batch:
        StockMovement.objects.bulk_update(batch, ["movement_date"])
    batch = []
    for layer in StockCostLayer.objects.filter(received_date__isnull=True).only("id", "created_at").iterator():
        layer.received_date = _local_date(layer.created_at)
        batch.append(layer)
        if len(batch) >= 2000:
            StockCostLayer.objects.bulk_update(batch, ["received_date"])
            batch = []
    if batch:
        StockCostLayer.objects.bulk_update(batch, ["received_date"])


def unbackfill(apps, schema_editor):
    apps.get_model("retail", "StockMovement").objects.update(movement_date=None)
    apps.get_model("retail", "StockCostLayer").objects.update(received_date=None)


class Migration(migrations.Migration):
    dependencies = [("retail", "0041_customeradvanceallocation_settled_fx")]
    operations = [
        migrations.AddField(
            model_name="stockmovement",
            name="movement_date",
            field=models.DateField(blank=True, db_index=True, null=True, verbose_name="تاريخ الحركة"),
        ),
        migrations.AddField(
            model_name="stockcostlayer",
            name="received_date",
            field=models.DateField(blank=True, db_index=True, null=True, verbose_name="تاريخ الاستلام"),
        ),
        migrations.RunPython(backfill, unbackfill),
    ]
