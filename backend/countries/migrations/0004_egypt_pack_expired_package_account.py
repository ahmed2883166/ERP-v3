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
NAME_AR = "إيرادات باقات منتهية"


def forwards(apps, schema_editor):
    CountryPack = apps.get_model("countries", "CountryPack")
    PackChartAccount = apps.get_model("countries", "PackChartAccount")
    pack = CountryPack.objects.filter(version=PACK_VERSION).first()
    if pack is None:
        return
    if PackChartAccount.objects.filter(pack=pack, code=CODE).exists():
        return
    # الترتيب بعد آخر حساب في الحزمة: لا نُعيد ترقيم صفوف قائمة (الترتيب
    # يخص عرض الشجرة، وتغييره كان سيُزحزح كل ما بعده بلا سبب).
    last = (
        PackChartAccount.objects.filter(pack=pack).order_by("-sort_order").values_list("sort_order", flat=True).first()
    )
    PackChartAccount.objects.create(
        pack=pack,
        code=CODE,
        name_ar=NAME_AR,
        kind="revenue",
        statement_class="REVENUE",
        sort_order=(last or 0) + 1,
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
