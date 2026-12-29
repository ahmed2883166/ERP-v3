"""بذر حزمة السعودية — بيانات فقط، والهجرة قائمة بذاتها.

نفس شكل حزمة مصر (هجرة `0002`): كل قيمة مكتوبة هنا صريحة، ولا تُقرأ من
كود حي، فتُنتج نفس الحزمة على أي قاعدة جديدة مهما تغيّر الكود بعد اليوم.

ما دخل الحزمة:
  * أكواد ضريبة القيمة المضافة (15% عامة، صفر للتصدير، معفاة) — النسبة
    الأساسية 15% من 1 يوليو 2020 (الأمر الملكي أ/638 المعدِّل للمادة
    الثانية من نظام ضريبة القيمة المضافة)، وكانت 5% من 1 يناير 2018.
    كود الـ5% التاريخي غير مبذور: بذر الأكواد ينسخ الكود والنسبة بلا
    تواريخ سريانها، فكان سيظهر لكل شركة سعودية جديدة كود 5% سارٍ اليوم.
  * ملف الفاتورة الإلكترونية ZATCA: الرقم الضريبي 15 رقمًا. **بيانات
    الاعتماد (CSID/الشهادة) تُدخَل من العميل** في شاشة الربط، لا تُبذر هنا.
  * قواعد المرتبات: تأمينات GOSI بحدودها ونسبها ومكوّناتها المؤرخة، طول
    الآيبان (24)، طول الرقم الضريبي (15)، يوم الراحة (الجمعة)، عتبة
    الإجازة السنوية (نظام العمل م109: 21 يومًا وتصبح 30 بعد 5 سنوات بلا
    شرط سن)، وأنواع العقود الأربعة.
  * شجرة الحسابات الافتراضية: نفس أكواد شجرة مصر الـ74 ونفس ترتيبها
    ونفس تصنيف القوائم، والأسماء سعودية حيث يختلف المصطلح (ضريبة القيمة
    المضافة، ضريبة الاستقطاع، GOSI، ضرائب الرواتب).
  * تقارير البلد: الزكاة والتأمينات (GOSI).

**لا ضريبة دخل على رواتب الموظفين في السعودية**، فلا قاعدة
`income_tax_table` في الحزمة، والمحرك يقرأ `has_income_tax=False` من
غيابها بدل شرط على كود البلد.

الأرقام القانونية ومصادرها (تحقق 27 ديسمبر 2026):
  * هيئة الزكاة والضريبة والجمارك — نسبة القيمة المضافة والأمر الملكي أ/638.
  * المؤسسة العامة للتأمينات الاجتماعية (GOSI): المعاش 18% (9% لكل طرف)،
    الأخطار المهنية 2% على صاحب العمل، ساند 1.5% (0.75% لكل طرف)، الحد
    الأدنى لأجر المعاش 1,500 وللأخطار 400، والأقصى 45,000.
  * دليل الزيادة التدريجية لنسب المعاش (نظام التأمينات 1445هـ، م/273):
    9% ثم 9.5% (1 يوليو 2025) ثم 10% (2026) ثم 10.5% (2027) ثم 11% (2028)،
    وتنطبق على المسجلين الجدد بعد 3 يوليو 2024 فقط؛ ومن قبلهم 9% ثابتة.
  * PwC (مراجَع يوليو 2026): لا ضريبة دخل على دخل العمل في السعودية.

المؤجل عمدًا (بند مفتوح، لا تخمين): نسب خصم المنبع السعودي، والإجازة
المرضية (30 يومًا كاملة + 60 بـ75% + 30 بدون أجر — شكلها ليس رقم استحقاق
واحدًا)، وسن التقاعد (يُقرأ من مجموعة قواعد الشركة لا من الحزمة).
"""

from django.db import migrations

SAUDI_PACK_VERSION = "SA-2026.1"
# بداية تطبيق القيمة المضافة في السعودية — أول تاريخ تسري فيه أرقام الحزمة.
SAUDI_PACK_EFFECTIVE_FROM = "2018-01-01"
SAUDI_SOURCE_NOTE = (
    "نظام ضريبة القيمة المضافة (15% من 1 يوليو 2020 — الأمر الملكي أ/638) · "
    "نظام التأمينات الاجتماعية 1445هـ (GOSI) · نظام العمل السعودي م109"
)

