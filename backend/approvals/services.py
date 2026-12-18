"""خدمات الاعتمادات المالية: سياسة الخصم + طلبات الاعتماد العامة.

- سياسة الخصم: حد نسبة وحد مبلغ لكل نوع مستند. بلا سياسة للشركة =
  بلا حد (لا حظر) — السياسة اختيارية تُفعَّل من صفحة الاعتمادات.
- بوابة الترحيل: `enforce_discount_cap` تُستدعى من إشارة pre_save في
  هذا التطبيق عند انتقال فاتورة بيع/شراء إلى POSTED أو أمر شراء إلى
  APPROVED؛ ترفع ValueError برسالة عربية واضحة (الحد المتجاوَز
  + أن الاعتماد مطلوب)، فتلتقطها واجهات الترحيل كـ 400.
- طلب الاعتماد: النمط مأخوذ من اعتماد فواتير المبيعات (retail): الحالة
  على الطلب، ولا يجوز لمنشئ الطلب أن يقرره، والرفض بسبب مكتوب.
- سجل التدقيق: إنشاء/إرسال/اعتماد/رفض/تعديل مسودة/حذف مسودة — كلها
  أحداث في سجل التدقيق. تعديل المسودة يسجل القيم القديمة والجديدة،
  والحذف يسجل من حذف وبيانات الطلب كاملة قبل الحذف، فلا يختفي أثر
  تغيير المبلغ أو السبب أو حذف الطلب بالكامل.
"""

import zlib
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django.db import connection, transaction
from django.utils import timezone
from django.utils.timezone import timedelta
from rest_framework.exceptions import PermissionDenied

from audit.services import audit_values, log_action, log_model_change

from .models import DiscountApprovalPolicy, FinancialApprovalRequest

CENT = Decimal("0.01")
DOC = FinancialApprovalRequest.DocType

# حقول الطلب التي تُقارَن في سجل التدقيق عند تعديل المسودة أو حذفها:
# ما يمكن تغييره فعلًا بعد الإنشاء (السبب والمبلغ المطلوب) مع رقم
# الطلب ومستنده وحالته — حتى يظل الأثر مفهومًا بعد حذف الطلب نفسه.
APPROVAL_REQUEST_AUDIT_FIELDS = (
    "doc_type",
    "document_id",
    "document_number",
    "requested_amount",
    "reason",
    "status",
)


def approval_request_snapshot(req: FinancialApprovalRequest) -> dict:
    """لقطة الطلب للمقارنة في سجل التدقيق (قديم ← جديد)."""
    return audit_values(req, APPROVAL_REQUEST_AUDIT_FIELDS)


# حدود سياسة الخصم — تغييرها يغيّر متى يلزم اعتماد مالي، فلازم أثر.
DISCOUNT_POLICY_AUDIT_FIELDS = (
    "sales_max_discount_pct",
    "sales_max_discount_amount",
    "purchase_max_discount_pct",
    "purchase_max_discount_amount",
    "order_max_discount_pct",
    "order_max_discount_amount",
    "payment_max_discount_pct",
    "payment_max_discount_amount",
    "is_active",
)


def discount_policy_snapshot(policy: DiscountApprovalPolicy) -> dict:
    """لقطة سياسة الخصم للمقارنة في سجل التدقيق (الحدود نصًا)."""
    return audit_values(policy, DISCOUNT_POLICY_AUDIT_FIELDS)


def log_discount_policy_change(policy: DiscountApprovalPolicy, *, user=None, before: dict | None = None):
    """تسجيل إنشاء/تعديل سياسة الخصم: الحدود القديمة والجديدة.

    تغيير حد الخصم يحدد متى يلزم اعتماد مالي، فتعديله بلا أثر يفتح
    بابًا لتمرير خصومات بلا اعتماد. `before` لقطة قبل الحفظ، وNone
    تعني إنشاء أول سياسة للشركة.
    """
    return log_model_change(
        instance=policy,
        fields=DISCOUNT_POLICY_AUDIT_FIELDS,
        action="create" if before is None else "update",
        resource_type="discount_approval_policy",
        user=user,
        company=policy.company,
        label=f"سياسة خصم — {policy.company.name}",
        before=before,
    )


def _to_cents(value: Decimal) -> Decimal:
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


# ------------------------------------------------------------- حساب الخصم
def sales_invoice_discount(invoice):
    """خصم فاتورة بيع: (نسبة %، مبلغ بالعملة الأساسية).

    الخصم = خصم البنود (discount_amount) + خصم المستند
    (discount_total). النسبة من إجمالي البنود قبل أي خصم؛ المبلغ
    بالعملة الأساسية (خصم البنود بعملة الفاتورة يُحوَّل بسعر صرفها).
    """
    lines = list(invoice.lines.all())
    line_discount_fc = sum((line.discount_amount or Decimal("0")) for line in lines)
    header_fc = invoice.discount_total_fc or Decimal("0")
    gross_fc = (invoice.subtotal_fc or Decimal("0")) + line_discount_fc
    pct = Decimal("0")
    if gross_fc > 0:
        pct = _to_cents((line_discount_fc + header_fc) / gross_fc * Decimal("100"))
    rate = invoice.exchange_rate or Decimal("1")
    # بنود الخصم بعملة الفاتورة: تحويلها للأساسي _ضرب_ في السعر، لا
    # قسمة عليه. القسمة كانت تُظهر خصم 100 دولار بسعر 50 كأنه 2 جنيه،
    # فيمر خصم كبير تحت حد الاعتماد المالي بلا اعتماد.
    amount_base = _to_cents((invoice.discount_total or Decimal("0")) + line_discount_fc * rate)
    return pct, amount_base


