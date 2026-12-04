# بيان الموديول (MODULE_META) — مركز التنبيهات والتقويم الضريبي من النواة.
MODULE_META = {
    "code": "alerts",
    "name_ar": "مركز التنبيهات",
    "name_en": "Alerts Center",
    "activity": None,  # ليس نشاطًا اختياريًا — جزء من النواة.
    "version": "1.0.0",
    "is_core": True,
    # النواة فقط — لا تعتمد على نشاط اختياري (تجارة/شراء/خدمات)، حتى لا
    # يسحب تفعيل النواة ذلك النشاط لكل شركة (نفس خطأ تقارير المرحلة 7).
    "dependencies": ["core", "accounting", "accruals", "custody", "cheques",
                     "hr", "assets", "partners"],
    "description_ar": "تنبيهات محسوبة عند القراءة (مستحقات، عهد، شيكات، "
    "التزامات مرتبات، إقرارات ضريبية، تأمين أصول، حد ائتمان) — بلا "
    "مهام خلفية ولا بريد.",
    "menus": [
        {"key": "alerts", "label_ar": "التنبيهات", "path": "/alerts",
         "icon": "bell"},
    ],
}
