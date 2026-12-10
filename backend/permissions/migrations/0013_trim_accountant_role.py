# تقليم دور المحاسب الافتراضي: كان يمنح صلاحيات تشغيلية لا تخصّه —
# الموارد البشرية (إنشاء/تعديل/ترحيل/عكس/اعتماد)، وإدارة العملة والموازنات،
# وكل صلاحيات الطبي والنقل والخدمات. البذرة صُححت في
# permissions.services.DEFAULT_ROLE_PERMISSIONS، وهذه الهجرة تطبّق التقليم
# نفسه على أدوار محاسب افتراضية قائمة، فلا تبقى الشركات القائمة على منح
# أوسع مما تقرره البذرة.
#
# نطاق الهجرة: الأدوار الافتراضية فقط (code="accountant" وis_default=True)،
# وللأزواج المحذوفة وحدها. دور مخصص بناه العميل لا تُمسّ صلاحياته، ودور
# محاسب افتراضي عدّله العميل ليمنح نفسه إحدى هذه الصلاحيات صراحةً تُزال
# أيضًا — وهي المقصودة بالتقليم. العكس يعيد منح الأزواج نفسها.
from django.db import migrations

# (موديول، إجراء) — الأزواج التي أُزيلت من دور المحاسب الافتراضي.
TRIMMED_PAIRS = [
    ("hr", "create"),
    ("hr", "edit"),
    ("hr", "post"),
    ("hr", "reverse"),
    ("hr", "approve"),
    ("currency", "manage"),
    ("budgets", "manage"),
    ("medical", "view"),
    ("medical", "create"),
    ("medical", "edit"),
    ("medical", "post"),
    ("medical", "reverse"),
    ("medical", "approve"),
    ("services", "view"),
    ("services", "create"),
    ("services", "edit"),
    ("services", "post"),
    ("logistics", "view"),
    ("logistics", "create"),
    ("logistics", "edit"),
    ("logistics", "post"),
    ("logistics", "reverse"),
    ("logistics", "approve"),
]


def _default_accountant_roles(apps):
    Role = apps.get_model("permissions", "Role")
    return Role.objects.filter(code="accountant", is_default=True)


def trim_accountant_roles(apps, schema_editor):
    RolePermission = apps.get_model("permissions", "RolePermission")
    role_ids = list(_default_accountant_roles(apps).values_list("pk", flat=True))
    if not role_ids:
        return
    for module_code, action in TRIMMED_PAIRS:
        RolePermission.objects.filter(
            role_id__in=role_ids,
            permission__module__code=module_code,
            permission__action=action,
        ).delete()


def restore_accountant_roles(apps, schema_editor):
    Permission = apps.get_model("permissions", "Permission")
    RolePermission = apps.get_model("permissions", "RolePermission")
    for role in _default_accountant_roles(apps):
        for module_code, action in TRIMMED_PAIRS:
            permission = Permission.objects.filter(module__code=module_code, action=action).first()
            if permission is not None:
                RolePermission.objects.get_or_create(role=role, permission=permission)


class Migration(migrations.Migration):
    dependencies = [("permissions", "0012_accountant_no_delete")]
    operations = [migrations.RunPython(trim_accountant_roles, restore_accountant_roles)]
