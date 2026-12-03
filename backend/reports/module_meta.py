# بيان الموديول (MODULE_META) — المصدر الوحيد لتعريف هذا الموديول.
MODULE_META = {
    "code": "reports",
    "name_ar": "التقارير التجارية",
    "name_en": "Commercial Reports",
    "activity": "retail",
    "version": "1.0.0",
    "is_core": False,
    "dependencies": ["accounting", "retail", "purchasing", "partners"],
    "description_ar": "قائمة الدخل والميزانية وأعمار الذمم ومبيعات المنتجات والعملاء وتقييم المخزون.",
    "menus": [
        {"key": "income-statement", "label_ar": "قائمة الدخل", "path": "/reports/income-statement", "icon": "chart"},
        {"key": "balance-sheet", "label_ar": "الميزانية العمومية", "path": "/reports/balance-sheet", "icon": "chart"},
        {"key": "ar-aging", "label_ar": "أعمار الذمم المدينة", "path": "/reports/ar-aging", "icon": "clock"},
        {"key": "sales-by-product", "label_ar": "المبيعات حسب المنتج", "path": "/reports/sales-by-product", "icon": "box"},
        {"key": "sales-by-customer", "label_ar": "المبيعات حسب العميل", "path": "/reports/sales-by-customer", "icon": "user"},
        {"key": "sales-by-period", "label_ar": "المبيعات حسب الفترة", "path": "/reports/sales-by-period", "icon": "calendar"},
        {"key": "stock-report", "label_ar": "تقرير المخزون", "path": "/reports/stock", "icon": "warehouse"},
    ],
}
