"""ترجمة أحداث التدقيق إلى نص مقروء — «سجل المستند» بنمط chatter أودو.

التدقيق يُخزَّن كما هو (مفاتيح حقول الموديل وقيمها الخام: معرّفات
علاقات، ورموز اختيارات). العرض هنا يحوّلها إلى ما يقرأه إنسان:

- اسم الحقل بالعربي من `verbose_name` في الموديل نفسه، فلا تبقى
  `customer` في الشاشة.
- القيمة القديمة والجديدة بأسماء لا أرقام: «شركة النيل» بدل 12.
  حلّ العلاقات يتم **دفعة واحدة لكل حقل** في الاستعلام الواحد
  (`in_bulk` على معرّفات الحدث كله)، فلا استعلام لكل حدث ولا N+1.
- رموز الاختيارات بأسمائها العربية (`DRAFT` ⇒ «مسودة»).
- المبالغ والتواريخ والنعم/لا بصيغة مقروءة.

ما لا يعرفه السجل (حقل غير موجود في الموديل، أو حدث كتب مسمّاه
العربي بنفسه كما في فاتورة البيع) يمرّ كما هو بلا تحويل.
"""

from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from django.apps import apps

# نوع التدقيق (AuditLog.resource_type) ← موديل المستند.
# يُقرأ منه اسم الحقل العربي ونوعه ورموز اختياراته، فلا تُكرَّر
# الخرائط في مكانين.
RESOURCE_MODELS = {
    "sales_invoice": "retail.SalesInvoice",
    "sales_return": "retail.SalesReturn",
    "sales_order": "retail.SalesOrder",
    "sales_quotation": "retail.SalesQuotation",
    "customer_receipt": "retail.CustomerReceipt",
    "stock_transfer": "retail.StockTransfer",
    "stock_adjustment": "retail.StockAdjustment",
    "purchase_invoice": "purchasing.PurchaseInvoice",
    "purchase_order": "purchasing.PurchaseOrder",
    "purchase_return": "purchasing.PurchaseReturn",
    "supplier_payment": "purchasing.SupplierPayment",
    "supplier_advance": "purchasing.SupplierAdvance",
    "goods_receipt": "purchasing.GoodsReceiptNote",
    "journal_entry": "accounting.JournalEntry",
    "waybill": "logistics.Waybill",
    "trip": "logistics.Trip",
    "material_issue": "contracting.MaterialIssue",
    "material_issue_return": "contracting.MaterialIssueReturn",
    "progress_billing": "contracting.ProgressBilling",
    "direct_expense": "contracting.DirectExpense",
    "asset": "assets.Asset",
    "custody": "custody.Custody",
    "cheque": "cheques.Cheque",
    "accrual": "accruals.Accrual",
}

# فعل الحدث بصيغة تقرأ كسطر في خط زمني: «أنشأ» لا «إنشاء».
ACTION_VERBS = {
    "create": "أنشأ المستند",
    "update": "عدّل البيانات",
    "delete": "حذف المستند",
    "post": "رحّل المستند",
    "reverse": "عكس المستند",
    "approve": "اعتمد المستند",
    "reject": "رفض المستند",
    "cancel": "ألغى المستند",
    "submit": "أرسل المستند للاعتماد",
    "confirm": "أكّد المستند",
    "convert": "حوّل المستند",
    "close": "أقفل",
    "reopen": "أعاد الفتح",
    "send": "أرسل المستند",
    "accept": "قبل",
    "start": "بدأت الرحلة",
    "match": "طابق",
    "allocate": "خصّص الدفعة",
    "refund": "رد المبلغ",
    "calculate": "احتسب",
    "recalculate": "أعاد الاحتساب",
}

# حقول لا تُعرض في سجل المستند: تكرار لما يقوله الحدث نفسه أو تفاصيل
# داخلية لا تخص القارئ.
HIDDEN_FIELDS = frozenset({"status", "audit_lines", "lines", "updated_at"})

