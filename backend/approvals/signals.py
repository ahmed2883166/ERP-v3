"""إشارات بوابة الخصم: عند انتقال مستند إلى الترحيل/الاعتماد يُفحص
خصمه مقابل سياسة الشركة — بلا اعتماد معتمد يغطيه يُرفض الحفظ
بـ ValueError (تصل للعميل 400 برسالة واضحة بالسبب).

لا تُعدَّل خدمات retail/purchasing هنا — الإشارة هي نقطة الربط
الوحيدة، وتعمل فقط عند وجود سياسة مفعّلة للشركة.
"""
from django.db.models.signals import pre_save
from django.dispatch import receiver

from .models import FinancialApprovalRequest
from .services import enforce_discount_cap

DOC = FinancialApprovalRequest.DocType


def _old_status(model, pk):
    """حالة الصف الحالية في قاعدة البيانات (None إن كان جديدًا)."""
    if pk is None:
        return None
    return model.objects.filter(pk=pk).values_list(
        "status", flat=True).first()


def _gate(sender, instance, doc_type, target_status, **kwargs):
    if instance.status != target_status:
        return
    if instance.pk is None:
        # صف جديد يُنشأ مباشرةً بحالة الترحيل: لا بنود له بعد
        # (البنود تتطلب صف الفاتورة أصلًا)، فلا خصم يُفحص هنا.
        # الترحيل الحقيقي يمرّ دائمًا بانتقال حالة على صف موجود،
        # فيُفحص هناك. بلا هذا الحارس ينهار `invoice.lines` على
        # صف بلا مفتاح أساسي (retail.tests_search أنشئ فواتير
        # POSTED مباشرةً).
        return
    if _old_status(sender, instance.pk) == target_status:
        return  # حفظ عادي على مستند مرحّل/معتمد — لا بوابة.
    enforce_discount_cap(instance, doc_type)


@receiver(pre_save, sender="retail.SalesInvoice")
def gate_sales_invoice_posting(sender, instance, **kwargs):
    _gate(sender, instance, DOC.SALES_INVOICE, "POSTED", **kwargs)


@receiver(pre_save, sender="purchasing.PurchaseInvoice")
def gate_purchase_invoice_posting(sender, instance, **kwargs):
    _gate(sender, instance, DOC.PURCHASE_INVOICE, "POSTED", **kwargs)


@receiver(pre_save, sender="purchasing.PurchaseOrder")
def gate_purchase_order_approval(sender, instance, **kwargs):
    _gate(sender, instance, DOC.PURCHASE_ORDER, "APPROVED", **kwargs)
