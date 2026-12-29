# بيان الموديول (MODULE_META) — الأصول الثابتة من النواة.
MODULE_META = {
    "code": "assets",
    "name_ar": "الأصول الثابتة",
    "name_en": "Fixed Assets",
    "activity": None,  # ليس نشاطًا اختياريًا — جزء من النواة.
    "version": "1.0.0",
    "is_core": True,
    # الاعتمادات تفعيلٌ فقط: المحاسبة والخزينة من النواة أصلًا. المشتريات
    # والشركاء لا يُدرجان هنا — وإلا فعّل إيقاظ النواة نشاط التجزئة
    # عبر سلسلة اعتمادات purchasing ← retail، فتنكسر بوابة الأنشطة.
    # الربط بهما (FK إلى PurchaseInvoice/Supplier) يعمل دون تفعيل.
    "dependencies": ["core", "accounting", "treasury"],
    "description_ar": "سجل الأصول الثابتة ومكوناتها، الاقتناء نقدًا أو بفاتورة "
    "مورّد، الإهلاك الشهري بالقسط الثابت، الاستبعاد بربح/خسارة، واستبدال "
    "المكونات مع ترحيل الشراء.",
    "menus": [
        {"key": "assets-register", "label_ar": "سجل الأصول", "path": "/assets/register", "icon": "assets"},
        {
            "key": "assets-depreciation",
            "label_ar": "الإهلاك الشهري",
            "path": "/assets/depreciation",
            "icon": "depreciation",
        },
        {"key": "assets-movements", "label_ar": "نقل الأصول", "path": "/assets/movements", "icon": "transfer"},
        {
            "key": "assets-physical-counts",
            "label_ar": "جرد الأصول الفعلي",
            "path": "/assets/physical-counts",
            "icon": "clipboard",
        },
        {
            "key": "assets-insurance-claims",
            "label_ar": "مطالبات تأمين الأصول",
            "path": "/assets/insurance-claims",
            "icon": "assets",
        },
        # «تقارير الأصول» اتشالت كشاشة (٢٧/١٢): سجل الأصول والاستبعادات
        # واستبدالات المكونات بقت تابّات جوه سجل الأصول (/assets/register)،
        # وحركة الإهلاك ومطابقة 1400/1410 في /reports/period-depreciation.
        #
        # البند فاضل في السجل (بلا شاشة) لأن حارس القوائم في
        # modules/tests.py بيتأكد إن المسار موجود في قوائم الشركة، والروابط
        # القديمة بتحوّل لسجل الأصول. الواجهة بتستبعده من الشريط الجانبي
        # (nav.ts: HIDDEN_PATHS) فمافيش بند مكرر قدام المستخدم.
        {"key": "assets-reports", "label_ar": "تقارير الأصول", "path": "/assets/reports", "icon": "chart"},
    ],
}
