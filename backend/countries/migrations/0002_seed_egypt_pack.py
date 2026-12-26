"""بذر البلدان وحزمة مصر — كل قيمة مكتوبة هنا صريحة.

الهجرة **قائمة بذاتها**: لا تقرأ أرقامًا من كود حي (حزمة مرتبات، دليل
حسابات، صيغ تفقيط). الهجرة التي تقرأ من كود متغيّر تبذر حزمة مختلفة على
قاعدة جديدة بعد أي تعديل لاحق في ذلك الكود، فتختلف قاعدتان على نفس
الإصدار. القيم هنا مطابقة لما بُذر عندنا، ومحفوظة في
`countries/golden/egypt_baseline.json` ومقارَن بها في التستات.

مصر وحدها لها حزمة الآن. السعودية تبقى بلدًا متاحًا في الجدول وحزمتها
تُضاف في مرحلتها (P2) بنفس الشكل.
"""

from django.db import migrations

EGYPT_PACK_VERSION = "EG-2026.1"
EGYPT_PACK_EFFECTIVE_FROM = "2024-03-01"  # بداية سريان جدول ضريبة الدخل (قانون 7/2024).
EGYPT_SOURCE_NOTE = "قانون ضريبة الدخل 7/2024 · قانون القيمة المضافة 67/2016 · قانون التأمينات الاجتماعية (أرقام 2026) · قانون العمل 14/2025"

COUNTRIES = [
    # (code, name_ar, name_en, is_active, currency_code, sort_order)
    ("EG", "مصر", "Egypt", True, "EGP", 10),
    ("SA", "السعودية", "Saudi Arabia", True, "SAR", 20),
    # بلدان معروفة في بنود البلد (core.country_features) لكن بلا حزمة بعد:
    # صفوف غير متاحة للاختيار حتى تُضاف حزمتها.
    ("AE", "الإمارات", "United Arab Emirates", False, None, 30),
    ("KW", "الكويت", "Kuwait", False, None, 40),
    ("QA", "قطر", "Qatar", False, None, 50),
    ("BH", "البحرين", "Bahrain", False, None, 60),
    ("OM", "عُمان", "Oman", False, None, 70),
]

CURRENCY_NAMES = {
    "EGP": ("جنيه مصري", "Egyptian Pound", "ج.م"),
    "SAR": ("ريال سعودي", "Saudi Riyal", "ر.س"),
}


# ------------------------------------------------------------------ بيانات الحزمة
#
# كل قيمة هنا مكتوبة صريحة، لا تُقرأ من كود حي: الهجرة يجب أن تُنتج نفس
# الحزمة على أي قاعدة جديدة، مهما تغيّر الكود بعد اليوم (شجرة الحسابات
# نفسها مخطَّط نقلها إلى الحزمة في مرحلة لاحقة). القيم مطابقة لما بُذر
# عندنا، ومحفوظة في `countries/golden/egypt_baseline.json` ومقارَن بها.

