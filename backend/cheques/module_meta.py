# بيان الموديول (MODULE_META) — الشيكات الآجلة من النواة.
MODULE_META = {
    "code": "cheques",
    "name_ar": "الشيكات الآجلة",
    "name_en": "Cheques (PDCs)",
    "activity": None,  # ليس نشاطًا اختياريًا — جزء من النواة.
    "version": "1.0.0",
    "is_core": True,
    # الاعتمادات تفعيلٌ فقط: النواة من النواة.
    "dependencies": ["core", "accounting", "treasury", "partners"],
    "description_ar": "سجل شيكات واردة وصادرة: بلا قيد عند التسجيل، "
    "والتحصيل/الصرف قيد صريح عند الاستحقاق، والارتداد يعكس القيد.",
    "menus": [
        {"key": "cheques", "label_ar": "الشيكات", "path": "/cheques",
         "icon": "receipt"},
    ],
}
