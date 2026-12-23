"""سجل تدقيق مستندات دورة المشتريات — فوق الهوك الموحد audit.services.log_model_change.

قبل هذا الملف كانت الواجهات تسجّل الإنشاء والترحيل والاعتماد فقط، فكان
تعديل مسودة أو حذفها أو إرسال طلب عروض أو رفض عرض يمر بلا أثر. هنا:

- حقول اللقطة لكل مستند في مكان واحد، فلا تختلف بين إنشاء وتعديل وحذف.
- `PurchaseAuditMixin` يضيف حدثَي update/delete لأي viewset مستند، بلقطة
  «قبل» تُحسب قبل الحفظ، فيحمل الحدث القيم القديمة والجديدة والفاعل والوقت.
- `log_status_change` لأحداث الانتقال (إرسال/رفض/إلغاء) التي كانت تغيّر
  الحالة في الواجهة بلا سجل.

الأحداث تستخدم قيم `AuditLog.Action` القائمة — submit للإرسال، reject
للرفض، cancel للإلغاء، approve للاعتماد والترسية — فلا قيم action جديدة
ولا ميجريشن من هذا الملف.

التدقيق لا يغيّر أي سلوك محاسبي أو مخزوني: كل ما هنا كتابة سجل بعد
العملية (أو قبل الحذف داخل المعاملة نفسها).
"""

from audit.models import AuditLog
from audit.services import audit_values, log_model_change

# حقول اللقطة لكل مستند: الرأس كله، بلا بنود (البنود تظهر أثرها في
# الإجماليات: تعديل بند يغيّر subtotal/tax_total/total فيُسجَّل).
PURCHASE_ORDER_AUDIT_FIELDS = (
    "branch",
    "supplier",
    "number",
    "order_date",
    "status",
    "subtotal",
    "tax_total",
    "total",
    "price_list",
    "rfq",
    "notes",
)

PURCHASE_INVOICE_AUDIT_FIELDS = (
    "branch",
    "supplier",
    "purchase_order",
    "goods_receipt",
    "number",
    "invoice_date",
    "due_date",
    "status",
    "currency",
    "exchange_rate",
    "subtotal",
    "discount_amount",
    "discount_amount_fc",
    "tax_total",
    "total",
    "subtotal_fc",
    "tax_total_fc",
    "total_fc",
    "wht_rate",
    "wht_amount",
    "wht_amount_fc",
    "asset",
    "price_list",
    "notes",
)

PURCHASE_RETURN_AUDIT_FIELDS = (
    "branch",
    "supplier",
    "purchase_invoice",
    "number",
    "return_date",
    "status",
    "subtotal",
    "tax_total",
    "total",
    "notes",
)

SUPPLIER_RFQ_AUDIT_FIELDS = (
    "branch",
    "number",
    "title",
    "rfq_date",
    "needed_by",
    "status",
    "notes",
)

SUPPLIER_QUOTE_AUDIT_FIELDS = (
    "rfq",
    "supplier",
    "status",
    "delivery_days",
    "valid_until",
    "total",
    "notes",
)

GOODS_RECEIPT_AUDIT_FIELDS = (
    "branch",
    "supplier",
    "purchase_order",
    "warehouse",
    "number",
    "receipt_date",
    "received_by",
    "received_by_name",
    "status",
    "notes",
)

_VALID_ACTIONS = frozenset(AuditLog.Action.values)


def check_action(action: str) -> str:
    """رفض إجراء غير معرَّف في AuditLog.Action — خطأ برمجي لا سجل مشوَّه."""
    if action not in _VALID_ACTIONS:
        raise ValueError(f"إجراء تدقيق غير معروف: {action}")
    return action


def quote_label(quote) -> str:
    """وسم عرض سعر مورّد: رقم الطلب — اسم المورّد (العرض بلا رقم)."""
    from core.numbering import display_number

    return f"{display_number(quote.rfq)} — {quote.supplier.name}"


class PurchaseAuditMixin:
    """تدقيق تعديل/حذف مستند شراء داخل الـ viewset.

    كل viewset يضع `audit_resource_type` و`audit_fields`. الإنشاء يبقى
    مسجَّلًا في `perform_create` الخاص بكل viewset (يحمل بيانات إضافية
    مثل الإجمالي أو أمر الشراء)، عدا عروض الموردين فيسجّلها viewsetها.
    """

    audit_resource_type = ""
    audit_fields = ()

    # -- أدوات -----------------------------------------------------------
    def audit_label(self, instance) -> str:
        from core.numbering import display_number

        number = getattr(instance, "number", "") or ""
        if number:
            return number
        if hasattr(instance, "number"):
            # مستند بلا رقم بعد (مسودة): «مسودة #المعرّف» لا وسم فارغ.
            return display_number(instance)
        if getattr(instance, "rfq_id", None) is not None and getattr(instance, "supplier_id", None) is not None:
            return quote_label(instance)
        return ""

    @staticmethod
    def audit_company(instance):
        company = getattr(instance, "company", None)
        if company is not None:
            return company
        # عرض المورّد بلا company: شركته من طلبه.
        return getattr(getattr(instance, "rfq", None), "company", None)

    def log_audit(self, instance, action, *, before=None, object_id=None, details=None):
        """حدث تدقيق واحد على المستند: الفاعل والوقت واللقطة أو التغييرات."""
        check_action(action)
        return log_model_change(
            instance=instance,
            fields=self.audit_fields,
            action=action,
            resource_type=self.audit_resource_type,
            user=getattr(self.request, "user", None),
            company=self.audit_company(instance),
            object_id=object_id,
            label=self.audit_label(instance),
            before=before,
            details=details,
        )

    def log_status_change(self, instance, action, *, from_status, details=None):
        """حدث انتقال حالة (إرسال/رفض/إلغاء): من حالة إلى حالة + اللقطة."""
        payload = {"from_status": from_status, "to_status": instance.status}
        payload.update(details or {})
        return self.log_audit(instance, action, details=payload)

    # -- دورة الحفظ ------------------------------------------------------
    def perform_update(self, serializer):
        # اللقطة قبل الحفظ — بعده لا تُعرف القيم القديمة. بلا تغيير
        # فعلي لا يُكتب حدث (الهوك يعيد None).
        before = audit_values(serializer.instance, self.audit_fields)
        instance = serializer.save()
        self.log_audit(instance, "update", before=before)
        return instance

    def perform_destroy(self, instance):
        # السجل قبل الحذف: القيم كلها حاضرة على الكائن بلا استعلام،
        # والطلب معاملة واحدة (ATOMIC_REQUESTS) فلو فشل الحذف تراجع
        # السجل معه.
        object_id = instance.pk
        self.log_audit(instance, "delete", object_id=object_id)
        return super().perform_destroy(instance)
