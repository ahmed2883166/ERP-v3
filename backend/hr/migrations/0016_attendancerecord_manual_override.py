"""وسم التصحيح اليدوي على سجل الحضور (مراجعة 16 ديسمبر، البند 82).

مزوّج البصمات كان يستنتج «هذا سجل يدوي» من نص الملاحظات، فيطمس تصحيحًا
يدويًا على سجل أنشأته البصمة نفسها (ملاحظاته تبقى «بصمة: …») أو على سجل
استوردته بصمة جهاز بلا مستخدم (entered_by فارغ). الحقل يجعل ذلك حقيقة
مخزَّنة على السجل، والافتراضي False للسجلات القائمة.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("hr", "0015_loaninstallment_status_cancelled"),
    ]

    operations = [
        migrations.AddField(
            model_name="attendancerecord",
            name="manual_override",
            field=models.BooleanField(
                default=False,
                help_text="السجل عدّله إنسان: لا يعيد مزوّج البصمات كتابته.",
                verbose_name="تصحيح يدوي محفوظ",
            ),
        ),
    ]
