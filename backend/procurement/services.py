"""خدمات المشتريات الداخلية — البنود 3، 5، 6، 10 من حزمة النواقص العشرة.

كل ترحيل يمر عبر خدمات التطبيقات القائمة (accounting / treasury /
retail.costing / purchasing) — لا مسار ترحيل موازٍ هنا.
"""

from core.clock import local_date
from decimal import Decimal, ROUND_HALF_UP

from django.db import models, transaction
from django.utils import timezone

from accounting.services import (
    customer_control_account,
    post_journal,
    price_variance_account,
    reverse_journal,
    supplier_control_account,
)
from core.posting_dates import assert_not_future
from audit.services import log_action
from core.numbering import assign_number, assert_not_before_last_numbered
from core.services import assert_not_self_approval, next_number
from purchasing.services import compute_totals
from retail.costing import resolve_cost_method
from treasury.services import post_treasury_transaction

from .models import (
    CustomerRefund,
    DocumentCounter,
    LandedCostAllocation,
    LandedCostDocument,
    PurchaseRequisition,
    PurchaseServiceAcceptance,
    SupplierRefund,
)

CENT = Decimal("0.01")
COST4 = Decimal("0.0001")

_COUNTER_PREFIX = {
    DocumentCounter.Kind.REQUISITION: "PRQ",
    DocumentCounter.Kind.LANDED_COST: "LC",
    DocumentCounter.Kind.CUSTOMER_REFUND: "CREF",
    DocumentCounter.Kind.SUPPLIER_REFUND: "SREF",
    DocumentCounter.Kind.SERVICE_ACCEPTANCE: "SA",
}


@transaction.atomic
def _next_number(company, kind: str) -> str:
    """رقم متسلسل من عدّاد الشركة الموحّد (core.services.next_number).

    كان العدّاد الداخلي للموديول (DocumentCounter) ثم وُحِّد مع بقية
    الموديولات: صف Sequence لكل (شركة، نوع مستند) مقفول وحده، فتترقى
    الأرقام ذريًا وبلا تعارض مع ترقيم بقية المستندات. القيم القائمة في
    DocumentCounter نُقلت إلى Sequence في ميجريشن البيانات، فلا تتكرر
    أرقام قديمة.
    """
    return next_number(company, f"{kind}_counter", _COUNTER_PREFIX[kind])


# ---------------------------------------------------------------------------
# 3) طلبات الشراء الداخلية
# ---------------------------------------------------------------------------


@transaction.atomic
def submit_requisition(req: PurchaseRequisition, user=None) -> PurchaseRequisition:
    # قفل الصف وإعادة القراءة: الفحص والحفظ كانا على نسخة غير مقفولة،
    # فطلبان متزامنان (تقديم/إلغاء) يمرّان معًا على نفس الطلب.
    req = PurchaseRequisition.objects.select_for_update().get(pk=req.pk)
    if req.status != PurchaseRequisition.Status.DRAFT:
        raise ValueError("لا يمكن تقديم طلب ليس في حالة مسودة.")
    if not req.lines.exists():
        raise ValueError("طلب الشراء بلا بنود.")
    # الترقيم عند أول خروج من المسودة (التقديم)، والطلب المقدَّم بتاريخ
    # أقدم من آخر طلب خرج من المسودة مرفوض.
    assert_not_before_last_numbered(
        req.company,
        PurchaseRequisition,
        "requisition_date",
        req.requisition_date,
        exclude_pk=req.pk,
        label="طلب شراء داخلي",
    )
    assign_number(req, "requisition_counter", _COUNTER_PREFIX[DocumentCounter.Kind.REQUISITION])
    req.save(update_fields=["number"])
    req.status = PurchaseRequisition.Status.SUBMITTED
    req.save(update_fields=["status"])
    log_action(
        user=user,
        company=req.company,
        action="submit",
        resource_type="purchase_requisition",
        object_id=req.pk,
        label=req.display_number,
        details={"department": req.department},
    )
    return req


@transaction.atomic
def review_requisition(req: PurchaseRequisition, user=None) -> PurchaseRequisition:
    req = PurchaseRequisition.objects.select_for_update().get(pk=req.pk)
    if req.status != PurchaseRequisition.Status.SUBMITTED:
        raise ValueError("لا يمكن مراجعة طلب لم يُقدَّم بعد.")
    assert_not_self_approval(req.company_id, req.requester_id, user)
    req.status = PurchaseRequisition.Status.REVIEWED
    req.reviewer = user
    req.reviewed_at = timezone.now()
    req.save(update_fields=["status", "reviewer", "reviewed_at"])
    log_action(
        user=user,
        company=req.company,
        action="approve",
        resource_type="purchase_requisition",
        object_id=req.pk,
        label=req.display_number,
        details={},
    )
    return req


@transaction.atomic
def cancel_requisition(req: PurchaseRequisition, user=None) -> PurchaseRequisition:
    req = PurchaseRequisition.objects.select_for_update().get(pk=req.pk)
    if req.status in (PurchaseRequisition.Status.CONVERTED, PurchaseRequisition.Status.CANCELLED):
        raise ValueError("لا يمكن إلغاء طلب محوَّل أو ملغي بالفعل.")
    req.status = PurchaseRequisition.Status.CANCELLED
    req.save(update_fields=["status"])
    log_action(
        user=user,
        company=req.company,
        action="cancel",
        resource_type="purchase_requisition",
        object_id=req.pk,
        label=req.display_number,
        details={},
    )
    return req


@transaction.atomic
def convert_requisition_to_rfq(req: PurchaseRequisition, user=None, title: str = ""):
    """تحويل طلب داخلي مراجَع إلى طلب عروض أسعار (RFQ) — ينشئ طلب
    RFQ ببنود الطلب نفسه (عبر نماذج purchasing مباشرة؛ إنشاء RFQ
    لا يملك دالة خدمة مستقلة — مسلسل purchasing ينشئه بالطريقة نفسها)."""
    from purchasing.models import SupplierRFQ, SupplierRFQLine

    # قفل طلب الشراء وإعادة قراءته: طلبان متزامنان كانا يفحصان حالة
    # نسخة قديمة فيعديان الفحص وينشئان RFQ مكررًا من نفس الطلب.
    locked = PurchaseRequisition.objects.select_for_update().get(pk=req.pk)
    req.__dict__.update(locked.__dict__)
    req._state.fields_cache.clear()
    if req.status != PurchaseRequisition.Status.REVIEWED:
        raise ValueError("لا يمكن تحويل طلب لم يُراجَع بعد.")
    lines = list(req.lines.select_related("product").all())
    if not lines:
        raise ValueError("طلب الشراء بلا بنود.")
    rfq = SupplierRFQ.objects.create(
        company=req.company,
        branch=req.branch,
        # طلب العروض الناتج مسودة: رقمه يُستهلك عند إرساله لا عند إنشائه.
        number="",
        title=title or f"طلب عرض أسعار — {req.display_number} ({req.department})",
        rfq_date=req.requisition_date,
        status=SupplierRFQ.Status.DRAFT,
        notes=f"من طلب شراء داخلي {req.display_number} — {req.purpose}",
        created_by=user,
    )
    for line in lines:
        SupplierRFQLine.objects.create(rfq=rfq, product=line.product, quantity=line.quantity)
    req.converted_rfq = rfq
    req.status = PurchaseRequisition.Status.CONVERTED
    req.save(update_fields=["converted_rfq", "status"])
    log_action(
        user=user,
        company=req.company,
        action="convert",
        resource_type="purchase_requisition",
        object_id=req.pk,
        label=req.display_number,
        details={"rfq": rfq.number},
    )
    return rfq


@transaction.atomic
def convert_requisition_to_order(req: PurchaseRequisition, supplier, user=None):
    """تحويل طلب داخلي مراجَع إلى أمر شراء مسودة — التكلفة التقديرية
    لبنود الطلب تصبح تكلفة بنود الأمر، ونسبة الضريبة من المنتج."""
    from purchasing.models import PurchaseOrder, PurchaseOrderLine

    # نفس قفل RFQ: أمر شراء مكرر من نفس الطلب كان ممكنًا بتزامن.
    locked = PurchaseRequisition.objects.select_for_update().get(pk=req.pk)
    req.__dict__.update(locked.__dict__)
    req._state.fields_cache.clear()
    if req.status != PurchaseRequisition.Status.REVIEWED:
        raise ValueError("لا يمكن تحويل طلب لم يُراجَع بعد.")
    if supplier.company_id != req.company_id:
        raise ValueError("المورّد لا يتبع شركة الطلب.")
    lines = list(req.lines.select_related("product").all())
    if not lines:
        raise ValueError("طلب الشراء بلا بنود.")
    order = PurchaseOrder.objects.create(
        company=req.company,
        branch=req.branch,
        supplier=supplier,
        # أمر الشراء الناتج مسودة: رقمه يُستهلك عند اعتماده لا عند إنشائه.
        number="",
        order_date=req.requisition_date,
        status=PurchaseOrder.Status.DRAFT,
        notes=f"من طلب شراء داخلي {req.display_number} — {req.department}: {req.purpose}",
        created_by=user,
    )
    created = []
    for line in lines:
        pol = PurchaseOrderLine(
            order=order,
            product=line.product,
            quantity=line.quantity,
            unit_cost=line.estimated_unit_cost,
            tax_rate=line.product.tax_rate,
        )
        pol.save()
        created.append(pol)
    totals = compute_totals(created)
    order.subtotal = totals["subtotal"]
    order.tax_total = totals["tax_total"]
    order.total = totals["total"]
    order.save(update_fields=["subtotal", "tax_total", "total"])
    req.converted_order = order
    req.status = PurchaseRequisition.Status.CONVERTED
    req.save(update_fields=["converted_order", "status"])
    log_action(
        user=user,
        company=req.company,
        action="convert",
        resource_type="purchase_requisition",
        object_id=req.pk,
        label=req.display_number,
        details={"order": order.number, "supplier": supplier.name},
    )
    return order


