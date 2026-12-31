"""تعبئة جدول صرف الطبقات من تفصيل الطبقات المحفوظ على بنود المستندات.

الجدول يُكتب تلقائيًا من الآن في ``retail.costing._log_movement``؛ هذا
الترحيل يجعل ما سبق مرئيًا بنفس الشكل: كل سطر صرف في
``SalesInvoiceLine.layer_breakdown`` أو ``DeliveryNoteLine.layer_breakdown``
يصبح سطرًا مفهرسًا (الطبقة، الكمية، تكلفة الوحدة، والمستند الذي سبّبه).

الشريحة بلا ``layer_id`` (مخزون قديم بلا طبقات، أو طريقة AVG/STD) لا سطر
لها: السؤال «أنهي طبقة اتصرفت» بلا جواب فيها، واختلاق طبقة لها أسوأ من
تركها خارج السجل.
"""

from django.db import migrations

BATCH = 1000


def backfill(apps, schema_editor):
    SalesInvoiceLine = apps.get_model("retail", "SalesInvoiceLine")
    DeliveryNoteLine = apps.get_model("retail", "DeliveryNoteLine")
    StockLayerConsumption = apps.get_model("retail", "StockLayerConsumption")

    pending = []

    def flush():
        if pending:
            StockLayerConsumption.objects.bulk_create(pending, batch_size=BATCH)
            pending.clear()

    invoice_lines = SalesInvoiceLine.objects.exclude(layer_breakdown=[]).select_related("invoice")
    for line in invoice_lines.iterator(chunk_size=BATCH):
        for chunk in line.layer_breakdown or []:
            layer_id = chunk.get("layer_id")
            if layer_id is None:
                continue
            pending.append(
                StockLayerConsumption(
                    company_id=line.invoice.company_id,
                    branch_id=line.invoice.branch_id,
                    movement=None,
                    layer_id=layer_id,
                    quantity=chunk.get("quantity") or 0,
                    unit_cost=chunk.get("unit_cost") or 0,
                    source_type="sales_invoice",
                    source_id=str(line.invoice.number),
                )
            )
            if len(pending) >= BATCH:
                flush()

    note_lines = DeliveryNoteLine.objects.exclude(layer_breakdown=[]).select_related("delivery_note")
    for line in note_lines.iterator(chunk_size=BATCH):
        for chunk in line.layer_breakdown or []:
            layer_id = chunk.get("layer_id")
            if layer_id is None:
                continue
            pending.append(
                StockLayerConsumption(
                    company_id=line.delivery_note.company_id,
                    branch_id=line.delivery_note.branch_id,
                    movement=None,
                    layer_id=layer_id,
                    quantity=chunk.get("quantity") or 0,
                    unit_cost=chunk.get("unit_cost") or 0,
                    source_type="delivery_note",
                    source_id=str(line.delivery_note.number),
                )
            )
            if len(pending) >= BATCH:
                flush()
    flush()


def unbackfill(apps, schema_editor):
    """يُفرّغ ما كتبه الترحيل فقط (سطور بلا حركة) — ما كتبه المحرك يبقى."""
    StockLayerConsumption = apps.get_model("retail", "StockLayerConsumption")
    StockLayerConsumption.objects.filter(movement__isnull=True).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("retail", "0092_stock_layer_consumption"),
    ]

    operations = [
        migrations.RunPython(backfill, unbackfill),
    ]
