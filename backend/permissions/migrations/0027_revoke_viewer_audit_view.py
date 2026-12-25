"""سحب audit:view من دور «مشاهدة فقط» (بند ٢٦ من تقرير الست سنوات).

الدور كان يقرأ سجل التدقيق كاملًا عبر /api/audit/logs/ (200 بدل 403).
الإصلاح في الخدمة يخص الشركات الجديدة، وهذه الميجريشن تسحب الصلاحية من
الأدوار القائمة فعلًا — الدور الافتراضي فقط، ولا تمس دورًا عدّله العميل
ومنحه السجل صراحة.
"""

from django.db import migrations


def revoke(apps, schema_editor):
    Role = apps.get_model("permissions", "Role")
    RolePermission = apps.get_model("permissions", "RolePermission")
    for role in Role.objects.filter(code="viewer", is_default=True):
        RolePermission.objects.filter(
            role=role,
            permission__module__code="audit",
            permission__action="view",
        ).delete()


def restore(apps, schema_editor):
    Role = apps.get_model("permissions", "Role")
    RolePermission = apps.get_model("permissions", "RolePermission")
    Permission = apps.get_model("permissions", "Permission")
    permission = Permission.objects.filter(module__code="audit", action="view").first()
    if permission is None:
        return
    for role in Role.objects.filter(code="viewer", is_default=True):
        RolePermission.objects.get_or_create(role=role, permission=permission)


class Migration(migrations.Migration):
    dependencies = [
        ("permissions", "0026_modules_manage_permission"),
    ]

    operations = [
        migrations.RunPython(revoke, restore),
    ]
