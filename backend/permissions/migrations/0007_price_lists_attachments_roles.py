# منح صلاحيات قوائم الأسعار والمرفقات للأدوار القائمة.
#
# بذرة الأدوار تمنح المدير كل الصلاحيات عند إنشاء شركة جديدة، لكن الشركات
# القائمة أُنشئت قبل وجود موديولي price_lists و attachments — هذا الترحيل
# يمنح: المدير كل شيء، والمشاهد العرض فقط، والمحاسب كل شيء في الموديولين،
# والمبيعات العرض + إنشاء المرفقات + عرض قوائم الأسعار.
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
    price_perms = [_permission(apps, "price_lists", a, "قوائم الأسعار")
                   for a in ("view", "create", "edit", "delete")]
    attach_perms = [_permission(apps, "attachments", a, "المرفقات")
                    for a in ("view", "create", "delete")]
    new_perms = price_perms + attach_perms
    for role in Role.objects.filter(code="admin"):
        for perm in new_perms:
            RolePermission.objects.get_or_create(role=role, permission=perm)
    for role in Role.objects.filter(code="viewer"):
        for perm in new_perms:
            if perm.action == "view":
                RolePermission.objects.get_or_create(role=role, permission=perm)
    for role in Role.objects.filter(code="accountant"):
        for perm in new_perms:
            RolePermission.objects.get_or_create(role=role, permission=perm)
    for role in Role.objects.filter(code="sales"):
        for perm in new_perms:
            if (perm.module.code == "price_lists" and perm.action == "view") \
                    or (perm.module.code == "attachments"
                        and perm.action in ("view", "create")):
                RolePermission.objects.get_or_create(role=role, permission=perm)


class Migration(migrations.Migration):

    dependencies = [
        ("permissions", "0006_currency_budgets_tax_roles"),
    ]

    operations = [
        migrations.RunPython(grant_roles, migrations.RunPython.noop),
    ]
