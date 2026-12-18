"""دليل كمية استلام فاتورة الشراء — قراءة فقط في هذه المرحلة.

يحسم سؤالًا واحدًا قبل أي ترحيل لتكلفة إضافية: أي كمية من بند الفاتورة
ما زالت في المخزون، وأي كمية خرجت بيعًا فعليًا، وأي كمية لا يمكن إثبات
مصيرها. لا يكتب شيئًا ولا يغيّر تقييم AVG؛ غياب الدليل سبب رفض صريح،
لا تقدير.
"""

from decimal import Decimal

from django.db.models import Sum

from retail.models import StockMovement

from .services import _receipt_source_and_warehouse

# حركة تُثبت خروج الكمية بيعًا فعليًا: المصدر معلوم والكمية خرجت من
# مخزن الاستلام نفسه بعد الاستلام.
_PROVEN_OUTFLOW = {StockMovement.Kind.SALE}

# حركة تُفقد إثبات الشريحة: نقل، مرتجع، تسوية، افتتاحي، صرف داخلي.
# بعد أول واحدة منها لا تُنسب أي كمية لمصدر بعينه.
_UNPROVEN = {
    StockMovement.Kind.TRANSFER_IN,
    StockMovement.Kind.TRANSFER_OUT,
    StockMovement.Kind.PURCHASE_RETURN,
    StockMovement.Kind.SALES_RETURN,
    StockMovement.Kind.ADJUSTMENT_GAIN,
    StockMovement.Kind.ADJUSTMENT_LOSS,
    StockMovement.Kind.DELIVERY,
    StockMovement.Kind.PROJECT_ISSUE,
    StockMovement.Kind.SERVICE_ISSUE,
    StockMovement.Kind.OPENING,
    StockMovement.Kind.OPENING_REVERSAL,
}


