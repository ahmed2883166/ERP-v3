# بيان الموديول (MODULE_META) — المصروفات المستحقة والمقدمة من النواة.
MODULE_META = {
    "code": "accruals",
    "name_ar": "المصروفات المستحقة والمقدمة",
    "name_en": "Accrued & Prepaid Expenses",
    "activity": None,  # ليس نشاطًا اختياريًا — جزء من النواة.
    "version": "1.0.0",
    "is_core": True,
    # الاعتمادات تفعيلٌ فقط: المحاسبة والخزينة من النواة أصلًا.
    "dependencies": ["core", "accounting", "treasury"],
    "description_ar": "المصروف المستحق (2120): تسجيل الاستحقاق ثم سداده "
    "من الخزينة على دفعات. والمصروف المقدم (1300): دفعه مقدمًا ثم "
    "استهلاكه شهريًا بالقسط الثابت — كلها بقيود مرحّلة وعكس بقيد عكسي.",
    "menus": [
        {"key": "accruals", "label_ar": "المصروفات المستحقة", "path": "/accruals", "icon": "accrual"},
        {"key": "prepaid", "label_ar": "المصروفات المقدمة", "path": "/prepaid", "icon": "prepaid"},
    ],
}
