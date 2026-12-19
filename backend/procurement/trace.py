"""دليل كمية استلام فاتورة الشراء — قراءة فقط، لا يكتب ولا يقيّم.

يحسم سؤالًا واحدًا قبل أي ترحيل لتكلفة إضافية: أي كمية من بند الفاتورة
ما زالت في المخزون، وأي كمية خرجت بيعًا فعليًا، وأي كمية لا يمكن إثبات
مصيرها. كل حساب يبدأ من حركة الاستلام نفسها (مرساة زمنية) ولا يقرأ ما
قبلها: حركة قديمة على الصنف لا تلغي إثبات استلام لاحق.
"""

from decimal import Decimal

from django.db.models import Sum

from retail.models import StockMovement

from .services import _receipt_source_and_warehouse

# حركة تُثبت خروج الكمية بيعًا فعليًا: المصدر معلوم والكمية خرجت من
# مخزن الاستلام نفسه بعد الاستلام.
_PROVEN_OUTFLOW = {StockMovement.Kind.SALE}

# حركة تُفقد إثبات الشريحة: نقل، مرتجع، تسوية، افتتاحي، صرف داخلي.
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


def _order_key(movement):
    """ترتيب الحركة كما يُقرأ فعلًا: التاريخ ثم الإنشاء ثم المعرّف، وبلا تاريخ آخرًا."""
    return (
        movement.movement_date is None,
        movement.movement_date,
        movement.created_at,
        movement.id,
    )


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
    rows = sorted(qs, key=_order_key)
    receipt = [
        row
        for row in rows
        if row.kind == StockMovement.Kind.PURCHASE_RECEIPT
        and row.source_type == source_type
        and row.source_id == str(source_id)
    ]
    rest = [row for row in rows if row not in receipt]
    return receipt, rest


def _ambiguous_sales_after(company, branch, invoice_line, warehouse_id, anchor):
    """بيع غامض وقع بعد الاستلام فقط — الغموض الأقدم لا يمسّ شريحة أحدث."""
    from procurement.models import StockLotEvidence

    rows = StockLotEvidence.objects.filter(
        company=company,
        branch=branch,
        product=invoice_line.product,
        warehouse_id=warehouse_id,
        kind=StockLotEvidence.Kind.AMBIGUOUS_SALE,
    ).select_related("movement")
    if anchor is None:
        return list(rows)
    key = _order_key(anchor)
    return [row for row in rows if _order_key(row.movement) > key]


