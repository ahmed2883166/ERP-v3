# بيان الموديول (MODULE_META) — المصدر الوحيد لتعريف هذا الموديول.
MODULE_META = {
    "code": "foreigntrade",
    "name_ar": "استيراد وتصدير",
    "name_en": "Import & Export",
    "activity": "foreigntrade",
    "version": "1.0.0",
    "is_core": False,
    # يعتمد على المخزون (الاستلام بتكلفة واقعة) والشركاء (المورّد) والعملات.
    "dependencies": ["accounting", "partners", "retail", "warehouses", "currency"],
    "description_ar": "شحنات الاستيراد والتصدير: بوليصة وشحن ووصول، اعتماد مستندي، تجميع تكلفة واقعة، جمارك، وبيع الشحنة وربحيتها.",
    "menus": [
        {"key": "shipments", "label_ar": "الشحنات", "path": "/foreigntrade/shipments", "icon": "truck"},
        {
            "key": "letters-of-credit",
            "label_ar": "الاعتمادات المستندية",
            "path": "/foreigntrade/lcs",
            "icon": "receipt",
        },
        {
            "key": "lc-margins",
            "label_ar": "هامش الاعتمادات",
            "path": "/foreigntrade/lc-margins",
            "icon": "wallet",
        },
        {"key": "customs", "label_ar": "البيانات الجمركية", "path": "/foreigntrade/customs", "icon": "clipboard"},
        {
            "key": "cost-payments",
            "label_ar": "سداد مستحقات التكاليف",
            "path": "/foreigntrade/cost-payments",
            "icon": "receipt",
        },
        {
            "key": "profitability",
            "label_ar": "ربحية الشحنات",
            "path": "/foreigntrade/profitability",
            "icon": "chart",
        },
    ],
}
