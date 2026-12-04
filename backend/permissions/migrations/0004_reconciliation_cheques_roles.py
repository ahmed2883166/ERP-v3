# منح صلاحيات مطابقة البنك والشيكات للأدوار القائمة.
#
# بذرة post_migrate تنشئ صفوف الصلاحيات الجديدة، لكن إسنادها للأدوار
# يحدث عند إنشاء الشركة فقط — فالشركات القائمة تحتاج هذا التصحيح:
# المدير يملك كل شيء أصلًا، والمحاسب يطابَق ويحصّل الشيكات.
from django.db import migrations


def _permission(apps, module_code, action):
    Module = apps.get_model("modules", "Module")
    Permission = apps.get_model("permissions", "Permission")
    perm = Permission.objects.filter(
        module__code=module_code, action=action,
    ).first()
    if perm is not None:
        return perm
    module, _ = Module.objects.get_or_create(
        code=module_code,
        defaults={"name_ar": module_code, "is_core": True,
                  "dependencies": ["core"], "menus": []},
    )
    perm, _ = Permission.objects.get_or_create(module=module, action=action)
    return perm


def grant_roles(apps, schema_editor):
    Role = apps.get_model("permissions", "Role")
    RolePermission = apps.get_model("permissions", "RolePermission")
    new_perms = [
        _permission(apps, "reconciliation", a)
        for a in ("view", "create", "edit", "delete", "post")
    ] + [
        _permission(apps, "cheques", a)
        for a in ("view", "create", "edit", "delete", "post", "reverse")
    ]
    # المدير: كل الصلاحيات الجديدة.
    for role in Role.objects.filter(code="admin"):
        for perm in new_perms:
            RolePermission.objects.get_or_create(role=role, permission=perm)
    # المشاهد: العرض فقط (تُمنح عند البذرة، وهنا للشركات القائمة).
    for role in Role.objects.filter(code="viewer"):
        for perm in new_perms:
            if perm.action == "view":
                RolePermission.objects.get_or_create(role=role, permission=perm)
    # المحاسب: مطابقة البنك + الشيكات (بلا حذف).
    accountant_perms = [
        _permission(apps, "reconciliation", a)
        for a in ("view", "create", "edit", "post")
    ] + [
        _permission(apps, "cheques", a)
        for a in ("view", "create", "edit", "post", "reverse")
    ]
    for role in Role.objects.filter(code="accountant"):
        for perm in accountant_perms:
            RolePermission.objects.get_or_create(role=role, permission=perm)


class Migration(migrations.Migration):

    dependencies = [
        ("permissions", "0003_backup_roles"),
        ("modules", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(grant_roles, migrations.RunPython.noop),
    ]