# أسماء عربية لحقول غير موجودة في الموديل المُعلن (لقطات يدوية كتبتها
# الواجهات بمفاتيح إنجليزية) — تُستخدم حين لا يجد الموديل الحقل.
FALLBACK_LABELS = {
    "customer": "العميل",
    "supplier": "المورّد",
    "branch": "الفرع",
    "warehouse": "المخزن",
    "product": "المنتج",
    "treasury_account": "حساب الخزينة",
    "journal_entry": "القيد المحاسبي",
    "payment_method": "طريقة الدفع",
    "invoice_date": "تاريخ الفاتورة",
    "order_date": "تاريخ الأمر",
    "due_date": "تاريخ الاستحقاق",
    "notes": "الملاحظات",
    "total": "الإجمالي",
    "subtotal": "الإجمالي قبل الضريبة",
    "discount_total": "الخصم",
    "tax_total": "الضريبة",
    "currency": "العملة",
    "exchange_rate": "سعر الصرف",
    "price_list": "قائمة الأسعار",
    "quotation": "عرض السعر",
    "owner": "صاحب العربية",
    "vehicle": "العربية",
    "driver": "السائق",
    "shipper": "الشاحن",
    "delegate": "المندوب",
    "project": "المشروع",
    "material_issue": "صرفية المواد",
    "quantity": "الكمية",
    "unit_price": "السعر",
    "price": "السعر",
    "amount": "المبلغ",
    "date": "التاريخ",
    "reference": "المرجع",
    "description": "البيان",
    "account": "الحساب",
    "debit": "مدين",
    "credit": "دائن",
    "from_status": "من حالة",
    "to_status": "إلى حالة",
    # حقول البوليصة: اسم الحقل في الموديل إنجليزي، والمسمّى العربي يُقرأ هنا.
    "cargo_description": "وصف البضاعة",
    "origin": "من",
    "destination": "إلى",
    "client_price": "سعر الشركة",
    "owner_price": "سعر صاحب العربية",
    "pieces": "عدد الطرود",
    "weight": "الوزن",
    "plate_number": "رقم اللوحة",
    "pickup_date": "تاريخ التحميل",
    "delivery_date": "تاريخ التسليم",
    "pricing_mode": "طريقة التسعير",
    "delegate_name": "المندوب",
}

_MONEY_FIELDS = frozenset(
    {
        "total",
        "subtotal",
        "discount_total",
        "tax_total",
        "amount",
        "unit_price",
        "price",
        "debit",
        "credit",
        "quantity",
        "exchange_rate",
        "balance",
        "wht_amount",
        "paid_amount",
        "remaining_amount",
    }
)


def document_model(resource_type):
    """موديل نوع المستند، أو None إن لم يكن مسجَّلًا."""
    path = RESOURCE_MODELS.get(resource_type)
    if not path:
        return None
    try:
        return apps.get_model(path)
    except LookupError:
        return None


def _model_field(model, name):
    if model is None:
        return None
    try:
        return model._meta.get_field(name)
    except Exception:
        return None


def field_label(model, name):
    """اسم الحقل بالعربي: من الموديل أولًا، ثم خريطة احتياطية."""
    field = _model_field(model, name)
    if field is not None:
        verbose = str(getattr(field, "verbose_name", "") or "").strip()
        # verbose_name الافتراضي في Django هو اسم الحقل نفسه — لا يصلح للعرض.
        if verbose and verbose != name:
            return verbose
    return FALLBACK_LABELS.get(name, name)


def _choice_labels(field):
    """رموز الاختيارات ← أسماؤها العربية، أو {} لحقل بلا اختيارات."""
    choices = getattr(field, "choices", None)
    if not choices:
        return {}
    return {str(value): str(label) for value, label in choices}


def _format_money(value):
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return str(value)
    if number == number.to_integral_value():
        return f"{number:,.0f}"
    return f"{number:,.2f}"


def _format_date(value):
    text = str(value)
    try:
        return date.fromisoformat(text[:10]).strftime("%d/%m/%Y")
    except ValueError:
        return text


def _format_scalar(model, name, value):
    """قيمة واحدة بصيغة مقروءة (بلا حلّ علاقات — انظر format_values)."""
    if value is None or value == "":
        return "—"
    if isinstance(value, bool):
        return "نعم" if value else "لا"
    field = _model_field(model, name)
    if field is not None:
        choice = _choice_labels(field).get(str(value))
        if choice is not None:
            return choice
    if name in _MONEY_FIELDS:
        return _format_money(value)
    if isinstance(value, str) and len(value) >= 10 and value[4:5] == "-" and value[7:8] == "-":
        return _format_date(value)
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        return value
    return str(value)


def _related_display(obj):
    """اسم الكائن المرتبط كما يظهر للمستخدم."""
    for attr in ("name", "name_ar", "number", "code", "title"):
        text = getattr(obj, attr, None)
        if text:
            return str(text)
    return str(obj)


def _fk_targets(model, field_names):
    """حقول العلاقات المطلوب حلّها من بين أسماء الحقول."""
    targets = {}
    for name in field_names:
        field = _model_field(model, name)
        if field is not None and getattr(field, "many_to_one", False):
            targets[name] = field.related_model
    return targets


