# بيان الموديول (MODULE_META) — المصدر الوحيد لتعريف هذا الموديول.
MODULE_META = {
    "code": "contracting",
    "name_ar": "المقاولات",
    "name_en": "Contracting",
    "activity": "contracting",
    "version": "1.0.0",
    "is_core": False,
    "dependencies": ["accounting", "partners"],
    "description_ar": "المشاريع والعقود والمقايسات والمستخلصات ومقاولو الباطن وتكاليف المشاريع.",
    "menus": [
        {"key": "projects", "label_ar": "المشاريع", "path": "/contracting/projects", "icon": "project"},
        {"key": "contracts", "label_ar": "العقود", "path": "/contracting/contracts", "icon": "contract"},
        {"key": "boq", "label_ar": "المقايسات", "path": "/contracting/boq", "icon": "boq"},
        {
            "key": "subcontractors",
            "label_ar": "مقاولو الباطن",
            "path": "/contracting/subcontractors",
            "icon": "subcontractor",
        },
        {
            "key": "subcontracts",
            "label_ar": "عقود مقاولي الباطن",
            "path": "/contracting/sub-contracts",
            "icon": "subcontract",
        },
        {
            "key": "subpayments",
            "label_ar": "مدفوعات مقاولي الباطن",
            "path": "/contracting/sub-payments",
            "icon": "subpayment",
        },
        {"key": "billings", "label_ar": "المستخلصات", "path": "/contracting/billings", "icon": "billing"},
        {
            "key": "billing-adjustments",
            "label_ar": "بنود إضافات وخصومات",
            "path": "/contracting/billings/adjustments",
            "icon": "billing",
        },
        {
            "key": "material-issues",
            "label_ar": "صرفيات المواد",
            "path": "/contracting/material-issues",
            "icon": "material",
        },
        {"key": "expenses", "label_ar": "مصروفات المشاريع", "path": "/contracting/expenses", "icon": "expense"},
        {"key": "cost-report", "label_ar": "تقارير تكلفة المشاريع", "path": "/contracting/cost-report", "icon": "cost"},
    ],
}
