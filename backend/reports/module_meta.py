# بيان الموديول (MODULE_META) — المصدر الوحيد لتعريف هذا الموديول.
MODULE_META = {
    "code": "reports",
    "name_ar": "التقارير والقوائم المالية",
    "name_en": "Reports & Financial Statements",
    # من النواة (المرحلة 7): القوائم المالية لكل شركة مهما كان نشاطها.
    # الاعتمادات نواة فقط — تقارير المبيعات/المخزون تقرأ جداول التجزئة
    # والمشتريات إن وُجدت، وتُرجع فارغًا بدونها؛ فلا يجوز أن يجرّ تفعيل
    # النواة معه موديولي نشاط (تجزئة/مشتريات) فتظهر قوائمهما لكل شركة.
    "activity": None,
    "version": "2.0.0",
    "is_core": True,
    "dependencies": ["accounting", "partners"],
    "description_ar": "قائمة الدخل والميزانية والتدفقات النقدية وميزان المراجعة وأعمار الذمم ومبيعات المنتجات والعملاء وتقييم المخزون — مع سنة المقارنة والنسب المالية — ودفتر الأستاذ العام والمساعد والمصروفات التحليلية حسب مراكز التكلفة.",
    "menus": [
        {"key": "income-statement", "label_ar": "قائمة الدخل", "path": "/reports/income-statement", "icon": "chart"},
        {"key": "balance-sheet", "label_ar": "الميزانية العمومية", "path": "/reports/balance-sheet", "icon": "chart"},
        {"key": "trial-balance", "label_ar": "ميزان المراجعة", "path": "/accounting/trial-balance", "icon": "scale"},
        {"key": "ar-aging", "label_ar": "أعمار الذمم المدينة", "path": "/reports/ar-aging", "icon": "clock"},
        {"key": "ap-aging", "label_ar": "أعمار الذمم الدائنة", "path": "/reports/ap-aging", "icon": "clock"},
        {
            "key": "medical-receivables-aging",
            "label_ar": "أعمار ذمم المرضى والتأمين",
            "path": "/reports/medical-receivables-aging",
            "activity": "medical",
            "icon": "clock",
        },
        {
            "key": "sales-by-product",
            "label_ar": "المبيعات حسب المنتج",
            "path": "/reports/sales-by-product",
            "activity": "retail",
            "icon": "box",
        },
        {
            "key": "sales-by-customer",
            "label_ar": "المبيعات حسب العميل",
            "path": "/reports/sales-by-customer",
            "activity": "retail",
            "icon": "user",
        },
        {
            "key": "sales-by-period",
            "label_ar": "المبيعات حسب الفترة",
            "path": "/reports/sales-by-period",
            "activity": "retail",
            "icon": "calendar",
        },
        {
            "key": "stock-report",
            "label_ar": "تقرير المخزون",
            "path": "/reports/stock",
            "activity": "retail",
            "icon": "warehouse",
        },
        {
            "key": "stock-ledger",
            "label_ar": "دفتر حركة المخزون",
            "path": "/reports/stock-ledger",
            "activity": "retail",
            "icon": "warehouse",
        },
        {
            "key": "dead-stock",
            "label_ar": "المخزون الراكد",
            "path": "/reports/dead-stock",
            "activity": "retail",
            "icon": "warehouse",
        },
        {
            "key": "inventory-turnover",
            "label_ar": "دوران المخزون",
            "path": "/reports/inventory-turnover",
            "activity": "retail",
            "icon": "gauge",
        },
        {
            "key": "batch-reconciliation",
            "label_ar": "مطابقة المخزون والتشغيلات",
            "path": "/reports/batch-reconciliation",
            "activity": "retail",
            "icon": "warehouse",
        },
        # المرحلة 7 — القوائم المالية بسنة المقارنة + النسب المالية.
        {"key": "cash-flow", "label_ar": "التدفقات النقدية", "path": "/reports/cash-flow", "icon": "cash"},
        {
            "key": "cash-flow-indirect",
            "label_ar": "التدفقات النقدية غير المباشرة",
            "path": "/reports/cash-flow-indirect",
            "icon": "cash",
        },
        {
            "key": "equity-statement",
            "label_ar": "التغيرات في حقوق الملكية",
            "path": "/reports/equity-statement",
            "icon": "chart",
        },
        {"key": "ratios", "label_ar": "النسب المالية", "path": "/reports/ratios", "icon": "gauge"},
        {
            "key": "working-capital",
            "label_ar": "رأس المال العامل",
            "path": "/reports/working-capital",
            "icon": "wallet",
        },
        {
            "key": "period-comparison",
            "label_ar": "مقارنة فترة بفترة",
            "path": "/reports/period-comparison",
            "icon": "chart",
        },
        # التقارير الضريبية حسب البلد.
        {"key": "payroll-tax", "label_ar": "ضريبة كسب العمل", "path": "/reports/payroll-tax", "icon": "receipt"},
        {
            "key": "social-insurance",
            "label_ar": "التأمينات الاجتماعية",
            "path": "/reports/social-insurance",
            "icon": "shield",
        },
        {"key": "sales-tax", "label_ar": "ضريبة المبيعات والمشتريات", "path": "/reports/sales-tax", "icon": "percent"},
        # دفتر الأستاذ العام + المساعد + المصروف التحليلي.
        {"key": "general-ledger", "label_ar": "دفتر الأستاذ العام", "path": "/reports/general-ledger", "icon": "book"},
        {
            "key": "partner-statement",
            "label_ar": "كشف حساب عميل/مورد",
            "path": "/reports/partner-statement",
            "icon": "user",
        },
        {
            "key": "partners-movements",
            "label_ar": "حركات العملاء والموردين",
            "path": "/reports/partners-movements",
            "icon": "book",
        },
        {
            "key": "patient-statement",
            "label_ar": "كشف حساب مريض",
            "path": "/reports/patient-statement",
            "activity": "medical",
            "icon": "user",
        },
        {
            "key": "analytical-expenses",
            "label_ar": "المصروفات التحليلية",
            "path": "/reports/analytical-expenses",
            "icon": "layers",
        },
        # شاشتان كانتا ناقصتين في الواجهة: مراجعة إعادة تصنيف فروق العملة
        # القديمة، والتزامات مقاولي الباطن (منفصلة عن تقرير الموردين).
        {
            "key": "fx-reclass-review",
            "label_ar": "مراجعة إعادة تصنيف فروق العملة",
            "path": "/reports/fx-reclass-review",
            "icon": "percent",
        },
        {
            "key": "subcontractor-payables",
            "label_ar": "التزامات مقاولي الباطن",
            "path": "/reports/subcontractor-payables",
            "activity": "contracting",
            "icon": "layers",
        },
        {
            "key": "project-profitability",
            "label_ar": "ربحية المشاريع",
            "path": "/reports/project-profitability",
            "activity": "contracting",
            "icon": "chart",
        },
        {
            "key": "purchase-price-variance",
            "label_ar": "انحراف أسعار الشراء",
            "path": "/reports/purchase-price-variance",
            "activity": "retail",
            "icon": "percent",
        },
        {
            "key": "top-suppliers",
            "label_ar": "أكبر الموردين إنفاقًا",
            "path": "/reports/top-suppliers",
            "activity": "retail",
            "icon": "layers",
        },
        # الحزمة (ب): تحليلات المشتريات.
        {
            "key": "purchase-analytics",
            "label_ar": "تحليلات المشتريات",
            "path": "/reports/purchase-analytics",
            "activity": "retail",
            "icon": "chart",
        },
    ],
}
