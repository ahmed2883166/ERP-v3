"""جملة عربية واحدة لكل حدث تدقيق — «مين عمل إيه على أي مستند».

التدقيق يُخزَّن كما هو (`action` إنجليزي، `resource_type` كود، تفاصيل
بمفاتيح حقول الموديل). الشاشة العامة للسجل كانت تعرض هذه المفاتيح
والأكواد نفسها، فلا يقرأها إلا من كتبها. هنا يُبنى العرض: جملة واحدة
مفهومة لكل حدث، وتغييرات الحقول بعناوين عربية وقيم مفهومة (قديم ← جديد).

لا شيء من منطق التسجيل يُلمس هنا: هذا ملف قراءة فقط، يعتمد على ما حفظه
`audit.services.log_action` وما يعرفه الموديل عن حقوله (`audit.chatter`).

مثال المخرَج:
    «أحمد الشاعر عدّل فاتورة بيع رقم SI-00012 — غيّر السعر من 100 إلى 120»
"""

from __future__ import annotations

import importlib
import re
from functools import lru_cache

from .chatter import build_changes, document_model
from .services import resource_label

# ---------------------------------------------------------------------------
# الموديول الذي يملك كل نوع مستند — لتصفية السجل «بالموديول» كما يسمّيه
# المستخدم (المبيعات، المشتريات، الخزينة…)، لا بكود النوع الإنجليزي.
# ---------------------------------------------------------------------------
RESOURCE_MODULES = {
    # النواة والإدارة
    "user": "core",
    "branch": "core",
    "role": "core",
    "user_role": "core",
    "company": "core",
    "company_logo": "core",
    "company_module": "modules",
    "company_activity": "modules",
    "fiscal_year": "core",
    "login_security": "core",
    "device_token": "core",
    "attachment": "attachments",
    "backup": "backup",
    "restore": "backup",
    "reset": "backup",
    "backup_settings": "backup",
    "integration_settings": "integrations",
    "attendance_settings": "hr",
    "print_template_setting": "printing",
    "tax_filing_setting": "tax",
    "financial_approval_request": "approvals",
    # المحاسبة
    "journal_entry": "accounting",
    "accounting_settings": "accounting",
    "exchange_rate": "currency",
    "cost_center": "cost_centers",
    "budget_line": "budgets",
    # التجزئة والمبيعات
    "sales_invoice": "retail",
    "sales_return": "retail",
    "sales_order": "retail",
    "sales_quotation": "retail",
    "customer_receipt": "retail",
    "customer_refund": "retail",
    "product_category": "retail",
    "stock_transfer": "retail",
    "stock_adjustment": "retail",
    "stock_cost_variance": "retail",
    "stock_count_session": "retail",
    "price_list": "price_lists",
    "discount_approval_policy": "retail",
    # المشتريات
    "purchase_invoice": "purchasing",
    "purchase_order": "purchasing",
    "purchase_return": "purchasing",
    "supplier_payment": "purchasing",
    "supplier_advance": "purchasing",
    "supplier_refund": "purchasing",
    "supplier_rfq": "purchasing",
    "supplier_quote": "purchasing",
    "goods_receipt": "purchasing",
    "service_acceptance": "purchasing",
    "landed_cost": "purchasing",
    "purchase_requisition": "procurement",
    # العملاء والموردون
    "customer": "partners",
    "supplier": "partners",
    "payment_term": "partners",
    # الخزينة والبنوك
    "treasury_account": "treasury",
    "treasury_transaction": "treasury",
    "treasury_transfer": "treasury",
    "bank_reconciliation": "reconciliation",
    "cheque": "cheques",
    # الموارد البشرية
    "employee": "hr",
    "loan": "hr",
    "payroll_cycle": "hr",
    "payroll_settlement": "hr",
    "attendance": "hr",
    "leave_request": "hr",
    "department": "hr",
    "job_grade": "hr",
    "job_position": "hr",
    "employee_contract": "hr",
    "payroll_component": "hr",
    "employee_component": "hr",
    "tax_table_version": "hr",
    "payroll_rule_set": "hr",
    "employee_bonus": "hr",
    "employee_disciplinary": "hr",
    "recruitment_request": "hr",
    "recruitment_candidate": "hr",
    "recruitment_interview": "hr",
    "salary_increase_decision": "hr",
    "eos_settlement": "hr",
    "bonus_run": "hr",
    "bonus_line": "hr",
    "employee_family_member": "hr",
    "employee_insurance_event": "hr",
    "employee_benefit": "hr",
    "employee_loan": "hr",
    "insurance_settings": "hr",
    # الأصول والعهد والمصروفات
    "asset": "assets",
    "asset_category": "assets",
    "custody": "custody",
    "custody_settlement": "custody",
    "accrual": "accruals",
    "accrual_payment": "accruals",
    "prepayment": "accruals",
    "amortization": "accruals",
    # المخازن
    "warehouse_transfer": "warehouses",
    # النقل والمقاولات
    "waybill": "logistics",
    "material_issue": "contracting",
    "material_issue_return": "contracting",
    # الضرائب
    "tax_code": "tax",
    "vat_return": "tax",
    "withholding_tax_rate": "tax",
    "tax_settings": "tax",
    "zakat_return": "tax",
    "accounting_period": "accounting",
    "accrual_installments": "accruals",
    "appointment": "medical",
    "asset_adjustment": "assets",
    "asset_adjustment_reversal": "assets",
    "asset_count": "assets",
    "asset_disposal": "assets",
    "asset_estimate_change": "assets",
    "asset_insurance_claim": "assets",
    "asset_physical_inventory": "assets",
    "asset_replacement": "assets",
    "backup_alert_test": "backup",
    "backup_run": "backup",
    "bank_fee": "treasury",
    "bank_income": "treasury",
    "bank_statement_import": "reconciliation",
    "bank_statement_match": "reconciliation",
    "billing_collection": "medical",
    "budget_plan": "budgets",
    "business_trip": "hr",
    "cash_commitment": "cash_commitments",
    "cash_commitment_payment": "cash_commitments",
    "chart_of_account": "accounting",
    "claims_provision": "medical",
    "company_backup": "backup",
    "component_application": "hr",
    "contract_advance": "contracting",
    "contract_advance_refund": "contracting",
    "contract_penalty_settlement": "contracting",
    "custody_payable_payment": "custody",
    "customer_advance": "retail",
    "delivery_note": "logistics",
    "depreciation_run": "assets",
    "direct_expense": "contracting",
    "employee_component_bulk": "hr",
    "employee_export": "hr",
    "eos_provision": "hr",
    "fx_invoice_revaluation": "currency",
    "fx_revaluation": "currency",
    "fx_unrealized_reclass": "currency",
    "import_export": "import_export",
    "import_products": "import_export",
    "insurance_claim": "logistics",
    "insurance_opening_receivable": "logistics",
    "insurance_settlement": "logistics",
    "lab_order": "medical",
    "leave_policy": "hr",
    "leave_provision": "hr",
    "material_loss": "contracting",
    "notification_test_email": "notifications",
    "nrv_assessment": "retail",
    "opening_stock": "retail",
    "owner_advance": "logistics",
    "owner_claim": "logistics",
    "owner_settlement": "logistics",
    "patient_advance": "medical",
    "patient_package": "medical",
    "petty_cash_count": "petty_cash",
    "petty_cash_expense": "petty_cash",
    "petty_cash_fund": "petty_cash",
    "petty_cash_handover": "petty_cash",
    "petty_cash_settlement": "petty_cash",
    "pos_session": "retail",
    "prepayment_termination": "accruals",
    "prescription": "medical",
    "prescription_line": "medical",
    "previous_database": "backup",
    "product": "retail",
    "product_image": "retail",
    "progress_billing": "contracting",
    "project": "contracting",
    "project_resource_cost": "contracting",
    "purchase_invoice_without_po": "purchasing",
    "recruitment_offer": "hr",
    "restaurant_order": "restaurant",
    "retention_release": "contracting",
    "service_order": "services",
    "stock": "retail",
    "storage_location": "warehouses",
    "subcontractor_certificate": "contracting",
    "subcontractor_payment": "contracting",
    "subcontractor_retention_release": "contracting",
    "treasury_daily_closing": "treasury",
    "treasury_fx": "treasury",
    "treasury_fx_revaluation": "treasury",
    "treasury_fx_settlement": "treasury",
    "treasury_fx_transaction": "treasury",
    "visit": "medical",
    "visit_invoice": "medical",
    "visit_payment": "medical",
    "wht_settlement": "tax",
}

