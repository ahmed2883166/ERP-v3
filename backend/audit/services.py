"""مساعِد تسجيل أحداث التدقيق.

القاعدة: لا عملية مالية أو إدارية بلا سجل تدقيق محفوظ. فشل كتابة
السجل يرفع الاستثناء إلى العملية الأصلية بدل ابتلاعه، فتتراجع
المعاملة المحيطة بها (طلبات API معاملاتية، وخدمات الترحيل/الاعتماد
داخل transaction.atomic) ولا تنجح العملية صامتة بلا أثر.
"""

from .models import AuditLog

# الاسم العربي لكل نوع مستند — يُستخدم في الواجهة.
RESOURCE_LABELS = {
    "sales_invoice": "فاتورة مبيعات",
    "sales_return": "مرتجع مبيعات",
    "purchase_invoice": "فاتورة مشتريات",
    "purchase_order": "أمر شراء",
    "purchase_return": "مرتجع مشتريات",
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
    "treasury_transaction": "حركة خزينة",
    "employee": "موظف",
    "loan": "سلفة",
    "backup": "نسخة احتياطية",
    "restore": "استعادة نسخة",
    "reset": "تصفير البرنامج",
    "bank_reconciliation": "مطابقة بنك",
    "cheque": "شيك",
    "user": "مستخدم",
    "branch": "فرع",
    "role": "دور",
    "user_role": "إسناد دور",
    "company": "شركة",
}


def resource_label(resource_type: str) -> str:
    return RESOURCE_LABELS.get(resource_type, resource_type)


def log_action(*, user=None, company=None, action, resource_type, object_id=None, label="", details=None):
    """تسجيل حدث تدقيق واحد، أو رفع الخطأ لإفشال العملية الأصلية.

    الشركة الفارغة لا تعني تجاهل الحدث: يُحفظ بلا شركة (كما تبقى
    أحداث الشركة بعد تصفيرها)، حتى لا تختفي عملية إدارية على مستوى
    النظام. والمستخدم الممرَّر بلا مفتاح محفوظ خطأ صريح بدل تحويله
    صامتًا إلى فاعل مجهول.
    """
    if user is not None and not getattr(user, "pk", None):
        raise ValueError("لا يمكن تسجيل حدث تدقيق لمستخدم غير محفوظ.")
    if details is not None and not isinstance(details, dict):
        raise TypeError("تفاصيل حدث التدقيق يجب أن تكون قاموسًا.")
    return AuditLog.objects.create(
        company=company,
        user=user,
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
        if hasattr(value, "pk"):
            value = value.pk
        elif isinstance(value, (list, tuple, set)):
            value = sorted(str(item) for item in value)
        snapshot[field] = value
    return snapshot


def audit_changes(old, new):
    """قائمة قديم ← جديد للحقول التي تغيرت فعلًا بين لقطتين."""
    return [
        {"field": field, "old": old.get(field), "new": new.get(field)}
        for field in new
        if old.get(field) != new.get(field)
    ]