# أرقام تأمينات الشركة (الصف العام): ما تقرأه شاشات الشركة وقواعدها، وهو
# نفسه ما كان في الكود بالحرف. مُغلق بنهاية 2026 عمدًا: مراجعة سنوية
# لأرقام GOSI تُظهر تنبيهًا إن بقيت الدورات على أرقام سنة سابقة.
SAUDI_INSURANCE = {
    "valid_from": "2026-01-01",
    "valid_to": "2026-12-31",
    "confirmed": True,
    "source": "GOSI — حدود ٢٠٢٦",
    "min_base": "1500",
    "max_base": "45000",
    "employee_rate": "9.75",
    "employer_rate": "11.75",
    "hazard_rate": "2",
    "hazard_min_base": "1500",
    "hazard_max_base": "45000",
}

# تركيب اشتراك GOSI من مكوّناته: الفئة تُختار بشرط على أعلام الموظف
# (جنسية/نظام)، والنسبة تُجمع من المكوّنات المسمّاة. الأرقام كلها هنا،
# والمحرك لا يعرف «سعودي» ولا «نظام جديد» — يمرّر الأعلام ويجمع.
SAUDI_INSURANCE_COMPONENTS = {
    "populations": [
        {
            "population": "expat",
            "name_ar": "مقيم — أخطار مهنية فقط",
            "when": {"is_national": False},
            "employee_components": [],
            "employer_components": ["hazard"],
            "min_base": "400",
            "hazard_min_base": "400",
        },
        {
            "population": "national",
            "name_ar": "سعودي — معاش وساند وأخطار",
            "when": {"is_national": True},
            "employee_components": ["pension", "saned"],
            "employer_components": ["pension", "hazard", "saned"],
        },
    ],
    "components": {
        "pension": {
            "name_ar": "فرع المعاشات",
            "old_rate": "9",
            "law_flag": "new_law",
            "steps": [
                {"valid_from": "2024-07-03", "rate": "9"},
                {"valid_from": "2025-07-01", "rate": "9.5"},
                {"valid_from": "2026-07-01", "rate": "10"},
                {"valid_from": "2027-07-01", "rate": "10.5"},
                {"valid_from": "2028-07-01", "rate": "11"},
            ],
        },
        "saned": {"name_ar": "ساند (التأمين ضد التعطل)", "rate": "0.75"},
        "hazard": {"name_ar": "الأخطار المهنية", "rate": "2"},
    },
}

# قواعد المرتبات والعمل — (المفتاح، القيمة، المرجع)
SAUDI_PAYROLL_RULES = [
    # لا ضريبة دخل على الرواتب في السعودية: القاعدة موجودة بلا كود جدول
    # (`code: None` ⇒ has_income_tax=False) لتحمل مرجعها القانوني، فيظهر في
    # تقرير ضريبة الرواتب نصًّا لا حقلًا فاضيًا.
    (
        "income_tax_table",
        {"code": None, "law_reference": "لا ضريبة دخل على الرواتب — GOSI"},
        "لا ضريبة دخل على رواتب المقيمين والمواطنين؛ المستحق نظامًا اشتراك GOSI",
    ),
    ("iban_length", 24, "طول الآيبان السعودي (ISO 13616: SA + 22)"),
    ("tax_number_length", 15, "طول الرقم الضريبي السعودي (15 رقمًا — ZATCA)"),
    ("insurance_live_pack", True, "نسب GOSI تتبع جنسية الموظف ونظامه، فيُقرأ الاشتراك من الحزمة لحظة الاحتساب"),
    (
        "insurance_authority_name",
        "المؤسسة العامة للتأمينات الاجتماعية",
        "جهة التأمينات التي تُسدَّد لها المستحقات",
    ),
    ("weekend_weekday", 4, "يوم الراحة الأسبوعي (4 = الجمعة) — نهاية الأسبوع السعودية الجمعة والسبت"),
    (
        "leave_annual",
        {"base_days": "21", "higher_days": "30", "threshold_years": 5, "threshold_age": 0},
        "نظام العمل السعودي م109: 21 يومًا، وتصبح 30 بعد 5 سنوات خدمة بلا شرط سن",
    ),
]

# أنواع العقود التي يُبنى عليها نطاق قرار زيادة الراتب.
SAUDI_CONTRACT_TYPES = [
    {"code": "permanent", "name_ar": "غير محدد المدة"},
    {"code": "fixed", "name_ar": "محدد المدة"},
    {"code": "part_time", "name_ar": "دوام جزئي"},
    {"code": "other", "name_ar": "أخرى", "manual": True},
]

