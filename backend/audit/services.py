"""مساعِد تسجيل أحداث التدقيق.

القاعدة: لا عملية مالية أو إدارية بلا سجل تدقيق محفوظ. فشل كتابة
السجل يرفع الاستثناء إلى العملية الأصلية بدل ابتلاعه، فتتراجع
المعاملة المحيطة بها (طلبات API معاملاتية، وخدمات الترحيل/الاعتماد
داخل transaction.atomic) ولا تنجح العملية صامتة بلا أثر.
"""

from datetime import date, datetime
from decimal import Decimal

from .models import AuditLog

# الاسم العربي لكل نوع مستند — يُستخدم في الواجهة.
RESOURCE_LABELS = {
    "login_security": "أمان الدخول",
    "sales_invoice": "فاتورة مبيعات",
    "product_category": "فئة منتج",
    "sales_quotation": "عرض سعر",
    "sales_order": "أمر بيع",
    "sales_return": "مرتجع مبيعات",
    "product_exchange": "استبدال منتج",
    "purchase_invoice": "فاتورة مشتريات",
    "purchase_order": "أمر شراء",
    "purchase_return": "مرتجع مشتريات",
    "goods_receipt": "إذن استلام بضاعة",
    "supplier_rfq": "طلب عرض أسعار",
    "supplier_quote": "عرض سعر مورّد",
    "supplier_advance": "دفعة مقدمة مورّد",
    "supplier_payment": "دفعة مورّد",
    "customer_receipt": "إيصال عميل",
    "journal_entry": "قيد محاسبي",
    "payroll_cycle": "دورة مرتبات",
    "payroll_settlement": "تسوية مرتبات",
    "custody": "عهدة",
    "custody_settlement": "تسوية عهدة",
    "accrual": "مصروف مستحق",
    "accrual_payment": "دفعة استحقاق",
    "prepayment": "مصروف مقدم",
    "amortization": "استهلاك مقدم",
    "asset": "أصل ثابت",
    "asset_category": "فئة أصل",
    "treasury_account": "حساب خزينة",
    "treasury_transaction": "حركة خزينة",
    "treasury_transfer": "تحويل خزينة",
    "employee": "موظف",
    "loan": "سلفة",
    "backup": "نسخة احتياطية",
    "restore": "استعادة نسخة",
    "reset": "تصفير البرنامج",
    "bank_reconciliation": "مطابقة بنك",
    "cheque": "شيك",
    "stock_transfer": "تحويل مخزون",
    "waybill": "بوليصة شحن",
    "material_issue": "صرفية مواد",
    "material_issue_return": "مرتجع صرفية مواد",
    "warehouse_transfer": "تحويل مخازن",
    "stock_adjustment": "تسوية مخزون",
    "stock_cost_variance": "فرق تكلفة صرف مخزون",
    "stock_count_session": "جلسة جرد",
    "financial_approval_request": "طلب اعتماد مالي",
    "attachment": "مرفق مستند",
    "price_list": "قائمة أسعار",
    "budget_line": "سطر موازنة",
    "cost_center": "مركز تكلفة",
    "print_template_setting": "إعداد قالب طباعة",
    "tax_filing_setting": "إعداد التقويم الضريبي",
    "customer": "عميل",
    "supplier": "مورّد",
    "payment_term": "شرط سداد",
    "zakat_return": "إقرار زكاة",
    "device_token": "توكن جهاز بصمة",
    "integration_settings": "إعدادات الربط",
    "attendance_settings": "إعدادات الحضور",
    "purchase_requisition": "طلب شراء",
    "landed_cost": "تكلفة استيراد",
    "customer_refund": "مرتجع عميل",
    "supplier_refund": "مرتجع مورّد",
    "service_acceptance": "استلام خدمة",
    "discount_approval_policy": "سياسة اعتماد الخصومات",
    "attendance": "حضور",
    "leave_request": "طلب إجازة",
    "user": "مستخدم",
    "branch": "فرع",
    "role": "دور",
    "user_role": "إسناد دور",
    "company": "شركة",
    "company_logo": "شعار شركة",
    "company_module": "موديول شركة",
    "company_activity": "نشاط شركة",
    "fiscal_year": "سنة مالية",
    "tax_code": "كود ضريبي",
    "vat_return": "إقرار القيمة المضافة",
    "withholding_tax_rate": "نسبة خصم منبع",
    "exchange_rate": "سعر صرف",
    "accounting_settings": "ربط الحسابات المحاسبية",
    # موارد الموارد البشرية — لكل مستند CRUD سجل حياة.
    "department": "إدارة",
    "job_grade": "درجة وظيفية",
    "job_position": "مسمى وظيفي",
    "employee_contract": "عقد عمل",
    "payroll_component": "مكون مرتب",
    "employee_component": "مكون مرتب لموظف",
    "tax_table_version": "إصدار جدول ضريبة",
    "payroll_rule_set": "قواعد مرتبات",
    "employee_bonus": "مكافأة موظف",
    "employee_disciplinary": "جزاء موظف",
    "recruitment_request": "طلب توظيف",
    "recruitment_candidate": "مرشح توظيف",
    "recruitment_interview": "مقابلة توظيف",
    "salary_increase_decision": "قرار زيادة رواتب",
    "eos_settlement": "تسوية نهاية خدمة",
    "bonus_run": "دورة مكافآت",
    "bonus_line": "سطر مكافأة",
    "employee_family_member": "فرد أسرة موظف",
    "employee_insurance_event": "حدث تأميني",
    "employee_benefit": "مزايا موظف",
    "employee_loan": "سلفة موظف",
    "accounting_period": "الفترة المحاسبية",
    "accrual_installments": "أقساط مصروف مستحق",
    "appointment": "موعد طبي",
    "asset_adjustment": "تسوية أصل",
    "asset_adjustment_reversal": "عكس تسوية أصل",
    "asset_count": "جرد أصول",
    "asset_disposal": "استبعاد أصل",
    "asset_estimate_change": "تغيير تقدير أصل",
    "asset_insurance_claim": "مطالبة تأمين أصل",
    "asset_physical_inventory": "حصر أصول فعلي",
    "asset_replacement": "إحلال أصل",
    "backup_alert_test": "اختبار تنبيه النسخ",
    "backup_run": "تنفيذ نسخة احتياطية",
    "backup_settings": "إعدادات النسخ الاحتياطي",
    "bank_fee": "مصاريف بنكية",
    "bank_income": "إيراد بنكي",
    "bank_statement_import": "استيراد كشف بنك",
    "bank_statement_match": "مطابقة كشف بنك",
    "billing_collection": "تحصيل فاتورة طبية",
    "budget_plan": "خطة موازنة",
    "business_trip": "رحلة عمل",
    "cash_commitment": "التزام نقدي",
    "cash_commitment_payment": "سداد التزام نقدي",
    "chart_of_account": "حساب في دليل الحسابات",
    "claims_provision": "مخصص مطالبات",
    "company_backup": "نسخة احتياطية للشركة",
    "component_application": "تطبيق مكوّن مرتب",
    "contract_advance": "دفعة مقدمة عقد",
    "contract_advance_refund": "رد دفعة مقدمة عقد",
    "contract_penalty_settlement": "تسوية غرامة عقد",
    "custody_payable_payment": "سداد مستحق عهدة",
    "customer_advance": "دفعة مقدمة عميل",
    "delivery_note": "إذن تسليم",
    "depreciation_run": "تشغيل إهلاك",
    "direct_expense": "مصروف مباشر",
    "employee_component_bulk": "مكونات مرتب جماعية",
    "employee_export": "تصدير بيانات موظفين",
    "eos_provision": "مخصص نهاية خدمة",
    "fx_invoice_revaluation": "إعادة تقييم فاتورة بعملة",
    "fx_revaluation": "إعادة تقييم عملة",
    "fx_unrealized_reclass": "إعادة تصنيف فروق عملة غير محققة",
    "import_export": "استيراد وتصدير",
    "import_products": "استيراد منتجات",
    "insurance_claim": "مطالبة تأمين شحنة",
    "insurance_opening_receivable": "رصيد تأمين افتتاحي",
    "insurance_settings": "إعدادات التأمينات",
    "insurance_settlement": "تسوية تأمين شحنة",
    "lab_order": "طلب تحاليل",
    "leave_policy": "سياسة إجازات",
    "leave_provision": "مخصص إجازات",
    "material_loss": "فاقد مواد",
    "notification_test_email": "بريد اختبار",
    "nrv_assessment": "تقييم صافي القيمة القابلة للتحقق",
    "opening_stock": "رصيد افتتاحي للمخزون",
    "owner_advance": "سلفة صاحب عربية",
    "owner_claim": "مطالبة صاحب عربية",
    "owner_settlement": "تصفية صاحب عربية",
    "patient_advance": "دفعة مقدمة مريض",
    "patient_package": "باقة علاجية",
    "petty_cash_count": "جرد صندوق نثريات",
    "petty_cash_expense": "مصروف نثريات",
    "petty_cash_fund": "عهدة صندوق نثريات",
    "petty_cash_handover": "تسليم صندوق نثريات",
    "petty_cash_settlement": "تسوية صندوق نثريات",
    "pos_session": "جلسة كاشير",
    "prepayment_termination": "إنهاء مصروف مقدم",
    "prescription": "روشتة",
    "prescription_line": "سطر روشتة",
    "previous_database": "قاعدة بيانات سابقة",
    "product": "منتج",
    "product_image": "صورة منتج",
    "progress_billing": "مستخلص مشروع",
    "project": "مشروع",
    "project_resource_cost": "تكلفة مورد مشروع",
    "purchase_invoice_without_po": "فاتورة مشتريات بلا أمر شراء",
    "recruitment_offer": "عرض وظيفي",
    "restaurant_order": "طلب مطعم",
    "retention_release": "إفراج عن محتجز",
    "service_order": "أمر خدمة",
    "stock": "مخزون",
    "storage_location": "موقع تخزين",
    "subcontractor_certificate": "مستخلص مقاول باطن",
    "subcontractor_payment": "دفعة مقاول باطن",
    "subcontractor_retention_release": "إفراج عن محتجز مقاول باطن",
    "tax_settings": "إعدادات الضرائب",
    "treasury_daily_closing": "إقفال خزينة يومي",
    "treasury_fx": "حركة عملة بالخزينة",
    "treasury_fx_revaluation": "إعادة تقييم عملة بالخزينة",
    "treasury_fx_settlement": "تسوية عملة بالخزينة",
    "treasury_fx_transaction": "حركة عملة أجنبية بالخزينة",
    "visit": "زيارة طبية",
    "visit_invoice": "فاتورة زيارة",
    "visit_payment": "دفعة زيارة",
    "wht_settlement": "تسوية خصم منبع",
}


