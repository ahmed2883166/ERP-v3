"""إشارات بوابة الاعتماد: عند انتقال مستند إلى مرحلة تنفيذه يُفحص
طلب الاعتماد المالي عليه — طلب مفتوح أو مرفوض أو اعتماد لا يغطي
المبلغ يرفض الحفظ بـ ValueError (تصل للعميل 400 برسالة واضحة).

مراحل التنفيذ لكل نوع مستند:
- فاتورة بيع / فاتورة شراء: الانتقال إلى POSTED (مع بوابة حد الخصم).
- أمر شراء: الانتقال إلى APPROVED (مع بوابة حد الخصم).
- دفعة مورّد: الانتقال إلى POSTED (إعادة ترحيل بعد عكس؛ الإنشاء
  الأول مرحّل أصلًا فلا طلب اعتماد يمكن أن يسبقه).
- حركة خزينة: ربط قيدها (journal_entry) — لحظة ترحيلها.
- شراء أصول: انتقال مصدر الاقتناء من NONE إلى نقدي/فاتورة مورّد.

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


def _exists(model, pk):
    return pk is not None and model.objects.filter(pk=pk).exists()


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


@receiver(pre_save, sender="purchasing.SupplierPayment")
def gate_supplier_payment_posting(sender, instance, **kwargs):
    if instance.status != "POSTED" or instance.pk is None:
        return
    if _old_value(sender, instance.pk, "status") == "POSTED":
        return
    enforce_approval_gate(instance.company, DOC.SUPPLIER_PAYMENT, instance.pk, instance.amount, instance.number)


@receiver(pre_save, sender="treasury.TreasuryTransaction")
def gate_treasury_movement_posting(sender, instance, **kwargs):
    if instance.pk is None or instance.journal_entry_id is None:
        return
    if not _exists(sender, instance.pk):
        return  # إنشاء مباشر بقيد — لا طلب اعتماد يمكن أن يسبقه.
    if _old_value(sender, instance.pk, "journal_entry_id") is not None:
        return  # مرحّلة أصلًا — حفظ عادي.
    enforce_approval_gate(instance.company, DOC.TREASURY_MOVEMENT, instance.pk, instance.amount, f"#{instance.pk}")


@receiver(pre_save, sender="assets.Asset")
def gate_asset_purchase(sender, instance, **kwargs):
    if instance.pk is None or instance.acquisition_source in (None, "", "NONE"):
        return
    if _old_value(sender, instance.pk, "acquisition_source") not in (None, "", "NONE"):
        return  # مُقتنى أصلًا — حفظ عادي.
    enforce_approval_gate(instance.company, DOC.ASSET_PURCHASE, instance.pk, instance.original_cost, instance.code)
