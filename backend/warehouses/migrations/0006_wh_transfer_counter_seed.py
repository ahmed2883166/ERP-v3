"""بذر عدّاد تحويلات المخازن من الأرقام القائمة.

قبل هذا التغيير كان رقم التحويل يُبنى من معرّف الصف (WT-00012)، والآن
يُمنح من عدّاد الشركة لحظة الترحيل. بلا بذر يبدأ العدّاد من صفر فيصطدم
أول تحويل مرحّل برقم قديم قائم (WT-00001 موجودة بالفعل). لذلك يُبذر
العدّاد لكل شركة بأعلى لاحقة رقمية موجودة في تحويلاتها، ويستمر الترقيم
بعدها بلا إعادة ترقيم لأي مستند قديم.
"""

from django.db import migrations


def seed_transfer_counter(apps, schema_editor):
    Company = apps.get_model("core", "Company")
    Sequence = apps.get_model("core", "Sequence")
    WarehouseTransfer = apps.get_model("warehouses", "WarehouseTransfer")
    doc_type = "warehouse_transfer_counter"
    for company_id in Company.objects.values_list("pk", flat=True).iterator():
        if Sequence.objects.filter(company_id=company_id, doc_type=doc_type).exists():
            continue
        highest = 0
        numbers = WarehouseTransfer.objects.filter(company_id=company_id).values_list("number", flat=True)
        for number in numbers.iterator():
            suffix = (number or "").rsplit("-", 1)[-1]
            if suffix.isdigit():
                highest = max(highest, int(suffix))
        Sequence.objects.create(company_id=company_id, doc_type=doc_type, value=highest)


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0022_company_logo"),
        ("warehouses", "0005_wh_transfer_number_at_posting"),
    ]

    operations = [
        migrations.RunPython(seed_transfer_counter, migrations.RunPython.noop),
    ]