# ---------------------------------------------------------------------------
# 5) التكاليف الإضافية على المشتريات (Landed Cost)
# ---------------------------------------------------------------------------


def _line_base_value(invoice, line) -> Decimal:
    """قيمة بند فاتورة شراء بالعملة الأساسية (بند الفاتورة بعملتها)."""
    return (line.line_total * invoice.exchange_rate).quantize(CENT, rounding=ROUND_HALF_UP)


def _receipt_source_and_warehouse(company, branch, line):
    """هوية استلام بند الفاتورة ومخزنه الفعلي.

    بفاتورة إذن استلام الطبقات/المتوسط دخلا بمصدر بند الإذن
    (goods_receipt_line) لا بند الفاتورة؛ وبالفاتورة المباشرة بمصدر
    بند الفاتورة. المخزن من حركة الاستلام نفسها (المخزن الذي دخلته
    البضاعة فعلًا، ولو تغيّر الافتراضي بعدها)، وإلا مخزن الإذن،
    وإلا حلّ الافتراضي كما فعل الاستلام المباشر.
    يعيد (source_type, source_id, warehouse_id|None).
    """
    from retail.costing import _resolve_warehouse
    from retail.models import StockMovement

    grl = line.goods_receipt_line if line.goods_receipt_line_id else None
    if grl is not None:
        source_type, source_id = "goods_receipt_line", str(grl.pk)
    else:
        source_type, source_id = "purchase_invoice_line", str(line.pk)
    movement = (
        StockMovement.objects.filter(
            company=company,
            branch=branch,
            product=line.product,
            source_type=source_type,
            source_id=source_id,
            kind=StockMovement.Kind.PURCHASE_RECEIPT,
        )
        .order_by("id")
        .first()
    )
    if movement is not None:
        return source_type, source_id, movement.warehouse_id
    if grl is not None and grl.goods_receipt.warehouse_id:
        return source_type, source_id, grl.goods_receipt.warehouse_id
    resolved = _resolve_warehouse(company, branch, None, allow_inactive=True)
    return source_type, source_id, resolved.pk if resolved is not None else None


def _received_after_receipt(doc, line, source_type, source_id, warehouse_id) -> Decimal:
    """الكمية الداخلة إلى مخزن الاستلام بعد استلام بند الفاتورة هذا.

    تُستخدم لسقف «المتبقي من الفاتورة» في AVG: كمية دخلت المخزن بعد
    استلام البند لا يمكن أن تكون من بضاعته، فلا تُرسمل عليها تكلفته
    الإضافية. الترتيب (تاريخ الحركة، ثم المعرّف) لأن استلامين في يوم
    واحد يبقى بينهما ترتيب.
    """
    from django.db.models import Q, Sum

    from retail.models import StockMovement

    own = (
        StockMovement.objects.filter(
            company=doc.company,
            branch=doc.branch,
            warehouse_id=warehouse_id,
            product_id=line.product_id,
            kind=StockMovement.Kind.PURCHASE_RECEIPT,
            source_type=source_type,
            source_id=str(source_id),
        )
        .order_by("movement_date", "id")
        .last()
    )
    if own is None:
        return Decimal("0")
    own_date = own.movement_date or local_date(own.created_at)
    later = (
        StockMovement.objects.filter(
            company=doc.company,
            branch=doc.branch,
            warehouse_id=warehouse_id,
            product_id=line.product_id,
            quantity__gt=0,
            kind__in=(
                StockMovement.Kind.PURCHASE_RECEIPT,
                StockMovement.Kind.TRANSFER_IN,
                StockMovement.Kind.ADJUSTMENT_GAIN,
                StockMovement.Kind.OPENING,
                StockMovement.Kind.SALES_RETURN,
            ),
        )
        .filter(
            Q(movement_date__gt=own_date)
            | Q(movement_date=own_date, id__gt=own.pk)
            | Q(movement_date__isnull=True, id__gt=own.pk)
        )
        .aggregate(total=Sum("quantity"))["total"]
    )
    return Decimal(str(later or 0))


