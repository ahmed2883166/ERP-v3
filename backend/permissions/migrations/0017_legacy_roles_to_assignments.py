"""هجرة: دور المستخدم المخزّن في الحقل القديم يصبح إسناد دور صريحًا.

الخلفية: قبل جدول الأدوار كان `User.role` هو مصدر الصلاحيات. بقي احتياطي
في `permissions.services._legacy_permissions` يمنح المستخدم بلا إسناد
صلاحيات الدور المكتوب في الحقل — قناة صلاحيات ثانية غير ظاهرة في شاشة
الأدوار، وسحب الدور من المستخدم لا يلغيها ما دام الحقل كما هو.

هذه الهجرة تنقل الحقل إلى إسناد صريح بنفس الدور وبنفس الفرع، وتنشئ صف
الدور الناقص إن لم يكن مزروعًا في الشركة، فتكون الصلاحيات الفعلية كما هي
بالحرف (لا فقدان وصول)، وبعدها يُزال الاحتياطي.

نطاق التغطية = كل الأكواد التي كان الاحتياطي يخدمها فعلًا
(`permissions.services._LEGACY_ROLE_CODES`): مفاتيح خريطة الصلاحيات
الافتراضية (accountant, hr, sales, finance_manager) مع admin وviewer.

الحالات المستثناة (لا تغيير في صلاحياتها):
- مستخدم بلا شركة: الاحتياطي لا يعمل له أصلًا.
- مشرف عام: صلاحياته من is_superuser لا من الحقل.
- مستخدم له إسناد داخل شركته بالفعل: الاحتياطي لا يعمل له.
- حقل دور فارغ أو كود غير معروف: الاحتياطي كان يعطي مجموعة فارغة.

في نهاية الهجرة يُفحص الناتج: أي مستخدم يبقى بحقل دور وبلا إسناد داخل
شركته يُطبع تحذير بمعرّفه (لا يوجد بعد التغطية أعلاه، والفحص شبكة أمان).
"""

from django.db import migrations

# أكواد الأدوار كما كانت في الحقل — مثبّتة هنا عمدًا حتى لا تتغير الهجرة
# إذا تغيّر كود الخدمات لاحقًا.
LEGACY_ROLE_CODES = ("admin", "accountant", "finance_manager", "hr", "sales", "viewer")

ROLE_NAMES = {
    "admin": "مدير النظام",
    "accountant": "محاسب",
    "finance_manager": "مدير مالي",
    "hr": "موارد بشرية",
    "sales": "مبيعات",
    "viewer": "مشاهدة فقط",
}

# نسخة مجمّدة من خريطة الصلاحيات الافتراضية وقت كتابة الهجرة.
DEFAULT_ROLE_PERMISSIONS = {
    "accountant": (
        "accounting:approve",
        "accounting:create",
        "accounting:edit",
        "accounting:post",
        "accounting:reverse",
        "accounting:view",
        "accruals:create",
        "accruals:edit",
        "accruals:post",
        "accruals:reverse",
        "accruals:view",
        "alerts:manage",
        "alerts:view",
        "approvals:approve",
        "approvals:create",
        "approvals:edit",
        "approvals:view",
        "assets:approve",
        "assets:create",
        "assets:edit",
        "assets:post",
        "assets:reverse",
        "assets:view",
        "attachments:create",
        "attachments:view",
        "audit:view",
        "budgets:view",
        "cash_commitments:create",
        "cash_commitments:edit",
        "cash_commitments:post",
        "cash_commitments:reverse",
        "cash_commitments:view",
        "cheques:create",
        "cheques:edit",
        "cheques:post",
        "cheques:reverse",
        "cheques:view",
        "contracting:approve",
        "contracting:create",
        "contracting:edit",
        "contracting:post",
        "contracting:reverse",
        "contracting:view",
        "core:view",
        "cost_centers:create",
        "cost_centers:edit",
        "cost_centers:view",
        "currency:view",
        "custody:create",
        "custody:edit",
        "custody:post",
        "custody:reverse",
        "custody:view",
        "hr:view",
        "import_export:create",
        "import_export:view",
        "notifications:view",
        "partners:create",
        "partners:edit",
        "partners:view",
        "permissions:view",
        "petty_cash:create",
        "petty_cash:edit",
        "petty_cash:post",
        "petty_cash:reverse",
        "petty_cash:view",
        "price_lists:create",
        "price_lists:edit",
        "price_lists:view",
        "printing:manage",
        "printing:view",
        "procurement:approve",
        "procurement:create",
        "procurement:edit",
        "procurement:post",
        "procurement:reverse",
        "procurement:view",
        "purchasing:approve",
        "purchasing:create",
        "purchasing:edit",
        "purchasing:post",
        "purchasing:reverse",
        "purchasing:view",
        "reconciliation:create",
        "reconciliation:edit",
        "reconciliation:post",
        "reconciliation:view",
        "reports:view",
        "retail:approve",
        "retail:view",
        "tax:manage",
        "tax:view",
        "treasury:create",
        "treasury:edit",
        "treasury:post",
        "treasury:view",
        "warehouses:create",
        "warehouses:edit",
        "warehouses:post",
        "warehouses:view",
    ),
    "finance_manager": (
        "accounting:view",
        "accruals:view",
        "alerts:view",
        "approvals:view",
        "assets:view",
        "attachments:view",
        "audit:view",
        "budgets:view",
        "cash_commitments:view",
        "cheques:view",
        "contracting:view",
        "core:view",
        "cost_centers:view",
        "currency:view",
        "custody:view",
        "hr:view",
        "import_export:view",
        "notifications:view",
        "partners:view",
        "permissions:view",
        "petty_cash:view",
        "price_lists:view",
        "printing:view",
        "procurement:view",
        "purchasing:view",
        "reconciliation:view",
        "reports:view",
        "reports:view_payroll",
        "retail:view",
        "tax:view",
        "treasury:view",
        "warehouses:view",
    ),
    "hr": (
        "accounting:view",
        "core:view",
        "hr:approve",
        "hr:create",
        "hr:edit",
        "hr:post",
        "hr:view",
        "import_export:create",
        "import_export:view",
        "partners:view",
        "reports:view",
        "treasury:view",
    ),
    "sales": (
        "accounting:view",
        "attachments:create",
        "attachments:view",
        "core:view",
        "import_export:create",
        "import_export:view",
        "logistics:create",
        "logistics:edit",
        "logistics:post",
        "logistics:view",
        "partners:create",
        "partners:view",
        "price_lists:view",
        "purchasing:view",
        "reports:view",
        "retail:create",
        "retail:edit",
        "retail:post",
        "retail:view",
        "services:create",
        "services:edit",
        "services:post",
        "services:view",
        "treasury:view",
    ),
}


