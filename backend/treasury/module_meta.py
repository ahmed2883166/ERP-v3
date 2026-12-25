# بيان الموديول (MODULE_META) — المصدر الوحيد لتعريف هذا الموديول.
MODULE_META = {
    "code": "treasury",
    "name_ar": "الخزينة والبنوك",
    "name_en": "Treasury",
    "activity": None,
    "version": "1.0.0",
    "is_core": True,
    "dependencies": ["accounting"],
    "description_ar": "حسابات النقدية والبنوك وحركات القبض والصرف.",
    "menus": [
        {"key": "treasury", "label_ar": "الخزينة والبنوك", "path": "/treasury", "icon": "wallet"},
        {
            "key": "treasury-daily-closing",
            "label_ar": "الإقفال اليومي للخزينة",
            "path": "/treasury/daily-closing",
            "icon": "check",
        },
    ],
}