def compute_landed_allocations(doc) -> list:
    """حساب توزيع إجمالي التكلفة على بنود الفاتورة (بلا حفظ).

    يعيد قائمة dicts: {invoice_line, product, warehouse_id,
    allocated_amount, basis_weight, remaining_quantity,
    consumed_quantity, unit_extra, method, old_unit_cost,
    new_unit_cost, layer_adjustments, batch_number, batch_unit_delta}.
    """
    from retail.models import ProductBatch, Stock, StockCostLayer

    invoice = doc.purchase_invoice
    # فرع المستند يجب أن يطابق فرع الفاتورة: البحث عن الرصيد في فرع
    # آخر لا يجد شيئًا، فيُحسب المتبقي صفرًا وتذهب التكلفة كلها إلى
    # تكلفة مبيعات (5000) بلا كلمة — بينما البضاعة في فرع الفاتورة.
    if doc.branch_id != invoice.branch_id:
        raise ValueError(
            "فرع مستند التكاليف الإضافية يختلف عن فرع فاتورة الشراء — التكلفة تُحمَّل على مخزون فرع الفاتورة نفسه: "
            f"المستند في «{doc.branch.name}» والفاتورة في «{invoice.branch.name}»."
        )
    all_lines = list(invoice.lines.select_related("product", "goods_receipt_line__goods_receipt").all())
    # التكلفة الإضافية (نولون/جمارك/نقل) تُحمَّل على البضاعة وحدها:
    # بند خدمة لا طبقة مخزون له ولا تكلفة مبيعات، فتحميله يرمي نصيبه
    # في 5000 بلا أصل يقابله.
    lines = [line for line in all_lines if not getattr(line.product, "is_service", False)]
    if not all_lines:
        raise ValueError("فاتورة الشراء بلا بنود.")
    if not lines:
        raise ValueError("فاتورة الشراء بنود خدمات فقط — لا بضاعة تُحمَّل عليها تكلفة إضافية.")
    total = doc.total_amount
    if total <= 0:
        raise ValueError("إجمالي التكلفة الإضافية يجب أن يكون أكبر من صفر.")
    if doc.allocation_basis == doc.Basis.QUANTITY:
        weights = {line.pk: line.quantity for line in lines}
    else:
        weights = {line.pk: _line_base_value(invoice, line) for line in lines}
    weight_total = sum(weights.values(), Decimal("0"))
    if weight_total <= 0:
        raise ValueError("لا يمكن توزيع التكلفة — أوزان البنود صفر.")

    # توزيع بالقروش مع تصحيح الباقي على أكبر بند (حتى يساوي المجموع الإجمالي).
    raw = [(line, (total * weights[line.pk] / weight_total)) for line in lines]
    allocated = [(line, amount.quantize(CENT, rounding=ROUND_HALF_UP)) for line, amount in raw]
    residual = total - sum((a for _, a in allocated), Decimal("0"))
    if residual != 0:
        biggest = max(range(len(allocated)), key=lambda i: allocated[i][1])
        line, amount = allocated[biggest]
        allocated[biggest] = (line, (amount + residual).quantize(CENT, rounding=ROUND_HALF_UP))

    result = []
    # بنود تشترك في طبقة/صف مخزون واحد (بندان على بند إذن واحد أو
    # منتج واحد بمخزن واحد): المتبقي يُطالب به مرة واحدة، ومتوسط
    # AVG يتسلسل افتراضيًا حتى لا يمحو بندٌ أثرَ سابقه عند الترحيل.
    claimed_layer_qty = {}
    claimed_stock_qty = {}
    virtual_avg = {}
    for line, amount in allocated:
        product = line.product
        method = resolve_cost_method(doc.company, product)
        unit_extra = (amount / line.quantity).quantize(COST4, rounding=ROUND_HALF_UP) if line.quantity else Decimal("0")
        source_type, source_id, warehouse_id = _receipt_source_and_warehouse(doc.company, doc.branch, line)
        # طبقات هذا الاستلام بعينه في مخزنه: بند إذن الاستلام إن
        # استُلم بإذن، وإلا بند الفاتورة المباشرة.
        layers = list(
            StockCostLayer.objects.filter(
                company=doc.company,
                branch=doc.branch,
                warehouse_id=warehouse_id,
                product=product,
                source_type=source_type,
                source_id=source_id,
                quantity__gt=0,
            ).order_by("created_at", "id")
        )
        # صف مخزون مخزن الاستلام بعينه — لا أول صف للمنتج في الفرع.
        stock = Stock.objects.filter(
            company=doc.company,
            branch=doc.branch,
            warehouse_id=warehouse_id,
            product=product,
        ).first()
        if method == "FIFO":
            # المتبقي من كمية هذا البند المفوترة: طبقة إذن قد تضم
            # كمية لم تُفوتر بعد فلا تتجاوز كمية البند، وما طالبت به
            # بنود سابقة من الطبقة نفسها لا يُطالب به ثانية.
            remaining = Decimal("0")
            adjustments = []
            for layer in layers:
                if remaining >= line.quantity:
                    break
                available = layer.quantity - claimed_layer_qty.get(layer.pk, Decimal("0"))
                take = min(available, line.quantity - remaining)
                if take <= 0:
                    continue
                claimed_layer_qty[layer.pk] = claimed_layer_qty.get(layer.pk, Decimal("0")) + take
                remaining += take
                adjustments.append(
                    {
                        "layer_id": layer.pk,
                        "old_unit_cost": str(layer.unit_cost),
                        "new_unit_cost": str((layer.unit_cost + unit_extra).quantize(COST4, rounding=ROUND_HALF_UP)),
                        "quantity": str(take),
                    }
                )
            if adjustments:
                old_unit = Decimal(adjustments[0]["old_unit_cost"])
            else:
                # بلا طبقات متبقية: تكلفة الاستلام الأصلية بالأساسي
                # (بند الفاتورة بعملتها فيُحوَّل؛ وبند الإذن بالأساسي).
                if line.goods_receipt_line_id:
                    old_unit = line.goods_receipt_line.base_unit_cost()
                else:
                    from currency.services import convert_to_base

                    old_unit = convert_to_base(line.unit_cost, invoice.exchange_rate)
            new_unit = (old_unit + unit_extra).quantize(COST4, rounding=ROUND_HALF_UP)
        else:
            # AVG/STD: البضاعة قابلة للتبادل داخل مخزن الاستلام،
            # فيُقدَّر المتبقي من الاستلام بما لا يتجاوز رصيد ذلك
            # المخزن وحده (لا مخزن آخر ولا مجموع الفرع).
            on_hand = stock.quantity if stock is not None else Decimal("0")
            stock_key = stock.pk if stock is not None else (warehouse_id, product.pk)
            unclaimed = max(on_hand - claimed_stock_qty.get(stock_key, Decimal("0")), Decimal("0"))
            if method == "AVG" and stock is not None:
                # AVG بلا طبقات، فكان «المتبقي من هذه الفاتورة» يُقدَّر
                # برصيد المخزن كله: بضاعة الفاتورة تُباع ثم يُعاد تموين
                # المخزن من فاتورة أخرى، فيُرسمل نصيبها على البضاعة
                # الجديدة (1200) بدل تكلفة البضاعة المباعة (5000).
                # البضاعة القابلة للتبادل تُستهلك بالأقدم أولًا عرفًا،
                # فرصيد المخزن الحالي مكوَّن من أحدث الاستلامات: كل ما
                # دخل المخزن بعد استلام هذه الفاتورة لا يكون بضاعتها.
                unclaimed = max(
                    unclaimed - _received_after_receipt(doc, line, source_type, source_id, warehouse_id), Decimal("0")
                )
            remaining = min(unclaimed, line.quantity)
            claimed_stock_qty[stock_key] = claimed_stock_qty.get(stock_key, Decimal("0")) + remaining
            adjustments = []
            if method == "AVG":
                if stock_key in virtual_avg:
                    old_avg = virtual_avg[stock_key]
                else:
                    # متوسط الرصيد القديم غير المهيأ ليس صفرًا: محرك
                    # التكلفة يقيّمه بسعر الشراء (_avg_unit_cost). القراءة
                    # المباشرة كانت تحسب الزيادة على أساس صفر فتمحو قيمة
                    # المخزون (١٠ × ١٠٠ تصير ١٠ × ٥ بعد إضافة ٥٠).
                    from retail.costing import _avg_unit_cost

                    old_avg = _avg_unit_cost(stock, product) if stock is not None else Decimal("0")
                if stock is not None and stock.quantity > 0:
                    new_avg = ((stock.quantity * old_avg + unit_extra * remaining) / stock.quantity).quantize(
                        COST4, rounding=ROUND_HALF_UP
                    )
                else:
                    new_avg = old_avg
                virtual_avg[stock_key] = new_avg
                old_unit, new_unit = old_avg, new_avg
            else:  # STD — المخزون بالتكلفة المعيارية؛ لا أثر على الطبقات.
                old_unit, new_unit = Decimal("0"), Decimal("0")
        consumed = max(line.quantity - remaining, Decimal("0"))
        # تشغيلة الاستلام: تكلفة وحدتها ترتفع بنصيب المتبقي منها
        # حتى يُقيَّم عجز جردها بالتكلفة الكاملة (100 + 10 = 110)
        # لا تكلفة الاستلام القديمة. إن ضمّت التشغيلة كميات من
        # استلامات أخرى فالرفع موزون على كميتها كلها. STD يبقى
        # بالمعياري فلا تُمسّ تشغيلته، وتشغيلة بلا تكلفة محفوظة
        # (قديمة) تبقى على بديلها الموثق.
        batch_number = ""
        batch_unit_delta = Decimal("0")
        if method != "STD" and remaining > 0:
            grl = line.goods_receipt_line if line.goods_receipt_line_id else None
            batch_number = ((grl.batch_number if grl is not None else line.batch_number) or "").strip()
            if batch_number:
                batch = ProductBatch.objects.filter(
                    company=doc.company,
                    branch=doc.branch,
                    product=product,
                    batch_number=batch_number,
                ).first()
                if batch is not None and batch.quantity > 0 and batch.unit_cost > 0:
                    batch_unit_delta = (unit_extra * min(remaining, batch.quantity) / batch.quantity).quantize(
                        COST4, rounding=ROUND_HALF_UP
                    )
                else:
                    batch_number = ""
        result.append(
            {
                "invoice_line": line,
                "product": product,
                "warehouse_id": warehouse_id,
                "allocated_amount": amount,
                "basis_weight": weights[line.pk],
                "remaining_quantity": remaining,
                "consumed_quantity": consumed,
                "unit_extra": unit_extra,
                "method": method,
                "old_unit_cost": old_unit,
                "new_unit_cost": new_unit,
                "layer_adjustments": adjustments,
                "batch_number": batch_number,
                "batch_unit_delta": batch_unit_delta,
            }
        )
    return result


def _landed_alloc_parts(alloc):
    """(الطريقة، الزيادة للوحدة، المتبقي، المصروف، المخزن، المنتج).

    يعمل على قواميس compute_landed_allocations وعلى صفوف
    LandedCostAllocation معًا (الترحيل والعكس يقرآن نفس التفصيل).
    """
    if isinstance(alloc, dict):
        return (
            alloc["method"],
            Decimal(str(alloc["unit_extra"])),
            Decimal(str(alloc["remaining_quantity"])),
            Decimal(str(alloc["consumed_quantity"])),
            alloc["warehouse_id"],
            alloc["product"],
            Decimal(str(alloc["allocated_amount"])),
        )
    return (
        alloc.cost_method,
        Decimal(str(alloc.unit_extra)),
        Decimal(str(alloc.remaining_quantity)),
        Decimal(str(alloc.consumed_quantity)),
        alloc.warehouse_id,
        alloc.product,
        Decimal(str(alloc.allocated_amount)),
    )


def _landed_stock_value_deltas(allocations, total_amount):
    """أثر مستند التكاليف الإضافية على القيمة الدفترية لصفوف المخزون.

    ``Stock.book_value`` رقم مرصود يزيد بما رُحّل فعليًا على حساب المخزون
    (لا كمية × متوسط). تكاليف إضافية مرحّلة على 1200 كانت ترفع طبقات
    التكلفة والمتوسط ولا تمسّه، فيظهر المخزون ناقصًا بقدر كل مصروف
    مرسمل على بضاعة، وعند البيع يُخصم COGS شاملًا المصروف من
    ``book_value`` فيتضخم الفرق (سيارات: 829,500 مقابل 1200 = 913,500).

    يرجع {(warehouse_id, product_id): المبلغ} بالقروش، مع نفس تصحيح
    التقريب المطبَّق على أجزاء القيد (الباقي في أكبر جزء).
    """
    inventory_portion = Decimal("0")
    cogs_portion = Decimal("0")
    std_portion = Decimal("0")
    entries = []
    for alloc in allocations:
        method, unit_extra, remaining, consumed, warehouse_id, product, allocated = _landed_alloc_parts(alloc)
        if method == "STD":
            std_portion += allocated
            continue
        inventory_amount = (unit_extra * remaining).quantize(CENT, rounding=ROUND_HALF_UP)
        inventory_portion += inventory_amount
        if inventory_amount:
            entries.append([(warehouse_id, product.pk), inventory_amount])
        cogs_portion += (unit_extra * consumed).quantize(CENT, rounding=ROUND_HALF_UP)
    accounted = (inventory_portion + cogs_portion + std_portion).quantize(CENT, rounding=ROUND_HALF_UP)
    residual = Decimal(str(total_amount)) - accounted
    if residual != 0 and entries and inventory_portion >= cogs_portion and inventory_portion >= std_portion:
        index = max(range(len(entries)), key=lambda i: entries[i][1])
        entries[index][1] += residual
    deltas = {}
    for key, amount in entries:
        deltas[key] = deltas.get(key, Decimal("0")) + amount
    return deltas


