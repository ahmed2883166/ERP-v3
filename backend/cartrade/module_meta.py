MODULE_META = {
    "code": "cartrade",
    "name_ar": "تجارة السيارات",
    "name_en": "Vehicle Trading",
    "activity": "retail",
    "version": "1.0.0",
    "is_core": False,
    "dependencies": ["accounting", "partners", "treasury", "tax"],
    "description_ar": "شراء الشاحنات ورسملتها بالمصاريف وبيعها وحجزها وتقرير ربحية كل عربية.",
    "menus": [
        {"key": "vehicles", "label_ar": "السيارات", "path": "/cartrade/vehicles", "icon": "truck"},
        {"key": "purchases", "label_ar": "الشراء", "path": "/cartrade/purchases", "icon": "cart"},
        {"key": "expenses", "label_ar": "المصاريف", "path": "/cartrade/expenses", "icon": "receipt"},
        {"key": "sales", "label_ar": "البيع", "path": "/cartrade/sales", "icon": "sale"},
        {"key": "reservations", "label_ar": "الحجوزات", "path": "/cartrade/reservations", "icon": "calendar"},
        {"key": "profitability", "label_ar": "تقرير الربحية", "path": "/cartrade/profitability", "icon": "chart"},
    ],
}
