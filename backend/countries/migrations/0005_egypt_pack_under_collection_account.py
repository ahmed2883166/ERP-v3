"""حزمة مصر: حساب «شيكات برسم التحصيل» (1130) + بذره للشركات القائمة.

الشيك الوارد بعد إيداعه في البنك يقف في حساب أصل مستقل حتى يُحصَّل
(العُرف المحاسبي). الحساب لازم يكون في دليل الشركة **قبل** أول إيداع:
مسار القيد لا يُنشئ حسابات في شجرة العميل، فغيابه يوقف الإيداع برسالة.

الهجرة تعمل شيئين:
1. تضيف 1130 إلى تعريف حزمة مصر (الترتيب بعد 1125 «أوراق قبض» كما في
   القالب، وحارس `tests_pack_verification` يقارن الحزمة صفًّا بصف).
2. تبذر الحساب في شجرة كل شركة قائمة لا تملكه — وإلا بقيت شركات اليوم
   بلا حساب، وأول إيداع عندها يُرفض. الشركات الجديدة تأخذه من البذر.
"""

from django.db import migrations

PACK_VERSION = "EG-2026.1"
CODE = "1130"
ANCHOR_CODE = "1125"
NAME_AR = "شيكات برسم التحصيل"
KIND = "asset"
STATEMENT_CLASS = "CURRENT_ASSET"


def forwards(apps, schema_editor):
    CountryPack = apps.get_model("countries", "CountryPack")
    PackChartAccount = apps.get_model("countries", "PackChartAccount")
    ChartOfAccount = apps.get_model("accounting", "ChartOfAccount")
    Company = apps.get_model("core", "Company")

    pack = CountryPack.objects.filter(version=PACK_VERSION).first()
    if pack is not None and not PackChartAccount.objects.filter(pack=pack, code=CODE).exists():
        anchor = (
            PackChartAccount.objects.filter(pack=pack, code=ANCHOR_CODE).values_list("sort_order", flat=True).first()
        )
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
        for row in PackChartAccount.objects.filter(pack=pack, sort_order__gte=position).order_by("-sort_order"):
            row.sort_order = row.sort_order + 1
            row.save(update_fields=["sort_order"])
        PackChartAccount.objects.create(
            pack=pack,
            code=CODE,
            name_ar=NAME_AR,
            kind=KIND,
            statement_class=STATEMENT_CLASS,
            sort_order=position,
        )

    # بذر الحساب للشركات القائمة: الحساب جزء من الدليل الافتراضي، فلا
    # يُعدّ إنشاءً وقت تشغيل ولا يمسّ أرقامًا قائمة (رصيده صفر).
    for company_id in Company.objects.values_list("id", flat=True):
        if ChartOfAccount.objects.filter(company_id=company_id, code=CODE).exists():
            continue
        ChartOfAccount.objects.create(
            company_id=company_id,
            code=CODE,
            name_ar=NAME_AR,
            kind=KIND,
            statement_class=STATEMENT_CLASS,
        )


def backwards(apps, schema_editor):
    CountryPack = apps.get_model("countries", "CountryPack")
    PackChartAccount = apps.get_model("countries", "PackChartAccount")
    pack = CountryPack.objects.filter(version=PACK_VERSION).first()
    if pack is not None:
        PackChartAccount.objects.filter(pack=pack, code=CODE).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("countries", "0004_egypt_pack_expired_package_account"),
        ("accounting", "0044_cheques_under_collection_account"),
        ("core", "0032_company_manual_journal_approval_threshold"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