def _apply_landed_stock_value(doc, allocations, *, reverse=False):
    """زيادة/إنقاص ``Stock.book_value`` بفرق التكاليف الإضافية المُرحّل."""
    from retail.models import Stock

    deltas = _landed_stock_value_deltas(allocations, doc.total_amount)
    for (warehouse_id, product_id), amount in deltas.items():
        if amount == 0:
            continue
        stock = (
            Stock.objects.select_for_update()
            .filter(
                company=doc.company,
                branch=doc.branch,
                warehouse_id=warehouse_id,
                product_id=product_id,
            )
            .first()
        )
        if stock is None:
            continue
        delta = -amount if reverse else amount
        stock.book_value = (stock.book_value + delta).quantize(CENT, rounding=ROUND_HALF_UP)
        stock.save(update_fields=["book_value"])


@transaction.atomic
def post_landed_cost(doc, user=None):
    """ترحيل مستند تكاليف إضافية: رفع تكلفة المخزون الفعلية + قيد.

    - FIFO: تكلفة وحدة طبقات استلام الفاتورة ترتفع بالموزَّع على
      الكمية المتبقية منها؛ والموزَّع على الكمية المصروفة يذهب
      لتكلفة البضاعة المباعة (5000).
    - AVG: المتوسط المرجح يرتفع بالموزَّع على المتبقي؛ والمصروف إلى حساب
      تكلفة الصنف (٥٠٠٠ افتراضيًا).
    - STD: المخزون يبقى بالمعياري، والموزَّع كله فرق معياري (5100).
    القيد: مدين حساب مخزون الصنف (المتبقي) + مدين حساب تكلفة الصنف/5100 /
    دائن الموردين (2000).
    التعديل يمسّ سجلات الطبقات/المتوسط نفسها التي يقرأ منها محرك
    التكلفة — فلا يوجد مسار تقييم ثانٍ.
    """
    from retail.models import Stock, StockCostLayer

    if doc.status != doc.Status.DRAFT:
        raise ValueError("مستند التكاليف الإضافية ليس في حالة مسودة.")
    # رقم المستند عند الترحيل، وترحيل بتاريخ أقدم من آخر مستند مرحّل مرفوض.
    assert_not_before_last_numbered(
        doc.company,
        LandedCostDocument,
        "document_date",
        doc.document_date,
        exclude_pk=doc.pk,
        label="مستند تكاليف إضافية",
    )
    assign_number(doc, "landed_cost_counter", _COUNTER_PREFIX[DocumentCounter.Kind.LANDED_COST])
    doc.save(update_fields=["number"])
    if doc.purchase_invoice.status != doc.purchase_invoice.Status.POSTED:
        raise ValueError("فاتورة الشراء المصدر ليست مرحّلة.")
    if not doc.cost_lines.exists():
        raise ValueError("المستند بلا بنود تكلفة.")
    if doc.total_amount <= 0:
        raise ValueError("إجمالي التكلفة الإضافية يجب أن يكون أكبر من صفر.")
    # بنود سالبة تُخفي خصومات داخل مستند تكلفة (تكلفة إضافية سالبة
    # ترفع الربح بلا مستند خصم) — الصافي الموجب لا يكفي مبررًا.
    negative = doc.cost_lines.filter(amount__lt=0).first()
    if negative is not None:
        raise ValueError(
            f"بند تكلفة «{negative.description or negative.get_kind_display()}» مبلغه سالب — "
            "التكاليف الإضافية لا تحمل بنودًا سالبة؛ سجّل الخصم في مستنده."
        )
    # تاريخ قبل تاريخ الفاتورة يضخّم مخزون فترة لم تكن البضاعة فيها:
    # القيمة تُقيَّد في تاريخ المستند لا في تاريخ الاستلام.
    if doc.document_date < doc.purchase_invoice.invoice_date:
        raise ValueError(
            f"تاريخ مستند التكاليف ({doc.document_date}) قبل تاريخ فاتورة الشراء "
            f"({doc.purchase_invoice.invoice_date}) — لا تُحمَّل تكلفة على بضاعة قبل استلامها."
        )

    allocations = compute_landed_allocations(doc)
    inventory_portion = Decimal("0")
    cogs_portion = Decimal("0")
    std_portion = Decimal("0")
    # نصيب المخزون لكل صنف: القيد يُقيَّد على حساب مخزون الصنف/فئته
    # (محلّل الحسابات) لا على 1200 الثابت لكل الشركة.
    inventory_entries = []
    # نصيب تكلفة البضاعة المباعة لكل صنف: يُقيَّد على حساب تكلفة الصنف
    # (منتج ← فئة ← ٥٠٠٠) لا على ٥٠٠٠ الجذر، فلا تختلط تكلفة أصناف
    # بحسابات مخصصة في حساب واحد.
    cogs_entries = []
    created_allocations = []
    for alloc in allocations:
        method = alloc["method"]
        if method == "STD":
            std_portion += alloc["allocated_amount"]
        else:
            inventory_amount = (alloc["unit_extra"] * alloc["remaining_quantity"]).quantize(
                CENT, rounding=ROUND_HALF_UP
            )
            inventory_portion += inventory_amount
            if inventory_amount:
                inventory_entries.append((alloc["product"], inventory_amount))
            cogs_amount = (alloc["unit_extra"] * alloc["consumed_quantity"]).quantize(CENT, rounding=ROUND_HALF_UP)
            cogs_portion += cogs_amount
            if cogs_amount:
                cogs_entries.append((alloc["product"], cogs_amount))
        if method == "FIFO":
            for adj in alloc["layer_adjustments"]:
                layer = StockCostLayer.objects.select_for_update().get(pk=adj["layer_id"])
                take = Decimal(adj["quantity"])
                if take < layer.quantity:
                    # طبقة إذن تضم كمية لم تُفوتر بعد: تُفصل كمية
                    # هذا البند في طبقة بمصدر الاستلام نفسه وترتفع
                    # وحدها، فلا ترتفع قيمة غير المفوتر بلا قيد.
                    layer.quantity -= take
                    layer.save(update_fields=["quantity"])
                    # الطبقة المنفصلة تحمل تشغيلة الأصل وتاريخ استلامه:
                    # إنشاءها بلا batch يجعل طبقات البند غير موسومة، فلا
                    # يجد صرف التشغيلة تكلفتها ويأخذها من تشغيلة أخرى،
                    # وبلا received_date يخرج ترتيب FIFO من تاريخ المستند.
                    layer = StockCostLayer.objects.create(
                        company=layer.company,
                        branch=layer.branch,
                        warehouse_id=layer.warehouse_id,
                        product=layer.product,
                        quantity=take,
                        unit_cost=Decimal(adj["new_unit_cost"]),
                        source_type=layer.source_type,
                        source_id=layer.source_id,
                        batch=layer.batch,
                        serial=layer.serial,
                        received_date=layer.received_date,
                    )
                    adj["layer_id"] = layer.pk
                else:
                    layer.unit_cost = Decimal(adj["new_unit_cost"])
                    layer.save(update_fields=["unit_cost"])
        elif method == "AVG":
            stock = (
                Stock.objects.select_for_update()
                .filter(
                    company=doc.company,
                    branch=doc.branch,
                    warehouse_id=alloc["warehouse_id"],
                    product=alloc["product"],
                )
                .first()
            )
            if stock is not None:
                stock.average_cost = alloc["new_unit_cost"]
                # المتوسط بقى محسوبًا فعليًا: بلا العلم كان الرصيد يظل
                # «غير مهيأ» فيعود محرك التكلفة لسعر الشراء ويتجاهل الزيادة.
                stock.average_cost_initialized = True
                stock.save(update_fields=["average_cost", "average_cost_initialized"])
        if alloc["batch_number"] and alloc["batch_unit_delta"]:
            from retail.tracking import adjust_batch_unit_cost

            adjust_batch_unit_cost(
                company=doc.company,
                branch=doc.branch,
                product=alloc["product"],
                batch_number=alloc["batch_number"],
                unit_delta=alloc["batch_unit_delta"],
            )
        created_allocations.append(
            LandedCostAllocation(
                document=doc,
                invoice_line=alloc["invoice_line"],
                product=alloc["product"],
                warehouse_id=alloc["warehouse_id"],
                allocated_amount=alloc["allocated_amount"],
                cost_method=alloc["method"],
                basis_weight=alloc["basis_weight"],
                remaining_quantity=alloc["remaining_quantity"],
                consumed_quantity=alloc["consumed_quantity"],
                unit_extra=alloc["unit_extra"],
                old_unit_cost=alloc["old_unit_cost"],
                new_unit_cost=alloc["new_unit_cost"],
                batch_number=alloc["batch_number"],
                batch_unit_delta=alloc["batch_unit_delta"],
                layer_adjustments=alloc["layer_adjustments"],
            )
        )
    LandedCostAllocation.objects.bulk_create(created_allocations)
    # القيمة الدفترية تتبع ما رُحّل على حساب المخزون: بلا هذا التحديث
    # تبقى book_value أقل بقدر المصروفات المرسملة (بند سيارات 2).
    _apply_landed_stock_value(doc, allocations)

    # تصحيح تقريب: مجموع الأجزاء يجب أن يساوي الإجمالي تمامًا —
    # يُمتص الباقي (قروش) في أكبر جزء.
    accounted = (inventory_portion + cogs_portion + std_portion).quantize(CENT, rounding=ROUND_HALF_UP)
    residual = doc.total_amount - accounted
    if residual != 0:
        if inventory_portion >= cogs_portion and inventory_portion >= std_portion:
            inventory_portion += residual
            if inventory_entries:
                index = max(range(len(inventory_entries)), key=lambda i: inventory_entries[i][1])
                product, value = inventory_entries[index]
                inventory_entries[index] = (product, value + residual)
        elif cogs_portion >= std_portion:
            cogs_portion += residual
        else:
            std_portion += residual

    from retail.accounts import ProductAccountResolver

    entry_lines = []
    if inventory_entries:
        entry_lines.extend(
            ProductAccountResolver(doc.company).lines(
                inventory_entries,
                field="inventory_account",
                side="debit",
                branch=doc.branch,
            )
        )
    if cogs_portion > 0:
        # تصحيح التقريب المضافة أعلاه قد تكون زادت cogs_portion بلا صنف:
        # الباقي يُحمَّل على أكبر نصيب صنف، فلا يبقى فرق بين مجموع السطور
        # والإجمالي ولا يذهب قرش إلى حساب الجذر بلا صنف.
        cogs_allocated = sum((amount for _product, amount in cogs_entries), Decimal("0"))
        remainder = cogs_portion - cogs_allocated
        if remainder != 0:
            if cogs_entries:
                index = max(range(len(cogs_entries)), key=lambda i: cogs_entries[i][1])
                product, value = cogs_entries[index]
                cogs_entries[index] = (product, value + remainder)
            else:
                cogs_entries.append((None, remainder))
        entry_lines.extend(
            ProductAccountResolver(doc.company).lines(
                cogs_entries,
                field="cogs_account",
                side="debit",
                branch=doc.branch,
            )
        )
    if std_portion > 0:
        entry_lines.append(
            {"account": price_variance_account(doc.company), "debit": std_portion, "credit": Decimal("0")}
        )
    entry_lines.append(
        {"account": supplier_control_account(doc.company), "debit": Decimal("0"), "credit": doc.total_amount}
    )
    entry = post_journal(
        company=doc.company,
        entry_date=doc.document_date,
        description=f"تكاليف إضافية على فاتورة الشراء {doc.purchase_invoice.number} — {doc.number}",
        lines=entry_lines,
        created_by=user,
        source_type="landed_cost",
        source_id=str(doc.pk),
        branch=doc.branch,
    )
    doc.journal_entry = entry
    doc.status = doc.Status.POSTED
    doc.posted_at = timezone.now()
    doc.save(update_fields=["journal_entry", "status", "posted_at"])
    log_action(
        user=user,
        company=doc.company,
        action="post",
        resource_type="landed_cost",
        object_id=doc.pk,
        label=doc.display_number,
        details={"total": str(doc.total_amount)},
    )
    return doc


