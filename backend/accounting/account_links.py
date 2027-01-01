"""روابط الحسابات المحاسبية على مستوى الشركة — سجل واحد لشاشة واحدة.

المبدأ القائم في البرنامج: **لا كود حساب محفور في الخدمات**؛ كل حساب
يُربط لشركة بعينها، وغياب الربط يوقف الترحيل برسالة تسمّي الناقص بدل
إنشاء حساب صامت. الروابط اليوم موزّعة على موديلات إعدادات مختلفة، فتصير
هنا قائمة واحدة تعرضها الشاشة وتعدّلها:

* ``accounting.AccountingSettings`` — معظم روابط الوحدات (نقل، مرتجعات،
  عملات، رواتب، مكافآت، أصول…). وأي حقل جديد يُضاف هناك يظهر تلقائيًا هنا
  (الاكتشاف من الموديل لا قائمة مكتوبة بخط اليد)، فلا يبقى ربط مخفيًا.
* ``core.Company`` — روابط على الشركة نفسها (الرسوم الجمركية العابرة).
* ``retail.SalesmanCommissionSettings`` — عمولة المندوبين.
* ``tax.VatFilingPenaltyPolicy`` — غرامات تأخير الإقرار.
* ``cartrade.EarlySettlementPolicy`` — تعجيل سداد تقسيط العربيات.

القواعد على كل تعديل: الحساب من **دليل شركة المستخدم**، **نشط**، و**نوعه
يطابق الدور** حين يكون للدور نوع محدد (حساب مراقبة العملاء أصل، والموردين
التزام). والربط لا يمسّ أي قيد مرحّل — أثره على الحركات الجديدة وحدها.
"""

from __future__ import annotations

from django.apps import apps

from accounting.models import ChartOfAccount

# نماذج الإعدادات التي تُعرض في الشاشة. ``relation``:
#   one_to_one — صف واحد لكل شركة (يُنشأ عند أول حفظ)
#   instance   — الحقول على كائن الشركة نفسه
#   first      — أول صف للشركة (سياسة واحدة عمليًا)
LINK_SOURCES = (
    {
        "key": "accounting",
        "label_ar": "الإعدادات المحاسبية العامة",
        "model": "accounting.AccountingSettings",
        "relation": "one_to_one",
    },
    {"key": "company", "label_ar": "إعدادات الشركة", "model": "core.Company", "relation": "instance"},
    {
        "key": "salesman_commission",
        "label_ar": "عمولات المندوبين",
        "model": "retail.SalesmanCommissionSettings",
        "relation": "one_to_one",
    },
    {
        "key": "vat_filing_penalty",
        "label_ar": "غرامات تأخير الإقرار",
        "model": "tax.VatFilingPenaltyPolicy",
        "relation": "one_to_one",
    },
    {
        "key": "early_settlement",
        "label_ar": "تعجيل سداد تقسيط العربيات",
        "model": "cartrade.EarlySettlementPolicy",
        "relation": "first",
    },
)

# حسابات المراقبة (العملاء والموردين) قسم مستقل وأول الشاشة: أحمد سمّاهم
# «جسم البرنامج»، ولو وقعوا في «عام» ما كانوش هيتبنّوا. وهم أيضًا الوحيدون
# الذين يفرض عليهم النظام نوع الحساب (أصل/التزام).
CONTROL_SECTION = ("control", "حسابات المراقبة (العملاء والموردين)")
CONTROL_FIELDS = ("customer_control_account", "supplier_control_account")

# أقسام داخل المصدر: بادئة اسم الحقل ← (مفتاح القسم، اسمه). ما لا يطابق
# بادئة يقع في «عام».
SECTION_BY_PREFIX = (
    ("owner_", ("owner", "أصحاب العربيات")),
    ("transport_", ("transport", "النقل")),
    ("trip_", ("transport", "النقل")),
    ("medical_", ("medical", "الطبي")),
    ("lc_", ("foreigntrade", "الاستيراد والتصدير")),
    ("export_", ("foreigntrade", "الاستيراد والتصدير")),
    ("unbilled_", ("invoicing", "الفوترة المستحقة")),
    ("bonus_", ("payroll", "الرواتب والمكافآت")),
    ("salary_", ("payroll", "الرواتب والمكافآت")),
    ("holiday_", ("payroll", "الرواتب والمكافآت")),
    ("leave_", ("payroll", "الرواتب والمكافآت")),
    ("eos_", ("payroll", "الرواتب والمكافآت")),
    ("shortage_", ("inventory", "المخزون والفروقات")),
    ("fx_", ("currency", "فروق العملة")),
    ("realized_fx_", ("currency", "فروق العملة")),
    ("notes_", ("cheques", "الشيكات والأوراق")),
    ("cheques_", ("cheques", "الشيكات والأوراق")),
    ("customs_", ("foreigntrade", "الاستيراد والتصدير")),
    ("input_vat_", ("tax", "الضرائب")),
    ("withholding_", ("tax", "الضرائب")),
    ("bank_income_", ("treasury", "الخزينة والبنوك")),
    ("interest_expense_", ("treasury", "الخزينة والبنوك")),
    ("discount_", ("cartrade", "تقسيط العربيات")),
    ("penalty_", ("cartrade", "تقسيط العربيات")),
)