def resource_label(resource_type: str) -> str:
    return RESOURCE_LABELS.get(resource_type, resource_type)


def document_branch(document):
    """فرع المستند: حقل الفرع المباشر، وإلا المسار المعلن على موديله.

    مستندات مثل عقد المقاولات ومستخلصه وشهادته ومحجوزه بلا حقل فرع:
    فرعها فرع مشروعها. كل موديل كهذا يعلن مسار فرعه في
    `audit_branch_field` (مثل "project__branch" أو
    "billing__project__branch") فيُقرأ هنا — بدل أن يسقط حدثه على فرع
    الفاعل فيظهر في فرع لا يملك المستند، ويغيب عن الفرع الذي يملكه.

    مستند بلا حقل فرع وبلا مسار معلن يُرجع None (يُترك الحكم لفرع
    الفاعل كما كان).
    """
    if document is None:
        return None
    branch = getattr(document, "branch", None)
    if branch is not None:
        return branch
    path = getattr(document, "audit_branch_field", "") or ""
    if not path:
        return None
    value = document
    for part in path.split("__"):
        if not part:
            return None
        value = getattr(value, part, None)
        if value is None:
            return None
    return value


def audit_branch(*, user=None, company=None, branch=None, document=None):
    """فرع حدث التدقيق — فرع المستند إن عُرف، وإلا فرع الفاعل.

    الفرع الممرَّر صريحًا (من المستند المُدوَّن) أولى دائمًا، ثم فرع
    المستند نفسه (حقله أو مساره المعلن)، وأخيرًا فرع الفاعل: مدير
    الشركة يعمل على مستند فرع فيُكتب حدثه على فرع المستند، لا على
    «بلا فرع». وبلا مستند معروف يُستعمل فرع الفاعل — نفس قاعدة ملء
    الصفوف القديمة في هجرة 0010: يُنسب الحدث لفرع صاحبه حين يكون
    الانتساب واضحًا (الفاعل من الشركة نفسها وله فرع)، وإلا يبقى بلا فرع.

    فرع من شركة أخرى لا يُوضع على الحدث (يبقى None) بدل صف مختلط الشركة.
    """
    company_id = getattr(company, "pk", None)
    for candidate in (branch, document_branch(document)):
        if candidate is None:
            continue
        if company_id is None or getattr(candidate, "company_id", None) == company_id:
            return candidate
        return None
    if user is None or company_id is None:
        return None
    own = getattr(user, "branch", None)
    if own is None or getattr(own, "company_id", None) != company_id:
        return None
    return own


