# أسماء بنود النظام القانونية توضّح وظيفتها.
#
# أحمد (٢٧ ديسمبر ٢٠٢٦): «يبقوا تحت بعض وتوضح دى ايه ودى ايه بدل ما هما نفس
# الاسم». كان «ضريبة كسب العمل» اسمًا لبند الاستقطاع **ولتقرير**،
# و«اشتراكات التأمينات — الموظف» اسمًا يلتبس بشاشة الإعدادات.
#
# الأكواد لا تتغيّر (`TAX` / `INS-EMP` / `INS-EMPR`) — التقارير والتستات
# والقيود تقرأ الكود. التغيير على الاسم المعروض وحده، وفقط حين يكون الاسم
# **الافتراضي القديم** كما هو: بند أعادت الشركة تسميته بقرارها لا يُلمس.

from django.db import migrations

RENAMES = {
    "TAX": ("ضريبة كسب العمل", "بند ضريبة كسب العمل"),
    "INS-EMP": ("اشتراكات التأمينات — الموظف", "بند تأمينات الموظف"),
    "INS-EMPR": ("اشتراكات التأمينات — صاحب العمل", "بند تأمينات صاحب العمل"),
}


def rename_default_components(apps, schema_editor):
    PayrollComponent = apps.get_model("hr", "PayrollComponent")
    for code, (old_name, new_name) in RENAMES.items():
        PayrollComponent.objects.filter(code=code, name_ar=old_name).update(name_ar=new_name)


def restore_old_names(apps, schema_editor):
    PayrollComponent = apps.get_model("hr", "PayrollComponent")
    for code, (old_name, new_name) in RENAMES.items():
        PayrollComponent.objects.filter(code=code, name_ar=new_name).update(name_ar=old_name)


class Migration(migrations.Migration):
    dependencies = [
        ("hr", "0058_component_application_approval"),
    ]

    operations = [
        migrations.RunPython(rename_default_components, restore_old_names),
    ]
