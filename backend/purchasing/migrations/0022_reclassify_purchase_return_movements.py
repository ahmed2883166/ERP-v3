"""إعادة تصنيف حركات المرتجع المستقل: كانت SALE فتصير PURCHASE_RETURN.

المرتجع المستقل (بلا طبقة بند فاتورة) كان يُصرف عبر `consume_stock` بلا
`kind`، فيأخذ الافتراضي `SALE`. النتيجة: حركة خروج بضاعة لمرتجع مشتريات
تظهر في دفتر حركة المخزون «بيعًا»، وتغيب عن فلتر «مرتجع مشتريات» وعن
أي قراءة مصنَّفة لاحقًا.

الهجرة تعيد تصنيف الحركات القديمة التي يربطها `source_type="purchase_return"`
و`source_id` ببند مرتجع مشتريات **فعلي** (نفس المنتج). أي حركة مصدرها غير
معروف أو لا يطابق بندًا قائمًا لا تُلمس. آمنة للتشغيل المكرر: بعد أول
تشغيل لم يبق صف `SALE` بهذا المصدر.
"""

from django.db import migrations

BATCH = 500


def _candidate_movements(StockMovement, kind):
    return StockMovement.objects.filter(kind=kind, source_type="purchase_return").only("pk", "source_id", "product_id")


def _line_products(PurchaseReturnLine):
    return {pk: product_id for pk, product_id in PurchaseReturnLine.objects.values_list("pk", "product_id")}


def reclassify_purchase_return_movements(apps, schema_editor):
    """SALE ← PURCHASE_RETURN للحركات المرتبطة ببند مرتجع مشتريات فعلي."""
    PurchaseReturnLine = apps.get_model("purchasing", "PurchaseReturnLine")
    StockMovement = apps.get_model("retail", "StockMovement")
    owners = _line_products(PurchaseReturnLine)
    if not owners:
        return
    to_fix = []
    for movement in _candidate_movements(StockMovement, "SALE").iterator():
        try:
            line_pk = int(movement.source_id)
        except (TypeError, ValueError):
            continue
        if owners.get(line_pk) == movement.product_id:
            to_fix.append(movement.pk)
    for start in range(0, len(to_fix), BATCH):
        StockMovement.objects.filter(pk__in=to_fix[start : start + BATCH], kind="SALE").update(kind="PURCHASE_RETURN")


def unreclassify_purchase_return_movements(apps, schema_editor):
    """عكس الهجرة: PURCHASE_RETURN ← SALE لنفس الحركات المرتبطة ببند مرتجع."""
    PurchaseReturnLine = apps.get_model("purchasing", "PurchaseReturnLine")
    StockMovement = apps.get_model("retail", "StockMovement")
    owners = _line_products(PurchaseReturnLine)
    if not owners:
        return
    to_fix = []
    for movement in _candidate_movements(StockMovement, "PURCHASE_RETURN").iterator():
        try:
            line_pk = int(movement.source_id)
        except (TypeError, ValueError):
            continue
        if owners.get(line_pk) == movement.product_id:
            to_fix.append(movement.pk)
    for start in range(0, len(to_fix), BATCH):
        StockMovement.objects.filter(pk__in=to_fix[start : start + BATCH], kind="PURCHASE_RETURN").update(kind="SALE")


class Migration(migrations.Migration):
    dependencies = [
        ("purchasing", "0021_supplieradvance_ledger_account"),
        ("retail", "0054_customeradvance_contract"),
    ]

    operations = [
        migrations.RunPython(reclassify_purchase_return_movements, unreclassify_purchase_return_movements),
    ]
