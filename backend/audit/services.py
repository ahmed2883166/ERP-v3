"""مساعِد تسجيل أحداث التدقيق.

القاعدة: التسجيل لا يكسر أبدًا العملية الأصلية — أي خطأ أثناء الكتابة
يُسجَّل في سجل الأخطاء فقط، والعملية تكمل (نفس مبدأ البرنامج القديم:
«Auditing must never turn a completed business request into a 500»).
"""

import logging

from .models import AuditLog

logger = logging.getLogger(__name__)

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
}


def resource_label(resource_type: str) -> str:
    return RESOURCE_LABELS.get(resource_type, resource_type)


def log_action(*, user=None, company=None, action, resource_type, object_id=None, label="", details=None):
    """تسجيل حدث تدقيق واحد. لا يرفع استثناءً أبدًا."""
    if company is None:
        return None
    if user is not None and not getattr(user, "pk", None):
        user = None
    try:
        return AuditLog.objects.create(
            company=company,
            user=user,
            action=action,
            resource_type=resource_type,
            object_id=object_id,
            label=str(label or "")[:120],
            details=details or {},
        )
    except Exception:
        # سجل التدقيق لا يكسر العملية الأصلية أبدًا.
        logger.exception("Could not persist audit log event")
        return None
