# بيان الموديول — جاهزية الربط الاختياري (فاتورة إلكترونية / زكاة / بصمة).
# كل الربط اختياري: غيابه لا يعطّل الفوترة ولا الحضور اليدوي أبدًا.
#
# ``feature`` على بند القائمة يحيل إلى جدول بنود البلد الواحد
# (core/country_features.py): البند لا يظهر إلا لبلاد ذلك البند، والسيرفر
# يرفضه لغيرها. ضريبة الزكاة للسعودية والخليج فقط.
MODULE_META = {
    "code": "integrations",
    "name_ar": "جاهزية الربط",
    "name_en": "Integration Readiness",
    "activity": None,
    "version": "1.0.0",
    "is_core": True,
    "dependencies": ["core", "accounting"],
    "description_ar": "تجهيز ربط الفاتورة الإلكترونية (مصر ETA / السعودية ZATCA) وضريبة الزكاة وبصمة الحضور — كله اختياري ولا يعطّل العمل عند غيابه.",
    "menus": [
        {"key": "e-invoice", "label_ar": "الفاتورة الإلكترونية", "path": "/integrations/e-invoice", "icon": "tax"},
        {
            "key": "zakat",
            "label_ar": "ضريبة الزكاة",
            "path": "/integrations/zakat",
            "icon": "tax",
            "feature": "zakat",
        },
        {"key": "fingerprint", "label_ar": "بصمة الحضور", "path": "/integrations/fingerprint", "icon": "clock"},
    ],
}