def _zero_discount(invoice):
    """فواتير الشراء وأوامر الشراء والمدفوعات بلا حقل خصم في النظام
    اليوم — الخصم صفر، فحد السياسة لا يحظرها أبدًا (السياسة تظل
    سارية إن أُضيف حقل خصم لاحقًا)."""
    return Decimal("0"), Decimal("0")


_DISCOUNT_CALCULATORS = {
    DOC.SALES_INVOICE: sales_invoice_discount,
    DOC.PURCHASE_INVOICE: _zero_discount,
    DOC.PURCHASE_ORDER: _zero_discount,
    DOC.SUPPLIER_PAYMENT: _zero_discount,
    DOC.TREASURY_MOVEMENT: _zero_discount,
    DOC.TREASURY_TRANSFER: _zero_discount,
    DOC.ASSET_PURCHASE: _zero_discount,
}


# ---------------------------------------------------------- حلّ المستندات
def resolve_document(company, doc_type: str, document_id: int):
    """المستند + لقطته + المبلغ المطلوب + خصمه — ValueError إن لم يوجد
    أو لم ينتمِ إلى الشركة."""
    from assets.models import Asset
    from purchasing.models import (
        PurchaseInvoice,
        PurchaseOrder,
        SupplierPayment,
    )
    from retail.models import SalesInvoice
    from treasury.models import TreasuryTransaction, TreasuryTransfer

    if doc_type == DOC.SALES_INVOICE:
        doc = (
            SalesInvoice.objects.filter(company=company, pk=document_id)
            .select_related("customer")
            .prefetch_related("lines")
            .first()
        )
        if doc is None:
            raise ValueError("فاتورة البيع غير موجودة.")
        pct, amount = sales_invoice_discount(doc)
        snapshot = {
            "number": doc.number,
            "customer": doc.customer.name if doc.customer else None,
            "invoice_date": str(doc.invoice_date),
            "status": doc.status,
            "subtotal": str(doc.subtotal),
            "discount_total": str(doc.discount_total),
            "discount_pct": str(pct),
            "tax_total": str(doc.tax_total),
            "total": str(doc.total),
            "payment_method": doc.payment_method,
        }
        return doc, snapshot, doc.total, pct, amount
    if doc_type == DOC.PURCHASE_INVOICE:
        doc = PurchaseInvoice.objects.filter(company=company, pk=document_id).select_related("supplier").first()
        if doc is None:
            raise ValueError("فاتورة الشراء غير موجودة.")
        snapshot = {
            "number": doc.display_number,
            "supplier": doc.supplier.name,
            "invoice_date": str(doc.invoice_date),
            "status": doc.status,
            "subtotal": str(doc.subtotal),
            "tax_total": str(doc.tax_total),
            "total": str(doc.total),
        }
        return doc, snapshot, doc.total, Decimal("0"), Decimal("0")
    if doc_type == DOC.PURCHASE_ORDER:
        doc = PurchaseOrder.objects.filter(company=company, pk=document_id).select_related("supplier").first()
        if doc is None:
            raise ValueError("أمر الشراء غير موجود.")
        snapshot = {
            "number": doc.display_number,
            "supplier": doc.supplier.name,
            "order_date": str(doc.order_date),
            "status": doc.status,
            "subtotal": str(doc.subtotal),
            "tax_total": str(doc.tax_total),
            "total": str(doc.total),
        }
        return doc, snapshot, doc.total, Decimal("0"), Decimal("0")
    if doc_type == DOC.SUPPLIER_PAYMENT:
        doc = SupplierPayment.objects.filter(company=company, pk=document_id).select_related("supplier").first()
        if doc is None:
            raise ValueError("دفعة المورّد غير موجودة.")
        snapshot = {
            "number": doc.display_number,
            "supplier": doc.supplier.name,
            "payment_date": str(doc.payment_date),
            "status": doc.status,
            "amount": str(doc.amount),
        }
        return doc, snapshot, doc.amount, Decimal("0"), Decimal("0")
    if doc_type == DOC.DISCOUNT_POLICY:
        policy = DiscountApprovalPolicy.objects.filter(company=company, pk=document_id).first()
        if policy is None:
            raise ValueError("سياسة الخصم غير موجودة.")
        snapshot = {"number": f"سياسة خصم #{policy.pk}", **discount_policy_snapshot(policy)}
        # لا مبلغ ولا خصم على المستند: الطلب يغطي تغيير الحدود نفسها.
        return policy, snapshot, Decimal("0"), Decimal("0"), Decimal("0")
    if doc_type == DOC.TREASURY_MOVEMENT:
        doc = (
            TreasuryTransaction.objects.filter(company=company, pk=document_id)
            .select_related("treasury_account")
            .first()
        )
        if doc is None:
            raise ValueError("حركة الخزينة غير موجودة.")
        snapshot = {
            "number": f"#{doc.pk}",
            "kind": doc.kind,
            "treasury_account": doc.treasury_account.name,
            "transaction_date": str(doc.transaction_date),
            "description": doc.description,
            "amount": str(doc.amount),
        }
        return doc, snapshot, doc.amount, Decimal("0"), Decimal("0")
    if doc_type == DOC.TREASURY_TRANSFER:
        doc = (
            TreasuryTransfer.objects.filter(company=company, pk=document_id)
            .select_related("from_account", "to_account")
            .first()
        )
        if doc is None:
            raise ValueError("تحويل الخزينة غير موجود.")
        snapshot = {
            "number": f"#{doc.pk}",
            "from_account": doc.from_account.name,
            "to_account": doc.to_account.name,
            "transfer_date": str(doc.transfer_date),
            "description": doc.description,
            "status": doc.status,
            "amount": str(doc.amount),
        }
        return doc, snapshot, doc.amount, Decimal("0"), Decimal("0")
    if doc_type == DOC.ASSET_PURCHASE:
        doc = Asset.objects.filter(company=company, pk=document_id).first()
        if doc is None:
            raise ValueError("الأصل غير موجود.")
        snapshot = {
            "number": doc.code,
            "name": doc.name_ar,
            "acquisition_date": str(doc.acquisition_date),
            "original_cost": str(doc.original_cost),
            "status": doc.status,
        }
        return doc, snapshot, doc.original_cost, Decimal("0"), Decimal("0")
    raise ValueError("نوع المستند غير معروف.")


