# بيان الموديول (MODULE_META) — مراكز التكلفة من النواة.
MODULE_META = {
    "code": "cost_centers",
    "name_ar": "مراكز التكلفة",
    "name_en": "Cost Centers",
    "activity": None,  # ليس نشاطًا اختياريًا — جزء من النواة.
    "version": "1.0.0",
    "is_core": True,
    # الاعتمادات تفعيلٌ فقط: النواة والمحاسبة من النواة.
    "dependencies": ["core", "accounting"],
    "description_ar": "مراكز التكلفة للمصروف التحليلي: إسناد اختياري "
    "لمصروفات سطور القيود إلى مركز، وتقرير المصروفات حسب المركز.",
    "menus": [
        {"key": "cost-centers", "label_ar": "مراكز التكلفة", "path": "/cost-centers", "icon": "layers"},
    ],
}