# أنواع الحساب المفروضة على دور معيّن: الربط الخاطئ (حساب مصروف في دور
# أصل) لا يُرفض الآن في الخدمات، فيُرفض هنا قبل أن يفسد التقارير.
REQUIRED_KIND = {
    "customer_control_account": ChartOfAccount.Kind.ASSET,
    "supplier_control_account": ChartOfAccount.Kind.LIABILITY,
}

DEFAULT_SECTION = ("general", "عام")

# نشاط الشركة يقفل أقسام الشاشة: شركة تجارية متشوفش حقول النقل ولا العربيات
# ولا المقاولات ولا الطبي. الأقسام المشتركة (عام · المراقبة · الضرائب ·
# الخزينة · الرواتب · الشيكات · فروق العملة · الفوترة) تفضل ظاهرة للجميع.
# «المخزون والفروقات» لا يُقفل بنشاط: فيه عجز العهدة وهو من النواة.
SECTION_ACTIVITY = {
    "owner": "logistics",
    "transport": "logistics",
    "medical": "medical",
    "foreigntrade": "foreigntrade",
    "cartrade": "cartrade",
}

# مصدر إعدادات يخص نشاطًا بعينه — يُخفى كله لغير أهله.
SOURCE_ACTIVITY = {
    "salesman_commission": "retail",
    "early_settlement": "cartrade",
}

# حقول لها شاشتها الخاصة: تظهر هنا للعرض فقط مع لينك للشاشة التي تُعدَّل
# منها (قرار أحمد ٢٩/١٢/٢٠٢٦ — مكان تعديل واحد لكل حقل، والشاشة الموحّدة
# تعرضه ولا تكرّر التعديل). المصدر داخل المفتاح لأن اسم الحقل يتكرر بين
# المصادر: ``expense_account`` في عمولة المندوبين مالوش شاشة، وفي غرامة
# الإقرار ليه شاشة.
OWN_SCREEN = {
    ("accounting", "unbilled_revenue_account"): ("/accounting/accounts", "دليل الحسابات"),
    ("accounting", "unbilled_receivable_account"): ("/accounting/accounts", "دليل الحسابات"),
    ("accounting", "transport_cost_account"): ("/accounting/accounts", "دليل الحسابات"),
    ("accounting", "owner_payable_account"): ("/accounting/accounts", "دليل الحسابات"),
    ("accounting", "accrued_expense_account"): ("/accounting/accounts", "دليل الحسابات"),
    ("accounting", "trip_expense_account"): ("/accounting/accounts", "دليل الحسابات"),
    ("early_settlement", "discount_account"): ("/cartrade/installments", "تقسيط العربيات"),
    ("early_settlement", "penalty_account"): ("/cartrade/installments", "تقسيط العربيات"),
    ("vat_filing_penalty", "expense_account"): ("/tax/vat-return", "إقرار القيمة المضافة"),
    ("vat_filing_penalty", "payable_account"): ("/tax/vat-return", "إقرار القيمة المضافة"),
}


def _model(source):
    return apps.get_model(source["model"])


def _account_fields(source):
    """حقول الموديل التي تشير إلى شجرة الحسابات — بالترتيب المعرَّف."""
    names = []
    for field in _model(source)._meta.get_fields():
        if getattr(field, "many_to_one", False) or getattr(field, "one_to_one", False):
            if getattr(field, "related_model", None) is ChartOfAccount:
                names.append(field.name)
    return names


def _row_instance(company, source):
    model = _model(source)
    if source["relation"] == "instance":
        return company
    if source["relation"] == "one_to_one":
        return model.objects.filter(company=company).first()
    return model.objects.filter(company=company).order_by("pk").first()


def _section_for(field_name):
    if field_name in CONTROL_FIELDS:
        return CONTROL_SECTION
    for prefix, section in SECTION_BY_PREFIX:
        if field_name.startswith(prefix):
            return section
    return DEFAULT_SECTION


def _active_activities(company):
    from core.activity_scope import company_activities

    return company_activities(company)