def document_branch(doc, doc_type: str):
    """فرع المستند صاحب طلب الاعتماد — None إن كان المستند بلا فرع.

    حركة الخزينة تتبع فرع حساب خزينتها، والتحويل فرع الحساب المُحوَّل
    منه؛ وباقي المستندات فرعها المسجّل عليها. المستندات القديمة بلا
    فرع (None) تبقى مرئية في كل الفروع، كاتفاق نطاق الفروع في بقية
    الشاشات.
    """
    if doc_type == DOC.TREASURY_MOVEMENT:
        return getattr(getattr(doc, "treasury_account", None), "branch", None)
    if doc_type == DOC.TREASURY_TRANSFER:
        return getattr(getattr(doc, "from_account", None), "branch", None)
    return getattr(doc, "branch", None)


def _branch_sources():
    """(نوع المستند، النموذج، مسار الفرع من المستند) — استيراد مؤجل
    لنماذج المستندات (تجنّب دورات الاستيراد)."""
    from assets.models import Asset
    from purchasing.models import PurchaseInvoice, PurchaseOrder, SupplierPayment
    from retail.models import SalesInvoice
    from treasury.models import TreasuryTransaction, TreasuryTransfer

    return (
        (DOC.SALES_INVOICE, SalesInvoice, "branch"),
        (DOC.PURCHASE_INVOICE, PurchaseInvoice, "branch"),
        (DOC.PURCHASE_ORDER, PurchaseOrder, "branch"),
        (DOC.SUPPLIER_PAYMENT, SupplierPayment, "branch"),
        (DOC.TREASURY_MOVEMENT, TreasuryTransaction, "treasury_account__branch"),
        (DOC.TREASURY_TRANSFER, TreasuryTransfer, "from_account__branch"),
        (DOC.ASSET_PURCHASE, Asset, "branch"),
    )


def approval_branch_q(branch):
    """شرط نطاق الفرع لطلبات الاعتماد: مستند الطلب في الفرع أو بلا فرع.

    الطلب نفسه بلا حقل فرع (يخدم سبعة أنواع مستندات)، فالفرع يُقرأ من
    المستند عبر استعلامات فرعية لكل نوع — بلا حلقة لكل صف.
    """
    from django.db.models import Q

    condition = Q(pk__in=[])
    for doc_type, model, path in _branch_sources():
        ids = model.objects.filter(**{path: branch}).values("pk") | model.objects.filter(
            **{f"{path}__isnull": True}
        ).values("pk")
        condition |= Q(doc_type=doc_type, document_id__in=ids)
    return condition


# ------------------------------------------------------------ سياسة الخصم
def check_discount_policy(company, doc_type: str, discount_pct: Decimal, discount_amount: Decimal):
    """هل الخصم يتجاوز حد السياسة؟ يعيد (محظور؟، رسالة السبب أو None).

    بلا سياسة (أو غير مفعّلة) = بلا حد. تجاوز أيٍّ من الحدين (نسبة أو
    مبلغ) يحظر — الرسالة تذكر الحد المتجاوَز بالأرقام.
    """
    policy = DiscountApprovalPolicy.objects.filter(company=company, is_active=True).first()
    if policy is None:
        return False, None
    max_pct, max_amount = policy.caps_for(doc_type)
    pct = Decimal(discount_pct or 0)
    amount = Decimal(discount_amount or 0)
    if max_pct is not None and pct > max_pct:
        return True, (f"نسبة الخصم {pct}% تتجاوز الحد المسموح {max_pct}% — يلزم اعتماد مالي معتمد قبل الترحيل.")
    if max_amount is not None and amount > max_amount:
        return True, (f"مبلغ الخصم {amount} يتجاوز الحد المسموح {max_amount} — يلزم اعتماد مالي معتمد قبل الترحيل.")
    return False, None


def discount_approval_exists(
    company, doc_type: str, document_id: int, discount_pct: Decimal, discount_amount: Decimal
) -> bool:
    """هل يوجد طلب اعتماد معتمد يغطي هذا الخصم؟ الاعتماد يغطي خصمًا
    حتى قيمه وقت الطلب؛ زيادة الخصم بعد الاعتماد تحتاج طلبًا جديدًا."""
    pct = Decimal(discount_pct or 0)
    amount = Decimal(discount_amount or 0)
    for req in FinancialApprovalRequest.objects.filter(
        company=company, doc_type=doc_type, document_id=document_id, status=FinancialApprovalRequest.Status.APPROVED
    ):
        approved_pct = req.discount_pct or Decimal("0")
        approved_amount = req.discount_amount or Decimal("0")
        if pct <= approved_pct and amount <= approved_amount:
            return True
    return False


def _approval_lock_key(company_id: int, doc_type: str, document_id: int) -> int:
    """مفتاح القفل الاستشاري لمستند واحد: الشركة في البتات العليا وبصمة
    (نوع المستند، رقمه) في السفلى — عدد صحيح 64-بت يقبله pg_advisory_xact_lock.

    crc32 قد يتجاوز حد int4، فالصيغة ذات المعاملين كانت ترفع «integer out
    of range»؛ المفتاح الواحد bigint يتجنب ذلك.
    """
    digest = zlib.crc32(f"{doc_type}:{document_id}".encode("utf-8")) & 0xFFFFFFFF
    return (int(company_id) << 32) | digest


