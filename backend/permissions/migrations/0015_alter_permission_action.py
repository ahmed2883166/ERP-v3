# صلاحية reports:view_payroll — إجراء مستقل لتقريري الرواتب والتأمينات
# (بيانات أفراد). الأدوار الإدارية الافتراضية (admin) تأخذها حتى لا
# تنكسر شاشاتها بعد الترقية؛ المحاسب/المشاهد/المبيعات لا يأخذونها.
from django.db import migrations, models


def grant_admin_view_payroll(apps, schema_editor):
    Module = apps.get_model("modules", "Module")
    Permission = apps.get_model("permissions", "Permission")
    Role = apps.get_model("permissions", "Role")
    RolePermission = apps.get_model("permissions", "RolePermission")
    module, _ = Module.objects.get_or_create(
        code="reports", defaults={"name_ar": "التقارير", "is_core": False, "menus": []}
    )
    permission, _ = Permission.objects.get_or_create(module=module, action="view_payroll")
    for role in Role.objects.filter(code="admin"):
        RolePermission.objects.get_or_create(role=role, permission=permission)


class Migration(migrations.Migration):
    dependencies = [
        ("permissions", "0014_alter_userrole_unique_together_alter_userrole_branch_and_more"),
    ]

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
                ],
                max_length=16,
                verbose_name="الإجراء",
            ),
        ),
        migrations.RunPython(grant_admin_view_payroll, migrations.RunPython.noop),
    ]
