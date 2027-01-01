# بيان الموديول (MODULE_META) — المصدر الوحيد لتعريف هذا الموديول.
MODULE_META = {
    "code": "services",
    "name_ar": "الخدمات",
    "name_en": "Services",
    "activity": "services",
    "version": "2.0.0",
    "is_core": False,
    "dependencies": ["accounting", "partners", "retail", "hr", "warehouses"],
    "description_ar": "عقود خدمة واشتراكات شهرية وأوامر شغل وتنفيذ بالخامات وفوترة وتقارير.",
    "menus": [
        {"key": "contracts", "label_ar": "عقود الخدمة", "path": "/services/contracts", "icon": "contract"},
        {"key": "subscription-invoices", "label_ar": "فواتير الاشتراكات", "path": "/services/dues", "icon": "receipt"},
        {"key": "service-orders", "label_ar": "أوامر الشغل", "path": "/services/orders", "icon": "wrench"},
        {"key": "service-reports", "label_ar": "تقارير الخدمات", "path": "/services/reports", "icon": "chart"},
    ],
}