@transaction.atomic
def reverse_landed_cost(doc, user=None):
    """عكس مستند تكاليف إضافية: إعادة تكلفة الطبقات/المتوسط + عكس القيد.

    مرفوض إن تغيّر المخزون للمنتجات المتأثرة بعد الترحيل (أي حركة
    مخزون بعد posted_at) — لأن إعادة التكلفة القديمة حينها ستفسد
    تكلفة بضاعة صُرفت أو استُلمت بعد الترحيل. مستند STD بلا أثر
    مخزوني فيُعكَس قيدُه مباشرة.
    """
    from retail.models import Stock, StockCostLayer, StockMovement

    if doc.status != doc.Status.POSTED:
        raise ValueError("لا يمكن عكس مستند تكاليف غير مرحّل.")
    if not doc.journal_entry_id:
        raise ValueError("المستند بلا قيد.")
    allocations = list(
        doc.allocations.select_related("product", "invoice_line__goods_receipt_line__goods_receipt").all()
    )
    # المنتجات التي مُسّ مخزونها فعلًا (FIFO بطبقات أو AVG بمتوسط):
    # تُرفض إعادة التكلفة إن تحرك مخزونها بعد الترحيل.
    fifo_or_avg = [
        alloc
        for alloc in allocations
        # FIFO غيّر طبقات فعلًا، أو AVG غيّر المتوسط — أما STD وبند
        # FIFO استُهلك كله قبل الترحيل فلا أثر مخزوني لهما يُعاد.
        if alloc.layer_adjustments or (alloc.cost_method == "AVG" and alloc.old_unit_cost != alloc.new_unit_cost)
    ]
    if doc.posted_at is not None and fifo_or_avg:
        for alloc in fifo_or_avg:
            # الحراسة على مخزن الاستلام الذي مُسّ فعلًا: حركة في
            # مخزن آخر للمنتج نفسه لا تمنع العكس.
            warehouse_id = alloc.warehouse_id
            if warehouse_id is None:
                _, _, warehouse_id = _receipt_source_and_warehouse(doc.company, doc.branch, alloc.invoice_line)
            posted_date = local_date(doc.posted_at)
            # بند ١٢ (مسح الموديولات): الحركة تُقاس بتاريخ حركتها لا بتاريخ
            # إنشاء الصف. صف أُنشئ متأخرًا عن حركته الفعلية (إدخال بأثر رجعي)
            # كان يمرّ من الحارس، وحركة فعلية بعد الترحيل بصف قديم كانت تفوته.
            # تاريخ الحركة أولًا، و`created_at` احتياطًا لحركة بلا تاريخ.
            moved = (
                StockMovement.objects.filter(
                    company=doc.company,
                    branch=doc.branch,
                    warehouse_id=warehouse_id,
                    product=alloc.product,
                )
                .filter(
                    # يوم الترحيل محليًا لا بتوقيت UTC: `posted_at` مخزّن UTC،
                    # وحركات المخزون بتواريخ محلية. بين ٢٢:٠٠ و٢٤:٠٠ UTC يكون
                    # تاريخ UTC يومًا سابقًا فينحسب كل شيء لاحقًا خطأً.
                    models.Q(movement_date__gt=posted_date)
                    # حركة في نفس يوم الترحيل: الحكم لوقت إنشاء الصف، فحركة
                    # سُجّلت بعد الترحيل في نفس اليوم تغيّر المخزون بعده.
                    | models.Q(movement_date=posted_date, created_at__gt=doc.posted_at)
                    # حركة بلا تاريخ: created_at هو المتاح.
                    | models.Q(movement_date__isnull=True, created_at__gt=doc.posted_at)
                )
                .exists()
            )
            if moved:
                raise ValueError(
                    f"تغيّر مخزون {alloc.product.name} بعد ترحيل التكاليف الإضافية — لا يمكن عكسها بعد صرف أو استلام."
                )
    # عكس بترتيب معاكس: بنود AVG على صف مخزون واحد تسلسلت
    # متوسطاتها عند الترحيل، فينتهي العكس بأقدم متوسط.
    for alloc in reversed(allocations):
        for adj in alloc.layer_adjustments:
            layer = StockCostLayer.objects.select_for_update().get(pk=adj["layer_id"])
            # يُطرح فرق هذا المستند (new − old) لا يُعاد old المطلق:
            # مستند تكاليف إضافية لاحق لا يزال مرحّلاً على الطبقة نفسها
            # يبقى أثره، فلا تمحو عكسَ الأول قيمةً أضافها التاني.
            delta = Decimal(str(adj["new_unit_cost"])) - Decimal(str(adj["old_unit_cost"]))
            layer.unit_cost = max(Decimal("0"), layer.unit_cost - delta).quantize(Decimal("0.0001"))
            layer.save(update_fields=["unit_cost"])
        if alloc.cost_method == "AVG" and alloc.old_unit_cost != alloc.new_unit_cost:
            # AVG: إعادة متوسط مخزن الاستلام بعينه.
            warehouse_id = alloc.warehouse_id
            if warehouse_id is None:
                _, _, warehouse_id = _receipt_source_and_warehouse(doc.company, doc.branch, alloc.invoice_line)
            stock = (
                Stock.objects.select_for_update()
                .filter(
                    company=doc.company,
                    branch=doc.branch,
                    warehouse_id=warehouse_id,
                    product=alloc.product,
                )
                .first()
            )
            if stock is not None:
                # نفس القاعدة على المتوسط: طرح نصيب المستند لا إعادة
                # المتوسط القديم المطلق (يلو يمسح تعديلاً لاحقاً).
                delta = alloc.new_unit_cost - alloc.old_unit_cost
                stock.average_cost = max(Decimal("0"), stock.average_cost - delta).quantize(Decimal("0.0001"))
                stock.average_cost_initialized = True
                stock.save(update_fields=["average_cost", "average_cost_initialized"])
        if alloc.batch_number and alloc.batch_unit_delta:
            from retail.tracking import adjust_batch_unit_cost

            adjust_batch_unit_cost(
                company=doc.company,
                branch=doc.branch,
                product=alloc.product,
                batch_number=alloc.batch_number,
                unit_delta=-alloc.batch_unit_delta,
            )
    # إنقاص القيمة الدفترية بنفس المقدار الذي زادت به عند الترحيل —
    # وإلا بقيت book_value مرتفعة بتكاليف أُلغيت.
    _apply_landed_stock_value(doc, allocations, reverse=True)
    reverse_journal(doc.journal_entry, created_by=user)
    doc.status = doc.Status.REVERSED
    doc.save(update_fields=["status"])
    log_action(
        user=user,
        company=doc.company,
        action="reverse",
        resource_type="landed_cost",
        object_id=doc.pk,
        label=doc.display_number,
        details={},
    )
    return doc


