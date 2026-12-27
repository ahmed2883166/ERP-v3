"""حزمة مصر: إضافة حساب «إيرادات باقات منتهية» (4315) إلى تعريف الحزمة.

السياسة المحاسبية لتسوية باقة منتهية الصلاحية تعترف بالمتبقي إيرادًا على
حساب مستقل (4315) لا على إيراد الخدمة (4310). الحساب كان يُنشأ عند أول
تسوية فقط، فالمحاسب لا يراه في دليل الشركة قبل ذلك ولا يستطيع ربطه أو
استبداله مسبقًا. مصر هي السوق الأساسي، فالحساب يُبذر مع الحزمة.

الهجرة تعدّل **تعريف الحزمة** فقط: لا تمسّ شجرة أي شركة قائمة. الشركات
المصرية القائمة تلتقط الحساب من `manage.py update_default_chart`، والجديدة
من البذر مباشرة.
"""

from django.db import migrations

PACK_VERSION = "EG-2026.1"
CODE = "4315"
ANCHOR_CODE = "4310"
NAME_AR = "إيرادات باقات منتهية"


def forwards(apps, schema_editor):
    CountryPack = apps.get_model("countries", "CountryPack")
    PackChartAccount = apps.get_model("countries", "PackChartAccount")
    pack = CountryPack.objects.filter(version=PACK_VERSION).first()
    if pack is None:
        return
    if PackChartAccount.objects.filter(pack=pack, code=CODE).exists():
        return
    # الترتيب يتبع `DEFAULT_CHART` بالحرف: 4315 بعد 4310 مباشرة. حارس
    # `tests_pack_verification` يقارن الحزمة بالقالب صفًّا بصف، فإلحاق
    # الحساب بآخر الحزمة كان يجعل الترتيب مختلفًا عن القالب.
    anchor = PackChartAccount.objects.filter(pack=pack, code=ANCHOR_CODE).values_list("sort_order", flat=True).first()
    position = (
        (anchor + 1)
        if anchor is not None
        else (
            (
                PackChartAccount.objects.filter(pack=pack)
                .order_by("-sort_order")
                .values_list("sort_order", flat=True)
                .first()
                or 0
            )
            + 1
        )
    )
    # إزاحة ما بعد الموضع بمقدار 1 ليبقى الترتيب متسلسلًا بلا فجوة.
    for row in PackChartAccount.objects.filter(pack=pack, sort_order__gte=position).order_by("-sort_order"):
        row.sort_order = row.sort_order + 1
        row.save(update_fields=["sort_order"])
    PackChartAccount.objects.create(
        pack=pack,
        code=CODE,
        name_ar=NAME_AR,
        kind="revenue",
        statement_class="REVENUE",
        sort_order=position,
    )


def backwards(apps, schema_editor):
    CountryPack = apps.get_model("countries", "CountryPack")
    PackChartAccount = apps.get_model("countries", "PackChartAccount")
    pack = CountryPack.objects.filter(version=PACK_VERSION).first()
    if pack is not None:
        PackChartAccount.objects.filter(pack=pack, code=CODE).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("countries", "0003_egypt_verification_rules"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
