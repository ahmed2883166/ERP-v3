# بيان الموديول (MODULE_META) — العملات الأجنبية وأسعار الصرف من النواة.
MODULE_META = {
    "code": "currency",
    "name_ar": "العملات الأجنبية",
    "name_en": "Foreign Currency",
    "activity": None,  # ليس نشاطًا اختياريًا — جزء من النواة.
    "version": "1.0.0",
    "is_core": True,
    # النواة فقط — لا تعتمد على نشاط اختياري (تجارة/شراء/خدمات)، حتى لا
    # يسحب تفعيل النواة ذلك النشاط لكل شركة (نفس خطأ تقارير المرحلة 7).
    "dependencies": ["core", "accounting"],
    "description_ar": "أسعار صرف يدوية حسب التاريخ، وقيود بعملات أجنبية، "
    "وإعادة تقييم الأرصدة الأجنبية بفروق عملة.",
    "menus": [
        {"key": "currency", "label_ar": "العملات وأسعار الصرف",
         "path": "/currency", "icon": "currency"},
    ],
}