# ---------------------------------------------------------------------------
# 6) الاسترداد النقدي
# ---------------------------------------------------------------------------


def customer_refunded_total(receipt) -> Decimal:
    """مجموع استردادات إيصال مرحّلة (لحراسة عدم تجاوز مبلغ الإيصال)."""
    from .models import CustomerRefund

    return sum(
        (r.amount for r in CustomerRefund.objects.filter(receipt=receipt, status=CustomerRefund.Status.POSTED)),
        Decimal("0"),
    ).quantize(CENT, rounding=ROUND_HALF_UP)


def _payable_released_by_return(purchase_return) -> Decimal:
    """ما أخرجه المرتجع من حساب المورّد (2000): الإجمالي ناقص حصة خصم المنبع.

    قيد المرتجع يخفّض 2000 بالصافي بعد عكس حصة الخصم على 2130، فاسترداد
    الإجمالي كان يقبض من المورّد خصمًا لم يُدفع له أصلًا ويُبقي 2000 مدينًا.
    """
    total = Decimal(str(purchase_return.total))
    invoice = purchase_return.purchase_invoice
    rate = Decimal(str(getattr(invoice, "wht_rate", 0) or 0)) if invoice is not None else Decimal("0")
    wht = Decimal("0")
    if rate > 0:
        wht = (Decimal(str(purchase_return.subtotal)) * rate / Decimal("100")).quantize(CENT, rounding=ROUND_HALF_UP)
    return (total - wht).quantize(CENT, rounding=ROUND_HALF_UP)


def supplier_refunded_total(purchase_return) -> Decimal:
    """مجموع استردادات مرتجع مورّد مرحّلة."""
    return sum(
        (
            r.amount
            for r in SupplierRefund.objects.filter(purchase_return=purchase_return, status=SupplierRefund.Status.POSTED)
        ),
        Decimal("0"),
    ).quantize(CENT, rounding=ROUND_HALF_UP)


@transaction.atomic
def post_customer_refund(ref, user=None):
    """ترحيل استرداد عميل: صرف خزينة مقابل العملاء (1100).

    حارس: مجموع الاستردادات المرحّلة على الإيصال لا يتجاوز مبلغه.
    رصيد الخزينة يتحقق منه post_treasury_transaction نفسه.
    """
    # قفل صف الاسترداد قبل فحص الحالة: ترحيلان متزامنان يتسلسلان،
    # والثاني يرى الحالة بعد الأول فيُرفض.
    locked = CustomerRefund.objects.select_for_update().get(pk=ref.pk)
    ref.__dict__.update(locked.__dict__)
    ref._state.fields_cache.clear()
    if ref.status != ref.Status.DRAFT:
        raise ValueError("الاسترداد ليس في حالة مسودة.")
    # تاريخ مستقبلي مرفوض: مستند مالي بتاريخ لم يأت بعد يقدّم حركة خزينة
    # وقيدًا على تاريخ لا وجود له (نفس حارس بقية المستندات).
    assert_not_future(ref.refund_date, label="تاريخ استرداد العميل")
    # رقم الاسترداد عند الترحيل، وترحيل بتاريخ أقدم من آخر استرداد مرحّل مرفوض.
    assert_not_before_last_numbered(
        ref.company,
        CustomerRefund,
        "refund_date",
        ref.refund_date,
        exclude_pk=ref.pk,
        label="استرداد نقدي لعميل",
    )
    assign_number(ref, "customer_refund_counter", _COUNTER_PREFIX[DocumentCounter.Kind.CUSTOMER_REFUND])
    ref.save(update_fields=["number"])
    # قفل صف إيصال التحصيل قبل حساب المتبقي وإعادة الحساب تحت القفل:
    # استردادان متزامنان على نفس الإيصال (1000 وكلٌّ منهما 700)
    # يتسلسلان، والثاني يرى الأول مرحّلًا فيُرفض بدل صرف 1400.
    # وقفل صف الاسترداد أعلاه يمنع ترحيل المستند نفسه مرتين.
    from retail.models import CustomerReceipt

    receipt = CustomerReceipt.objects.select_for_update().get(pk=ref.receipt_id)
    ref.receipt = receipt
    if receipt.customer_id != ref.customer_id:
        raise ValueError("إيصال التحصيل لا يخص هذا العميل.")
    # إيصال معكوس = المال رجع للعميل أو التحصيل أُلغي: الاسترداد عليه
    # يخرج نقدًا لا يقابله رصيد — "ردّ مبلغ لم يُحصَّل".
    if receipt.status != CustomerReceipt.Status.POSTED:
        raise ValueError("إيصال التحصيل معكوس — لا استرداد نقدي عليه؛ الاسترداد يكون على إيصال قائم.")
    amount = Decimal(str(ref.amount))
    if amount <= 0:
        raise ValueError("المبلغ يجب أن يكون أكبر من صفر.")
    remaining = (receipt.amount - customer_refunded_total(receipt)).quantize(CENT, rounding=ROUND_HALF_UP)
    if amount > remaining:
        raise ValueError(f"المبلغ ({amount}) يتجاوز المتبقي من الإيصال {ref.receipt.number} ({remaining}).")
    txn = post_treasury_transaction(
        company=ref.company,
        treasury_account=ref.treasury_account,
        kind="PAYMENT",
        amount=amount,
        transaction_date=ref.refund_date,
        counterpart_account=customer_control_account(ref.company),
        description=f"استرداد نقدي للعميل {ref.customer.name} — {ref.number}",
        created_by=user,
    )
    ref.treasury_transaction = txn
    ref.status = ref.Status.POSTED
    ref.save(update_fields=["treasury_transaction", "status"])
    log_action(
        user=user,
        company=ref.company,
        action="post",
        resource_type="customer_refund",
        object_id=ref.pk,
        label=ref.display_number,
        details={"amount": str(amount), "customer": ref.customer.name},
    )
    return ref


@transaction.atomic
def reverse_customer_refund(ref, user=None):
    """عكس استرداد عميل: عكس قيد الصرف وإعادة المبلغ لرصيد الخزينة."""
    if ref.status != ref.Status.POSTED:
        raise ValueError("لا يمكن عكس استرداد غير مرحّل.")
    if not ref.treasury_transaction_id or not ref.treasury_transaction.journal_entry_id:
        raise ValueError("الاسترداد بلا حركة خزينة/قيد.")
    # reverse_journal يردّ رصيد الخزينة في المعاملة نفسها.
    reverse_journal(ref.treasury_transaction.journal_entry, created_by=user)
    ref.status = ref.Status.REVERSED
    ref.save(update_fields=["status"])
    log_action(
        user=user,
        company=ref.company,
        action="reverse",
        resource_type="customer_refund",
        object_id=ref.pk,
        label=ref.display_number,
        details={},
    )
    return ref


