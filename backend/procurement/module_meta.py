# بيان الموديول (MODULE_META) — المشتريات الداخلية.
MODULE_META = {
    "code": "procurement",
    "name_ar": "المشتريات الداخلية",
    "name_en": "Procurement",
    "activity": None,  # من النواة.
    "version": "1.0.0",
    "is_core": True,
    # النواة لا تعتمد على موديول نشاط أبدًا: اعتماد purchasing/retail
    # هنا كان يسحب التجزئة والمشتريات لكل شركة عند تفعيل النواة
    # (انحدار — انظر alerts.tests.test_core_activation_does_not_drag_retail).
    # الاعتمادات على purchasing/retail مستوى كود (مفاتيح أجنبية)
    # لا تفعيل موديولات — فهي ليست في هذه القائمة.
    "dependencies": ["core"],
    "description_ar": "المشتريات الداخلية — حزمة النواقص العشرة.",
    "menus": [
        {
            "key": "purchase-requisitions",
            "label_ar": "طلبات الشراء الداخلية",
            "path": "/procurement/requisitions",
            "icon": "order",
        },
        {
            "key": "landed-costs",
            "label_ar": "التكاليف الإضافية",
            "path": "/procurement/landed-costs",
            "activity": "retail",
            "icon": "cost",
        },
        {
            "key": "customer-refunds",
            "label_ar": "استرداد نقدي للعملاء",
            "path": "/procurement/customer-refunds",
            "activity": "retail",
            "icon": "refund",
        },
        {
            "key": "supplier-refunds",
            "label_ar": "استرداد نقدي من الموردين",
            "path": "/procurement/supplier-refunds",
            "activity": "retail",
            "icon": "refund",
        },
        {
            "key": "service-acceptances",
            "label_ar": "استلام الخدمات",
            "path": "/procurement/service-acceptances",
            "icon": "accept",
        },
    ],
}