def lock_document_approvals(company, doc_type: str, document_id: int) -> None:
    """قفل استشاري على (الشركة، نوع المستند، رقمه) داخل المعاملة الحالية.

    بوابة التنفيذ تقرأ طلبات الاعتماد وإنشاء الطلب يقرأ المستند: بلا قفل
    مشترك يمرّ الاثنان معًا — مستند يُرحَّل بينما طلب اعتماد عليه يُنشأ في
    اللحظة نفسها — فتُخالف قاعدة «طلب مفتوح يحظر التنفيذ». القفل يُحرَّر
    بنهاية المعاملة (pg_advisory_xact_lock)، والمفتاح واحد في المسارين.
    """
    if connection.vendor != "postgresql":
        return
    key = _approval_lock_key(company.pk, doc_type, document_id)
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [key])


def enforce_approval_gate(company, doc_type: str, document_id: int, amount, label: str = "") -> None:
    """بوابة التنفيذ العامة: إن وُجد طلب اعتماد مالي على المستند فلا
    يُنفَّذ (ترحيل/اعتماد/صرف/اقتناء) قبل اعتماده.

    - بلا أي طلب = لا بوابة (الاعتماد يُطلب عند الحاجة، وسياسة
      الخصم وحدها تفرضه عند تجاوز الحد).
    - طلب مفتوح (مسودة/بانتظار الاعتماد) يحظر التنفيذ ولو وُجد
      اعتماد سابق — الطلب الجديد يعني إعادة اعتماد.
    - اعتماد معتمد يغطي مبلغ المستند الحالي يسمح؛ اعتماد بمبلغ
      أقل من مبلغ المستند (زاد بعد الاعتماد) أو طلب مرفوض بلا
      اعتماد يغطي يحظر.
    """
    # القفل قبل القراءة: إنشاء طلب اعتماد متزامن على المستند نفسه ينتظر
    # حتى تنتهي هذه المعاملة (أو العكس)، فلا يمرّ ترحيل وطلب مفتوح معًا.
    lock_document_approvals(company, doc_type, document_id)
    requests = list(
        FinancialApprovalRequest.objects.filter(company=company, doc_type=doc_type, document_id=document_id)
    )
    if not requests:
        return
    name = label or str(document_id)
    if any(
        req.status in (FinancialApprovalRequest.Status.DRAFT, FinancialApprovalRequest.Status.PENDING)
        for req in requests
    ):
        raise ValueError(f"تنفيذ {name} مرفوض: يوجد طلب اعتماد مالي لم يُعتمد بعد — اعتمده المدير أولًا.")
    # التحقق من مبلغ المستند الحالي في قاعدة البيانات، لا من لقطة
    # وقت الطلب: زيادة المستند بعد الاعتماد تحتاج اعتمادًا جديدًا.
    # المبلغ الممرر قد يكون الفعلي الأكبر (فاتورة أصل) فيؤخذ الأكبر.
    _, _, current_total, _, _ = resolve_document(company, doc_type, document_id)
    doc_amount = max(Decimal(amount or 0), Decimal(current_total or 0))
    if any(
        req.status == FinancialApprovalRequest.Status.APPROVED and (req.requested_amount or Decimal("0")) >= doc_amount
        for req in requests
    ):
        return
    raise ValueError(
        f"تنفيذ {name} مرفوض: لا يوجد اعتماد مالي معتمد يغطي مبلغ المستند {doc_amount} — "
        "أنشئ طلب اعتماد مالي على هذا المستند واعتمده المدير أولًا."
    )


def assert_approval_gate(doc, doc_type: str, amount=None) -> None:
    """بوابة الاعتماد داخل دالة الترحيل نفسها — لا تعتمد على إشارة
    pre_save وحدها (تخطّي الإنشاء بالحالة النهائية وqueryset.update).
    تشمل حد الخصم وبوابة طلب الاعتماد بمبلغ المستند الحالي."""
    if doc is None or doc.pk is None:
        return
    enforce_discount_cap(doc, doc_type)
    if amount is None:
        amount = getattr(doc, "total", None)
    if amount is None:
        amount = getattr(doc, "amount", None)
    if amount is None:
        amount = getattr(doc, "original_cost", None)
    label = (
        getattr(doc, "display_number", None)
        or getattr(doc, "number", None)
        or getattr(doc, "code", None)
        or str(doc.pk)
    )
    enforce_approval_gate(doc.company, doc_type, doc.pk, amount, label)


def enforce_discount_cap(invoice, doc_type: str) -> None:
    """بوابة الترحيل: ترفع ValueError برسالة واضحة إن تجاوز خصم
    المستند حد السياسة بلا اعتماد معتمد يغطيه — واجهات الترحيل تلتقطها
    كـ 400. تُستدعى من إشارة pre_save عند الانتقال إلى POSTED /
    APPROVED."""
    calc = _DISCOUNT_CALCULATORS.get(doc_type)
    if calc is None:
        return
    pct, amount = calc(invoice)
    blocked, reason = check_discount_policy(invoice.company, doc_type, pct, amount)
    if not blocked:
        return
    if discount_approval_exists(invoice.company, doc_type, invoice.pk, pct, amount):
        return
    label = getattr(invoice, "display_number", None) or getattr(invoice, "number", None) or str(invoice.pk)
    raise ValueError(f"ترحيل {label} مرفوض: {reason} أنشئ طلب اعتماد مالي على هذا المستند واعتمده المدير أولًا.")


# ------------------------------------------------------- دورة طلب الاعتماد
MAX_REQUESTED_AMOUNT_DIGITS = 15

