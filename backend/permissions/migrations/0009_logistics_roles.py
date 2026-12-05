# منح صلاحيات وساطة النقل للأدوار القائمة.
from django.db import migrations


def _permission(apps, action):
    Module = apps.get_model("modules", "Module")
    Permission = apps.get_model("permissions", "Permission")
    perm = Permission.objects.filter(module__code="logistics", action=action).first()
    if perm is not None:
        return perm
    module, _ = Module.objects.get_or_create(
        code="logistics",
        defaults={
            "name_ar": "نقل البضائع",
            "is_core": False,
            "dependencies": ["accounting", "partners", "retail", "hr", "treasury"],
            "menus": [],
        },
    )
    perm, _ = Permission.objects.get_or_create(module=module, action=action)
    return perm


def grant_roles(apps, schema_editor):
    Role = apps.get_model("permissions", "Role")
    RolePermission = apps.get_model("permissions", "RolePermission")
    actions = ("view", "create", "edit", "delete", "post", "reverse", "approve")
    perms = {action: _permission(apps, action) for action in actions}
    grants = {
        "admin": list(perms.values()),
        "accountant": [perms[a] for a in actions if a != "delete"],
        "sales": [perms[a] for a in ("view", "create", "edit", "post")],
        "viewer": [perms["view"]],
    }
    for code, role_perms in grants.items():
        for role in Role.objects.filter(code=code):
            for perm in role_perms:
                RolePermission.objects.get_or_create(role=role, permission=perm)


class Migration(migrations.Migration):
    dependencies = [("permissions", "0008_services_roles")]
    operations = [migrations.RunPython(grant_roles, migrations.RunPython.noop)]
