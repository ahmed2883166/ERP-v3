# بيان الموديول (MODULE_META) — المصدر الوحيد لتعريف هذا الموديول.
# محرك الموديولات نفسه موديول نواة (إدارة الموديولات من الواجهة).
MODULE_META = {
    "code": "modules",
    "name_ar": "إدارة الموديولات",
    "name_en": "Module Management",
    "activity": None,
    "version": "1.0.0",
    "is_core": True,
    "dependencies": ["core"],
    "description_ar": "محرك الموديولات: التفعيل والإيقاف والقوائم — مفعّل دائمًا.",
    "menus": [
        {"key": "modules", "label_ar": "إدارة الموديولات", "path": "/modules", "icon": "grid"},
    ],
}
