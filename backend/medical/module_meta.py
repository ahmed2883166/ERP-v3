# بيان الموديول (MODULE_META) — المصدر الوحيد لتعريف هذا الموديول.
MODULE_META = {
    "code": "medical",
    "name_ar": "القطاع الطبي",
    "name_en": "Medical",
    "activity": "medical",
    "version": "1.0.0",
    "is_core": False,
    "dependencies": ["accounting", "treasury"],
    # بند ٢٠: المشتريات حزمة مع النشاط — الطبي يشتري مستلزماته والخارجي
    # يشتري بضاعته، فالمشتريات تُفتح بترخيص النشاط نفسه لا بترخيص زيادة
    # (نفس مبدأ المطعم: بند ٢٩).
    "bundled_modules": ["purchasing"],
    "description_ar": "المرضى والمواعيد والزيارات والروشتات والفحوصات وفواتير الزيارات ومطالبات التأمين.",
    "menus": [
        {"key": "doctors", "label_ar": "الأطباء", "path": "/medical/doctors", "icon": "stethoscope"},
        {"key": "patients", "label_ar": "المرضى", "path": "/medical/patients", "icon": "patient"},
        {"key": "appointments", "label_ar": "المواعيد", "path": "/medical/appointments", "icon": "calendar"},
        {"key": "visits", "label_ar": "الزيارات", "path": "/medical/visits", "icon": "stethoscope"},
        {"key": "invoices", "label_ar": "فواتير الزيارات", "path": "/medical/invoices", "icon": "invoice"},
        {"key": "claims", "label_ar": "مطالبات التأمين", "path": "/medical/claims", "icon": "claim"},
        {"key": "packages", "label_ar": "الباقات العلاجية", "path": "/medical/packages", "icon": "package"},
        {"key": "patient-packages", "label_ar": "باقات المرضى", "path": "/medical/patient-packages", "icon": "package"},
        {"key": "patient-advances", "label_ar": "سلف المرضى", "path": "/medical/patient-advances", "icon": "wallet"},
        # ذمم التأمين الافتتاحية (البند ١٢): رصيد افتتاحي على شركة التأمين
        # يُخصم مع كل مطالبة تتغطى، ويظهر في أعمار الذمم — لا إيراد ولا تسوية.
        {
            "key": "insurance-opening-receivables",
            "label_ar": "ذمم التأمين الافتتاحية",
            "path": "/medical/insurance-opening-receivables",
            "icon": "invoice",
        },
        {
            "key": "claims-provisions",
            "label_ar": "مخصص المطالبات",
            "path": "/medical/claims-provisions",
            "icon": "shield",
        },
    ],
}
