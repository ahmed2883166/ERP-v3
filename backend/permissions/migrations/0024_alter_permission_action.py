"""صلاحية approvals:approve_high — اعتماد خصم فوق حد المدير.

السياسة (بند مراجعة ٢٢/١٢): خصم يتجاوز الحد الأعلى في سياسة الخصم لا يعتمده
إلا حامل هذه الصلاحية، فصلًا لسلطة الاعتماد الكبير عن الاعتماد العادي.

**المنح (قرار المالك ٢٢/١٢):** admin وحده يأخذها تلقائيًا. سابقة ٠٠٢٣ منحت
`vat_reopen_offset` لـadmin وfinance_manager، لكن الخصم فوق حد المدير سلطة
أضيق: admin يوزّعها بعد ذلك على من يشاء. بلا هذا المنح كانت الميزة ستقف على
«مفيش حد يعتمد» في كل شركة قائمة.

الحقل `action` نص حر بطول ٣٢ منذ ٠٠٢٣، فالاختيار الجديد لا يحتاج توسيع عمود؛
هذا التغيير حالة فقط (choices) ليطابق النموذج ولا يبقى `makemigrations --check`
بفروق معلّقة.
"""

from django.db import migrations, models

ROLE_CODES = ("admin",)


def grant_approve_high(apps, schema_editor):
    Module = apps.get_model("modules", "Module")
    Permission = apps.get_model("permissions", "Permission")
    Role = apps.get_model("permissions", "Role")
    RolePermission = apps.get_model("permissions", "RolePermission")

    module = Module.objects.filter(code="approvals").first()
    if module is None:
        return
    permission, _ = Permission.objects.get_or_create(module=module, action="approve_high")
    for role in Role.objects.filter(code__in=ROLE_CODES):
        RolePermission.objects.get_or_create(role=role, permission=permission)


def revoke_approve_high(apps, schema_editor):
    """التراجع يسحب المنح: حذف الصلاحية يُسقط RolePermission بالـcascade.

    الصف نفسه يعيد `post_migrate` بذره ما دام الإجراء معلنًا في
    `PER_MODULE_ACTIONS`، فيعود بلا منح — وهو المطلوب عند التراجع.
    """
    Permission = apps.get_model("permissions", "Permission")
    Permission.objects.filter(action="approve_high").delete()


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
                    ("approve_high", "اعتماد فوق حد المدير"),
                    ("manage", "إدارة"),
                    ("branch_all", "كل الفروع (branch:all)"),
                    ("view_payroll", "عرض بيانات الرواتب"),
                    ("view_cost", "عرض التكلفة والقيمة"),
                    ("download", "تحميل نسخة"),
                    ("restore", "استعادة نسخة"),
                    ("vat_reopen_offset", "فتح إقرار مقاصة"),
                ],
                max_length=32,
                verbose_name="الإجراء",
            ),
        ),
        migrations.RunPython(grant_approve_high, revoke_approve_high),
    ]