# مدة صلاحية الاعتماد الذي يفتح صلاحية (رفع حد خصم/تجاوز حد/استثناء سعر):
# بعده الطلب «منتهي» ويحتاج المستند طلبًا جديدًا. اعتماد ترحيل المستند
# نفسه (sign-off) لا ينتهي: مربوط بمستنده لا بزمن.
APPROVAL_VALIDITY_DAYS = 30


def parse_requested_amount(raw, *, total=None) -> Decimal:
    """المبلغ المطلوب من الطلب: Decimal صالح ومقرَّب للقرش.

    ``Decimal("1e999999")`` منتهٍ (is_finite) لكن ``quantize`` عليه يرفع
    InvalidOperation — أي 500 بدل 400. الحد الأعلى العملي يرفضه قبل التقريب.
    """
    try:
        requested = Decimal(str(raw))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError("المبلغ المطلوب غير صحيح.") from None
    if not requested.is_finite() or requested < 0:
        raise ValueError("المبلغ المطلوب لا يمكن أن يكون سالبًا.")
    if requested.adjusted() > MAX_REQUESTED_AMOUNT_DIGITS:
        raise ValueError("المبلغ المطلوب غير صحيح.")
    if total is not None and _to_cents(requested) > _to_cents(total):
        raise ValueError(
            f"المبلغ المطلوب {_to_cents(requested)} يتجاوز قيمة المستند الفعلية {_to_cents(total)} — "
            "لا يمكن طلب اعتماد بمبلغ أكبر من قيمة المستند وقت الطلب."
        )
    return _to_cents(requested)


def _require_approver(user, company):
    """التحقق أن المستخدم يملك approvals:approve (المدير/المحاسب)."""
    if user is None or not getattr(user, "pk", None):
        raise ValueError("الاعتماد يحتاج مستخدمًا مسجلًا.")
    from permissions.services import user_has_permission

    if not user_has_permission(user, company, "approvals", "approve"):
        # رفض صلاحية لا خطأ إدخال: 403 لا 400.
        raise PermissionDenied("اعتماد الطلبات المالية متاح للمدير والمحاسب فقط.")


@transaction.atomic
def create_approval_request(
    company, *, doc_type, document_id, user=None, reason="", requested_amount=None, branch=None
):
    """إنشاء طلب اعتماد مسودة على مستند — اللقطة والمبلغ والخصم من
    المستند نفسه وقت الطلب.

    branch: الفرع النشط للطلب (None = كل الفروع) — مستند فرع آخر مرفوض.
    """
    reason = str(reason or "").strip()
    if not reason:
        raise ValueError("سبب طلب الاعتماد مطلوب.")
    doc, snapshot, total, pct, amount = resolve_document(company, doc_type, document_id)
    # الاعتماد يسبق الترحيل: طلب اعتماد على مستند مُرحَّل كان يُنشأ ويُعلَّم
    # المستند «مسودة» بلقطة حالته POSTED — أي إعادة مستند مُرحَّل إلى
    # دورة الاعتماد بعد أن أثّر في الدفاتر.
    doc_status = str(getattr(doc, "status", "") or "").upper()
    if doc_status in {"POSTED", "REVERSED", "CANCELLED", "PAID"}:
        raise ValueError("لا يُطلب اعتماد على مستند مُرحَّل أو ملغى أو معكوس — الاعتماد يسبق الترحيل.")
    if branch is not None:
        doc_branch = document_branch(doc, doc_type)
        if doc_branch is not None and doc_branch.pk != branch.pk:
            raise ValueError("المستند تابع لفرع آخر خارج نطاقك — لا يمكن طلب اعتماد عليه.")
    if requested_amount is not None:
        parse_requested_amount(requested_amount, total=total)
    # القفل قبل فحص الطلب المفتوح: طلبان متزامنان على المستند نفسه لا
    # يمرّان معًا فيُنشأ طلبان مفتوحان.
    lock_document_approvals(company, doc_type, document_id)
    if FinancialApprovalRequest.objects.filter(
        company=company,
        doc_type=doc_type,
        document_id=document_id,
        status__in=[FinancialApprovalRequest.Status.DRAFT, FinancialApprovalRequest.Status.PENDING],
    ).exists():
        raise ValueError("يوجد طلب اعتماد مفتوح بالفعل على هذا المستند.")
    req = FinancialApprovalRequest.objects.create(
        company=company,
        doc_type=doc_type,
        document_id=document_id,
        document_number=snapshot.get("number") or str(document_id),
        requested_amount=(_to_cents(requested_amount) if requested_amount is not None else total),
        discount_pct=pct,
        discount_amount=amount,
        reason=reason[:2000],
        snapshot=snapshot,
        requested_by=user,
    )
    log_action(
        user=user,
        company=company,
        action="create",
        resource_type="financial_approval_request",
        object_id=req.pk,
        label=req.document_number,
        details={"doc_type": doc_type, "amount": str(req.requested_amount)},
    )
    return req


def log_approval_request_update(req: FinancialApprovalRequest, *, user=None, before: dict):
    """تسجيل تعديل مسودة طلب اعتماد: القيم القديمة والجديدة.

    `before` لقطة الطلب قبل الحفظ (approval_request_snapshot). لا حدث
    بلا تغيير فعلي — حفظ بلا فرق ليس تعديلًا. وكتابة السجل تشارك
    معاملة الطلب (ATOMIC_REQUESTS)، ففشلها يتراجع مع التعديل بدل أن
    يمر تعديل صامت بلا أثر.
    """
    return log_model_change(
        instance=req,
        fields=APPROVAL_REQUEST_AUDIT_FIELDS,
        action="update",
        resource_type="financial_approval_request",
        user=user,
        company=req.company,
        label=req.document_number,
        before=before,
        details={"doc_type": req.doc_type},
    )