# (code, name, rate, category, is_recoverable)
SAUDI_TAX_CODES = [
    ("VAT-15", "قيمة مضافة عامة 15%", "15", "GENERAL", True),
    ("VAT-0-EXPORT", "تصدير — خاضعة بسعر صفر", "0", "ZERO_RATED", True),
    ("VAT-0-EXEMPT", "معفاة من ضريبة القيمة المضافة", "0", "EXEMPT", False),
]

# (report_key, enabled, label_ar)
SAUDI_REPORTS = [
    ("zakat", True, "ضريبة الزكاة"),
    ("insurance", True, "التأمينات الاجتماعية GOSI"),
]

# (code, name_ar, kind, statement_class) — 74 حسابًا بترتيب الإعلان، نفس أكواد مصر.
SAUDI_CHART = [
    ("1000", "النقدية بالصندوق", "asset", "CURRENT_ASSET"),
    ("1010", "البنك", "asset", "CURRENT_ASSET"),
    ("1100", "العملاء — ذمم مدينة", "asset", "CURRENT_ASSET"),
    ("1200", "المخزون", "asset", "CURRENT_ASSET"),
    ("1240", "أعمال تحت التنفيذ", "asset", "CURRENT_ASSET"),
    ("1260", "هامش اعتماد مستندي", "asset", "CURRENT_ASSET"),
    ("1300", "مصروفات مدفوعة مقدمًا", "asset", "CURRENT_ASSET"),
    ("2000", "الموردون — ذمم دائنة", "liability", "CURRENT_LIABILITY"),
    ("2100", "ضريبة القيمة المضافة المستحقة", "liability", "CURRENT_LIABILITY"),
    ("2105", "شيكات صادرة مستحقة", "liability", "CURRENT_LIABILITY"),
    ("3000", "رأس المال", "equity", "EQUITY"),
    ("3100", "رصيد افتتاحي", "equity", "EQUITY"),
    ("3200", "أرباح مرحلة", "equity", "EQUITY"),
    ("3210", "احتياطي إعادة تقييم", "equity", "EQUITY"),
    ("4000", "إيرادات المبيعات", "revenue", "REVENUE"),
    ("4100", "إيرادات الخدمات", "revenue", "REVENUE"),
    ("4200", "إيرادات أخرى", "revenue", "REVENUE"),
    ("4230", "إيرادات فوائد التقسيط", "revenue", "REVENUE"),
    ("4235", "خصم تعجيل سداد التقسيط", "revenue", "REVENUE"),
    ("4240", "إيرادات غرامات تعجيل السداد", "revenue", "REVENUE"),
    ("5000", "تكلفة البضاعة المباعة", "expense", "EXPENSE"),
    ("5100", "فروقات التكلفة المعيارية", "expense", "EXPENSE"),
    ("5200", "فروقات جرد المخزون", "expense", "EXPENSE"),
    ("5700", "شطب أدوية مصروفة", "expense", "EXPENSE"),
    ("5790", "فروقات جرد النقدية (عجز/زيادة)", "expense", "EXPENSE"),
    ("6000", "مصروفات عمومية وإدارية", "expense", "EXPENSE"),
    ("6010", "مصروفات بنكية وعمولات", "expense", "EXPENSE"),
    ("6100", "مصروفات النقل والشحن", "expense", "EXPENSE"),
    ("6110", "مصروفات التصدير والشحن الخارجي", "expense", "EXPENSE"),
    ("1150", "سلف الموظفين", "asset", "CURRENT_ASSET"),
    ("1155", "عجز عهدة محمَّل على الموظف", "asset", "CURRENT_ASSET"),
    ("1157", "ذمم الموظفين — صافي مرتب سالب", "asset", "CURRENT_ASSET"),
    ("1160", "عهد الموظفين", "asset", "CURRENT_ASSET"),
    ("2110", "ضرائب مستحقة على الرواتب", "liability", "CURRENT_LIABILITY"),
    ("2190", "قبض غير مصنّف", "liability", "CURRENT_LIABILITY"),
    ("2200", "مستحقات المرتبات", "liability", "CURRENT_LIABILITY"),
    ("2210", "اشتراكات التأمينات الاجتماعية (GOSI) مستحقة", "liability", "CURRENT_LIABILITY"),
    ("2120", "مصروفات مستحقة", "liability", "CURRENT_LIABILITY"),
    ("2125", "مخصص الإجازات", "liability", "CURRENT_LIABILITY"),
    ("6200", "مصروفات المرتبات والأجور", "expense", "EXPENSE"),
    ("6210", "حصة صاحب العمل في التأمينات الاجتماعية (GOSI)", "expense", "EXPENSE"),
    ("6215", "مصروف مخصص الإجازات", "expense", "EXPENSE"),
    ("1310", "محجوز ضمان مستخلصات — مدين", "asset", "CURRENT_ASSET"),
    ("2300", "محجوز ضمان مقاولي الباطن", "liability", "CURRENT_LIABILITY"),
    ("4300", "إيرادات عقود المقاولات", "revenue", "REVENUE"),
    ("6300", "تكاليف المشاريع", "expense", "EXPENSE"),
    ("1400", "الأصول الثابتة", "asset", "NON_CURRENT_ASSET"),
    ("1410", "مجمع إهلاك الأصول الثابتة", "asset", "NON_CURRENT_ASSET"),
    ("6400", "مصروف إهلاك الأصول الثابتة", "expense", "EXPENSE"),
    ("4210", "أرباح استبعاد الأصول الثابتة", "revenue", "REVENUE"),
    ("6401", "خسائر استبعاد الأصول الثابتة", "expense", "EXPENSE"),
    ("1120", "مدينون متنوعون (مطالبات)", "asset", "CURRENT_ASSET"),
    ("1125", "أوراق قبض — شيكات تحت التحصيل", "asset", "CURRENT_ASSET"),
    ("1130", "شيكات برسم التحصيل", "asset", "CURRENT_ASSET"),
    ("4310", "إيرادات الخدمات الطبية", "revenue", "REVENUE"),
    ("4315", "إيرادات باقات منتهية", "revenue", "REVENUE"),
    ("2150", "مخصص مطالبات التأمين المشكوك في تحصيلها", "liability", "CURRENT_LIABILITY"),
    ("6490", "مصروف مخصص مطالبات مشكوك في تحصيلها", "expense", "EXPENSE"),
    ("2145", "إيرادات مقدمة من المرضى", "liability", "CURRENT_LIABILITY"),
    ("1140", "ضريبة الاستقطاع مدينة", "asset", "CURRENT_ASSET"),
    ("2130", "ضريبة الاستقطاع المستحقة", "liability", "CURRENT_LIABILITY"),
    ("2140", "إيرادات مقدمة من العملاء", "liability", "CURRENT_LIABILITY"),
    ("4710", "أرباح فروق عملة", "revenue", "REVENUE"),
    ("4720", "أرباح فروق عملة غير محققة", "revenue", "REVENUE"),
    ("5710", "خسائر فروق عملة", "expense", "EXPENSE"),
    ("5720", "خسائر فروق عملة غير محققة", "expense", "EXPENSE"),
    ("1210", "بضاعة مسلّمة لم تُفوتر", "asset", "CURRENT_ASSET"),
    ("1170", "عهد السائقين", "asset", "CURRENT_ASSET"),
    ("1180", "دفعات ومطالبات أصحاب العربيات", "asset", "CURRENT_ASSET"),
    ("1190", "دفعات مقدمة للموردين", "asset", "CURRENT_ASSET"),
    ("1220", "تكلفة نقل مؤجلة — بوالص مسلمة لم تُفوتر", "asset", "CURRENT_ASSET"),
    ("1230", "ذمم غير مفوترة — بوالص مسلمة", "asset", "CURRENT_ASSET"),
    ("2320", "تأمين أصحاب العربيات المحتجَز", "liability", "CURRENT_LIABILITY"),
    ("2321", "ادخار أصحاب العربيات المحتجَز", "liability", "CURRENT_LIABILITY"),
    ("5300", "مصروفات خدمات مشتراة", "expense", "EXPENSE"),
    ("4010", "إيرادات نقل غير مفوترة", "revenue", "REVENUE"),
    ("1990", "إيداعات وتحويلات خزينة غير مصنفة", "asset", "CURRENT_ASSET"),
]


