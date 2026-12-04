# بيان الموديول (MODULE_META) — مطابقة البنك من النواة.
MODULE_META = {
    "code": "reconciliation",
    "name_ar": "مطابقة البنك",
    "name_en": "Bank Reconciliation",
    "activity": None,  # ليس نشاطًا اختياريًا — جزء من النواة.
    "version": "1.0.0",
    "is_core": True,
    # الاعتمادات تفعيلٌ فقط: النواة من النواة.
    "dependencies": ["core", "accounting", "treasury"],
    "description_ar": "مطابقة شهرية بين كشف البنك والدفاتر: بنود معلّقة "
    "وإيداعات بالطريق، وإكمال بفرق صفر فقط، بلا أي قيد محاسبي.",
    "menus": [
        {"key": "reconciliation", "label_ar": "مطابقة البنك",
         "path": "/reconciliation", "icon": "bank"},
    ],
}