def log_action(
    *,
    user=None,
    company=None,
    action,
    resource_type,
    object_id=None,
    label="",
    details=None,
    branch=None,
    document=None,
):
    """تسجيل حدث تدقيق واحد، أو رفع الخطأ لإفشال العملية الأصلية.

    الشركة الفارغة لا تعني تجاهل الحدث: يُحفظ بلا شركة (كما تبقى
    أحداث الشركة بعد تصفيرها)، حتى لا تختفي عملية إدارية على مستوى
    النظام. والمستخدم الممرَّر بلا مفتاح محفوظ خطأ صريح بدل تحويله
    صامتًا إلى فاعل مجهول.

    الفرع: `branch` الصريح أولًا، ثم `document` (حقل فرعه أو مساره
    المعلن في `audit_branch_field`)، وإلا فرع الفاعل — انظر
    `audit_branch`. مرِّر `document` من غلاف الخدمة أو مزيج الواجهة
    كلما كان المستند معروفًا.
    """
    if user is not None and not getattr(user, "pk", None):
        raise ValueError("لا يمكن تسجيل حدث تدقيق لمستخدم غير محفوظ.")
    if details is not None and not isinstance(details, dict):
        raise TypeError("تفاصيل حدث التدقيق يجب أن تكون قاموسًا.")
    return AuditLog.objects.create(
        company=company,
        user=user,
        branch=audit_branch(user=user, company=company, branch=branch, document=document),
        action=action,
        resource_type=resource_type,
        object_id=object_id,
        label=str(label or "")[:120],
        details=details or {},
    )


