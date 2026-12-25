# ب33 (بند ٥١): دور افتراضي «موظف تجارة خارجية» للشركات القائمة.
#
# البذرة في permissions.services.DEFAULT_ROLES / DEFAULT_ROLE_PERMISSIONS تغطي
# الشركات الجديدة فقط (seed_default_roles عند الإنشاء). كاشير وأمين المخزن
# والموظف الطبي وصلوا للشركات القائمة بهجرة 0025، وهذا الدور يمشي وراهم:
#   • لا ننشئ الدور إن كان في الشركة دور بالكود نفسه — وجوده يعني أن المالك
#     بناه بنفسه، وصلاحياته قراره لا قرارنا.
#   • لا نحذف ولا نسحب أي صلاحية من أي دور.
#   • التكرار بلا أثر (idempotent)، والعكس لا يمنح شيئًا: حذف القالب قرار
#     صريح من شاشة الأدوار، لا أثر جانبي لتراجع هجرة.
#
# الأزواج منسوخة هنا عمدًا (لا مستوردة من services): الهجرة تسجّل ما نُفِّذ
# فعلًا، وتعديل البذرة لاحقًا لا يجوز أن يغيّر ما فعلته هجرة قديمة.
from django.db import migrations

ROLE = (
    "foreigntrade_staff",
    "موظف تجارة خارجية",
    "الاستيراد والتصدير: الشحنات والتكاليف الواقعة والجمارك والاعتمادات المستندية — "
    "إنشاء وتعديل وترحيل، بلا عكس ولا حذف ولا اعتماد ولا صلاحية مالية على الذمة.",
    [
        ("core", "view"),
        ("partners", "view"),
        ("partners", "create"),
        ("partners", "edit"),
        ("retail", "view"),
        ("purchasing", "view"),
        ("foreigntrade", "view"),
        ("foreigntrade", "create"),
        ("foreigntrade", "edit"),
        ("foreigntrade", "post"),
        ("printing", "view"),
        ("attachments", "view"),
        ("attachments", "create"),
    ],
)


def seed_foreigntrade_role(apps, schema_editor):
    Company = apps.get_model("core", "Company")
    Permission = apps.get_model("permissions", "Permission")
    Role = apps.get_model("permissions", "Role")
    RolePermission = apps.get_model("permissions", "RolePermission")

    code, name_ar, description, pairs = ROLE
    permissions = {(p.module.code, p.action): p for p in Permission.objects.select_related("module")}
    if not permissions:
        # قاعدة بلا بذرة صلاحيات: القالب بلا صلاحيات أسوأ من غيابه.
        return
    wanted = [permissions[pair] for pair in pairs if pair in permissions]
    for company in Company.objects.all():
        if Role.objects.filter(company=company, code=code).exists():
            continue
        role = Role.objects.create(
            company=company,
            code=code,
            name_ar=name_ar,
            description=description,
            is_default=True,
        )
        RolePermission.objects.bulk_create(
            [RolePermission(role=role, permission=permission) for permission in wanted],
            ignore_conflicts=True,
        )


class Migration(migrations.Migration):
    dependencies = [
        ("permissions", "0027_revoke_viewer_audit_view"),
        ("core", "0001_initial"),
    ]

    operations = [
        # العكس noop: الهجرة تكتب فقط، والرجوع لا يمسح دورًا قد يكون المالك
        # بناه أو عدّله بعدها — مفيش طريقة نعرف بيها صفوف الهجرة وحدها.
        migrations.RunPython(seed_foreigntrade_role, migrations.RunPython.noop),
    ]
