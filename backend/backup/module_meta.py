# بيان الموديول (MODULE_META) — النسخ الاحتياطي والتصفير من النواة.
MODULE_META = {
    "code": "backup",
    "name_ar": "النسخ الاحتياطي والتصفير",
    "name_en": "Backup & Reset",
    "activity": None,  # ليس نشاطًا اختياريًا — جزء من النواة.
    "version": "1.0.0",
    "is_core": True,
    # الاعتمادات تفعيلٌ فقط: النواة من النواة.
    "dependencies": ["core"],
    "description_ar": "نسخة احتياطية كاملة من قاعدة البيانات (pg_dump) "
    "واستعادتها، وتصفير البرنامج مع نسخة احتياطية تلقائية قبل المسح.",
    "menus": [
        {"key": "backup", "label_ar": "النسخ الاحتياطي", "path": "/backup", "icon": "database"},
    ],
}
