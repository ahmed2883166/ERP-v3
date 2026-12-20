"""هجرة بيانات: تعبئة خصم تعديل السعر اليدوي للفواتير القديمة من سجل التدقيق.

سجل إنشاء فاتورة نقطة البيع يحمل `details.price_overrides` وفيها لكل صنف
`catalog_price` و`unit_price` (LM-001). الكمية من بنود الفاتورة نفسها،
فالفرق = (سعر الكتالوج − سعر البيع) × كمية بند الصنف.

حدود مقصودة:
- فاتورة أقدم من سجل التدقيق (أو بلا تعديل سعر) تبقى صفرًا.
- المرتجع الكامل لا يغيّر الرقم: اللقطة تاريخية لما بيع فعلًا.
"""

from decimal import Decimal

from django.db import migrations

CENT = Decimal("0.01")


def forwards(apps, schema_editor):
    SalesInvoice = apps.get_model("retail", "SalesInvoice")
    SalesInvoiceLine = apps.get_model("retail", "SalesInvoiceLine")
    AuditLog = apps.get_model("audit", "AuditLog")

    quantities = {}
    for row in SalesInvoiceLine.objects.values("invoice_id", "product_id", "quantity").iterator():
        if row["product_id"] is None:
            continue
        key = (row["invoice_id"], row["product_id"])
        quantities[key] = quantities.get(key, Decimal("0")) + (row["quantity"] or Decimal("0"))

    updates = []
    logs = AuditLog.objects.filter(resource_type="sales_invoice", action="create").only("object_id", "details")
    for log in logs.iterator():
        if not isinstance(log.details, dict):
            continue
        overrides = log.details.get("price_overrides") or []
        if not overrides:
            continue
        total = Decimal("0")
        for row in overrides:
            if not isinstance(row, dict):
                continue
            try:
                catalog = Decimal(str(row.get("catalog_price")))
                price = Decimal(str(row.get("unit_price")))
                product = int(row.get("product"))
            except (TypeError, ValueError, ArithmeticError):
                continue
            quantity = quantities.get((log.object_id, product))
            if not quantity:
                continue
            difference = catalog - price
            if difference > 0:
                total += difference * quantity
        if total > 0:
            updates.append((log.object_id, total.quantize(CENT)))
    for invoice_id, amount in updates:
        SalesInvoice.objects.filter(pk=invoice_id, manual_price_discount=0).update(manual_price_discount=amount)


def backwards(apps, schema_editor):
    """بلا رجوع: تصفير الأرقام المبنية من التدقيق يعيد فواتير بخصم مخفي."""


class Migration(migrations.Migration):
    dependencies = [
        ("retail", "0063_salesinvoice_manual_price_discount"),
        ("audit", "0001_initial"),
    ]

    operations = [migrations.RunPython(forwards, backwards)]
