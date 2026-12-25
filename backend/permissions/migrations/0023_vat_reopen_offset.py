"""صلاحية tax:vat_reopen_offset — فتح إقرار مقفل مقابل رصيد دائن.

الفتح إلغاء قرار محاسبي سبق الإقرار عنه (الحالة OFFSET + السبب + من قرره)،
فصلاحية مستقلة لا تُمنح تلقائيًا لحامل `tax:manage` ولا لحامل
`tax:vat_settle`. تُمنح هنا للأدوار المالية القائمة، لأن الشركات القائمة
لا تعيد بذر أدوارها بعد الترقية.

**توسيع العمود لا يُضيّق عند التراجع:** `action` كان `varchar(16)` و
`vat_reopen_offset` ١٧ حرفًا، فوسّعناه إلى ٣٢. لو عكسنا التضييق لكان
`migrate permissions 0022` يفشل حتمًا: `post_migrate` بعد التراجع يعيد بذر
`PER_MODULE_ACTIONS` — وهي تحمل الإجراء الجديد ما دام الكود منشورًا — فيصطدم
الـINSERT بالعمود الضيّق. فيبقى العمود ٣٢ عند التراجع (أوسع من النموذج،
وهذا لا يضرّ شيئًا) وترجع حالة النموذج إلى ١٦ وحدها. لذلك التوسيع `RunSQL`
عكسه noop، وتغيير الحالة منفصل عنه.
"""

from django.db import migrations, models

# admin و finance_manager وحدهما: كل محاسب مبذور عنده `tax:manage` أصلًا،
# فلو أخذ الفتح معه لصار الفصل شكليًا على مستوى الأدوار (قرار المالك ٢٠/١٢).
ROLE_CODES = ("admin", "finance_manager")


def grant_vat_reopen_offset(apps, schema_editor):
    Module = apps.get_model("modules", "Module")
    Permission = apps.get_model("permissions", "Permission")
    Role = apps.get_model("permissions", "Role")
    RolePermission = apps.get_model("permissions", "RolePermission")

    module = Module.objects.filter(code="tax").first()
    if module is None:
        return
    permission, _ = Permission.objects.get_or_create(module=module, action="vat_reopen_offset")
    for role in Role.objects.filter(code__in=ROLE_CODES):
        RolePermission.objects.get_or_create(role=role, permission=permission)


def revoke_vat_reopen_offset(apps, schema_editor):
    """التراجع يسحب المنح: حذف الصلاحية يُسقط RolePermission بالـcascade.

    الصف نفسه يعيد `post_migrate` بذره ما دام الإجراء معلنًا في
    `PER_MODULE_ACTIONS`، فيعود بلا منح — وهو المطلوب عند التراجع.
    """
    Permission = apps.get_model("permissions", "Permission")
    Permission.objects.filter(action="vat_reopen_offset").delete()


class Migration(migrations.Migration):
    dependencies = [
        ("permissions", "0022_alter_permission_action"),
        ("modules", "0001_initial"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            state_operations=[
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
                        ],
                        max_length=32,
                        verbose_name="الإجراء",
                    ),
                ),
            ],
            database_operations=[
                migrations.RunSQL(
                    sql="ALTER TABLE permissions_permission ALTER COLUMN action TYPE varchar(32);",
                    # لا تضييق عند التراجع — الشرح في ترويسة الملف.
                    reverse_sql=migrations.RunSQL.noop,
                ),
            ],
        ),
        migrations.RunPython(grant_vat_reopen_offset, revoke_vat_reopen_offset),
    ]
