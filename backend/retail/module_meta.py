# بيان الموديول (MODULE_META) — المصدر الوحيد لتعريف هذا الموديول.
MODULE_META = {
    "code": "retail",
    "name_ar": "تجارة وتجزئة",
    "name_en": "Retail",
    "activity": "retail",
    "version": "1.0.0",
    "is_core": False,
    "dependencies": ["accounting", "treasury", "partners"],
    "description_ar": "المنتجات والباركود والمخزون وفواتير المبيعات ونقطة البيع.",
    "menus": [
        {"key": "products", "label_ar": "المنتجات", "path": "/retail/products", "icon": "box"},
        {"key": "invoices", "label_ar": "فواتير المبيعات", "path": "/retail/invoices", "icon": "receipt"},
        {"key": "pos", "label_ar": "نقطة البيع", "path": "/retail/pos", "icon": "pos"},
        {"key": "stock", "label_ar": "المخزون", "path": "/retail/stock", "icon": "warehouse"},
    ],
}
