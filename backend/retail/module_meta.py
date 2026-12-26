# بيان الموديول (MODULE_META) — المصدر الوحيد لتعريف هذا الموديول.
MODULE_META = {
    "code": "retail",
    "name_ar": "تجارة وتجزئة",
    "name_en": "Retail",
    "activity": "retail",
    "version": "1.0.0",
    "is_core": False,
    "dependencies": ["accounting", "treasury", "partners"],
    # شاشات التجزئة لا تُعرض لعميل المطعم: المشتريات مفعّلة معه (لشراء
    # المكونات) وهي موديول نشاط «تجارة»، لكنه لم يشترِ نقطة بيع ولا
    # فواتير بيع ولا عروض أسعار (قرار ٢٢/١٢ — بند ٢٩).
    # الطبي والاستيراد كذلك: المشتريات تعتمد على موديول التجزئة (الأصناف)،
    # فشاشات نقطة البيع وفواتير البيع لا تخصهما (بند ٢٠).
    "hidden_for_activities": ["restaurant", "medical", "foreigntrade"],
    "description_ar": "المنتجات والباركود والمخزون وفواتير المبيعات ونقطة البيع، والمشتريات والتقارير التجارية.",
    "menus": [
        {"key": "products", "label_ar": "المنتجات", "path": "/retail/products", "icon": "box"},
        # وحدات القياس ومعامل التحويل (طلب أحمد ٢٠ ديسمبر ٢٠٢٦).
        {"key": "units", "label_ar": "وحدات القياس", "path": "/retail/units", "icon": "box"},
        {"key": "invoices", "label_ar": "فواتير المبيعات", "path": "/retail/invoices", "icon": "receipt"},
        {"key": "quotations", "label_ar": "عروض الأسعار", "path": "/retail/quotations", "icon": "quote"},
        {"key": "orders", "label_ar": "أوامر البيع", "path": "/retail/orders", "icon": "order"},
        {"key": "returns", "label_ar": "مرتجعات المبيعات", "path": "/retail/returns", "icon": "return"},
        {"key": "pos", "label_ar": "نقطة البيع", "path": "/retail/pos", "icon": "pos"},
        {"key": "stock", "label_ar": "المخزون", "path": "/retail/stock", "icon": "warehouse"},
        {
            "key": "opening-stock",
            "label_ar": "رصيد المخزون الافتتاحي",
            "path": "/retail/opening-stock",
            "icon": "clipboard",
        },
        {"key": "transfers", "label_ar": "تحويل بين فروع", "path": "/retail/transfers", "icon": "transfer"},
        {"key": "adjustments", "label_ar": "تسويات المخزون", "path": "/retail/adjustments", "icon": "adjust"},
        {"key": "receipts", "label_ar": "إيصالات العملاء", "path": "/retail/receipts", "icon": "receipt-cash"},
        {
            "key": "customer-advances",
            "label_ar": "الدفعات المقدمة من العملاء",
            "path": "/retail/customer-advances",
            "icon": "receipt-cash",
        },
        # الحزمة (ب): أذونات التسليم، الجرد الفعلي، سجل حركة المخزون، التشغيلات/السيريالات.
        {"key": "delivery-notes", "label_ar": "أذونات التسليم", "path": "/retail/delivery-notes", "icon": "truck"},
        {"key": "stock-counts", "label_ar": "الجرد الفعلي", "path": "/retail/stock-counts", "icon": "clipboard"},
        {
            "key": "stock-movements",
            "label_ar": "سجل حركة المخزون",
            "path": "/retail/stock-movements",
            "icon": "history",
        },
        {"key": "batches", "label_ar": "التشغيلات والسيريالات", "path": "/retail/batches", "icon": "barcode"},
        # طبقات التكلفة: كانت بياناتها تُقرأ من الـAPI بلا شاشة.
        {
            "key": "cost-layers",
            "label_ar": "طبقات تكلفة المخزون",
            "path": "/retail/cost-layers",
            "icon": "layers",
        },
        {
            "key": "nrv-assessments",
            "label_ar": "تقييم المخزون NRV",
            "path": "/retail/nrv-assessments",
            "icon": "adjust",
        },
    ],
}
