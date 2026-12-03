# بيان الموديول (MODULE_META) — المصدر الوحيد لتعريف هذا الموديول.
MODULE_META = {
    "code": "contracting",
    "name_ar": "المقاولات",
    "name_en": "Contracting",
    "activity": "contracting",
    "version": "1.0.0",
    "is_core": False,
    "dependencies": ["accounting", "partners"],
    "description_ar": "المشاريع والعقود والمقايسات والمستخلصات (المرحلة 1: بيانات أساسية).",
    "menus": [
        {"key": "projects", "label_ar": "المشاريع", "path": "/contracting/projects", "icon": "project"},
        {"key": "contracts", "label_ar": "العقود", "path": "/contracting/contracts", "icon": "contract"},
        {"key": "boq", "label_ar": "المقايسات", "path": "/contracting/boq", "icon": "boq"},
        {"key": "subcontractors", "label_ar": "مقاولو الباطن", "path": "/contracting/subcontractors", "icon": "subcontractor"},
        {"key": "billings", "label_ar": "المستخلصات", "path": "/contracting/billings", "icon": "billing"},
    ],
}
