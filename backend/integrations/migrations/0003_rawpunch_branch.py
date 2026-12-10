"""فرع البصمة الخام، وملؤه من فرع الموظف المطابَق.

البصمات كانت مقيّدة بالشركة وحدها: معاينة الاستيراد وتجميع الحضور
وكلاهما يمرّ على موظفي كل الفروع، وقائمة البصمات تعرض بصمات فروع
أخرى لمستخدم محدود بفرع. الحقل الجديد يرث فرع الموظف المطابَق،
والبصمة غير المطابقة (بلا موظف) تأخذ فرع الاستيراد نفسه.

هذه الهجرة تملأ الصفوف القائمة من فرع موظفها. البصمة التي تعذّر
تحديد موظفها تبقى بلا فرع، فلا تُعرض لمستخدم محدود بفرع (اتفاق
الصفوف بلا فرع في بقية الشاشات: تظهر في كل الفروع، وهو ما يعنيه
None لصاحب «كل الفروع» فقط).
"""

import django.db.models.deletion
from django.db import migrations, models


def fill_branch_from_employee(apps, schema_editor):
    RawPunch = apps.get_model("integrations", "RawPunch")
    pending = RawPunch.objects.filter(branch__isnull=True, employee__isnull=False).values_list(
        "pk", "employee__branch_id"
    )
    for punch_id, branch_id in list(pending.iterator()):
        if branch_id is None:
            continue
        RawPunch.objects.filter(pk=punch_id).update(branch_id=branch_id)


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0020_mfachallenge_mfarecoverycode_mfadevice"),
        ("integrations", "0002_einvoice_one_active_submission"),
    ]

    operations = [
        migrations.AddField(
            model_name="rawpunch",
            name="branch",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="raw_punches",
                to="core.branch",
                verbose_name="الفرع",
            ),
        ),
        migrations.RunPython(fill_branch_from_employee, migrations.RunPython.noop),
    ]