# أسماء عربية لموديولات النواة حين لا يصلح اسم الموديول نفسه للعرض.
MODULE_LABEL_OVERRIDES = {
    "core": "إدارة النظام",
    "modules": "الموديولات والأنشطة",
}


@lru_cache(maxsize=1)
def _module_labels() -> dict[str, str]:
    """اسم كل موديول بالعربي من بيانه (`module_meta.MODULE_META`).

    المصدر هو سجل الموديولات نفسه، فلا تُكرَّر الأسماء في مكانين.
    """
    from modules.registry import MODULE_APPS

    labels = {}
    for app in MODULE_APPS:
        try:
            meta = importlib.import_module(f"{app}.module_meta").MODULE_META
        except (ImportError, AttributeError):
            continue
        name = str(meta.get("name_ar") or "").strip()
        if name:
            labels[app] = name
    labels.update(MODULE_LABEL_OVERRIDES)
    return labels


def module_of(resource_type: str) -> str:
    """موديول نوع المستند: الخريطة أعلاه، وإلا تطبيق الموديل، وإلا النواة."""
    code = RESOURCE_MODULES.get(resource_type)
    if code:
        return code
    model = document_model(resource_type)
    if model is not None:
        app_label = model._meta.app_label
        if app_label:
            return app_label
    return "core"


