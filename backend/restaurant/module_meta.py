# بيان الموديول (MODULE_META) — المصدر الوحيد لتعريف هذا الموديول.
#
# موديول مطعم: طلبات الطاولات ترحّل بيعًا وضريبة (2100) وخزينة، فليس
# نشاطًا توضيحيًا (قرار مراجعة ١٧/١٢ — قسم ١).
#
# RES-1 (مراجعة ١٩/١٢): لا تكلفة بضاعة ولا مخزون ولا وصفات — لا BOM ولا
# خصم مخزون ولا قيد 5000/1200. الوصف لا يدّعيها حتى لا يَعِد المالك بما
# لا يحدث في دفاتره؛ وإذا بُنيت الوصفات والمخزون يُعاد الوصف معها.
MODULE_META = {
    "code": "restaurant",
    "name_ar": "مطعم",
    "name_en": "Restaurant",
    "activity": "restaurant",
    "version": "1.0.0",
    "is_core": False,
    "is_demo": False,
    "dependencies": ["accounting", "partners"],
    "description_ar": "قائمة طعام وطلبات طاولات — بيع وضريبة وخزينة في الدفاتر (بلا تكلفة بضاعة ولا مخزون).",
    "menus": [
        {"key": "menu-items", "label_ar": "قائمة الطعام", "path": "/restaurant/menu-items", "icon": "menu"},
        {"key": "orders", "label_ar": "طلبات الطاولات", "path": "/restaurant/orders", "icon": "order"},
    ],
}