@transaction.atomic
def delete_approval_request_draft(req: FinancialApprovalRequest, *, user=None):
    """حذف مسودة طلب اعتماد مع تسجيل من حذفها وبياناتها قبل الحذف.

    الحذف لا يمحو الدليل: الحدث يحمل الفاعل (user) ورقم الطلب (label)
    وبياناته الأساسية ولقطة المستند وقت الطلب، بينما object_id يظل
    معرّف الطلب المحذوف كما هو (عدد صحيح بلا FK).
    """
    # الحالة تُقرأ من الصف المقفل لا من نسخة قديمة في الذاكرة: مسودة
    # اعتُمدت للتوّ (أو أُرسلت) لا يجوز حذفها بقراءة قديمة.
    req = _lock_approval_request(req)
    if req.status != FinancialApprovalRequest.Status.DRAFT:
        raise ValueError("لا يمكن حذف طلب ليس في حالة مسودة.")
    _assert_draft_owner(req, user)
    log_model_change(
        instance=req,
        fields=APPROVAL_REQUEST_AUDIT_FIELDS,
        action="delete",
        resource_type="financial_approval_request",
        user=user,
        company=req.company,
        label=req.document_number,
        details={
            "doc_type": req.doc_type,
            "document_id": req.document_id,
            "document_number": req.document_number,
            "requested_amount": str(req.requested_amount),
            "reason": req.reason,
            "requested_by": req.requested_by_id,
            "document_snapshot": req.snapshot,
        },
    )
    req.delete()


@transaction.atomic
def _assert_draft_owner(req: FinancialApprovalRequest, user):
    """المسودة ملك منشئها: غيره لا يعدّلها ولا يرسلها ولا يحذفها.

    بلا هذا الحارس أي حامل صلاحية يعدّل مسودة غيره ثم يرسلها، ومعتمِد
    يعدّل مسودة غيره ثم يعتمدها — فيمرّ منع الاعتماد الذاتي بالاسم:
    الطلب يحمل اسم منشئه والمعتمِد آخر، لكن القيم كلها من يد المعتمِد.
    """
    owner_id = req.requested_by_id
    actor_id = getattr(user, "pk", None)
    if owner_id is None or actor_id is None or owner_id == actor_id:
        return
    raise PermissionDenied("مسودة طلب الاعتماد ملك منشئها — لا يعدّلها ولا يرسلها ولا يحذفها غيره.")


def submit_approval_request(req: FinancialApprovalRequest, *, user=None):
    """إرسال طلب مسودة للاعتماد."""
    original = req
    # إعادة القراءة بقفل: اعتماد/رفض متزامن يسبق الإرسال لا يُرجَع
    # APPROVED إلى PENDING بنسخة قديمة.
    req = _lock_approval_request(req)
    if req.status != FinancialApprovalRequest.Status.DRAFT:
        raise ValueError("لا يمكن إرسال طلب ليس في حالة مسودة للاعتماد.")
    _assert_draft_owner(req, user)
    req.status = FinancialApprovalRequest.Status.PENDING
    req.save(update_fields=["status"])
    log_action(
        user=user,
        company=req.company,
        action="submit",
        resource_type="financial_approval_request",
        object_id=req.pk,
        label=req.document_number,
        details={"doc_type": req.doc_type},
    )
    _sync_request(original, req)
    return req


def request_discount_policy_change(company, proposed: dict, *, user=None, reason=""):
    """طلب اعتماد لرفع حد خصم — يمر على بوابة فصل المهام.

    رفع الحد ثم الانتفاع به بيد واحدة كان يمرّ بلا اعتماد (مسجل فقط):
    يرفع الحد إلى 100%، يخصم ويرحّل، ثم يعيده. الرفع صار طلب اعتماد
    يعتمده مستخدم آخر، والقيم المقترحة محفوظة في لقطة الطلب.
    """
    policy = DiscountApprovalPolicy.objects.filter(company=company).first()
    if policy is None:
        raise ValueError("لا توجد سياسة خصم لهذه الشركة — أنشئها أولًا.")
    reason = str(reason or "").strip() or "رفع حد الخصم يحتاج اعتماد مستخدم آخر."
    req = create_approval_request(
        company,
        doc_type=FinancialApprovalRequest.DocType.DISCOUNT_POLICY,
        document_id=policy.pk,
        user=user,
        reason=reason,
    )
    req.snapshot = {
        **(req.snapshot or {}),
        "before": discount_policy_snapshot(policy),
        "proposed": {key: str(value) if value is not None else None for key, value in proposed.items()},
    }
    req.status = FinancialApprovalRequest.Status.PENDING
    req.save(update_fields=["snapshot", "status"])
    return req


def _policy_field_value(field, value):
    """قيمة حقل سياسة الخصم من لقطة نصية: Decimal للحدود، bool للتفعيل."""
    if field == "is_active":
        return value in (True, "True", "true", 1, "1")
    return None if value in (None, "") else Decimal(str(value))


def _apply_discount_policy_change(req: FinancialApprovalRequest, proposed: dict) -> None:
    """تطبيق حدود الخصم المعتمدة على السياسة (داخل معاملة الاعتماد).

    proposed يُقرأ قبل إعادة كتابة لقطة الطلب بلقطة المستند الحالية.
    """
    if not proposed:
        return
    policy = DiscountApprovalPolicy.objects.select_for_update().filter(company=req.company, pk=req.document_id).first()
    if policy is None:
        return
    before = discount_policy_snapshot(policy)
    for field, value in proposed.items():
        if field not in DISCOUNT_POLICY_AUDIT_FIELDS:
            continue
        setattr(policy, field, _policy_field_value(field, value))
    policy.save()
    log_discount_policy_change(policy, user=req.approved_by, before=before)


