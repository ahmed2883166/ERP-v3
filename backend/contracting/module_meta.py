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
        {
            "key": "retention-releases",
            "label_ar": "صرف محتجَزات مقاولي الباطن",
            "path": "/contracting/retention-releases",
            "icon": "subpayment",
        },
        {
            "key": "penalty-settlements",
            "label_ar": "تسويات غرامات التأخير",
            "path": "/contracting/penalty-settlements",
            "icon": "billing",
        },
        {
            "key": "subcertificates",
            "label_ar": "شهادات مقاولي الباطن",
            "path": "/contracting/sub-certificates",
            "icon": "subcontract",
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
        {
            "key": "material-losses",
            "label_ar": "إتلاف وفاقد مواد",
            "path": "/contracting/material-losses",
            "icon": "material",
        },
        {
            "key": "resource-costs",
            "label_ar": "تكاليف العمالة والمعدات",
            "path": "/contracting/resource-costs",
            "icon": "cost",
        },
        {"key": "expenses", "label_ar": "مصروفات المشاريع", "path": "/contracting/expenses", "icon": "expense"},
        # «تقارير تكلفة المشاريع» اتشالت (٢٧/١٢): نفس الأرقام بقت في
        # «ربحية المشاريع» /reports/project-profitability بفلتر «المشروع»
        # — نفس دالة project_cost_report، ومالك واحد للتقرير.
    ],
}