def module_label(code: str) -> str:
    """اسم الموديول بالعربي (والكود نفسه إن لم يُعرف)."""
    return _module_labels().get(code, code)


# ---------------------------------------------------------------------------
# الأفعال: كل إجراء كما يُقرأ في جملة «فلان … المستند».
# ---------------------------------------------------------------------------
ACTION_PHRASES = {
    "create": "أنشأ",
    "update": "عدّل",
    "delete": "حذف",
    "post": "رحّل",
    "reverse": "عكس",
    "approve": "اعتمد",
    "reject": "رفض",
    "cancel": "ألغى",
    "submit": "أرسل للاعتماد",
    "start": "بدأ",
    "send": "أرسل",
    "accept": "قبِل",
    "confirm": "أكّد",
    "deliver": "سلّم",
    "convert": "حوّل",
    "close": "أقفل",
    "reopen": "أعاد فتح",
    "match": "طابق",
    "calculate": "احتسب",
    "recalculate": "أعاد احتساب",
    "warn": "سجّل تحذيرًا على",
    "confirm_negative_treasury": "أكّد رصيد خزينة سالب على",
    "confirm_budget_overrun": "أكّد تجاوز موازنة على",
    "confirm_logistics_insurance_draft": "أكّد مسودة تأمين لوجستيات على",
    "allocate": "خصّص دفعة مقدمة على",
    "reverse_allocation": "عكس تخصيص دفعة مقدمة على",
    "refund": "رد مبلغًا من",
    "reverse_refund": "عكس رد مبلغ من",
    "lock_auto_allocation": "قفل التخصيص التلقائي على",
    "unlock_auto_allocation": "فتح قفل التخصيص التلقائي على",
    # أفعال تُقرأ وحدها: لا تحتاج «المستند» بعدها.
    "backup": "أخذ نسخة احتياطية",
    "restore": "استعاد نسخة احتياطية",
    "reset": "صفّر البرنامج",
    "export": "صدّر ملفًا",
    "import": "استورد ملفًا",
}

# إجراءات لا يُضاف بعدها اسم المستند (الفعل نفسه يكفي).
SELF_CONTAINED_ACTIONS = frozenset({"backup", "restore", "reset", "export", "import"})

# أقصى عدد تغييرات تُسرد في الجملة الواحدة؛ الباقي في سطر «قبل/بعد» المفصّل.
MAX_CHANGES_IN_SENTENCE = 3

# مفاتيح تفاصيل تُقرأ في الجملة نفسها (سبب، مبلغ) بدل تركها للتفصيل.
_REASON_KEYS = ("reason", "reject_reason", "cancel_reason")
_TOTAL_KEYS = ("total", "grand_total", "amount")
# الإجراءات التي يُذكر فيها مبلغ المستند: الإنشاء والترحيل والعكس والرد.
_AMOUNT_ACTIONS = frozenset({"create", "post", "reverse", "refund", "allocate", "convert"})

