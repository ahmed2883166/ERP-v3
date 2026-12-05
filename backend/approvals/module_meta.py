# بيان الموديول (MODULE_META) — الاعتمادات المالية.
MODULE_META = {
    "code": "approvals",
    "name_ar": "الاعتمادات المالية",
    "name_en": "Financial Approvals",
    "activity": None,  # من النواة.
    "version": "1.0.0",
    "is_core": True,
    # النواة فقط — لا تعتمد على نشاط اختياري (تجارة/شراء) حتى لا يسحب
    # تفعيل النواة ذلك النشاط لكل شركة (نفس خطأ تقارير المرحلة 7).
    # المستندات تُستورد كسولًا داخل الدوال، لا في بيان التبعيات.
    "dependencies": ["core", "partners", "treasury", "assets"],
    "description_ar": "سياسة اعتماد الخصومات وطلبات الاعتماد المالي "
    "العامة (فواتير شراء/أوامر شراء/مدفوعات/حركات خزينة/شراء أصول).",
    "menus": [
        {
            "key": "approval-requests",
            "label_ar": "طلبات الاعتماد المالي",
            "path": "/approvals/requests",
            "icon": "approvals",
        },
        {
            "key": "discount-policy",
            "label_ar": "سياسة اعتماد الخصومات",
            "path": "/approvals/discount-policy",
            "icon": "approvals",
        },
    ],
}
