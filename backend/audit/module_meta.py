# بيان الموديول (MODULE_META) — سجل التدقيق من النواة.
MODULE_META = {
    "code": "audit",
    "name_ar": "سجل التدقيق",
    "name_en": "Audit Log",
    "activity": None,  # ليس نشاطًا اختياريًا — جزء من النواة.
    "version": "1.0.0",
    "is_core": True,
    # الاعتمادات تفعيلٌ فقط: النواة من النواة.
    "dependencies": ["core"],
    "description_ar": "سجل تدقيق غير قابل للتعديل: من فعل ماذا ومتى "
    "على كل مستند، مع سجل حياة كل مستند (قديم ← جديد).",
    "menus": [
        {"key": "audit-log", "label_ar": "سجل التدقيق", "path": "/audit-log", "icon": "list"},
    ],
}
