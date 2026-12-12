# بيان الموديول (MODULE_META) — الموارد البشرية من النواة.
MODULE_META = {
    "code": "hr",
    "name_ar": "الموارد البشرية",
    "name_en": "Human Resources",
    "activity": None,  # ليس نشاطًا اختياريًا — جزء من النواة.
    "version": "1.0.0",
    "is_core": True,
    "dependencies": ["core", "accounting", "treasury", "permissions"],
    "description_ar": "الموظفين والإدارات والوظائف والحضور والإجازات "
    "والسلف ودورات المرتبات والضرائب والتأمينات وتسويات الالتزامات.",
    "menus": [
        {"key": "employees", "label_ar": "الموظفون", "path": "/hr/employees", "icon": "users"},
        {"key": "departments", "label_ar": "الإدارات", "path": "/hr/departments", "icon": "users"},
        {"key": "job-grades", "label_ar": "الدرجات الوظيفية", "path": "/hr/job-grades", "icon": "users"},
        {"key": "job-positions", "label_ar": "المسميات الوظيفية", "path": "/hr/job-positions", "icon": "users"},
        {"key": "leave-policy", "label_ar": "سياسة الإجازات", "path": "/hr/leave-policy", "icon": "calendar"},
        {"key": "attendance", "label_ar": "الحضور", "path": "/hr/attendance", "icon": "clock"},
        {"key": "leave", "label_ar": "الإجازات", "path": "/hr/leave", "icon": "calendar"},
        {"key": "loans", "label_ar": "السلف", "path": "/hr/loans", "icon": "loan"},
        {"key": "payroll", "label_ar": "دورات المرتبات", "path": "/hr/payroll", "icon": "payroll"},
        {
            "key": "payroll-components",
            "label_ar": "بنود المرتب",
            "path": "/hr/payroll-components",
            "icon": "rules",
        },
        {
            "key": "payslips",
            "label_ar": "قسائم الرواتب والتحويل البنكي",
            "path": "/hr/payslips",
            "icon": "payroll",
        },
        {"key": "rules", "label_ar": "قواعد المرتبات والضرائب", "path": "/hr/rules", "icon": "rules"},
        {"key": "settlements", "label_ar": "تسويات الالتزامات", "path": "/hr/settlements", "icon": "settle"},
        {"key": "recruitment", "label_ar": "التوظيف", "path": "/hr/recruitment", "icon": "users"},
        {"key": "salary-increases", "label_ar": "زيادات الرواتب", "path": "/hr/salary-increases", "icon": "payroll"},
        {"key": "end-of-service", "label_ar": "تسويات نهاية الخدمة", "path": "/hr/end-of-service", "icon": "settle"},
        {"key": "bonus-runs", "label_ar": "دورات المكافآت", "path": "/hr/bonus-runs", "icon": "payroll"},
        {"key": "business-trips", "label_ar": "مهمات العمل", "path": "/hr/business-trips", "icon": "truck"},
        {"key": "annual-ledger", "label_ar": "الكشف السنوي للموظف", "path": "/hr/annual-ledger", "icon": "history"},
    ],
}
