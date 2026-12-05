# منح صلاحيات الأصول (النقل والجرد الفعلي) للأدوار القائمة.
#
# صلاحيات موديول assets موجودة أصلًا في بذرة الصلاحيات (view/create/edit/
# delete/post/reverse/approve)؛ هذا الترحيل يمنحها للأدوار القائمة في
# الشركات التي أُنشئت قبل وجود النقل والجرد الفعلي: المدير كل شيء،
# والمشاهد العرض فقط، والمحاسب كل شيء في الموديول.
from django.db import migrations


def _permission(apps, module_code, action, name_ar):
    Module = apps.get_model("modules", "Module")
    Permission = apps.get_model("permissions", "Permission")
    perm = Permission.objects.filter(
        module__code=module_code, action=action,
    ).first()
    if perm is not None:
        return perm
    module, _ = Module.objects.get_or_create(
        code=module_code,
        defaults={"name_ar": name_ar, "is_core": True,
                  "dependencies": ["core"], "menus": []},
    )
    perm, _ = Permission.objects.get_or_create(module=module, action=action)
    return perm


def grant_roles(apps, schema_editor):
    Role = apps.get_model("permissions", "Role")
    RolePermission = apps.get_model("permissions", "RolePermission")
    asset_perms = [_permission(apps, "assets", a, "الأصول الثابتة")
                   for a in ("view", "create", "edit", "delete", "post",
                             "reverse", "approve")]
    for role in Role.objects.filter(code="admin"):
        for perm in asset_perms:
            RolePermission.objects.get_or_create(role=role, permission=perm)
    for role in Role.objects.filter(code="viewer"):
        for perm in asset_perms:
            if perm.action == "view":
                RolePermission.objects.get_or_create(role=role, permission=perm)
    for role in Role.objects.filter(code="accountant"):
        for perm in asset_perms:
            RolePermission.objects.get_or_create(role=role, permission=perm)


class Migration(migrations.Migration):

    dependencies = [
        ("assets", "0004_assetmovement_assetphysicalinventory_and_more"),
        ("permissions", "0007_price_lists_attachments_roles"),
    ]

    operations = [
        migrations.RunPython(grant_roles, migrations.RunPython.noop),
    ]
