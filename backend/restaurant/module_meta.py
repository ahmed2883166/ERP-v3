# بيان الموديول (MODULE_META) — المصدر الوحيد لتعريف هذا الموديول.
#
# هذا الموديول مثال حيّ على سهولة إضافة نشاط جديد:
# أُضيف بتطبيق Django صغير + سطر واحد في modules/registry.py (MODULE_APPS)
# وبدون أي تعديل في core أو accounting أو أي موديول آخر.
# لحذفه: احذف مجلد restaurant + السطر من MODULE_APPS + شغّل migrate.
MODULE_META = {
    "code": "restaurant",
    "name_ar": "مطعم (مثال)",
    "name_en": "Restaurant (example)",
    "activity": "restaurant",
    "version": "1.0.0",
    "is_core": False,
    # موديول مثال: بيانات أساسية فقط، بلا قيود محاسبية (انظر models.py).
    "is_demo": True,
    "dependencies": ["accounting", "partners"],
    "description_ar": "قائمة طعام وطلبات طاولات — موديول مثال يوضح إضافة نشاط جديد في خطوتين.",
    "menus": [
        {"key": "menu-items", "label_ar": "قائمة الطعام", "path": "/restaurant/menu-items", "icon": "menu"},
        {"key": "orders", "label_ar": "طلبات الطاولات", "path": "/restaurant/orders", "icon": "order"},
    ],
}
