"""كود المخزن فريد داخل الفرع لا داخل الشركة.

ensure_default_warehouse كان ينشئ المخزن الافتراضي بكود MAIN لكل فرع،
والقيد (company, code) يرفض MAIN الثاني بخطأ قاعدة بيانات خام (500)
حين تُهيَّأ مخازن الفرع الثاني — أي شركة متعددة الفروع تصطدم عند أول
استخدام للمخزون في فرعها الثاني.
"""

from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("warehouses", "0008_warehousetransferline_reverses_line"),
    ]

    operations = [
        migrations.AlterUniqueTogether(
            name="warehouse",
            unique_together={("company", "branch", "code")},
        ),
    ]
