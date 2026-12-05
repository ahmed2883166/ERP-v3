# بيان الموديول (MODULE_META) — المصدر الوحيد لتعريف هذا الموديول.
MODULE_META = {
    "code": "logistics",
    "name_ar": "نقل البضائع",
    "name_en": "Logistics",
    "activity": "logistics",
    "version": "2.0.0",
    "is_core": False,
    "dependencies": ["accounting", "partners", "retail", "hr", "treasury"],
    "description_ar": "وساطة نقل: بوالص شركات مشحون لها، أسعار خطوط، فوترة مجمعة، تسويات أصحاب عربيات وتأمين محتجَز.",
    "menus": [
        {"key": "waybills", "label_ar": "البوالص", "path": "/logistics/waybills", "icon": "package"},
        {"key": "route_prices", "label_ar": "أسعار خطوط السير", "path": "/logistics/route-prices", "icon": "route"},
        {
            "key": "owner_settlements",
            "label_ar": "تسويات أصحاب العربيات",
            "path": "/logistics/owner-settlements",
            "icon": "wallet",
        },
        {"key": "claims", "label_ar": "المطالبات والخصومات", "path": "/logistics/claims", "icon": "warning"},
        {"key": "vehicles", "label_ar": "العربيات والسائقون", "path": "/logistics/vehicles", "icon": "truck"},
        {"key": "logistics_reports", "label_ar": "تقارير النقل", "path": "/logistics/reports", "icon": "chart"},
    ],
}
