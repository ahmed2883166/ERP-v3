# منح صلاحيات الخدمات العامة للأدوار القائمة في الشركات المنشأة قبل اكتمال الموديول.
from django.db import migrations


def _permission(apps, action):
    Module = apps.get_model("modules", "Module")
    Permission = apps.get_model("permissions", "Permission")
    perm = Permission.objects.filter(module__code="services", action=action).first()
    if perm is not None:
        return perm
    module, _ = Module.objects.get_or_create(
        code="services",
        defaults={
            "name_ar": "الخدمات",
            "is_core": False,
            "dependencies": ["accounting", "partners", "retail", "hr", "warehouses"],
            "menus": [],
        },
    )
    perm, _ = Permission.objects.get_or_create(module=module, action=action)
    return perm


def grant_roles(apps, schema_editor):
    Role = apps.get_model("permissions", "Role")
    RolePermission = apps.get_model("permissions", "RolePermission")
    all_perms = [_permission(apps, action) for action in ("view", "create", "edit", "delete", "post")]
    work_perms = [perm for perm in all_perms if perm.action != "delete"]
    grants = {
        "admin": all_perms,
        "accountant": work_perms,
        "sales": work_perms,
        "viewer": [perm for perm in all_perms if perm.action == "view"],
    }
    for code, perms in grants.items():
        for role in Role.objects.filter(code=code):
            for perm in perms:
                RolePermission.objects.get_or_create(role=role, permission=perm)


class Migration(migrations.Migration):
    dependencies = [
        ("permissions", "0007_price_lists_attachments_roles"),
    ]

    operations = [
        migrations.RunPython(grant_roles, migrations.RunPython.noop),
    ]
