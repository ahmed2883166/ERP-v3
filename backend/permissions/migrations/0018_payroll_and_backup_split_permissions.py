# فصل صلاحيات المرتبات والنسخ الاحتياطي (قرار أحمد 16/12/2026):
#   hr:view_payroll صلاحية مستقلة عن hr:view — شاشة المرتبات لا تُرى بصلاحية
#   الموارد البشرية العامة.
#   backup:download و backup:restore منفصلتان عن backup:view وbackup:manage.
# الأدوار القائمة تحتفظ بسلوكها: من كان يرى المرتبات يحصل على view_payroll،
# ومن كان يدير النسخ يحصل على التحميل والاستعادة. دور «مشاهدة فقط» يفقد
# backup:view ولا يأخذ view_payroll.
from django.db import migrations, models


def split_permissions(apps, schema_editor):
    Module = apps.get_model("modules", "Module")
    Permission = apps.get_model("permissions", "Permission")
    Role = apps.get_model("permissions", "Role")
    RolePermission = apps.get_model("permissions", "RolePermission")

    hr = Module.objects.filter(code="hr").first()
    backup = Module.objects.filter(code="backup").first()
    if hr is None or backup is None:
        return
    payroll_view, _ = Permission.objects.get_or_create(module=hr, action="view_payroll")
    download, _ = Permission.objects.get_or_create(module=backup, action="download")
    restore, _ = Permission.objects.get_or_create(module=backup, action="restore")
    hr_view = Permission.objects.filter(module=hr, action="view").first()
    backup_view = Permission.objects.filter(module=backup, action="view").first()
    backup_manage = Permission.objects.filter(module=backup, action="manage").first()

    for role in Role.objects.all():
        if role.code == "viewer":
            if backup_view is not None:
                RolePermission.objects.filter(role=role, permission=backup_view).delete()
            RolePermission.objects.filter(role=role, permission=payroll_view).delete()
            continue
        if hr_view is not None and RolePermission.objects.filter(role=role, permission=hr_view).exists():
            RolePermission.objects.get_or_create(role=role, permission=payroll_view)
        if backup_manage is not None and RolePermission.objects.filter(role=role, permission=backup_manage).exists():
            RolePermission.objects.get_or_create(role=role, permission=download)
            RolePermission.objects.get_or_create(role=role, permission=restore)


def restore_permissions(apps, schema_editor):
    Module = apps.get_model("modules", "Module")
    Permission = apps.get_model("permissions", "Permission")
    Role = apps.get_model("permissions", "Role")
    RolePermission = apps.get_model("permissions", "RolePermission")

    hr = Module.objects.filter(code="hr").first()
    backup = Module.objects.filter(code="backup").first()
    if hr is None or backup is None:
        return
    payroll_view = Permission.objects.filter(module=hr, action="view_payroll").first()
    download = Permission.objects.filter(module=backup, action="download").first()
    restore = Permission.objects.filter(module=backup, action="restore").first()
    backup_view = Permission.objects.filter(module=backup, action="view").first()
    for permission in (payroll_view, download, restore):
        if permission is not None:
            RolePermission.objects.filter(permission=permission).delete()
    if backup_view is not None:
        for role in Role.objects.filter(code="viewer"):
            RolePermission.objects.get_or_create(role=role, permission=backup_view)


class Migration(migrations.Migration):
    dependencies = [("permissions", "0017_legacy_roles_to_assignments")]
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
                    ("view_payroll", "عرض بيانات الرواتب"),
                    ("download", "تحميل نسخة"),
                    ("restore", "استعادة نسخة"),
                ],
                max_length=16,
                verbose_name="الإجراء",
            ),
        ),
        migrations.RunPython(split_permissions, restore_permissions),
    ]