class TraceRefusal(ValueError):
    """كمية لا يمكن إثبات مصيرها — الرسالة تسمّي السبب والخطوة التالية."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _movements(company, branch, product, warehouse_id, source_type, source_id):
    qs = StockMovement.objects.filter(
        company=company,
        branch=branch,
        product=product,
        kind__in=[StockMovement.Kind.PURCHASE_RECEIPT, *_PROVEN_OUTFLOW, *_UNPROVEN],
    )
    if warehouse_id is None:
        qs = qs.filter(warehouse__isnull=True)
    else:
        qs = qs.filter(warehouse_id=warehouse_id)
    rows = list(qs.order_by("movement_date", "created_at", "id"))
    receipt = [
        row
        for row in rows
        if row.kind == StockMovement.Kind.PURCHASE_RECEIPT
        and row.source_type == source_type
        and row.source_id == str(source_id)
    ]
    rest = [row for row in rows if row not in receipt]
    return receipt, rest


def _ledger_evidence(company, branch, invoice_line, origin_key, warehouse_id):
    """الدليل المكتوب (مرحلة 1ب) إن وُجد له أثر لهذا الأصل؛ وإلا None.

    الأصل المثبت يعيد الكمية المتبقية والمباعة من أحداثه وحدها. الأصل
    الذي أفقدته حركة غامضة يعيد الكمية كلها غير مثبتة برسالة سببها.
    """
    from procurement.lot_trace import origin_is_proven, proven_balance
    from procurement.models import StockLotEvidence

    if not StockLotEvidence.objects.filter(
        company=company, branch=branch, product=invoice_line.product, origin_key=origin_key
    ).exists():
        return None
    ambiguous_sale = StockLotEvidence.objects.filter(
        company=company,
        branch=branch,
        product=invoice_line.product,
        warehouse_id=warehouse_id,
        kind=StockLotEvidence.Kind.AMBIGUOUS_SALE,
    ).exists()
    if ambiguous_sale or not origin_is_proven(
        company=company, branch=branch, product=invoice_line.product, origin_key=origin_key
    ):
        reason = StockLotEvidence.objects.filter(
            company=company,
            branch=branch,
            product=invoice_line.product,
            origin_key=origin_key,
            kind=StockLotEvidence.Kind.UNPROVEN,
        ).values_list("reason", flat=True).first() or (
            "بيع من مخزن فيه أكثر من أصل استلام مثبت، فلا يمكن نسبة الكمية المباعة إلى استلام بعينه."
            if ambiguous_sale
            else "حركة مخزون غامضة على الأصل."
        )
        return {
            "receipt_quantity": _received_quantity(company, branch, invoice_line, origin_key),
            "proven_sold": Decimal("0"),
            "proven_on_hand": Decimal("0"),
            "unknown_quantity": _received_quantity(company, branch, invoice_line, origin_key),
            "unknown_reason": f"{reason} راجع حركات المخزن أو قدّم مستند إثبات شريحة معتمدًا.",
            "code": "AMBIGUOUS_HISTORY",
        }
    balance = proven_balance(company=company, branch=branch, product=invoice_line.product, origin_key=origin_key)
    received = _received_quantity(company, branch, invoice_line, origin_key)
    sold = max(received - balance, Decimal("0"))
    return {
        "receipt_quantity": received,
        "proven_sold": sold,
        "proven_on_hand": balance,
        "unknown_quantity": Decimal("0"),
        "unknown_reason": "",
        "code": "PROVEN",
    }


def _received_quantity(company, branch, invoice_line, origin_key):
    from procurement.models import StockLotEvidence

    return StockLotEvidence.objects.filter(
        company=company,
        branch=branch,
        product=invoice_line.product,
        origin_key=origin_key,
        kind=StockLotEvidence.Kind.RECEIPT,
    ).aggregate(total=Sum("quantity"))["total"] or Decimal("0")


def _overlapping_claim(invoice_line):
    """بندان مرحّلان على نفس بند إذن الاستلام = مطالبتان متداخلتان."""
    from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine

    return (
        PurchaseInvoiceLine.objects.filter(
            goods_receipt_line_id=invoice_line.goods_receipt_line_id,
            invoice__status=PurchaseInvoice.Status.POSTED,
        )
        .exclude(pk=invoice_line.pk)
        .exists()
    )


def resolve_receipt_evidence(company, branch, invoice_line):
    """مصير كمية بند فاتورة شراء واحدة، من حركات مخزن استلامها بعينه.

    يعيد:
      {"receipt_quantity", "proven_sold", "proven_on_hand",
       "unknown_quantity", "unknown_reason"}
    `unknown_quantity > 0` يعني وجود جزء لا يجوز ترحيل تكلفته آليًا.
    """
    source_type, source_id, warehouse_id = _receipt_source_and_warehouse(company, branch, invoice_line)
    ledger = _ledger_evidence(company, branch, invoice_line, f"{source_type}:{source_id}", warehouse_id)
    if ledger is not None:
        return ledger
    if invoice_line.goods_receipt_line_id and _overlapping_claim(invoice_line):
        raise TraceRefusal(
            "OVERLAPPING_CLAIM",
            f"أكثر من بند فاتورة يطالب بكمية بند إذن الاستلام نفسه لـ{invoice_line.product.name}. "
            "صحّح بنود الفواتير أو قدّم مستند إثبات شريحة معتمدًا قبل ترحيل التكلفة.",
        )
    receipts, rest = _movements(company, branch, invoice_line.product, warehouse_id, source_type, source_id)
    if not receipts:
        raise TraceRefusal(
            "NO_RECEIPT_MOVEMENT",
            f"لا توجد حركة استلام مسجّلة لبند {invoice_line.product.name}. راجع إذن الاستلام قبل ترحيل التكلفة.",
        )
    received = sum((row.quantity for row in receipts), Decimal("0"))
    proven_sold = Decimal("0")
    unknown = Decimal("0")
    reason = ""
    for row in rest:
        if row.kind in _PROVEN_OUTFLOW:
            proven_sold += -row.quantity if row.quantity < 0 else Decimal("0")
            continue
        # أي حركة أخرى تسبق استنفاد الاستلام تفتح كمية لا يُثبت مصيرها.
        unknown += abs(row.quantity)
        if not reason:
            reason = (
                f"حركة {row.get_kind_display()} على {invoice_line.product.name} تمنع نسبة الكمية إلى استلام "
                f"{source_id}. راجع حركات التحويل والمرتجع والتسوية، أو قدّم مستند إثبات شريحة معتمدًا."
            )
    if unknown > 0:
        return {
            "receipt_quantity": received,
            "proven_sold": Decimal("0"),
            "proven_on_hand": Decimal("0"),
            "unknown_quantity": received,
            "unknown_reason": reason,
            "code": "AMBIGUOUS_HISTORY",
        }
    on_hand = received - proven_sold
    if on_hand < 0:
        raise TraceRefusal(
            "OVER_CONSUMED",
            f"الكمية المباعة من {invoice_line.product.name} أكبر من كمية استلامها. راجع سجل الحركات قبل الترحيل.",
        )
    return {
        "receipt_quantity": received,
        "proven_sold": proven_sold,
        "proven_on_hand": on_hand,
        "unknown_quantity": Decimal("0"),
        "unknown_reason": "",
        "code": "PROVEN",
    }