# أكواد أسباب يكتبها البرنامج تُقرأ عربيًا (وما لم يُعرف يمرّ كما هو).
REASON_LABELS = {
    "termination": "إنهاء خدمة",
    "resignation": "استقالة",
    "retirement": "بلوغ سن المعاش",
    "dismissal_art": "فصل تأديبي",
    "missing": "مفقود",
    "disabled": "معطّل",
    "error": "خطأ",
    "expired": "منتهي الصلاحية",
    "ok": "سليم",
    "unreadable": "غير مقروء",
    "user_deactivated": "حساب موقوف",
    "smtp_unconfigured": "البريد غير مضبوط",
    "invoice_missing": "الفاتورة غير موجودة",
    "invoice_reversed": "الفاتورة معكوسة",
    "reversal_of_source_payment": "عكس دفعة أصلية",
    "reversal_of_source_receipt": "عكس إيصال أصلي",
    "sheet_tax_changed": "تغيّرت ضريبة الشيت",
    "awarded_other_quote": "أُرسي على عرض آخر",
}

# مفاتيح تفاصيل تُعرض بعنوان عربي في سطر التفصيل.
DETAIL_LABELS = {
    "total": "الإجمالي",
    "subtotal": "الإجمالي قبل الضريبة",
    "amount": "المبلغ",
    "value": "القيمة",
    "quantity": "الكمية",
    "unit_cost": "تكلفة الوحدة",
    "unit_price": "السعر",
    "price": "السعر",
    "discount_total": "الخصم",
    "tax_total": "الضريبة",
    "currency": "العملة",
    "exchange_rate": "سعر الصرف",
    "journal_entry": "القيد المحاسبي",
    # رقم قيد العكس وعدّاد المرتجعات المسودة: كانا يظهران بمفتاحهما
    # الإنجليزي في سطر التفاصيل («journal_number: JE-00002») — ٢٨/١٢.
    "journal_number": "قيد العكس",
    "draft_returns_left": "مرتجعات مسودة معلّقة",
    "product_name": "المنتج",
    "product": "المنتج",
    "customer": "العميل",
    "supplier": "المورّد",
    "branch": "الفرع",
    "warehouse": "المخزن",
    "treasury_account": "حساب الخزينة",
    "status": "الحالة",
    "number": "الرقم",
    "notes": "الملاحظات",
    "description": "البيان",
    "date": "التاريخ",
    "due_date": "تاريخ الاستحقاق",
    "invoice_date": "تاريخ الفاتورة",
    "reference": "المرجع",
    "rfq": "طلب عرض الأسعار",
    "quote": "عرض السعر",
    "reason": "السبب",
    "reject_reason": "سبب الرفض",
    "cancel_reason": "سبب الإلغاء",
    "from_status": "من حالة",
    "to_status": "إلى حالة",
    "status_from": "من حالة",
    "status_to": "إلى حالة",
    "previous_status": "الحالة السابقة",
    "filename": "الملف",
    "size": "الحجم",
    "user": "المستخدم",
    "role": "الدور",
    "permissions": "الصلاحيات",
    "kind": "النوع",
    "transaction_date": "تاريخ الحركة",
    "allocations": "التخصيصات",
    "customer_name": "العميل",
    "supplier_name": "المورّد",
    "treasury_transaction": "حركة الخزينة",
    "order": "الأمر",
    "purchase_order": "أمر الشراء",
    "valid_until": "صالح حتى",
    "delivery_days": "أيام التوريد",
    "awarded_quote": "العرض المُرسي",
    "draft": "مسودة",
    "entry_date": "تاريخ القيد",
    "order_date": "تاريخ الأمر",
    "price_list": "قائمة الأسعار",
    "department": "الإدارة",
    "method": "الطريقة",
    "payment_method": "طريقة الدفع",
    "cheque_number": "رقم الشيك",
    "employee": "الموظف",
    "project": "المشروع",
    "cost_center": "مركز التكلفة",
    "account": "الحساب",
    "debit": "مدين",
    "credit": "دائن",
}

# مفاتيح علاقات: قيمتها معرّف رقمي لا يُقرأ، فتظهر باسمها في مكان آخر
# (اسم العميل/المورّد، عمود الفرع) ولا تُعرض رقمًا في سطر التفصيل.
RELATION_DETAIL_KEYS = frozenset(
    {
        "branch",
        "customer",
        "supplier",
        "product",
        "warehouse",
        "order",
        "quote",
        "rfq",
        "department",
        "treasury_account",
        "treasury_transaction",
        "purchase_order",
        "price_list",
        "employee",
        "project",
        "role",
        "user",
        "account",
        "cost_center",
    }
)

