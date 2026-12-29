# بيان الموديول (MODULE_META) — المصدر الوحيد لتعريف هذا الموديول.
#
# موديول مطعم حقيقي: طلبات الطاولات ترحّل بيعًا وضريبة (2100) وخزينة،
# فليس نشاطًا توضيحيًا (قرار مراجعة ١٧/١٢ — قسم ١). لا مخزون ولا تكلفة
# بضاعة: الوصف لا يدّعي COGS (قرار ٢٠/١٢ — RES-11).
MODULE_META = {
    "code": "restaurant",
    "name_ar": "مطعم",
    "name_en": "Restaurant",
    "activity": "restaurant",
    "version": "1.0.0",
    "is_core": False,
    "is_demo": False,
    "dependencies": ["accounting", "partners"],
    # المشتريات حزمة مع المطعم (بند ٢٩): بلا purchasing لا يشتري المطعم
    # مكوناته ولا يربط شيكًا آجلًا بفاتورة ذمة. تُفعَّل بترخيص نشاط
    # المطعم نفسه (modules.services._activate_with_deps → covered_by).
    "bundled_modules": ["purchasing"],
    "description_ar": "قائمة طعام وطلبات طاولات — بيع وضريبة وخزينة في الدفاتر (بلا مخزون أو تكلفة بضاعة).",
    "menus": [
        {"key": "menu-items", "label_ar": "قائمة الطعام", "path": "/restaurant/menu-items", "icon": "menu"},
        {"key": "orders", "label_ar": "طلبات الطاولات", "path": "/restaurant/orders", "icon": "order"},
        {"key": "activity-report", "label_ar": "تقرير النشاط", "path": "/restaurant/reports/activity", "icon": "chart"},
    ],
}
