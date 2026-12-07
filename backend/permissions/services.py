"""خدمات الصلاحيات: البذرة، الأدوار الافتراضية، والتحقق من الصلاحية.

القاعدة: المستخدم يملك صلاحية (موديول:إجراء) إذا كان أحد أدواره في الشركة
يملكها. المشرف العام (superuser) يملك كل شيء. وإن لم تُسند أدوار بعد،
يُستخدم حقل User.role القديم كاحتياطي بنفس خريطة الأدوار الافتراضية.
"""

from django.db import transaction

from modules.registry import REGISTRY
from modules.services import sync_registry

from .models import Permission, Role, RolePermission, UserRole

# الإجراءات المتاحة لكل موديول
PER_MODULE_ACTIONS = {
    "core": ["view", "create", "edit", "delete", "manage", "branch_all"],
    "modules": ["view", "manage"],
    "accounting": ["view", "create", "edit", "delete", "post", "reverse", "approve"],
    "treasury": ["view", "create", "edit", "delete", "post", "reverse"],
    "hr": ["view", "create", "edit", "delete", "post", "reverse", "approve"],
    "partners": ["view", "create", "edit", "delete"],
    "retail": ["view", "create", "edit", "delete", "post", "reverse", "approve"],
    "purchasing": ["view", "create", "edit", "delete", "post", "reverse", "approve"],
    "reports": ["view"],
    "services": ["view", "create", "edit", "delete", "post"],
    "logistics": ["view", "create", "edit", "delete", "post", "reverse", "approve"],
    "medical": ["view", "create", "edit", "delete", "post", "reverse", "approve"],
    "contracting": ["view", "create", "edit", "delete", "post", "reverse", "approve"],
    "assets": ["view", "create", "edit", "delete", "post", "reverse", "approve"],
    "custody": ["view", "create", "edit", "delete", "post", "reverse"],
    "accruals": ["view", "create", "edit", "delete", "post", "reverse"],
    "cost_centers": ["view", "create", "edit", "delete"],
    "audit": ["view"],
    "backup": ["view", "manage"],
    "printing": ["view", "manage"],
    "alerts": ["view", "manage"],
    "notifications": ["view", "manage"],
    "reconciliation": ["view", "create", "edit", "delete", "post"],
    "cheques": ["view", "create", "edit", "delete", "post", "reverse"],
    "import_export": ["view", "create"],
    "currency": ["view", "manage"],
    "budgets": ["view", "manage"],
    "tax": ["view", "manage"],
    "integrations": ["view", "manage"],
    "price_lists": ["view", "create", "edit", "delete"],
    "attachments": ["view", "create", "delete"],
    "permissions": ["view", "create", "edit", "delete", "manage"],
    "petty_cash": ["view", "create", "edit", "delete", "post", "reverse"],
    "cash_commitments": ["view", "create", "edit", "delete", "post", "reverse"],
    "procurement": ["view", "create", "edit", "delete", "post", "reverse", "approve"],
    "warehouses": ["view", "create", "edit", "delete", "post"],
    "approvals": ["view", "create", "edit", "delete", "approve"],
}
DEFAULT_ACTIONS = ["view", "create", "edit", "delete"]

# الأدوار الافتراضية: "*" تعني كل الصلاحيات.
DEFAULT_ROLES = [
    ("admin", "مدير النظام", "كل الصلاحيات في كل الموديولات."),
    ("accountant", "محاسب", "المحاسبة والخزينة والشركاء — ترحيل وعكس واعتماد، بلا حذف ولا إدارة."),
    ("hr", "مسؤول موارد بشرية", "الموظفين والحضور والإجازات والمرتبات — إنشاء واحتساب واعتماد وترحيل."),
    ("sales", "مبيعات", "التجزئة والشركاء — إنشاء وترحيل فواتير، بلا عكس ولا حذف."),
    ("viewer", "مشاهدة فقط", "عرض فقط في كل الموديولات."),
]