# مفاتيح تقنية لا تُعرض للقارئ: ما تقوله الجملة نفسها، أو بنية داخلية.
HIDDEN_DETAIL_KEYS = frozenset(
    {
        "changes",
        "snapshot",
        "event",
        "audit_lines",
        "lines",
        "updated_at",
        "from_status",
        "to_status",
        "status_from",
        "status_to",
    }
)


def _clean(value) -> str:
    """قيمة نصية للعرض: الفراغ والـNone شرطة."""
    if value is None:
        return "—"
    text = str(value).strip()
    return text or "—"


# علامتا العزل: تُحيطان بالجزء اللاتيني/الرقمي فيبقى في موضعه داخل نص عربي.
# بلا عزل، «الكمية من 5 إلى 8» تُقرأ «5 من إلى 8» لأن الأرقام محايدة الاتجاه.
LRI = "\u2066"
PDI = "\u2069"
# الأرقام الهندية في الجمل: مطفأة (البرنامج كله بأرقام لاتينية). تُفتح للمقارنة.
USE_ARABIC_DIGITS = False
_ARABIC_DIGITS = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")


# مقطع لاتيني/رقمي واحد داخل نص عربي: SI-00012، 120.50، 5.
_LATIN_RUN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/\-]*")


def isolate(text: str) -> str:
    """يحيط **المقاطع اللاتينية والرقمية** بعلامتي عزل اتجاه (LRI…PDI).

    النص العربي يبقى خارج العزل: لفّ الجملة العربية كلها بعزل واحد يجعل
    الكلمات العربية داخلها تُرتَّب شمال-يمين (سبب مثل «الكمية 5 أكبر من
    المتاح 3» كان يُقرأ مقلوبًا). فالعزل هنا على كل مقطع لاتيني وحده.
    """
    value = str(text or "")
    if not value:
        return value
    return _LATIN_RUN.sub(lambda match: f"{LRI}{match.group(0)}{PDI}", value)


def tidy_number(text: str) -> str:
    """«8.000» ⇒ «8» و«120.50» تبقى كما هي — أصفار زائدة لا تُقرأ."""
    value = str(text or "").strip()
    if not value or not value.replace(".", "", 1).replace(",", "", 1).isdigit():
        return value
    if "." in value:
        whole, _, fraction = value.partition(".")
        if fraction.strip("0") == "":
            value = whole
    return value.translate(_ARABIC_DIGITS) if USE_ARABIC_DIGITS else value


def _changes_clause(changes) -> str:
    """«عدّل بند «أرز» — الكمية من 5 إلى 8، والسعر من 100 إلى 120».

    تغييرات البند نفسه تُجمع في جملة واحدة بدل تكرار «غيّر بند …» لكل حقل:
    اسم البند يُقال مرة، والحقول تتوالى بعده.
    """
    grouped: dict[str, list[tuple[str, str, str]]] = {}
    plain: list[tuple[str, str, str]] = []
    for change in changes[:MAX_CHANGES_IN_SENTENCE]:
        label = str(change.get("label") or change.get("field") or "")
        old = isolate(tidy_number(_clean(change.get("old"))))
        new = isolate(tidy_number(_clean(change.get("new"))))
        prefix, separator, sub = label.partition(" — ")
        if separator and sub:
            grouped.setdefault(prefix, []).append((sub, old, new))
        else:
            plain.append((label, old, new))
    parts = [
        f"عدّل {prefix} — " + "، و".join(f"{sub} من {old} إلى {new}" for sub, old, new in items)
        for prefix, items in grouped.items()
    ]
    parts.extend(f"غيّر {label} من {old} إلى {new}" for label, old, new in plain)
    clause = "، و".join(parts)
    # الباقي يُحسب بعدد التغييرات لا بعدد الجمل: تغييران في بند واحد = جملة واحدة.
    remaining = len(changes) - min(len(changes), MAX_CHANGES_IN_SENTENCE)
    if remaining > 0:
        clause = f"{clause}، و{remaining} تغيير آخر"
    return clause


