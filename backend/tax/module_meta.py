# بيان الموديول (MODULE_META) — الضرائب (خصم المنبع وإقرار القيمة
# المضافة) من النواة.
MODULE_META = {
    "code": "tax",
    "name_ar": "الضرائب",
    "name_en": "Taxes",
    "activity": None,  # ليس نشاطًا اختياريًا — جزء من النواة.
    "version": "1.0.0",
    "is_core": True,
    # النواة فقط — لا تعتمد على نشاط اختياري (تجارة/شراء/خدمات)، حتى لا
    # يسحب تفعيل النواة ذلك النشاط لكل شركة (نفس خطأ تقارير المرحلة 7).
    # الفواتير تُستورد كسولًا داخل الدوال، لا في بيان التبعيات.
    "dependencies": ["core", "accounting"],
    "description_ar": "خصم المنبع على فواتير الشراء والبيع الآجل، وإقرار "
    "القيمة المضافة (ملء تلقائي + تقديم + تسوية).",
    "menus": [
        {"key": "vat-return", "label_ar": "إقرار القيمة المضافة",
         "path": "/tax/vat-return", "icon": "tax"},
        {"key": "withholding", "label_ar": "خصم المنبع",
         "path": "/tax/withholding", "icon": "tax"},
        {"key": "tax-codes", "label_ar": "أكواد ضريبية",
         "path": "/tax/tax-codes", "icon": "tax"},
    ],
}