def account_link_sections(company):
    """أقسام الشاشة: كل ربط بحالته وحسابه الحالي ونوعه المطلوب."""
    activities = _active_activities(company)
    sections = {}
    for source in LINK_SOURCES:
        source_activity = SOURCE_ACTIVITY.get(source["key"])
        if source_activity and source_activity not in activities:
            continue
        instance = _row_instance(company, source)
        for field_name in _account_fields(source):
            field = _model(source)._meta.get_field(field_name)
            account = getattr(instance, field_name, None) if instance is not None else None
            section_key, section_label = _section_for(field_name)
            section_activity = SECTION_ACTIVITY.get(section_key)
            if section_activity and section_activity not in activities:
                continue
            section = sections.setdefault(
                section_key,
                {"key": section_key, "label_ar": section_label, "rows": []},
            )
            section["rows"].append(
                {
                    "source": source["key"],
                    "source_label": source["label_ar"],
                    "field": field_name,
                    "label_ar": str(field.verbose_name),
                    "account": (
                        {"id": account.pk, "code": account.code, "name_ar": account.name_ar}
                        if account is not None
                        else None
                    ),
                    "required_kind": REQUIRED_KIND.get(field_name),
                    "configured": account is not None,
                    # مكان التعديل الوحيد: الصف اللي ليه شاشة خاصة يُعرض
                    # هنا للعرض فقط، والواجهة تعرض معه لينك للشاشة.
                    "editable": (source["key"], field_name) not in OWN_SCREEN,
                    "own_screen_path": OWN_SCREEN.get((source["key"], field_name), (None, None))[0],
                    "own_screen_label": OWN_SCREEN.get((source["key"], field_name), (None, None))[1],
                }
            )
    # قسم المراقبة يظهر دائمًا ولو فاضيًا: مكانه معروف في الشاشة، وصفّاه
    # يظهران تلقائيًا أول ما يُضاف الحقلان إلى الإعدادات المحاسبية.
    sections.setdefault(CONTROL_SECTION[0], {"key": CONTROL_SECTION[0], "label_ar": CONTROL_SECTION[1], "rows": []})
    for section in sections.values():
        section["rows"].sort(key=lambda row: (row["label_ar"], row["field"]))
    # قسم المراقبة أولًا دائمًا، وبعده باقي الأقسام أبجديًا.
    return sorted(
        sections.values(),
        key=lambda section: (0 if section["key"] == CONTROL_SECTION[0] else 1, section["label_ar"]),
    )


def set_account_link(company, *, source_key, field_name, account_id):
    """تعديل ربط واحد: يتحقق من الشركة والنشاط والنوع ثم يحفظ.

    ``account_id=None`` يفرّغ الربط (يوقف الوحدة برسالتها الصريحة عند
    الترحيل بدل حساب خاطئ). يعيد صف الربط بعد التعديل.
    """
    source = next((item for item in LINK_SOURCES if item["key"] == source_key), None)
    if source is None:
        raise ValueError("مصدر الروابط غير معروف.")
    if field_name not in _account_fields(source):
        raise ValueError(f"«{field_name}» ليس حسابًا مربوطًا في {source['label_ar']}.")
    # مكان تعديل واحد لكل حقل: ما له شاشة خاصة لا يُعدَّل من هنا ولو ناداه
    # عميل آخر مباشرة — الحماية في الخدمة لا في الواجهة وحدها.
    if (source_key, field_name) in OWN_SCREEN:
        _path, screen_label = OWN_SCREEN[(source_key, field_name)]
        field_label = _model(source)._meta.get_field(field_name).verbose_name
        raise ValueError(f"«{field_label}» بيتعدّل من شاشة «{screen_label}» — الشاشة دي بتعرضه للعرض بس.")
    account = None
    if account_id not in (None, "", 0, "0"):
        account = ChartOfAccount.objects.filter(pk=account_id).first()
        if account is None:
            raise ValueError("الحساب غير موجود في دليل الحسابات.")
        if account.company_id != company.pk:
            raise ValueError("الحساب تابع لشركة أخرى — اختر حسابًا من دليل شركتك.")
        if not account.is_active:
            raise ValueError(f"الحساب {account.code} غير نشط — اختر حسابًا نشطًا.")
        required = REQUIRED_KIND.get(field_name)
        if required is not None and account.kind != required:
            raise ValueError(
                f"«{_model(source)._meta.get_field(field_name).verbose_name}» يحتاج حساب "
                f"{ChartOfAccount.Kind(required).label} — الحساب {account.code} نوعه "
                f"{ChartOfAccount.Kind(account.kind).label}."
            )
    model = _model(source)
    if source["relation"] == "instance":
        setattr(company, field_name, account)
        company.save(update_fields=[field_name])
        instance = company
    else:
        instance = _row_instance(company, source)
        if instance is None:
            instance = model(company=company)
        setattr(instance, field_name, account)
        instance.save()
    return {
        "source": source["key"],
        "field": field_name,
        "account": (
            {"id": account.pk, "code": account.code, "name_ar": account.name_ar} if account is not None else None
        ),
    }
