"""خدمات الصلاحيات: البذرة، الأدوار الافتراضية، والتحقق من الصلاحية.

القاعدة: المستخدم يملك صلاحية (موديول:إجراء) إذا كان أحد أدواره في الشركة
يملكها. المشرف العام (superuser) يملك كل شيء. وإن لم تُسند أدوار بعد،
يُستخدم حقل User.role القديم كاحتياطي بنفس خريطة الأدوار الافتراضية.
"""

from contextvars import ContextVar

from django.db import transaction
from django.db.models import Q

from modules.registry import REGISTRY
from modules.services import sync_registry

from .models import Permission, Role, RolePermission, UserRole

# الإجراءات المتاحة لكل موديول
PER_MODULE_ACTIONS = {
    "core": ["view", "create", "edit", "delete", "manage", "branch_all"],
    # modules: **لا تُحذف** ولو لم يفحصها الخادم. بند القائمة /modules يرجع
    # من /modules/my-menus/ بـmodule="modules"، وحارس المسارات في الواجهة
    # يفحص `${module}:view` — فحذف modules:view يقفل الشاشة على الجميع.
    # (نفس سبب بقاء integrations:view أدناه.)
    # manage: بوابة التفعيل والإيقاف الفعلية (قرار المالك ٢٣/١٢) — المسارات
    # الثلاثة (activate/deactivate/activate-activity) تعلنها في
    # required_permission، وview وحدها للعرض. كانت محذوفة في هجرة 0020
    # لأن لا مسار يفحصها وقتها؛ صارت مفحوصة فلا تُحذف مرة أخرى.
    "modules": ["view", "manage"],
    "accounting": ["view", "create", "edit", "delete", "post", "reverse", "approve"],
    "treasury": ["view", "create", "edit", "delete", "post", "reverse"],
    # view_payroll: شاشة المرتبات صلاحية مستقلة عن بقية الموارد البشرية (قرار 16/12).
    "hr": ["view", "view_payroll", "create", "edit", "delete", "post", "reverse", "approve"],
    # post/reverse: مستندات العملاء والموردين (إيصال عميل، دفعة مقدمة،
    # مدفوعات وسلف الموردين) تُرحَّل وتُعكس من موديول الشراكات أيضًا —
    # مسار إضافي لشركة بلا تجارة/مشتريات، ولا يُمنح لأي دور تلقائيًا.
    "partners": ["view", "create", "edit", "delete", "post", "reverse"],
    # view_cost: رؤية متوسط التكلفة وقيمة المخزون صلاحية مستقلة (قرار 18/12):
    # أي مستخدم retail كان يرى تكاليف المخزون وقيمه.
    "retail": ["view", "view_cost", "create", "edit", "delete", "post", "reverse", "approve"],
    "purchasing": ["view", "create", "edit", "delete", "post", "reverse", "approve"],
    # view_financials: أرقام الشركة المالية في لوحة المعلومات صلاحية مستقلة
    # (بند ١٦ من تقرير إعادة الفحص): «مشاهدة فقط» كان يرى اللوحة كاملة —
    # الخزينة والإيراد والمصروف وصافي الشهر وأعمار العملاء — لأنها كانت
    # تعمل بصلاحية التقارير العامة. الإجراء اسمه ليس "view" فلا يأخذه
    # المشاهد مع حزمة العرض العامة، ولا يُمنح لأي دور تلقائيًا.
    "reports": ["view", "view_payroll", "view_financials"],
    "services": ["view", "create", "edit", "delete", "post"],
    "logistics": ["view", "create", "edit", "delete", "post", "reverse", "approve"],
    "medical": ["view", "create", "edit", "delete", "post", "reverse", "approve"],
    "contracting": ["view", "create", "edit", "delete", "post", "reverse", "approve"],
    "foreigntrade": ["view", "create", "edit", "delete", "post", "reverse", "approve"],
    "assets": ["view", "create", "edit", "delete", "post", "reverse", "approve"],
    # العهدة والاستحقاقات والشيكات والنثريات والالتزامات بلا حذف مباشر
    # (واجهاتها get/post/patch فقط): delete المزروعة فيها لا تفتح شيئًا ولا
    # تمنع شيئًا (تقرير 16 ديسمبر، ٦/١٩). الإلغاء يجري بالعكس لا بالحذف.
    "custody": ["view", "create", "edit", "post", "reverse"],
    "accruals": ["view", "create", "edit", "post", "reverse"],
    "cost_centers": ["view", "create", "edit", "delete"],
    "audit": ["view"],
    # ثلاث صلاحيات منفصلة (قرار 16/12): رؤية الشاشة/القائمة، التحميل، الاستعادة.
    "backup": ["view", "manage", "download", "restore"],
    "printing": ["view", "manage"],
    "alerts": ["view", "manage"],
    "notifications": ["view", "manage"],
    "reconciliation": ["view", "create", "edit", "delete", "post"],
    "cheques": ["view", "create", "edit", "post", "reverse"],
    "import_export": ["view", "create"],
    "currency": ["view", "manage"],
    # override: تجاوز ميزانية المشروع في المقاولات عند تفعيل المنع (M-020).
    # approve: اعتماد الموازنة وقفلها وفتح مراجعتها (م-1) — مستقلة عن manage.
    "budgets": ["view", "manage", "override", "approve"],
    # vat_reopen_offset: فتح إقرار مقفل مقابل رصيد دائن قرار خطير يغيّر
    # رقمًا سبق الإقرار عنه، فلا يُمنح مع manage.
    "tax": ["view", "manage", "vat_reopen_offset"],
    # integrations:view لازم تبقى مزروعة — ليست بوابة الخادم (واجهاته تعلن
    # صلاحيات tax/hr) لكنها بوابة الواجهة: بنود /integrations/* ترجع من
    # /modules/my-menus/ بـmodule="integrations"، والواجهة تفحص
    # `${module}:view` في nav.ts وApp.tsx. حذف الصف كان يقفل الفاتورة
    # الإلكترونية والزكاة والبصمة على الجميع حتى السوبر أدمن.
    # integrations:manage لا يفحصها أي مسار في الخادم ولا في الواجهة.
    "integrations": ["view"],
    "price_lists": ["view", "create", "edit", "delete"],
    "attachments": ["view", "create", "delete"],
    # permissions:manage = إسناد/سحب الأدوار — صلاحية الإسناد المنفصلة عن
    # core:manage التي تدير المستخدمين أنفسهم. create/edit/delete لا تكفي.
    "permissions": ["view", "create", "edit", "delete", "manage"],
    "petty_cash": ["view", "create", "edit", "post", "reverse"],
    "cash_commitments": ["view", "create", "edit", "post", "reverse"],
    "cartrade": ["view", "create", "edit", "delete", "post", "reverse", "approve"],
    "procurement": ["view", "create", "edit", "delete", "post", "reverse", "approve"],
    "warehouses": ["view", "create", "edit", "delete", "post"],
    "approvals": ["view", "create", "edit", "delete", "approve", "approve_high"],
}
DEFAULT_ACTIONS = ["view", "create", "edit", "delete"]

# صلاحية إسناد/سحب الأدوار: إجراء manage على موديول permissions.
# منفصلة عن إدارة المستخدمين (core:manage): من يدير المستخدمين لا يسند
# أدوارًا إلا إذا ملك صلاحية الإسناد نفسها. موديول permissions يدخل ضمن
# REGISTRY فتُبذر الصلاحية تلقائيًا في seed_permissions، ودور admin يأخذها
# كبقية الصلاحيات — فلا تحتاج الشركات القائمة ترحيل بيانات لمنحها.
ROLE_ASSIGN_PERMISSION = ("permissions", "manage")

