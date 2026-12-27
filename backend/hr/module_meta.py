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
        {
            "key": "leave-provision",
            "label_ar": "مخصص الإجازات",
            "path": "/hr/leave-provision",
            "icon": "calendar",
        },
        {
            "key": "eos-provision",
            "label_ar": "مخصص نهاية الخدمة",
            "path": "/hr/eos-provision",
            "icon": "payroll",
        },
        {"key": "loans", "label_ar": "السلف", "path": "/hr/loans", "icon": "loan"},
        {"key": "payroll", "label_ar": "دورات المرتبات", "path": "/hr/payroll", "icon": "payroll"},
        {
            "key": "payroll-components",
            "label_ar": "تعريف البنود",
            "path": "/hr/payroll-components",
            "icon": "rules",
        },
        {
            "key": "payroll-components-assign",
            "label_ar": "تطبيق بند",
            "path": "/hr/payroll-components/assign",
            "icon": "rules",
        },
        {
            "key": "payslips",
            "label_ar": "قسائم الرواتب والتحويل البنكي",
            "path": "/hr/payslips",
            "icon": "payroll",
        },
        {"key": "rules", "label_ar": "قواعد المرتبات والضرائب", "path": "/hr/rules", "icon": "rules"},
        {
            "key": "disciplinary",
            "label_ar": "الجزاءات والخصومات",
            "path": "/hr/disciplinary",
            "icon": "rules",
        },
        # «إعدادات» أول الاسم تفصل شاشة القواعد عن تقريرها في «التقارير»،
        # والوصف يقول الوظيفة في سطر واحد (قرار أحمد ٢٧/١٢: الأسماء المتشابهة
        # كانت تتلخبط — «التأمينات الاجتماعية» كانت مكررة حرفيًا مرتين).
        {
            "key": "insurance",
            "label_ar": "إعدادات التأمينات",
            "description_ar": "النسب والحد الأدنى والأقصى للأجر التأميني",
            "path": "/hr/insurance",
            "icon": "rules",
        },
        {
            "key": "tax-settings",
            "label_ar": "إعدادات ضريبة المرتبات",
            "description_ar": "الإعفاء الشخصي وشرائح الضريبة",
            "path": "/hr/tax-settings",
            "icon": "rules",
        },
        {
            "key": "settlements",
            "label_ar": "تسويات الالتزامات",
            "description_ar": "خصم أو إضافة التزامات سابقة على الموظف",
            "path": "/hr/settlements",
            "icon": "settle",
        },
        {
            "key": "insurance-settlements",
            "label_ar": "سداد التأمينات للمصلحة",
            "description_ar": "دفع المستحق عن فترة",
            "path": "/hr/insurance-settlements",
            "icon": "settle",
        },
        {"key": "recruitment", "label_ar": "التوظيف", "path": "/hr/recruitment", "icon": "users"},
        {"key": "salary-increases", "label_ar": "العلاوات", "path": "/hr/salary-increases", "icon": "payroll"},
        {"key": "end-of-service", "label_ar": "تسويات نهاية الخدمة", "path": "/hr/end-of-service", "icon": "settle"},
        {"key": "bonus-runs", "label_ar": "احتساب المكافآت", "path": "/hr/bonus-runs", "icon": "payroll"},
        {"key": "business-trips", "label_ar": "مهمات العمل", "path": "/hr/business-trips", "icon": "truck"},
        # «الكشف السنوي للموظف» بقى نوع طرف في «كشف حساب» الموحّد
        # (/reports/statement?party=employee) — نفس الشاشة ونفس الـAPI.
    ],
}