@transaction.atomic
def post_supplier_refund(ref, user=None):
    """ترحيل استرداد من مورّد: قبض خزينة مقابل الموردين (2000).

    حارس: مجموع الاستردادات المرحّلة على المرتجع لا يتجاوز إجماليه،
    والمرتجع نفسه مرحّل؛ وطريقة الاسترداد تطابق نوع حساب الخزينة
    (نقدي ↔ صندوق، بنك ↔ حساب بنكي).
    """
    from .models import SupplierRefund

    # قفل صف الاسترداد قبل فحص الحالة (انظر post_customer_refund).
    locked = SupplierRefund.objects.select_for_update().get(pk=ref.pk)
    ref.__dict__.update(locked.__dict__)
    ref._state.fields_cache.clear()
    if ref.status != ref.Status.DRAFT:
        raise ValueError("الاسترداد ليس في حالة مسودة.")
    # تاريخ مستقبلي مرفوض: مستند مالي بتاريخ لم يأت بعد يقدّم حركة خزينة
    # وقيدًا على تاريخ لا وجود له (نفس حارس بقية المستندات).
    assert_not_future(ref.refund_date, label="تاريخ استرداد المورّد")
    # رقم الاسترداد عند الترحيل، وترحيل بتاريخ أقدم من آخر استرداد مرحّل مرفوض.
    assert_not_before_last_numbered(
        ref.company,
        SupplierRefund,
        "refund_date",
        ref.refund_date,
        exclude_pk=ref.pk,
        label="استرداد نقدي من مورّد",
    )
    assign_number(ref, "supplier_refund_counter", _COUNTER_PREFIX[DocumentCounter.Kind.SUPPLIER_REFUND])
    ref.save(update_fields=["number"])
    # قفل مرتجع الشراء قبل حساب المتبقي: استردادان متزامنان على نفس
    # المرتجع كانا يقرآن نفس الإجمالي فيتجاوزا قيمته (نفس نمط
    # post_customer_refund مع إيصال التحصيل).
    from purchasing.models import PurchaseReturn

    purchase_return = PurchaseReturn.objects.select_for_update().get(pk=ref.purchase_return_id)
    ref.purchase_return = purchase_return
    if ref.purchase_return.supplier_id != ref.supplier_id:
        raise ValueError("مرتجع المورّد لا يخص هذا المورّد.")
    if ref.purchase_return.status != ref.purchase_return.Status.POSTED:
        raise ValueError("مرتجع المورّد المرتبط ليس مرحّلًا.")
    amount = Decimal(str(ref.amount))
    if amount <= 0:
        raise ValueError("المبلغ يجب أن يكون أكبر من صفر.")
    # سقف الاسترداد شيئان معًا:
    #  1) ما أخرجه المرتجع فعلاً من المستحق (2000) — لا إجمالي المرتجع:
    #     مرتجع فاتورة عليها خصم منبع يخفّض المستحق بالصافي بعد الخصم
    #     (جزء الخصم يُعكس على 2130)، فاسترداد الإجمالي كان يقبض من المورّد
    #     خصمًا لم يُدفع له أصلاً.
    released = _payable_released_by_return(ref.purchase_return)
    released_remaining = (released - supplier_refunded_total(ref.purchase_return)).quantize(
        CENT, rounding=ROUND_HALF_UP
    )
    # سقف ثانٍ: رصيد المورّد المدين القائم فعلًا في 2000 (A3). مرتجع
    # على فاتورة لم تُسدد يترك الذمة دائنة (ما زلنا مدينين له)، فقبض
    # نقد منه يعيد فتح ذمة لم يسددها: 2000 دائن من جديد والنقد خرج.
    # لا استرداد إلا بما يزيد على الدائنية — أي بحدود ما دفعناه فعلًا.
    from purchasing.services import supplier_outstanding

    outstanding = supplier_outstanding(ref.company, ref.supplier)
    debit_room = (-outstanding).quantize(CENT, rounding=ROUND_HALF_UP) if outstanding < 0 else Decimal("0")
    remaining = min(released_remaining, debit_room)
    if amount > remaining:
        raise ValueError(
            f"المبلغ ({amount}) يتجاوز المتبقي من المرتجع {ref.purchase_return.number} ({remaining}) — "
            "المسترد لا يزيد على ما أخرجه المرتجع من حساب المورّد ولا على رصيده المدين القائم."
        )
    expected_kind = "CASH" if ref.method == SupplierRefund.Method.CASH else "BANK"
    if ref.treasury_account.kind != expected_kind:
        raise ValueError(
            f"طريقة الاسترداد لا تطابق نوع حساب الخزينة (مطلوب حساب {'صندوق' if expected_kind == 'CASH' else 'بنك'})."
        )
    txn = post_treasury_transaction(
        company=ref.company,
        treasury_account=ref.treasury_account,
        kind="RECEIPT",
        amount=amount,
        transaction_date=ref.refund_date,
        counterpart_account=supplier_control_account(ref.company),
        description=f"استرداد نقدي من المورّد {ref.supplier.name} — {ref.number}",
        created_by=user,
    )
    ref.treasury_transaction = txn
    ref.status = ref.Status.POSTED
    ref.save(update_fields=["treasury_transaction", "status"])
    log_action(
        user=user,
        company=ref.company,
        action="post",
        resource_type="supplier_refund",
        object_id=ref.pk,
        label=ref.display_number,
        details={"amount": str(amount), "supplier": ref.supplier.name},
    )
    return ref


@transaction.atomic
def reverse_supplier_refund(ref, user=None):
    """عكس استرداد من مورّد: عكس قيد القبض وخصم المبلغ من رصيد الخزينة."""
    if ref.status != ref.Status.POSTED:
        raise ValueError("لا يمكن عكس استرداد غير مرحّل.")
    if not ref.treasury_transaction_id or not ref.treasury_transaction.journal_entry_id:
        raise ValueError("الاسترداد بلا حركة خزينة/قيد.")
    # reverse_journal يردّ رصيد الخزينة في المعاملة نفسها.
    reverse_journal(ref.treasury_transaction.journal_entry, created_by=user)
    ref.status = ref.Status.REVERSED
    ref.save(update_fields=["status"])
    log_action(
        user=user,
        company=ref.company,
        action="reverse",
        resource_type="supplier_refund",
        object_id=ref.pk,
        label=ref.display_number,
        details={},
    )
    return ref


# ---------------------------------------------------------------------------
# 10) استلام خدمة من المورّد
# ---------------------------------------------------------------------------


def invoiced_quantities_for_order(order, exclude_invoice=None) -> dict:
    """الكميات المفوترة على بنود أمر شراء من فواتير مرحّلة {pol_id: كمية}.

    exclude_invoice: الفاتورة الجاري ترحيلها — لا تُحسب من المفوتر السابق.
    """
    from django.db.models import Sum

    from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine

    qs = PurchaseInvoiceLine.objects.filter(
        invoice__purchase_order=order,
        invoice__status=PurchaseInvoice.Status.POSTED,
        purchase_order_line__isnull=False,
    )
    if exclude_invoice is not None:
        qs = qs.exclude(invoice_id=exclude_invoice.pk)
    rows = qs.values("purchase_order_line_id").annotate(total=Sum("quantity"))
    return {row["purchase_order_line_id"]: row["total"] or Decimal("0") for row in rows}


def accepted_quantities_for_order(order) -> dict:
    """الكميات المستلَمة المعتمدة لكل بند أمر شراء {pol_id: كمية}."""
    from django.db.models import Sum

    rows = (
        PurchaseServiceAcceptance.objects.filter(purchase_order=order, status=PurchaseServiceAcceptance.Status.ACCEPTED)
        .values("lines__purchase_order_line_id")
        .annotate(total=Sum("lines__quantity_accepted"))
    )
    return {row["lines__purchase_order_line_id"]: row["total"] or Decimal("0") for row in rows}


@transaction.atomic
def accept_service_acceptance(acc: PurchaseServiceAcceptance, user=None):
    """اعتماد استلام خدمة: الكمية المستلَمة لكل بند لا تتجاوز المتبقي
    من بند أمر الشراء بعد الاستلامات المعتمدة السابقة."""
    # قفل صف الاستلام ثم أمر الشراء وبنوده (بترتيب ثابت) قبل حساب
    # الكميات المعتمدة، وإعادة فحص المتبقي تحت القفل: اعتمادان
    # متزامنان على نفس الأمر يتسلسلان فلا يتجاوز مجموع المعتمد
    # كمية الأمر، واعتماد المستند نفسه مرتين يُرفض بالحالة المقفلة.
    acc = PurchaseServiceAcceptance.objects.select_for_update().get(pk=acc.pk)
    if acc.status != acc.Status.DRAFT:
        raise ValueError("لا يمكن اعتماد استلام ليس في حالة مسودة.")
    # الترقيم عند أول خروج من المسودة (الاعتماد)، والاعتماد بتاريخ أقدم
    # من آخر استلام خارج من المسودة مرفوض.
    assert_not_before_last_numbered(
        acc.company,
        PurchaseServiceAcceptance,
        "acceptance_date",
        acc.acceptance_date,
        exclude_pk=acc.pk,
        label="استلام خدمة",
    )
    assign_number(acc, "service_acceptance_counter", _COUNTER_PREFIX[DocumentCounter.Kind.SERVICE_ACCEPTANCE])
    acc.save(update_fields=["number"])
    assert_not_self_approval(acc.company_id, acc.created_by_id, user)
    from purchasing.models import PurchaseOrder, PurchaseOrderLine

    order = PurchaseOrder.objects.select_for_update().get(pk=acc.purchase_order_id)
    # إعادة فحص المورد والفرع تحت القفل: الاعتماد مسار مستقل عن الـserializer
    # (خدمة/استدعاء مباشر)، واستلام مورد أو فرع آخر كان يُعتمد على أمر غيره.
    if acc.supplier_id != order.supplier_id:
        raise ValueError("مورد الاستلام لا يطابق مورد أمر الشراء — لا يُعتمد استلام على أمر غيره.")
    if order.branch_id is not None and acc.branch_id != order.branch_id:
        raise ValueError("فرع الاستلام لا يطابق فرع أمر الشراء — لا يُعتمد استلام على فرع غيره.")
    # حالة الأمر: لا استلام خدمة على أمر مسودة أو ملغي. الأمر المعتمد أو
    # المستلم جزئيًا هو ما يُستلم عليه (استلام جزئي متكرر مسموح).
    if order.status not in (
        PurchaseOrder.Status.APPROVED,
        PurchaseOrder.Status.PARTIAL,
        PurchaseOrder.Status.RECEIVED,
    ):
        raise ValueError(
            f"لا يُعتمد استلام خدمة على أمر شراء بحالة «{order.get_status_display()}» — الأمر يجب أن يكون معتمدًا."
        )
    acc.purchase_order = order
    locked_lines = {
        pol.pk: pol
        for pol in PurchaseOrderLine.objects.select_for_update()
        .filter(order=order)
        .select_related("product")
        .order_by("pk")
    }
    lines = list(acc.lines.all())
    if not lines:
        raise ValueError("الاستلام بلا بنود.")
    already = accepted_quantities_for_order(order)
    # تجميع بنود هذا الاستلام لكل بند أمر: سطران على نفس البند
    # يُفحص مجموعهما لا كلٌّ وحده.
    requested = {}
    for line in lines:
        if line.quantity_accepted <= 0:
            raise ValueError("الكمية المستلَمة يجب أن تكون أكبر من صفر.")
        requested[line.purchase_order_line_id] = requested.get(line.purchase_order_line_id, Decimal("0")) + Decimal(
            str(line.quantity_accepted)
        )
    for pol_id, quantity in requested.items():
        pol = locked_lines.get(pol_id)
        if pol is None:
            raise ValueError(f"بند أمر الشراء {pol_id} لا يتبع الأمر {order.display_number}.")
        remaining = pol.quantity - already.get(pol.pk, Decimal("0"))
        if quantity > remaining:
            raise ValueError(
                f"الكمية المستلَمة من {pol.product.name} ({quantity}) تتجاوز المتبقي من أمر الشراء ({remaining})."
            )
    acc.status = acc.Status.ACCEPTED
    acc.received_by = user
    acc.save(update_fields=["status", "received_by"])
    log_action(
        user=user,
        company=acc.company,
        action="approve",
        resource_type="service_acceptance",
        object_id=acc.pk,
        label=acc.display_number,
        details={"order": acc.purchase_order.number},
    )
    return acc