def approval_is_expired(req: FinancialApprovalRequest, *, now=None) -> bool:
    """هل انتهت صلاحية اعتماد يفتح صلاحية (٣٠ يومًا من تاريخ الاعتماد)؟

    اعتماد ترحيل مستند نفسه (sign-off) لا ينتهي بمضي الوقت — مربوط
    بمستنده. المدة تنطبق على الاعتمادات التي تفتح صلاحية على الشركة.
    """
    if req.doc_type != FinancialApprovalRequest.DocType.DISCOUNT_POLICY:
        return False
    if req.status != FinancialApprovalRequest.Status.APPROVED or req.approved_at is None:
        return False
    now = now or timezone.now()
    return req.approved_at < (now - timedelta(days=APPROVAL_VALIDITY_DAYS))


def expire_stale_approvals(company=None) -> int:
    """تعليم الاعتمادات المنتهية EXPIRED وإرجاع السياسة لحدودها السابقة.

    يُستدعى عند قراءة/تعديل سياسة الخصم وعند عرض الطلبات — بلا مهمة
    مجدولة. يعيد عدد الطلبات التي انتهت.
    """
    cutoff = timezone.now() - timedelta(days=APPROVAL_VALIDITY_DAYS)
    qs = FinancialApprovalRequest.objects.filter(
        doc_type=FinancialApprovalRequest.DocType.DISCOUNT_POLICY,
        status=FinancialApprovalRequest.Status.APPROVED,
        approved_at__lt=cutoff,
    )
    if company is not None:
        qs = qs.filter(company=company)
    expired = 0
    for candidate in list(qs):
        with transaction.atomic():
            req = _lock_approval_request(candidate)
            if req.status != FinancialApprovalRequest.Status.APPROVED or not approval_is_expired(req):
                continue
            before = (req.snapshot or {}).get("before") or {}
            policy = (
                DiscountApprovalPolicy.objects.select_for_update()
                .filter(company=req.company, pk=req.document_id)
                .first()
            )
            if policy is not None and before:
                current = discount_policy_snapshot(policy)
                for field, value in before.items():
                    if field in DISCOUNT_POLICY_AUDIT_FIELDS:
                        setattr(policy, field, _policy_field_value(field, value))
                policy.save()
                log_discount_policy_change(policy, user=None, before=current)
            req.status = FinancialApprovalRequest.Status.EXPIRED
            req.save(update_fields=["status"])
            log_action(
                user=None,
                company=req.company,
                action="expire",
                resource_type="financial_approval_request",
                object_id=req.pk,
                label=req.document_number,
                details={"validity_days": APPROVAL_VALIDITY_DAYS},
            )
            expired += 1
    return expired


def _lock_approval_request(req: FinancialApprovalRequest) -> FinancialApprovalRequest:
    """إعادة جلب الطلب وقفله قبل قراءة حالته واتخاذ القرار.

    يجب استدعاؤها داخل ``transaction.atomic``: القفل يبقى حتى نهاية
    المعاملة، فلا يستطيع اعتماد ورفض متزامنان قراءة PENDING معًا؛
    الثاني ينتظر ثم يرى الحالة النهائية فيُرفض، ويبقى قرار واحد
    وسجل تدقيق واحد متسق معه.
    """
    try:
        return FinancialApprovalRequest.objects.select_for_update().get(pk=req.pk)
    except FinancialApprovalRequest.DoesNotExist:
        raise ValueError("طلب الاعتماد غير موجود.") from None


def _sync_request(original: FinancialApprovalRequest, locked: FinancialApprovalRequest) -> None:
    """نسخ قيم الصف المقفل إلى النسخة التي مرّرها المستدعي."""
    for field in FinancialApprovalRequest._meta.concrete_fields:
        setattr(original, field.attname, getattr(locked, field.attname))


