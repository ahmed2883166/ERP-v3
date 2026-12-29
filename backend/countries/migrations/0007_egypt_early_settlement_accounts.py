"""حزمة مصر: حسابا «خصم تعجيل سداد التقسيط» (4235) و«غرامات تعجيل السداد» (4240).

تعجيل سداد أقساط العربيات يُرحَّل في قيد منفصل بحساب واضح: الخصم مدين 4235 /
دائن 1100، والغرامة مدين 1100 / دائن 4240. الحسابان كانا يُنشآن عند أول
تسوية فقط، فلا يراهما المحاسب في دليل الشركة قبلها. مصر هي السوق الأساسي،
فالحسابان يُبذران مع الحزمة.

الهجرة تعدّل **تعريف الحزمة** فقط: لا تمسّ شجرة أي شركة قائمة. الشركات
المصرية القائمة تلتقط الحسابين من `manage.py update_default_chart`،
والجديدة من البذر مباشرة.
"""

from django.db import migrations

PACK_VERSION = "EG-2026.1"
# (الكود، الاسم، الحساب الذي يُوضعان بعده، النوع، تصنيف القائمة)
ROWS = [
    ("4235", "خصم تعجيل سداد التقسيط", "4230", "revenue", "REVENUE"),
    ("4240", "إيرادات غرامات تعجيل السداد", "4235", "revenue", "REVENUE"),
]


def _insert(apps, code, name_ar, anchor_code, kind, statement_class):
    CountryPack = apps.get_model("countries", "CountryPack")
    PackChartAccount = apps.get_model("countries", "PackChartAccount")
    pack = CountryPack.objects.filter(version=PACK_VERSION).first()
    if pack is None:
        return
    if PackChartAccount.objects.filter(pack=pack, code=code).exists():
        return
    # الترتيب يتبع `DEFAULT_CHART` بالحرف: 4235 بعد 4230، و4240 بعد 4235.
    # حارس `tests_pack_verification` يقارن الحزمة بالقالب صفًّا بصف.
    anchor = PackChartAccount.objects.filter(pack=pack, code=anchor_code).values_list("sort_order", flat=True).first()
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
        code=code,
        name_ar=name_ar,
        kind=kind,
        statement_class=statement_class,
        sort_order=position,
    )


def forwards(apps, schema_editor):
    for code, name_ar, anchor_code, kind, statement_class in ROWS:
        _insert(apps, code, name_ar, anchor_code, kind, statement_class)


def backwards(apps, schema_editor):
    CountryPack = apps.get_model("countries", "CountryPack")
    PackChartAccount = apps.get_model("countries", "PackChartAccount")
    pack = CountryPack.objects.filter(version=PACK_VERSION).first()
    if pack is not None:
        PackChartAccount.objects.filter(pack=pack, code__in=[row[0] for row in ROWS]).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("countries", "0006_reseed_egypt_pack"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
