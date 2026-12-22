"""سحب `audit:view` من دور «مشاهدة فقط» (بند 26 من تقرير 22/12).

كان الدور يأخذ كل صلاحيات العرض، ومنها سجل التدقيق، فيقرأ المشاهد من
`/api/audit/logs/` من عدّل ماذا ومتى — رواتب ومستندات وإعدادات. صار
المنح في `seed_default_roles` يستثني `audit` مثل `backup`، وهذه الهجرة
تُطبّق نفس القاعدة على الشركات القائمة (لا تعيد بذر أدوارها بعد الترقية).

التراجع لا يعيد المنح: إعادة صلاحية قراءة سجل التدقيق قرار أمني صريح
لا يُعكس تلقائيًا عند التراجع عن هجرة.
"""

from django.db import migrations


def revoke_from_viewer(apps, schema_editor):
    Module = apps.get_model("modules", "Module")
    Permission = apps.get_model("permissions", "Permission")
    RolePermission = apps.get_model("permissions", "RolePermission")

    module = Module.objects.filter(code="audit").first()
    if module is None:
        return
    permission = Permission.objects.filter(module=module, action="view").first()
    if permission is None:
        return
    RolePermission.objects.filter(role__code="viewer", permission=permission).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("permissions", "0024_alter_permission_action"),
    ]

    operations = [
        migrations.RunPython(revoke_from_viewer, migrations.RunPython.noop),
    ]
