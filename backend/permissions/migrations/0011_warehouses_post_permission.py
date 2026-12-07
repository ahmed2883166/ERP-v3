# صلاحية warehouses:post — ترحيل تحويل المستودعات إجراء مستقل عن التعديل.
# الأدوار القائمة التي كانت ترحّل عبر warehouses:edit تأخذ post حتى لا تنكسر.
from django.db import migrations


def grant_existing_posters(apps, schema_editor):
    Module = apps.get_model("modules", "Module")
    Permission = apps.get_model("permissions", "Permission")
    Role = apps.get_model("permissions", "Role")
    RolePermission = apps.get_model("permissions", "RolePermission")
    module, _ = Module.objects.get_or_create(
        code="warehouses", defaults={"name_ar": "المستودعات", "is_core": False, "menus": []}
    )
    post_perm, _ = Permission.objects.get_or_create(module=module, action="post")
    edit_perm = Permission.objects.filter(module=module, action="edit").first()
    if edit_perm is None:
        return
    role_ids = RolePermission.objects.filter(permission=edit_perm).values_list("role_id", flat=True)
    for role in Role.objects.filter(pk__in=role_ids):
        RolePermission.objects.get_or_create(role=role, permission=post_perm)


class Migration(migrations.Migration):
    dependencies = [("permissions", "0010_branch_all_permission")]
    operations = [migrations.RunPython(grant_existing_posters, migrations.RunPython.noop)]
