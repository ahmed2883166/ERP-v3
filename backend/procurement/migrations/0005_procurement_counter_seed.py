"""نقل عدّادات مستندات المشتريات الداخلية إلى عدّاد الشركة الموحّد.

كانت طلبات الشراء الداخلية والتكاليف الإضافية والاستردادات واستلامات
الخدمة تُرقَّم من عدّاد الموديول (DocumentCounter). بعد توحيد الترقيم على
``core.services.next_number`` صار لكل نوع صف ``Sequence`` باسم
``<kind>_counter``.

هذا الميجريشن ينقل قيمة كل عدّاد قديم إلى صفه الجديد، ويأخذ الأعلى بينها
وبين أرقام المستندات القائمة فعلًا — فلا يتكرر رقم مستند قديم بعد التحويل
(المستندات القائمة تحتفظ بأرقامها بلا إعادة ترقيم).
"""

import re

from django.db import migrations

_PREFIXES = {
    "requisition": "PRQ",
    "landed_cost": "LC",
    "customer_refund": "CREF",
    "supplier_refund": "SREF",
    "service_acceptance": "SA",
}

_MODELS = {
    "requisition": "PurchaseRequisition",
    "landed_cost": "LandedCostDocument",
    "customer_refund": "CustomerRefund",
    "supplier_refund": "SupplierRefund",
    "service_acceptance": "PurchaseServiceAcceptance",
}


def _max_suffix(model, company_id, prefix):
    """أعلى رقم مستند قائم بهذه الصيغة (PREFIX-00012) لهذه الشركة."""
    pattern = re.compile(rf"^{re.escape(prefix)}-(\d+)$")
    highest = 0
    for number in model.objects.filter(company_id=company_id).values_list("number", flat=True):
        match = pattern.match((number or "").strip())
        if match:
            highest = max(highest, int(match.group(1)))
    return highest


def seed_sequences(apps, schema_editor):
    DocumentCounter = apps.get_model("procurement", "DocumentCounter")
    Sequence = apps.get_model("core", "Sequence")

    for counter in DocumentCounter.objects.all():
        model = apps.get_model("procurement", _MODELS[counter.kind])
        prefix = _PREFIXES[counter.kind]
        value = max(counter.value or 0, _max_suffix(model, counter.company_id, prefix))
        Sequence.objects.update_or_create(
            company_id=counter.company_id,
            doc_type=f"{counter.kind}_counter",
            defaults={"value": value},
        )


def unseed_sequences(apps, schema_editor):
    Sequence = apps.get_model("core", "Sequence")
    Sequence.objects.filter(doc_type__in=[f"{kind}_counter" for kind in _PREFIXES]).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("procurement", "0004_number_on_post"),
        ("core", "0022_company_logo"),
    ]

    operations = [
        migrations.RunPython(seed_sequences, unseed_sequences),
    ]