def _ledger_evidence(company, branch, invoice_line, origin_key, warehouse_id):
    """الدليل المكتوب (مرحلة 1ب) إن وُجد له أثر لهذا الأصل؛ وإلا None."""
    from procurement.lot_trace import origin_is_proven, proven_balance
    from procurement.models import StockLotEvidence

    events = StockLotEvidence.objects.filter(
        company=company, branch=branch, product=invoice_line.product, origin_key=origin_key
    ).select_related("movement")
    receipt_event = events.filter(kind=StockLotEvidence.Kind.RECEIPT).order_by("id").first()
    if receipt_event is None:
        return None
    anchor = receipt_event.movement
    # الغموض بالوقت لا بالوجود: أصل آخر يمنع «مثبت» فقط لو كان مفتوحًا
    # **قبل أول بيع** بعد استلامنا — استلام لاحق للبيع لا يصلح مصدرًا
    # له، فوجوده لا يغيّر الحكم. بلا بيع، كميتنا لم تُمسّ فلا غموض.
    sales_after = [
        _order_key(row)
        for row in StockMovement.objects.filter(
            company=company,
            branch=branch,
            product=invoice_line.product,
            warehouse_id=warehouse_id,
            kind=StockMovement.Kind.SALE,
        )
        if _order_key(row) > _order_key(anchor)
    ]
    first_sale = min(sales_after) if sales_after else None
    other_origins = []
    if first_sale is not None:
        other_receipts = (
            StockLotEvidence.objects.filter(
                company=company,
                branch=branch,
                product=invoice_line.product,
                kind=StockLotEvidence.Kind.RECEIPT,
            )
            .exclude(origin_key=origin_key)
            .select_related("movement")
        )
        other_origins = [row.origin_key for row in other_receipts if _order_key(row.movement) < first_sale]
    ambiguous = _ambiguous_sales_after(company, branch, invoice_line, warehouse_id, anchor)
    poisoned = [
        row
        for row in events.filter(kind=StockLotEvidence.Kind.UNPROVEN).select_related("movement")
        if _order_key(row.movement) > _order_key(anchor)
    ]
    received = _received_quantity(company, branch, invoice_line, origin_key)
    if (
        ambiguous
        or other_origins
        or poisoned
        or not origin_is_proven(company=company, branch=branch, product=invoice_line.product, origin_key=origin_key)
    ):
        if poisoned:
            reason = poisoned[0].reason
        elif other_origins:
            reason = "الصنف له أكثر من استلام في نفس المخزن، فلا يُنسب البيع أو المتبقي إلى استلام بعينه."
        elif ambiguous:
            reason = "الصنف له أكثر من استلام في نفس المخزن، فبيع بعده لا يُنسب إلى استلام بعينه."
        else:
            reason = "حركة مخزون غامضة على الأصل."
        return {
            "receipt_quantity": received,
            "proven_sold": Decimal("0"),
            "proven_on_hand": Decimal("0"),
            "unknown_quantity": received,
            "unknown_reason": f"{reason} راجع حركات المخزن أو قدّم مستند إثبات شريحة معتمدًا.",
            "code": "AMBIGUOUS_HISTORY",
        }
    balance = proven_balance(company=company, branch=branch, product=invoice_line.product, origin_key=origin_key)
    return {
        "receipt_quantity": received,
        "proven_sold": max(received - balance, Decimal("0")),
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


def _guard_negative_stock(company, branch, invoice_line, warehouse_id):
    from retail.models import Stock

    row = Stock.objects.filter(
        company=company,
        branch=branch,
        product=invoice_line.product,
        warehouse_id=warehouse_id,
    ).first()
    if row is not None and row.quantity < 0:
        raise TraceRefusal(
            "OVER_CONSUMED",
            f"رصيد {invoice_line.product.name} في هذا المخزن سالب ({row.quantity}) — سجل الحركات غير متسق. "
            "راجع حركات المخزن قبل ترحيل التكلفة.",
        )


def resolve_receipt_evidence(company, branch, invoice_line):
    """مصير كمية بند فاتورة شراء واحدة من حركات مخزن استلامها بعينه.

    يعيد: {"receipt_quantity", "proven_sold", "proven_on_hand",
    "unknown_quantity", "unknown_reason", "code"}. الكمية الغامضة تُعلَّق،
    ولا تُقدَّر ولا تُوزَّع.
    """
    source_type, source_id, warehouse_id = _receipt_source_and_warehouse(company, branch, invoice_line)
    # التداخل فحص مستندي — قبل أي دليل، وإلا مرّ بندان على كمية واحدة.
    if invoice_line.goods_receipt_line_id and _overlapping_claim(invoice_line):
        raise TraceRefusal(
            "OVERLAPPING_CLAIM",
            f"أكثر من بند فاتورة يطالب بكمية بند إذن الاستلام نفسه لـ{invoice_line.product.name}. "
            "صحّح بنود الفواتير أو قدّم مستند إثبات شريحة معتمدًا قبل ترحيل التكلفة.",
        )
    # رصيد سالب = سجل حركات غير متسق؛ يُفحص قبل أي دليل.
    _guard_negative_stock(company, branch, invoice_line, warehouse_id)
    ledger = _ledger_evidence(company, branch, invoice_line, f"{source_type}:{source_id}", warehouse_id)
    if ledger is not None:
        return ledger
    receipts, rest = _movements(company, branch, invoice_line.product, warehouse_id, source_type, source_id)
    if not receipts:
        raise TraceRefusal(
            "NO_RECEIPT_MOVEMENT",
            f"لا توجد حركة استلام مسجّلة لبند {invoice_line.product.name}. راجع إذن الاستلام قبل ترحيل التكلفة.",
        )
    _guard_negative_stock(company, branch, invoice_line, warehouse_id)
    anchor = receipts[0]
    received = sum((row.quantity for row in receipts), Decimal("0"))
    balance = Decimal("0")
    proven_sold = Decimal("0")
    unknown = Decimal("0")
    reason = ""
    for row in rest:
        if _order_key(row) < _order_key(anchor):
            continue
        if row in receipts:
            balance += row.quantity
            continue
        if row.kind in _PROVEN_OUTFLOW and row.quantity < 0:
            taken = min(-row.quantity, max(balance, Decimal("0")))
            proven_sold += taken
            balance -= taken
            continue
        # أول حركة غير مثبتة والرصيد موجب: المتبقي مجهول، لا الكمية كلها.
        if balance > 0:
            unknown += balance
            balance = Decimal("0")
            reason = (
                f"حركة {row.get_kind_display()} على {invoice_line.product.name} بعد استلام {source_id} "
                "تمنع نسبة الكمية المتبقية إلى هذا الاستلام. راجع حركات التحويل والمرتجع والتسوية، "
                "أو قدّم مستند إثبات شريحة معتمدًا."
            )
    if unknown > 0:
        return {
            "receipt_quantity": received,
            "proven_sold": proven_sold,
            "proven_on_hand": Decimal("0"),
            "unknown_quantity": unknown,
            "unknown_reason": reason,
            "code": "AMBIGUOUS_HISTORY",
        }
    return {
        "receipt_quantity": received,
        "proven_sold": proven_sold,
        "proven_on_hand": balance,
        "unknown_quantity": Decimal("0"),
        "unknown_reason": "",
        "code": "PROVEN",
    }
