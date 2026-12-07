# صلاحية branch:all (core:branch_all) — رؤية كل الفروع، للمدير افتراضيًا.
from django.db import migrations, models


def grant_admin(apps, schema_editor):
    Module = apps.get_model("modules", "Module")
    Permission = apps.get_model("permissions", "Permission")
    Role = apps.get_model("permissions", "Role")
    RolePermission = apps.get_model("permissions", "RolePermission")
    module, _ = Module.objects.get_or_create(code="core", defaults={"name_ar": "النواة", "is_core": True, "menus": []})
    perm, _ = Permission.objects.get_or_create(module=module, action="branch_all")
    for role in Role.objects.filter(code="admin"):
        RolePermission.objects.get_or_create(role=role, permission=perm)


class Migration(migrations.Migration):
    dependencies = [("permissions", "0009_logistics_roles")]
    operations = [
        migrations.AlterField(
            model_name="permission",
            name="action",
            field=models.CharField(
                choices=[
                    ("view", "عرض"),
                    ("create", "إنشاء"),
                    ("edit", "تعديل"),
                    ("delete", "حذف"),
                    ("post", "ترحيل"),
                    ("reverse", "عكس"),
                    ("approve", "اعتماد"),
                    ("manage", "إدارة"),
                    ("branch_all", "كل الفروع (branch:all)"),
                ],
                max_length=16,
                verbose_name="الإجراء",
            ),
        ),
        migrations.RunPython(grant_admin, migrations.RunPython.noop),
    ]
