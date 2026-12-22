"""دورا «كاشير» و«موظف طبي» الافتراضيان للشركات القائمة (بند 40).

`seed_default_roles` يزرعهما للشركات الجديدة، لكن الشركات القائمة لا تعيد
بذر أدوارها بعد الترقية — فتُنشأ هنا بنفس الصلاحيات. الصلاحيات المطلوبة
تُقرأ من صفوف `Permission` القائمة؛ أي (موديول، إجراء) غير مبذور يُتخطى
بلا فشل.
"""

from django.db import migrations

ROLE_SPECS = {
    "cashier": (
        "كاشير",
        "نقطة البيع والتحصيل: إنشاء فواتير البيع وترحيلها وقبض الخزينة — بلا تعديل سعر ولا عكس ولا حذف "
        "ولا تقارير مالية.",
        [
            ("core", "view"),
            ("partners", "view"),
            ("retail", "view"),
            ("retail", "create"),
            ("retail", "post"),
            ("treasury", "view"),
            ("treasury", "create"),
            ("cheques", "view"),
            ("cheques", "create"),
            ("printing", "view"),
        ],
    ),
    "medical_staff": (
        "موظف طبي",
        "المرضى والمواعيد والزيارات والروشتات وصرفها — بلا اعتماد مطالبات التأمين ولا تقارير مالية.",
        [
            ("core", "view"),
            ("partners", "view"),
            ("medical", "view"),
            ("medical", "create"),
            ("medical", "edit"),
            ("medical", "post"),
            ("warehouses", "view"),
            ("printing", "view"),
        ],
    ),
}


def seed_operational_roles(apps, schema_editor):
    Company = apps.get_model("core", "Company")
    Permission = apps.get_model("permissions", "Permission")
    Role = apps.get_model("permissions", "Role")
    RolePermission = apps.get_model("permissions", "RolePermission")

    for company in Company.objects.all():
        for code, (name_ar, description, pairs) in ROLE_SPECS.items():
            role, _ = Role.objects.get_or_create(
                company=company,
                code=code,
                defaults={"name_ar": name_ar, "description": description, "is_default": True},
            )
            for module_code, action in pairs:
                permission = Permission.objects.filter(module__code=module_code, action=action).first()
                if permission is None:
                    continue
                RolePermission.objects.get_or_create(role=role, permission=permission)


def drop_operational_roles(apps, schema_editor):
    Role = apps.get_model("permissions", "Role")
    Role.objects.filter(code__in=list(ROLE_SPECS), is_default=True).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("permissions", "0025_viewer_without_audit_log"),
    ]

    operations = [
        migrations.RunPython(seed_operational_roles, drop_operational_roles),
    ]