def seed(apps, schema_editor):
    Country = apps.get_model("countries", "Country")
    CountryPack = apps.get_model("countries", "CountryPack")
    Currency = apps.get_model("core", "Currency")
    PackChartAccount = apps.get_model("countries", "PackChartAccount")
    PackEInvoiceProfile = apps.get_model("countries", "PackEInvoiceProfile")
    PackInsuranceVersion = apps.get_model("countries", "PackInsuranceVersion")
    PackPayrollRule = apps.get_model("countries", "PackPayrollRule")
    PackReport = apps.get_model("countries", "PackReport")
    PackTaxCode = apps.get_model("countries", "PackTaxCode")

    country = Country.objects.filter(code="SA").first()
    if country is None:
        return
    # العملة الافتراضية للبلد: الرياض (كانت مضبوطة في هجرة مصر؛ تُثبَّت هنا
    # مرة أخرى لأن الحزمة لا تعمل بلا عملة، والهجرة تُعيد نفس الحالة).
    if country.default_currency_id is None:
        currency = Currency.objects.filter(code="SAR").first()
        if currency is not None:
            country.default_currency = currency
            country.save(update_fields=["default_currency"])

    pack, _ = CountryPack.objects.get_or_create(
        country=country,
        version=SAUDI_PACK_VERSION,
        defaults={
            "effective_from": SAUDI_PACK_EFFECTIVE_FROM,
            "effective_to": None,
            "status": "active",
            "source_note": SAUDI_SOURCE_NOTE,
        },
    )

    PackInsuranceVersion.objects.get_or_create(
        pack=pack,
        valid_from=SAUDI_INSURANCE["valid_from"],
        defaults={
            "valid_to": SAUDI_INSURANCE["valid_to"],
            "confirmed": SAUDI_INSURANCE["confirmed"],
            "source": SAUDI_INSURANCE["source"],
            "min_base": SAUDI_INSURANCE["min_base"],
            "max_base": SAUDI_INSURANCE["max_base"],
            "employee_rate": SAUDI_INSURANCE["employee_rate"],
            "employer_rate": SAUDI_INSURANCE["employer_rate"],
            "hazard_rate": SAUDI_INSURANCE["hazard_rate"],
            "hazard_min_base": SAUDI_INSURANCE["hazard_min_base"],
            "hazard_max_base": SAUDI_INSURANCE["hazard_max_base"],
        },
    )

    PackPayrollRule.objects.get_or_create(
        pack=pack,
        key="insurance_components",
        valid_from=SAUDI_PACK_EFFECTIVE_FROM,
        defaults={
            "value": SAUDI_INSURANCE_COMPONENTS,
            "source_note": "تركيب اشتراك GOSI: معاش (شرائح مؤرخة) + ساند + أخطار، لكل فئة على حدة",
        },
    )

    for key, value, source_note in SAUDI_PAYROLL_RULES:
        PackPayrollRule.objects.get_or_create(
            pack=pack,
            key=key,
            valid_from=SAUDI_PACK_EFFECTIVE_FROM,
            defaults={"value": value, "source_note": source_note},
        )

    PackPayrollRule.objects.get_or_create(
        pack=pack,
        key="contract_types",
        valid_from=SAUDI_PACK_EFFECTIVE_FROM,
        defaults={
            "value": SAUDI_CONTRACT_TYPES,
            "source_note": "أنواع العقود التي يُبنى عليها نطاق قرار زيادة الراتب",
        },
    )

    for code, name, rate, category, recoverable in SAUDI_TAX_CODES:
        PackTaxCode.objects.get_or_create(
            pack=pack,
            code=code,
            defaults={
                "name_ar": name,
                "rate": rate,
                "category": str(category),
                "is_recoverable": bool(recoverable),
            },
        )

    for position, (code, name, kind, statement_class) in enumerate(SAUDI_CHART):
        PackChartAccount.objects.get_or_create(
            pack=pack,
            code=code,
            defaults={
                "name_ar": name,
                "kind": str(kind),
                "statement_class": statement_class,
                "sort_order": position,
            },
        )

    for report_key, enabled, label_ar in SAUDI_REPORTS:
        PackReport.objects.get_or_create(
            pack=pack,
            report_key=report_key,
            defaults={"enabled": enabled, "label_ar": label_ar},
        )

    PackEInvoiceProfile.objects.get_or_create(
        pack=pack,
        authority_code="zatca",
        defaults={
            "adapter_key": "zatca",
            "tax_number_length": 15,
            "qr_label_ar": "رمز الفاتورة الإلكترونية (ZATCA)",
        },
    )


def unseed(apps, schema_editor):
    """عكس البذر: يحذف حزمة السعودية وحدها، ولا يمسّ صفوف البلد ولا عملته."""
    CountryPack = apps.get_model("countries", "CountryPack")

    CountryPack.objects.filter(version=SAUDI_PACK_VERSION).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("countries", "0007_egypt_early_settlement_accounts"),
        ("core", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(seed, unseed),
    ]