# (code, name_ar, kind, statement_class) — 73 حسابًا بترتيب الإعلان.
EGYPT_CHART = [
    ("1000", "النقدية بالصندوق", "asset", "CURRENT_ASSET"),
    ("1010", "البنك", "asset", "CURRENT_ASSET"),
    ("1100", "العملاء — ذمم مدينة", "asset", "CURRENT_ASSET"),
    ("1200", "المخزون", "asset", "CURRENT_ASSET"),
    ("1240", "أعمال تحت التنفيذ", "asset", "CURRENT_ASSET"),
    ("1260", "هامش اعتماد مستندي", "asset", "CURRENT_ASSET"),
    ("1300", "مصروفات مدفوعة مقدمًا", "asset", "CURRENT_ASSET"),
    ("2000", "الموردون — ذمم دائنة", "liability", "CURRENT_LIABILITY"),
    ("2100", "ضريبة مستحقة", "liability", "CURRENT_LIABILITY"),
    ("2105", "شيكات صادرة مستحقة", "liability", "CURRENT_LIABILITY"),
    ("3000", "رأس المال", "equity", "EQUITY"),
    ("3100", "رصيد افتتاحي", "equity", "EQUITY"),
    ("3200", "أرباح مرحلة", "equity", "EQUITY"),
    ("3210", "احتياطي إعادة تقييم", "equity", "EQUITY"),
    ("4000", "إيرادات المبيعات", "revenue", "REVENUE"),
    ("4100", "إيرادات الخدمات", "revenue", "REVENUE"),
    ("4200", "إيرادات أخرى", "revenue", "REVENUE"),
    ("4230", "إيرادات فوائد التقسيط", "revenue", "REVENUE"),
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
    ("2110", "ضريبة كسب العمل المستحقة", "liability", "CURRENT_LIABILITY"),
    ("2190", "قبض غير مصنّف", "liability", "CURRENT_LIABILITY"),
    ("2200", "مستحقات المرتبات", "liability", "CURRENT_LIABILITY"),
    ("2210", "اشتراكات تأمينات اجتماعية مستحقة", "liability", "CURRENT_LIABILITY"),
    ("2120", "مصروفات مستحقة", "liability", "CURRENT_LIABILITY"),
    ("2125", "مخصص الإجازات", "liability", "CURRENT_LIABILITY"),
    ("6200", "مصروفات المرتبات والأجور", "expense", "EXPENSE"),
    ("6210", "حصة صاحب العمل في التأمينات الاجتماعية", "expense", "EXPENSE"),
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
    ("4310", "إيرادات الخدمات الطبية", "revenue", "REVENUE"),
    ("2150", "مخصص مطالبات التأمين المشكوك في تحصيلها", "liability", "CURRENT_LIABILITY"),
    ("6490", "مصروف مخصص مطالبات مشكوك في تحصيلها", "expense", "EXPENSE"),
    ("2145", "إيرادات مقدمة من المرضى", "liability", "CURRENT_LIABILITY"),
    ("1140", "ضريبة خصم منبع مدينة", "asset", "CURRENT_ASSET"),
    ("2130", "ضريبة خصم منبع مستحقة", "liability", "CURRENT_LIABILITY"),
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

# إصدار أرقام التأمينات الاجتماعي (أرقام 2026).
EGYPT_INSURANCE = [
    {
        "valid_from": "2026-01-01",
        "valid_to": "2026-12-31",
        "confirmed": True,
        "source": "قانون التأمينات الاجتماعية — أرقام ٢٠٢٦",
        "min_base": "2700",
        "max_base": "16700",
        "employee_rate": "11",
        "employer_rate": "18.75",
    },
]

# أنواع العقود التي يُبنى عليها نطاق قرار زيادة الراتب (قانون العمل المصري).
EGYPT_CONTRACT_TYPES = [
    {"code": "permanent", "name_ar": "دائم"},
    {"code": "fixed", "name_ar": "محدد المدة"},
    {"code": "temporary", "name_ar": "موقت"},
    {"code": "other", "name_ar": "أخرى", "manual": True},
]

# صيغ نطق العملات (تفقيط) — كانت في `printing/tafqeet.py`.
CURRENCY_TAFQEET = {
    "EGP": {
        "name": "جنيه مصري",
        "dual": "جنيهان مصريان",
        "plural": "جنيهات مصرية",
        "acc": "جنيهًا مصريًا",
        "sub": {"name": "قرش", "dual": "قرشان", "plural": "قروش", "acc": "قرشًا"},
    },
    "SAR": {
        "name": "ريال سعودي",
        "dual": "ريالان سعوديان",
        "plural": "ريالات سعودية",
        "acc": "ريالًا سعوديًا",
        "sub": {"name": "هللة", "dual": "هللتان", "plural": "هللات", "acc": "هللة"},
    },
}

# قواعد المرتبات والعمل المصرية — نفس أرقام الكود القائم.
EGYPT_PAYROLL_RULES = [
    ("retirement_age", 60, "سن التقاعد المعتمد (قانون التأمينات الاجتماعية)"),
    ("leave_sick", {"annual_days": "7"}, "الاستحقاق السنوي للمرضية (سياسة الإجازات الافتراضية)"),
    ("leave_emergency", {"annual_days": "6"}, "الاستحقاق السنوي للعارضة (سياسة الإجازات الافتراضية)"),
    (
        "leave_annual",
        {"base_days": "21", "higher_days": "30", "threshold_years": 10, "threshold_age": 50},
        "قانون العمل 12/2003 م47: 21 يومًا، وتصبح 30 بعد 10 سنوات أو سن 50",
    ),
    (
        "sick_pay_split",
        {"first_days": 90, "first_rate": "75", "second_days": 90, "second_rate": "85"},
        "قانون العمل المصري: 75% لأول 90 يومًا مرضية و85% للـ90 التالية",
    ),
    ("weekend_weekday", 4, "يوم الراحة الأسبوعي (4 = الجمعة في weekday)"),
    ("iban_length", 29, "طول الآيبان المصري (ISO 13616)"),
    (
        "income_tax_table",
        {
            "code": "EG_INCOME_TAX",
            "name_ar": "ضريبة الدخل — قانون 7 لسنة 2024",
            "law_reference": "قانون 7 لسنة 2024",
        },
        "جدول ضريبة الدخل على المرتبات (إصداراته في hr.TaxTableVersion)",
    ),
    (
        "gratuity_law",
        {"law_reference": "قانون العمل 14/2025"},
        "قواعد مكافأة نهاية الخدمة شرطية بحسب سبب الإنهاء — تتحول إلى بيانات في مرحلة لاحقة",
    ),
]

# أكواد القيمة المضافة المصرية (قانون 67/2016) ونسب خصم المنبع، مكتوبة هنا
# لأن الهجرة لا تقرأ من الكود المتغيّر: قيمها محفوظة في الصورة الذهبية
# (`countries/golden/egypt_baseline.json`) ومقارَنة بها في التستات.
# (code, name, rate, category, is_recoverable)
EGYPT_TAX_CODES = [
    ("VAT-14", "قيمة مضافة عامة 14%", "14", "GENERAL", True),
    ("VAT-0-EXPORT", "تصدير — خاضعة بسعر صفر", "0", "ZERO_RATED", True),
    ("VAT-0-EXEMPT", "معفاة من القيمة المضافة", "0", "EXEMPT", False),
    ("VAT-5-SCHEDULE", "ضريبة جدول 5%", "5", "SCHEDULE", False),
]

EGYPT_WHT_RATES = [
    ("توريدات", "1"),
    ("خدمات", "3"),
    ("مهن حرة واستشارات", "5"),
]

EGYPT_REPORTS = [
    ("vat_return", True, "إقرار القيمة المضافة"),
    ("wht_report", True, "خصم المنبع"),
    ("payroll_tax", True, "ضريبة كسب العمل"),
    ("insurance", True, "التأمينات الاجتماعية"),
    ("zakat", False, "ضريبة الزكاة"),
]


def seed(apps, schema_editor):
    Country = apps.get_model("countries", "Country")
    CountryPack = apps.get_model("countries", "CountryPack")
    Currency = apps.get_model("core", "Currency")
    CurrencyFormat = apps.get_model("countries", "CurrencyFormat")
    PackChartAccount = apps.get_model("countries", "PackChartAccount")
    PackEInvoiceProfile = apps.get_model("countries", "PackEInvoiceProfile")
    PackInsuranceVersion = apps.get_model("countries", "PackInsuranceVersion")
    PackPayrollRule = apps.get_model("countries", "PackPayrollRule")
    PackReport = apps.get_model("countries", "PackReport")
    PackTaxCode = apps.get_model("countries", "PackTaxCode")
    PackWhtRate = apps.get_model("countries", "PackWhtRate")

    # --- مصادر الأرقام القائمة (تُقرأ هنا، لا تُنسخ)
    # --- العملات (نفس أسماء core.services.get_or_create_currency)
    currencies = {}
    for code, (name_ar, name_en, symbol) in CURRENCY_NAMES.items():
        currency, _ = Currency.objects.get_or_create(
            code=code,
            defaults={"name_ar": name_ar, "name_en": name_en, "symbol": symbol},
        )
        currencies[code] = currency
        CurrencyFormat.objects.get_or_create(
            currency=currency,
            defaults={
                "decimal_places": 2,
                "tafqeet_forms": CURRENCY_TAFQEET.get(code, {}),
            },
        )

    # --- البلدان
    for code, name_ar, name_en, is_active, currency_code, sort_order in COUNTRIES:
        Country.objects.get_or_create(
            code=code,
            defaults={
                "name_ar": name_ar,
                "name_en": name_en,
                "is_active": is_active,
                "default_currency": currencies.get(currency_code),
                "sort_order": sort_order,
            },
        )

    # --- حزمة مصر
    egypt = Country.objects.get(code="EG")
    pack, _ = CountryPack.objects.get_or_create(
        country=egypt,
        version=EGYPT_PACK_VERSION,
        defaults={
            "effective_from": EGYPT_PACK_EFFECTIVE_FROM,
            "effective_to": None,
            "status": "active",
            "source_note": EGYPT_SOURCE_NOTE,
        },
    )

    for entry in EGYPT_INSURANCE:
        PackInsuranceVersion.objects.get_or_create(
            pack=pack,
            valid_from=entry["valid_from"],
            defaults={
                "valid_to": entry.get("valid_to") or None,
                "confirmed": bool(entry.get("confirmed")),
                "source": entry.get("source") or "",
                "min_base": entry["min_base"],
                "max_base": entry["max_base"],
                "employee_rate": entry["employee_rate"],
                "employer_rate": entry["employer_rate"],
                "hazard_rate": entry.get("hazard_rate"),
                "hazard_min_base": entry.get("hazard_min_base"),
                "hazard_max_base": entry.get("hazard_max_base"),
            },
        )

    for code, name, rate, category, recoverable in EGYPT_TAX_CODES:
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

    for name, rate in EGYPT_WHT_RATES:
        PackWhtRate.objects.get_or_create(pack=pack, name=name, defaults={"rate": rate})

    for position, (code, name, kind, statement_class) in enumerate(EGYPT_CHART):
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

    for key, value, source_note in EGYPT_PAYROLL_RULES:
        PackPayrollRule.objects.get_or_create(
            pack=pack,
            key=key,
            valid_from=EGYPT_PACK_EFFECTIVE_FROM,
            defaults={"value": value, "source_note": source_note},
        )

    PackPayrollRule.objects.get_or_create(
        pack=pack,
        key="contract_types",
        valid_from=EGYPT_PACK_EFFECTIVE_FROM,
        defaults={
            "value": EGYPT_CONTRACT_TYPES,
            "source_note": "أنواع العقود التي يُبنى عليها نطاق قرار زيادة الراتب (قانون العمل المصري)",
        },
    )

    for report_key, enabled, label_ar in EGYPT_REPORTS:
        PackReport.objects.get_or_create(
            pack=pack,
            report_key=report_key,
            defaults={"enabled": enabled, "label_ar": label_ar},
        )

    PackEInvoiceProfile.objects.get_or_create(
        pack=pack,
        authority_code="eta",
        defaults={
            "adapter_key": "eta",
            "tax_number_length": 9,
            "qr_label_ar": "رمز الفاتورة الإلكترونية (ETA)",
        },
    )


def unseed(apps, schema_editor):
    """عكس البذر: يحذف ما أنشأه هذا الترحيل فقط."""
    Country = apps.get_model("countries", "Country")
    CountryPack = apps.get_model("countries", "CountryPack")
    Currency = apps.get_model("core", "Currency")
    CurrencyFormat = apps.get_model("countries", "CurrencyFormat")

    CountryPack.objects.filter(version=EGYPT_PACK_VERSION).delete()
    Country.objects.filter(code__in=[row[0] for row in COUNTRIES]).delete()
    currency_ids = list(Currency.objects.filter(code__in=list(CURRENCY_NAMES)).values_list("id", flat=True))
    CurrencyFormat.objects.filter(currency_id__in=currency_ids).delete()


class Migration(migrations.Migration):
    # التبعية على `core` وحدها: الجداول التي تُقرأ أرقامها (دليل الحسابات،
    # حزمة المرتبات، أكواد الضريبة، صيغ التفقيط) تُقرأ من الكود لا من صفوف
    # قاعدة بيانات، فلا حاجة لترتيب هجراتها قبل هذه.
    dependencies = [
        ("countries", "0001_initial"),
        ("core", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(seed, unseed),
    ]
