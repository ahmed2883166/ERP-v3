# بيان الموديول (MODULE_META) — المصدر الوحيد لتعريف هذا الموديول.
MODULE_META = {
    "code": "logistics",
    "name_ar": "نقل البضائع",
    "name_en": "Logistics",
    "activity": "logistics",
    "version": "1.0.0",
    "is_core": False,
    "dependencies": ["accounting", "partners"],
    "description_ar": "المركبات والسائقون والشحنات والرحلات (المرحلة 1: بيانات أساسية).",
    "menus": [
        {"key": "vehicles", "label_ar": "المركبات", "path": "/logistics/vehicles", "icon": "truck"},
        {"key": "shipments", "label_ar": "الشحنات", "path": "/logistics/shipments", "icon": "package"},
        {"key": "trips", "label_ar": "الرحلات", "path": "/logistics/trips", "icon": "route"},
    ],
}
