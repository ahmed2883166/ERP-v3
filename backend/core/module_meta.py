# بيان الموديول (MODULE_META) — المصدر الوحيد لتعريف هذا الموديول.
# السجل المركزي (modules/registry.py) يقرأ هذا البيان تلقائيًا؛
# لا حاجة لأي تعديل في core أو accounting أو أي موديول آخر عند إضافة موديول جديد.
MODULE_META = {
    "code": "core",
    "name_ar": "النواة",
    "name_en": "Core",
    "activity": None,
    "version": "1.0.0",
    "is_core": True,
    "dependencies": [],
    "description_ar": "الشركات والفروع والمستخدمون والسنوات المالية — مفعّل دائمًا.",
    "menus": [
        {"key": "dashboard", "label_ar": "لوحة التحكم", "path": "/", "icon": "dashboard"},
        {"key": "companies", "label_ar": "الشركات والفروع", "path": "/core/companies", "icon": "building"},
        {
            "key": "users",
            "label_ar": "المستخدمون",
            "path": "/users",
            "icon": "users",
            # م١١ (قرار أحمد ٣٠/١٢): إدارة المستخدمين للمدير ومسؤول الموارد
            # البشرية — المشاهد لا يرى البند ولا الشاشة.
            "permission": "core:manage",
        },
    ],
}
