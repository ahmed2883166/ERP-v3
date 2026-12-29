# بيان الموديول (MODULE_META) — المصدر الوحيد لتعريف هذا الموديول.
MODULE_META = {
    "code": "partners",
    "name_ar": "العملاء والموردون",
    "name_en": "Partners",
    "activity": None,
    "version": "1.0.0",
    "is_core": True,
    "dependencies": ["accounting"],
    "description_ar": "بيانات العملاء والموردين وأرصدتهم الافتتاحية.",
    "menus": [
        {"key": "partners", "label_ar": "العملاء والموردون", "path": "/partners", "icon": "handshake"},
        # شاشة طرف واحدة تتفاعل مع كل موديول (٢٧/١٢): العميل بحد الائتمان
        # والمهلة، المورد بشروط التوريد، المقاول بالمحتجز والمستخلصات،
        # المريض بملفه وتأمينه، صاحب العربية بعربياته ومطالباته.
        # البند في موديول النواة (partners) عشان يظهر لكل شركة، وmodules_any
        # بيفتحه كمان لمن عنده صلاحية نوع واحد بس (مقاولات/طبي/نقل).
        {
            "key": "parties",
            "label_ar": "الأطراف",
            "path": "/parties",
            "icon": "user",
            "modules_any": ["partners", "contracting", "medical", "logistics"],
        },
        # مستندات العملاء والموردين: تخص كل شركة (ذمم مدينة/دائنة)، فمكانها
        # موديول النواة لا موديول تجارة/مشتريات. ``modules_any`` يبقي البند
        # ظاهرًا لمن يملك view على أحد الموديولين (التجزئة/المشتريات) كما كان.
        {
            "key": "receipts",
            "label_ar": "إيصالات العملاء",
            "path": "/retail/receipts",
            "icon": "receipt-cash",
            "modules_any": ["partners", "retail"],
        },
        {
            "key": "customer-advances",
            "label_ar": "الدفعات المقدمة من العملاء",
            "path": "/retail/customer-advances",
            "icon": "receipt-cash",
            "modules_any": ["partners", "retail"],
        },
        {
            "key": "payments",
            "label_ar": "مدفوعات الموردين",
            "path": "/purchasing/payments",
            "icon": "receipt-cash",
            "modules_any": ["partners", "purchasing"],
        },
        {
            "key": "supplier-advances",
            "label_ar": "دفعات مقدمة للموردين",
            "path": "/purchasing/supplier-advances",
            "icon": "wallet",
            "modules_any": ["partners", "purchasing"],
        },
    ],
}