def audit_snapshot(instance, fields):
    """لقطة JSON آمنة لحقول إدارية محددة — بلا كلمات مرور أو أسرار."""
    snapshot = {}
    for field in fields:
        value = getattr(instance, field, None)
        if field == "number" and not str(value or "").strip():
            # المسودة بلا رقم: اللقطة تحمل «مسودة #المعرّف» لا فراغًا.
            from core.numbering import display_number

            value = display_number(instance)
        if hasattr(value, "pk"):
            value = value.pk
        elif isinstance(value, (list, tuple, set)):
            items = list(value)
            if items and not isinstance(value, set) and all(isinstance(item, dict) for item in items):
                # قائمة قواميس (مثل بنود المستند): تبقى بنيتها وترتيبها كما هي.
                value = items
            else:
                value = sorted(str(item) for item in items)
        snapshot[field] = value
    return snapshot


def audit_changes(old, new):
    """قائمة قديم ← جديد للحقول التي تغيرت فعلًا بين لقطتين."""
    return [
        # `key` هو مفتاح الحقل في الموديل — يُستخدم لحلّ الاسم العربي
        # والقيمة المفهومة في سجل المستند (audit/chatter.py)، بينما يبقى
        # `field` كما هو لعرض سجل التدقيق العام.
        {"field": field, "key": field, "old": old.get(field), "new": new.get(field)}
        for field in new
        if old.get(field) != new.get(field)
    ]


def _json_safe(value):
    """Decimal وdate نصًا، وبشكل متداخل داخل القوائم والقواميس."""
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, list):
        return [_json_safe(item) for item in value]
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    return value


def audit_values(instance, fields) -> dict:
    """لقطة JSON آمنة لحقول محددة: المبالغ والتواريخ نصًا، والمفاتيح معرّفات.

    تفاصيل الحدث تُحفظ JSON، فـ Decimal أو date تُحوَّل نصًا هنا بدل أن
    تفشل الكتابة وقت الحفظ.
    """
    values = {}
    for field, value in audit_snapshot(instance, fields).items():
        values[field] = _json_safe(value)
    return values


def log_model_change(
    *,
    instance,
    fields,
    action,
    resource_type,
    user=None,
    company=None,
    object_id=None,
    label="",
    before=None,
    details=None,
    branch=None,
):
    """الهوك الموحد لأثر تغيير على موديل — بدل نداءات مبعترة في الواجهات.

    - create: التفاصيل تحمل لقطة كاملة (snapshot).
    - update: تحتاج `before` (لقطة قبل الحفظ) وتحمل changes قديم ← جديد،
      ولا حدث إن لم يتغيّر شيء فعلًا.
    - delete: تُستدعى قبل الحذف، فتحمل لقطة الصف كاملة + الفاعل.
    - أي action آخر (calculate / approve / ...): لقطة + أي تفاصيل إضافية.

    الشركة تُؤخذ من الحقل `company` ما لم تُمرَّر صراحةً (مثل سجل الحضور
    حيث الشركة على الموظف).
    """
    after = audit_values(instance, fields)
    payload = dict(details or {})
    if action == "update":
        if before is None:
            raise ValueError("تسجيل تعديل يحتاج اللقطة القديمة قبل الحفظ.")
        changes = audit_changes(before, after)
        if not changes:
            return None
        payload["changes"] = changes
    else:
        payload.setdefault("snapshot", after)
    if company is None:
        company = getattr(instance, "company", None)
    if branch is None:
        # فرع المستند المُدوَّن (إن كان له فرع مباشر) قبل فرع الفاعل.
        branch = getattr(instance, "branch", None)
    return log_action(
        user=user,
        company=company,
        action=action,
        resource_type=resource_type,
        object_id=object_id if object_id is not None else instance.pk,
        label=label,
        details=payload,
        branch=branch,
    )