def _choice_label(resource_type, field_name, value) -> str:
    """رمز اختيار (DRAFT) باسمه العربي من الموديل، وإلا الرمز كما هو."""
    model = document_model(resource_type)
    if model is not None:
        try:
            field = model._meta.get_field(field_name)
        except Exception:
            field = None
        choices = getattr(field, "choices", None) if field is not None else None
        if choices:
            for code, label in choices:
                if str(code) == str(value):
                    return str(label)
    return str(value)


def status_transition(details, resource_type) -> dict | None:
    """انتقال الحالة في الحدث بأسماء عربية — يقبل المفتاحين المستعملين.

    بعض الأحداث تكتب `from_status`/`to_status` وأخرى `status_from`/`status_to`.
    """
    if not isinstance(details, dict):
        return None
    before = details.get("from_status", details.get("status_from", details.get("previous_status")))
    after = details.get("to_status", details.get("status_to"))
    if before is None and after is None:
        return None
    return {
        "from": "—" if before is None else _choice_label(resource_type, "status", before),
        "to": "—" if after is None else _choice_label(resource_type, "status", after),
    }


def reason_text(value) -> str:
    """سبب مكتوب بكود البرنامج يُقرأ عربيًا."""
    text = str(value or "").strip()
    if not text:
        return ""
    return REASON_LABELS.get(text, text)


def _looks_like_number(label: str) -> bool:
    """هل البيان رقم مستند (SI-00012، PO-00003) لا وصفًا حرًا؟"""
    text = label.strip()
    if not text or "مسودة" in text:
        return False
    # وصف حر طويل أو يحوي « — » ليس رقمًا.
    return len(text) <= 24 and not text.count(" ") > 1 and any(ch.isdigit() for ch in text)


def _document_head(phrase: str, resource_type: str, label: str) -> str:
    """«فاتورة بيع رقم SI-00012» أو «حركة خزينة (الخزينة الرئيسية — صرف)»."""
    document = resource_label(resource_type)
    text = str(label or "").strip()
    if not text:
        return document
    if _looks_like_number(text):
        return f"{document} رقم {isolate(text)}"
    return f"{document} ({isolate(text)})"


def _amount_clause(details, resource_type, action) -> str | None:
    """مبلغ المستند إن ذُكر في الحدث وكان الإجراء يستحق ذكره."""
    if action not in _AMOUNT_ACTIONS:
        return None
    snapshot = details.get("snapshot") if isinstance(details.get("snapshot"), dict) else {}
    for key in _TOTAL_KEYS:
        value = details.get(key, snapshot.get(key))
        if value in (None, ""):
            continue
        formatted = _format_number(value, document_model(resource_type), key)
        if formatted.strip("0,. ") == "":  # صفر لا يُقال
            continue
        label = "المبلغ" if key == "amount" else "الإجمالي"
        return f"{label} {isolate(formatted)}"
    return None


def _extra_clauses(details, resource_type, action) -> list[str]:
    """بنود تُضاف للجملة: انتقال الحالة، والسبب، والمبلغ."""
    if not isinstance(details, dict):
        return []
    clauses = []
    status = status_transition(details, resource_type)
    if status and status.get("to") not in (None, "", "—"):
        clauses.append(f"الحالة من {isolate(status['from'])} إلى {isolate(status['to'])}")
    for key in _REASON_KEYS:
        value = details.get(key)
        if value:
            clauses.append(f"السبب: {isolate(reason_text(value))}")
            break
    amount = _amount_clause(details, resource_type, action)
    if amount:
        clauses.append(amount)
    return clauses


def _format_number(value, model, key) -> str:
    """رقم كما يعرضه السجل: فواصل آلاف بلا كسور زائدة."""
    from .chatter import format_value

    try:
        return format_value(model, key, value)
    except Exception:  # pragma: no cover - قيمة غريبة لا تُفشل العرض
        return _clean(value)


def build_sentence(*, user_name, action, resource_type, label, changes, details) -> str:
    """جملة الحدث كاملة: «أحمد الشاعر عدّل فاتورة بيع رقم SI-00012 — …»."""
    phrase = ACTION_PHRASES.get(str(action)) or "أجرى إجراءً على"
    subject = isolate(_clean(user_name))
    if action in SELF_CONTAINED_ACTIONS:
        head = f"{subject} {phrase}"
        if label:
            head = f"{head} — {label}"
    else:
        head = f"{subject} {phrase} {_document_head(phrase, resource_type, label)}"
    clauses = []
    if changes:
        clauses.append(_changes_clause(changes))
    clauses.extend(_extra_clauses(details, resource_type, action))
    return " — ".join([head, *clauses])


