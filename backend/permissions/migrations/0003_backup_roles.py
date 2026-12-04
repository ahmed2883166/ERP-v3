# منح صلاحيتي النسخ الاحتياطي والتصفير لدور المدير في الشركات القائمة.
#
# بذرة الأدوار تمنح المدير كل الصلاحيات عند إنشاء شركة جديدة، لكن الشركات
# القائمة أُنشئت قبل وجود موديول backup — هذا الترحيل يمنح دور «admin»
# صلاحيتي backup:view و backup:manage في كل شركة.
from django.db import migrations


def _permission(apps, module_code, action):
    Module = apps.get_model("modules", "Module")
    Permission = apps.get_model("permissions", "Permission")
    perm = Permission.objects.filter(
        module__code=module_code, action=action,
    ).first()
    if perm is not None:
        return perm
    # قد يعمل الترحيل قبل بذرة post_migrate — أنشئ الصف عند الحاجة.
    module, _ = Module.objects.get_or_create(
        code=module_code,
        defaults={
            "name_ar": "النسخ الاحتياطي والتصفير",
            "is_core": True,
            "dependencies": ["core"],
            "menus": [{"key": "backup", "label_ar": "النسخ الاحتياطي",
                       "path": "/backup", "icon": "database"}],
        },
    )
    perm, _ = Permission.objects.get_or_create(module=module, action=action)
    return perm


def grant_backup_to_admins(apps, schema_editor):
    Role = apps.get_model("permissions", "Role")
    RolePermission = apps.get_model("permissions", "RolePermission")
    backup_view = _permission(apps, "backup", "view")
    backup_manage = _permission(apps, "backup", "manage")
    for role in Role.objects.filter(code="admin"):
        RolePermission.objects.get_or_create(role=role, permission=backup_view)
        RolePermission.objects.get_or_create(role=role, permission=backup_manage)


class Migration(migrations.Migration):

    dependencies = [
        ("permissions", "0002_retail_approve_roles"),
        ("modules", "0001_initial"),
        ("backup", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(grant_backup_to_admins, migrations.RunPython.noop),
    ]
