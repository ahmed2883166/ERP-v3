# بيان الموديول (MODULE_META) — المصدر الوحيد لتعريف هذا الموديول.
MODULE_META = {
    "code": "logistics",
    "name_ar": "نقل البضائع",
    "name_en": "Logistics",
    "activity": "logistics",
    "version": "2.1.0",
    "is_core": False,
    "dependencies": ["accounting", "partners", "retail", "hr", "treasury"],
    "description_ar": "وساطة نقل: بوالص شركات مشحون لها، أسعار خطوط، فوترة مجمعة، تسويات أصحاب عربيات وتأمين محتجَز، ومصروفات الرحلات وربحيتها وتكلفة الكيلومتر.",
    "menus": [
        {"key": "waybills", "label_ar": "البوالص", "path": "/logistics/waybills", "icon": "package"},
        {"key": "shipments", "label_ar": "الشحنات", "path": "/logistics/shipments", "icon": "package"},
        {"key": "cities", "label_ar": "مدن خطوط السير", "path": "/logistics/cities", "icon": "route"},
        {"key": "owners", "label_ar": "أصحاب العربيات", "path": "/logistics/owners", "icon": "truck"},
        {"key": "route_prices", "label_ar": "أسعار خطوط السير", "path": "/logistics/route-prices", "icon": "route"},
        {
            "key": "owner_settlements",
            "label_ar": "تسويات أصحاب العربيات",
            "path": "/logistics/owner-settlements",
            "icon": "wallet",
        },
        {"key": "claims", "label_ar": "المطالبات والخصومات", "path": "/logistics/claims", "icon": "warning"},
        {"key": "vehicles", "label_ar": "العربيات والسائقون", "path": "/logistics/vehicles", "icon": "truck"},
        {"key": "trips", "label_ar": "الرحلات ومصروفاتها", "path": "/logistics/trips", "icon": "route"},
        {
            "key": "trip_profitability",
            "label_ar": "ربحية الرحلات وتكلفة الكيلومتر",
            "path": "/logistics/trip-profitability",
            "icon": "chart",
        },
        {"key": "logistics_reports", "label_ar": "تقارير النقل", "path": "/logistics/reports", "icon": "chart"},
    ],
}