# (موديول، إجراء) لكل دور غير المدير/المشاهد
DEFAULT_ROLE_PERMISSIONS = {
    "accountant": [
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
        ("retail", "approve"),
        ("purchasing", "view"),
        ("purchasing", "create"),
        ("purchasing", "edit"),
        ("purchasing", "post"),
        ("purchasing", "reverse"),
        ("purchasing", "approve"),
        ("hr", "view"),
        ("hr", "create"),
        ("hr", "edit"),
        ("hr", "post"),
        ("hr", "reverse"),
        ("hr", "approve"),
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
        ("currency", "manage"),
        ("budgets", "view"),
        ("budgets", "manage"),
        ("tax", "view"),
        ("tax", "manage"),
        ("price_lists", "view"),
        ("price_lists", "create"),
        ("price_lists", "edit"),
        ("price_lists", "delete"),
        ("attachments", "view"),
        ("attachments", "create"),
        ("attachments", "delete"),
        ("petty_cash", "view"),
        ("petty_cash", "create"),
        ("petty_cash", "edit"),
        ("petty_cash", "delete"),
        ("petty_cash", "post"),
        ("petty_cash", "reverse"),
        ("cash_commitments", "view"),
        ("cash_commitments", "create"),
        ("cash_commitments", "edit"),
        ("cash_commitments", "delete"),
        ("cash_commitments", "post"),
        ("cash_commitments", "reverse"),
        ("procurement", "view"),
        ("procurement", "create"),
        ("procurement", "edit"),
        ("procurement", "delete"),
        ("procurement", "post"),
        ("procurement", "reverse"),
        ("procurement", "approve"),
        ("warehouses", "view"),
        ("warehouses", "create"),
        ("warehouses", "edit"),
        ("warehouses", "delete"),
        ("warehouses", "post"),
        ("approvals", "view"),
        ("approvals", "create"),
        ("approvals", "edit"),
        ("approvals", "delete"),
        ("approvals", "approve"),
        ("import_export", "view"),
        ("import_export", "create"),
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
        ("reports", "view"),
        ("permissions", "view"),
    ],
    "hr": [
        ("core", "view"),
        ("accounting", "view"),
        ("treasury", "view"),
        ("partners", "view"),
        ("hr", "view"),
        ("hr", "create"),
        ("hr", "edit"),
        ("hr", "post"),
        ("hr", "approve"),
        ("import_export", "view"),
        ("import_export", "create"),
        ("reports", "view"),
    ],
    "sales": [
        ("core", "view"),
        ("accounting", "view"),
        ("treasury", "view"),
        ("partners", "view"),
        ("partners", "create"),
        ("retail", "view"),
        ("retail", "create"),
        ("retail", "edit"),
        ("retail", "post"),
        ("price_lists", "view"),
        ("attachments", "view"),
        ("attachments", "create"),
        ("import_export", "view"),
        ("import_export", "create"),
        ("purchasing", "view"),
        ("services", "view"),
        ("services", "create"),
        ("services", "edit"),
        ("services", "post"),
        ("logistics", "view"),
        ("logistics", "create"),
        ("logistics", "edit"),
        ("logistics", "post"),
        ("reports", "view"),
    ],
}


def seed_permissions(**kwargs):
    """بذرة كل (موديول × إجراء) — تُستدعى بعد كل migrate."""
    sync_registry()
    from modules.models import Module

    for entry in REGISTRY:
        module = Module.objects.filter(code=entry["code"]).first()
        if module is None:
            continue
        for action in PER_MODULE_ACTIONS.get(entry["code"], DEFAULT_ACTIONS):
            Permission.objects.get_or_create(module=module, action=action)


@transaction.atomic
def seed_default_roles(company):
    """إنشاء الأدوار الأربعة الافتراضية للشركة مع صلاحياتها. يعيد dict بالكود."""
    # ضمان وجود صفوف الصلاحيات قبل منحها: بذرها الأصلي عبر
    # post_migrate، وغيابها (قاعدة لم تُهاجر بعد/تفريغ اختبار
    # مثبَّط) كان ينتج أدوارًا بلا أي صلاحية بصمت.
    seed_permissions()
    roles = {}
    for code, name_ar, description in DEFAULT_ROLES:
        role, _ = Role.objects.get_or_create(
            company=company,
            code=code,
            defaults={"name_ar": name_ar, "description": description, "is_default": True},
        )
        roles[code] = role

    all_permissions = list(Permission.objects.all())
    view_permissions = [p for p in all_permissions if p.action == "view"]

    def _grant(role, permissions):
        for perm in permissions:
            RolePermission.objects.get_or_create(role=role, permission=perm)

    _grant(roles["admin"], all_permissions)
    _grant(roles["viewer"], view_permissions)
    wanted = {
        code: [p for p in all_permissions if (p.module.code, p.action) in pairs]
        for code, pairs in DEFAULT_ROLE_PERMISSIONS.items()
    }
    for code, permissions in wanted.items():
        _grant(roles[code], permissions)
    return roles


def assign_role(user, role, company, branch=None):
    """إسناد دور لمستخدم داخل شركة (وفرع اختياري)."""
    obj, _ = UserRole.objects.get_or_create(
        user=user,
        role=role,
        company=company,
        defaults={"branch": branch},
    )
    return obj


def get_user_permissions(user, company):
    """مجموعة أكواد الصلاحيات "module:action" لمستخدم داخل شركة."""
    if user.is_superuser:
        return {p.code for p in Permission.objects.select_related("module")}
    role_ids = UserRole.objects.filter(user=user, company=company).values_list("role_id", flat=True)
    if role_ids:
        return {
            rp.permission.code
            for rp in RolePermission.objects.filter(role_id__in=role_ids).select_related("permission__module")
        }
    # احتياطي: حقل الدور القديم على المستخدم
    legacy = (getattr(user, "role", "") or "").lower()
    if legacy == "admin":
        return {p.code for p in Permission.objects.select_related("module")}
    if legacy == "viewer":
        return {p.code for p in Permission.objects.filter(action="view").select_related("module")}
    pairs = DEFAULT_ROLE_PERMISSIONS.get(legacy, [])
    return {f"{module}:{action}" for module, action in pairs}


def user_has_permission(user, company, module_code: str, action: str) -> bool:
    """هل يملك المستخدم هذه الصلاحية في هذه الشركة؟"""
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    return f"{module_code}:{action}" in get_user_permissions(user, company)
