# دور المحاسب الافتراضي «بلا حذف ولا إدارة» لكن البذرة كانت تمنحه
# delete في price_lists/attachments/petty_cash/cash_commitments/
# procurement/warehouses/approvals. البذرة صُححت، وهذه الهجرة تزيل
# المنح القديمة من أدوار محاسب افتراضية قائمة، وتحذف إسنادات أدوار
# عابرة لحدود الشركة (دور/مستخدم/فرع من شركة غير شركة الإسناد).
from django.db import migrations
from django.db.models import F, Q

DELETE_MODULES = [
    "price_lists",
    "attachments",
    "petty_cash",
    "cash_commitments",
    "procurement",
    "warehouses",
    "approvals",
]


def fix_accountant_and_assignments(apps, schema_editor):
    Role = apps.get_model("permissions", "Role")
    RolePermission = apps.get_model("permissions", "RolePermission")
    UserRole = apps.get_model("permissions", "UserRole")
    accountant_ids = Role.objects.filter(code="accountant", is_default=True).values_list("pk", flat=True)
    RolePermission.objects.filter(
        role_id__in=accountant_ids,
        permission__action="delete",
        permission__module__code__in=DELETE_MODULES,
    ).delete()
    UserRole.objects.filter(
        ~Q(role__company=F("company"))
        | ~Q(user__company=F("company"))
        | (Q(branch__isnull=False) & ~Q(branch__company=F("company")))
    ).delete()


class Migration(migrations.Migration):
    dependencies = [("permissions", "0011_warehouses_post_permission")]
    operations = [migrations.RunPython(fix_accountant_and_assignments, migrations.RunPython.noop)]
