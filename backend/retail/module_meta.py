# بيان الموديول (MODULE_META) — المصدر الوحيد لتعريف هذا الموديول.
MODULE_META = {
    "code": "retail",
    "name_ar": "تجارة وتجزئة",
    "name_en": "Retail",
    "activity": "retail",
    "version": "1.0.0",
    "is_core": False,
    "dependencies": ["accounting", "treasury", "partners"],
    "description_ar": "المنتجات والباركود والمخزون وفواتير المبيعات ونقطة البيع، والمشتريات والتقارير التجارية.",
    "menus": [
        {"key": "products", "label_ar": "المنتجات", "path": "/retail/products", "icon": "box"},
        {"key": "invoices", "label_ar": "فواتير المبيعات", "path": "/retail/invoices", "icon": "receipt"},
        {"key": "quotations", "label_ar": "عروض الأسعار", "path": "/retail/quotations", "icon": "quote"},
        {"key": "orders", "label_ar": "أوامر البيع", "path": "/retail/orders", "icon": "order"},
        {"key": "returns", "label_ar": "مرتجعات المبيعات", "path": "/retail/returns", "icon": "return"},
        {"key": "pos", "label_ar": "نقطة البيع", "path": "/retail/pos", "icon": "pos"},
        {"key": "stock", "label_ar": "المخزون", "path": "/retail/stock", "icon": "warehouse"},
        {"key": "transfers", "label_ar": "تحويلات المخزون", "path": "/retail/transfers", "icon": "transfer"},
        {"key": "adjustments", "label_ar": "تسويات المخزون", "path": "/retail/adjustments", "icon": "adjust"},
        {"key": "receipts", "label_ar": "إيصالات العملاء", "path": "/retail/receipts", "icon": "receipt-cash"},
    ],
}
