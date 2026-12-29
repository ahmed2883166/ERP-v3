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
        # كشف حساب واحد بنوع الطرف (٢٧/١٢): بدل ٤ شاشات (عميل/مورد ·
        # مقاول باطن · مريض · موظف). نفس الـAPI لكل نوع، والتابات بتظهر
        # حسب صلاحية موديول النوع.
        # تقارير كانت بلا شاشة (٢٧/١٢): الـAPI موجود ومختبَر، والشاشة ناقصة.
        {
            "key": "control-account-gaps",
            "label_ar": "فجوات الحسابات الرقابية",
            "path": "/reports/control-account-gaps",
            "icon": "scale",
        },
        {
            "key": "reorder-suggestions",
            "label_ar": "مقترحات إعادة الطلب",
            "path": "/reports/reorder-suggestions",
            "activity": "retail",
            "module": "retail",
            # تقارير المخزون تُفتح بصلاحية المخازن كمان، لا retail وحدها:
            # مستخدم عنده warehouses:view (بلا retail:view) يراها.
            "modules_any": ["warehouses", "retail"],
            "icon": "box",
        },
        {
            "key": "inventory-book-value-reconciliation",
            "label_ar": "مطابقة قيمة المخزون بالدفتر",
            "path": "/reports/inventory-book-value-reconciliation",
            "activity": "retail",
            "module": "retail",
            # تقارير المخزون تُفتح بصلاحية المخازن كمان، لا retail وحدها:
            # مستخدم عنده warehouses:view (بلا retail:view) يراها.
            "modules_any": ["warehouses", "retail"],
            "icon": "warehouse",
        },
        {
            "key": "statement",
            "label_ar": "كشف حساب",
            "path": "/reports/statement",
            "icon": "book",
            # modules_any: البند كان ٤ شاشات، منها «الكشف السنوي للموظف» تحت
            # الموارد البشرية. من غير ده مستخدم HR لوحده كان هيفقد البند بعد
            # الدمج — فيفضل ظاهرًا لأي موديول من الأربعة.
            "modules_any": ["hr", "partners", "contracting", "medical"],
        },
        # «أعمار الذمم المدينة» و«أعمار الذمم الدائنة» ما بقوش شاشتين (٢٧/١٢):
        # نفس الأرقام بقت في «أعمار موحدة» — بينادي دالتي ar_aging/ap_aging
        # نفسيهما ويعرض الجانبين مع سطر تسوية 1100/2000، فمافيش تكرار.
        {
            "key": "medical-receivables-aging",
            "label_ar": "أعمار ذمم المرضى والتأمين",
            "path": "/reports/medical-receivables-aging",
            "activity": "medical",
            "module": "medical",
            "icon": "clock",
        },
        {
            "key": "sales-by-product",
            "label_ar": "المبيعات حسب المنتج",
            "path": "/reports/sales-by-product",
            "activity": "retail",
            "module": "retail",
            "icon": "box",
        },
        {
            "key": "sales-by-customer",
            "label_ar": "المبيعات حسب العميل",
            "path": "/reports/sales-by-customer",
            "activity": "retail",
            "module": "retail",
            "icon": "user",
        },
        {
            "key": "sales-by-period",
            "label_ar": "المبيعات حسب الفترة",
            "path": "/reports/sales-by-period",
            "activity": "retail",
            "module": "retail",
            "icon": "calendar",
        },
        {
            "key": "stock-report",
            "label_ar": "تقرير المخزون",
            "path": "/reports/stock",
            "activity": "retail",
            "module": "retail",
            # تقارير المخزون تُفتح بصلاحية المخازن كمان، لا retail وحدها:
            # مستخدم عنده warehouses:view (بلا retail:view) يراها.
            "modules_any": ["warehouses", "retail"],
            "icon": "warehouse",
        },
        {
            "key": "stock-ledger",
            "label_ar": "دفتر حركة المخزون",
            "path": "/reports/stock-ledger",
            "activity": "retail",
            "module": "retail",
            # تقارير المخزون تُفتح بصلاحية المخازن كمان، لا retail وحدها:
            # مستخدم عنده warehouses:view (بلا retail:view) يراها.
            "modules_any": ["warehouses", "retail"],
            "icon": "warehouse",
        },
        {
            "key": "unified-aging",
            "label_ar": "أعمار موحدة (عملاء وموردون)",
            "path": "/reports/unified-aging",
            "icon": "clock",
        },
        {
            "key": "period-depreciation",
            "label_ar": "إهلاك الفترة ومطابقة 1400/1410",
            "path": "/reports/period-depreciation",
            # تقرير موديول نواة: يظهر بس لو الشركة عندها بياناته فعلًا
            # (٢٨/١٢) — مايصحّش يظهر فاضي لشركة بلا موظفين/أصول/عهد.
            "requires_data": "assets",
            "icon": "chart",
        },
        {
            "key": "custody-petty-cash-aging",
            "label_ar": "أعمار العهد والنثريات",
            "path": "/reports/custody-petty-cash-aging",
            # تقرير موديول نواة: يظهر بس لو الشركة عندها بياناته فعلًا
            # (٢٨/١٢) — مايصحّش يظهر فاضي لشركة بلا موظفين/أصول/عهد.
            "requires_data": "custody",
            "icon": "clock",
        },
        {
            "key": "activity-profitability",
            "label_ar": "ربحية النشاط الموحدة",
            "path": "/reports/activity-profitability",
            "icon": "chart",
        },
        {
            "key": "sales-by-invoice",
            "label_ar": "ربحية الفواتير",
            "path": "/reports/sales-by-invoice",
            "activity": "retail",
            "module": "retail",
            "icon": "chart",
        },
        {
            "key": "dead-stock",
            "label_ar": "المخزون الراكد",
            "path": "/reports/dead-stock",
            "activity": "retail",
            "module": "retail",
            # تقارير المخزون تُفتح بصلاحية المخازن كمان، لا retail وحدها:
            # مستخدم عنده warehouses:view (بلا retail:view) يراها.
            "modules_any": ["warehouses", "retail"],
            "icon": "warehouse",
        },
        {
            "key": "inventory-turnover",
            "label_ar": "دوران المخزون",
            "path": "/reports/inventory-turnover",
            "activity": "retail",
            "module": "retail",
            # تقارير المخزون تُفتح بصلاحية المخازن كمان، لا retail وحدها:
            # مستخدم عنده warehouses:view (بلا retail:view) يراها.
            "modules_any": ["warehouses", "retail"],
            "icon": "gauge",
        },
        {
            "key": "batch-reconciliation",
            "label_ar": "مطابقة المخزون والتشغيلات",
            "path": "/reports/batch-reconciliation",
            "activity": "retail",
            "module": "retail",
            # تقارير المخزون تُفتح بصلاحية المخازن كمان، لا retail وحدها:
            # مستخدم عنده warehouses:view (بلا retail:view) يراها.
            "modules_any": ["warehouses", "retail"],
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
        {
            "key": "payroll-tax",
            "label_ar": "تقرير ضريبة كسب العمل",
            "description_ar": "حركة الضريبة المستحقة والمسددة",
            "path": "/reports/payroll-tax",
            "icon": "receipt",
        },
        {
            "key": "doctor-revenue",
            "label_ar": "إيراد الأطباء",
            "description_ar": "عدد الزيارات وقيمة الكشف والإيراد وحصة كل طبيب",
            "path": "/reports/doctor-revenue",
            "module": "medical",
            "icon": "users",
        },
        {
            "key": "employee-earnings",
            "label_ar": "بيان استحقاقات الموظفين",
            "description_ar": "الأساسي والبدلات وإجمالي استحقاق كل موظف عن فترة",
            "path": "/reports/employee-earnings",
            "icon": "users",
        },
        {
            "key": "social-insurance",
            "label_ar": "تقرير التأمينات",
            "description_ar": "حركة استقطاعات التأمينات وسدادها",
            "path": "/reports/social-insurance",
            "icon": "shield",
        },
        {
            "key": "salary-increases",
            "label_ar": "تقرير العلاوات",
            "description_ar": "الأساسي والعلاوة والأساسي الجديد لكل قرار زيادة مطبَّق",
            "path": "/reports/salary-increases",
            "icon": "trending-up",
        },
        {"key": "sales-tax", "label_ar": "ضريبة المبيعات والمشتريات", "path": "/reports/sales-tax", "icon": "percent"},
        # دفتر الأستاذ العام + المساعد + المصروف التحليلي.
        {"key": "general-ledger", "label_ar": "دفتر الأستاذ العام", "path": "/reports/general-ledger", "icon": "book"},
        {
            "key": "partners-movements",
            "label_ar": "حركات العملاء والموردين",
            "path": "/reports/partners-movements",
            "icon": "book",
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
            "module": "contracting",
            "icon": "layers",
        },
        {
            "key": "project-profitability",
            "label_ar": "ربحية المشاريع",
            "path": "/reports/project-profitability",
            "activity": "contracting",
            "module": "contracting",
            "icon": "chart",
        },
        {
            "key": "service-contract-profitability",
            "label_ar": "ربحية العقود الخدمية",
            "path": "/reports/service-contract-profitability",
            "activity": "services",
            "module": "services",
            "icon": "chart",
        },
        {
            "key": "owner-profitability",
            "label_ar": "ربحية أصحاب العربيات",
            "path": "/reports/owner-profitability",
            "activity": "logistics",
            "module": "logistics",
            "icon": "chart",
        },
        {
            "key": "purchase-price-variance",
            "label_ar": "انحراف أسعار الشراء",
            "path": "/reports/purchase-price-variance",
            # تقرير مشتريات: يتصفّى بالموديول (purchasing/retail) لا بالنشاط —
            # شركة المطعم بتشتري وموديول المشتريات مفعّل عندها بلا نشاط retail.
            "module": "retail",
            # تقارير مشتريات: تفتح بصلاحية المشتريات كمان، فشركة مطعم/طبي/
            # مقاولات بتشتري فعلًا (purchasing كوريث لـretail) تشوفها.
            "modules_any": ["purchasing", "retail"],
            "icon": "percent",
        },
        {
            "key": "top-suppliers",
            "label_ar": "أكبر الموردين إنفاقًا",
            "path": "/reports/top-suppliers",
            # تقرير مشتريات: يتصفّى بالموديول (purchasing/retail) لا بالنشاط —
            # شركة المطعم بتشتري وموديول المشتريات مفعّل عندها بلا نشاط retail.
            "module": "retail",
            # تقارير مشتريات: تفتح بصلاحية المشتريات كمان، فشركة مطعم/طبي/
            # مقاولات بتشتري فعلًا (purchasing كوريث لـretail) تشوفها.
            "modules_any": ["purchasing", "retail"],
            "icon": "layers",
        },
        # الحزمة (ب): تحليلات المشتريات.
        {
            "key": "purchase-analytics",
            "label_ar": "تحليلات المشتريات",
            "path": "/reports/purchase-analytics",
            # تقرير مشتريات: يتصفّى بالموديول (purchasing/retail) لا بالنشاط —
            # شركة المطعم بتشتري وموديول المشتريات مفعّل عندها بلا نشاط retail.
            "module": "retail",
            # تقارير مشتريات: تفتح بصلاحية المشتريات كمان، فشركة مطعم/طبي/
            # مقاولات بتشتري فعلًا (purchasing كوريث لـretail) تشوفها.
            "modules_any": ["purchasing", "retail"],
            "icon": "chart",
        },
    ],
}
