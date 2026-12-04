# بيان الموديول (MODULE_META) — العهد من النواة.
MODULE_META = {
    "code": "custody",
    "name_ar": "العهد",
    "name_en": "Custody",
    "activity": None,  # ليس نشاطًا اختياريًا — جزء من النواة.
    "version": "1.0.0",
    "is_core": True,
    # الاعتمادات تفعيلٌ فقط: المحاسبة والخزينة والموارد البشرية من النواة.
    "dependencies": ["core", "accounting", "treasury", "hr"],
    "description_ar": "عهد الموظفين: صرف عهدة من الخزينة (1160)، تسويتها "
    "بمصروفات موثقة بإيصالات، رد المتبقي نقدًا، والمصروف الزائد مستحق "
    "للموظف (2200) — كلها بقيود مرحّلة وعكس بقيد عكسي.",
    "menus": [
        {"key": "custody", "label_ar": "العهد", "path": "/custody", "icon": "wallet"},
    ],
}
