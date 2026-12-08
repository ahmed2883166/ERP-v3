"""إشارات بوابة الاعتماد: عند انتقال مستند إلى مرحلة تنفيذه يُفحص
طلب الاعتماد المالي عليه — طلب مفتوح أو مرفوض أو اعتماد لا يغطي
المبلغ يرفض الحفظ بـ ValueError (تصل للعميل 400 برسالة واضحة).

مراحل التنفيذ لكل نوع مستند:
- فاتورة بيع / فاتورة شراء: الانتقال إلى POSTED (مع بوابة حد الخصم).
- أمر شراء: الانتقال إلى APPROVED (مع بوابة حد الخصم).
- دفعة المورّد وحركة الخزينة وشراء الأصول: بوابتها داخل دوال
  الترحيل نفسها (assert_approval_gate في post_supplier_payment
  وpost_treasury_movement/acquire_asset_*) — لا إشارة لها هنا،
  فالإشارة تُتخطى بالإنشاء بالحالة النهائية وqueryset.update.

بلا طلب اعتماد على المستند لا بوابة — الاعتماد يُطلب عند الحاجة،
وسياسة الخصم وحدها تفرضه عند تجاوز الحد.
"""

from django.db.models.signals import pre_save
from django.dispatch import receiver

from .models import FinancialApprovalRequest
from .services import enforce_approval_gate, enforce_discount_cap

DOC = FinancialApprovalRequest.DocType


def _old_value(model, pk, field):
    """قيمة حقل في الصف الحالي بقاعدة البيانات (None إن كان جديدًا)."""
    if pk is None:
        return None
    return model.objects.filter(pk=pk).values_list(field, flat=True).first()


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
    if _old_value(sender, instance.pk, "status") == target_status:
        return  # حفظ عادي على مستند مرحّل/معتمد — لا بوابة.
    enforce_discount_cap(instance, doc_type)
    enforce_approval_gate(
        instance.company,
        doc_type,
        instance.pk,
        getattr(instance, "total", None),
        getattr(instance, "number", str(instance.pk)),
    )


@receiver(pre_save, sender="retail.SalesInvoice")
def gate_sales_invoice_posting(sender, instance, **kwargs):
    _gate(sender, instance, DOC.SALES_INVOICE, "POSTED", **kwargs)


@receiver(pre_save, sender="purchasing.PurchaseInvoice")
def gate_purchase_invoice_posting(sender, instance, **kwargs):
    _gate(sender, instance, DOC.PURCHASE_INVOICE, "POSTED", **kwargs)


@receiver(pre_save, sender="purchasing.PurchaseOrder")
def gate_purchase_order_approval(sender, instance, **kwargs):
    _gate(sender, instance, DOC.PURCHASE_ORDER, "APPROVED", **kwargs)
