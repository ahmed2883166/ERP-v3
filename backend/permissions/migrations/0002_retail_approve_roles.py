# تصحيح صلاحية اعتماد فواتير المبيعات ومنح عرض سجل التدقيق.
#
# قبل هذه المرحلة كان دور «مبيعات» يملك retail:approve (فكان الموظف
# يستطيع اعتماد فاتورته بنفسه)، ودور «محاسب» لا يملكها ولا يملك
# audit:view. التصحيح: الاعتماد للمحاسب (والمدير يملك كل شيء أصلًا)،
# وعرض سجل التدقيق للمحاسب.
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
    defaults = {
        "audit": {
            "name_ar": "سجل التدقيق",
            "is_core": True,
            "dependencies": ["core"],
            "menus": [{"key": "audit-log", "label_ar": "سجل التدقيق",
                       "path": "/audit-log", "icon": "list"}],
        },
    }
    module, _ = Module.objects.get_or_create(
        code=module_code,
        defaults={"name_ar": defaults.get(module_code, {}).get("name_ar", module_code),
                  "is_core": defaults.get(module_code, {}).get("is_core", False),
                  "dependencies": defaults.get(module_code, {}).get("dependencies", []),
                  "menus": defaults.get(module_code, {}).get("menus", [])},
    )
    perm, _ = Permission.objects.get_or_create(module=module, action=action)
    return perm


def fix_roles(apps, schema_editor):
    Role = apps.get_model("permissions", "Role")
    RolePermission = apps.get_model("permissions", "RolePermission")
    retail_approve = _permission(apps, "retail", "approve")
    audit_view = _permission(apps, "audit", "view")
    # الموظف (دور المبيعات) لا يعتمد فواتير.
    RolePermission.objects.filter(
        role__code="sales", permission=retail_approve,
    ).delete()
    # المحاسب يعتمد فواتير المبيعات ويرى سجل التدقيق.
    for role in Role.objects.filter(code="accountant"):
        RolePermission.objects.get_or_create(role=role, permission=retail_approve)
        RolePermission.objects.get_or_create(role=role, permission=audit_view)


class Migration(migrations.Migration):

    dependencies = [
        ("permissions", "0001_initial"),
        ("modules", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(fix_roles, migrations.RunPython.noop),
    ]
