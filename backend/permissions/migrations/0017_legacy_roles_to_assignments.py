"""هجرة: دور المستخدم المخزّن في الحقل القديم يصبح إسناد دور صريحًا.

الخلفية: قبل جدول الأدوار كان `User.role` هو مصدر الصلاحيات. بقي احتياطي
في `permissions.services._legacy_permissions` يمنح المستخدم بلا إسناد
صلاحيات الدور المكتوب في الحقل — قناة صلاحيات ثانية غير ظاهرة في شاشة
الأدوار، وسحب الدور من المستخدم لا يلغيها ما دام الحقل كما هو.

هذه الهجرة تنقل الحقل إلى إسناد صريح بنفس الدور وبنفس الفرع، فتكون
الصلاحيات الفعلية كما هي بالحرف (لا فقدان وصول)، وبعدها يُزال الاحتياطي.

الحالات المستثناة (لا تغيير في صلاحياتها):
- مستخدم بلا شركة: الاحتياطي لا يعمل له أصلًا.
- مشرف عام: صلاحياته من is_superuser لا من الحقل.
- مستخدم له إسناد داخل شركته بالفعل: الاحتياطي لا يعمل له.
- حقل دور غير معروف أو فارغ: الاحتياطي كان يعطي مجموعة فارغة.
- شركة بلا صف دور بهذا الكود: لا يوجد ما يُسند إليه (نادرة: شركة أُنشئت
  بلا بذر الأدوار) — تبقى كما هي ويُبلغ عنها في تقرير الهجرة.
"""

from django.db import migrations

# أكواد الأدوار القديمة كما هي في الحقل — مثبّتة هنا عمدًا حتى لا تتغير
# الهجرة إذا تغيّر كود الخدمات لاحقًا.
LEGACY_ROLE_CODES = ("admin", "accountant", "hr", "sales", "viewer")


def legacy_roles_to_assignments(apps, schema_editor):
    User = apps.get_model("core", "User")
    Role = apps.get_model("permissions", "Role")
    UserRole = apps.get_model("permissions", "UserRole")

    users = (
        User.objects.filter(company__isnull=False, role__in=LEGACY_ROLE_CODES)
        .exclude(is_superuser=True)
        .only("id", "company_id", "branch_id", "role")
    )
    for user in users.iterator():
        if UserRole.objects.filter(user_id=user.id, company_id=user.company_id).exists():
            continue
        role = Role.objects.filter(company_id=user.company_id, code=user.role).first()
        if role is None:
            continue
        UserRole.objects.get_or_create(
            user_id=user.id,
            role_id=role.id,
            company_id=user.company_id,
            branch_id=user.branch_id,
        )


class Migration(migrations.Migration):
    # تعتمد على هجرة 0016 (إزالة صلاحية من دور) لأنها آخر هجرة في
    # التطبيق: الاعتماد على 0015 كان يخلق فرعين متوازيين في الرسم
    # (0016 و0017) فيرفض Django التشغيل. تُطبَّق بعد باتش البذر.
    dependencies = [
        ("permissions", "0016_rolepermissionremoval"),
    ]

    operations = [
        # عكس الهجرة لا يحذف الإسنادات: حذفها يعيد المستخدم إلى حقل قديم
        # صار بلا أثر بعد إزالة الاحتياطي، أي فقدان وصول صامت.
        migrations.RunPython(legacy_roles_to_assignments, migrations.RunPython.noop),
    ]
