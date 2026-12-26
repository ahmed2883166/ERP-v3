"""ترحيل تاريخ الحركة لحركات التحويل القديمة (بند ٢ — ٢٦ ديسمبر ٢٠٢٦).

حركات TRANSFER_IN/OUT كانت تُنشأ بلا `movement_date` فتُقرأ بتاريخ إنشائها
(يوم التنفيذ) لا بتاريخ مستند التحويل — فتحويل ٢٠٢٠ يظهر في تقرير ٢٠٢٦،
وتقرير ٣١/١٢/٢٠٢٠ يُظهر مخزن الوجهة صفرًا. الإصلاح يمرّر تاريخ المستند
للحركات الجديدة؛ هذه الهجرة ترحّل القديمة من تاريخ مستندها نفسه:
`source_id` يحمل رقم المستند (تحويل مخزون / استلام تحويل / تحويل مخازن).
"""

from django.db import migrations


def forwards(apps, schema_editor):
    StockMovement = apps.get_model("retail", "StockMovement")
    StockTransfer = apps.get_model("retail", "StockTransfer")
    StockTransferReceipt = apps.get_model("retail", "StockTransferReceipt")
    WarehouseTransfer = apps.get_model("warehouses", "WarehouseTransfer")

    # تحويل مخزون مباشر.
    dates = dict(StockTransfer.objects.exclude(number="").values_list("number", "transfer_date"))
    for number, transfer_date in dates.items():
        StockMovement.objects.filter(source_type="stock_transfer", source_id=number, movement_date__isnull=True).update(
            movement_date=transfer_date
        )

    # استلام تحويل شحن/استلام (تاريخ إيصال الاستلام لا تاريخ التحويل).
    receipt_dates = dict(StockTransferReceipt.objects.exclude(number="").values_list("number", "receipt_date"))
    for number, receipt_date in receipt_dates.items():
        StockMovement.objects.filter(
            source_type="stock_transfer_receipt", source_id=number, movement_date__isnull=True
        ).update(movement_date=receipt_date)

    # تحويل بين مخازن (موديول المخازن).
    warehouse_dates = dict(WarehouseTransfer.objects.exclude(number="").values_list("number", "transfer_date"))
    for number, transfer_date in warehouse_dates.items():
        StockMovement.objects.filter(
            source_type="warehouse_transfer", source_id=number, movement_date__isnull=True
        ).update(movement_date=transfer_date)


def backwards(apps, schema_editor):
    """لا رجوع: إعادة الطوابع إلى NULL تُعيد الخطأ نفسه ولا تُفقد بيانات حقيقية."""
    return


class Migration(migrations.Migration):
    dependencies = [
        ("retail", "0082_customerreceipt_currency"),
        ("warehouses", "0009_warehouse_code_per_branch"),
    ]

    operations = [migrations.RunPython(forwards, backwards)]
