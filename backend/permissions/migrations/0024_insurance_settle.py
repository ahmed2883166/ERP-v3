"""صلاحية hr:insurance_settle — سداد تأمينات الموظفين للجهة.

السداد صرف نقدي على ٢٢١٠ لا تعديل بيانات موظف، فله صلاحية مستقلة عن
hr:edit وعن treasury:post. تُمنح هنا لـadmin وfinance_manager على
الشركات القائمة (قرار المالك ٢٠/١٢/٢٠٢٦)؛ الشركات الجديدة تأخذها من
DEFAULT_ROLE_PERMISSIONS.
"""

from django.db import migrations, models

ROLE_CODES = ("admin", "finance_manager")


def grant_insurance_settle(apps, schema_editor):
    Module = apps.get_model("modules", "Module")
    Permission = apps.get_model("permissions", "Permission")
    Role = apps.get_model("permissions", "Role")
    RolePermission = apps.get_model("permissions", "RolePermission")

    module = Module.objects.filter(code="hr").first()
    if module is None:
        return
    permission, _ = Permission.objects.get_or_create(module=module, action="insurance_settle")
    for role in Role.objects.filter(code__in=ROLE_CODES):
        RolePermission.objects.get_or_create(role=role, permission=permission)


def revoke_insurance_settle(apps, schema_editor):
    """التراجع يسحب المنح: حذف الصلاحية يُسقط RolePermission بالـcascade."""
    Permission = apps.get_model("permissions", "Permission")
    Permission.objects.filter(action="insurance_settle").delete()


class Migration(migrations.Migration):
    dependencies = [
        ("permissions", "0023_vat_reopen_offset"),
        ("modules", "0001_initial"),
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
                    ("view_cost", "عرض التكلفة والقيمة"),
                    ("download", "تحميل نسخة"),
                    ("restore", "استعادة نسخة"),
                    ("vat_reopen_offset", "فتح إقرار مقاصة"),
                    ("insurance_settle", "سداد التأمينات للجهة"),
                ],
                max_length=32,
                verbose_name="الإجراء",
            ),
        ),
        migrations.RunPython(grant_insurance_settle, revoke_insurance_settle),
    ]