@transaction.atomic
def cancel_service_acceptance(acc: PurchaseServiceAcceptance, user=None, reason=""):
    """إلغاء استلام مسودة أو **عكس استلام معتمد**.

    الاستلام المعتمد كان لا يُلغى أبدًا: خطأ في كمية معتمدة يحجز كمية
    أمر الشراء بلا أي مسار إصلاح. الإلغاء يعيد الكمية المتاحة تلقائيًا
    (المعتمد يُحسب من الاستلامات المعتمدة فقط) ويُسجَّل بالسبب والفاعل.
    """
    acc = PurchaseServiceAcceptance.objects.select_for_update().get(pk=acc.pk)
    if acc.status == acc.Status.CANCELLED:
        raise ValueError("الاستلام ملغي بالفعل.")
    reason = str(reason or "").strip()
    if acc.status == acc.Status.ACCEPTED and not reason:
        raise ValueError("عكس استلام معتمد يحتاج سببًا مكتوبًا.")
    was_accepted = acc.status == acc.Status.ACCEPTED
    # عكس استلام **بعد فوترة بنوده** كان يمر: البوابة تُفحص عند الترحيل
    # فقط، فيبقى مفوتر مرحّل بلا استلام يغطيه ويصير دفعة لخدمة لم يُثبت
    # استلامها. المنع: المعتمد المتبقي بعد العكس يغطي المفوتر المرحّل.
    if was_accepted:
        from purchasing.models import PurchaseOrder

        order = PurchaseOrder.objects.select_for_update().get(pk=acc.purchase_order_id)
        invoiced = invoiced_quantities_for_order(order)
        accepted = accepted_quantities_for_order(order)
        this_acceptance = {}
        for line in acc.lines.all():
            key = line.purchase_order_line_id
            this_acceptance[key] = this_acceptance.get(key, Decimal("0")) + Decimal(str(line.quantity_accepted))
        for pol_id, quantity in this_acceptance.items():
            billed = invoiced.get(pol_id, Decimal("0"))
            after = accepted.get(pol_id, Decimal("0")) - quantity
            if billed and after < billed:
                raise ValueError(
                    f"لا يمكن عكس الاستلام {acc.display_number}: بنوده مفوترة فعلًا "
                    f"({billed} على البند {pol_id}). المتبقي بعد العكس ({after}) لا يغطي المفوتر — "
                    "أعكس فاتورة الخدمة أو أصلحها أولًا، ثم أعكس الاستلام."
                )
    acc.status = acc.Status.CANCELLED
    acc.save(update_fields=["status"])
    log_action(
        user=user,
        company=acc.company,
        action="reverse" if was_accepted else "cancel",
        resource_type="service_acceptance",
        object_id=acc.pk,
        label=acc.display_number,
        details={"reason": reason, "reversed": was_accepted},
    )
    return acc


def require_service_acceptance(invoice) -> None:
    """بوابة فاتورة الخدمة — تُستدعى من purchasing.post_purchase_invoice.

    إن لم يوجد أي استلام (عدا الملغي) على أمر الشراء فالأمر بضاعة
    عادي وتُرحَّل الفاتورة من غير بوابة. وإن وُجد استلام فيلزم استلام
    معتمد يغطي كمية كل بند فاتورة مرتبط ببند أمر شراء.
    """
    if not invoice.purchase_order_id:
        return
    order = invoice.purchase_order
    # البوابة تحسب **الاستلامات المعتمدة** فقط: استلام مسودة لم يثبت
    # استلام الخدمة، فحظره للفوترة كان يحجب فاتورة سليمة بسبب ورقة مسودة.
    acceptances = PurchaseServiceAcceptance.objects.filter(
        purchase_order=order, status=PurchaseServiceAcceptance.Status.ACCEPTED
    )
    if not acceptances.exists():
        return
    # البوابة لا تعتمد استلامًا لمورد أو فرع مختلف عن الأمر: الاعتماد في
    # هذه الحالة لا يثبت استلام الخدمة من المورّد المفوتر.
    for acc in acceptances:
        if acc.supplier_id != order.supplier_id:
            raise ValueError(
                f"استلام الخدمة {acc.display_number} لمورّد مختلف عن مورد أمر الشراء "
                f"{order.display_number} — لا يُعتمد لإغلاق بوابة الفاتورة."
            )
        if order.branch_id is not None and acc.branch_id != order.branch_id:
            raise ValueError(
                f"استلام الخدمة {acc.display_number} على فرع مختلف عن فرع أمر الشراء "
                f"{order.display_number} — لا يُعتمد لإغلاق بوابة الفاتورة."
            )
    accepted = accepted_quantities_for_order(order)
    # المفوتر سابقًا على بنود الأمر (فواتير مرحّلة أخرى): البوابة تقارن
    # الكمية التراكمية لا كمية الفاتورة وحدها (A6). خمسة مستلمة مقابل
    # فاتورتين كل منهما 5 كانتا تمرّان معًا فيصير المفوتر 10 على استلام 5.
    already_invoiced = invoiced_quantities_for_order(order, exclude_invoice=invoice)
    lines = list(invoice.lines.select_related("purchase_order_line__product").all())
    # بند فاتورة بلا ربط ببند أمر شراء كان يتخطى البوابة تمامًا: المقارنة
    # تمرّ على البنود المربوطة فقط، ففاتورة خدمة كاملة غير مربوطة تُرحَّل
    # بلا أي استلام معتمد (بند ٢/٧). على أمر له استلام خدمة معتمد الربط
    # إجباري: تُربط البنود بأمر الشراء أو لا تُرحَّل الفاتورة.
    unlinked = [line for line in lines if not line.purchase_order_line_id]
    if unlinked:
        raise ValueError(
            f"أمر الشراء {order.display_number} خدمة — كل بنود فاتورته يجب أن تُربط ببنود الأمر: "
            f"{len(unlinked)} بند بلا ربط يتخطى بوابة استلام الخدمة."
        )
    # بنود الفاتورة الحالية تُجمَّع على بند الأمر نفسه قبل المقارنة: بندان
    # 5+5 على بند واحد كان كلٌّ منهما يُقارن وحده بـ«5 مستلمة» فيمرّان
    # معًا وتُرحَّل فاتورة 1,000 مقابل خدمة مستلمة 500 (بند ٢/٧).
    current = {}
    for line in lines:
        if not line.purchase_order_line_id:
            continue
        current[line.purchase_order_line_id] = current.get(line.purchase_order_line_id, Decimal("0")) + Decimal(
            str(line.quantity)
        )
    for pol_id, quantity in current.items():
        pol = next(line.purchase_order_line for line in lines if line.purchase_order_line_id == pol_id)
        have = accepted.get(pol.pk, Decimal("0"))
        prior = already_invoiced.get(pol.pk, Decimal("0"))
        if have < prior + quantity:
            raise ValueError(
                f"أمر الشراء {order.display_number} خدمة — يلزم استلام معتمد "
                f"قبل ترحيل الفاتورة: المستلَم المعتمد من {pol.product.name} "
                f"({have}) أقل من المفوتر كاملًا ({prior + quantity}"
                + (f" = {prior} مفوترة سابقًا + {quantity} هذه الفاتورة)." if prior else ").")
            )
