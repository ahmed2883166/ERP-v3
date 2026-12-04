# بيان الموديول (MODULE_META) — قوائم الأسعار.
MODULE_META = {
    "code": "price_lists",
    "name_ar": "قوائم الأسعار",
    "name_en": "Price Lists",
    "activity": "retail",  # يُفعَّل مع نشاط التجارة والتجزئة.
    "version": "1.0.0",
    "is_core": False,
    "dependencies": ["core", "partners", "retail"],
    "description_ar": "قوائم أسعار بيع وشراء مسماة (افتراضية أو لكل شريك)، "
    "تُحلّ أسعار بنود الفواتير والأوامر تلقائيًا.",
    "menus": [
        {"key": "price_lists", "label_ar": "قوائم الأسعار",
         "path": "/price-lists", "icon": "price-list"},
    ],
}
