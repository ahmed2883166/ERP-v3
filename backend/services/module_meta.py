# بيان الموديول (MODULE_META) — المصدر الوحيد لتعريف هذا الموديول.
MODULE_META = {
    "code": "services",
    "name_ar": "الخدمات",
    "name_en": "Services",
    "activity": "services",
    "version": "1.0.0",
    "is_core": False,
    "dependencies": ["accounting", "partners"],
    "description_ar": "عقود الخدمة وأوامر الشغل (المرحلة 1: بيانات أساسية).",
    "menus": [
        {"key": "contracts", "label_ar": "عقود الخدمة", "path": "/services/contracts", "icon": "contract"},
        {"key": "service-orders", "label_ar": "أوامر الشغل", "path": "/services/orders", "icon": "wrench"},
    ],
}
