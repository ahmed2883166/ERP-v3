# قوالب الأدوار الجاهزة (بند ٧ في قائمة تحسينات البيع — أحمد، ٢٢ ديسمبر ٢٠٢٦):
# «بدل ما تعمل دور من الصفر وتعلّم عليه صلاحية صلاحية، البرنامج يديك أدوار
# جاهزة بصلاحياتها ... تختار الموظف وتحطّه في الدور، ويشتغل على طول».
#
# البذرة في permissions.services.DEFAULT_ROLES / DEFAULT_ROLE_PERMISSIONS تغطي
# الشركات الجديدة فقط (seed_default_roles عند الإنشاء). هذه الهجرة تنشئ القوالب
# الأربعة الجديدة في الشركات القائمة — بلا لمس دور مخصص ولا دور افتراضي قائم:
#   • لا ننشئ الدور إن كان في الشركة دور بالكود نفسه (مخصص أو افتراضي) — وجوده
#     يعني أن المالك سبق أن بنى دوره، وصلاحياته قراره لا قرارنا.
#   • لا نحذف ولا نسحب أي صلاحية من أي دور.
#   • التكرار بلا أثر (idempotent)، والعكس لا يمنح شيئًا: حذف قالب قرار صريح من
#     شاشة الأدوار، لا أثر جانبي لتراجع هجرة.
#
# الأزواج منسوخة هنا عمدًا (لا مستوردة من services): الهجرة تسجّل ما نُفِّذ فعلًا،
# وتعديل البذرة لاحقًا لا يجوز أن يغيّر ما فعلته هجرة قديمة.
from django.db import migrations

