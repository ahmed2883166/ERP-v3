# بيان الموديول (MODULE_META) — المصدر الوحيد لتعريف هذا الموديول.
MODULE_META = {
    "code": "purchasing",
    "name_ar": "المشتريات",
    "name_en": "Purchasing",
    "activity": "retail",
    "version": "1.0.0",
    "is_core": False,
    "dependencies": ["accounting", "treasury", "partners", "retail"],
    "description_ar": "أوامر شراء، فواتير شراء واستلام بضاعة، مرتجعات موردين، ومدفوعات الموردين.",
    "menus": [
        {"key": "purchase-orders", "label_ar": "أوامر الشراء", "path": "/purchasing/orders", "icon": "order"},
        {"key": "purchase-invoices", "label_ar": "فواتير الشراء", "path": "/purchasing/invoices", "icon": "receipt"},
        {"key": "purchase-returns", "label_ar": "مرتجعات الموردين", "path": "/purchasing/returns", "icon": "return"},
        {"key": "supplier-payments", "label_ar": "مدفوعات الموردين", "path": "/purchasing/payments", "icon": "payment"},
        {
            "key": "supplier-advances",
            "label_ar": "دفعات مقدمة للموردين",
            "path": "/purchasing/supplier-advances",
            "icon": "payment",
        },
        # الحزمة (ب): طلبات عروض أسعار الموردين ومقارنتها.
        {"key": "supplier-rfqs", "label_ar": "طلبات عروض الأسعار", "path": "/purchasing/rfqs", "icon": "quote"},
        {
            "key": "goods-receipts",
            "label_ar": "أذونات استلام البضاعة",
            "path": "/purchasing/goods-receipts",
            "icon": "clipboard",
        },
        {
            "key": "branch-policies",
            "label_ar": "سياسات شراء الفروع",
            "path": "/purchasing/branch-policies",
            "icon": "rules",
        },
    ],
}
