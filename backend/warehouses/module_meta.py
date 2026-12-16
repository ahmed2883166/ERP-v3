# بيان الموديول (MODULE_META) — المخازن ومواقع التخزين.
MODULE_META = {
    "code": "warehouses",
    "name_ar": "المخازن ومواقع التخزين",
    "name_en": "Warehouses",
    "activity": None,  # من النواة.
    "version": "1.0.0",
    "is_core": True,
    # النواة لا تعتمد على موديول نشاط أبدًا: اعتماد retail هنا كان
    # يسحب التجزئة لكل شركة عند تفعيل النواة (انحدار — انظر
    # alerts.tests.test_core_activation_does_not_drag_retail).
    "dependencies": ["core"],
    "description_ar": "المخازن ومواقع التخزين — حزمة النواقص العشرة.",
    "menus": [
        {
            "key": "warehouses",
            "label_ar": "إدارة المخازن",
            "path": "/warehouses/warehouses",
            "activity": "retail",
            "icon": "warehouse",
        },
        {
            "key": "warehouse-transfers",
            "label_ar": "تحويل بين مخازن",
            "path": "/warehouses/transfers",
            "activity": "retail",
            "icon": "transfer",
        },
    ],
}
