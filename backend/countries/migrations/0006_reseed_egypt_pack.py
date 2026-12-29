"""إعادة بذر حزمة مصر (بما فيها أكواد الضريبة) على القواعد الناقصة.

المشكلة: `countries.0002_seed_egypt_pack` بذر الحزمة مرة واحدة، وسُجّل
«منفَّذ» على كل قاعدة. أي قاعدة فقدت صفوفها بعد ذلك (تفريغ، أو بذر ناقص
وقت التنصيب) لا تستعيدها أبدًا: الترحيل لا يعيد التنفيذ، فتبقى بلا
`CountryPack`/`PackTaxCode`، و`active_pack()` يرجّع None، و`seed_tax_codes`
يرجّع قائمة فارغة — فلا أكواد ضريبية لأي شركة، وأي شاشة أو تست يبحث عن
`VAT-14` يسقط بـKeyError.

الإصلاح: ترحيل جديد يعيد تشغيل نفس دالة البذر، وهي مبنية على
`get_or_create` بالكامل: لا تكرّر صفًا على قاعدة سليمة، وتُكمل الناقص على
قاعدة ناقصة. 0002 لم يُمسّ.
"""

import importlib

from django.db import migrations

_seed = importlib.import_module("countries.migrations.0002_seed_egypt_pack")


def reseed(apps, schema_editor):
    _seed.seed(apps, schema_editor)


def noop(apps, schema_editor):
    """لا حذف عند التراجع: إزالة حزمة بلد قد تمحي بيانات شركات قائمة."""


class Migration(migrations.Migration):
    dependencies = [
        ("countries", "0005_egypt_pack_under_collection_account"),
    ]

    operations = [
        migrations.RunPython(reseed, noop),
    ]