@transaction.atomic
def approve_approval_request(req: FinancialApprovalRequest, *, user=None):
    """اعتماد طلب بانتظار الاعتماد — المعتمِد فقط، وليس منشئ الطلب.

    المبلغ والخصم يُعاد حلّهما من المستند لحظة الاعتماد لا من لقطة الطلب:
    الطلب يحمل أرقام المستند وقت إنشائه، وقد يتغيّر المستند بين الطلب
    والاعتماد (خصم زاد، أو بند أُضيف). تمرير أرقام الطلب القديمة كان
    يعتمد مبلغًا ليس مبلغ المستند — فيبقى السجل وتغطية الخصم على رقم
    غلط. زيادة المبلغ أو الخصم بعد الطلب ترفض الاعتماد وتطلب طلبًا جديدًا،
    وانخفاضهما يُصحّح أرقام الطلب على المستند الحالي.
    """
    original = req
    req = _lock_approval_request(req)
    # لقطة الطلب تُعاد كتابتها بلقطة المستند أدناه، فتُقرأ القيم المقترحة
    # (لطلب رفع حد الخصم) قبل ذلك.
    policy_change = (req.snapshot or {}).get("proposed") or {}
    policy_change_before = (req.snapshot or {}).get("before") or {}
    if req.status != FinancialApprovalRequest.Status.PENDING:
        raise ValueError("لا يمكن اعتماد طلب ليس بانتظار الاعتماد.")
    _require_approver(user, req.company)
    # القاعدة واحدة مع بقية المستندات: منع الاعتماد الذاتي يقرأ إعداد
    # الشركة (prevent_self_approval) لا حارسًا محليًا يتجاهله — الشركة
    # التي تغلقه (محاسب واحد) كان طلبها محظورًا للأبد بلا سبب.
    from core.services import assert_not_self_approval

    assert_not_self_approval(req.company_id, req.requested_by_id, user, "لا يجوز أن يعتمد منشئ الطلب طلبه.")
    # قفل المستند نفسه قبل قراءته: تعديل متزامن بين الحل والاعتماد يمرّ
    # بأرقام لم تُعتمد.
    lock_document_approvals(req.company, req.doc_type, req.document_id)
    _document, snapshot, total, pct, amount = resolve_document(req.company, req.doc_type, req.document_id)
    # مستند بلا فرع (حركة خزينة على حساب مشترك قديم): اعتماده يحتاج
    # صلاحية كل الفروع — وإلا اعتمده معتمِد أي فرع وهو خارج نطاقه.
    if document_branch(_document, req.doc_type) is None:
        from core.permissions import can_view_all_branches

        if not can_view_all_branches(user, req.company):
            raise PermissionDenied("المستند بلا فرع — اعتماده يحتاج صلاحية كل الفروع (core:branch_all).")
    current_total = _to_cents(total)
    requested = _to_cents(req.requested_amount or Decimal("0"))
    if current_total > requested:
        raise ValueError(
            f"قيمة المستند الآن {current_total} وأكبر من المبلغ المطلوب {requested} — "
            "تغيّر بعد الطلب؛ أنشئ طلب اعتماد جديدًا بالقيمة الحالية."
        )
    approved_pct = Decimal(req.discount_pct or 0)
    approved_amount = Decimal(req.discount_amount or 0)
    if pct > approved_pct or amount > approved_amount:
        raise ValueError(
            f"خصم المستند الآن {pct}% / {amount} أكبر من الخصم المطلوب "
            f"{approved_pct}% / {approved_amount} — زاد بعد الطلب؛ أنشئ طلب اعتماد جديدًا."
        )
    req.requested_amount = current_total
    req.discount_pct = pct
    req.discount_amount = amount
    req.snapshot = snapshot
    if req.doc_type == FinancialApprovalRequest.DocType.DISCOUNT_POLICY and policy_change:
        # لقطة المستند لا تمحو حدود السياسة قبل/بعد: بها يُرجَع الحد
        # عند انتهاء صلاحية الاعتماد.
        req.snapshot = {**snapshot, "before": policy_change_before, "proposed": policy_change}
        _apply_discount_policy_change(req, policy_change)
    req.status = FinancialApprovalRequest.Status.APPROVED
    req.approved_by = user
    req.approved_at = timezone.now()
    req.save(
        update_fields=[
            "status",
            "approved_by",
            "approved_at",
            "requested_amount",
            "discount_pct",
            "discount_amount",
            "snapshot",
        ]
    )
    log_action(
        user=user,
        company=req.company,
        action="approve",
        resource_type="financial_approval_request",
        object_id=req.pk,
        label=req.document_number,
        details={"doc_type": req.doc_type, "amount": str(req.requested_amount)},
    )
    _sync_request(original, req)
    return req


@transaction.atomic
def cancel_approval_request(req: FinancialApprovalRequest, *, user=None, reason=""):
    """إلغاء طلب معلّق — منشئه أو معتمِد يملك approvals:approve، بسبب مسجّل.

    طلب PENDING لا يُلغى ولا ينتهي كان يحبس مستنده للأبد إن غاب المدير
    (لا اعتماد ولا رفض ولا تعديل). الإلغاء لا يمحو الأثر: الحالة
    CANCELLED والسبب في سجل التدقيق، وإعادة الطلب ممكنة برقم جديد.
    """
    original = req
    req = _lock_approval_request(req)
    if req.status != FinancialApprovalRequest.Status.PENDING:
        raise ValueError("لا يمكن إلغاء طلب ليس بانتظار الاعتماد.")
    actor_id = getattr(user, "pk", None)
    is_creator = req.requested_by_id is not None and req.requested_by_id == actor_id
    if not is_creator:
        _require_approver(user, req.company)
    reason = str(reason or "").strip()
    if not reason:
        raise ValueError("سبب الإلغاء مطلوب.")
    req.status = FinancialApprovalRequest.Status.CANCELLED
    req.rejection_reason = reason[:500]
    req.save(update_fields=["status", "rejection_reason"])
    log_action(
        user=user,
        company=req.company,
        action="cancel",
        resource_type="financial_approval_request",
        object_id=req.pk,
        label=req.document_number,
        details={"reason": req.rejection_reason, "by_creator": is_creator},
    )
    _sync_request(original, req)
    return req


def reject_approval_request(req: FinancialApprovalRequest, *, user=None, reason=""):
    """رفض طلب بانتظار الاعتماد — سبب الرفض إلزامي ويظهر للطالب."""
    original = req
    req = _lock_approval_request(req)
    if req.status != FinancialApprovalRequest.Status.PENDING:
        raise ValueError("لا يمكن رفض طلب ليس بانتظار الاعتماد.")
    _require_approver(user, req.company)
    if req.requested_by_id is not None and req.requested_by_id == user.pk:
        raise ValueError("لا يجوز أن يرفض منشئ الطلب طلبه.")
    reason = str(reason or "").strip()
    if not reason:
        raise ValueError("سبب الرفض مطلوب.")
    req.status = FinancialApprovalRequest.Status.REJECTED
    req.rejection_reason = reason[:500]
    req.approved_by = user
    req.approved_at = timezone.now()
    req.save(update_fields=["status", "rejection_reason", "approved_by", "approved_at"])
    log_action(
        user=user,
        company=req.company,
        action="reject",
        resource_type="financial_approval_request",
        object_id=req.pk,
        label=req.document_number,
        details={"reason": req.rejection_reason},
    )
    _sync_request(original, req)
    return req
