"""بصمة بحث للرقم القومي المشفّر (blind index).

التشفير غير حتمي فلا يمكن البحث في العمود المشفّر ولا مقارنته، وكان
البحث يفك تشفير كل صفوف الشركة. العمود الجديد بصمة HMAC-SHA256 تُحسب من
القيمة الصريحة عند الحفظ، والبحث يطابقها تامًّا.

الهجرة قابلة للعكس (تحذف العمود)، وأي صف يفشل فك تشفيره يُسجَّل ويُتخطى
بلا إيقاف الهجرة.
"""

import logging

from django.db import migrations, models

logger = logging.getLogger(__name__)


def fill_blind_index(apps, schema_editor):
    from core.fields import FieldDecryptionError, blind_index, decrypt_value

    Employee = apps.get_model("hr", "Employee")
    table = Employee._meta.db_table
    updated = skipped = 0
    with schema_editor.connection.cursor() as cursor:
        # قراءة خام: لا نمرّ على from_db_value فلا نخدع أنفسنا بقيمة تالفة
        # تعود كما هي ونبصمها كأنها رقم قومي صحيح.
        cursor.execute(f"SELECT id, national_id FROM {table}")  # noqa: S608 - اسم جدول من الموديل
        rows = cursor.fetchall()
        for pk, stored in rows:
            # decrypt_value ترفع الآن عند المفتاح الخطأ أو القيمة التالفة
            # بدل أن تعيد النص المشفر — الترحيل يتخطى الصف ويسجّله.
            try:
                plain = decrypt_value(stored or "")
            except FieldDecryptionError:
                plain = stored or ""
            if not plain or plain.startswith("enc:v1:"):
                if stored:
                    logger.warning("تخطّي صف موظف %s: تعذّر فك تشفير الرقم القومي", pk)
                    skipped += 1
                continue
            cursor.execute(
                f"UPDATE {table} SET national_id_bidx = %s WHERE id = %s",  # noqa: S608
                [blind_index(plain), pk],
            )
            updated += 1
    if skipped:
        logger.warning("بصمة الرقم القومي: %s صفًا تُخطّي (تعذّر فك التشفير)", skipped)
    logger.info("بصمة الرقم القومي: %s صفًا تعبّأ", updated)


def drop_values(apps, schema_editor):
    """العكس: العمود نفسه يُحذف في RemoveField؛ لا شيء إضافي."""


class Migration(migrations.Migration):
    dependencies = [
        ("hr", "0016_attendancerecord_manual_override"),
    ]

    operations = [
        migrations.AddField(
            model_name="employee",
            name="national_id_bidx",
            field=models.CharField(
                blank=True, db_index=True, editable=False, max_length=64, verbose_name="بصمة الرقم القومي"
            ),
        ),
        migrations.RunPython(fill_blind_index, drop_values),
    ]