def _pairs(code):
    return [tuple(entry.split(":", 1)) for entry in DEFAULT_ROLE_PERMISSIONS.get(code, ())]


def _ensure_role(apps, company_id, code):
    """صف الدور المطلوب؛ يُنشأ بصلاحياته الافتراضية إن لم يكن مزروعًا.

    شركة أُنشئت بلا بذر أدوار كان مستخدمها يسقط بلا إسناد بعد إزالة
    الاحتياطي، أي فقدان وصول صامت. فتُنشأ الأدوار الافتراضية الناقصة هنا
    بنفس الصلاحيات التي كان الاحتياطي يمنحها.
    """
    Role = apps.get_model("permissions", "Role")
    RolePermission = apps.get_model("permissions", "RolePermission")
    Permission = apps.get_model("permissions", "Permission")

    role = Role.objects.filter(company_id=company_id, code=code).first()
    if role is not None:
        return role

    role = Role.objects.create(
        company_id=company_id,
        code=code,
        name_ar=ROLE_NAMES.get(code, code),
        is_default=True,
    )
    if code == "admin":
        permissions = list(Permission.objects.all())
    elif code == "viewer":
        permissions = list(Permission.objects.filter(action="view"))
    else:
        permissions = []
        for module_code, action in _pairs(code):
            permission = Permission.objects.filter(module__code=module_code, action=action).first()
            if permission is not None:
                permissions.append(permission)
    for permission in permissions:
        RolePermission.objects.get_or_create(role_id=role.id, permission_id=permission.id)
    return role


def legacy_roles_to_assignments(apps, schema_editor):
    User = apps.get_model("core", "User")
    UserRole = apps.get_model("permissions", "UserRole")

    users = (
        User.objects.filter(company__isnull=False, role__in=LEGACY_ROLE_CODES)
        .exclude(is_superuser=True)
        .only("id", "company_id", "branch_id", "role")
    )
    for user in users.iterator():
        if UserRole.objects.filter(user_id=user.id, company_id=user.company_id).exists():
            continue
        role = _ensure_role(apps, user.company_id, user.role)
        UserRole.objects.get_or_create(
            user_id=user.id,
            role_id=role.id,
            company_id=user.company_id,
            branch_id=user.branch_id,
        )

    # شبكة أمان: لا يبقى مستخدم بحقل دور وبلا إسناد داخل شركته.
    remaining = [
        user_id
        for user_id, company_id in User.objects.filter(company__isnull=False, role__in=LEGACY_ROLE_CODES)
        .exclude(is_superuser=True)
        .values_list("id", "company_id")
        if not UserRole.objects.filter(user_id=user_id, company_id=company_id).exists()
    ]
    if remaining:
        print("هجرة 0017: تحذير — مستخدمون بحقل دور وبلا إسناد بعد الترحيل: " + ", ".join(str(pk) for pk in remaining))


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