# الأدوار الافتراضية: "*" تعني كل الصلاحيات.
DEFAULT_ROLES = [
    ("admin", "مدير النظام", "كل الصلاحيات في كل الموديولات."),
    (
        "accountant",
        "محاسب",
        "المحاسبة والخزينة والشركاء — ترحيل وعكس واعتماد، بلا حذف ولا إدارة، وبلا صلاحيات تشغيلية "
        "في الموارد البشرية أو الطبي أو النقل أو الخدمات.",
    ),
    ("hr", "مسؤول موارد بشرية", "الموظفين والحضور والإجازات والمرتبات — إنشاء واحتساب واعتماد وترحيل."),
    ("sales", "مبيعات", "التجزئة والشركاء — إنشاء وترحيل فواتير، بلا عكس ولا حذف."),
    (
        "senior_accountant",
        "محاسب أول",
        "صلاحيات المحاسب كلها + فتح إقرار قيمة مضافة مقفل مقابل رصيد دائن — بلا حذف ولا إدارة.",
    ),
    (
        "finance_manager",
        "مدير مالي",
        "قراءة مالية كاملة (مثل المحاسب) + تقارير الرواتب والتأمينات — بلا ترحيل ولا عكس ولا حذف.",
    ),
    (
        "cashier",
        "كاشير",
        "نقطة البيع: بيع وترحيل فواتير وإقفال الوردية وإضافة عميل، بلا عكس ولا حذف ولا اعتماد، "
        "وبلا رؤية التكلفة أو التقارير المالية.",
    ),
    (
        "storekeeper",
        "أمين مخزن",
        "المخزون: استلام وصرف وتحويل وجرد وحركات المخزن — بلا اعتماد جرد ولا عكس ولا رؤية التكلفة ولا ترحيل مشتريات.",
    ),
    (
        "medical_staff",
        "موظف طبي",
        "العيادة: المرضى والمواعيد والزيارات وصرف الروشتة — بلا عكس ولا حذف ولا اعتماد.",
    ),
    (
        "foreigntrade_staff",
        "موظف تجارة خارجية",
        "الاستيراد والتصدير: الشحنات والتكاليف الواقعة والجمارك والاعتمادات المستندية — "
        "إنشاء وتعديل وترحيل، بلا عكس ولا حذف ولا اعتماد ولا صلاحية مالية على الذمة.",
    ),
    (
        "viewer",
        "مشاهدة فقط",
        "عرض في كل الموديولات، بلا بيانات الرواتب (hr:view_payroll) وبلا النسخ الاحتياطي وبلا سجل التدقيق.",
    ),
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
        ("reports", "view_financials"),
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
    # الكاشير: يقف على نقطة البيع طول اليوم. البيع والترحيل وإقفال ورديته
    # (retail:post) وإضافة عميل جديد من على الكاشير — وبلا عكس ولا حذف
    # ولا اعتماد. ولا retail:view_cost ولا reports:view عن قصد: الكاشير
    # لا يرى هامش الربح ولا القوائم المالية.
    "cashier": [
        ("core", "view"),
        ("accounting", "view"),
        # treasury:view لازمة لاختيار حساب درج الوردية عند فتحها.
        ("treasury", "view"),
        ("partners", "view"),
        ("partners", "create"),
        ("retail", "view"),
        ("retail", "create"),
        ("retail", "post"),
        # كاشير المطعم: طلب المائدة وتغيير حالته إلى مدفوع (restaurant:edit).
        # الموديول المعطّل يُلغي صلاحيته أصلًا (module_is_active_for_permissions)،
        # فلا ضرر على شركة تجزئة من وجودها في القالب.
        ("restaurant", "view"),
        ("restaurant", "create"),
        ("restaurant", "edit"),
        ("price_lists", "view"),
        ("printing", "view"),
        ("attachments", "view"),
        ("attachments", "create"),
    ],
    # أمين المخزن: حركة المخزون اليومية. retail:post هي بوابة شحن واستلام
    # التحويل وبدء الجرد، وهي نفسها بوابة ترحيل فاتورة البيع — تقاطع مقصود
    # في التصميم الحالي (لا صلاحية مستقلة لحركة المخزون)، ولذلك لا يأخذ
    # اعتماد الجرد (retail:approve) ولا العكس ولا رؤية التكلفة.
    "storekeeper": [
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
        # يجهّز إذن الاستلام كمستند، وترحيله (purchasing:post) للـمحاسب:
        # purchasing:post تفتح أيضًا سداد الموردين، فلا تُمنح لأمين المخزن.
        ("purchasing", "view"),
        ("purchasing", "create"),
        ("printing", "view"),
        ("attachments", "view"),
        ("attachments", "create"),
        ("reports", "view"),
    ],
    # موظف طبي (استقبال/تمريض): المرضى والمواعيد والزيارات وصرف الروشتة
    # (medical:post). بلا عكس ولا حذف ولا اعتماد.
    "medical_staff": [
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
    # ب33 (بند ٥١): كاشير وموظف طبي مبذوران، وموظف التجارة الخارجية لم يكن له
    # دور — فكل من يعمل على الشحنات يُمنح دورًا أوسع منه (محاسب) أو يُربط
    # يدويًا صلاحية صلاحية. الدور هنا على قدر العمل: إنشاء الشحنة وتعديلها
    # وترحيلها وتوزيع التكلفة والاستلام، بلا عكس ولا حذف ولا اعتماد، وبلا
    # أفعال الذمة المالية (سداد المورد وربط المقدمة) التي تبقى للمحاسب/المدير.
    "foreigntrade_staff": [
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
}

# المحاسب الأول: صلاحيات المحاسب كلها + فتح إقرار قيمة مضافة مقفل مقابل
# رصيد دائن — نفس القرار المسجل (٢٠/١٢) الذي منع منحها للمحاسب المبذور:
# القرار لمحاسب أول/مدير مالي. لا حذف ولا اعتماد إضافي: تقليم المحاسب
# (هجرة 0012/0013) مقصود ويبقى.
DEFAULT_ROLE_PERMISSIONS["senior_accountant"] = [
    *DEFAULT_ROLE_PERMISSIONS["accountant"],
    ("tax", "vat_reopen_offset"),
]

# المدير المالي: كل إجراءات العرض المالية التي يملكها المحاسب (بلا ترحيل
# ولا عكس ولا حذف) + صلاحية تقارير الرواتب/التأمينات reports:view_payroll.
DEFAULT_ROLE_PERMISSIONS["finance_manager"] = [
    *[pair for pair in DEFAULT_ROLE_PERMISSIONS["accountant"] if pair[1] == "view"],
    # view_cost ليست إجراء "view" فتُضاف صراحةً: المدير المالي يرى التكاليف والقيم.
    ("retail", "view_cost"),
    ("reports", "view_payroll"),
    # اللوحة المالية: إجراء ليس "view" فلا يدخل في فلتر pairs أعلاه.
    ("reports", "view_financials"),
    # فتح إقرار قيمة مضافة مقفل مقابل رصيد دائن: قرار محاسب أول/مدير مالي،
    # لا يُمنح للمحاسب المبذور (قرار المالك ٢٠/١٢) — المحاسب ياخده بمنح فردي
    # حين تحتاجه شركته. فهو الوحيد غير «view» في هذا الدور، وذاك مقصود.
    ("tax", "vat_reopen_offset"),
    # اعتماد الموازنة وقفلها قرار مدير مالي (م-1)، لا إدخالها.
    ("budgets", "approve"),
]

# أكواد الأدوار القديمة التي تقابلها خريطة احتياطي في _legacy_permissions:
# من يحمل أحدها في User.role بلا إسناد يأخذ صلاحيات منها فعلًا.
_LEGACY_ROLE_CODES = frozenset(DEFAULT_ROLE_PERMISSIONS) | {"admin", "viewer"}


def grant_missing_admin_permissions(company=None) -> int:
    """يضيف لدور «admin» الصلاحيات التي لم يحصل عليها قط — بعد كل migrate.

    السبب: دور admin يأخذ كل الصلاحيات **لحظة إنشاء الشركة**. أي موديول أو
    إجراء جديد يُضاف بعد ذلك لا يصل إلى الشركات القائمة، فيرد المالك 403
    على شاشات الموديول الجديد — ويبدو البرنامج كأنه باظ. التراحيل اليدوية
    السابقة (0002، 0003، 0004) كانت تعالج هذا موديولًا بموديول؛ هذه الدالة
    تفعلها تلقائيًا لكل ما هو مزروع.

    الحدود المقصودة:
    - لا تمسّ أي دور غير «admin».
    - لا تحذف صلاحية من أحد.
    - لا تعيد صلاحية أزالها المالك صراحة (RolePermissionRemoval).
    - تكرارها بلا أثر (idempotent).

    company: شركة واحدة أو None لكل الشركات.
    """
    from .models import Permission, Role, RolePermission, RolePermissionRemoval

    # الأدوار الافتراضية وحدها: دور مخصص بكود admin (أُنشئ قبل حظر الكود
    # المحجوز) لا يُمنح كل صلاحيات النظام بلا قرار من المالك.
    roles = Role.objects.filter(code="admin", is_default=True)
    if company is not None:
        roles = roles.filter(company=company)
    permission_ids = list(Permission.objects.values_list("id", flat=True))
    granted = 0
    for role in roles:
        held = set(RolePermission.objects.filter(role=role).values_list("permission_id", flat=True))
        removed = set(RolePermissionRemoval.objects.filter(role=role).values_list("permission_id", flat=True))
        missing = [pid for pid in permission_ids if pid not in held and pid not in removed]
        if not missing:
            continue
        RolePermission.objects.bulk_create(
            [RolePermission(role=role, permission_id=pid) for pid in missing],
            ignore_conflicts=True,
        )
        granted += len(missing)
    return granted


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
    # «مشاهدة فقط» لا ترى المرتبات ولا النسخ الاحتياطي افتراضيًا (قرار 16/12):
    # كلتاهما صلاحية صريحة تُمنح على حدة، لا تأتي مع بقية صلاحيات العرض.
    # وسجل التدقيق كذلك (بند ٢٦ من تقرير الست سنوات): كان المشاهد يقرأ
    # /api/audit/logs/ كاملًا بـ200، وهو سجل من فعل ماذا ومتى — لا يُمنح
    # ضمْن صلاحيات العرض العامة.
    view_permissions = [p for p in all_permissions if p.action == "view" and p.module.code not in ("backup", "audit")]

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
    _grant_split_permissions_to_existing_roles(roles)
    return roles


def _grant_split_permissions_to_existing_roles(roles):
    """الأدوار القائمة تحتفظ بسلوكها بعد فصل الصلاحيات.

    من كان يرى المرتبات بـhr:view يأخذ hr:view_payroll، ومن كان يدير النسخ
    بـbackup:manage يأخذ التحميل والاستعادة. «مشاهدة فقط» مستثنى: قرار
    16/12 أن المرتبات والنسخ لا تُرى فيه افتراضيًا.
    """
    codes = {
        code: {rp.permission.code for rp in role.role_permissions.select_related("permission__module")}
        for code, role in roles.items()
    }
    for code, role in roles.items():
        if code == "viewer":
            continue
        pairs = set()
        if "hr:view" in codes[code]:
            pairs.add(("hr", "view_payroll"))
        if "backup:manage" in codes[code]:
            pairs.add(("backup", "download"))
            pairs.add(("backup", "restore"))
        # صلاحية عرض التكلفة أُضيفت بعد الأدوار القائمة: من كان يرى
        # المخزون ماليًا (مدير/محاسب/مدير مالي) يستمر في رؤية التكلفة.
        if code in ("admin", "accountant", "finance_manager") and "retail:view" in codes[code]:
            pairs.add(("retail", "view_cost"))
        # لوحة المعلومات المالية: من كان يرى التقارير في الأدوار المالية
        # يستمر في رؤية اللوحة بعد فصل صلاحيتها. «مشاهدة فقط» مستثنى
        # أعلى الدالة (continue) فلا يأخذها.
        if code in ("admin", "accountant", "senior_accountant", "finance_manager") and "reports:view" in codes[code]:
            pairs.add(("reports", "view_financials"))
        if not pairs:
            continue
        for module_code, action in sorted(pairs):
            permission = Permission.objects.filter(module__code=module_code, action=action).first()
            if permission is not None:
                RolePermission.objects.get_or_create(role=role, permission=permission)


def assert_branch_all_assignment_company_wide(actor, company, role, branch, *, verb="إسناد"):
    """دور فيه صلاحية كل الفروع يُسند على مستوى الشركة، لا على فرع.

    core:branch_all تعمل على الشركة كلها: صاحبها غير مقيّد بفرع، وأدواره
    كلها تُحتسب في أي فرع (انظر get_user_permissions). فإسناد دور يحملها
    على فرع واحد يوهم بقيد غير موجود: يقرأ المدير «مقيّد بفرع كذا» ويصير
    صاحب الدور على كل الفروع (M-029).

    الحارس على مسار المستخدم وحده (actor موجود)، فالبذر الداخلي والسكربتات
    تمر كما هي، وترحيل permissions.0021 ينقل الإسنادات القائمة إلى مستوى
    الشركة بنفس النطاق الفعلي فلا يفقد أحد وصولًا.
    """
    if actor is None or not getattr(actor, "is_authenticated", False):
        return
    if getattr(actor, "is_superuser", False):
        return
    if company is None or role is None or branch is None:
        return
    if "core:branch_all" not in role_permission_codes(role):
        return
    raise PermissionEscalation(
        f"{verb} دور فيه صلاحية كل الفروع (core:branch_all) على فرع يوهم بقيد غير موجود — "
        "هذه الصلاحية تعمل على الشركة كلها. أسند الدور على مستوى الشركة (بلا فرع)."
    )


def assign_role(user, role, company, branch=None, *, actor=None):
    """إسناد دور لمستخدم داخل شركة (وفرع اختياري).

    حدود الشركة صارمة: الدور والمستخدم والفرع يجب أن ينتموا كلهم
    لشركة الإسناد نفسها، وإلا رُفض الإسناد.

    actor: من يقوم بالإسناد (مستخدم الطلب). بتمريره يُفرض حارس التصعيد:
    لا إسناد لدور أعلى من الفاعل، ولا إسناد ذاتي. استدعاء الخدمة داخليًا
    (بذر/سكربتات) يمر بلا actor، وواجهة الـAPI تمرره دائمًا.
    """
    if role.company_id != company.pk:
        raise ValueError("الدور من شركة أخرى — لا يُسند داخل هذه الشركة.")
    if getattr(user, "company_id", None) != company.pk:
        raise ValueError("المستخدم من شركة أخرى — لا يُسند له دور داخل هذه الشركة.")
    if branch is not None and branch.company_id != company.pk:
        raise ValueError("الفرع من شركة أخرى — لا يُسند داخل هذه الشركة.")
    if actor is not None:
        assert_can_assign_role(actor, user, role, company)
        assert_branch_within_actor(actor, company, branch)
        # دور فيه «كل الفروع» لا يُقيَّد بفرع: الصلاحية على الشركة كلها،
        # فإسنادها لفرع يوهم أنها مقيدة بينما get_user_permissions توسّع
        # بها كل أدوار صاحبها على كل الفروع.
        assert_role_not_branch_scoped_branch_all(role, branch)
    # الفرع جزء من مفتاح التفرّد: إسناد الدور نفسه لفرع آخر يُنشئ إسنادًا
    # جديدًا لذلك الفرع. بـdefaults={"branch": branch} كان يرجّع الإسناد
    # القديم ويكمل بلا خطأ، فيُهمل الفرع الجديد بصمت.
    obj, _ = UserRole.objects.get_or_create(
        user=user,
        role=role,
        company=company,
        branch=branch,
    )
    return obj


class _BranchScope:
    """علامة نطاق فرع في حساب الصلاحيات (ليست فرعًا حقيقيًا)."""

    __slots__ = ("name",)

    def __init__(self, name: str):
        self.name = name

    def __repr__(self) -> str:  # pragma: no cover - تشخيص فقط
        return self.name


# كل الفروع: لصاحب core:branch_all أو لمدير الشركة، أو حين يختار
# المستخدم «كل الفروع» صراحةً.
ALL_BRANCHES = _BranchScope("ALL_BRANCHES")
# الفرع النشط غير محدد في السياق — يُستخدم فرع المستخدم.
UNSET_BRANCH = _BranchScope("UNSET_BRANCH")


def _in_company_assignments(user, company):
    """إسنادات المستخدم داخل الشركة، بحدود الشركة نفسها.

    حدود الشركة: لا تُحتسب إلا إسنادات يطابق فيها الدور والمستخدم
    والفرع (إن وُجد) شركةَ الإسناد — دور إداري من شركة أخرى مسند
    هنا بالخطأ أو بالتلاعب لا يمنح أي صلاحية.
    """
    return UserRole.objects.filter(
        user=user,
        company=company,
        role__company=company,
        user__company=company,
    ).filter(Q(branch__isnull=True) | Q(branch__company=company))


def _role_ids_for_scope(assignments, scope):
    """أدوار الإسنادات التي تُحتسب في نطاق الفرع المطلوب.

    - ALL_BRANCHES: كل الأدوار (صاحب «كل الفروع» غير مقيّد بفرع).
    - None: بلا فرع نشط — أدوار الشركة العامة (بلا فرع) فقط.
    - فرع: أدوار الشركة العامة + أدوار هذا الفرع، ولا شيء غيره.
    """
    if scope is ALL_BRANCHES:
        return assignments.values_list("role_id", flat=True)
    if scope is None:
        return assignments.filter(branch__isnull=True).values_list("role_id", flat=True)
    return assignments.filter(Q(branch__isnull=True) | Q(branch=scope)).values_list("role_id", flat=True)


def _permission_codes(role_ids):
    """أكواد صلاحيات مجموعة أدوار."""
    return {
        rp.permission.code
        for rp in RolePermission.objects.filter(role_id__in=role_ids).select_related("permission__module")
    }


def _resolve_branch_scope(user, branch):
    """نطاق الفرع الفعلي: الممرَّر، أو فرع المستخدم عند عدم التحديد."""
    if branch is ALL_BRANCHES:
        return ALL_BRANCHES
    if branch is UNSET_BRANCH:
        return getattr(user, "branch", None)
    return branch


def _legacy_permissions(user, company):
    """الاحتياطي القديم للحقل `User.role` — أُفرغ بعد هجرة 0017.

    كان يمنح المستخدم بلا إسناد صلاحيات الدور المكتوب في الحقل. صار هذا
    قناة صلاحيات ثانية غير ظاهرة في شاشة الأدوار: سحب دور من مستخدم لا
    يلغيها ما دام الحقل كما هو. هجرة permissions.0017 حوّلت كل دور مخزّن
    إلى إسناد صريح بنفس الصلاحيات (صفر فقدان وصول)، فالاحتياطي هنا بلا
    أثر ويُعاد تفريغه حتى لا يُستعمل مرة أخرى.

    يُبقى الاسم لأن get_user_permissions يناديها، ولأن إعادة إحياء القناة
    يجب أن تكون قرارًا مكتوبًا لا سطرًا يُنسى.
    """
    return set()


def get_user_permissions(user, company, branch=UNSET_BRANCH):
    """مجموعة أكواد الصلاحيات "module:action" لمستخدم داخل شركة.

    الصلاحيات مستقلة بالفرع: تُحتسب أدوار الشركة العامة (بلا فرع)
    وأدوار الفرع النشط فقط؛ ودور مسند لفرع آخر لا يمنح شيئًا في
    الفرع النشط.

    branch: الفرع النشط — ALL_BRANCHES لكل الفروع (مدير/‏branch:all)،
    أو None لمستخدم بلا فرع نشط (أدوار الشركة العامة فقط)، أو اتركه
    ليُستخدم فرع المستخدم.

    استثناء واحد مقصود: صاحب core:branch_all غير مقيّد بفرع، فأدواره
    كلها تُحتسب في أي فرع — وإلا فقد مالك الشركة (دور admin مسند للفرع
    الرئيسي عند إنشاء الشركة) صلاحياته لحظة تبديله لفرع آخر.
    """
    if user.is_superuser:
        return {p.code for p in Permission.objects.select_related("module")}
    assignments = _in_company_assignments(user, company)
    if not assignments.exists():
        if UserRole.objects.filter(user=user, company=company).exists():
            # إسنادات موجودة لكنها كلها عابرة لحدود الشركة: لا صلاحيات،
            # ولا سقوط لحقل الدور القديم فيمنح ما مُنع.
            return set()
        return _legacy_permissions(user, company)
    scope = _resolve_branch_scope(user, branch)
    if scope is not ALL_BRANCHES:
        every_role = assignments.values_list("role_id", flat=True)
        if "core:branch_all" in _permission_codes(every_role):
            scope = ALL_BRANCHES
    return _permission_codes(_role_ids_for_scope(assignments, scope))


# ─── كاش الموديولات المفعّلة ─────────────────────────────────────────────
# فحص «هل الموديول مفعّل» كان يقرأ Module ثم CompanyModule مع كل فحص
# صلاحية، ومسار القوائم يفحص صلاحية كل صف: قائمة مخزون من ٣٠ صفًا كانت
# تكلّف ٧١ استعلامًا مقابل ١٣ لصف واحد. الكاش هنا **على مستوى الطلب**،
# لا lru_cache عالمي: التعطيل قرار أمني يغلق البيانات، فلا يجوز أن يبقى
# قرار قديم في الطلب التالي. يُصفَّر مع بداية كل طلب ونهايته، ويُبطل
# فورًا داخل الطلب نفسه عند أي تغيير في Module أو CompanyModule عبر رقم
# جيل، فلا يخدم الطلب قيمة قديمة بعد تعطيل موديول في منتصف العمل.
_MODULE_CACHE: ContextVar[dict | None] = ContextVar("permissions_module_cache", default=None)
_MODULE_CACHE_GENERATION = 0


def invalidate_module_cache() -> None:
    """إبطال كاش الموديولات: بعد أي تغيير في Module أو CompanyModule."""
    global _MODULE_CACHE_GENERATION
    _MODULE_CACHE_GENERATION += 1
    _MODULE_CACHE.set(None)


def reset_module_cache() -> None:
    """تصفير كاش الطلب (بداية كل طلب ونهايته) بلا مسّ رقم الجيل."""
    _MODULE_CACHE.set(None)


def _module_cache_state() -> dict:
    state = _MODULE_CACHE.get()
    if state is None or state["generation"] != _MODULE_CACHE_GENERATION:
        state = {"generation": _MODULE_CACHE_GENERATION, "modules": None, "companies": {}}
        _MODULE_CACHE.set(state)
    return state


def _module_rows() -> dict:
    """{code: is_core} لكل الموديولات — قراءة واحدة في الطلب."""
    state = _module_cache_state()
    if state["modules"] is None:
        from modules.models import Module

        state["modules"] = dict(Module.objects.values_list("code", "is_core"))
    return state["modules"]


def _active_module_codes(company) -> set:
    """أكواد الموديولات المفعّلة للشركة — قراءة واحدة في الطلب."""
    state = _module_cache_state()
    key = getattr(company, "pk", None)
    codes = state["companies"].get(key)
    if codes is None:
        from modules.models import CompanyModule

        codes = set(
            CompanyModule.objects.filter(company=company, is_active=True).values_list("module__code", flat=True)
        )
        state["companies"][key] = codes
    return codes


def module_is_active_for_permissions(company, module_code: str) -> bool:
    """هل موديول الصلاحية مفعّل للشركة؟ (وحدات النواة دائمًا نعم.)

    الفحص هنا لا في طبقة الـDRF وحدها: مسارات كثيرة (المرفقات، تقارير،
    الدفتر، التدقيق) تستدعي user_has_permission مباشرة، فكانت تمرّ بعد
    تعطيل الموديول وتقرأ بياناته (M-030). ووحدة معطّلة تعني «لا واجهة
    ولا بيانات»، لا «واجهة بلا قائمة». وموديول غير معروف (كود جديد أو
    اختبار) لا يُحجب: الفحص هنا لإغلاق المعروف لا لفتح المجهول.

    القراءة من كاش الطلب (انظر _MODULE_CACHE أعلاه) بدل استعلامين لكل
    فحص — نفس النتيجة بالحرف، بلا استعلام لكل صف في التقارير.
    """
    if company is None or getattr(company, "pk", None) is None:
        return True
    is_core = _module_rows().get(module_code)
    if is_core is None or is_core:
        return True
    return module_code in _active_module_codes(company)


def user_has_permission(user, company, module_code: str, action: str, branch=UNSET_BRANCH) -> bool:
    """هل يملك المستخدم هذه الصلاحية في هذه الشركة (في الفرع النشط)؟

    موديول معطّل يُلغي صلاحيته ولو كانت مسندة: التعطيل يغلق البيانات
    لا القائمة فقط.
    """
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    if not module_is_active_for_permissions(company, module_code):
        return False
    return f"{module_code}:{action}" in get_user_permissions(user, company, branch)


def branch_scope_from_request(request):
    """الفرع النشط الذي تُحتسب به صلاحيات الطلب.

    يعيد فرعًا، أو ALL_BRANCHES حين يكون النطاق كل الفروع، أو None
    لمستخدم بلا فرع نشط. ترويسة غير صالحة أو فرع غير مسموح لا توسّع
    النطاق: نرجع لفرع المستخدم، والطلب نفسه يُرفض في مكانه.
    """
    if request is None:
        return UNSET_BRANCH
    from rest_framework.exceptions import APIException

    from core.permissions import branch_from_request

    try:
        active = branch_from_request(request)
    except APIException:
        return getattr(request.user, "branch", None)
    return ALL_BRANCHES if active is None else active


def permissions_for_request(request, company):
    """صلاحيات الطلب — تُحسب مرة واحدة لكل طلب بالفرع النشط.

    كانت تُحسب مرة لكل فحص: مسار واحد يمرّ على حراس عدة (الصف الواحد
    والفرع والشركة) فيُعاد بناء مجموعة الصلاحيات — بأدوارها واستعلاماتها —
    في كل مرة. تُخزَّن الآن لكل (طلب، شركة) بعد حسابها مرة.
    """
    scope = getattr(request, "_permission_branch_scope", UNSET_BRANCH)
    if scope is UNSET_BRANCH:
        scope = branch_scope_from_request(request)
        request._permission_branch_scope = scope
    cache = getattr(request, "_permission_cache", None)
    if cache is None:
        cache = {}
        request._permission_cache = cache
    key = (getattr(company, "pk", None), id(scope) if not hasattr(scope, "pk") else scope.pk)
    if key in cache:
        return cache[key]
    permissions = get_user_permissions(request.user, company, scope)
    cache[key] = permissions
    return permissions


def invalidate_request_permissions(request):
    """إبطال المخزون بعد تغيير أدوار داخل الطلب نفسه."""
    if request is not None and hasattr(request, "_permission_cache"):
        request._permission_cache = {}


def user_has_permission_in_request(request, company, module_code: str, action: str) -> bool:
    """فحص صلاحية داخل طلب — بنفس الفرع النشط الذي تُبنى به الواجهة."""
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    # موديول معطّل يغلق بياناته هنا أيضًا: المرفقات والتقارير تستدعي هذا
    # الفحص مباشرة فلا تمرّ بطبقة الصلاحيات التي تحرس الواجهات (M-030).
    if not module_is_active_for_permissions(company, module_code):
        return False
    return f"{module_code}:{action}" in permissions_for_request(request, company)


def permission_is_company_wide(user, company, module_code: str, action: str) -> bool:
    """هل الصلاحية ممنوحة على مستوى الشركة كلها، لا داخل فرع واحد؟

    الصلاحيات تُحسب بنطاق الفرع النشط: دور مسند لفرع يمنح صلاحياته في
    ذلك الفرع وحده. بعض العمليات ليست فرعية بطبيعتها — نسخة كاملة من
    قاعدة البيانات، استعادتها، تصفير الشركة، وإعداد المجدول — فلا يصح أن
    يملكها حاملُ دورٍ مقيّد بفرع ولو حمل صلاحيتها (backup:manage مثلًا):
    نطاقها الفعلي هو الشركة كلها لا فرعه.

    الشرط: الصلاحية ممنوحة من دور عام غير مرتبط بفرع، أو المستخدم يحمل
    core:branch_all (غير مقيّد بفرع أصلًا فتُحتسب أدواره كلها)، أو مشرف
    عام. يُحسب ذلك بنطاق «بلا فرع» في get_user_permissions: أدوار الشركة
    العامة وحدها، مع استثناء core:branch_all الموجود فيه أصلًا.
    """
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user.is_superuser:
        return True
    if company is None:
        return False
    return f"{module_code}:{action}" in get_user_permissions(user, company, None)


# ─── حراس تصعيد الصلاحيات في إسناد الأدوار ───────────────────────────────
# القاعدة: من يسند دورًا لا يمنح ما لا يملك. القارئ هنا يقارن بمجموعة
# صلاحيات الفاعل (get_user_permissions) بفرع الفاعل نفسه لا بالفرع
# النشط في ترويسة الطلب (permissions_for_request): ولو حُسب بالترويسة
# لتغيّر الحكم حسب الفرع الذي يقف عليه الفاعل في الواجهة — تفاوت غير
# مقصود. (دُمج مع فرع صلاحيات الفرع النشط، فالافتراضي هنا فرع المستخدم.)
# المقارنة أيضًا لا تعتمد على ترتيب أو «مستوى» مخزَّن على الدور: الدور
# الأعلى هو حرفيًا الدور الذي يحمل صلاحية لا يحملها الفاعل، فأي صلاحية
# زائدة تُرفض بالاسم في رسالة واضحة.


class PermissionEscalation(ValueError):
    """محاولة منح/سحب صلاحيات تتجاوز صلاحيات المُسنِد.

    صنف فرعي من ValueError ليبقى متوافقًا مع بقية رفض الخدمة، وتترجمه
    طبقة الـAPI إلى 403 برسالة عربية واضحة.
    """

    def __init__(self, message, missing=()):
        super().__init__(message)
        self.missing = list(missing)


def role_permission_codes(role) -> set[str]:
    """أكواد صلاحيات الدور ("module:action"). دور غير محفوظ = مجموعة فارغة."""
    if role is None or role.pk is None:
        return set()
    return {
        f"{module}:{action}"
        for module, action in RolePermission.objects.filter(role=role).values_list(
            "permission__module__code", "permission__action"
        )
    }


def _actor_permissions(actor, company) -> set[str]:
    """صلاحيات الفاعل في الشركة — بلا نطاق فرع (انظر الملاحظة أعلاه)."""
    if actor is None or not getattr(actor, "is_authenticated", False):
        return set()
    return get_user_permissions(actor, company)


def _role_assign_code() -> str:
    return f"{ROLE_ASSIGN_PERMISSION[0]}:{ROLE_ASSIGN_PERMISSION[1]}"


def _holds_role(actor, company, role) -> bool:
    return UserRole.objects.filter(user=actor, company=company, role=role).exists()


def _holds_role_code(actor, company, code) -> bool:
    return UserRole.objects.filter(user=actor, company=company, role__company=company, role__code=code).exists()


def assert_role_within_actor(actor, company, role, *, verb="إسناد"):
    """الدور لا يحمل أي صلاحية لا يملكها الفاعل — وإلا فهو دور أعلى منه."""
    if actor is None or getattr(actor, "is_superuser", False):
        return
    if company is None:
        raise PermissionEscalation("لا شركة محددة للطلب — لا يمكن التحقق من صلاحيات الإسناد.")
    extra = sorted(role_permission_codes(role) - _actor_permissions(actor, company))
    if extra:
        raise PermissionEscalation(
            f"لا يمكنك {verb} دور أعلى من دورك — فيه صلاحيات لا تملكها: {'، '.join(extra)}.",
            missing=extra,
        )


def assert_not_own_assignment(actor, user):
    """لا أحد يعدّل إسناد دوره هو بنفسه (إنشاء/تعديل/حذف)."""
    if actor is not None and user is not None and actor.pk == user.pk:
        raise PermissionEscalation("لا يمكنك تعديل إسناد دورك بنفسك — اطلب من مستخدم آخر يملك صلاحية إدارة الصلاحيات.")


def assert_can_assign_role(actor, user, role, company):
    """حارس الإسناد: بلا تعديل ذاتي، وبلا دور أعلى من المُسنِد، وبلا منح حساس.

    فحص «صلاحيات الدور ≤ صلاحيات المُسنِد» لا يكفي: دور قائم يحمل صلاحية
    حساسة (بيانات مرتبات، أو إدارة الصلاحيات نفسها) يمكن أن يكون داخل
    صلاحيات المُسنِد، فيسنده فيمنح الحساسة لغيره رغم أن السياسة تحصر
    منحها في المدير العام. الحارس هنا على محتوى الدور المُسنَد نفسه.
    """
    assert_not_own_assignment(actor, user)
    assert_role_within_actor(actor, company, role, verb="إسناد")
    assert_admin_only_grants(actor, company, _permission_codes([role.pk]))


def _admin_role_id(company):
    """معرّف دور admin في الشركة، أو None إن لم يوجد."""
    from .models import Role

    return Role.objects.filter(company=company, code="admin").values_list("pk", flat=True).first()


def assert_can_update_role_assignment(actor, assignment, role, company):
    """تعديل إسناد قائم: حماية حساب المدير، ومنع خفض آخر إسناد إدارة.

    فحص التصعيد على الدور الجديد وحده لا يرى أن الإسناد المعدَّل هو إسناد
    مدير الشركة: مدير فرع يغيّر دور مدير الشركة من admin إلى viewer يمرّ
    (viewer ليس أعلى من صلاحياته) فتُزال الإدارة من آخر مدير رغم وجود
    حماية منفصلة عند إيقاف/حذف الحساب. والحارسان هنا على نفس الحالة.
    """
    if actor is not None and getattr(actor, "is_superuser", False):
        return
    if assignment is None or assignment.pk is None or company is None:
        return
    admin_role_id = _admin_role_id(company)
    if admin_role_id is None:
        return
    was_admin = assignment.role_id == admin_role_id
    becomes_admin = role is not None and role.pk == admin_role_id
    if not was_admin or becomes_admin:
        return
    target = getattr(assignment, "user", None)
    remaining = (
        UserRole.objects.filter(
            company=company,
            role_id=admin_role_id,
            user__is_active=True,
        )
        .exclude(pk=assignment.pk)
        .exclude(user_id=getattr(target, "pk", None))
        .exists()
    )
    if not remaining:
        raise PermissionEscalation(
            "لا يمكن خفض آخر إسناد يمنح الإدارة في الشركة — عيّن مديرًا آخر أولًا ثم عدّل هذا الإسناد."
        )
    if is_effective_admin(target, company) and not is_effective_admin(actor, company):
        raise PermissionEscalation("حساب المدير محمي — لا تعديل إسناد دوره إلا مدير آخر في الشركة.")


def assert_role_not_branch_scoped_branch_all(role, branch):
    """دور يحمل core:branch_all لا يُسند على فرع — الإسناد العام وحده.

    الصلاحية نفسها غير قابلة للتقييد بفرع، وget_user_permissions تعامل
    صاحبها كنطاق «كل الفروع» فتُحتسب **كل** أدواره في كل فرع. إسنادها
    لفرع يُظهر في الشاشة قيدًا غير موجود.
    """
    if branch is None or role is None or role.pk is None:
        return
    # الشرط لا يعتمد على صف الصلاحية وحده: دور «مدير النظام» الافتراضي يملك
    # كل صلاحيات النظام بحكم تعريفه، ولو غاب صف core:branch_all من قاعدة
    # (بذر قديم/صلاحية محذوفة) لمرّ إسناده على فرع بلا رفض — وهو أخطر إسناد
    # في النظام. الحارس يقرأ الصلاحية صراحةً أو دور المدير الافتراضي.
    has_branch_all = "core:branch_all" in role_permission_codes(role) or (
        getattr(role, "code", None) == "admin" and getattr(role, "is_default", False)
    )
    if has_branch_all:
        raise PermissionEscalation(
            "الدور فيه صلاحية «كل الفروع» (core:branch_all) — تُسند على مستوى الشركة بلا فرع؛ "
            "الفرع لا يقيّدها ويوهم بقيد غير موجود."
        )


def assert_branch_within_actor(actor, company, branch, *, verb="إسناد"):
    """فرع الإسناد داخل نطاق الفاعل، والإسناد بلا فرع يحتاج صلاحية كل الفروع.

    الإسناد بلا فرع إسناد عام: أدواره تُحتسب في كل فروع الشركة (انظر
    _role_ids_for_scope)، فمن يسنده يمنح صلاحيات في فروع لا يديرها.
    والقاعدة نفسها على فرع آخر: فرع الفاعل وحده، ما لم يكن يملك
    «كل الفروع» (core:branch_all) فيسند في أي فرع أو بلا فرع.

    actor=None استدعاء داخلي (بذر/سكربتات) بلا مستخدم طالب — لا حارس حينها،
    كبقية حراس التصعيد في هذا الملف.
    """
    if actor is None or not getattr(actor, "is_authenticated", False):
        return
    if getattr(actor, "is_superuser", False):
        return
    if company is None:
        raise PermissionEscalation("لا شركة محددة للطلب — لا يمكن التحقق من نطاق فرع الإسناد.")
    from core.permissions import can_view_all_branches

    if can_view_all_branches(actor, company):
        return
    if branch is None:
        raise PermissionEscalation(
            f"{verb} بلا فرع إسناد عام على الشركة كلها — يحتاج صلاحية كل الفروع (core:branch_all)."
        )
    if getattr(actor, "branch_id", None) != branch.pk:
        raise PermissionEscalation(
            f"لا يمكنك {verb} دور في فرع خارج فرعك — {verb} أدوار فرع آخر يحتاج صلاحية كل الفروع (core:branch_all)."
        )


def assert_branch_unassigned(branch):
    """لا يُحذف فرع له إسنادات أدوار.

    إسناد الدور بلا فرع إسناد عام على الشركة كلها. فلو حُذف الفرع
    وصار فرع إسناداته NULL (SET_NULL سابقًا) لتحوّل مدير الفرع إلى
    مدير على كل الفروع بصمت — بلا خطأ ولا أثر. الحذف ممنوع حتى تُنقل
    الإسنادات إلى فرع آخر أو تُزال صراحةً.
    """
    if branch is None or branch.pk is None:
        return
    assigned = UserRole.objects.filter(branch=branch)
    count = assigned.count()
    if not count:
        return
    usernames = list(assigned.order_by("user__username").values_list("user__username", flat=True)[:3])
    more = " وآخرون" if count > len(usernames) else ""
    raise PermissionEscalation(
        f"الفرع مسند إليه {count} إسناد دور ({'، '.join(usernames)}{more}) — انقل هذه الإسنادات إلى فرع آخر "
        "أو أزلها أولًا؛ حذف الفرع الآن يجعل أدوارهم عامة على الشركة كلها."
    )


def assert_can_touch_admin_role(actor, company, role):
    """دور admin محمي: لا يعدّله ولا يحذفه إلا admin آخر في الشركة."""
    if actor is None or getattr(actor, "is_superuser", False):
        return
    if role is None or role.code != "admin":
        return
    if not _holds_role_code(actor, company, "admin"):
        raise PermissionEscalation("دور admin محمي — لا يعدّله أو يحذفه إلا admin آخر في الشركة.")


def assert_keeps_assign_permission(actor, company, role, new_codes):
    """لا تُزال صلاحية الإسناد من آخر دور يمنحها — وإلا أُغلق باب الإسناد في الشركة."""
    code = _role_assign_code()
    if company is None or role is None or role.pk is None:
        return
    if code not in role_permission_codes(role) or code in set(new_codes or []):
        return
    # الدور البديل لا يكفي أن يملك الصلاحية: لا بد أن يكون مسندًا لمستخدم
    # نشط فعليًا. دور غير مسند لا يفتح باب الإسناد لأحد، فاحتسابه يسمح
    # بإزالة الصلاحية من آخر دور مستخدم فعلًا ويقفل الباب بلا رجعة.
    still_granted = (
        RolePermission.objects.filter(
            permission__module__code=ROLE_ASSIGN_PERMISSION[0],
            permission__action=ROLE_ASSIGN_PERMISSION[1],
            role__company=company,
            role__user_roles__user__is_active=True,
        )
        .exclude(role=role)
        .exists()
    )
    if not still_granted:
        raise PermissionEscalation(
            "لا يمكن إزالة صلاحية إدارة الصلاحيات من آخر دور يمنحها — سيتوقف إسناد الأدوار في الشركة."
        )


def assert_not_stripping_own_role(actor, company, role, new_codes):
    """الفاعل لا يسحب من دوره صلاحية هو يعتمد عليها الآن (باب خفض/تصعيد ذاتي)."""
    if actor is None or company is None or role is None or role.pk is None:
        return
    if not _holds_role(actor, company, role):
        return
    lost = sorted(role_permission_codes(role) - set(new_codes or []))
    if not lost:
        return
    other_roles = (
        UserRole.objects.filter(user=actor, company=company).exclude(role=role).values_list("role_id", flat=True)
    )
    still_owned = {
        f"{module}:{action}"
        for module, action in RolePermission.objects.filter(role_id__in=list(other_roles)).values_list(
            "permission__module__code", "permission__action"
        )
    }
    gone = [code for code in lost if code not in still_owned]
    if gone:
        raise PermissionEscalation(
            f"لا يمكنك سحب صلاحيات من دورك أنت ({role.name_ar}): {'، '.join(gone)}. اطلب من مستخدم آخر.",
            missing=gone,
        )


# صلاحيات لا يمنحها إلا المدير العام (دور admin): بيانات مرتبات أفراد،
# فقرار منحها إداري — ولا يكفي أن يملكها الفاعل نفسه.
ADMIN_ONLY_GRANTS = frozenset(
    {
        "reports:view_payroll",
        "permissions:manage",
        # تفعيل/إيقاف الموديولات يغيّر شاشات الشركة كلها وقواعدها المحاسبية:
        # منحها قرار المدير العام (دور admin) وحده، كبقية صلاحيات المنح الحساسة.
        "modules:manage",
        # L-014: صلاحيات تتجاوز نطاق الفرع أو تمسّ النظام كله — منحها
        # لدور غير دور المدير كان يمرّ، فيصير حاملها يرى كل الفروع أو
        # يستعيد نسخة على كل الشركة أو يدير الحسابات العامة.
        "core:manage",
        "core:branch_all",
        "branch:all",
        "backup:restore",
    }
)


def assert_admin_only_grants(actor, company, new_codes):
    """منح الصلاحيات الحساسة (ADMIN_ONLY_GRANTS) مقصور على المدير العام."""
    sensitive = sorted({code for code in (new_codes or []) if code in ADMIN_ONLY_GRANTS})
    if not sensitive:
        return
    if actor is None or getattr(actor, "is_superuser", False):
        return
    if company is None:
        raise PermissionEscalation("لا شركة محددة للطلب — لا يمكن التحقق من صلاحيات المنح.")
    if not _holds_role_code(actor, company, "admin"):
        raise PermissionEscalation(
            f"منح {'، '.join(sensitive)} مقصور على المدير العام (دور admin) — حتى لو كنت تملك الصلاحية."
        )


def assert_can_write_role_permissions(actor, company, role, codes):
    """حارس كتابة صلاحيات دور: القديم والجديد كلاهما داخل صلاحيات الفاعل."""
    if actor is None or getattr(actor, "is_superuser", False):
        return
    if company is None:
        raise PermissionEscalation("لا شركة محددة للطلب — لا يمكن التحقق من صلاحيات الإسناد.")
    if role is not None and role.pk is not None:
        assert_can_touch_admin_role(actor, company, role)
        assert_role_within_actor(actor, company, role, verb="تعديل")
        assert_not_stripping_own_role(actor, company, role, codes)
        assert_keeps_assign_permission(actor, company, role, codes)
    extra = sorted({code for code in (codes or []) if code} - _actor_permissions(actor, company))
    if extra:
        raise PermissionEscalation(f"لا يمكنك منح صلاحيات لا تملكها: {'، '.join(extra)}.", missing=extra)
    # فوق قاعدة «لا تمنح ما لا تملك»: الصلاحيات الحساسة يمنحها المدير العام وحده.
    # الحارس على **الفرق** لا على كل الأكواد: دور فيه أصلاً reports:view_payroll
    # (مثل finance_manager) يبقى قابلاً للتعديل وإعادة التسمية من صاحب
    # permissions:edit؛ الممنوع هو إضافة الصلاحية لدور لا يملكها.
    previous = role_permission_codes(role) if role is not None and role.pk is not None else set()
    assert_admin_only_grants(actor, company, [code for code in (codes or []) if code not in previous])


def assert_role_unassigned(role):
    """لا يُحذف دور ما زال مصدرًا لصلاحيات أحد.

    حالتان تُبقيان الدور مصدرًا للصلاحيات:

    1. إسناد قائم (UserRole): حذفه يُسقط الإسناد (CASCADE) ويرجع المستخدم
       إلى حقل User.role القديم — احتياطي أوسع في حالات كثيرة (admin قديم
       = كل الصلاحيات).
    2. مستخدمون داخل الشركة بلا أي إسناد وحقل دورهم القديم يحمل كود هذا
       الدور: صلاحياتهم تأتي من خريطة الاحتياطي (DEFAULT_ROLE_PERMISSIONS)
       بكوده، فحذف الدور يتركهم على صلاحيات قديمة لا يقابلها دور في النظام.

    الحذف ممنوع في الحالتين حتى يُسند للمستخدمين دور صريح، فلا يتحوّل حذف
    دور إلى منح صلاحيات أو إبقائها على حالة قديمة بصمت.
    """
    if role is None or role.pk is None:
        return
    assigned = UserRole.objects.filter(role=role)
    count = assigned.count()
    if count:
        usernames = list(assigned.order_by("user__username").values_list("user__username", flat=True)[:3])
        more = " وآخرون" if count > len(usernames) else ""
        raise PermissionEscalation(
            f"الدور مسند إلى {count} مستخدم ({'، '.join(usernames)}{more}) — أزل الإسناد أولًا ثم احذفه؛ "
            "حذفه الآن يُسقط الإسناد ويعيد المستخدمين إلى حقل الدور القديم."
        )
    legacy = _legacy_users_of_role(role)
    if legacy:
        usernames = list(legacy.order_by("username").values_list("username", flat=True)[:3])
        more = " وآخرون" if legacy.count() > len(usernames) else ""
        raise PermissionEscalation(
            f"الدور ما زال مصدر صلاحيات {legacy.count()} مستخدم بلا إسناد "
            f"({'، '.join(usernames)}{more}) عبر حقل الدور القديم — حذفه يتركهم على صلاحيات قديمة "
            "لا يقابلها دور في النظام. أسند لهم دورًا صريحًا أولًا ثم احذفه."
        )


def _legacy_users_of_role(role):
    """مستخدمو الشركة الذين لا إسناد لهم وحقل دورهم القديم يحمل كود الدور.

    هؤلاء وحدهم يسقطون على احتياطي User.role داخل الشركة (انظر
    get_user_permissions)، فحذف الدور يتركهم على صلاحيات كود لم يبق له دور.
    ولا معنى للحارس لكود لا تقابله خريطة احتياطية (دور مخصص): صلاحيات
    صاحبه لا تتغيّر بحذف الدور أصلًا.
    """
    from core.models import User

    if role.company_id is None:
        return User.objects.none()
    if role.code not in _LEGACY_ROLE_CODES:
        return User.objects.none()
    return (
        User.objects.filter(company_id=role.company_id, role=role.code)
        .exclude(user_roles__company_id=role.company_id)
        .distinct()
    )


def assert_not_last_assignment(assignment):
    """لا يُحذف آخر إسناد دور لمستخدم داخل شركته.

    حذف آخر إسناد لا يعني «بلا صلاحيات»: get_user_permissions يسقط عندها
    إلى حقل User.role القديم (احتياطي DEFAULT_ROLE_PERMISSIONS) فيمنح
    صلاحيات لم تُسند. فالحذف ممنوع حتى يُسند للمستخدم دور آخر صراحةً.
    """
    if assignment is None or assignment.pk is None:
        return
    if (
        UserRole.objects.filter(user_id=assignment.user_id, company_id=assignment.company_id)
        .exclude(pk=assignment.pk)
        .exists()
    ):
        return
    username = getattr(getattr(assignment, "user", None), "username", "") or str(assignment.user_id)
    raise PermissionEscalation(
        f"لا يمكن حذف آخر إسناد دور للمستخدم {username} — بلا إسنادات يرجع النظام إلى حقل الدور القديم "
        "فيمنح صلاحيات غير مسندة. أسند له دورًا آخر أولًا ثم احذف هذا الإسناد."
    )


def _holds_admin_role(user, company):
    """هل يحمل المستخدم دور admin داخل الشركة (إسناد صريح)؟"""
    if user is None or company is None:
        return False
    return _holds_role_code(user, company, "admin")


def _legacy_fallback_applies(user, company):
    """هل يسقط المستخدم فعلًا على احتياطي حقل الدور القديم في هذه الشركة؟

    نفس شرط get_user_permissions: مستخدم الشركة نفسه بلا أي إسناد دور
    داخلها. إسناد عابر لحدود الشركة يمنع السقوط أصلًا (فلا صلاحيات)، ومن
    له إسناد داخلها يأخذ صلاحياته من الإسناد لا من الحقل القديم.
    """
    if user is None or getattr(user, "pk", None) is None or company is None:
        return False
    if getattr(user, "company_id", None) != company.pk:
        return False
    return not UserRole.objects.filter(user=user, company=company).exists()


def is_effective_admin(user, company):
    """هل يملك المستخدم سلطة الإدارة فعلًا في الشركة؟

    مصدران فقط: المشرف العام، وحامل دور admin بإسناد صريح — نفس مصدر
    حساب الصلاحيات في get_user_permissions. حقل User.role القديم لم يبق
    مصدرًا: هجرة permissions.0017 حوّلت أصحابه إلى إسنادات صريحة،
    والاحتياطي صار بلا أثر، فعدّ «مديرًا» بحقل لا يمنح شيئًا كان يترك
    الشركة بلا مدير فعلي بعد إغلاق آخر مدير حقيقي.
    """
    if user is None or getattr(user, "pk", None) is None:
        return False
    if getattr(user, "is_superuser", False):
        return True
    if company is None:
        return False
    return _holds_admin_role(user, company)


def assert_can_manage_admin_account(actor, target, company, *, verb="تعديل"):
    """حساب المشرف العام/المدير محمي من إدارة حساب عادية.

    إعادة تعيين كلمة المرور أو الإيقاف أو الحذف بصلاحية core:manage وحدها
    تجعل أي مدير مستخدمين قادرًا على الاستيلاء على حساب المشرف العام أو
    إغلاقه. الحارس: المشرف العام لا يمسّه إلا مشرف عام، وحساب دور admin
    لا يمسّه إلا مدير آخر في الشركة (أو مشرف عام).
    """
    if target is None:
        return
    if actor is not None and getattr(actor, "is_superuser", False):
        return
    if getattr(target, "is_superuser", False):
        raise PermissionEscalation(f"حساب المشرف العام محمي — لا {verb} إلا مشرف عام آخر.")
    # «مدير فعلي» لا «حامل إسناد admin»: المدير القديم (حقل User.role=admin
    # بلا إسناد) يأخذ كل الصلاحيات من الاحتياطي، فحمايته كالمدير المسند،
    # ويُقبل فاعلًا في إدارة حساب مدير آخر (وإلا بقي بلا مسار استعادة).
    if is_effective_admin(target, company) and not is_effective_admin(actor, company):
        raise PermissionEscalation(f"حساب المدير محمي — لا {verb} إلا مدير آخر في الشركة.")


def assert_binding_keeps_actor_scope(actor, target, company):
    """ضم حساب على مستوى الشركة إلى فرع الفاعل لا يكسبه صلاحيات جديدة.

    ربط حساب عام بفرع المدير («استكمال التعيين») يضع الحساب داخل نطاقه،
    فيستطيع بعده تصفير كلمة مروره والدخول به بكل صلاحيات الحساب — وهو
    نفس الاستيلاء الذي مُنع على مسار التصفير المباشر. فيُسمح بالربط فقط
    إذا كانت صلاحيات الحساب ضمن صلاحيات الفاعل، فلا يكسب بالربط صلاحية
    لم تكن له؛ وإلا ربَطه مدير الشركة.
    """
    if actor is None or target is None or company is None:
        return
    if getattr(actor, "is_superuser", False):
        return
    from core.permissions import can_view_all_branches

    if can_view_all_branches(actor, company):
        return
    extra = sorted(get_user_permissions(target, company) - get_user_permissions(actor, company))
    if extra:
        raise PermissionEscalation(
            "لا يمكنك ربط حساب على مستوى الشركة بفرعك وهو يملك صلاحيات لا تملكها: "
            f"{'، '.join(extra)} — يربطه مدير الشركة."
        )


def assert_not_last_admin(target, company):
    """لا يُحذف أو يُوقف آخر مدير نشط — وإلا أُغلق باب الإدارة في الشركة/النظام.

    يُطبَّق على إغلاق الحساب (الإيقاف والحذف) وحده: إعادة تعيين كلمة المرور
    لا تُنقص عدد المديرين، وهي طريق استعادة المدير الوحيد المقفل حسابه.
    """
    if target is None:
        return
    if not is_effective_admin(target, company):
        return
    if _active_admins(company).exclude(pk=target.pk).exists():
        return
    raise PermissionEscalation("لا يمكن حذف أو إيقاف آخر مدير نشط — عيّن مديرًا آخر أولًا ثم أعد المحاولة.")


def _active_admins(company):
    """المستخدمون النشطون الذين يديرون النظام فعلًا في نطاق الشركة.

    نفس مصدرَي is_effective_admin: مشرف عام، أو حامل دور admin مسند داخل
    الشركة. حقل الدور القديم لم يبق مصدرًا (هجرة permissions.0017).
    """
    from core.models import User

    admins = User.objects.filter(is_active=True)
    if company is None:
        return admins.filter(is_superuser=True).distinct()
    return admins.filter(
        Q(is_superuser=True)
        | Q(
            user_roles__company=company,
            user_roles__role__company=company,
            user_roles__role__code="admin",
        )
    ).distinct()


def assert_can_delete_role(actor, company, role):
    """حذف دور: لا دور أعلى، ولا دور يملكه الفاعل، ولا آخر دور يمنح الإسناد."""
    assert_can_touch_admin_role(actor, company, role)
    assert_role_within_actor(actor, company, role, verb="حذف")
    if actor is None or company is None or role is None or role.pk is None:
        return
    if _holds_role(actor, company, role):
        raise PermissionEscalation(
            "لا يمكنك حذف دور تملكه أنت — حذفه يُسقط إسنادك ويعيدك لحقل الدور القديم. اطلب من مستخدم آخر."
        )
    # إسنادات مستخدمين آخرين: الحذف يُسقطها ويرجعهم لحقل الدور القديم،
    # ومستخدمو الحقل القديم بكود الدور يبقون على صلاحيات قديمة.
    assert_role_unassigned(role)
    assert_keeps_assign_permission(actor, company, role, [])
