# بيان الموديول (MODULE_META) — المصدر الوحيد لتعريف هذا الموديول.
MODULE_META = {
    "code": "medical",
    "name_ar": "القطاع الطبي",
    "name_en": "Medical",
    "activity": "medical",
    "version": "1.0.0",
    "is_core": False,
    "dependencies": ["accounting", "treasury"],
    "description_ar": "المرضى والمواعيد والزيارات والروشتات والفحوصات وفواتير الزيارات ومطالبات التأمين.",
    "menus": [
        {"key": "patients", "label_ar": "المرضى", "path": "/medical/patients", "icon": "patient"},
        {"key": "appointments", "label_ar": "المواعيد", "path": "/medical/appointments", "icon": "calendar"},
        {"key": "visits", "label_ar": "الزيارات", "path": "/medical/visits", "icon": "stethoscope"},
        {"key": "invoices", "label_ar": "فواتير الزيارات", "path": "/medical/invoices", "icon": "invoice"},
        {"key": "claims", "label_ar": "مطالبات التأمين", "path": "/medical/claims", "icon": "claim"},
    ],
}
