"""هجرة: إسنادات الأدوار التي تحمل core:branch_all تصبح على مستوى الشركة.

الخلفية (M-029): core:branch_all صلاحية تعمل على الشركة كلها — صاحبها
غير مقيّد بفرع، وكل أدواره تُحتسب في أي فرع. فإسناد دور يحملها على فرع
واحد كان يوهم بقيد غير موجود: الإسناد يقول «فرع كذا» والصلاحية تعمل على
الشركة كلها.

بعد الإصلاح يرفض مسار المستخدم هذا الإسناد (permissions.services.
assert_branch_all_assignment_company_wide). هذه الهجرة تنظّف الإسنادات
القائمة: كل إسناد لدور يحمل core:branch_all ويشير إلى فرع يُنقل إلى
مستوى الشركة (branch = NULL).

النطاق الفعلي لا يتغير بالحرف: هؤلاء المستخدمون كانوا يقرأون ويكتبون في
كل الفروع أصلًا بسبب الاستثناء نفسه، فما من أحد يفقد وصولًا. وإذا كان
للمستخدم الإسناد نفسه على مستوى الشركة مسبقًا، يُحذف الإسناد الفرعي
المكرر (القيد الفريد يمنع وجود الاثنين معًا بعد النقل).
"""

from django.db import migrations


def forwards(apps, schema_editor):
    """نقل إسنادات الأدوار الحاملة لـcore:branch_all إلى مستوى الشركة."""
    UserRole = apps.get_model("permissions", "UserRole")
    RolePermission = apps.get_model("permissions", "RolePermission")

    branch_all_role_ids = set(
        RolePermission.objects.filter(
            permission__module__code="core",
            permission__action="branch_all",
        ).values_list("role_id", flat=True)
    )
    if not branch_all_role_ids:
        return

    rows = UserRole.objects.filter(role_id__in=branch_all_role_ids, branch__isnull=False)
    for row in rows.iterator():
        company_wide_exists = UserRole.objects.filter(
            user_id=row.user_id,
            role_id=row.role_id,
            company_id=row.company_id,
            branch__isnull=True,
        ).exists()
        if company_wide_exists:
            # إسناد عام موجود بالفعل: الفرعي تكرار لنفس النطاق.
            row.delete()
            continue
        row.branch_id = None
        row.save(update_fields=["branch"])


def backwards(apps, schema_editor):
    """بلا رجوع: إعادة الإسناد إلى فرع تُحيي الحالة الموهمة نفسها.

    الفرع الأصلي غير مسجّل بعد النقل، واختيار فرع اعتباطي يغيّر نطاق
    المستخدم بصمت — فالتراجع يدوي بقرار من مدير الشركة.
    """


class Migration(migrations.Migration):
    dependencies = [
        ("permissions", "0020_remove_modules_manage"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