# (الكود، الاسم، الوصف، [(موديول، إجراء), ...])
ROLE_TEMPLATES = [
    (
        "senior_accountant",
        "محاسب أول",
        "صلاحيات المحاسب كلها + فتح إقرار قيمة مضافة مقفل مقابل رصيد دائن — بلا حذف ولا إدارة.",
        [
            ("core", "view"),
            ("accounting", "view"),
            ("accounting", "create"),
            ("accounting", "edit"),
            ("accounting", "post"),
            ("accounting", "reverse"),
            ("accounting", "approve"),
            ("treasury", "view"),
            ("treasury", "create"),
            ("treasury", "edit"),
            ("treasury", "post"),
            ("partners", "view"),
            ("partners", "create"),
            ("partners", "edit"),
            ("retail", "view"),
            ("retail", "view_cost"),
            ("retail", "approve"),
            ("purchasing", "view"),
            ("purchasing", "create"),
            ("purchasing", "edit"),
            ("purchasing", "post"),
            ("purchasing", "reverse"),
            ("purchasing", "approve"),
            ("hr", "view"),
            ("contracting", "view"),
            ("contracting", "create"),
            ("contracting", "edit"),
            ("contracting", "post"),
            ("contracting", "reverse"),
            ("contracting", "approve"),
            ("assets", "view"),
            ("assets", "create"),
            ("assets", "edit"),
            ("assets", "post"),
            ("assets", "reverse"),
            ("assets", "approve"),
            ("custody", "view"),
            ("custody", "create"),
            ("custody", "edit"),
            ("custody", "post"),
            ("custody", "reverse"),
            ("accruals", "view"),
            ("accruals", "create"),
            ("accruals", "edit"),
            ("accruals", "post"),
            ("accruals", "reverse"),
            ("cost_centers", "view"),
            ("cost_centers", "create"),
            ("cost_centers", "edit"),
            ("audit", "view"),
            ("reconciliation", "view"),
            ("reconciliation", "create"),
            ("reconciliation", "edit"),
            ("reconciliation", "post"),
            ("cheques", "view"),
            ("cheques", "create"),
            ("cheques", "edit"),
            ("cheques", "post"),
            ("cheques", "reverse"),
            ("printing", "view"),
            ("printing", "manage"),
            ("alerts", "view"),
            ("alerts", "manage"),
            ("notifications", "view"),
            ("currency", "view"),
            ("budgets", "view"),
            ("budgets", "override"),
            ("tax", "view"),
            ("tax", "manage"),
            ("price_lists", "view"),
            ("price_lists", "create"),
            ("price_lists", "edit"),
            ("attachments", "view"),
            ("attachments", "create"),
            ("petty_cash", "view"),
            ("petty_cash", "create"),
            ("petty_cash", "edit"),
            ("petty_cash", "post"),
            ("petty_cash", "reverse"),
            ("cash_commitments", "view"),
            ("cash_commitments", "create"),
            ("cash_commitments", "edit"),
            ("cash_commitments", "post"),
            ("cash_commitments", "reverse"),
            ("procurement", "view"),
            ("procurement", "create"),
            ("procurement", "edit"),
            ("procurement", "post"),
            ("procurement", "reverse"),
            ("procurement", "approve"),
            ("warehouses", "view"),
            ("warehouses", "create"),
            ("warehouses", "edit"),
            ("warehouses", "post"),
            ("approvals", "view"),
            ("approvals", "create"),
            ("approvals", "edit"),
            ("approvals", "approve"),
            ("import_export", "view"),
            ("import_export", "create"),
            ("reports", "view"),
            ("permissions", "view"),
            ("tax", "vat_reopen_offset"),
        ],
    ),
    (
        "cashier",
        "كاشير",
        "نقطة البيع: بيع وترحيل فواتير وإقفال الوردية وإضافة عميل، بلا عكس ولا حذف ولا اعتماد، وبلا رؤية التكلفة أو التقارير المالية.",
        [
            ("core", "view"),
            ("accounting", "view"),
            ("treasury", "view"),
            ("partners", "view"),
            ("partners", "create"),
            ("retail", "view"),
            ("retail", "create"),
            ("retail", "post"),
            ("restaurant", "view"),
            ("restaurant", "create"),
            ("restaurant", "edit"),
            ("price_lists", "view"),
            ("printing", "view"),
            ("attachments", "view"),
            ("attachments", "create"),
        ],
    ),
    (
        "storekeeper",
        "أمين مخزن",
        "المخزون: استلام وصرف وتحويل وجرد وحركات المخزن — بلا اعتماد جرد ولا عكس ولا رؤية التكلفة ولا ترحيل مشتريات.",
        [
            ("core", "view"),
            ("partners", "view"),
            ("retail", "view"),
            ("retail", "create"),
            ("retail", "edit"),
            ("retail", "post"),
            ("warehouses", "view"),
            ("warehouses", "create"),
            ("warehouses", "edit"),
            ("warehouses", "post"),
            ("purchasing", "view"),
            ("purchasing", "create"),
            ("printing", "view"),
            ("attachments", "view"),
            ("attachments", "create"),
            ("reports", "view"),
        ],
    ),
    (
        "medical_staff",
        "موظف طبي",
        "العيادة: المرضى والمواعيد والزيارات وصرف الروشتة — بلا عكس ولا حذف ولا اعتماد.",
        [
            ("core", "view"),
            ("partners", "view"),
            ("partners", "create"),
            ("retail", "view"),
            ("medical", "view"),
            ("medical", "create"),
            ("medical", "edit"),
            ("medical", "post"),
            ("printing", "view"),
            ("attachments", "view"),
            ("attachments", "create"),
        ],
    ),
]


def seed_role_templates(apps, schema_editor):
    Company = apps.get_model("core", "Company")
    Permission = apps.get_model("permissions", "Permission")
    Role = apps.get_model("permissions", "Role")
    RolePermission = apps.get_model("permissions", "RolePermission")

    # خريطة (موديول، إجراء) → صف الصلاحية، مرة واحدة لكل الهجرة.
    permissions = {(p.module.code, p.action): p for p in Permission.objects.select_related("module")}
    if not permissions:
        # قاعدة بلا بذرة صلاحيات: لا شيء نمنحه، والقالب بلا صلاحيات أسوأ من غيابه.
        return

    for company in Company.objects.all():
        for code, name_ar, description, pairs in ROLE_TEMPLATES:
            if Role.objects.filter(company=company, code=code).exists():
                continue
            role = Role.objects.create(
                company=company,
                code=code,
                name_ar=name_ar,
                description=description,
                is_default=True,
            )
            wanted = [permissions[pair] for pair in pairs if pair in permissions]
            RolePermission.objects.bulk_create(
                [RolePermission(role=role, permission=permission) for permission in wanted],
                ignore_conflicts=True,
            )


class Migration(migrations.Migration):
    dependencies = [
        ("permissions", "0024_alter_permission_action"),
        ("core", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(seed_role_templates, migrations.RunPython.noop),
    ]
