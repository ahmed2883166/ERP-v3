"""أرقام تحقق وتسميات مصرية إلى الحزمة: طول الرقم الضريبي واسم جهة التأمينات.

القيمتان كانتا في الكود (`core/views.py` و`hr/insurance_settlement.py`)،
وتُنقلان إلى الحزمة بنفس النص والرقم بالحرف — لا تغيير سلوك. الكود يقرأ
من الحزمة، ويرجع للقيمة القديمة فقط لبلد بلا حزمة (السعودية حتى مرحلتها).
"""

from django.db import migrations

PACK_VERSION = "EG-2026.1"
VALID_FROM = "2024-03-01"

RULES = [
    (
        "tax_number_length",
        9,
        "طول الرقم الضريبي المصري (9 أرقام) — core/views.py",
    ),
    (
        "insurance_authority_name",
        "مصلحة التأمينات الاجتماعية",
        "الاسم الافتراضي لجهة التأمينات — hr/insurance_settlement.py",
    ),
]


def seed(apps, schema_editor):
    CountryPack = apps.get_model("countries", "CountryPack")
    PackPayrollRule = apps.get_model("countries", "PackPayrollRule")

    pack = CountryPack.objects.filter(version=PACK_VERSION).first()
    if pack is None:
        return
    for key, value, source_note in RULES:
        PackPayrollRule.objects.get_or_create(
            pack=pack,
            key=key,
            valid_from=VALID_FROM,
            defaults={"value": value, "source_note": source_note},
        )


def unseed(apps, schema_editor):
    CountryPack = apps.get_model("countries", "CountryPack")
    PackPayrollRule = apps.get_model("countries", "PackPayrollRule")

    pack = CountryPack.objects.filter(version=PACK_VERSION).first()
    if pack is None:
        return
    PackPayrollRule.objects.filter(pack=pack, key__in=[key for key, _value, _note in RULES]).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("countries", "0002_seed_egypt_pack"),
    ]

    operations = [
        migrations.RunPython(seed, unseed),
    ]