def _detail_label(key: str) -> str:
    """عنوان عربي لمفتاح تفصيل — ويُقرأ `customer_name` بعنوان `customer`."""
    if key in DETAIL_LABELS:
        return DETAIL_LABELS[key]
    if key.endswith("_name"):
        base = key[: -len("_name")]
        if base in DETAIL_LABELS:
            return DETAIL_LABELS[base]
    return key


def details_rows(details, resource_type) -> list[dict]:
    """بقية التفاصيل بعناوين عربية وقيم مقروءة — بلا مفاتيح إنجليزية.

    التغييرات وانتقال الحالة والسبب تُعرض في أماكنها، فلا تتكرر هنا،
    واللقطة الخام والمفاتيح التقنية لا تُعرض أصلًا.
    """
    if not isinstance(details, dict):
        return []
    model = document_model(resource_type)
    rows = []
    for key, value in details.items():
        if key in HIDDEN_DETAIL_KEYS or key in _REASON_KEYS:
            continue
        if key in RELATION_DETAIL_KEYS and isinstance(value, int):
            # معرّف علاقة لا يُقرأ: اسمه يظهر في موضعه (العميل/المورّد/الفرع).
            continue
        if isinstance(value, (dict, list)):
            # بنود أو بنية متداخلة: عددها أهم من محتواها في سطر التفصيل.
            count = len(value)
            rows.append({"label": _detail_label(key), "value": f"{count} عنصر" if count else "—"})
            continue
        formatted = _format_number(value, model, key)
        if key == "status":
            formatted = _choice_label(resource_type, "status", value)
        rows.append({"label": _detail_label(key), "value": formatted})
    return rows


def user_display_name(entry) -> str:
    """اسم فاعل الحدث كما يعرضه السجل."""
    user = getattr(entry, "user", None)
    if user is None:
        return "—"
    return (user.get_full_name() or "").strip() or user.username


def build_presentation(entries, *, details_of, label_of=None) -> dict[int, dict]:
    """عرض كل حدث في الصفحة: الجملة والتغييرات والموديول — بلا استعلام لكل صف.

    التغييرات تُبنى دفعة واحدة لكل نوع مستند (حلّ أسماء العلاقات
    باستعلام واحد لكل حقل، انظر `audit.chatter.build_changes`)، فصفحة
    بمئة حدث لا تكلّف مئة استعلام.

    `details_of` يُرجع تفاصيل الحدث كما ستُعرض فعلًا (بعد حجب الرواتب
    وأسرار النسخ)، و`label_of` يُرجع بيان المستند كما سيُعرض (اسم ملف
    النسخة الاحتياطية محجوب عمن لا يدير النسخ) — فلا تكشف الجملة ما
    يحجبه السجل.
    """
    read_label = label_of or (lambda entry: entry.label)
    groups: dict[str, list] = {}
    for entry in entries:
        groups.setdefault(entry.resource_type, []).append(entry)

    changes_by_pk: dict[int, list] = {}
    for resource_type, group in groups.items():
        built = build_changes(resource_type, group, details_of=details_of)
        for entry, rows in zip(group, built):
            changes_by_pk[entry.pk] = rows

    presentation = {}
    for entry in entries:
        details = details_of(entry)
        changes = [
            {**change, "old": tidy_number(change.get("old")), "new": tidy_number(change.get("new"))}
            for change in changes_by_pk.get(entry.pk, [])
        ]
        code = module_of(entry.resource_type)
        user_name = user_display_name(entry)
        label = read_label(entry)
        presentation[entry.pk] = {
            "module": code,
            "module_label": module_label(code),
            "user_name": user_name,
            "resource_label": resource_label(entry.resource_type),
            "label": label,
            "changes": changes,
            "status": status_transition(details, entry.resource_type),
            "details_rows": details_rows(details, entry.resource_type),
            "sentence": build_sentence(
                user_name=user_name,
                action=entry.action,
                resource_type=entry.resource_type,
                label=label,
                changes=changes,
                details=details,
            ),
        }
    return presentation


def resource_types_of_module(code: str) -> list[str]:
    """أنواع المستندات التي يملكها موديول — لتصفية السجل بالموديول."""
    return sorted({resource for resource, module in RESOURCE_MODULES.items() if module == code})
