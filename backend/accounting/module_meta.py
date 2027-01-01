# بيان الموديول (MODULE_META) — المصدر الوحيد لتعريف هذا الموديول.
MODULE_META = {
    "code": "accounting",
    "name_ar": "المحاسبة العامة",
    "name_en": "Accounting",
    "activity": None,
    "version": "1.0.0",
    "is_core": True,
    "dependencies": ["core"],
    "description_ar": "دليل الحسابات والقيود اليومية وميزان المراجعة.",
    "menus": [
        {"key": "accounts", "label_ar": "دليل الحسابات", "path": "/accounting/accounts", "icon": "book"},
        {"key": "journals", "label_ar": "القيود اليومية", "path": "/accounting/journals", "icon": "journal"},
        # القيود المتكررة (ه١): قوالب تولّد قيدًا مسودة في مواعيدها.
        {
            "key": "recurring-journals",
            "label_ar": "القيود المتكررة",
            "path": "/accounting/recurring-journals",
            "icon": "journal",
        },
        {
            "key": "opening-entry",
            "label_ar": "القيد الافتتاحي",
            "path": "/accounting/opening-entry",
            "icon": "journal",
        },
        {
            "key": "account-mapping",
            "label_ar": "ربط الحسابات المحاسبية",
            "path": "/accounting/account-mapping",
            "icon": "link",
        },
        {
            "key": "fiscal-years",
            "label_ar": "السنوات المالية والإقفال",
            "path": "/accounting/fiscal-years",
            "icon": "calendar",
        },
        {
            # لوحة واحدة تجمع كل ما هو معلّق قبل الإقفال (موانع المعاينة نفسها
            # بعددها ومبلغها) — تفتح قبل شاشة الإقفال لا بدلًا منها.
            "key": "pre-close",
            "label_ar": "قبل ما تقفل السنة",
            "path": "/accounting/pre-close",
            "icon": "check",
        },
    ],
}
