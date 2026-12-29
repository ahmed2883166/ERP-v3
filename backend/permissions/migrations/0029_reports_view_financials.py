"""صلاحية reports:view_financials — لوحة المعلومات المالية (بند ١٦).

الدور «مشاهدة فقط» كان يقرأ /api/reports/dashboard-summary/ كاملًا (200)
لأن اللوحة كانت تعمل بصلاحية `reports:view` العامة، فيرى الخزينة والإيراد
والمصروف وصافي الشهر وأعمار العملاء.

الإصلاح في الخدمة يخص الشركات الجديدة؛ هذه الهجرة تنشئ الصلاحية وتمنحها
للأدوار المالية القائمة فعلًا (المحاسب، المحاسب الأول، المدير المالي،
ومدير النظام) كي لا يختفي الرقم عنهم بعد التحديث، ولا تمسّ «مشاهدة فقط»
ولا أي دور تشغيلي.
"""

from django.db import migrations

ROLE_CODES = ("admin", "accountant", "senior_accountant", "finance_manager")


def grant(apps, schema_editor):
    Module = apps.get_model("modules", "Module")
    Permission = apps.get_model("permissions", "Permission")
    Role = apps.get_model("permissions", "Role")
    RolePermission = apps.get_model("permissions", "RolePermission")

    module = Module.objects.filter(code="reports").first()
    if module is None:
        return
    permission, _ = Permission.objects.get_or_create(module=module, action="view_financials")
    for role in Role.objects.filter(code__in=ROLE_CODES):
        RolePermission.objects.get_or_create(role=role, permission=permission)


def noop(apps, schema_editor):
    """لا سحب عند التراجع: إزالة الصلاحية من دور قد تمحي قرارًا للمالك."""


class Migration(migrations.Migration):
    dependencies = [
        ("permissions", "0028_foreigntrade_staff_role"),
        ("modules", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(grant, noop),
    ]
