"""٣١ ديسمبر — ردّ الجزء الأساسي لأصول سبق إنشاؤها بلا `base_cost`.

أصل أُنشئ بمسار غير المسلسل (ORM، استيراد، سكربت) بتكلفة وبلا جزء أساسي
ولا مكونات كان يبقى `base_cost = صفر`، فلا تُولّد `units()` له وحدة
أساسية ويُتخطّى إهلاكه بصمت. الإصلاح في `Asset.save()` يغطي كل إنشاء جديد؛
هذا الترحيل يصلح الصفوف الموجودة.

الحالة المستهدفة محدّدة بدقة: `base_cost = صفر` و`original_cost > صفر`
ولا مكونات نشطة. هذه هي الحالة المستحيلة حسابيًا — ثابت السجل
`original_cost = base_cost + المكونات النشطة` — فلا يوجد أصل سليم بهذه
الصورة: الأصل الموزّع على مكونات له مكونات نشطة (يُستثنى)، والأصل
بالمكوّن الوحيد الفارغ تكلفته صفر (يُستثنى). المكوّنات المستبعدة أو
المستبدلة لا تحمل تكلفة في الوحدات، فلا تُخرِج الأصل من الاستهداف.

أثره المحاسبي صفر: لا يُنشئ قيدًا ولا يمسّ قيدًا قائمًا. يغيّر فقط
الأصول التي لم تُهلَّك أبدًا (لأنها كانت بلا أساس) لتصير قابلة للإهلاك
من الشهر التالي لتشغيل الإهلاك — وهو الغرض من الإصلاح.
"""

from django.db import migrations
from django.db.models import Exists, F, OuterRef

ACTIVE = "ACTIVE"


def _assets_without_base_but_with_cost(Asset, AssetComponent):
    """أصول بتكلفة وبلا جزء أساسي وبلا مكونات نشطة — الصورة المستحيلة."""
    active_components = AssetComponent.objects.filter(asset=OuterRef("pk"), status=ACTIVE)
    return (
        Asset.objects.filter(base_cost=0, original_cost__gt=0)
        .annotate(has_active_component=Exists(active_components))
        .filter(has_active_component=False)
    )


def backfill_base_cost(apps, schema_editor):
    Asset = apps.get_model("assets", "Asset")
    AssetComponent = apps.get_model("assets", "AssetComponent")
    _assets_without_base_but_with_cost(Asset, AssetComponent).update(base_cost=F("original_cost"))


def clear_backfill(apps, schema_editor):
    """العكس: يرجّع صفرًا للصفوف التي تطابق صورة الترحيل نفسها.

    لا يمكن تمييز الصفوف التي مُلئت هنا عن أصل أُنشئ بالاشتقاق الجديد
    بنفس القيم، فالعكس يطابق الصورة كاملة (base_cost = original_cost بلا
    مكونات نشطة) — وهو نفس ما كانت عليه الحالة المستهدفة قبل الترحيل.
    """
    Asset = apps.get_model("assets", "Asset")
    AssetComponent = apps.get_model("assets", "AssetComponent")
    active_components = AssetComponent.objects.filter(asset=OuterRef("pk"), status=ACTIVE)
    (
        Asset.objects.filter(base_cost__gt=0)
        .filter(base_cost=F("original_cost"))
        .annotate(has_active_component=Exists(active_components))
        .filter(has_active_component=False)
        .update(base_cost=0)
    )


class Migration(migrations.Migration):
    dependencies = [
        ("assets", "0021_claim_status_before_collection"),
    ]

    operations = [
        migrations.RunPython(backfill_base_cost, clear_backfill),
    ]