def change_key(change):
    """مفتاح الحقل في الموديل لحدث تغيير.

    الأحداث الجديدة تحمل `key` صريحًا (مفتاح الموديل) مع `field` (المسمّى
    العربي)، والأحداث الأقدم تحمل `field` وحده — إمّا مفتاحًا أو مسمّى.
    """
    return str(change.get("key") or change.get("field") or "")


def change_label(model, change):
    """مسمّى الحقل للعرض: المسمّى العربي إن كتبه الحدث، وإلا اسم الموديل.

    الأحداث العامة تكتب `field` مساويًا لمفتاح الموديل (`cargo_description`)
    ومعها `key`، فلا يُعرض المفتاح الإنجليزي: يُقرأ الاسم من الموديل.
    """
    written = str(change.get("field") or "").strip()
    key = change_key(change)
    if change.get("key") and written and written != key:
        return written
    return field_label(model, key)


def build_changes(resource_type, entries, details_of=None):
    """قائمة تغييرات كل حدث، بلا استعلام لكل حقل.

    يُقرأ كل حدث مرة واحدة، وتُجمع معرّفات العلاقات لكل حقل، ثم
    يُحلّ الحقل باستعلام واحد (`in_bulk`) يخدم كل أحداث المستند.

    `details_of` يُرجع تفاصيل الحدث المعروضة (بعد حجب ما يُحجب)، وإلا
    فتفاصيله كما حُفظت. سجل التدقيق العام يمرّره ليحجب الرواتب وأسرار
    النسخ من التغييرات كما يحجبها من التفاصيل نفسها.
    """
    read_details = details_of or (lambda entry: entry.details)
    model = document_model(resource_type)
    wanted = {}
    for entry in entries:
        details = read_details(entry)
        details = details if isinstance(details, dict) else {}
        for change in details.get("changes") or []:
            if not isinstance(change, dict):
                continue
            name = change_key(change)
            if not name or name in HIDDEN_FIELDS:
                continue
            wanted.setdefault(name, set())
            for side in ("old", "new"):
                value = change.get(side)
                if isinstance(value, int) or (isinstance(value, str) and value.isdigit()):
                    wanted[name].add(int(value))

    # استعلام واحد لكل حقل علاقة (لا لكل حدث) — وأغلب المستندات حقلان أو ثلاثة.
    resolved = {}
    for name, model_class in _fk_targets(model, wanted).items():
        ids = wanted.get(name) or set()
        if not ids:
            continue
        try:
            objects = model_class.objects.in_bulk(list(ids))
        except Exception:
            continue
        resolved[name] = {pk: _related_display(obj) for pk, obj in objects.items()}

    built = []
    for entry in entries:
        details = read_details(entry)
        details = details if isinstance(details, dict) else {}
        rows = []
        for change in details.get("changes") or []:
            if not isinstance(change, dict):
                continue
            name = change_key(change)
            if not name or name in HIDDEN_FIELDS:
                continue
            rows.append(
                {
                    "field": name,
                    "label": change_label(model, change),
                    "old": format_value(model, name, change.get("old"), resolved.get(name)),
                    "new": format_value(model, name, change.get("new"), resolved.get(name)),
                }
            )
        built.append(rows)
    return built


def format_value(model, name, value, related=None):
    """قيمة حقل بصيغة مقروءة: اسم الكائن المرتبط إن وُجد، وإلا الصيغة العادية."""
    if related is not None:
        if value is None or value == "":
            return "—"
        try:
            return related.get(int(value), str(value))
        except (TypeError, ValueError):
            return str(value)
    if isinstance(value, list):
        # بنود المستند: عددها أهم من محتواها في سطر السجل.
        return f"{len(value)} سطر" if value else "—"
    return _format_scalar(model, name, value)


def status_labels(resource_type, entry):
    """انتقال الحالة في الحدث: «مسودة ← معتمدة» بأسماء عربية."""
    details = entry.details if isinstance(entry.details, dict) else {}
    before = details.get("from_status")
    after = details.get("to_status")
    if before is None and after is None:
        return None
    model = document_model(resource_type)
    field = _model_field(model, "status")
    labels = _choice_labels(field) if field is not None else {}
    return {
        "from": labels.get(str(before), "—" if before is None else str(before)),
        "to": labels.get(str(after), "—" if after is None else str(after)),
    }


def action_verb(action):
    """فعل الحدث كما يُقرأ في خط زمني."""
    return ACTION_VERBS.get(str(action), "")


def user_initial(name):
    """أول حرف من اسم المستخدم للدائرة في السجل."""
    text = str(name or "").strip()
    return text[:1] if text else "؟"


def describe_timestamp(value):
    """نص التاريخ الكامل — يظهر في tooltip السطر."""
    if isinstance(value, datetime):
        return value.strftime("%d/%m/%Y %H:%M")
    return str(value)
