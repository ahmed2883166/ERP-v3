"""صلاحية retail:view_cost — إنشاؤها ومنحها للأدوار المالية القائمة.

القرار (١٨/١٢/٢٠٢٦): رؤية متوسط التكلفة وقيمة المخزون للمدير والمحاسب
والمدير المالي فقط. الصلاحية تُزرع هنا لأن `seed_permissions` تعمل بعد
الهجرة، ولأن الشركات القائمة لا تعيد بذر أدوارها تلقائيًا — فبلا هذه
الهجرة يختفي رقم التكلفة عن المحاسبين الحاليين بعد التحديث.
"""

from django.db import migrations

ROLE_CODES = ("admin", "accountant", "finance_manager")


def grant_view_cost(apps, schema_editor):
    Module = apps.get_model("modules", "Module")
    Permission = apps.get_model("permissions", "Permission")
    Role = apps.get_model("permissions", "Role")
    RolePermission = apps.get_model("permissions", "RolePermission")

    module = Module.objects.filter(code="retail").first()
    if module is None:
        return
    permission, _ = Permission.objects.get_or_create(module=module, action="view_cost")
    for role in Role.objects.filter(code__in=ROLE_CODES):
        RolePermission.objects.get_or_create(role=role, permission=permission)


def noop(apps, schema_editor):
    """لا حذف للصلاحية عند التراجع: إزالتها من الأدوار قد تمحي قرارًا للمالك."""


class Migration(migrations.Migration):
    dependencies = [
        ("permissions", "0020_remove_modules_manage"),
        ("modules", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(grant_view_cost, noop),
    ]
