# منح صلاحيات الالتزامات النقدية المجدولة للأدوار القائمة.
#
# بذرة الأدوار تمنح المدير كل الصلاحيات عند إنشاء شركة جديدة، لكن الشركات
# القائمة أُنشئت قبل وجود موديول cash_commitments — هذا الترحيل يمنح:
# المدير كل شيء، والمشاهد العرض فقط، والمحاسب كل شيء في الموديول.
# (بذرة الصلاحيات seed_permissions تنشئ صفوف view/create/edit/delete
# تلقائيًا بعد كل migrate؛ post/reverse تُنشأ هنا صراحةً.)
from django.db import migrations

ACTIONS = ("view", "create", "edit", "delete", "post", "reverse")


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
    perms = [_permission(apps, "cash_commitments", a, "الالتزامات النقدية المجدولة")
             for a in ACTIONS]
    for role in Role.objects.filter(code="admin"):
        for perm in perms:
            RolePermission.objects.get_or_create(role=role, permission=perm)
    for role in Role.objects.filter(code="viewer"):
        for perm in perms:
            if perm.action == "view":
                RolePermission.objects.get_or_create(role=role, permission=perm)
    for role in Role.objects.filter(code="accountant"):
        for perm in perms:
            RolePermission.objects.get_or_create(role=role, permission=perm)


class Migration(migrations.Migration):

    dependencies = [
        ("cash_commitments", "0001_initial"),
        ("permissions", "0007_price_lists_attachments_roles"),
    ]

    operations = [
        migrations.RunPython(grant_roles, migrations.RunPython.noop),
    ]
