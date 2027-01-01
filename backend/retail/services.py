"""خدمات التجزئة: ترحيل فواتير وعكسها ونقطة بيع ومرتجعات وتحويلات وتسويات.

كل القيود تمر عبر post_journal. تكلفة البضاعة من محرك التكلفة (costing.py)
حسب طريقة كل منتج (FIFO / متوسط متحرك / معيارية) — لا من سعر شراء ثابت.
"""

import datetime
import hashlib
import json
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django.db import IntegrityError, transaction
from django.db.models import DecimalField, ExpressionWrapper, F
from django.db.models import Q as models_Q
from django.db.models import Sum as models_Sum
from django.utils import timezone

from accounting.services import (
    customer_advance_account,
    bank_income_account,
    inventory_account,
    EFFECTIVE_STATUSES,
    REVERSAL_BEFORE_ORIGINAL_CLAMP,
    NegativeTreasuryConfirmationRequired,
    customer_control_account,
    default_revenue_account,
    delivered_not_invoiced_account,
    effective_linked_journal_q,
    documents_active_as_of,
    entry_active_as_of,
    get_or_create_account,
    inter_branch_clearing_account,
    journal_reversal_flips,
    linked_account,
    post_journal,
    price_variance_account,
    resolve_tree_account,
    reverse_journal,
    reversal_document_date,
    stock_count_variance_account,
    treasury_entry,
    treasury_journal_is_effective,
    unrealized_fx_gain_account,
    unrealized_fx_loss_account,
    vat_account,
    wht_receivable_account,
)
from audit.services import log_action, log_model_change
from core.confirmations import negative_treasury_confirmed
from core.models import Branch
from core.dates_ar import fmt_date_ar
from core.permissions import assert_document_branch
from core.numbering import assign_number, assert_not_before_last_numbered, claim_manual_number, display_number
from core.services import assert_not_self_approval, next_number
from core.validation import MAX_LINE_TAX_RATE

from .tracking import serial_units


from .costing import (
    _NO_WAREHOUSE,
    allocate_breakdown,
    allocate_by_ratio,
    apply_nrv_write_down,
    consume_stock_at_cost,
    consume_stock_detail,
    consume_stock_layers,
    current_unit_cost,
    fifo_cost_for_quantity,
    historical_sale_unit_cost,
    log_stock_movement,
    receive_stock,
    resolve_cost_method,
    restore_nrv_write_down,
    assert_stock_not_restored,
    restore_stock,
    restore_stock_layers,
    subtract_breakdowns,
    transfer_stock,
)
from .accounts import ProductAccountResolver, distribute_total
from .payment_guards import PaymentLineError, payment_method_account_error
from .models import (
    CustomerAdvance,
    CustomerAdvanceAllocation,
    CustomerAdvanceRecognition,
    CustomerAdvanceRefund,
    CustomerAdvanceScheduleLine,
    CustomerReceipt,
    DeliveryNote,
    InventoryValuationAssessment,
    InvoiceLineSerial,
    PosSession,
    Product,
    ProductExchange,
    ProductExchangeLine,
    ProductBatch,
    ProductSerial,
    ReceiptAllocation,
    SalesInvoice,
    SalesInvoiceAdjustment,
    SalesInvoiceAdjustmentItem,
    SalesInvoiceLine,
    SalesOrder,
    SalesOrderLine,
    SalesPayment,
    SalesQuotation,
    SalesReturn,
    OpeningStock,
    SalesReturnLine,
    Stock,
    StockAdjustment,
    StockCostLayer,
    StockCountLine,
    StockCountSession,
    StockMovement,
    StockTransfer,
    StockTransferLine,
    StockTransferReceipt,
    StockTransferReceiptLine,
)
from core.clock import today as clock_today

CENT = Decimal("0.01")


# حارس سبب الخصم: الطول وحده كان يمرر «abc» و«خ خ خ» و«test» كسبب مكتوب،
# فيسقط الغرض التدقيقي (ليه الخصم ده) وتبقى الصلاحية شكلية. الحدود هنا
# مقصودة معقولة لا مشددة: ٥ أحرف بعد التشذيب، ٣ حروف مختلفة على الأقل،
# وبلا كلمات حشو شائعة.
OVERRIDE_REASON_MIN_CHARS = 5
OVERRIDE_REASON_MIN_DISTINCT = 3
OVERRIDE_REASON_FILLER = frozenset(
    {
        "test",
        "testing",
        "aaa",
        "xxx",
        "asd",
        "qwe",
        "ok",
        "okay",
        "خصم",
        "خصومات",
        "سبب",
        "لا",
        "تجربة",
        "تجريبي",
        "س",
    }
)


def validate_override_reason(reason, label="تعديل السعر أو الخصم في نقطة البيع"):
    """يتحقق أن السبب سببٌ فعلًا ويعيده مشذّبًا، أو يرفع رسالة عربية واضحة.

    الشروط: ٥ أحرف على الأقل بعد التشذيب، ٣ حروف مختلفة على الأقل (فلا
    يمر «خ خ خ» أو «ااااا»)، وكلمة واحدة على الأقل ليست حشوًا (فلا يمر
    «test test» أو «خصم»). الرسالة تسمّي الشرط الناقص ليصحح المستخدم بنفسه.
    """
    text = str(reason or "").strip()
    if len(text) < OVERRIDE_REASON_MIN_CHARS:
        raise ValueError(f"{label} يحتاج سببًا مكتوبًا ({OVERRIDE_REASON_MIN_CHARS} أحرف على الأقل) يُسجَّل في سجل التدقيق.")
    distinct = {char for char in text if not char.isspace()}
    if len(distinct) < OVERRIDE_REASON_MIN_DISTINCT:
        raise ValueError(
            f"سبب {label} غير مقبول: {OVERRIDE_REASON_MIN_DISTINCT} حروف مختلفة على الأقل — "
            "اكتب السبب الحقيقي (مثل: «عميل دائم» أو «بضاعة تالفة»)."
        )
    words = [word for word in str(text).lower().replace("،", " ").replace(",", " ").split() if word]
    meaningful = [word for word in words if word not in OVERRIDE_REASON_FILLER and len(set(word)) >= 2]
    if not meaningful:
        raise ValueError(f"سبب {label} كله كلمات حشو — اكتب السبب الحقيقي (مثل: «عميل دائم» أو «بضاعة تالفة»).")
    return text


def _posted_return_lines_for_invoices(invoice_ids):
    return SalesReturnLine.objects.filter(sales_return__status=SalesReturn.Status.POSTED).filter(
        models_Q(sales_return__sales_invoice_id__in=invoice_ids)
        | models_Q(sales_return__sales_invoice__isnull=True, invoice_line__invoice_id__in=invoice_ids)
    )


def remaining_sales_return_line_quantities(invoices):
    """Available quantity per invoice line, regardless of the returns list filters."""
    posted = [invoice for invoice in invoices if invoice.status == SalesInvoice.Status.POSTED]
    if not posted:
        return {}
    linked, legacy = {}, {}
    zero = Decimal("0")
    records = (
        _posted_return_lines_for_invoices([inv.pk for inv in posted])
        .filter(sales_return__company_id=posted[0].company_id)
        .values("product_id", "invoice_line_id", "invoice_line__invoice_id", "sales_return__sales_invoice_id")
        .annotate(total=models_Sum("quantity"))
    )
    for record in records:
        if record["invoice_line_id"]:
            line_id = record["invoice_line_id"]
            linked[line_id] = linked.get(line_id, zero) + record["total"]
        else:
            key = (record["sales_return__sales_invoice_id"], record["product_id"])
            legacy[key] = legacy.get(key, zero) + record["total"]
    # بنود الخدمة تُردّ بالمال لا بالوحدات (سقف الترحيل قيمة — M-094)،
    # فحساب المتبقي لها بالكمية كان يعطي صفرًا بعد أول مرتجع جزئي ويوهم
    # المستخدم أن البند استُنفد بينما الترحيل يقبل الباقي. المتبقي لها
    # كميتها الكاملة ما دامت قيمة المرتجعات المرحّلة أقل من قيمة البند.
    service_value = {}
    value_records = (
        _posted_return_lines_for_invoices([inv.pk for inv in posted])
        .filter(sales_return__company_id=posted[0].company_id, invoice_line__isnull=False)
        .values("invoice_line_id")
        .annotate(
            total=models_Sum(
                ExpressionWrapper(
                    F("quantity") * F("unit_price"), output_field=DecimalField(max_digits=18, decimal_places=4)
                )
            )
        )
    )
    for record in value_records:
        service_value[record["invoice_line_id"]] = record["total"] or zero
    remaining = {}
    for invoice in posted:
        # القديم قد يربط الفاتورة والصنف فقط، بلا سطر أو تشغيلة. اخصم تلك
        # الكمية مرة واحدة من المتبقي للصنف، على أقدم سطر أولًا.
        for line in sorted(invoice.lines.all(), key=lambda line: line.pk):
            if line.product.is_service:
                line_value = Decimal(str(line.quantity)) * Decimal(str(line.unit_price or 0))
                returned_value = service_value.get(line.pk, zero)
                remaining[line.pk] = zero if line_value and returned_value >= line_value else line.quantity
                continue
            available = max(zero, line.quantity - linked.get(line.pk, zero))
            key = (invoice.pk, line.product_id)
            subtract = min(available, legacy.get(key, zero))
            legacy[key] = legacy.get(key, zero) - subtract
            remaining[line.pk] = available - subtract
    return remaining


def _movement_warehouse(company, product, source_type, source_id, kind=None):
    """مخزن حركة سابقة (لعكس/مرتجع يعيد إلى نفس المخزن الذي صُرف منه).

    يعيد كائن المخزن أو None (حركة قديمة بلا مخزن — فيُحلّ إلى الافتراضي
    عند الاستخدام).
    """
    qs = StockMovement.objects.filter(
        company=company,
        product=product,
        source_type=source_type,
        source_id=str(source_id),
    )
    if kind is not None:
        qs = qs.filter(kind=kind)
    mv = qs.order_by("-created_at", "-id").first()
    return mv.warehouse if mv is not None else None


def _next_number(company, counter_field: str, prefix: str) -> str:
    """ترقيم عبر عدّاد Sequence المركزي (قفل صف النوع وحده)."""
    return next_number(company, counter_field, prefix)


# حقول سجل التدقيق لدورة الجرد والتسويات: الرأس هنا، والكميات قبل/بعد
# وسبب الفرق في تفاصيل الحدث (details).
_STOCK_ADJUSTMENT_AUDIT_FIELDS = (
    "branch",
    "kind",
    "number",
    "adjustment_date",
    "status",
    "journal_entry",
)
_STOCK_COUNT_AUDIT_FIELDS = (
    "branch",
    "number",
    "count_date",
    "status",
    "adjustment",
)


def _count_lines_audit(session) -> list:
    """بنود الجرد كما تظهر في سجل التدقيق: دفتري، معدود، الفرق."""
    rows = []
    for line in session.lines.select_related("product", "batch").all():
        counted = line.counted_quantity
        rows.append(
            {
                "product": line.product.name,
                "batch": line.batch.batch_number if line.batch_id else "",
                "book_quantity": str(line.system_quantity),
                "counted_quantity": "" if counted is None else str(counted),
                "difference": "" if counted is None else str(counted - line.system_quantity),
            }
        )
    return rows


def _allocate_discount(totals, subtotal, discount_total):
    """توزيع خصم المستند على البنود بنسبة إجمالي كل بند، بلا فقد قرش.

    التقريب النصفي لكل حصة على حدة يترك فرقًا بين مجموع الحصص والخصم؛
    الفرق (بالسنت) يُضاف/يُخصم من البنود الأكبر أولًا حتى يتطابق المجموع.
    """
    if subtotal <= 0 or not totals:
        return [Decimal("0")] * len(totals)
    raw = [discount_total * total / subtotal for total in totals]
    shares = [value.quantize(CENT, rounding=ROUND_HALF_UP) for value in raw]
    diff = discount_total - sum(shares, Decimal("0"))
    if diff != 0:
        # الأكبر أولًا: فرق قرش لا يغيّر نسبة بند صغير تغييرًا ملموسًا.
        order = sorted(range(len(totals)), key=lambda i: totals[i], reverse=True)
        step = CENT if diff > 0 else -CENT
        index = 0
        while diff != 0 and index < len(order) * 1000:
            target = order[index % len(order)]
            if shares[target] + step >= 0:
                shares[target] += step
                diff -= step
            index += 1
    return shares


def compute_doc_totals(lines, invoice_discount=Decimal("0")):
    """إجماليات مستند من بنوده (بعد خصم البنود).

    الخصم على مستوى المستند يوزَّع على البنود بنسبة كل بند من الإجمالي،
    والضريبة تُحسب على صافي كل بند بعد حصته من الخصم.
    يعيد (subtotal, discount_total, tax_total, total).

    دلالة الحقول موحدة في كل مستندات البيع (فاتورة/مرتجع/أمر/عرض):
    subtotal = مجموع إجماليات البنود بعد خصم البند وقبل خصم المستند،
    discount_total = خصم المستند وحده، وخصم البنود يُقرأ من
    line_discount_total(document).
    """
    subtotal = Decimal("0")
    for line in lines:
        subtotal += line.line_total or Decimal("0")
    subtotal = subtotal.quantize(CENT, rounding=ROUND_HALF_UP)
    discount_total = Decimal(str(invoice_discount or "0")).quantize(CENT, rounding=ROUND_HALF_UP)
    if discount_total < 0:
        raise ValueError("الخصم لا يمكن أن يكون سالبًا.")
    if discount_total > subtotal:
        raise ValueError("خصم المستند أكبر من إجمالي البنود.")
    # حصص الخصم توزَّع بأكبر البواقي: مجموع الحصص = خصم المستند بالضبط.
    # تقريب حصة كل بند على حدة كان يُسقط/يزيد قرشًا (20/20 بخصم 0.05:
    # حصة كل بند 0.025 صارت 0.03 فصار مجموع الحصص 0.06 لا 0.05)، فينحرف
    # أساس الضريبة لكل بند عن نسبته الحقيقية (18.60 بدل 18.67 في بند
    # واحد كبير) وتختلف ضريبة البند قرشًا عن الصحيح.
    shares = _allocate_discount(
        [line.line_total or Decimal("0") for line in lines],
        subtotal,
        discount_total,
    )
    tax_total = Decimal("0")
    for line, share in zip(lines, shares):
        base = (line.line_total or Decimal("0")) - share
        tax_total += (base * line.tax_rate / Decimal("100")).quantize(CENT, rounding=ROUND_HALF_UP)
    net = subtotal - discount_total
    return (
        subtotal,
        discount_total,
        tax_total.quantize(CENT, rounding=ROUND_HALF_UP),
        (net + tax_total).quantize(CENT, rounding=ROUND_HALF_UP),
    )


def _invoice_posted_rate(invoice: SalesInvoice) -> Decimal | None:
    """سعر الصرف الذي رُحّلت به الفاتورة، مقروءًا من قيدها لا من حقلها.

    `exchange_rate` على الفاتورة حقل قابل للتعديل بعد الترحيل (تحديث سعر
    العملة، تصحيح يدوي)، وقراءته لاحقًا عند المرتجع أو التسوية تُقيّم
    المستند بسعر لم يُقيَّد به البيع فينفصل المستند عن الدليل. سطر المدينين
    (1100) في قيد الفاتورة يحمل المبلغين بالأساسي والأجنبي معًا، فنسبتهما
    هي السعر المرحّل نفسه — بلا اعتماد على أي حقل متغيّر.
    """
    entry = invoice.journal_entry if invoice.journal_entry_id else None
    if entry is None:
        return None
    line = entry.lines.filter(account=customer_control_account(invoice.company)).first()
    if line is None:
        return None
    base = (line.debit or Decimal("0")) - (line.credit or Decimal("0"))
    foreign = (line.debit_fc or Decimal("0")) - (line.credit_fc or Decimal("0"))
    if base <= 0 or foreign <= 0:
        return None
    return (base / foreign).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)


def _invoice_exchange_rate(invoice: SalesInvoice) -> Decimal:
    """سعر تحويل مبالغ الفاتورة (ومنها بنود الإضافة/الخصم) للأساسي.

    بعد الترحيل يُقرأ السعر من القيد (السعر الذي قُيّدت به فعلًا)؛ قبله من
    حقل الفاتورة.
    """
    if invoice.currency_id is None or invoice.currency_id == invoice.company.currency_id:
        return Decimal("1")
    return _invoice_posted_rate(invoice) or Decimal(str(invoice.exchange_rate or "1"))


def _converted_adjustment_total(adjustments, attr: str, rate: Decimal) -> Decimal:
    """مجموع بنود بعملة الفاتورة بعد تحويل كل بند للأساسي (تقريب لكل بند
    ليطابق سطور القيد بندًا بندًا)."""
    return sum(
        ((getattr(a, attr) * rate).quantize(CENT, rounding=ROUND_HALF_UP) for a in adjustments),
        Decimal("0"),
    )


def compute_invoice_totals(invoice: SalesInvoice) -> SalesInvoice:
    """حساب إجماليات الفاتورة من بنودها (خصومات + ضريبة).

    بنود الفاتورة بعملتها: الخصم المدخل (discount_total_fc) والبنود
    بعملة الفاتورة؛ الإجماليات *_fc بالعملة الأصلية، والإجماليات
    (subtotal/discount_total/tax_total/total) بالعملة الأساسية بعد
    التحويل بسعر صرف الفاتورة — فالدفاتر والتقارير بالأساسي دائمًا.
    """
    subtotal_fc, discount_fc, tax_fc, total_fc = compute_doc_totals(invoice.lines.all(), invoice.discount_total_fc)
    from currency.services import split_invoice_totals

    split = split_invoice_totals(
        invoice.company, invoice.currency, invoice.exchange_rate, subtotal_fc, discount_fc, tax_fc, total_fc
    )
    # إضافات/خصومات مرنة لكل عميل: مبالغها بعملة الفاتورة، قبل
    # الضريبة، وضريبتها بحسب نسبة كل بند. تدخل *_fc كما هي،
    # والإجماليات الأساسية بعد التحويل بسعر صرف الفاتورة.
    adjustments = list(invoice.transport_adjustments.all()) + list(invoice.adjustments.all()) if invoice.pk else []
    adj_signed = sum((a.signed_amount for a in adjustments), Decimal("0"))
    adj_tax = sum((a.signed_tax for a in adjustments), Decimal("0"))
    rate = split["exchange_rate"]
    adj_signed_base = _converted_adjustment_total(adjustments, "signed_amount", rate)
    adj_tax_base = _converted_adjustment_total(adjustments, "signed_tax", rate)
    invoice.subtotal = split["subtotal"] + adj_signed_base
    invoice.discount_total = split["discount_total"]
    # الجزء القادم من قائمة الأسعار بعملة الفاتورة يُحوَّل للعملة الأساسية
    # بنفس سعر صرف الفاتورة — مثل بقية الإجماليات.
    invoice.price_list_discount = (Decimal(str(invoice.price_list_discount_fc or 0)) * rate).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    invoice.tax_total = split["tax_total"] + adj_tax_base
    invoice.total = invoice.subtotal - invoice.discount_total + invoice.tax_total
    invoice.subtotal_fc = split["subtotal_fc"] + adj_signed
    invoice.discount_total_fc = split["discount_total_fc"]
    invoice.tax_total_fc = split["tax_total_fc"] + adj_tax
    invoice.total_fc = invoice.subtotal_fc - invoice.discount_total_fc + invoice.tax_total_fc
    # خصم المنبع: نسبة على الصافي قبل الضريبة بعملة الفاتورة.
    from currency.services import compute_wht_amounts

    wht_fc, wht_base = compute_wht_amounts(
        subtotal_fc + adj_signed - discount_fc, invoice.wht_rate, invoice.exchange_rate
    )
    invoice.wht_amount_fc = wht_fc
    invoice.wht_amount = wht_base
    return invoice


def apply_sales_invoice_adjustments(invoice, adjustments=None):
    """تطبيق بنود العميل المرنة على مسودة بيع/خدمة كلقطات.

    None = الافتراضية النشطة، قائمة صريحة = المحدد فقط، فارغة = بلا بنود.
    النسبة من إجمالي البنود بعد خصم المستند وقبل الضريبة والبنود المرنة.
    """
    if invoice.status not in (SalesInvoice.Status.DRAFT, SalesInvoice.Status.REJECTED):
        raise ValueError("لا يمكن تعديل بنود فاتورة غير مسودة.")
    gross = sum((line.line_total or Decimal("0") for line in invoice.lines.all()), Decimal("0"))
    gross -= invoice.discount_total_fc or Decimal("0")
    if adjustments is None:
        if invoice.customer_id is None:
            invoice.adjustments.all().delete()
            return []
        items = list(
            SalesInvoiceAdjustmentItem.objects.filter(
                company=invoice.company,
                customer_id=invoice.customer_id,
                is_active=True,
                apply_by_default=True,
                account__company=invoice.company,
                account__is_active=True,
            ).order_by("sort_order", "id")
        )
        chosen = [(item, None) for item in items]
    else:
        if not isinstance(adjustments, (list, tuple)):
            raise ValueError("بنود الإضافة والخصم يجب أن تكون قائمة.")
        chosen, seen = [], set()
        for entry in adjustments:
            item_id = entry.get("item") if isinstance(entry, dict) else entry
            if item_id in seen:
                raise ValueError("بند مكرر في الفاتورة.")
            seen.add(item_id)
            item = SalesInvoiceAdjustmentItem.objects.filter(
                pk=item_id,
                company=invoice.company,
                customer_id=invoice.customer_id,
                is_active=True,
                account__company=invoice.company,
                account__is_active=True,
            ).first()
            if item is None:
                raise ValueError("بند لا يخص عميل الفاتورة أو حسابه تابع لشركة أخرى أو غير نشط.")
            chosen.append((item, entry.get("amount") if isinstance(entry, dict) else None))
    prepared = []
    for item, override in chosen:
        if override is not None:
            if isinstance(override, bool):
                raise ValueError("مبلغ البند غير صالح — أدخل رقمًا.")
            try:
                amount = Decimal(str(override)).quantize(CENT, rounding=ROUND_HALF_UP)
            except (InvalidOperation, ValueError, TypeError) as exc:
                raise ValueError("مبلغ البند غير صالح — أدخل رقمًا.") from exc
            if not amount.is_finite():
                raise ValueError("مبلغ البند غير صالح — أدخل رقمًا.")
        elif item.calc_type == SalesInvoiceAdjustmentItem.CalcType.PERCENT:
            amount = (gross * item.value / Decimal("100")).quantize(CENT, rounding=ROUND_HALF_UP)
        else:
            # مبلغ التعريف الثابت بالعملة الأساسية؛ لقطة الفاتورة
            # بعملتها، فيُقسم على سعر الصرف (لا يُضرب فيه).
            amount = (item.value / _invoice_exchange_rate(invoice)).quantize(CENT, rounding=ROUND_HALF_UP)
        if amount < 0:
            raise ValueError("مبلغ البند لا يكون سالبًا.")
        prepared.append((item, amount))
    invoice.adjustments.all().delete()
    return [
        SalesInvoiceAdjustment.objects.create(
            invoice=invoice,
            item=item,
            name=item.name,
            kind=item.kind,
            amount=amount,
            calc_type=item.calc_type,
            value=item.value,
            account=item.account,
            tax_rate=item.tax_rate,
            return_policy=item.return_policy,
        )
        for item, amount in prepared
    ]


def sales_return_net_amount(sales_return) -> Decimal:
    """صافي أثر المرتجع على ذمة العميل (1100): إجماليه ناقص جزء
    خصم المنبع المعكوس على 1140 — مرآة refund_total في
    post_sales_return و_return_net في partner_statement. خصم
    الإجمالي من مستحق فاتورة صافي خصم المنبع كان يخصم جزء الخصم
    مرتين، فتقل الأعمار والمستحق عن 1100 بمقدار خصم منبع المرتجع."""
    invoice = sales_return.sales_invoice if sales_return.sales_invoice_id else None
    rate = (invoice.wht_rate or Decimal("0")) if invoice is not None else Decimal("0")
    if rate > 0:
        net_sales = sales_return.subtotal - (sales_return.discount_total or Decimal("0"))
        wht_return = (net_sales * rate / Decimal("100")).quantize(CENT, rounding=ROUND_HALF_UP)
        return (sales_return.total - wht_return).quantize(CENT, rounding=ROUND_HALF_UP)
    return sales_return.total


def sales_return_ar_amount(sales_return) -> Decimal:
    """نصيب المرتجع من 1100: صافيه ناقص الجزء المردود نقدًا.

    المرتجع برد نقدًا من الخزينة لا يمس الذمة إلا بما لم يُحصّل: السقف
    هو المحصّل فعلًا على الفاتورة الأصلية، والباقي رصيد مدين يخفّض 1100.
    المستندات القديمة (refund_cash_amount = NULL) كل ردّها نقدي كما كانت،
    ومرتجع بلا حساب خزينة يخصم كله من 1100.
    """
    net = sales_return_net_amount(sales_return)
    # النصيب المخزَّن وقت الترحيل هو الحكم حتى بلا خزينة: إشعار دائن
    # على فاتورة مسدّدة يحوّل ما زاد عن ذمتها إلى مقدمة عميل (2140)،
    # فلا يخصم من 1100 إلا الجزء الذي كان مستحقًا فعلًا. المرتجعات
    # القديمة بلا قيمة مخزَّنة تبقى على سلوكها (كله على الذمة).
    stored = sales_return.refund_ar_amount
    invoice = sales_return.sales_invoice if sales_return.sales_invoice_id else None
    foreign = (
        invoice is not None
        and invoice.currency_id is not None
        and invoice.currency_id != sales_return.company.currency_id
    )
    if foreign:
        # مستهلكو هذه الدالة يخصمونها من المستحق بالأساس الأصلي، بينما
        # refund_ar_amount المخزَّن لمرتجع أجنبي هو نصيب الذمة بالقيمة
        # الدفترية (بعد نصيبه من إعادة التقييم). خصم الدفتري من الأصلي
        # ثم خصم نصيب إعادة التقييم مرة ثانية في _carrying_from_parts
        # كان يصغّر المتبقي الأجنبي عن المسدد فعلًا. الأصلي هنا هو صافي
        # المرتجع بسعر الفاتورة؛ ونصيب إعادة التقييم يخرج وحده عبر
        # _sales_returned_revaluation_portion. الاستثناءان:
        # - إشعار دائن على فاتورة مسدّدة بالكامل: لا دائن على 1100
        #   أصلًا (المخزَّن صفر والزائد مقدمة 2140) فلا خصم من المستحق.
        # - رد نقدي من خزينة: الجزء الذي أقفل ذمة محصّلة (مدين 1100 في
        #   القيد) لا يُخصم من المستحق الأصلي مرة ثانية.
        if sales_return.treasury_account_id is None:
            if stored is not None and Decimal(stored) == 0:
                return Decimal("0")
            return net
        cash = sales_return.refund_cash_amount
        if cash is None:
            return Decimal("0")
        if stored is not None and sales_return.journal_entry_id:
            from django.db.models import Sum

            from accounting.models import JournalLine

            ar_credit = JournalLine.objects.filter(
                entry_id=sales_return.journal_entry_id,
                account=customer_control_account(sales_return.company),
            ).aggregate(total=Sum("credit"))["total"] or Decimal("0")
            settle_ar = Decimal(ar_credit) - Decimal(stored)
            return (net - settle_ar).quantize(CENT, rounding=ROUND_HALF_UP)
        return (net - cash).quantize(CENT, rounding=ROUND_HALF_UP)
    if stored is not None:
        return Decimal(stored).quantize(CENT, rounding=ROUND_HALF_UP)
    if sales_return.treasury_account_id is None:
        return net
    cash = sales_return.refund_cash_amount
    if cash is None:
        return Decimal("0")
    return (net - cash).quantize(CENT, rounding=ROUND_HALF_UP)


def _sales_return_cash_collected(company, sales_return) -> Decimal:
    """النقد المحصَّل فعلًا على الفاتورة الأصلية ناقص ما رُدّ نقدًا قبلها.

    "محصّل" = الدفعات المباشرة + تخصيصات الإيصالات + تخصيصات الدفعات
    المقدمة، بسقف مستحق الفاتورة الأصلي (صافي خصم المنبع). بلا هذا
    السقف كان رد فاتورة آجلة لم تُحصّل يخرج نقدًا ويترك 1100 مدينًا
    بالثمن كاملًا.
    """
    from django.db.models import F, Sum
    from django.db.models.functions import Coalesce

    invoice = sales_return.sales_invoice if sales_return.sales_invoice_id else None
    if invoice is None:
        return Decimal("0")
    owed = (invoice.total - (invoice.wht_amount or Decimal("0"))).quantize(CENT, rounding=ROUND_HALF_UP)
    # النقدي وحده يحدّ الرد النقدي: فاتورة مختلطة (400 نقدي + 600 بنك) كان
    # سقفها 1000 فيُرد كاملها نقدًا من الدرج مقابل تحصيل بنكي — نقد خرج ولم
    # يدخل. البنك يرد على حسابه لا من درج الوردية.
    direct = SalesPayment.objects.filter(invoice=invoice, treasury_account__kind="CASH").aggregate(total=Sum("amount"))[
        "total"
    ] or Decimal("0")
    stored = ReceiptAllocation.objects.filter(invoice=invoice, receipt__treasury_account__kind="CASH").filter(
        effective_linked_journal_q("receipt__treasury_transaction__journal_entry")
    ).aggregate(total=Sum(Coalesce(F("settled_base"), F("amount"))))["total"] or Decimal("0")
    advances = CustomerAdvanceAllocation.objects.filter(invoice=invoice, advance__treasury_account__kind="CASH").filter(
        effective_linked_journal_q("journal_entry")
    ).aggregate(total=Sum(Coalesce(F("settled_base"), F("amount"))))["total"] or Decimal("0")
    collected = min(owed, direct + stored + advances)
    # ردود نقدية سابقة على نفس الفاتورة تستهلك السقف (وإلا تكرر الرد).
    already_refunded = SalesReturn.objects.filter(
        company=company,
        sales_invoice=invoice,
        status=SalesReturn.Status.POSTED,
        treasury_account__isnull=False,
        refund_cash_amount__isnull=False,
    ).exclude(pk=sales_return.pk).aggregate(total=Sum("refund_cash_amount"))["total"] or Decimal("0")
    return max(Decimal("0"), (collected - already_refunded)).quantize(CENT, rounding=ROUND_HALF_UP)


def _sales_returned_revaluation_portion(invoice, as_of_date=None) -> Decimal:
    """نصيب مرتجعات فاتورة بيع أجنبية من فروق إعادة التقييم التي خرجت معها.

    كل مرتجع مرحّل خفّض 1100 بقيمته الدفترية (دائن 1100 في قيده)، لا
    بصافي المرتجع الأصلي؛ الفرق بينهما هو نصيبه من فروق إعادة التقييم،
    وقد خرج مع المرتجع فلا يبقى في القيمة الدفترية للمتبقي ولا يُحسب
    مرة ثانية في إعادة التقييم التالية. مرتجع معكوس يُستبعد (حالته
    REVERSED أو قيده غير مرحّل). as_of_date اختياري: مرتجعات حتى ذلك
    التاريخ فقط.
    """
    from django.db.models import Sum

    from accounting.models import JournalEntry, JournalLine

    if invoice.currency_id is None or invoice.currency_id == invoice.company.currency_id:
        return Decimal("0")
    returns = SalesReturn.objects.filter(
        company=invoice.company,
        # بالمعرّف لا بالكائن: تقرير الأعمار يمرّر صفًّا خفيفًا (بلا موديل)
        # والقيمة نفسها في الحالتين.
        sales_invoice_id=invoice.pk,
        status=SalesReturn.Status.POSTED,
        journal_entry__status=JournalEntry.Status.POSTED,
    )
    if as_of_date is not None:
        returns = returns.filter(return_date__lte=as_of_date)
    total = Decimal("0")
    for sales_return in returns:
        ar_credit = JournalLine.objects.filter(
            entry=sales_return.journal_entry, account=customer_control_account(sales_return.company)
        ).aggregate(total=Sum("credit"))["total"] or Decimal("0")
        if ar_credit <= 0:
            continue
        total += (ar_credit - sales_return_net_amount(sales_return)).quantize(CENT, rounding=ROUND_HALF_UP)
    return total


def _customer_refunds_by_receipt(company, *, customer=None, customer_ids=None, as_of_date=None, branch=None):
    """مبالغ الاسترداد النقدي للعميل المرحّلة، مجمّعة على إيصال التحصيل.

    {(customer_id, receipt_id): مبلغ} — الاسترداد يعيد فتح ما سدده إيصاله
    (A4): قيده مدين 1100، فبلا إدخاله في المستحق والأعمار يبقى المستحق
    الفرعي أقل من رصيد 1100 بمقدار الاستردادات المرحّلة.
    """
    from collections import defaultdict

    from procurement.models import CustomerRefund

    qs = CustomerRefund.objects.filter(company=company)
    if customer is not None:
        qs = qs.filter(customer=customer)
    if customer_ids is not None:
        qs = qs.filter(customer_id__in=customer_ids)
    if branch is not None:
        qs = qs.filter(branch=branch)
    out = defaultdict(Decimal)
    if as_of_date is None:
        for customer_id, receipt_id, amount in (
            qs.filter(status=CustomerRefund.Status.POSTED)
            .filter(effective_linked_journal_q("treasury_transaction__journal_entry"))
            .values_list("customer_id", "receipt_id", "amount")
        ):
            out[(customer_id, receipt_id)] += amount
        return out
    # بند ١٨٢: استرداد عُكس لاحقًا كان يسقط من كل التواريخ، فيُعاد فتح
    # ما سدده إيصاله في تقرير تاريخي يسبق العكس. فعّال حتى تاريخ عكسه.
    candidates = list(
        qs.filter(
            status__in=(CustomerRefund.Status.POSTED, CustomerRefund.Status.REVERSED),
            refund_date__lte=as_of_date,
        )
        .filter(
            models_Q(treasury_transaction__isnull=True)
            | models_Q(treasury_transaction__journal_entry__isnull=True)
            | models_Q(treasury_transaction__journal_entry__status__in=EFFECTIVE_STATUSES)
        )
        .select_related("treasury_transaction__journal_entry")
    )
    flips = journal_reversal_flips(
        [ref.treasury_transaction.journal_entry_id if ref.treasury_transaction_id else None for ref in candidates]
    )
    for ref in candidates:
        entry_id = ref.treasury_transaction.journal_entry_id if ref.treasury_transaction_id else None
        if not entry_active_as_of(
            entry_id,
            flips,
            as_of_date,
            entry_status=(
                ref.treasury_transaction.journal_entry.status
                if ref.treasury_transaction_id and ref.treasury_transaction.journal_entry_id
                else None
            ),
        ):
            continue
        out[(ref.customer_id, ref.receipt_id)] += ref.amount
    return out


def _active_receipt_ids_as_of(company, *, as_of_date, customer_id=None, customer_ids=None, branch=None):
    """معرّفات إيصالات التحصيل الفعّالة حتى تاريخ — بالحركة المؤرخة لا بالحالة.

    القاعدة نفسها في `accounting.services.documents_active_as_of` (تُستعمل
    هنا وفي خريطة المشتريات): عكس الإيصال ينقل حالته إلى REVERSED ويعكس
    قيده بتاريخ، فتقرير تاريخ يسبق العكس يجب أن يظل يرى الإيصال — وإلا ظهر
    فائض سداد وهمي بمبلغه. هذا الغلاف للاستعلام فقط.
    """
    qs = CustomerReceipt.objects.filter(company=company).select_related("treasury_transaction__journal_entry")
    if customer_id is not None:
        qs = qs.filter(customer_id=customer_id)
    if customer_ids is not None:
        qs = qs.filter(customer_id__in=customer_ids)
    if branch is not None:
        qs = qs.filter(branch=branch)
    candidates = list(
        qs.filter(
            status__in=(CustomerReceipt.Status.POSTED, CustomerReceipt.Status.REVERSED),
            receipt_date__lte=as_of_date,
        )
    )
    return {
        receipt.pk
        for receipt in documents_active_as_of(candidates, as_of_date, treasury_entry, CustomerReceipt.Status.REVERSED)
    }


def _net_allocations_by_refunds(rows, refunds, customer_id):
    """تخصيصات الإيصالات ناقص استرداداتها — الاسترداد يقلّل السداد تناسبيًا.

    rows: [{"receipt_id", "invoice_id", "total"}]؛ يعيد
    ({invoice_id: مسدد بعد الاسترداد}, المتبقي غير المستوعب).
    الاسترداد الأكبر من تخصيصات إيصاله يُستوعب بحدودها، والباقي رصيد
    مدين للعميل بلا فاتورة يُعاد للاستحقاق صراحة.
    """
    from collections import defaultdict

    per_receipt = defaultdict(list)
    for row in rows:
        per_receipt[row["receipt_id"]].append((row["invoice_id"], row["total"] or Decimal("0")))
    stored = defaultdict(Decimal)
    leftover = Decimal("0")
    for receipt_id, items in per_receipt.items():
        total = sum((amount for _invoice_id, amount in items), Decimal("0"))
        refund = refunds.get((customer_id, receipt_id), Decimal("0"))
        reduce = min(refund, total) if refund > 0 else Decimal("0")
        leftover += (refund - reduce) if refund > 0 else Decimal("0")
        factor = ((total - reduce) / total) if (reduce > 0 and total > 0) else Decimal("1")
        for invoice_id, amount in items:
            stored[invoice_id] += (amount * factor).quantize(CENT, rounding=ROUND_HALF_UP)
    return stored, leftover


def _invoice_active_as_of_q(model, as_of_date):
    """فواتير فعّالة حتى تاريخ: المرحّلة الآن، أو المعكوسة التي وقع عكسها بعده.

    تقارير الأعمار «حتى تاريخ» كانت تقرأ POSTED وحدها، فالفاتورة التي
    رُحّلت ثم عُكست لاحقًا تغيب عن كشف تاريخ يسبق العكس، مع أنها كانت
    قائمة فعلًا في ذلك التاريخ — فيقلّ رصيد 1100/2000 في الكشف التاريخي
    عن الأستاذ. العكس المؤرخ في يوم التقرير نفسه يُخرجها (قاعدة
    entry_active_as_of نفسها).
    """
    if as_of_date is None:
        return models_Q(status=model.Status.POSTED)
    return models_Q(status=model.Status.POSTED) | models_Q(
        status=model.Status.REVERSED, journal_entry__reversals__entry_date__gt=as_of_date
    )


def _advance_allocations_as_of(advance_qs, as_of_date):
    """تخصيصات الدفعات المقدمة الفعّالة حتى تاريخ — {invoice_id: مبلغ}.

    بند ١٨٢: تخصيص عُكس لاحقًا كان يسقط من كل التواريخ، فيُعاد فتح
    فاتورته في تقرير تاريخي يسبق العكس. فعّال حتى تاريخ عكسه فقط
    (نفس قاعدة المرتجعات والإيصالات).
    """
    from collections import defaultdict

    from django.db.models import F
    from django.db.models.functions import Coalesce

    out = defaultdict(Decimal)
    if as_of_date is None:
        rows = advance_qs.filter(effective_linked_journal_q("journal_entry")).annotate(
            net=Coalesce(F("settled_base"), F("amount"))
        )
        for invoice_id, amount in rows.values_list("invoice_id", "net"):
            out[invoice_id] += amount or Decimal("0")
        return out
    candidates = list(
        advance_qs.filter(allocation_date__lte=as_of_date)
        .filter(models_Q(journal_entry__isnull=True) | models_Q(journal_entry__status__in=EFFECTIVE_STATUSES))
        .select_related("journal_entry")
    )
    flips = journal_reversal_flips([row.journal_entry_id for row in candidates])
    for row in candidates:
        if not entry_active_as_of(
            row.journal_entry_id,
            flips,
            as_of_date,
            entry_status=row.journal_entry.status if row.journal_entry_id else None,
        ):
            continue
        out[row.invoice_id] += row.settled_base if row.settled_base is not None else row.amount
    return out


def _customer_invoice_carrying_remaining(
    company, customer, as_of_date=None, branch=None, opening_balance=None, prefetched=None
):
    """المتبقي بالقيمة الدفترية لكل فاتورة مبيعات آجلة مرحّلة لعميل —
    مرآة _invoice_carrying_remaining للموردين.

    فاتورة أجنبية أُعيد تقييمها: المستحق الأصلي + الفرق التراكمي
    مطروحًا منه نصيب التسويات السابقة من الفرق — فالفرق المحقق عند
    التحصيل لا يبقى في المتبقي. {invoice_id: (owed_carrying, remaining_carrying,
    remaining_original)} + مفتاح "_opening_consumed".
    مرتجعات نقدية (treasury_account) لا تخفّض الذمة الآجلة — كما في
    customer_outstanding — فالمربوط هنا الآجل فقط. إيصالات معكوس
    قيدها مستثناة: أثرها المحاسبي ملغًى فيعود المستحق كما كان.
    as_of_date اختياري: فواتير ومرتجعات وتحصيلات وإعادة تقييم حتى
    ذلك التاريخ فقط (لتقارير الأعمار حتى تاريخ).
    branch اختياري: فرع واحد فقط — تُصفّى الفواتير والمرتجعات
    والتحصيلات بفرعها، والرصيد الافتتاحي (بلا فرع) لا يُستهلك.
    """
    if prefetched is not None:
        # بيانات محمّلة مسبقًا لكل العملاء (تقرير الأعمار): نفس الحساب
        # بلا استعلام لكل عميل — انظر _carrying_prefetch.
        posted = prefetched["posted"].get(customer.pk, [])
        returns = prefetched["returns"].get(customer.pk, {})
        stored = prefetched["stored"]
        pool = prefetched["pool"].get(customer.pk, Decimal("0"))
        return _carrying_from_parts(
            company,
            customer,
            posted=posted,
            returns=returns,
            stored=stored,
            pool=pool,
            as_of_date=as_of_date,
            branch=branch,
            opening_balance=opening_balance,
            refund_leftover=prefetched.get("refund_leftover", {}).get(customer.pk, Decimal("0")),
            discounts=prefetched.get("discounts", {}),
        )

    from django.db.models import F, Sum
    from django.db.models.functions import Coalesce

    posted_qs = (
        SalesInvoice.objects.filter(
            company=company,
            customer=customer,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
        )
        .filter(_invoice_active_as_of_q(SalesInvoice, as_of_date))
        .distinct()
        .order_by("invoice_date", "id")
    )
    if as_of_date is not None:
        posted_qs = posted_qs.filter(invoice_date__lte=as_of_date)
    if branch is not None:
        posted_qs = posted_qs.filter(branch=branch)
    posted = list(posted_qs)
    returns_qs = SalesReturn.objects.filter(
        company=company,
        customer=customer,
        sales_invoice__isnull=False,
    )
    if as_of_date is None:
        returns_qs = returns_qs.filter(status=SalesReturn.Status.POSTED).filter(
            effective_linked_journal_q("journal_entry")
        )
    else:
        # مرتجع معكوس يخصم من فاتورته في الفترات السابقة لتاريخ عكسه فقط.
        return_candidates = list(
            returns_qs.filter(status__in=(SalesReturn.Status.POSTED, SalesReturn.Status.REVERSED))
            .filter(models_Q(journal_entry__isnull=True) | models_Q(journal_entry__status__in=EFFECTIVE_STATUSES))
            .filter(return_date__lte=as_of_date)
            .select_related("journal_entry")
        )
        return_flips = journal_reversal_flips([ret.journal_entry_id for ret in return_candidates])
        returns_qs = SalesReturn.objects.filter(
            pk__in=[
                ret.pk
                for ret in return_candidates
                if entry_active_as_of(
                    ret.journal_entry_id,
                    return_flips,
                    as_of_date,
                    entry_status=ret.journal_entry.status if ret.journal_entry_id else None,
                )
            ]
        )
    if branch is not None:
        returns_qs = returns_qs.filter(branch=branch)
    # بصافي خصم المنبع لا بالإجمالي: المستحق الأصلي صافي الخصم
    # أصلًا، وقيد المرتجع دائن 1100 بالصافي فقط.
    returns = {}
    returns_doc = {}
    for ret in returns_qs.select_related("sales_invoice", "company"):
        returns[ret.sales_invoice_id] = returns.get(ret.sales_invoice_id, Decimal("0")) + sales_return_ar_amount(ret)
        returns_doc[ret.sales_invoice_id] = returns_doc.get(
            ret.sales_invoice_id, Decimal("0")
        ) + sales_return_net_amount(ret)
    # إيصالات فعّالة حتى التاريخ — نفس قاعدة تقرير الأعمار: المعكوسة
    # تخصم قبل تاريخ عكسها فقط.
    receipt_qs = CustomerReceipt.objects.filter(company=company, customer=customer)
    if as_of_date is None:
        active_receipt_ids = set(
            receipt_qs.filter(status=CustomerReceipt.Status.POSTED)
            .filter(effective_linked_journal_q("treasury_transaction__journal_entry"))
            .values_list("pk", flat=True)
        )
    else:
        receipt_candidates = list(
            receipt_qs.filter(status__in=(CustomerReceipt.Status.POSTED, CustomerReceipt.Status.REVERSED))
            .filter(
                models_Q(treasury_transaction__isnull=True)
                | models_Q(treasury_transaction__journal_entry__isnull=True)
                | models_Q(treasury_transaction__journal_entry__status__in=EFFECTIVE_STATUSES)
            )
            .filter(receipt_date__lte=as_of_date)
            .select_related("treasury_transaction__journal_entry")
        )
        receipt_flips = journal_reversal_flips(
            [
                rcpt.treasury_transaction.journal_entry_id if rcpt.treasury_transaction_id else None
                for rcpt in receipt_candidates
            ]
        )
        active_receipt_ids = {
            rcpt.pk
            for rcpt in receipt_candidates
            if entry_active_as_of(
                rcpt.treasury_transaction.journal_entry_id if rcpt.treasury_transaction_id else None,
                receipt_flips,
                as_of_date,
                entry_status=(
                    rcpt.treasury_transaction.journal_entry.status
                    if rcpt.treasury_transaction_id and rcpt.treasury_transaction.journal_entry_id
                    else None
                ),
            )
        }
    stored_qs = ReceiptAllocation.objects.filter(
        invoice__customer_id=customer.pk, invoice__company=company, receipt_id__in=active_receipt_ids
    )
    if branch is not None:
        stored_qs = stored_qs.filter(invoice__branch=branch)
    # استرداد نقدي على إيصال يعيد فتح ما سدده (A4)، والرصيد الافتتاحي
    # أقدم دين (A13). نقد الإيصال = مبلغه ناقص استرداداته، يُقسَّم بعدها
    # بين ما سدده من فواتير ومتبقيه غير المخصص:
    #   - التخصيصات تُخفَّض بنسبة ما تبقى من نقد الإيصال،
    #   - والباقي غير المخصص يدخل المجمع (كان يُسقَط بالكامل لأن
    #     الإيصال المخصص جزئيًا كان يُستثنى من المجمع).
    refunds = _customer_refunds_by_receipt(company, customer=customer, as_of_date=as_of_date, branch=branch)
    allocation_rows = {}
    for row in stored_qs.values("receipt_id", "invoice_id").annotate(
        total=Sum(Coalesce(F("settled_base"), F("amount")))
    ):
        allocation_rows.setdefault(row["receipt_id"], []).append((row["invoice_id"], row["total"] or Decimal("0")))
    stored = {}
    refund_leftover = Decimal("0")
    cash_left_by_receipt = {}
    for receipt_id, items in allocation_rows.items():
        allocated = sum((amount for _invoice_id, amount in items), Decimal("0"))
        refund = refunds.get((customer.pk, receipt_id), Decimal("0"))
        cash_left_by_receipt[receipt_id] = (allocated - min(refund, allocated), allocated, refund)
        factor = Decimal("1")
        if refund > 0 and allocated > 0:
            factor = (allocated - min(refund, allocated)) / allocated
        for invoice_id, amount in items:
            stored[invoice_id] = stored.get(invoice_id, Decimal("0")) + (amount * factor).quantize(
                CENT, rounding=ROUND_HALF_UP
            )
    # تخصيصات الدفعات المقدمة على فواتير هذا العميل: قيدها مدين 2140 /
    # دائن 1100، فتخفض المتبقي بالقيمة الدفترية مثل تخصيص الإيصال —
    # بلاها يزيد مجموع متبقي الفواتير على رصيد 1100.
    advance_qs = CustomerAdvanceAllocation.objects.filter(invoice__company=company, invoice__customer=customer)
    if branch is not None:
        advance_qs = advance_qs.filter(invoice__branch=branch)
    for invoice_id, amount in _advance_allocations_as_of(advance_qs, as_of_date).items():
        stored[invoice_id] = stored.get(invoice_id, Decimal("0")) + amount
    pool_qs = CustomerReceipt.objects.filter(company=company, pk__in=active_receipt_ids).select_related(
        "treasury_transaction__journal_entry"
    )
    pool = Decimal("0")
    # فواتير أجنبية: نصيب المتبقي غير المخصص من فروق إعادة التقييم يحتاج
    # معالجة مستقلة، فيُبقى السلوك السابق (الإيصال غير المخصص كاملًا فقط)
    # حتى لا يُخصم المتبقي من القيمة الدفترية مرتين.
    fx_customer = any(inv.currency_id for inv in posted)
    # نصيب الإيصال الذي صار دفعة مقدمة 2140 ليس رصيدًا دائنًا في 1100:
    # خصمه هنا أيضًا حتى يتفق `customer_outstanding` مع تقرير الأعمار
    # (قرار ٢٦ ديسمبر: الشاشتان تعرضان ما يقوله الدفتر — 1100 صفر).
    advance_by_receipt = _advance_amounts_by_receipt(
        company, [receipt.pk for receipt in pool_qs], as_of_date=as_of_date, branch=branch
    )
    for receipt in pool_qs:
        receipt_total = receipt.amount
        refund = refunds.get((customer.pk, receipt.pk), Decimal("0"))
        cash = max(Decimal("0"), receipt_total - refund - advance_by_receipt.get(receipt.pk, Decimal("0")))
        settled, _allocated, _refund = cash_left_by_receipt.get(receipt.pk, (Decimal("0"), Decimal("0"), refund))
        remainder = cash - min(settled, cash)
        if fx_customer:
            remainder = cash if settled <= 0 else Decimal("0")
        if remainder > 0:
            pool += remainder
        # استرداد أكبر من مبلغ الإيصال: الزيادة رصيد مدين بلا فاتورة.
        refund_leftover += max(Decimal("0"), refund - receipt_total)
    # opening_balance: قيمة تاريخية يمرّرها تقرير الأعمار حتى لا
    # يستهلك تحصيلٌ قديم تعديلًا افتتاحيًا مؤرخًا بعد تاريخ التقرير.
    from logistics.services import claim_discounts_by_invoice

    discounts = claim_discounts_by_invoice(company, [i.pk for i in posted], as_of_date=as_of_date, branch=branch)
    # بند ٣٢: نفس مصدر سداد الشيك المؤجل — مسار عميل واحد.
    pool_holder = {customer.pk: pool}
    _apply_post_dated_settlements(
        company,
        as_of_date=as_of_date,
        branch=branch,
        posted_for=lambda customer_id: posted,
        stored=stored,
        pool=pool_holder,
        customer_id=customer.pk,
    )
    pool = pool_holder[customer.pk]
    return _carrying_from_parts(
        company,
        customer,
        posted=posted,
        returns=returns,
        stored=stored,
        pool=pool,
        as_of_date=as_of_date,
        branch=branch,
        opening_balance=opening_balance,
        refund_leftover=refund_leftover,
        discounts=discounts,
    )


def _post_dated_received_settlements(company, as_of_date=None, branch=None, include_inactive=False, customer_id=None):
    """بند ٣٢: الشيك الوارد المؤجل المستلَم سدادٌ للعميل.

    استلام الشيك يرحّل مدين أوراق قبض / دائن 1100 بقيد مباشر (بلا إيصال
    عميل حتى لا يدخل البنك)، فتبقى الفاتورة مفتوحة في التقارير بينما 1100
    مسدَّد. هنا يُترجم الشيك إلى سطور سداد: خطة الشيك (ما عدّله المستخدم)
    فاتورةً فاتورة، والباقي غير الموزَّع يُحسب نقدًا محصَّلًا فيُوزَّع FIFO
    كأي تحصيل. مصدر واحد للأعمار و`customer_outstanding` وكشف العميل.

    include_inactive: لكشف الحساب وحده — شيك عُكس قيد استلامه لاحقًا
    (ارتداد) يبقى في الصفوف مع `entry_id` حتى يعرض الكشف الاستلام في
    شهره والعكس في شهر قيد العكس؛ الأعمار تبقى على الفعّال فقط.

    """
    from accounting.services import entry_active_as_of, journal_reversal_flips
    from cheques.models import Cheque

    from django.db.models import Q

    cheques = list(
        Cheque.objects.filter(
            Q(post_dated_receipt_entry_id__isnull=False) | Q(under_collection_entry_id__isnull=False),
            company=company,
            kind=Cheque.Kind.RECEIVED,
            **({"branch": branch} if branch is not None else {}),
            **({"customer_id": customer_id} if customer_id is not None else {}),
        )
        .select_related("post_dated_receipt_entry", "under_collection_entry")
        .prefetch_related("allocations")
    )
    if not cheques:
        return []
    # قيد السداد لكل شيك: قيد الاستلام للمؤجل، وإلا قيد الإيداع للتحصيل
    # (الشيك العادي صار سدادًا للعميل عند إيداعه في البنك). تاريخ السداد
    # تاريخ القيد نفسه: الاستلام للشيك المؤجل والإيداع لغيره.
    resolved = []
    for cheque in cheques:
        if cheque.post_dated_receipt_entry_id:
            resolved.append(
                (cheque, cheque.post_dated_receipt_entry_id, cheque.post_dated_receipt_entry, cheque.issue_date)
            )
        elif cheque.under_collection_entry_id:
            resolved.append(
                (
                    cheque,
                    cheque.under_collection_entry_id,
                    cheque.under_collection_entry,
                    cheque.deposit_date or cheque.issue_date,
                )
            )
    if not resolved:
        return []
    flips = journal_reversal_flips([entry_id for _c, entry_id, _e, _d in resolved])
    rows = []
    for cheque, entry_id, entry, settlement_date in resolved:
        if as_of_date is not None and settlement_date is not None and settlement_date > as_of_date:
            continue
        # بلا تاريخ (customer_outstanding) يُفحص القيد حتى اليوم — تخطّي
        # الفحص كان يعدّ قيد استلام عُكس يدويًا سدادًا، فيتفرّق المستحق عن
        # الكشف والأعمار في نفس الحالة التي يقفلها هذا المسار.
        if not include_inactive and not entry_active_as_of(
            entry_id,
            flips,
            as_of_date if as_of_date is not None else clock_today(),
            entry_status=entry.status if entry is not None else None,
        ):
            continue
        plan = list(cheque.allocations.all().order_by("id"))
        covered = Decimal("0")
        for row in plan:
            rows.append(
                {
                    "customer_id": cheque.customer_id,
                    "amount": row.amount,
                    "invoice_id": row.invoice_id,
                    "cheque_id": cheque.pk,
                    "cheque_number": cheque.cheque_number,
                    # حالة الشيك وتاريخ استحقاقه: الشيك المستلَم غير المصفّى
                    # سدادٌ للفاتورة لكن النقد لم يدخل بعد، فيُعرض وسمًا
                    # صريحًا على الفاتورة (بند: الشيك تحت التحصيل).
                    "cheque_status": cheque.status,
                    "cheque_due_date": cheque.due_date,
                    "date": settlement_date,
                    "entry_id": entry_id,
                    "entry_status": entry.status if entry is not None else None,
                }
            )
            covered += row.amount
        remainder = cheque.amount - covered
        if remainder > 0:
            rows.append(
                {
                    "customer_id": cheque.customer_id,
                    "amount": remainder,
                    "invoice_id": cheque.related_invoice_id,
                    "cheque_id": cheque.pk,
                    "cheque_number": cheque.cheque_number,
                    # حالة الشيك وتاريخ استحقاقه: الشيك المستلَم غير المصفّى
                    # سدادٌ للفاتورة لكن النقد لم يدخل بعد، فيُعرض وسمًا
                    # صريحًا على الفاتورة (بند: الشيك تحت التحصيل).
                    "cheque_status": cheque.status,
                    "cheque_due_date": cheque.due_date,
                    "date": settlement_date,
                    "entry_id": entry_id,
                    "entry_status": entry.status if entry is not None else None,
                }
            )
    return rows


def _apply_post_dated_settlements(company, *, as_of_date, branch, posted_for, stored, pool, customer_id=None):
    """يُسقط سداد الشيكات المؤجلة على فواتير العميل — منطق واحد لمسارين.

    خطة الشيك فاتورةً فاتورة أولًا، والباقي غير الموزَّع (أو فاتورة خارج
    المتبقي) يُحسب نقدًا محصَّلًا فيُوزَّع FIFO في `_carrying_from_parts`.

    customer_id: مسار عميل واحد (مستحق/إيصال/تحصيل/شاشة الشريك) — يُقصر
    الشيكات على عميله. بلا التقييد كانت تسوية شيك عميل آخر تُكتب في حوض
    فيه مفتاح عميل المسار وحده، فينهار الطلب بـKeyError: شيك مؤجل واحد
    لأي عميل كان يُسقط حساب مستحق وقائمة العملاء ولوحة التحكم لكل الشركة
    (بند ١ — حرج). والكتابة نفسها بلا افتراض وجود المفتاح، فأي قاموس
    عادي يمرّ بلا انهيار.
    """
    settlements = _post_dated_received_settlements(
        company, as_of_date=as_of_date, branch=branch, customer_id=customer_id
    )
    for settlement in settlements:
        settlement_customer_id = settlement["customer_id"]
        if customer_id is not None and settlement_customer_id != customer_id:
            continue
        invoice_id = settlement["invoice_id"]
        invoices = {inv.pk: inv for inv in posted_for(settlement_customer_id)}
        invoice = invoices.get(invoice_id) if invoice_id else None
        if invoice is None:
            pool[settlement_customer_id] = pool.get(settlement_customer_id, Decimal("0")) + settlement["amount"]
            continue
        # الخطة لا تُسدد فوق مستحق الفاتورة: الزيادة تعود نقدًا محصَّلًا
        # فيُوزَّع FIFO على بقية فواتير العميل بدل أن تضيع.
        owed = invoice.total - (invoice.wht_amount or Decimal("0"))
        already = stored.get(invoice_id, Decimal("0"))
        take = min(settlement["amount"], max(owed - already, Decimal("0")))
        if take > 0:
            stored[invoice_id] = already + take
        if settlement["amount"] - take > 0:
            pool[settlement_customer_id] = pool.get(settlement_customer_id, Decimal("0")) + settlement["amount"] - take


def _advance_amounts_by_receipt(company, receipt_ids, as_of_date=None, branch=None):
    """مبلغ كل إيصال سُجّل دفعة مقدمة على 2140 — ليس رصيدًا دائنًا في 1100.

    إيصال قبض بلا فاتورة (أو بزيادة عن المستحق) تُحوَّل زيادته إلى
    CustomerAdvance على 2140. نقد الإيصال يظل في مجمع الإيصالات، وتخصيص
    المقدمة لاحقًا على فاتورة يدخل `stored` فيُخفّض متبقيها؛ فبلا استبعاد
    المقدمة من المجمع يُخصم المبلغ مرتين: مرة تخصيصًا ومرة بقيةً في المجمع،
    فيظهر «مقدم» وهمي وصافٍ سالب (بند ٩: إيصال/مقدمة 100,000 ثم فاتورة
    100,000 استهلكتها ⇒ advances 100,000 وnet_total −100,000 و2140 صفر).

    يُستخدم في مسار تقرير الأعمار (البيانات المحمّلة مسبقًا) وحده.
    `customer_outstanding` يبقى على دلالة (فواتير − تحصيل) المقررة في
    ٢٥ ديسمبر — قرار موثّق في تستاته، لا يُغيَّر من هنا.
    """
    from collections import defaultdict

    if not receipt_ids:
        return {}
    qs = CustomerAdvance.objects.filter(company=company, source_receipt_id__in=receipt_ids)
    if as_of_date is not None:
        qs = qs.filter(advance_date__lte=as_of_date)
    if branch is not None:
        qs = qs.filter(branch=branch)
    amounts = defaultdict(Decimal)
    for receipt_id, amount in qs.values_list("source_receipt_id", "amount"):
        amounts[receipt_id] += amount or Decimal("0")
    return amounts


def _carrying_prefetch(company, as_of_date=None, branch=None):
    """بيانات مساعد القيمة الدفترية لكل عملاء الشركة — استعلامات مجمّعة.

    تقرير الأعمار كان ينادي `_customer_invoice_carrying_remaining` لكل
    عميل (~٥ استعلامات لكل واحد)؛ هنا تُحمَّل نفس البيانات مرة واحدة
    وتُمرَّر عبر `prefetched`، والحساب نفسه لا يتغيّر.
    """
    from collections import defaultdict

    from django.db.models import F, Sum
    from django.db.models.functions import Coalesce

    from accounting.models import JournalEntry

    posted = defaultdict(list)
    posted_qs = (
        SalesInvoice.objects.filter(
            company=company,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
        )
        .filter(_invoice_active_as_of_q(SalesInvoice, as_of_date))
        .distinct()
        .order_by("invoice_date", "id")
    )
    if as_of_date is not None:
        posted_qs = posted_qs.filter(invoice_date__lte=as_of_date)
    if branch is not None:
        posted_qs = posted_qs.filter(branch=branch)
    for invoice in _invoice_rows(posted_qs, company):
        posted[invoice.customer_id].append(invoice)

    returns = defaultdict(dict)
    returns_qs = SalesReturn.objects.filter(
        company=company,
        sales_invoice__isnull=False,
    ).select_related("sales_invoice", "company")
    if branch is not None:
        returns_qs = returns_qs.filter(branch=branch)
    if as_of_date is None:
        return_candidates = list(
            returns_qs.filter(status=SalesReturn.Status.POSTED).filter(effective_linked_journal_q("journal_entry"))
        )
    else:
        # مرتجع معكوس يخصم من فاتورته في الفترات السابقة لتاريخ عكسه فقط.
        return_candidates = list(
            returns_qs.filter(status__in=(SalesReturn.Status.POSTED, SalesReturn.Status.REVERSED))
            .filter(models_Q(journal_entry__isnull=True) | models_Q(journal_entry__status__in=EFFECTIVE_STATUSES))
            .filter(return_date__lte=as_of_date)
            .select_related("journal_entry")
        )

    # إيصالات فعّالة حتى التاريخ: المعكوسة كانت فعّالة قبل تاريخ عكسها،
    # فتُخصم من فواتيرها في تقرير تاريخي سابق للعكس (وإلا انتفخت ذمم 1100
    # عن رصيد الأستاذ)، وتُستبعد من تاريخ العكس فصاعدًا. بلا as_of_date
    # السلوك كما كان: المعكوسة مستبعدة تمامًا.
    receipt_qs = CustomerReceipt.objects.filter(company=company, **({"branch": branch} if branch is not None else {}))
    receipt_candidates = list(
        receipt_qs.filter(status__in=(CustomerReceipt.Status.POSTED, CustomerReceipt.Status.REVERSED))
        .filter(
            models_Q(treasury_transaction__isnull=True)
            | models_Q(treasury_transaction__journal_entry__isnull=True)
            | models_Q(treasury_transaction__journal_entry__status__in=EFFECTIVE_STATUSES)
        )
        .select_related("treasury_transaction__journal_entry")
    )
    if as_of_date is None:
        active_receipt_ids = {
            rcpt.pk
            for rcpt in receipt_candidates
            if rcpt.status == CustomerReceipt.Status.POSTED
            and (
                rcpt.treasury_transaction_id is None
                or rcpt.treasury_transaction.journal_entry_id is None
                or rcpt.treasury_transaction.journal_entry.status == JournalEntry.Status.POSTED
            )
        }
    else:
        # قلبات العكس مرة واحدة للمرتجعات والإيصالات معًا — وبلا استعلام
        # إضافي إن لم يكن في الشركة مستند معكوس أصلًا (الحالة الغالبة).
        reversed_present = any(
            ret.status == SalesReturn.Status.REVERSED
            or (ret.journal_entry_id and ret.journal_entry.status == JournalEntry.Status.REVERSED)
            for ret in return_candidates
        ) or any(
            rcpt.status == CustomerReceipt.Status.REVERSED
            or (
                rcpt.treasury_transaction_id
                and rcpt.treasury_transaction.journal_entry_id
                and rcpt.treasury_transaction.journal_entry.status == JournalEntry.Status.REVERSED
            )
            for rcpt in receipt_candidates
        )
        doc_flips = (
            journal_reversal_flips(
                [ret.journal_entry_id for ret in return_candidates]
                + [
                    rcpt.treasury_transaction.journal_entry_id if rcpt.treasury_transaction_id else None
                    for rcpt in receipt_candidates
                ]
            )
            if reversed_present
            else {}
        )
        return_rows = [
            ret
            for ret in return_candidates
            if entry_active_as_of(
                ret.journal_entry_id,
                doc_flips,
                as_of_date,
                entry_status=ret.journal_entry.status if ret.journal_entry_id else None,
            )
        ]
        active_receipt_ids = {
            rcpt.pk
            for rcpt in receipt_candidates
            if rcpt.receipt_date <= as_of_date
            and entry_active_as_of(
                rcpt.treasury_transaction.journal_entry_id if rcpt.treasury_transaction_id else None,
                doc_flips,
                as_of_date,
                entry_status=(
                    rcpt.treasury_transaction.journal_entry.status
                    if rcpt.treasury_transaction_id and rcpt.treasury_transaction.journal_entry_id
                    else None
                ),
            )
        }
    # بند ١٧٧: خريطة المرتجعات تُبنى بعد تصفية الفعّال حتى التاريخ —
    # كانت تُبنى من المرشّحين قبل التصفية، فمرتجع معكوس يخصم من فاتورته
    # بعد تاريخ عكسه أيضًا، فتنقص الأعمار عن رصيد 1100.
    for ret in return_rows:
        per_customer = returns[ret.customer_id]
        per_customer[ret.sales_invoice_id] = per_customer.get(ret.sales_invoice_id, Decimal("0")) + (
            sales_return_ar_amount(ret)
        )
    stored_qs = ReceiptAllocation.objects.filter(invoice__company=company, receipt_id__in=active_receipt_ids)
    if branch is not None:
        stored_qs = stored_qs.filter(invoice__branch=branch)
    # استرداد نقدي على إيصال يعيد فتح ما سدده (A4) — يُخصم تناسبيًا من
    # تخصيصات إيصاله قبل حساب المتبقي.
    refunds = _customer_refunds_by_receipt(company, as_of_date=as_of_date, branch=branch)
    allocation_rows = defaultdict(list)
    for row in stored_qs.values("receipt__customer_id", "receipt_id", "invoice_id").annotate(
        total=Sum(Coalesce(F("settled_base"), F("amount")))
    ):
        allocation_rows[row["receipt__customer_id"]].append(row)
    stored = defaultdict(Decimal)
    refund_leftover = defaultdict(Decimal)
    for customer_id, rows in allocation_rows.items():
        netted, leftover = _net_allocations_by_refunds(rows, refunds, customer_id)
        for invoice_id, amount in netted.items():
            stored[invoice_id] += amount
        refund_leftover[customer_id] += leftover
    # تخصيصات الدفعات المقدمة (مدين 2140 / دائن 1100) تخفض متبقي فاتورتها.
    advance_qs = CustomerAdvanceAllocation.objects.filter(invoice__company=company)
    if branch is not None:
        advance_qs = advance_qs.filter(invoice__branch=branch)
    for invoice_id, amount in _advance_allocations_as_of(advance_qs, as_of_date).items():
        stored[invoice_id] += amount
    # خصومات مطالبات الشركة المرحّلة على فواتير (مدين ٢١٢٠ / دائن ١١٠٠):
    # سداد غير نقدي يخفّض متبقي الفاتورة، منفصل عن النقد المحصَّل.
    from logistics.services import claim_discounts_by_invoice

    discounts = {}
    # posted خريطة عميل ← فواتيره: المعرّفات المطلوبة فواتير لا عملاء —
    # تمرير الخريطة نفسها كان يبحث بمعرّفات العملاء كأنها فواتير.
    posted_ids = [invoice.pk for group in posted.values() for invoice in group]
    for invoice_id, amount in claim_discounts_by_invoice(
        company, posted_ids, as_of_date=as_of_date, branch=branch
    ).items():
        discounts[invoice_id] = discounts.get(invoice_id, Decimal("0")) + amount

    allocated = defaultdict(set)
    allocated_qs = ReceiptAllocation.objects.filter(receipt__company=company)
    if as_of_date is not None:
        allocated_qs = allocated_qs.filter(receipt__receipt_date__lte=as_of_date)
    if branch is not None:
        allocated_qs = allocated_qs.filter(receipt__branch=branch)
    for customer_id, receipt_id in allocated_qs.values_list("receipt__customer_id", "receipt_id"):
        allocated[customer_id].add(receipt_id)

    # تخصيصات كل إيصال لمقارنتها بنقده المتبقي بعد الاسترداد.
    allocated_by_receipt = defaultdict(Decimal)
    for customer_id, rows in allocation_rows.items():
        for row in rows:
            allocated_by_receipt[(customer_id, row["receipt_id"])] += row["total"] or Decimal("0")
    pool = defaultdict(Decimal)
    # المجمع من نفس الإيصالات المحمّلة أصلًا — بلا استعلام إضافي.
    advance_by_receipt = _advance_amounts_by_receipt(company, active_receipt_ids, as_of_date=as_of_date, branch=branch)
    for receipt in receipt_candidates:
        if receipt.pk not in active_receipt_ids:
            continue
        if receipt.pk in allocated.get(receipt.customer_id, ()):
            continue
        # النقد المحصَّل = مبلغ الإيصال، ناقص استرداداته، ناقص نصيبه الذي
        # صار دفعة مقدمة 2140، ناقص ما سدده من فواتير — والمتبقي يدخل
        # المجمع (A13).
        receipt_total = receipt.amount
        refund = refunds.get((receipt.customer_id, receipt.pk), Decimal("0"))
        cash = max(Decimal("0"), receipt_total - refund - advance_by_receipt.get(receipt.pk, Decimal("0")))
        settled = min(cash, allocated_by_receipt.get((receipt.customer_id, receipt.pk), Decimal("0")))
        pool[receipt.customer_id] += cash - settled
        refund_leftover[receipt.customer_id] += max(Decimal("0"), refund - receipt_total)

    # بند ٣٢: الشيك الوارد المؤجل المستلَم سداد — مصدره واحد للجميع.
    _apply_post_dated_settlements(
        company,
        as_of_date=as_of_date,
        branch=branch,
        posted_for=lambda customer_id: posted.get(customer_id, []),
        stored=stored,
        pool=pool,
    )

    return {
        "posted": posted,
        "returns": returns,
        "stored": stored,
        "discounts": discounts,
        "pool": pool,
        "refund_leftover": refund_leftover,
    }


def _carrying_from_parts(
    company,
    customer,
    *,
    posted,
    returns,
    stored,
    pool,
    as_of_date=None,
    branch=None,
    opening_balance=None,
    refund_leftover=Decimal("0"),
    discounts=None,
):
    """حساب المتبقي بالقيمة الدفترية من أجزاء محمّلة — بلا أي استعلام.

    `discounts`: خصومات المطالبات غير النقدية على الفواتير — تُخصم من
    المتبقي ولا تُحسب نقدًا محصَّلًا.
    """
    discounts = discounts or {}
    from currency.services import _cumulative_invoice_difference, _settled_revaluation_portion

    opening = (
        (opening_balance if opening_balance is not None else (customer.opening_balance or Decimal("0")))
        if branch is None
        else Decimal("0")
    )
    # نسخة محلية: تخصيصات الإيصالات تُخفَّض أدناه.
    stored = dict(stored)
    # الرصيد الافتتاحي أقدم دين، فيُستهلك من كل النقد المحصَّل — من
    # التخصيصات المخزَّنة ومن المجمع معًا — لا من المجمع وحده (A13).
    opening_consumed = Decimal("0")
    if opening > 0:
        cash_collected = pool + sum(stored.values(), Decimal("0"))
        opening_consumed = min(opening, cash_collected)
        pool_used = min(pool, opening_consumed)
        pool -= pool_used
        stored_used = opening_consumed - pool_used
        if stored_used > 0:
            for invoice in posted:
                if stored_used <= 0:
                    break
                take = min(stored.get(invoice.pk, Decimal("0")), stored_used)
                if take > 0:
                    stored[invoice.pk] = stored[invoice.pk] - take
                    stored_used -= take
            # تخصيص على فاتورة ليست ضمن المتبقي المحسوب (نقدية/بنك مثلًا):
            # لا يُستهلك بها الافتتاحي وإلا نقص المستحق بلا مقابل.
            if stored_used > 0:
                opening_consumed -= stored_used
    # رصيد افتتاحي دائن (سالب) = مقدم من العميل: يُستهلك على أقدم
    # الفواتير أولًا قبل تجمع الإيصالات — مرآة SUP-02 للموردين.
    advance = -opening if opening < 0 else Decimal("0")
    advance_initial = advance
    result = {}
    for inv in posted:
        owed_orig = (inv.total - (inv.wht_amount or Decimal("0")) - returns.get(inv.pk, Decimal("0"))).quantize(
            CENT, rounding=ROUND_HALF_UP
        )
        settled = stored.get(inv.pk, Decimal("0"))
        # الخصم غير النقدي يخفّض المستحق قبل توزيع المجمع، فلا يُحسب نقدًا.
        discount = min(discounts.get(inv.pk, Decimal("0")), max(owed_orig - settled, Decimal("0")))
        owed_orig -= discount
        if owed_orig > settled and advance > 0:
            take = min(owed_orig - settled, advance)
            advance -= take
            settled += take
        unsettled_orig = owed_orig - settled
        cumulative = Decimal("0")
        settled_portion = Decimal("0")
        returned_portion = Decimal("0")
        if inv.currency_id and inv.currency_id != company.currency_id:
            cumulative = _cumulative_invoice_difference("SALES", inv.pk, as_of_date=as_of_date)
            settled_portion = _settled_revaluation_portion("SALES", inv.pk, as_of_date=as_of_date)
            # نصيب المرتجع من فروق إعادة التقييم خرج معه (خفّض 1100 بقيمته
            # الدفترية لا بصافي المرتجع الأصلي)، فلا يبقى في المتبقي — وإلا
            # ظهر في الأعمار والكشف رصيد لا يقابله رصيد في الدليل (البند ١٣).
            from retail.services import _sales_returned_revaluation_portion as _sales_ret_portion

            returned_portion = _sales_ret_portion(inv, as_of_date=as_of_date)
        # التجمع نقد محصّل فعلًا، وقيدُه خفّض 1100 بكامل النقد؛ فيُوزَّع
        # على القيمة الدفترية غير المسددة لا على الأصلي. توزيع فرق
        # إعادة التقييم تناسبيًا بعد خصم النقد كاملًا من الأصلي كان
        # يخصم نصيب التحصيل من الفرق مرتين (مثال: دفترية 1,050,000
        # وتحصيل غير مخصص 210,000 فيظهر 829,500 بدل 840,000).
        carrying_unsettled = unsettled_orig + cumulative - settled_portion - returned_portion
        pool_take = (
            min(pool, max(carrying_unsettled, Decimal("0"))) if unsettled_orig > 0 and pool > 0 else Decimal("0")
        )
        pool -= pool_take
        remaining_orig = max(Decimal("0"), unsettled_orig - pool_take)
        remaining_carrying = carrying_unsettled - pool_take
        result[inv.pk] = (
            (owed_orig + cumulative).quantize(CENT, rounding=ROUND_HALF_UP),
            remaining_carrying.quantize(CENT, rounding=ROUND_HALF_UP),
            remaining_orig,
        )
    opening_consumed -= advance_initial - advance
    result["_opening_consumed"] = opening_consumed
    # استرداد نقدي أكبر مما سدده إيصاله (بلا فواتير مفتوحة تكفي):
    # رصيد مدين للعميل بلا فاتورة — يبقى مستحقًا ولا يُسقط.
    result["_refund_leftover"] = refund_leftover
    # نقد محصَّل لم تجد له فاتورة: رصيد لصالح العميل (دفعة مقدمة) — يُعلن
    # بدل أن يضيع، ويُستهلك تلقائيًا في أول فاتورة قادمة.
    result["_pool_leftover"] = max(pool, Decimal("0")).quantize(CENT, rounding=ROUND_HALF_UP)
    return result


def customer_outstanding(company, customer) -> Decimal:
    """رصيد العميل المستحق بالقيمة الدفترية: افتتاحي + متبقي الفواتير
    الآجلة المرحّلة (أصلي + إعادة تقييم) − مرتجعات آجلة بلا فاتورة.

    إيصال معكوس قيده مستثنًى — أثره المحاسبي ملغًى فيعود المستحق
    كما كان؛ فيطابق المستحق رصيد 1100 وكشف العميل وشاشة الشريك.
    """
    posted_credit_ids = SalesInvoice.objects.filter(
        company=company,
        customer=customer,
        payment_method=SalesInvoice.PaymentMethod.CREDIT,
        status=SalesInvoice.Status.POSTED,
    ).values("pk")
    unlinked_returns = (
        SalesReturn.objects.filter(
            company=company,
            customer=customer,
            status=SalesReturn.Status.POSTED,
        )
        .filter(effective_linked_journal_q("journal_entry"))
        .exclude(sales_invoice_id__in=posted_credit_ids)
        .select_related("sales_invoice", "company")
    )
    # بصافي خصم المنبع كما في قيد المرتجع على 1100.
    unlinked_returns = sum((sales_return_ar_amount(ret) for ret in unlinked_returns), Decimal("0"))
    carrying = _customer_invoice_carrying_remaining(company, customer)
    opening_consumed = carrying.pop("_opening_consumed", Decimal("0"))
    refund_leftover = carrying.pop("_refund_leftover", Decimal("0"))
    # بند «زيادة الشيك عن المديونية»: الباقي بعد كل الفواتير رصيد لصالح
    # العميل — يُخصم فيظهر المستحق دائنًا كما في ١١٠٠، لا صفرًا.
    pool_leftover = carrying.pop("_pool_leftover", Decimal("0"))
    remaining = sum((rem for _owed, rem, _orig in carrying.values()), Decimal("0"))
    # مقاصة مبادلة عربية (بند ٥٤): مدين 2000 / دائن 1100 بلا إيصال، فلا
    # يراها مساعد القيمة الدفترية — تُخصم هنا ليطابق المستحق رصيد 1100.
    from cartrade.services import tradein_customer_offsets

    return (
        (customer.opening_balance or Decimal("0"))
        - opening_consumed
        + remaining
        - unlinked_returns
        + refund_leftover
        - pool_leftover
        - tradein_customer_offsets(company, customer)
    ).quantize(CENT, rounding=ROUND_HALF_UP)


# ---------------------------------------------------------------------------
# حالة سداد الفواتير — للعرض فقط (لا تغيّر أي ترحيل).
#
# حقيقة الربط: دفعات الفاتورة (SalesPayment) مربوطة بالفاتورة مباشرة
# (تُنشأ عند ترحيل فاتورة نقدي/بنك/مختلط)، أما إيصالات التحصيل
# (CustomerReceipt) فعلى مستوى العميل بلا ربط بفاتورة — والمرتجعات
# مربوطة بالفاتورة (SalesReturn.sales_invoice).
# لذلك تُحسب حالة السداد كالتالي:
# - دفعة مباشرة على الفاتورة + تخصيص إيصالات العميل بتسلسل الأقدم
#   أولًا (FIFO) على فواتيره الآجلة المرحّلة المفتوحة.
# - إيصال التحصيل يستهلك أولًا الرصيد الافتتاحي للعميل (أقدم دين)،
#   ثم الفواتير من الأقدم — لأن حارس التحصيل يحسب المستحق شاملًا
#   الرصيد الافتتاحي، فالإيصال قد يكون سداده لا سداد فاتورة.
# - مرتجع مرحّل مربوط بالفاتورة يخفّض المستحق عليها بصافي خصم
#   المنبع — بشرط أن يمس الذمة فعلًا: مرتجع آجل (بلا خزينة) على
#   فاتورة آجلة، كما في الأعمار وكشف العميل و1100. مرتجع نقدي
#   (من الخزينة) على فاتورة آجلة ردّ نقدًا ولم يمس 1100، فلا
#   يخفّض مستحقها هنا وإلا اختلفت الحالة عن الدفاتر. أما فاتورة
#   نقدي/بنك/مختلط فمرتجعها النقدي يخفّض مستحقها: أُرجعت بالكامل
#   فمستحقها صفر وحالتها "مرتجعة"، لا "غير مسددة". والمدفوع يُحسب
#   بما لا يتجاوز المستحق بعد المرتجعات.
# - فاتورة معكوسة ليست "غير مسددة" — حالتها معكوسة ومغلقة.
# - فاتورة غير مرحّلة بعد (مسودة/بانتظار/معتمدة/مرفوضة) لا حالة سداد
#   لها (لا شيء مستحق عليها بعد).
# ---------------------------------------------------------------------------

PAYMENT_STATUS_PAID = "paid"
PAYMENT_STATUS_PAID_WITH_RETURN = "paid_with_return"
PAYMENT_STATUS_PARTIAL = "partial"
PAYMENT_STATUS_UNPAID = "unpaid"
PAYMENT_STATUS_REVERSED = "reversed"
PAYMENT_STATUS_RETURNED = "returned"


class _InvoiceRow:
    """صف فاتورة بأعمدة الحساب فقط — بديل خفيف عن كائن الفاتورة الكامل.

    خرائط السداد والقيمة الدفترية تُبنى لكل فواتير الشركة مرة واحدة،
    فتحميل كل فاتورة ككائن (أربعون حقلًا بينها نصوص وJSON) كان يُنشئ
    عشرات الآلاف من الكائنات لكل فتحة لوحة. الصف هنا يحمل ما تقرأه
    الخريطتان فعلًا، ويُرفض أي حقل زائد بخطأ صريح بدل استعلام صامت لكل
    صف (وهو ما حدث حين جرّبنا تأجيل الحقول بـ only).
    """

    __slots__ = (
        "pk",
        "customer_id",
        "invoice_date",
        "due_date",
        "total",
        "wht_amount",
        "status",
        "currency_id",
        "branch_id",
        "company",
    )

    def __init__(self, row, company=None):
        # الشركة كائن محمّل عند المستدعي: مسار القيمة الدفترية يقرأ
        # ``invoice.company.currency_id`` فلا يجوز أن يفتح استعلامًا لكل صف.
        self.company = company
        self.pk = row["id"]
        self.customer_id = row["customer_id"]
        self.invoice_date = row["invoice_date"]
        self.due_date = row["due_date"]
        self.total = row["total"]
        self.wht_amount = row["wht_amount"]
        self.status = row["status"]
        self.currency_id = row["currency_id"]
        self.branch_id = row["branch_id"]

    @property
    def id(self):
        """الاسم الذي يقرأه تقرير الأعمار (`inv.id`) — نفس المفتاح."""
        return self.pk


_INVOICE_ROW_FIELDS = (
    "id",
    "customer_id",
    "invoice_date",
    "due_date",
    "total",
    "wht_amount",
    "status",
    "currency_id",
    "branch_id",
)


def _invoice_rows(queryset, company=None):
    """الفواتير كصفوف خفيفة (نفس ترتيب الاستعلام)."""
    return [_InvoiceRow(row, company) for row in queryset.values(*_INVOICE_ROW_FIELDS)]


def _cheque_settlement_maps(company, *, as_of_date=None, branch=None, posted_for, customer_id=None):
    """{معرّف العميل: {معرّف الفاتورة: ما سدّدته شيكاته}} و{العميل: الباقي المحصَّل}.

    مصدر واحد للشيكات في خريطة حالة السداد: نفس `_post_dated_received_settlements`
    الذي يغذي متبقي التوزيع والأعمار، فيتفق رقم الشاشة مع منطق التوزيع.
    `posted_for(معرّف العميل)` يعيد فواتيره المرحّلة — من الذاكرة في المسار
    المحمّل مسبقًا، فلا استعلام لكل عميل.
    """
    from collections import defaultdict

    from cheques.models import Cheque as _Cheque

    settlements = _post_dated_received_settlements(
        company, as_of_date=as_of_date, branch=branch, customer_id=customer_id
    )
    stored = defaultdict(dict)
    pool = defaultdict(Decimal)
    # الشيكات التي لم تُصفَّ بعد: سدادٌ مسجَّل والنقد لم يدخل. تُجمع للفاتورة
    # ليعرضها الوسم على الشاشة، فلا يقرأ المحاسب «مدفوعة» ويحسب الفلوس وصلت.
    pending = defaultdict(lambda: defaultdict(list))
    invoices_by_customer = {}
    for settlement in settlements:
        settlement_customer_id = settlement["customer_id"]
        if settlement_customer_id not in invoices_by_customer:
            invoices_by_customer[settlement_customer_id] = {inv.pk: inv for inv in posted_for(settlement_customer_id)}
        invoice = invoices_by_customer[settlement_customer_id].get(settlement["invoice_id"])
        if invoice is None:
            pool[settlement_customer_id] += settlement["amount"]
            continue
        # الخطة لا تُسدد فوق مستحق الفاتورة: الزيادة نقد محصَّل يُوزَّع FIFO.
        owed = invoice.total - (invoice.wht_amount or Decimal("0"))
        already = stored[settlement_customer_id].get(invoice.pk, Decimal("0"))
        take = min(settlement["amount"], max(owed - already, Decimal("0")))
        if take > 0:
            stored[settlement_customer_id][invoice.pk] = already + take
            if settlement.get("cheque_status") != _Cheque.Status.CLEARED:
                pending[settlement_customer_id][invoice.pk].append(
                    {
                        "number": settlement.get("cheque_number") or "",
                        "due_date": str(settlement.get("cheque_due_date") or ""),
                        "amount": str(take),
                    }
                )
        if settlement["amount"] - take > 0:
            pool[settlement_customer_id] += settlement["amount"] - take
    return stored, pool, pending


def _advance_allocations_effective_by_invoice(company, *, as_of_date=None, branch=None, invoice_ids=None):
    """مبلغ كل تخصيص مقدم فعّال حتى تاريخ القطع — واعي بتاريخ العكس وإعادة التفعيل.

    القاعدة (قرار أحمد ١ يناير): التخصيص يُخصم قبل تاريخ عكس قيده، ولا يُخصم
    من تاريخ العكس ورايحًا، ويعود يُخصم من تاريخ إعادة تفعيل العكس (عكس
    العكس). الفحص القديم (`effective_linked_journal_q`) كان يمسح التخصيص من
    كل التواريخ بمجرد وجود عكس، فتقرير تاريخي يسبق العكس يخالف الأستاذ.

    بلا `as_of_date` (الحالة الراهنة) تُطبَّق كل القلبات: المعكوس الآن لا يُخصم.
    """
    from accounting.services import entry_active_as_of, journal_reversal_flips

    qs = CustomerAdvanceAllocation.objects.filter(invoice__company=company)
    if invoice_ids is not None:
        qs = qs.filter(invoice_id__in=invoice_ids)
    if branch is not None:
        qs = qs.filter(invoice__branch=branch)
    rows = list(
        qs.values(
            "invoice_id", "allocation_date", "amount", "settled_base", "journal_entry_id", "journal_entry__status"
        )
    )
    flips = journal_reversal_flips([row["journal_entry_id"] for row in rows])
    totals = {}
    for row in rows:
        if as_of_date is not None and row["allocation_date"] > as_of_date:
            continue
        if not entry_active_as_of(
            row["journal_entry_id"],
            flips,
            as_of_date if as_of_date is not None else clock_today(),
            row["journal_entry__status"],
        ):
            continue
        amount = row["settled_base"] if row["settled_base"] is not None else row["amount"]
        totals[row["invoice_id"]] = totals.get(row["invoice_id"], Decimal("0")) + amount
    return totals


def _payment_map_prefetch(company, customer_ids, as_of_date=None, branch=None, customers=None):
    """بيانات خريطة السداد لكل العملاء — استعلامات مجمّعة بدل ٥ لكل عميل.

    تقرير الأعمار واللوحة ينادون `sales_invoice_payment_map` بكل فواتير
    الشركة، فكانت الدالة تعيد بناء نفس الخريطة لكل عميل باستعلامات
    (فواتير/مرتجعات/دفعات/تخصيصات/إيصالات/افتتاحي/مرتجعات بلا فاتورة).
    هنا تُحمَّل كلها مرة واحدة لكل الشركة، والحساب نفسه لا يتغيّر.
    """
    from collections import defaultdict

    from django.db.models import F, Sum
    from django.db.models.functions import Coalesce
    from partners.models import Customer

    customer_ids = [cid for cid in customer_ids if cid is not None]
    posted = defaultdict(list)
    posted_qs = (
        SalesInvoice.objects.filter(company=company, customer_id__in=customer_ids)
        .filter(_invoice_active_as_of_q(SalesInvoice, as_of_date))
        .order_by("invoice_date", "id")
    )
    if as_of_date is not None:
        posted_qs = posted_qs.filter(invoice_date__lte=as_of_date)
    if branch is not None:
        posted_qs = posted_qs.filter(branch=branch)
    for invoice in _invoice_rows(posted_qs, company):
        posted[invoice.customer_id].append(invoice)
    posted_ids = [inv.pk for group in posted.values() for inv in group]

    returns = defaultdict(dict)
    returns_doc = defaultdict(dict)
    returns_qs = (
        SalesReturn.objects.filter(
            company=company,
            customer_id__in=customer_ids,
            sales_invoice__isnull=False,
        )
        .filter(_invoice_active_as_of_q(SalesReturn, as_of_date))
        .filter(effective_linked_journal_q("journal_entry"))
        .select_related("sales_invoice", "company")
    )
    if as_of_date is not None:
        returns_qs = returns_qs.filter(return_date__lte=as_of_date)
    if branch is not None:
        returns_qs = returns_qs.filter(branch=branch)
    for ret in returns_qs:
        per_customer = returns[ret.customer_id]
        per_customer[ret.sales_invoice_id] = per_customer.get(ret.sales_invoice_id, Decimal("0")) + (
            sales_return_ar_amount(ret)
        )
        per_doc = returns_doc[ret.customer_id]
        per_doc[ret.sales_invoice_id] = per_doc.get(ret.sales_invoice_id, Decimal("0")) + (sales_return_net_amount(ret))

    direct = {
        row["invoice_id"]: row["total"] or Decimal("0")
        for row in SalesPayment.objects.filter(invoice_id__in=posted_ids)
        .values("invoice_id")
        .annotate(total=Sum("amount"))
    }

    active_receipt_ids = None
    if as_of_date is None:
        stored_qs = ReceiptAllocation.objects.filter(invoice_id__in=posted_ids).filter(
            effective_linked_journal_q("receipt__treasury_transaction__journal_entry")
        )
    else:
        # إيصال عُكس بعد التقرير كان قائمًا فيه: التصفية بتاريخ العكس.
        active_receipt_ids = _active_receipt_ids_as_of(
            company, as_of_date=as_of_date, customer_ids=customer_ids, branch=branch
        )
        stored_qs = ReceiptAllocation.objects.filter(invoice_id__in=posted_ids, receipt_id__in=active_receipt_ids)
    if branch is not None:
        stored_qs = stored_qs.filter(invoice__branch=branch)
    # استرداد نقدي على إيصال يعيد فتح ما سدده (A4) — يُخصم تناسبيًا من
    # تخصيصات إيصاله قبل حساب المتبقي.
    refunds = _customer_refunds_by_receipt(company, customer_ids=customer_ids, as_of_date=as_of_date, branch=branch)
    allocation_rows = defaultdict(list)
    for row in stored_qs.values("receipt__customer_id", "receipt_id", "invoice_id").annotate(
        total=Sum(Coalesce(F("settled_base"), F("amount")))
    ):
        allocation_rows[row["receipt__customer_id"]].append(row)
    stored = defaultdict(Decimal)
    refund_leftover = defaultdict(Decimal)
    for customer_id, rows in allocation_rows.items():
        netted, leftover = _net_allocations_by_refunds(rows, refunds, customer_id)
        for invoice_id, amount in netted.items():
            stored[invoice_id] += amount
        refund_leftover[customer_id] += leftover
    # تخصيصات الدفعات المقدمة (مدين 2140 / دائن 1100) تخفض متبقي فاتورتها.
    for invoice_id, amount in _advance_allocations_effective_by_invoice(
        company, as_of_date=as_of_date, branch=branch
    ).items():
        stored[invoice_id] += amount

    # خصومات مطالبات الشركة المرحّلة على فواتير (مدين ٢١٢٠ / دائن ١١٠٠):
    # سداد غير نقدي يخفّض متبقي الفاتورة — منفصل عن النقد فلا يُقرأ «مدفوعًا».
    from logistics.services import claim_discounts_by_invoice

    discounts = {}
    for invoice_id, amount in claim_discounts_by_invoice(
        company, posted_ids, as_of_date=as_of_date, branch=branch
    ).items():
        discounts[invoice_id] = discounts.get(invoice_id, Decimal("0")) + amount

    allocated = defaultdict(set)
    allocated_qs = ReceiptAllocation.objects.filter(receipt__company=company, receipt__customer_id__in=customer_ids)
    if as_of_date is not None:
        allocated_qs = allocated_qs.filter(receipt__receipt_date__lte=as_of_date)
    if branch is not None:
        allocated_qs = allocated_qs.filter(receipt__branch=branch)
    for customer_id, receipt_id in allocated_qs.values_list("receipt__customer_id", "receipt_id"):
        allocated[customer_id].add(receipt_id)

    # تخصيصات كل إيصال لمقارنتها بنقده المتبقي بعد الاسترداد (A13).
    allocated_by_receipt = defaultdict(Decimal)
    for customer_id, rows in allocation_rows.items():
        for row in rows:
            allocated_by_receipt[(customer_id, row["receipt_id"])] += row["total"] or Decimal("0")

    pool = defaultdict(Decimal)
    if active_receipt_ids is None and as_of_date is not None:
        active_receipt_ids = _active_receipt_ids_as_of(
            company, as_of_date=as_of_date, customer_ids=customer_ids, branch=branch
        )
    pool_qs = CustomerReceipt.objects.filter(company=company, customer_id__in=customer_ids).select_related(
        "treasury_transaction__journal_entry"
    )
    if as_of_date is not None:
        pool_qs = pool_qs.filter(receipt_date__lte=as_of_date)
    if branch is not None:
        pool_qs = pool_qs.filter(branch=branch)
    for receipt in pool_qs:
        if receipt.pk in allocated.get(receipt.customer_id, ()):
            continue
        if active_receipt_ids is not None:
            if receipt.pk not in active_receipt_ids:
                continue
        elif not treasury_journal_is_effective(receipt.treasury_transaction):
            continue
        # النقد المحصَّل = مبلغ الإيصال، ناقص استرداداته، ناقص ما سدده من
        # فواتير — والمتبقي يدخل المجمع (A13).
        receipt_total = receipt.amount
        refund = refunds.get((receipt.customer_id, receipt.pk), Decimal("0"))
        cash = max(Decimal("0"), receipt_total - refund)
        settled = min(cash, allocated_by_receipt.get((receipt.customer_id, receipt.pk), Decimal("0")))
        pool[receipt.customer_id] += cash - settled
        refund_leftover[receipt.customer_id] += max(Decimal("0"), refund - receipt_total)

    pool_returns = defaultdict(Decimal)
    unlinked_qs = (
        SalesReturn.objects.filter(
            company=company,
            customer_id__in=customer_ids,
            status=SalesReturn.Status.POSTED,
            sales_invoice__isnull=True,
        )
        .filter(effective_linked_journal_q("journal_entry"))
        .select_related("sales_invoice", "company")
    )
    if as_of_date is not None:
        unlinked_qs = unlinked_qs.filter(return_date__lte=as_of_date)
    if branch is not None:
        unlinked_qs = unlinked_qs.filter(branch=branch)
    for ret in unlinked_qs:
        pool_returns[ret.customer_id] += sales_return_ar_amount(ret)

    # المستدعي الذي حمّل العملاء أصلًا (تقرير الأعمار) يمرّرهم فلا يُعاد
    # استعلامهم؛ بلا تمرير يُحمَّلون هنا كما كان.
    if customers is None:
        # الرصيد الافتتاحي يُحتسب في المسار الكامل وحده (بلا فرع)، فطلب
        # العملاء في تقرير مقيَّد بفرع استعلامٌ بلا مستخدم.
        if branch is None:
            customers = {cust.pk: cust for cust in Customer.objects.filter(company=company, pk__in=customer_ids)}
        else:
            customers = {}
    _cheque_maps = _cheque_settlement_maps(
        company,
        as_of_date=as_of_date,
        branch=branch,
        posted_for=lambda cid: posted.get(cid, []),
    )
    return {
        "posted": posted,
        "returns": returns,
        "returns_doc": returns_doc,
        "direct": direct,
        "stored": stored,
        "discounts": discounts,
        "allocated": allocated,
        "pool": pool,
        "refund_leftover": refund_leftover,
        "pool_returns": pool_returns,
        "customers": customers,
        # تسويات الشيكات: تُحسب مرة واحدة لكل الشركة، وإلا صار كل عميل
        # استعلامات إضافية في تقرير الأعمار (نفس تكلفة ما أُلغيت هنا).
        "cheque_stored": _cheque_maps[0],
        "cheque_pool": _cheque_maps[1],
        "cheque_pending": _cheque_maps[2],
    }


def sales_invoice_payment_map(company, invoices, as_of_date=None, branch=None, prefetched=None):
    """خريطة {معرّف الفاتورة: {payment_status, paid_amount, remaining_amount, excess_amount}}.

    تُحسب لكل عميل مرة واحدة: كل فواتيره الآجلة المرحّلة (لاكتمال
    التخصيص عبر الصفحات)، وإيصالاته، ومرتجعاته — فلا استعلامات N+1.
    as_of_date اختياري: فواتير ومرتجعات وتحصيلات (مخصصة ومجمعة)
    حتى ذلك التاريخ فقط، فلا تتسرب تسويات لاحقة إلى معاينة تاريخية
    (إعادة تقييم عملة مثلًا). None = السلوك الحالي بلا حد تاريخي.
    الدفعات المباشرة (SalesPayment) بلا تاريخ مستقل — تنشأ مع ترحيل
    فاتورتها، فتصفية الفواتير بالتاريخ تصفيها ضمنًا.
    """
    from django.db.models import Sum

    invoices = list(invoices)
    result = {}
    if not invoices:
        return result
    by_customer = {}
    for inv in invoices:
        by_customer.setdefault(inv.customer_id, []).append(inv)
    for customer_id, requested in by_customer.items():
        # كل الفواتير المرحّلة للعميل (للتخصيص الصحيح مهما كانت الصفحة).
        if prefetched is not None:
            # بيانات محمّلة مسبقًا لكل العملاء (تقرير الأعمار واللوحة):
            # نفس الحساب بلا استعلام لكل عميل — انظر _payment_map_prefetch.
            posted = prefetched["posted"].get(customer_id, [])
            returns = prefetched["returns"].get(customer_id, {})
            returns_doc = prefetched["returns_doc"].get(customer_id, {})
            direct = prefetched["direct"]
            stored = prefetched["stored"]
            # نفس شكل المسار غير المحمّل مسبقًا: الخصم غير النقدي منفصل.
            discounts = {k: v for k, v in prefetched.get("discounts", {}).items() if k in {i.pk for i in posted}}
            allocated_receipt_ids = prefetched["allocated"].get(customer_id, set())
            pool = prefetched["pool"].get(customer_id, Decimal("0"))
            cust = prefetched["customers"].get(customer_id)
            opening_balance = (cust.opening_balance or Decimal("0")) if cust and branch is None else Decimal("0")
            pool -= min(pool, opening_balance)
            pool_returns = prefetched["pool_returns"].get(customer_id, Decimal("0"))
        else:
            # كل الفواتير المرحّلة للعميل (للتخصيص الصحيح مهما كانت الصفحة).
            posted_qs = (
                SalesInvoice.objects.filter(company=company, customer_id=customer_id)
                .filter(_invoice_active_as_of_q(SalesInvoice, as_of_date))
                .order_by("invoice_date", "id")
            )
            if as_of_date is not None:
                posted_qs = posted_qs.filter(invoice_date__lte=as_of_date)
            if branch is not None:
                posted_qs = posted_qs.filter(branch=branch)
            posted = list(posted_qs)
            posted_ids = [i.pk for i in posted]
            # المرتجعات المرحّلة المرتبطة بفاتورة — أي مرتجع (آجل أو نقدي)
            # يخفّض المستحق على الفاتورة.
            returns_qs = (
                SalesReturn.objects.filter(
                    company=company,
                    customer_id=customer_id,
                    sales_invoice__isnull=False,
                )
                .filter(_invoice_active_as_of_q(SalesReturn, as_of_date))
                .filter(effective_linked_journal_q("journal_entry"))
            )
            if as_of_date is not None:
                returns_qs = returns_qs.filter(return_date__lte=as_of_date)
            if branch is not None:
                returns_qs = returns_qs.filter(branch=branch)
            # بصافي خصم المنبع، وبنفس شروط الأعمار/الكشف/1100: مرتجع
            # الخزينة على فاتورة آجلة لا يمس الذمة فلا يخفّض مستحقها؛
            # على فاتورة نقدي/بنك/مختلط يخفّضه (حالة "مرتجعة").
            returns = {}
            returns_doc = {}
            for ret in returns_qs.select_related("sales_invoice", "company"):
                returns[ret.sales_invoice_id] = returns.get(
                    ret.sales_invoice_id, Decimal("0")
                ) + sales_return_ar_amount(ret)
                returns_doc[ret.sales_invoice_id] = returns_doc.get(
                    ret.sales_invoice_id, Decimal("0")
                ) + sales_return_net_amount(ret)
            # الدفعات المباشرة على الفواتير.
            direct = {
                row["invoice_id"]: row["total"] or Decimal("0")
                for row in SalesPayment.objects.filter(invoice_id__in=posted_ids)
                .values("invoice_id")
                .annotate(total=Sum("amount"))
            }
            # التخصيصات المخزَّنة (سداد فواتير محددة) — تُحسب كما هي،
            # ولا تدخل في تجمع FIFO. تخصيصات إيصالات معكوسة قيدها
            # مستثناة: أثرها المحاسبي ملغًى.
            from django.db.models import F
            from django.db.models.functions import Coalesce

            active_receipt_ids = None
            if as_of_date is None:
                stored_qs = ReceiptAllocation.objects.filter(invoice_id__in=posted_ids).filter(
                    effective_linked_journal_q("receipt__treasury_transaction__journal_entry")
                )
            else:
                # إيصال عُكس بعد التقرير كان قائمًا فيه: التصفية بتاريخ العكس.
                active_receipt_ids = _active_receipt_ids_as_of(
                    company, as_of_date=as_of_date, customer_id=customer_id, branch=branch
                )
                stored_qs = ReceiptAllocation.objects.filter(
                    invoice_id__in=posted_ids, receipt_id__in=active_receipt_ids
                )
            if branch is not None:
                stored_qs = stored_qs.filter(invoice__branch=branch)
            # استرداد نقدي على إيصال يعيد فتح ما سدده (A4).
            refunds = _customer_refunds_by_receipt(
                company, customer_ids=[customer_id], as_of_date=as_of_date, branch=branch
            )
            stored, refund_leftover = _net_allocations_by_refunds(
                list(
                    stored_qs.values("receipt_id", "invoice_id").annotate(
                        total=Sum(Coalesce(F("settled_base"), F("amount")))
                    )
                ),
                refunds,
                customer_id,
            )
            # تخصيصات الدفعات المقدمة على هذه الفواتير: سداد حقيقي (مدين
            # 2140 / دائن 1100) يُحسب مدفوعًا مثل تخصيص الإيصال، وإلا
            # ظهرت فاتورة مسدَّدة بالمقدم «غير مسددة».
            for invoice_id, amount in _advance_allocations_effective_by_invoice(
                company, as_of_date=as_of_date, branch=branch, invoice_ids=posted_ids
            ).items():
                stored[invoice_id] = stored.get(invoice_id, Decimal("0")) + amount
            # خصومات مطالبات الشركة المرحّلة على فواتير (مدين ٢١٢٠ / دائن
            # ١١٠٠): سداد غير نقدي، من مستند التسوية القائم بلا نقد.
            from logistics.services import claim_discounts_by_invoice

            # خصم المطالبة سداد غير نقدي: يُحفظ منفصلًا عن النقد فلا يظهر
            # «مدفوعًا» في أي شاشة أو تقرير نقدي.
            discounts = {}
            for invoice_id, amount in claim_discounts_by_invoice(
                company, posted_ids, as_of_date=as_of_date, branch=branch
            ).items():
                discounts[invoice_id] = discounts.get(invoice_id, Decimal("0")) + amount
            # مجمع الإيصالات (بلا ربط بفاتورة) — يُخصَّص FIFO.
            # الإيصالات ذات التخصيصات المخزَّنة مستثناة من التجمع (مجموع
            # تخصيصاتها يساوي مبلغها تمامًا)، فلا تُحسب مرتين.
            # إيصال معكوس قيده مستثنًى من التجمع.
            allocated_qs = ReceiptAllocation.objects.filter(
                receipt__company=company,
                receipt__customer_id=customer_id,
            )
            if as_of_date is not None:
                allocated_qs = allocated_qs.filter(receipt__receipt_date__lte=as_of_date)
            if branch is not None:
                allocated_qs = allocated_qs.filter(receipt__branch=branch)
            allocated_receipt_ids = set(allocated_qs.values_list("receipt_id", flat=True))
            pool_qs = (
                CustomerReceipt.objects.filter(
                    company=company,
                    customer_id=customer_id,
                )
                .exclude(pk__in=allocated_receipt_ids)
                .select_related("treasury_transaction__journal_entry")
            )
            if as_of_date is not None:
                pool_qs = pool_qs.filter(receipt_date__lte=as_of_date)
            if branch is not None:
                pool_qs = pool_qs.filter(branch=branch)
            pool = Decimal("0")
            if active_receipt_ids is None and as_of_date is not None:
                active_receipt_ids = _active_receipt_ids_as_of(
                    company, as_of_date=as_of_date, customer_id=customer_id, branch=branch
                )
            for receipt in pool_qs:
                if active_receipt_ids is not None:
                    if receipt.pk not in active_receipt_ids:
                        continue
                elif not treasury_journal_is_effective(receipt.treasury_transaction):
                    continue
                amount = receipt.settled_base if receipt.settled_base is not None else receipt.amount
                refund = refunds.get((customer_id, receipt.pk), Decimal("0"))
                if refund > 0:
                    reduce = min(refund, amount)
                    pool += amount - reduce
                    refund_leftover += refund - reduce
                else:
                    pool += amount
            # الرصيد الافتتاحي أولًا (أقدم دين على العميل).
            cust = None
            if customer_id is not None:
                from partners.models import Customer

                cust = Customer.objects.filter(company=company, pk=customer_id).first()
                opening_balance = (cust.opening_balance or Decimal("0")) if cust and branch is None else Decimal("0")
            else:
                opening_balance = Decimal("0")
            pool -= min(pool, opening_balance)
            # مرتجعات آجلة مرحّلة بلا فاتورة مربوطة: مجمع يُخصم FIFO من
            # متبقي فواتير العميل (كأعمار الديون) — قيدها خفّض 1100،
            # فبدون خصمها هنا يبقى مجموع المتبقي أكبر من رصيد 1100.
            # مرتجع الخزينة بلا فاتورة ردّ نقدًا ولم يمس 1100 فلا يدخل.
            unlinked_qs = SalesReturn.objects.filter(
                company=company,
                customer_id=customer_id,
                status=SalesReturn.Status.POSTED,
                sales_invoice__isnull=True,
            ).filter(effective_linked_journal_q("journal_entry"))
            if as_of_date is not None:
                unlinked_qs = unlinked_qs.filter(return_date__lte=as_of_date)
            if branch is not None:
                unlinked_qs = unlinked_qs.filter(branch=branch)
            pool_returns = sum(
                (sales_return_ar_amount(ret) for ret in unlinked_qs.select_related("sales_invoice", "company")),
                Decimal("0"),
            )
        # الشيكات سدادٌ بقيد مباشر بلا إيصال عميل: الشيك المؤجل المستلَم
        # والشيك العادي المودَع للتحصيل. مصدرها نفسه الذي يغذي متبقي
        # التوزيع والأعمار، فبلا إدخالها هنا تظهر الفاتورة المغطاة بشيك
        # كامل «غير مدفوعة» بمتبقٍّ كامل بينما `invoice_remaining_for_allocation`
        # يعدّها مسدَّدة.
        stored = dict(stored)
        if prefetched is not None:
            cheque_stored = prefetched["cheque_stored"].get(customer_id, {})
            cheque_pool = prefetched["cheque_pool"].get(customer_id, Decimal("0"))
            cheque_pending = prefetched.get("cheque_pending", {}).get(customer_id, {})
        else:
            cheque_maps = _cheque_settlement_maps(
                company,
                as_of_date=as_of_date,
                branch=branch,
                posted_for=lambda _customer_id: posted,
                customer_id=customer_id,
            )
            cheque_stored = cheque_maps[0].get(customer_id, {})
            cheque_pool = cheque_maps[1].get(customer_id, Decimal("0"))
            cheque_pending = cheque_maps[2].get(customer_id, {})
        for cheque_invoice_id, cheque_amount in cheque_stored.items():
            stored[cheque_invoice_id] = stored.get(cheque_invoice_id, Decimal("0")) + cheque_amount
        # الباقي غير الموزَّع من الشيك نقدٌ محصَّل، فيُوزَّع FIFO كأي تحصيل.
        pool += cheque_pool
        # التخصيص: الأقدم أولًا، بما لا يتجاوز المتبقي على كل فاتورة.
        allocated = {}
        for inv in posted:
            owed = (inv.total - (inv.wht_amount or Decimal("0")) - returns.get(inv.pk, Decimal("0"))).quantize(
                CENT, rounding=ROUND_HALF_UP
            )
            paid_direct = direct.get(inv.pk, Decimal("0"))
            paid_stored = stored.get(inv.pk, Decimal("0"))
            discount = discounts.get(inv.pk, Decimal("0"))
            remaining = (owed - paid_direct - paid_stored - discount).quantize(CENT, rounding=ROUND_HALF_UP)
            if remaining > 0 and pool_returns > 0:
                take_r = min(remaining, pool_returns)
                remaining -= take_r
                pool_returns -= take_r
                owed -= take_r
            take = Decimal("0")
            if remaining > 0 and pool > 0:
                take = min(remaining, pool)
                pool -= take
            paid_raw = (paid_direct + paid_stored + take).quantize(CENT, rounding=ROUND_HALF_UP)
            # الزائد نقد بحت: الخصم لا يصنع فائضًا للعميل.
            discount = min(discount, max(owed - paid_raw, Decimal("0")))
            # مرتجع بعد السداد يخفّض المستحق تحت المدفوع: المدفوع
            # يُسقَّف بالمستحق، والفرق فائض (مقدم للعميل) لا يختفي.
            excess = max(paid_raw - owed, Decimal("0")).quantize(CENT, rounding=ROUND_HALF_UP)
            paid = min(paid_raw, max(owed, Decimal("0")))
            allocated[inv.pk] = (owed, paid, excess)
        # المتبقي هنا بالأصلي (قبل فروق إعادة التقييم) عمدًا: معاينة
        # إعادة التقييم وحساب الفرق المحقق يعتمدان على هذا المعنى،
        # وفاتورة أجنبية يُحصَّل متبقيها الأصلي نقدًا ويذهب الفرق
        # إلى 4710/5710 عند التحصيل. القيمة الدفترية (المطابقة
        # لرصيد 1100) مكانها customer_outstanding وكشف الشريك، لا
        # هذه الخريطة — خلاف خريطة الموردين (بالقيمة الدفترية).
        for inv in requested:
            if inv.status == SalesInvoice.Status.REVERSED:
                result[inv.pk] = {
                    "payment_status": PAYMENT_STATUS_REVERSED,
                    "pending_cheque_amount": Decimal("0"),
                    "pending_cheques": [],
                    "paid_amount": Decimal("0"),
                    "discount_amount": Decimal("0"),
                    "remaining_amount": Decimal("0"),
                    "excess_amount": Decimal("0"),
                    "returned_amount": Decimal("0"),
                }
            elif inv.status != SalesInvoice.Status.POSTED:
                # مستند لم يُرحَّل بعد (مسودة/بانتظار الاعتماد/معتمدة): لا
                # دفعات ولا تخصيصات، فالمستحق هو إجمالي الفاتورة. كان صفرًا
                # فتظهر المسودة «مستحق صافي = 0» أي كأنها مسددة قبل الترحيل.
                unposted = inv.status in (
                    SalesInvoice.Status.DRAFT,
                    SalesInvoice.Status.PENDING_APPROVAL,
                    SalesInvoice.Status.APPROVED,
                )
                result[inv.pk] = {
                    "payment_status": PAYMENT_STATUS_UNPAID if unposted else None,
                    "paid_amount": Decimal("0"),
                    "discount_amount": Decimal("0"),
                    "remaining_amount": (inv.total or Decimal("0")) if unposted else Decimal("0"),
                    "excess_amount": Decimal("0"),
                    "returned_amount": Decimal("0"),
                    "pending_cheque_amount": Decimal("0"),
                    "pending_cheques": [],
                }
            else:
                owed, paid, excess = allocated.get(inv.pk, (inv.total, Decimal("0"), Decimal("0")))
                discount = discounts.get(inv.pk, Decimal("0"))
                # المتبقي = المستحق − المسدد نقدًا − المخصوم بمقاصة.
                remaining = max(owed - paid - discount, Decimal("0")).quantize(CENT, rounding=ROUND_HALF_UP)
                owed_doc = (
                    inv.total - (inv.wht_amount or Decimal("0")) - returns_doc.get(inv.pk, Decimal("0"))
                ).quantize(CENT, rounding=ROUND_HALF_UP)
                if owed <= 0 or owed_doc <= 0:
                    status = PAYMENT_STATUS_RETURNED
                elif paid + discount <= 0:
                    status = PAYMENT_STATUS_UNPAID
                elif paid + discount >= owed:
                    # فاتورة مسددة عليها مرتجع: «مسدد» وحدها تخفي المرتجع
                    # عن المراجع، فيظهر إجمالي الفاتورة بلا أثر للرد.
                    status = (
                        PAYMENT_STATUS_PAID_WITH_RETURN
                        if returns_doc.get(inv.pk, Decimal("0")) > 0
                        else PAYMENT_STATUS_PAID
                    )
                else:
                    status = PAYMENT_STATUS_PARTIAL
                # الشيك المستلَم غير المصفّى: الحالة تبقى «مدفوعة» (الذمة
                # انتقلت للشيك)، ويُعرض وسم صريح حتى لا يُقرأ السداد نقدًا
                # وصل. المرتد لا يظهر: قيد استلامه معكوس فلا يدخل الخريطة.
                pending_rows = cheque_pending.get(inv.pk, [])
                pending_total = sum((Decimal(row["amount"]) for row in pending_rows), Decimal("0"))
                result[inv.pk] = {
                    "payment_status": status,
                    "pending_cheque_amount": pending_total.quantize(CENT, rounding=ROUND_HALF_UP),
                    "pending_cheques": pending_rows,
                    "paid_amount": paid.quantize(CENT, rounding=ROUND_HALF_UP),
                    "discount_amount": discount.quantize(CENT, rounding=ROUND_HALF_UP),
                    "remaining_amount": max(remaining, Decimal("0")).quantize(CENT, rounding=ROUND_HALF_UP),
                    "excess_amount": excess.quantize(CENT, rounding=ROUND_HALF_UP),
                    # المرتجع المرحّل على هذه الفاتورة: يُعرض سطرًا صريحًا
                    # في التفاصيل، فإجمالي الفاتورة وحده يخفي الرد.
                    "returned_amount": returns.get(inv.pk, Decimal("0")).quantize(CENT, rounding=ROUND_HALF_UP),
                }
    return result


def sales_invoice_payment_for(context, invoice):
    """حالة سداد فاتورة واحدة مع تخزين مؤقت لكل عميل في سياق الطلب."""
    cache = context.setdefault("_sales_payment_map", {})
    key = invoice.customer_id
    if key not in cache:
        # خريطة محمّلة مسبقًا لعملاء الصفحة (قائمة الفواتير) — نفس
        # الحساب بلا استعلامات لكل عميل، انظر _payment_map_prefetch.
        prefetched = context.get("_sales_payment_prefetch")
        if prefetched is not None and key not in prefetched.get("customers", {}):
            prefetched = None
        if prefetched is not None:
            # فواتير العميل المرحّلة محمّلة مسبقًا: تُمرَّر كطلب بلا
            # استعلام، لأن الخريطة تعيد المطلوب فقط — وبناءها بفاتورة
            # واحدة يجعل بقية فواتير العميل ترجع أصفارًا من الذاكرة.
            requested = list(prefetched["posted"].get(key, []))
            if all(inv.pk != invoice.pk for inv in requested):
                requested.append(invoice)
            cache[key] = sales_invoice_payment_map(invoice.company, requested, prefetched=prefetched)
        else:
            # كل فواتير العميل لا الفاتورة المطلوبة وحدها (نفس السبب).
            siblings = list(SalesInvoice.objects.filter(company_id=invoice.company_id, customer_id=key))
            cache[key] = sales_invoice_payment_map(invoice.company, siblings or [invoice])
    return cache[key].get(
        invoice.pk,
        {
            "payment_status": None,
            "paid_amount": Decimal("0"),
            "discount_amount": Decimal("0"),
            "remaining_amount": Decimal("0"),
            "excess_amount": Decimal("0"),
            "returned_amount": Decimal("0"),
        },
    )


def _assert_treasury_for_document(account, branch, *, label="المستند"):
    """حساب خزينة حركة نقدية في التجزئة: نشط، وفرعه فرع المستند.

    مسارات التجزئة النقدية ترحّل قيد المستند نفسه وتحدّث رصيد الخزينة
    داخله (لا عبر post_treasury_transaction)، فتُفحص هنا بنفس ضوابط
    الخزينة: الحساب النشط، وألا تُقبض نقدية مستند فرع في خزينة فرع
    آخر. الحساب بلا فرع (قديم) يمر كما في بقية الشاشات.
    """
    if account is None:
        return
    if not account.is_active:
        raise ValueError(f"حساب الخزينة «{account.name}» غير نشط — اختر حساب خزينة نشطًا أو فعّله أولًا.")
    if branch is not None and account.branch_id is not None and account.branch_id != branch.pk:
        raise ValueError(
            f"حساب الخزينة «{account.name}» في فرع «{account.branch.name}» و{label} في فرع «{branch.name}» — "
            "لا يمكن تحريك نقدية بين فرعين: اختر خزينة من فرع المستند، أو نفّذها بمستخدم يرى كل الفروع."
        )


def _sync_invoice_payments(invoice: SalesInvoice):
    """تجهيز دفعات الفاتورة قبل الترحيل حسب طريقة الدفع.

    - آجل: بلا دفعات.
    - نقدي/بنك: دفعة واحدة من حساب الخزينة بقيمة الإجمالي.
    - مختلط: دفعات موجودة أصلًا ويجب أن تساوي الإجمالي.
    """
    if invoice.payment_method == SalesInvoice.PaymentMethod.CREDIT:
        invoice.payments.all().delete()
        return
    if invoice.payment_method == SalesInvoice.PaymentMethod.MIXED:
        rows = list(invoice.payments.all())
        if not rows:
            raise ValueError("الدفع المختلط يحتاج دفعات (نقدي + بنك).")
        paid = sum((r.amount for r in rows), Decimal("0"))
        if paid != invoice.total:
            raise ValueError(f"مجموع الدفعات ({paid}) لا يساوي إجمالي الفاتورة ({invoice.total}).")
        return
    # نقدي أو بنك — دفعة واحدة.
    if invoice.treasury_account is None:
        raise ValueError("فاتورة النقد/البنك تحتاج حساب خزينة.")
    invoice.payments.all().delete()
    SalesPayment.objects.create(
        invoice=invoice,
        treasury_account=invoice.treasury_account,
        method=invoice.payment_method,
        amount=invoice.total,
        # تاريخ القبض تاريخ الفاتورة لا تاريخ الترحيل: قيد الفاتورة النقدية
        # بتاريخها، فدفعة بتاريخ لاحق تجعل تقارير النقد والورديات تقرأ
        # الحركة في يوم غير يومها.
        payment_date=invoice.invoice_date,
    )


# ---------------------------------------------------------------------------
# اعتماد فواتير المبيعات — الآلية مأخوذة من البرنامج القديم (erpsystem،
# nexus_next/backend/approvals): الموظف يرسل للاعتماد، والمدير/المحاسب
# يقرر، ولا يجوز لمنشئ الفاتورة أن يعتمدها، والرفض بسبب مكتوب.
# الفرق هنا: الاعتماد حالة على الفاتورة نفسها (لا طلب اعتماد منفصل)،
# والفاتورة مقفلة على التعديل وهي بانتظار الاعتماد — فلا حاجة لمقارنة
# لقطة وقت الطلب كما في البرنامج القديم.
# ---------------------------------------------------------------------------


def _lock_sales_invoice(invoice: SalesInvoice) -> SalesInvoice:
    """إعادة جلب الفاتورة مقفولة داخل المعاملة الحالية.

    القرار (اعتماد/رفض) يقرأ الحالة ثم يكتبها؛ بلا قفل يقرأ الاثنان
    PENDING فيفوز آخر حفظ ولو كان القرار الأول قد سُجِّل في التدقيق.
    """
    if invoice.pk is None:
        return invoice
    locked = SalesInvoice.objects.select_for_update().get(pk=invoice.pk)
    # نسخ الصف المقفل على الكائن نفسه: المستدعي (الواجهة) يسلّم الكائن
    # ذاته في الرد، فإعادة كائن جديد تُظهر حالة قديمة بعد القرار.
    invoice.__dict__.update(locked.__dict__)
    invoice._state.fields_cache.clear()
    return invoice


def _require_approver(user, company):
    """التحقق أن المستخدم مدير/محاسب يملك retail:approve."""
    if user is None or not getattr(user, "pk", None):
        raise ValueError("الاعتماد يحتاج مستخدمًا مسجلًا.")
    from permissions.services import module_is_active_for_permissions, user_has_permission

    # رسالة صحيحة للسبب: موديول معطّل يُلغي الصلاحية ولو كانت مسندة، وكان
    # الخطأ يظهر كأن المستخدم بلا صلاحية (Owner Toolkit: زرع الديمو).
    if not module_is_active_for_permissions(company, "retail"):
        raise ValueError("موديول التجزئة غير مفعّل لهذه الشركة — فعّله من شاشة الأنشطة قبل اعتماد فواتير المبيعات.")
    if not user_has_permission(user, company, "retail", "approve"):
        raise ValueError("اعتماد فواتير المبيعات متاح للمدير والمحاسب فقط.")


@transaction.atomic
def copy_sales_invoice(invoice: SalesInvoice, *, user=None, invoice_date=None) -> SalesInvoice:
    """نسخ فاتورة بيع إلى مسودة جديدة برقم جديد وتاريخ اليوم (الجهاز).

    تُنسخ كل البيانات والبنود وبنود الإضافة/الخصم كما هي، ولا تُنسخ
    آثار التنفيذ: القيد والدفعات والسيريالات والتكلفة والكمية المسلَّمة
    وأمر البيع والاعتماد — النسخة مسودة لم تُرحَّل ولم تُقبض. الرقم
    الجديد يُمنح فورًا من العدّاد فيظهر على المسودة، وعند الترحيل
    يُثبَّت كما هو (claim_manual_number).
    """
    from partners.services import due_date_for

    source = SalesInvoice.objects.select_related("customer").get(pk=invoice.pk)
    new_date = invoice_date or clock_today()
    clone = SalesInvoice(
        company=source.company,
        branch=source.branch,
        customer=source.customer,
        warehouse=source.warehouse,
        invoice_date=new_date,
        due_date=due_date_for(source.customer, new_date),
        payment_method=source.payment_method,
        treasury_account=source.treasury_account,
        status=SalesInvoice.Status.DRAFT,
        discount_total_fc=source.discount_total_fc,
        price_list_discount_fc=source.price_list_discount_fc,
        manual_price_discount=source.manual_price_discount,
        currency=source.currency,
        exchange_rate=source.exchange_rate,
        cost_center=source.cost_center,
        wht_rate=source.wht_rate,
        price_list=source.price_list,
        notes=source.notes,
        created_by=user,
    )
    clone.save()
    assign_number(clone, "invoice_counter", "INV")
    for line in source.lines.all().order_by("id"):
        SalesInvoiceLine.objects.create(
            invoice=clone,
            product=line.product,
            quantity=line.quantity,
            unit=line.unit,
            unit_factor=line.unit_factor,
            unit_price=line.unit_price,
            description=line.description,
            tax_rate=line.tax_rate,
            tax_code=line.tax_code,
            discount_amount=line.discount_amount,
            batch=line.batch,
        )
    for adj in source.adjustments.all().order_by("id"):
        SalesInvoiceAdjustment.objects.create(
            invoice=clone,
            item=adj.item,
            name=adj.name,
            kind=adj.kind,
            amount=adj.amount,
            calc_type=adj.calc_type,
            value=adj.value,
            account=adj.account,
            tax_rate=adj.tax_rate,
            return_policy=adj.return_policy,
        )
    # إضافات النقل المرتبطة ببوليصة لا تُنسخ: هي لقطة مستند نقل بعينه،
    # ونسخها على فاتورة جديدة يربط مبلغ نقل قديم ببيع جديد.
    compute_invoice_totals(clone)
    clone.save()
    log_action(
        user=user,
        company=clone.company,
        action="create",
        resource_type="sales_invoice",
        object_id=clone.pk,
        branch=clone.branch,
        label=display_number(clone),
        details={"copied_from": source.pk, "copied_from_number": source.number, "total": str(clone.total)},
    )
    return clone


@transaction.atomic
def submit_sales_invoice(invoice: SalesInvoice, *, user=None) -> SalesInvoice:
    """إرسال فاتورة مسودة (أو مرفوضة بعد تعديلها) للاعتماد."""
    # قفل الصف قبل قراءة الحالة: إرسال واعتماد متزامنان كانا يقرآن الحالة
    # القديمة، فيكتب الثاني قراره على فاتورة تغيّرت تحت يده.
    invoice = _lock_sales_invoice(invoice)
    if invoice.status not in (SalesInvoice.Status.DRAFT, SalesInvoice.Status.REJECTED):
        raise ValueError("لا يمكن إرسال فاتورة ليست مسودة أو مرفوضة للاعتماد.")
    if not invoice.lines.exists():
        raise ValueError("الفاتورة بلا بنود.")
    previous_status = invoice.status
    invoice.status = SalesInvoice.Status.PENDING_APPROVAL
    invoice.rejection_reason = ""
    invoice.save(update_fields=["status", "rejection_reason"])
    log_action(
        user=user,
        company=invoice.company,
        action="submit",
        resource_type="sales_invoice",
        object_id=invoice.pk,
        branch=getattr(invoice, "branch", None),
        label=display_number(invoice),
        details={"from_status": previous_status, "to_status": invoice.status, "total": str(invoice.total)},
    )
    return invoice


@transaction.atomic
def approve_sales_invoice(invoice: SalesInvoice, *, user=None) -> SalesInvoice:
    """اعتماد فاتورة بانتظار الاعتماد — المدير/المحاسب فقط، وليس منشئها."""
    # قفل الصف قبل قراءة الحالة: اعتماد ورفض متزامنان كانا يقرآن
    # PENDING معًا ثم يكتب الثاني حالته فوق الأول، فيبقى القرار الأخير
    # وسجل تدقيق بقرارين متناقضين على الفاتورة نفسها.
    invoice = _lock_sales_invoice(invoice)
    if invoice.status != SalesInvoice.Status.PENDING_APPROVAL:
        raise ValueError("لا يمكن اعتماد فاتورة ليست بانتظار الاعتماد.")
    _require_approver(user, invoice.company)
    assert_not_self_approval(invoice.company_id, invoice.created_by_id, user, "لا يجوز أن يعتمد منشئ الفاتورة فاتورته.")
    previous_status = invoice.status
    invoice.status = SalesInvoice.Status.APPROVED
    invoice.approved_by = user
    invoice.approved_at = timezone.now()
    invoice.save(update_fields=["status", "approved_by", "approved_at"])
    log_action(
        user=user,
        company=invoice.company,
        action="approve",
        resource_type="sales_invoice",
        object_id=invoice.pk,
        branch=getattr(invoice, "branch", None),
        label=display_number(invoice),
        details={"from_status": previous_status, "to_status": invoice.status, "total": str(invoice.total)},
    )
    # إشعار بريد لمنشئ الفاتورة — بعد تثبيت المعاملة فقط (on_commit)،
    # وبلا بريد أصلًا إن لم يكن لمنشئها بريد مسجّل. فشل البريد لا
    # يكسر الاعتماد (يُسجَّل FAILED في سجل البريد).
    _notify_invoice_creator(invoice, approved=True)
    return invoice


@transaction.atomic
def reject_sales_invoice(invoice: SalesInvoice, *, user=None, reason="") -> SalesInvoice:
    """رفض فاتورة بانتظار الاعتماد — سبب الرفض إلزامي ويظهر للموظف."""
    invoice = _lock_sales_invoice(invoice)
    if invoice.status != SalesInvoice.Status.PENDING_APPROVAL:
        raise ValueError("لا يمكن رفض فاتورة ليست بانتظار الاعتماد.")
    _require_approver(user, invoice.company)
    if invoice.created_by_id is not None and invoice.created_by_id == user.pk:
        raise ValueError("لا يجوز أن يرفض منشئ الفاتورة فاتورته.")
    reason = str(reason or "").strip()
    if not reason:
        raise ValueError("سبب الرفض مطلوب.")
    previous_status = invoice.status
    invoice.status = SalesInvoice.Status.REJECTED
    invoice.rejection_reason = reason[:500]
    invoice.save(update_fields=["status", "rejection_reason"])
    log_action(
        user=user,
        company=invoice.company,
        action="reject",
        resource_type="sales_invoice",
        object_id=invoice.pk,
        branch=getattr(invoice, "branch", None),
        label=display_number(invoice),
        details={"from_status": previous_status, "to_status": invoice.status, "reason": invoice.rejection_reason},
    )
    _notify_invoice_creator(invoice, approved=False, reason=invoice.rejection_reason)
    return invoice


def cancel_approved_sales_invoice(invoice: SalesInvoice, *, user=None, reason="") -> SalesInvoice:
    """إلغاء فاتورة معتمدة لم تُرحَّل — الحالة تصير «ملغاة» وتخرج من موانع الإقفال.

    فاتورة معتمدة تعذّر ترحيلها (بضاعة غير متوفرة مثلًا) كانت عالقة:
    الترحيل مرفوض، والحذف للمسودة فقط، والرفض للمعلَّقة فقط، والعكس
    للمرحّلة فقط — فتمنع إقفال السنة المالية بلا مخرج. الإلغاء هنا
    مختلف عن الإرجاع لمسودة: المستخدم قرر أن الفاتورة لن تُرحَّل،
    فلا داعي لخطوة حذف ثانية.

    الشروط: الحالة «معتمدة»، بلا قيد محاسبي، بلا كمية مُسلَّمة، وسبب
    إلزامي يُسجَّل في سجل التدقيق.
    """
    invoice = _lock_sales_invoice(invoice)
    if invoice.status != SalesInvoice.Status.APPROVED:
        raise ValueError("الإلغاء يكون لفاتورة معتمدة لم تُرحَّل فقط.")
    _require_approver(user, invoice.company)
    if invoice.journal_entry_id is not None:
        raise ValueError("الفاتورة لها قيد محاسبي — اعكسها بدل إلغائها.")
    reason = str(reason or "").strip()
    if not reason:
        raise ValueError("سبب الإلغاء مطلوب.")
    delivered = sum((line.delivered_quantity or Decimal("0")) for line in invoice.lines.all())
    if delivered > 0:
        raise ValueError("سُجِّل تسليم على الفاتورة — لا يمكن إلغاؤها؛ اعكس الفاتورة بدل ذلك.")
    # إلغاء فاتورة تحويل معتمدة كان يُبقي كمية بند الأمر محجوزة أبدًا:
    # لا فاتورة تُرحَّل ولا حجز يُحرَّر، فلا تُفوتر بقية الكمية ولا يصير
    # الأمر «مفوترًا» كاملًا. التحرير هنا كالتحرير عند الحذف/العكس.
    _release_order_invoiced(invoice, actor=user)
    previous_status = invoice.status
    invoice.status = SalesInvoice.Status.CANCELLED
    invoice.rejection_reason = reason[:500]
    invoice.approved_by = None
    invoice.approved_at = None
    invoice.save(update_fields=["status", "rejection_reason", "approved_by", "approved_at"])
    log_action(
        user=user,
        company=invoice.company,
        action="cancel",
        resource_type="sales_invoice",
        object_id=invoice.pk,
        branch=getattr(invoice, "branch", None),
        label=display_number(invoice),
        details={"from_status": previous_status, "to_status": invoice.status, "reason": reason[:500]},
    )
    return invoice


def return_sales_invoice_to_draft(invoice: SalesInvoice, *, user=None, reason="") -> SalesInvoice:
    """إرجاع فاتورة معتمدة (لم تُرحَّل) إلى مسودة — مسار نجاة من طريق مسدود.

    فاتورة معتمدة بضاعة منتجها غير متوفرة: ترحيلها يُرفض لنقص المخزون،
    وحذفها يُرفض لأنها ليست مسودة، ورفضها للمعلَّقة فقط، وعكسها
    للمرحّلة فقط. فتبقى عالقة **وتمنع إقفال السنة المالية** بلا أي
    مخرج من الشاشة.

    الشروط (كلها لازمة ليكون الرجوع آمنًا):
      - الحالة «معتمدة» فقط.
      - بلا قيد محاسبي مرحّل، وبلا كمية مُسلَّمة على سطورها (لا حركة
        مخزون ولا إذن تسليم).
      - سبب إلزامي يُسجَّل في سجل التدقيق.
    تعود مسودة ويُمسح اعتمادها، فتصبح قابلة للتعديل أو الحذف.
    """
    if invoice.status != SalesInvoice.Status.APPROVED:
        raise ValueError("الإرجاع لمسودة يكون لفاتورة معتمدة لم تُرحَّل فقط.")
    _require_approver(user, invoice.company)
    if invoice.journal_entry_id is not None:
        raise ValueError("الفاتورة لها قيد محاسبي — اعكسها بدل إرجاعها لمسودة.")
    invoice = _lock_sales_invoice(invoice)
    reason = str(reason or "").strip()
    if not reason:
        raise ValueError("سبب الإرجاع مطلوب.")
    delivered = sum((line.delivered_quantity or Decimal("0")) for line in invoice.lines.all())
    if delivered > 0:
        raise ValueError("سُجِّل تسليم على الفاتورة — لا يمكن إرجاعها لمسودة؛ اعكس الفاتورة بدل ذلك.")
    previous_status = invoice.status
    invoice.status = SalesInvoice.Status.DRAFT
    invoice.approved_by = None
    invoice.approved_at = None
    invoice.save(update_fields=["status", "approved_by", "approved_at"])
    log_action(
        user=user,
        company=invoice.company,
        action="return_to_draft",
        resource_type="sales_invoice",
        object_id=invoice.pk,
        branch=getattr(invoice, "branch", None),
        label=display_number(invoice),
        details={"from_status": previous_status, "to_status": invoice.status, "reason": reason[:500]},
    )
    return invoice


def _notify_invoice_creator(invoice: SalesInvoice, *, approved: bool, reason: str = "") -> None:
    """إشعار بريد لمنشئ الفاتورة بقرار الاعتماد/الرفض (بعد التثبيت)."""
    creator = invoice.created_by
    if creator is None or not (creator.email or "").strip():
        return
    if approved:
        subject = f"تم اعتماد فاتورة البيع {display_number(invoice)}"
        body = (
            f"فاتورة البيع {display_number(invoice)} بقيمة {invoice.total} "
            f"لعميل {invoice.customer.name if invoice.customer else '—'} تم اعتمادها."
        )
        event = "invoice_approved"
    else:
        subject = f"تم رفض فاتورة البيع {display_number(invoice)}"
        body = f"فاتورة البيع {display_number(invoice)} بقيمة {invoice.total} تم رفضها. السبب: {reason}"
        event = "invoice_rejected"
    from notifications.services import send_notification_email

    transaction.on_commit(
        lambda: send_notification_email(
            company=invoice.company,
            to=creator.email,
            subject=subject,
            body=body,
            event=event,
            related_type="sales_invoice",
            related_id=invoice.pk,
        )
    )


def _allocatable_advances_total(invoice, *, limit):
    """إجمالي المتبقي من دفعات العميل المقدمة القابلة للتخصيص التلقائي.

    نفس شروط الاستهلاك عند الترحيل: نفس الشركة والفرع والعميل، بتاريخ
    لا يلي تاريخ الفاتورة، غير معكوسة، وبلا قفل التخصيص التلقائي.
    """
    from retail.models import CustomerAdvance

    total = Decimal("0")
    advances = (
        CustomerAdvance.objects.filter(
            company=invoice.company,
            branch=invoice.branch,
            customer=invoice.customer,
            advance_date__lte=invoice.invoice_date,
        )
        .exclude(status=CustomerAdvance.Status.REVERSED)
        .filter(lock_auto_allocation=False)
    )
    for advance in advances:
        remaining = advance_gross_remaining(advance)
        if remaining <= 0:
            continue
        total += remaining
        if total >= limit:
            return limit
    return total


@transaction.atomic
def check_credit_limit(invoice: SalesInvoice, *, allow_over_limit=False, actor=None) -> None:
    """فحص حد الائتمان قبل ترحيل بيع آجل — يرفض بصوت عالٍ عند التجاوز.

    القاعدة: حد الائتمان صفر يعني بلا حد. التجاوز مرفوض افتراضيًا؛
    والتجاوز الصريح (allow_over_limit) مسموح فقط من المدير المعتمِد
    (الواجهة تتحقق من صلاحية retail:approve) ويُسجَّل في التدقيق.

    الدفعات المقدمة القابلة للاستهلاك التلقائي تُخصم من التعرض: الترحيل
    يُسوّيها مع 2140 بعد الفحص، فحسابها هنا يجعل الفحص يطابق ما سيُقيَّد.
    """
    if invoice.payment_method != SalesInvoice.PaymentMethod.CREDIT:
        return
    if invoice.customer_id is None:
        return
    # قفل صف العميل قبل حساب المستحق: فاتورتان آجلتان متزامنتان
    # تتسلسلان على العميل، والثانية تحسب بعد ترحيل الأولى.
    from partners.models import Customer

    customer = Customer.objects.select_for_update().get(pk=invoice.customer_id)
    if not customer.credit_limit:
        return
    outstanding = customer_outstanding(invoice.company, customer)
    # خصم المنبع لا يستحقه العميل علينا: يُخصم من الفاتورة قبل مقارنة
    # الحد، وإلا رُفضت فاتورة في حدود العميل بسبب مبلغ لن يُحصَّل.
    net_invoice = invoice.total - (invoice.wht_amount or Decimal("0"))
    # الدفعات المقدمة القابلة للتخصيص التلقائي ستُستهلك على هذه الفاتورة
    # عند الترحيل (consume_customer_advances_on_invoice)، فاحتساب كامل
    # مبلغها ضمن المستحق يرفض بيعًا مغطى بالكامل بالمقدم.
    advance_cover = _allocatable_advances_total(invoice, limit=net_invoice)
    new_total = outstanding + net_invoice - advance_cover
    if new_total > customer.credit_limit:
        if allow_over_limit:
            log_action(
                user=actor,
                company=invoice.company,
                action="approve",
                resource_type="sales_invoice",
                object_id=invoice.pk,
                branch=getattr(invoice, "branch", None),
                label=display_number(invoice),
                details={
                    "credit_limit_override": True,
                    "outstanding_before": str(outstanding),
                    "invoice_total": str(invoice.total),
                    "credit_limit": str(customer.credit_limit),
                },
            )
            return
        raise ValueError(
            f"تجاوز حد الائتمان للعميل {customer.name}: المستحق الحالي "
            f"{outstanding} + الفاتورة {net_invoice} = {new_total} "
            f"يتجاوز الحد {customer.credit_limit}."
        )


@transaction.atomic
def assert_discount_authorized(invoice: SalesInvoice, *, created_by=None) -> None:
    """بوابة الخصم عند الترحيل: الخصم الكلي (بنود + مستند) فوق حد الإعداد
    يحتاج صلاحية اعتماد المبيعات (retail:approve) أو طلب اعتماد مالي معتمد.

    الفحص في المسلسل يرى الطلب لحظة الحفظ فقط؛ تقليص كميات البنود بعد ضبط
    خصم المستند (أو تعديل بنود لاحق) يرفع النسبة الفعلية بلا مرور على أي
    فحص. هنا يُحسب الخصم من المستند كما هو الآن، قبل أي قيد أو صرف مخزون.
    """
    from accounting.models import AccountingSettings
    from approvals.models import FinancialApprovalRequest
    from approvals.services import discount_approval_exists, sales_invoice_discount

    limit = (
        AccountingSettings.objects.filter(company=invoice.company)
        .values_list("max_line_discount_pct", flat=True)
        .first()
    )
    if limit is None:
        limit = Decimal("10")
    pct, amount = sales_invoice_discount(invoice)
    if pct <= limit:
        return
    approver = invoice.created_by if invoice.created_by_id else created_by
    if approver is not None:
        from permissions.services import user_has_permission

        if user_has_permission(approver, invoice.company, "retail", "approve"):
            return
    if discount_approval_exists(
        invoice.company, FinancialApprovalRequest.DocType.SALES_INVOICE, invoice.pk, pct, amount
    ):
        return
    raise ValueError(
        f"خصم الفاتورة {pct}% يتجاوز الحد {limit}% — يحتاج صلاحية اعتماد المبيعات (retail:approve) "
        "أو طلب اعتماد مالي معتمدًا يغطيه قبل الترحيل."
    )


def _branch_on_hand(*, company, branch, product) -> Decimal:
    """رصيد الصنف في الفرع كله (كل مخازنه)."""
    from django.db.models import Sum

    total = Stock.objects.filter(company=company, branch=branch, product=product).aggregate(total=Sum("quantity"))[
        "total"
    ]
    return Decimal(total or 0)


def _stock_reservations_for_branch(*, company, branch, product, exclude_order_ids=()):
    """الكمية المحجوزة بأوامر بيع مؤكدة في (فرع، صنف) — بند ١ (٢٦ ديسمبر).

    أمر البيع المؤكد كان وعدًا بلا حجز: لا حقل حجز على `Stock` ولا على بند
    الأمر، و`product_availability` تقرأ الكمية الفعلية وحدها — فأمر مؤكد
    40 وحدة ثم بيع كل رصيد المخزن لعميل آخر يُقبل، والأمر يبقى بلا بضاعة.
    الحجز هنا **محسوب** من حالة الأوامر لا مخزَّنًا في حقل: الإلغاء
    والفوترة يحرّرانه تلقائيًا بلا مسار مزامنة يمكن أن ينحرف.

    المحجوز على البند = الكمية − ما سُلِّم − ما فُوتر (بلا سالب): المسلَّم
    خرج من المخزن فعلًا فلم يعد يحتاج حجزًا، والمفوتر استهلك حجزه.

    يعيد (الكمية المحجوزة، رقم أول أمر محجوز) لتسمية الأمر في الرسالة.
    """
    queryset = SalesOrderLine.objects.filter(
        order__company=company,
        order__branch=branch,
        order__status=SalesOrder.Status.CONFIRMED,
        product=product,
    ).select_related("order")
    exclude = {pk for pk in (exclude_order_ids or ()) if pk}
    if exclude:
        queryset = queryset.exclude(order_id__in=exclude)
    total = Decimal("0")
    first_order = ""
    for line in queryset:
        reserved = line.quantity - (line.delivered_quantity or Decimal("0")) - (line.invoiced_quantity or Decimal("0"))
        if reserved <= 0:
            continue
        total += reserved
        if not first_order:
            first_order = line.order.number or f"#{line.order_id}"
    return total, first_order


def _assert_unreserved_stock_available(*, invoice, line, quantity, exclude_order_ids=()):
    """يرفض بيعًا يمسّ كمية محجوزة بأمر بيع مؤكد — بلا رفض حالة مشروعة.

    الفحص على مستوى الفرع (أمر البيع بلا مخزن)، ولا يُطلق إلا إذا كان
    المتاح فعلًا (رصيد الفرع − المحجوز) أقل من المطلوب.
    """
    reserved, order_number = _stock_reservations_for_branch(
        company=invoice.company,
        branch=invoice.branch,
        product=line.product,
        exclude_order_ids=exclude_order_ids,
    )
    if reserved <= 0:
        return
    on_hand = _branch_on_hand(company=invoice.company, branch=invoice.branch, product=line.product)
    available = on_hand - reserved
    if quantity <= available:
        return
    raise ValueError(
        f"كمية «{line.product.name}» محجوزة بأمر بيع مؤكد ({order_number}): "
        f"المتاح للبيع {available} (رصيد الفرع {on_hand} − المحجوز {reserved})، المطلوب {quantity} — "
        "قلّل الكمية أو ألغِ الأمر أو انتظر توريدًا."
    )


@transaction.atomic
@transaction.atomic
def reserve_sales_order(order, *, actor=None):
    """يحجز كميات بنود أمر بيع مؤكد (مرة واحدة لكل بند).

    الحجز لا يمسّ الرصيد الدفتري: يزيد «المحجوز» الذي يُخصم من المتاح في
    `product_availability` وفي فحص كفاية المخزون عند البيع، فلا يبيع
    مستخدم آخر كمية موعودة لعميل.

    الأمر يُقفل هنا ويُعاد فحص حالته: تأكيدان متزامنان كانا يقرآن الحجوزات
    القائمة معًا ثم يُنشئان — فتتضاعف الكمية المحجوزة ويقل المتاح بلا بيع.
    القفل يجعل الثاني ينتظر الأول ثم يرى حجوزاته فيتخطاها.
    """
    from retail.models import SalesOrderReservation

    order = SalesOrder.objects.select_for_update().get(pk=order.pk)
    if order.status != SalesOrder.Status.CONFIRMED:
        return []
    # المخزن الافتراضي للفرع هو ما يُحجز منه: بلا مخزن على الحجز لا تعرفه
    # قراءة المتاح (المحجوز يُخصم لكل مخزن على حدة).
    from warehouses.models import Warehouse

    warehouse = (
        Warehouse.objects.filter(company=order.company, branch=order.branch, is_default=True).first()
        or Warehouse.objects.filter(company=order.company, branch=order.branch).first()
    )
    existing = set(
        SalesOrderReservation.objects.filter(order=order, released=False).values_list("order_line_id", flat=True)
    )
    created = []
    for line in order.lines.select_related("product"):
        if line.pk in existing:
            continue
        pending = (line.quantity or Decimal("0")) - (line.invoiced_quantity or Decimal("0"))
        if pending <= 0:
            continue
        created.append(
            SalesOrderReservation.objects.create(
                company=order.company,
                branch=order.branch,
                order=order,
                order_line=line,
                product=line.product,
                warehouse=warehouse,
                quantity=pending,
            )
        )
    if created:
        log_action(
            user=actor,
            company=order.company,
            action="update",
            resource_type="sales_order",
            object_id=order.pk,
            branch=order.branch,
            label=display_number(order),
            details={
                "code": "ORDER_RESERVATION_CREATED",
                "warehouse": warehouse.pk if warehouse is not None else None,
                "reservations": [
                    {
                        "order_line": reservation.order_line_id,
                        "product": reservation.product_id,
                        "quantity": str(reservation.quantity),
                    }
                    for reservation in created
                ],
            },
        )
    return created


@transaction.atomic
def release_sales_order_reservations(order, *, only_line=None, actor=None):
    """يحرّر حجوزات أمر بيع (كله أو بندًا بعينه) عند الإلغاء أو الفوترة."""
    from django.utils import timezone

    from retail.models import SalesOrderReservation

    qs = SalesOrderReservation.objects.filter(order=order, released=False)
    if only_line is not None:
        qs = qs.filter(order_line=only_line)
    released = qs.update(released=True, released_at=timezone.now())
    if released:
        log_action(
            user=actor,
            company=order.company,
            action="update",
            resource_type="sales_order",
            object_id=order.pk,
            branch=order.branch,
            label=display_number(order),
            details={
                "code": "ORDER_RESERVATION_RELEASED",
                "released": released,
                "order_line": only_line.pk if only_line is not None else None,
            },
        )
    return released


def reserved_quantity(*, company, product, branch=None, warehouse=None) -> Decimal:
    """الكمية المحجوزة النشطة لصنف (بمخزن/فرع محدَّدين أو على مستوى الشركة)."""
    from django.db.models import Sum

    from retail.models import SalesOrderReservation

    qs = SalesOrderReservation.objects.filter(company=company, product=product, released=False)
    if branch is not None:
        qs = qs.filter(branch=branch)
    if warehouse is not None:
        qs = qs.filter(warehouse=warehouse)
    total = qs.aggregate(total=Sum("quantity"))["total"]
    return (total or Decimal("0")).quantize(Decimal("0.001"))


def salesman_commission_outstanding(company, salesman, *, exclude_settlement_id=None):
    """رصيد العمولة المستحقة للمندوب: استحقاق الفواتير المرحّلة ناقص السدادات.

    الفاتورة المعكوسة لا تُحسب: قيدها وقيد عمولتها معكوسان معها.
    """
    from .models import SalesmanCommissionSettlement

    accrued = SalesInvoice.objects.filter(
        company=company, salesman=salesman, status=SalesInvoice.Status.POSTED
    ).aggregate(total=models_Sum("commission_amount"))["total"] or Decimal("0")
    settled_rows = SalesmanCommissionSettlement.objects.filter(
        company=company, salesman=salesman, status=SalesmanCommissionSettlement.Status.POSTED
    )
    if exclude_settlement_id is not None:
        # السداد الذي يُرحَّل الآن لا يُحسب من السدادات السابقة، وإلا حسب
        # نفسه فصار الرصيد المتاح صفرًا ورُفض سداده.
        settled_rows = settled_rows.exclude(pk=exclude_settlement_id)
    settled = settled_rows.aggregate(total=models_Sum("amount"))["total"] or Decimal("0")
    return (Decimal(accrued) - Decimal(settled)).quantize(CENT, rounding=ROUND_HALF_UP)


def post_commission_settlement(settlement, *, created_by=None, confirm_negative_treasury=None):
    """سداد عمولة مندوب من الخزينة: مدين ٢٢٣٠ / دائن الخزينة.

    لا يتجاوز السداد الرصيد المستحق للمندوب — صرف عمولة لم تُستحق مرفوض.
    """
    from treasury.models import TreasuryTransaction
    from treasury.services import post_treasury_transaction

    from .models import SalesmanCommissionSettlement

    locked = SalesmanCommissionSettlement.objects.select_for_update().get(pk=settlement.pk)
    settlement.__dict__.update(locked.__dict__)
    if settlement.status != SalesmanCommissionSettlement.Status.POSTED:
        raise ValueError("السداد معكوس — لا يُرحّل مرة أخرى.")
    if settlement.journal_entry_id:
        raise ValueError("السداد مرحّل بالفعل.")
    if settlement.amount is None or settlement.amount <= 0:
        raise ValueError("مبلغ السداد لازم يكون أكبر من صفر.")
    if settlement.salesman.company_id != settlement.company_id:
        raise ValueError("المندوب لا يتبع شركة السداد.")
    if settlement.treasury_account.company_id != settlement.company_id:
        raise ValueError("خزينة الصرف لا تتبع شركة السداد.")
    if settlement.branch_id is not None and settlement.branch.company_id != settlement.company_id:
        raise ValueError("فرع السداد لا يتبع شركة السداد.")
    _, payable_account = _commission_accounts(settlement.company)
    outstanding = salesman_commission_outstanding(
        settlement.company, settlement.salesman, exclude_settlement_id=settlement.pk
    )
    if settlement.amount > outstanding:
        raise ValueError(f"مبلغ السداد ({settlement.amount}) أكبر من العمولة المستحقة للمندوب ({outstanding}).")
    assign_number(settlement, "commission_settlement_counter", "CMS")
    transaction = post_treasury_transaction(
        company=settlement.company,
        treasury_account=settlement.treasury_account,
        kind=TreasuryTransaction.Kind.PAYMENT,
        amount=settlement.amount,
        transaction_date=settlement.settlement_date,
        description=f"سداد عمولة مندوب {settlement.number}",
        counterpart_account=payable_account,
        created_by=created_by,
        branch=settlement.branch,
        journal_source_type="salesman_commission_settlement",
        journal_source_id=str(settlement.pk),
        confirm_negative_treasury=confirm_negative_treasury,
    )
    settlement.journal_entry = transaction.journal_entry
    settlement.save(update_fields=["number", "journal_entry"])
    log_action(
        user=created_by,
        company=settlement.company,
        action="post",
        resource_type="salesman_commission_settlement",
        object_id=settlement.pk,
        branch=settlement.branch,
        label=settlement.number,
        details={"amount": str(settlement.amount), "salesman": settlement.salesman_id},
    )
    return settlement


def _commission_accounts(company):
    """حسابا عمولة المندوبين من ربط إعدادات الشركة — بلا إنشاء صامت.

    غياب الربط يرفض ترحيل فاتورة عليها عمولة برسالة تسمّي الحساب الناقص؛
    ولا يمسّ ترحيل فاتورة بلا عمولة.
    """
    from .models import SalesmanCommissionSettings

    row = SalesmanCommissionSettings.objects.filter(company=company).first()
    missing = []
    if row is None or row.expense_account_id is None:
        missing.append("مصروف عمولة المندوبين")
    if row is None or row.payable_account_id is None:
        missing.append("عمولة المندوبين المستحقة")
    if missing:
        raise ValueError(
            "ربط حسابات عمولة المندوبين ناقص ("
            + " · ".join(missing)
            + ") — اضبطه من إعدادات عمولة المندوبين قبل ترحيل فاتورة عليها عمولة."
        )
    for account, label in (
        (row.expense_account, "مصروف عمولة المندوبين"),
        (row.payable_account, "عمولة المندوبين المستحقة"),
    ):
        if account.company_id != company.pk:
            raise ValueError(f"حساب {label} تابع لشركة أخرى — صحّح الربط.")
        if not account.is_active:
            raise ValueError(f"حساب {label} غير نشط — صحّح الربط.")
    return row.expense_account, row.payable_account


@transaction.atomic
def post_sales_invoice(
    invoice: SalesInvoice, *, created_by=None, pos=False, allow_over_limit=False, warehouse=None, location=None
) -> SalesInvoice:
    """ترحيل فاتورة معتمدة: خصم المخزون بتكلفة فعلية + قيد محاسبي. ذري بالكامل.

    الأداء (مقيس، اختبار حمل ١٢/٢٠٢٦ على بيانات: ٣٬٩٨٢ قيدًا و١٠٬٠٢٨ سطرًا):
    فاتورة سطرين = ٩١ استعلامًا و~٥٧ms (١٧٫٦ فاتورة/ثانية على نواة واحدة)،
    وفاتورة ١٠ سطور = ١٨٦ استعلامًا و~١١٥ms — أي ~١٢ استعلامًا و~٧ms لكل
    سطر إضافي. أغلبها savepoint لكل سطر، وتحديث شريحة تكلفة + إدراج حركة
    مخزون لكل سطر، وتكرار حلّ المخزن/الحسابات. تقليلها **قرار متعمد
    بالتأجيل**: يمسّ محرك التكلفة والأقفال المالية، والمكسب (١٧٫٦ ← ~٢٥
    فاتورة/ثانية) لا يساوي خطر خطأ في تكلفة البضاعة المباعة لشركة واحدة.
    أي تحسين هنا يبدأ بقياس قبل/بعد لكل مسار (بيع/شراء/عكس/مرتجع).

    الترحيل العادي يتطلب APPROVED. نقطة البيع (pos=True) معفاة: بيع نقدي
    فوري عند الكاشير يُرحَّل من المسودة مباشرة.
    warehouse/location (اختياريان): المخزن/الموقع الذي يُصرف منه؛
    المفقود يُحلّ إلى المخزن الافتراضي للفرع (محرك التكلفة).
    """
    if warehouse is None:
        # فاتورة صادرة من شحنة استيراد تُصرف من **مخزن الشحنة** لا من المخزون
        # العام: بلا ذلك يخرج المخزون من رصيد بلا مخزن ويبقى رصيد المخزن كما
        # هو، فيختلف رصيد المخزن عن أصل الشحنة. ربط اختياري عبر العلاقة
        # العكسية (لا استيراد لـforeigntrade من هنا).
        trade_sale = getattr(invoice, "trade_sale", None)
        warehouse = getattr(trade_sale, "warehouse", None)
    # قفل صف الفاتورة قبل فحص الفرع/الحالة: ترحيلان متزامنان
    # يتسلسلان، والثاني يرى الحالة بعد الأول فيُرفض.
    locked = SalesInvoice.objects.select_for_update().get(pk=invoice.pk)
    invoice.__dict__.update(locked.__dict__)
    invoice._state.fields_cache.clear()
    if invoice.branch_id is not None and invoice.branch.company_id != invoice.company_id:
        raise ValueError("فرع الفاتورة لا يتبع شركة الفاتورة — اختر فرعًا من فروعها.")
    if pos:
        if invoice.status != SalesInvoice.Status.DRAFT:
            raise ValueError("لا يمكن ترحيل فاتورة ليست مسودة.")
    elif invoice.status == SalesInvoice.Status.DRAFT and not invoice.company.sales_invoice_approval_required:
        # المسار المبسّط (افتراضي الشركات الجديدة): مسودة ← ترحيل مباشرة.
        # الاعتماد يبقى مطلوبًا فقط للشركة التي فتحت إعداد الاعتماد.
        invoice.status = SalesInvoice.Status.APPROVED
        invoice.approved_by = created_by
        invoice.approved_at = timezone.now()
        invoice.save(update_fields=["status", "approved_by", "approved_at"])
    elif invoice.status != SalesInvoice.Status.APPROVED:
        raise ValueError("الفاتورة تحتاج اعتماد المدير قبل الترحيل.")
    lines = list(invoice.lines.select_related("product").all())
    if not lines:
        raise ValueError("الفاتورة بلا بنود.")
    # مخزن الصرف: المحدد على الفاتورة (أو الوسيط)، وإلا المخزن الافتراضي
    # لمحرك التكلفة. مخزن محدد يُتحقق منه هنا، ويُرفض الترحيل لو لم يكفِ
    # رصيده — بلا سحب صامت من مخزن آخر.
    if warehouse is None and invoice.warehouse_id:
        warehouse = invoice.warehouse
    if warehouse is not None:
        if (
            warehouse.company_id != invoice.company_id
            or invoice.branch_id is None
            or warehouse.branch_id != invoice.branch_id
        ):
            raise ValueError("مخزن الصرف لا يتبع فرع الفاتورة وشركتها.")
        if not warehouse.is_active:
            raise ValueError(f"المخزن {warehouse.code} غير نشط.")
    # خصم المنبع آجل فقط — بوابة خدمة أيضًا لمن أُنشئت فاتورته خارج
    # المسلسل: غير الآجل يُحصَّل كاملًا فلا مكان للخصم في قيده.
    if invoice.payment_method != SalesInvoice.PaymentMethod.CREDIT and (invoice.wht_rate or Decimal("0")) > 0:
        raise ValueError("خصم المنبع للفاتورة الآجلة فقط — لا يُحسب في فاتورة نقدي/بنك/مختلط.")
    for adj in invoice.adjustments.select_related("item", "account").all():
        if (
            adj.item.customer_id != invoice.customer_id
            or adj.account.company_id != invoice.company_id
            or not adj.account.is_active
        ):
            raise ValueError("بند إضافة/خصم لا يخص عميل الفاتورة أو حسابه تابع لشركة أخرى أو غير نشط.")
    compute_invoice_totals(invoice)
    # عربية بيع: سيريال مربوط بعربية في موديول العربيات يمرّ من حارسه هنا —
    # الفاتورة العادية كانت تتخطى حارس sell_vehicle فتُباع عربية محجوزة
    # بعربون لغير حاجزها (أو تُباع مرتين) بلا أي رفض.
    from cartrade.services import assert_vehicles_sellable_on_invoice

    assert_vehicles_sellable_on_invoice(invoice)
    # بوابة الخصم على أرقام المستند الحالية — قبل أي خصم مخزون أو قيد.
    assert_discount_authorized(invoice, created_by=created_by)
    from approvals.models import FinancialApprovalRequest
    from approvals.services import assert_approval_gate

    assert_approval_gate(invoice, FinancialApprovalRequest.DocType.SALES_INVOICE)
    # الرقم يُمنح هنا لا عند الإنشاء، وبتاريخ لا يسبق آخر فاتورة مرحّلة.
    # رقم كتبه المستخدم بيده يُثبَّت هنا: فحص تكراره في الشركة لنفس نوع
    # المستند وتقديم العدّاد عليه حتى لا يصطدم الرقم التلقائي التالي به.
    claim_manual_number(invoice, "invoice_counter", "INV", label="فاتورة البيع")
    # حارس ترتيب التواريخ يقارن بالمستندات التي أُرقّمت فعلًا بالترحيل:
    # رقم يدوي مكتوب في مسودة لم تُرحّل لا يمنع ترحيل فاتورة أقدم منها.
    assert_not_before_last_numbered(
        invoice.company,
        SalesInvoice,
        "invoice_date",
        invoice.invoice_date,
        label="فاتورة البيع",
        exclude_pk=invoice.pk,
        extra_filter=~models_Q(
            status__in=[
                SalesInvoice.Status.DRAFT,
                SalesInvoice.Status.PENDING_APPROVAL,
                SalesInvoice.Status.APPROVED,
                SalesInvoice.Status.REJECTED,
                SalesInvoice.Status.CANCELLED,
            ]
        ),
    )
    assign_number(invoice, "invoice_counter", "INV")
    # فحص حد الائتمان قبل أي خصم مخزون أو قيد.
    check_credit_limit(invoice, allow_over_limit=allow_over_limit, actor=created_by)
    # حساب خزينة الفاتورة النقدية/البنكية/المختلطة: نشط، وفرعه فرع
    # الفاتورة — قبل خصم أي مخزون أو ترحيل قيد.
    if invoice.payment_method != SalesInvoice.PaymentMethod.CREDIT:
        _assert_treasury_for_document(invoice.treasury_account, invoice.branch, label="الفاتورة")
        for payment in invoice.payments.all():
            _assert_treasury_for_document(payment.treasury_account, invoice.branch, label="الفاتورة")

    # 1) خصم المخزون بتكلفة فعلية حسب طريقة كل منتج.
    # الجزء المسلَّم مسبقًا بإذن تسليم لا يُخصم مجددًا — تكلفته
    # أُخذت من 1210 «بضاعة مسلّمة لم تُفوتر» عند التسليم، فتُرحَّل
    # هنا تكلفة البضاعة من 1210 بدل 1200. والجزء غير المسلَّم يُخصم
    # من المخزون كالمعتاد (تكلفته من 1200).
    from .tracking import (
        consume_batch,
        pick_batch_fefo,
        sell_serials,
        validate_batch_for_sale,
        validate_serials_for_sale,
    )

    cogs_total = Decimal("0")
    consumed_cogs_total = Decimal("0")  # من المخزون (1200 أو حساب الصنف)
    delivered_cogs_total = Decimal("0")  # من بضاعة مسلَّمة (1210)
    cogs_entries = []
    consumed_entries = []
    # بند أمر البيع لكل رابط: بند الفاتورة يحمل `sales_order_line`، وتكلفة
    # الجزء المسلَّم تُقرأ من بند الأمر نفسه لا من أول بند بنفس الصنف — أمر
    # فيه الصنف على سطرين بتكلفتين مختلفتين كان يُقيَّد بتكلفة السطر الخطأ
    # فتقع تكلفة البضاعة المباعة وحركة 1210 على بند غير بندها.
    order_lines_by_link = {}
    order_lines_by_product = {}
    if invoice.sales_order_id:
        for ol in invoice.sales_order.lines.select_related("product").all():
            order_lines_by_link[ol.pk] = ol
            order_lines_by_product.setdefault(ol.product_id, []).append(ol)
    for line in lines:
        if line.product.is_service:
            # بند خدمة: إيراد فقط — لا مخزون ولا COGS عند الفوترة.
            line.unit_cost = Decimal("0")
            line.cogs_amount = Decimal("0")
            line.delivered_quantity = Decimal("0")
            line.delivered_cogs = Decimal("0")
            line.save(update_fields=["unit_cost", "cogs_amount", "delivered_quantity", "delivered_cogs"])
            continue
        # كمية المخزون بالوحدة الأساسية (كرتونة × ١٢ = ١٢ قطعة)؛ والمال
        # يبقى على كمية الإدخال وسعرها أعلاه، فالمستند لا يتغيّر رقمه.
        line_base_qty = line.base_quantity()
        qty_to_consume = line_base_qty
        line_delivered_cogs = Decimal("0")
        line_delivered_qty = Decimal("0")
        if invoice.sales_order_id:
            # الرابط أولًا: المطابقة بالمنتج للسطور بلا رابط فقط (بيانات ما قبل
            # الهجرة، أو سطر أُضيف يدويًا لفاتورة رأسها مربوط بالأمر).
            linked = order_lines_by_link.get(line.sales_order_line_id) if line.sales_order_line_id else None
            candidates = [linked] if linked is not None else order_lines_by_product.get(line.product_id, [])
            for ol in candidates:
                if qty_to_consume <= 0:
                    break
                remaining_delivered = ol.delivered_quantity - ol.delivered_invoiced_quantity
                if remaining_delivered <= 0:
                    continue
                take = min(qty_to_consume, remaining_delivered)
                avg = (
                    (ol.delivered_cost / ol.delivered_quantity).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
                    if ol.delivered_quantity > 0
                    else Decimal("0")
                )
                line_delivered_cogs += (take * avg).quantize(CENT, rounding=ROUND_HALF_UP)
                line_delivered_qty += take
                ol.delivered_invoiced_quantity += take
                ol.save(update_fields=["delivered_invoiced_quantity"])
                qty_to_consume -= take
        # تتبع التشغيلة/السيريال — على الجزء غير المسلَّم فقط
        # (المسلَّم استُهلك تتبعه عند إذن التسليم).
        line_consumed_cogs = Decimal("0")
        serial_rows = []
        if qty_to_consume > 0:
            tracking = line.product.tracking_mode
            if tracking == Product.TrackingMode.BATCH:
                if line.batch_id is None:
                    # بند بلا تشغيلة: FEFO — أقدم تشغيلة سارية بتاريخ المستند
                    # تكفي الكمية. البند يحمل تشغيلة واحدة، فما لا تكفيه
                    # تشغيلة واحدة يُرفض برسالة تسمّي التشغيلات (لا شقّ صامت
                    # للبند ولا صرف من تشغيلة منتهية).
                    line.batch = pick_batch_fefo(
                        company=invoice.company,
                        branch=invoice.branch,
                        product=line.product,
                        quantity=qty_to_consume,
                        on_date=invoice.invoice_date,
                    )
                    line.save(update_fields=["batch"])
                validate_batch_for_sale(
                    line.batch,
                    product=line.product,
                    branch=invoice.branch,
                    quantity=qty_to_consume,
                    on_date=invoice.invoice_date,
                )
            elif tracking == Product.TrackingMode.SERIAL:
                numbers = [row.serial.serial_number for row in line.serials.select_related("serial").all()]
                serial_rows = validate_serials_for_sale(
                    company=invoice.company, branch=invoice.branch, product=line.product, serial_numbers=numbers
                )
                if len(serial_rows) != serial_units(line.product, qty_to_consume):
                    raise ValueError(
                        f"عدد السيريالات للمنتج {line.product.name} "
                        f"({len(serial_rows)}) لا يساوي الكمية ({qty_to_consume})."
                    )
            # حجز أوامر البيع المؤكدة (بند ١ — ٢٦ ديسمبر): البيع لا يأكل
            # كمية وُعد بها عميل آخر. الأمر المفوتر الآن مستثنى (الفاتورة
            # لا تحجز على نفسها)، والفحص على الفرع لأن الأمر بلا مخزن.
            _assert_unreserved_stock_available(
                invoice=invoice,
                line=line,
                quantity=qty_to_consume,
                exclude_order_ids={
                    invoice.sales_order_id,
                    line.sales_order_line.order_id if line.sales_order_line_id else None,
                },
            )
            # مخزن محدد صراحةً: الرصيد يُقرأ من مخزنه هو لا من إجمالي
            # الفرع — والرسالة تسمّي المخزن بدل رفض مبهم من محرك التكلفة.
            if warehouse is not None:
                available = _warehouse_quantity(invoice.company, invoice.branch, line.product, warehouse)
                if available < qty_to_consume:
                    raise ValueError(
                        f"رصيد المخزن {warehouse.code} من {line.product.name} غير كافٍ "
                        f"(المتاح {available}، المطلوب {qty_to_consume}) — اختر مخزنًا آخر أو رصّد الكمية."
                    )
            cogs, breakdown = consume_stock_detail(
                company=invoice.company,
                branch=invoice.branch,
                product=line.product,
                quantity=qty_to_consume,
                kind=StockMovement.Kind.SALE,
                source_type="sales_invoice",
                source_id=invoice.number,
                created_by=created_by,
                warehouse=warehouse,
                location=location,
                # بند ٤٤: تاريخ الحركة من تاريخ الفاتورة — بلا تمريره كانت
                # حركة البيع وحدها بلا `movement_date` (بينما المرتجع
                # والتسوية والافتتاحي يعبّئونه)، فتقارير المخزون حتى تاريخ
                # تقرأ البيع بتاريخ لحظة الترحيل لا تاريخه فلا تراه في موضعه.
                movement_date=invoice.invoice_date,
                # تشغيلة محددة: الصرف من طبقاتها هي لا من أقدم طبقة FIFO.
                batch=line.batch
                if tracking == Product.TrackingMode.BATCH
                and _batch_has_cost_layers(invoice.company, invoice.branch, line.product, line.batch)
                else None,
                # سيريالات البند: تكلفة بعينها — طبقة كل سيريال تُصرف وحدها
                # لا أقدم طبقة في الصنف (CAR-1).
                serials=serial_rows if tracking == Product.TrackingMode.SERIAL else None,
            )
            line.layer_breakdown = breakdown
            line_consumed_cogs = cogs
            if tracking == Product.TrackingMode.BATCH:
                consume_batch(
                    line.batch, qty_to_consume, product=line.product, branch=invoice.branch, company=invoice.company
                )
            elif tracking == Product.TrackingMode.SERIAL:
                sell_serials(serial_rows)
        line_cogs = (line_delivered_cogs + line_consumed_cogs).quantize(CENT, rounding=ROUND_HALF_UP)
        # التكلفة تُحفظ للوحدة الأساسية دائمًا: المرتجعات وعكس الفاتورة
        # يضربانها في الكمية الأساسية، فلا تختلط بوحدة الإدخال.
        line.unit_cost = (
            (line_cogs / line_base_qty).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
            if line_base_qty
            else Decimal("0")
        )
        line.cogs_amount = line_cogs
        line.delivered_quantity = line_delivered_qty
        line.delivered_cogs = line_delivered_cogs
        line.save(update_fields=["unit_cost", "cogs_amount", "delivered_quantity", "delivered_cogs", "layer_breakdown"])
        cogs_total += line_cogs
        consumed_cogs_total += line_consumed_cogs
        delivered_cogs_total += line_delivered_cogs
        if line_cogs:
            cogs_entries.append((line.product, line_cogs))
        if line_consumed_cogs:
            consumed_entries.append((line.product, line_consumed_cogs))

    # 2) الدفعات.
    _sync_invoice_payments(invoice)

    # 3) القيد المحاسبي.
    company = invoice.company
    journal_lines = []
    if invoice.payment_method == SalesInvoice.PaymentMethod.CREDIT:
        if invoice.customer is None:
            raise ValueError("الفاتورة الآجلة تحتاج عميلًا.")
        # المستحق على العميل بعد خصم المنبع الذي يخصمه العميل منا؛
        # المخصوم يُثبت مدينة على 1140 «ضريبة خصم منبع مدينة».
        journal_lines.append(
            {
                "account": customer_control_account(company),
                "debit": invoice.total - invoice.wht_amount,
                "credit": Decimal("0"),
                "debit_fc": invoice.total_fc - invoice.wht_amount_fc,
                "credit_fc": Decimal("0"),
            }
        )
        if invoice.wht_amount > 0:
            journal_lines.append(
                {
                    "account": wht_receivable_account(company),
                    "debit": invoice.wht_amount,
                    "credit": Decimal("0"),
                    "debit_fc": invoice.wht_amount_fc,
                    "credit_fc": Decimal("0"),
                }
            )
    else:
        for payment in invoice.payments.all():
            journal_lines.append(
                {"account": payment.treasury_account.account, "debit": payment.amount, "credit": Decimal("0")}
            )
    transport_adjustments = list(invoice.transport_adjustments.select_related("account").all()) + list(
        invoice.adjustments.select_related("account").all()
    )
    adj_signed = sum((a.signed_amount for a in transport_adjustments), Decimal("0"))
    rate = _invoice_exchange_rate(invoice)
    adj_signed_base = _converted_adjustment_total(transport_adjustments, "signed_amount", rate)
    # الإيراد: حساب إيراد كل صنف (منتج > فئة > 4000). صافي كل بند يوزّع
    # بالتناسب على صافي إيراد الفاتورة بالضبط، فمجموع السطور لا يتغيّر.
    product_lines = list(invoice.lines.select_related("product__category").all())
    resolver = ProductAccountResolver(company)
    gross_base = [
        ((line.line_total or Decimal("0")) * rate).quantize(CENT, rounding=ROUND_HALF_UP) for line in product_lines
    ]
    gross_fc = [(line.line_total or Decimal("0")) for line in product_lines]
    net_base_shares = distribute_total(gross_base, invoice.subtotal - invoice.discount_total - adj_signed_base)
    net_fc_shares = distribute_total(gross_fc, invoice.subtotal_fc - invoice.discount_total_fc - adj_signed)
    revenue_groups = {}
    for line, net_base, net_fc in zip(product_lines, net_base_shares, net_fc_shares):
        if net_base == 0 and net_fc == 0:
            continue
        account = resolver.account(line.product, "revenue_account")
        group = revenue_groups.setdefault(account.pk, {"account": account, "base": Decimal("0"), "fc": Decimal("0")})
        group["base"] += net_base
        group["fc"] += net_fc
    if not revenue_groups:
        revenue_groups[default_revenue_account(company).pk] = {
            "account": default_revenue_account(company),
            "base": Decimal("0"),
            "fc": Decimal("0"),
        }
    for group in revenue_groups.values():
        base, fc = group["base"], group["fc"]
        revenue_line = {
            "account": group["account"],
            "debit": -base if base < 0 else Decimal("0"),
            "credit": base if base > 0 else Decimal("0"),
            "debit_fc": -fc if fc < 0 else Decimal("0"),
            "credit_fc": fc if fc > 0 else Decimal("0"),
        }
        # مركز التكلفة على سطر الإيراد: هامش لكل مركز (إيراد − تكلفة).
        if invoice.cost_center_id:
            revenue_line["cost_center"] = invoice.cost_center
        journal_lines.append(revenue_line)
    # عمولة المندوب: على صافي الإيراد المرحّل فعليًا بالأساسي، بقيد مستقل
    # الطرفين (مدين مصروف / دائن مستحق) حتى لا يمسّ قيد الإيراد ولا ذمة
    # العميل. الحسابان من ربط إعدادات الشركة، وغيابه يرفض الترحيل برسالة
    # تسمّي الناقص — ولا يُنشأ حساب في الشجرة تلقائيًا.
    net_revenue_base = sum((group["base"] for group in revenue_groups.values()), Decimal("0"))
    commission_rate = invoice.commission_rate or Decimal("0")
    commission_amount = Decimal("0")
    if invoice.salesman_id and commission_rate > 0 and net_revenue_base > 0:
        commission_amount = (net_revenue_base * commission_rate / Decimal("100")).quantize(CENT, rounding=ROUND_HALF_UP)
    if commission_amount > 0:
        expense_account, payable_account = _commission_accounts(company)
        commission_fc = (commission_amount / rate).quantize(CENT, rounding=ROUND_HALF_UP) if rate else commission_amount
        journal_lines.append(
            {
                "account": expense_account,
                "debit": commission_amount,
                "credit": Decimal("0"),
                "debit_fc": commission_fc,
                "credit_fc": Decimal("0"),
            }
        )
        journal_lines.append(
            {
                "account": payable_account,
                "debit": Decimal("0"),
                "credit": commission_amount,
                "debit_fc": Decimal("0"),
                "credit_fc": commission_fc,
            }
        )
    invoice.commission_amount = commission_amount
    for adj in transport_adjustments:
        if adj.amount <= 0:
            continue
        # مبلغ البند بعملة الفاتورة؛ سطر القيد بالأساسي بعد التحويل
        # (إضافة 10$ بسعر 50 تُرحَّل 500 جنيه) والأجنبي كما هو.
        amount_base = (adj.amount * rate).quantize(CENT, rounding=ROUND_HALF_UP)
        if adj.kind == "ADDITION":
            journal_lines.append(
                {
                    "account": adj.account,
                    "debit": Decimal("0"),
                    "credit": amount_base,
                    "debit_fc": Decimal("0"),
                    "credit_fc": adj.amount,
                }
            )
        else:
            journal_lines.append(
                {
                    "account": adj.account,
                    "debit": amount_base,
                    "credit": Decimal("0"),
                    "debit_fc": adj.amount,
                    "credit_fc": Decimal("0"),
                }
            )
    if invoice.tax_total != 0:
        journal_lines.append(
            {
                "account": vat_account(company),
                "debit": -invoice.tax_total if invoice.tax_total < 0 else Decimal("0"),
                "credit": invoice.tax_total if invoice.tax_total > 0 else Decimal("0"),
                "debit_fc": -invoice.tax_total_fc if invoice.tax_total_fc < 0 else Decimal("0"),
                "credit_fc": invoice.tax_total_fc if invoice.tax_total_fc > 0 else Decimal("0"),
            }
        )
    if cogs_total > 0:
        # تكلفة المبيعات ومخزون كل صنف بحساباته المحلولة: منتج > فئة >
        # 5000/1200. الجزء المسلَّم مسبقًا يبقى من 1210 «بضاعة مسلَّمة
        # لم تُفوتر» لأنها حالة تسليم لا حساب صنف.
        cogs_lines = resolver.lines(cogs_entries, field="cogs_account", side="debit")
        if invoice.cost_center_id:
            # تكلفة المبيعات (5xxx) جنب الإيراد: الهامش لكل مركز.
            for cogs_line in cogs_lines:
                cogs_line["cost_center"] = invoice.cost_center
        journal_lines.extend(cogs_lines)
        journal_lines.extend(resolver.lines(consumed_entries, field="inventory_account", side="credit"))
        if delivered_cogs_total > 0:
            journal_lines.append(
                {
                    "account": delivered_not_invoiced_account(company),
                    "debit": Decimal("0"),
                    "credit": delivered_cogs_total,
                }
            )

    entry = post_journal(
        company=company,
        entry_date=invoice.invoice_date,
        description=f"فاتورة مبيعات {invoice.number}",
        lines=journal_lines,
        source_type="sales_invoice",
        source_id=str(invoice.pk),
        created_by=created_by,
        currency=invoice.currency,
        exchange_rate=invoice.exchange_rate,
        branch=invoice.branch,
    )
    # تحديث أرصدة الخزينة النقدية/البنكية — القيد وحده لا يكفي،
    # فرفض الدفع عند عدم كفاية الرصيد يعتمد على current_balance.
    if invoice.payment_method != SalesInvoice.PaymentMethod.CREDIT:
        from treasury.models import TreasuryAccount

        for payment in invoice.payments.all():
            locked = TreasuryAccount.objects.select_for_update().get(pk=payment.treasury_account_id)
            locked.current_balance += payment.amount
            locked.save(update_fields=["current_balance"])
    invoice.journal_entry = entry
    previous_status = invoice.status
    invoice.status = SalesInvoice.Status.POSTED
    invoice.save(
        update_fields=[
            "subtotal",
            "discount_total",
            "tax_total",
            "total",
            "subtotal_fc",
            "discount_total_fc",
            "tax_total_fc",
            "total_fc",
            "wht_amount",
            "wht_amount_fc",
            "commission_amount",
            "journal_entry",
            "status",
            "number",
        ]
    )
    log_action(
        user=created_by,
        company=company,
        action="post",
        resource_type="sales_invoice",
        object_id=invoice.pk,
        branch=getattr(invoice, "branch", None),
        label=display_number(invoice),
        details={"from_status": previous_status, "to_status": invoice.status, "total": str(invoice.total)},
    )
    # الدفعات المقدمة: الجزء المغطى بها يُسوّى مع 2140 (مدين 2140 /
    # دائن 1100) فلا تبقى ذمة على العميل سدّدها مقدمًا، ولا إيراد
    # ثانٍ — الإيراد في قيد الفاتورة وحده. مرآة استهلاك دفعات الموردين.
    consume_customer_advances_on_invoice(invoice, user=created_by)
    # عربون حجز العربية التزام على 2140 لا دفعة مقدمة في retail، فدفعات
    # العملاء أعلاه لا تراه: يُطبَّق هنا على الفاتورة أياً كان مسار إنشائها.
    from cartrade.services import apply_reservation_deposits_to_invoice

    apply_reservation_deposits_to_invoice(invoice, user=created_by)
    # بوالص النقل: الإيراد غير المفوتر يُعكس هنا (أُثبت عند التسليم)،
    # والتكلفة المؤجلة للبوالص القديمة تُثبت في شهر الفوترة نفسه.
    from logistics.services import (
        recognize_waybill_costs_for_invoice,
        reverse_waybill_unbilled_revenue_for_invoice,
    )

    recognize_waybill_costs_for_invoice(invoice, actor=created_by)
    reverse_waybill_unbilled_revenue_for_invoice(invoice, actor=created_by)
    if invoice.sales_order_id:
        # حجز أمر البيع: يُحرَّر بعد نجاح الترحيل وحده (داخل معاملته)، فلا
        # يخرج من المتاح كمية فاتورة لم تُرحّل بعد — ولو فشل الترحيل رجع
        # الحجز كما كان. الإرسال/الاعتماد لا يمسّانه.
        _sync_order_reservations(invoice.sales_order, actor=created_by)
        _refresh_order_status(invoice.sales_order)
        # فاتورة نقل: علّم بوالصها «مفوترة» بعد الترحيل فقط (لا وهي مسودة).
    from logistics.services import sync_waybill_invoice_status

    sync_waybill_invoice_status(invoice)
    return invoice


@transaction.atomic
def _refresh_order_status(order: SalesOrder):
    """تحديث حالة أمر البيع حسب الكميات المُفوترة (في الاتجاهين)."""
    order = SalesOrder.objects.select_for_update().get(pk=order.pk)
    if order.status == SalesOrder.Status.CANCELLED:
        return
    fully = all(line.invoiced_quantity >= line.quantity for line in order.lines.all())
    if fully and order.status != SalesOrder.Status.INVOICED:
        order.status = SalesOrder.Status.INVOICED
        order.save(update_fields=["status"])
    elif not fully and order.status == SalesOrder.Status.INVOICED:
        # عكس/حذف فاتورة حرّر كمية — الأمر لم يعد مُفوترًا بالكامل.
        order.status = SalesOrder.Status.CONFIRMED
        order.save(update_fields=["status"])


_ORDER_RESERVING_INVOICE_STATUSES = (
    SalesInvoice.Status.DRAFT,
    SalesInvoice.Status.PENDING_APPROVAL,
    SalesInvoice.Status.APPROVED,
    SalesInvoice.Status.REJECTED,
    SalesInvoice.Status.POSTED,
)


def _proven_conversion_invoice_ids(order, invoice_ids):
    """فواتير أُنشئت فعلًا بتحويل من هذا الأمر — دليلها سجل التدقيق.

    سطر الفاتورة بلا رابط (`sales_order_line`) قد يكون تحويلًا قديمًا سبق
    هجرة 0081، وقد يكون سطرًا أُضيف يدويًا لفاتورة رأسها مربوط بالأمر.
    سجل الإنشاء من التحويل هو ما يفرّق بينهما.
    """
    from audit.models import AuditLog

    ids = [pk for pk in invoice_ids if pk]
    if not ids:
        return set()
    return set(
        AuditLog.objects.filter(
            company_id=order.company_id,
            action=AuditLog.Action.CREATE,
            resource_type="sales_invoice",
            object_id__in=ids,
            details__source="sales_order",
            details__order=order.number,
        ).values_list("object_id", flat=True)
    )


def _warn_unreleased_order_reservation(order, invoice, *, actor=None):
    """تحذير مسجَّل: حجز بند الأمر لم يُحرَّر لأن الفاتورة ليست تحويلًا مثبتًا."""
    from audit.models import AuditLog

    message = (
        "تم تنفيذ إجراء الفاتورة، لكن لم يُحرَّر حجز أمر البيع: الفاتورة تحمل سطورًا "
        "غير ناتجة من تحويل. راجع سجل الأمر قبل إعادة الفوترة."
    )
    invoice.order_reservation_warning = message
    log_action(
        user=actor,
        company=order.company,
        branch=order.branch,
        action=AuditLog.Action.WARN,
        resource_type="sales_order",
        object_id=order.pk,
        label=display_number(order),
        details={
            "code": "ORDER_RESERVATION_UNRESOLVED",
            "invoice_id": invoice.pk,
            "invoice_number": display_number(invoice),
            "warning": message,
        },
    )


def _release_order_invoiced(invoice, *, actor=None):
    """تحرير كميات الأمر المحجوزة لهذه الفاتورة (حذف مسودة / إلغاء / عكس).

    المسودة تحجز الكمية عند إنشائها من الأمر (حتى لا تُفوتر مرتين)،
    والحجز يُحرَّر عند حذف المسودة أو إلغاء المعتمدة أو عكس المرحّلة.
    """
    invoice.order_reservation_warning = None
    if not invoice.sales_order_id:
        return
    order = SalesOrder.objects.select_for_update().get(pk=invoice.sales_order_id)
    # التحرير يمشي على الرابط أولًا: مطابقة المنتج كانت تحرّر حجز سطر آخر
    # لنفس المنتج (أمر فيه الصنف على سطرين، أو بند يدوي أُضيف لمسودة من
    # أمر)، فيبقى السطر الحقيقي محجوزًا أبدًا والآخر يُفوتر مرتين.
    by_link: dict[int, Decimal] = {}
    unlinked = []
    for line in invoice.lines.all():
        if line.sales_order_line_id:
            by_link[line.sales_order_line_id] = by_link.get(line.sales_order_line_id, Decimal("0")) + line.quantity
        else:
            unlinked.append(line)
    if by_link:
        for ol in order.lines.filter(pk__in=list(by_link)):
            take = min(by_link[ol.pk], ol.invoiced_quantity)
            if take > 0:
                ol.invoiced_quantity -= take
                ol.save(update_fields=["invoiced_quantity"])
    if unlinked:
        # سطر بلا رابط: التحرير بمطابقة المنتج مسموح فقط إذا أثبت سجل
        # التدقيق أن الفاتورة جاءت من تحويل (فاتورة قبل هجرة 0081).
        # فاتورة رأسها مربوط بالأمر وسطورها يدوية لا تثبت أنها استهلكت
        # حجزًا، فتحرير حجزها يفتح باب فوترة نفس الكمية مرتين.
        if invoice.pk in _proven_conversion_invoice_ids(order, [invoice.pk]):
            for line in unlinked:
                remaining = line.quantity
                for ol in order.lines.filter(product=line.product).order_by("pk"):
                    if remaining <= 0:
                        break
                    take = min(remaining, ol.invoiced_quantity)
                    if take > 0:
                        ol.invoiced_quantity -= take
                        ol.save(update_fields=["invoiced_quantity"])
                        remaining -= take
        elif any(line.invoiced_quantity > 0 for line in order.lines.all()):
            _warn_unreleased_order_reservation(order, invoice, actor=actor)
    _sync_order_reservations(order, actor=actor)
    _refresh_order_status(order)


def _sync_order_reservations(order, *, actor=None):
    """مزامنة الحجز النشط لكل سطر مع كمية الأمر غير المفوترة.

    الحجز يُنشأ عند التأكيد على (الكمية − المفوتر). التحرير يحدث في
    مسارين فقط: ترحيل فاتورة ناجح (تُحرَّر الكمية المفوترة) وإلغاء/حذف/
    عكس فاتورة (تعود). الإرسال والاعتماد لا يمسّان الحجز: تحريره قبل نجاح
    الترحيل يفتح نافذة بيع مزدوج لكمية لم تُبع بعد.
    """
    from retail.models import SalesOrderReservation

    for line in order.lines.all():
        pending = (line.quantity or Decimal("0")) - (line.invoiced_quantity or Decimal("0"))
        active = SalesOrderReservation.objects.filter(order_line=line, released=False).first()
        if pending <= 0:
            if active is not None:
                active.released = True
                active.released_at = timezone.now()
                active.save(update_fields=["released", "released_at"])
            continue
        if active is not None:
            if active.quantity != pending:
                active.quantity = pending
                active.save(update_fields=["quantity"])
            continue
        # سطر كان محجوزًا ثم تحرر (فاتورة عُكست): يُعاد تفعيل حجزه بكميته
        # الجديدة بدل إنشاء صف آخر — والتاريخ يبقى على السطر نفسه.
        restored = SalesOrderReservation.objects.filter(order_line=line).order_by("-pk").first()
        if restored is None:
            # أمر أُنشئ قبل الميزة (بلا أي صف حجز): لا نُنشئ حجزًا من هنا.
            continue
        restored.released = False
        restored.released_at = None
        restored.quantity = pending
        restored.save(update_fields=["released", "released_at", "quantity"])


def _reserve_order_invoiced(invoice, preferred=None):
    """حجز كميات أمر البيع لسطور فاتورة مسودة أُعيد بناء بنودها.

    تعديل بنود المسودة يحذف السطور ويعيد إنشاءها، فيضيع الربط بسطر الأمر
    ويبقى الأمر محجوزًا بكمية قديمة لا تطابق فاتورته (حجز أبدي، أو فوترة
    مزدوجة للفرق). هنا تُحجز الكميات من جديد على سطور الأمر بالترتيب،
    وتُربط السطور بالرابط الذي يمشي عليه التحرير لاحقًا.
    """
    order = invoice.sales_order
    # ترتيب ثابت بالمعرّف: بلا ترتيب كان «أول سطر فيه الكمية» يعتمد على
    # ترتيب القاعدة، فينزل حجز الصنف المكرر على سطر غير المتوقع.
    order_lines = list(order.lines.select_for_update().order_by("pk"))
    preferred = preferred or {}
    for line in invoice.lines.all():
        need = line.quantity
        # السطر الذي كانت الفاتورة مربوطة به قبل التعديل أولًا (المستخدم
        # عدّل الكمية لا السطر)، ثم بقية سطور نفس الصنف بالترتيب.
        wanted = preferred.get(line.product_id)
        candidates = [ol for ol in order_lines if ol.pk == wanted]
        candidates += [ol for ol in order_lines if ol.pk != wanted and ol.product_id == line.product_id]
        for ol in candidates:
            if need <= 0:
                break
            if ol.product_id != line.product_id:
                continue
            free = ol.quantity - ol.invoiced_quantity
            if free <= 0:
                continue
            take = min(need, free)
            ol.invoiced_quantity += take
            ol.save(update_fields=["invoiced_quantity"])
            line.sales_order_line = ol
            line.save(update_fields=["sales_order_line"])
            need -= take
    _refresh_order_status(order)


@transaction.atomic
def delete_sales_invoice_draft(invoice, *, created_by=None):
    """حذف مسودة فاتورة بيع وتحرير حجز كميات أمر البيع.

    بوالص النقل المرتبطة بالمسودة ترجع «مسلمة غير مفوترة» قبل الحذف،
    وإلا بقيت معلّقة بلا فاتورة بعد أن يفرغ الربط بالحذف.
    """
    invoice = _lock_sales_invoice(invoice)
    if invoice.status != SalesInvoice.Status.DRAFT:
        raise ValueError("لا يمكن حذف فاتورة غير مسودة — اعكس المرحّلة بدلًا من حذفها.")
    if invoice.waybills.exists():
        from logistics.services import release_waybills_of_deleted_invoice

        release_waybills_of_deleted_invoice(invoice)
    # مسودة فاتورة خدمة: تُحرَّر أوامر الشغل ودورة الفوترة قبل الحذف،
    # وإلا بقيت الأوامر «مفوترة» بفاتورة لم تعد موجودة والدورة بلا
    # فاتورة — نفس فقد الشهر الصامت الذي يعالجه مسار العكس.
    from services.services import release_services_for_invoice

    release_services_for_invoice(invoice, actor=created_by, draft_invoice=True)
    _release_order_invoiced(invoice, actor=created_by)
    log_action(
        user=created_by,
        company=invoice.company,
        action="delete",
        resource_type="sales_invoice",
        object_id=invoice.pk,
        branch=getattr(invoice, "branch", None),
        label=display_number(invoice),
        details={
            "snapshot": {
                "customer": invoice.customer_id,
                "invoice_date": str(invoice.invoice_date),
                "payment_method": invoice.payment_method,
                "total": str(invoice.total),
                "sales_order": invoice.sales_order_id,
                "lines": invoice.lines.count(),
            }
        },
    )
    invoice.delete()


def _invoice_receipts_policy(invoice: SalesInvoice):
    """سياسة عكس فاتورة عليها تحصيل مخصص (موثقة).

    التخصيص المخزَّن يربط الإيصال بهذه الفاتورة. عكسها وهو قائم يترك
    التخصيص معلّقًا على فاتورة ملغاة ويحوّل ذمة العميل إلى رصيد دائن
    بلا مستند يفسّره (1100 يصبح سالبًا بقيمة التحصيل). فيُرفض العكس حتى
    يُلغى التخصيص أو يُعكس الإيصال نفسه.
    """
    from retail.models import ReceiptAllocation

    allocations = list(
        ReceiptAllocation.objects.filter(invoice=invoice, receipt__status=CustomerReceipt.Status.POSTED).select_related(
            "receipt"
        )
    )
    if allocations:
        numbers = ", ".join(sorted({row.receipt.number for row in allocations}))
        raise ValueError(
            f"الفاتورة عليها تحصيل مخصص ({numbers}) — اعكس الإيصال أو ألغِ تخصيصه أولًا، "
            "ثم اعكس الفاتورة. عكسها الآن يترك التخصيص على فاتورة ملغاة ويقلب ذمة العميل إلى رصيد دائن بلا مستند."
        )
    return allocations


def _batch_has_cost_layers(company, branch, product, batch) -> bool:
    """هل لتشغيلة البند طبقات تكلفة موسومة بها؟

    الطبقات تُوسم بالتشغيلة عند الاستلام، لكن بيانات قديمة (أو استلامات
    سبقت ربط الطبقة بالتشغيلة) قد تحمل رصيد تشغيلة بلا طبقات موسومة.
    الصرف بمحدِّد التشغيلة عندئذٍ يُرفض بـ«الطبقات غير كافية» فيتوقف
    البيع. فيُمرَّر محدد التشغيلة فقط إن كانت لها طبقات موسومة؛ وإلا
    صرف عادي بالطريقة المعتادة (سلوك ما قبل الربط).
    """
    from .models import StockCostLayer

    return StockCostLayer.objects.filter(
        company=company, branch=branch, product=product, batch=batch, quantity__gt=0
    ).exists()


def _warehouse_quantity(company, branch, product, warehouse) -> Decimal:
    """رصيد منتج في مخزن بعينه (مجموع صفوفه — صف واحد عادةً)."""
    return Stock.objects.filter(company=company, branch=branch, product=product, warehouse=warehouse).aggregate(
        total=models_Sum("quantity")
    )["total"] or Decimal("0")


def _invoice_returns(invoice: SalesInvoice):
    """مرتجعات الفاتورة: بربط الرأس أو بربط بند المرتجع ببندها.

    الربط بالرأس وحده كان يُخفي المرتجع المرتبط بندًا فقط (بلا ربط رأس)،
    فيُعكس أصل الفاتورة وفيها مرتجع مرحّل: 1100 تنقلب دائنًا و1200 يتضخّم.
    """
    return list(
        SalesReturn.objects.filter(
            models_Q(sales_invoice=invoice) | models_Q(sales_invoice__isnull=True, lines__invoice_line__invoice=invoice)
        ).distinct()
    )


def _invoice_returns_policy(invoice: SalesInvoice):
    """سياسة عكس فاتورة بيع لها مرتجعات (موثقة):

    - بلا مرتجعات: العكس المباشر مسموح.
    - مرتجع مسودة: لا يمنع العكس (L-038) — المسودة بلا قيد ولا حركة
      مخزون، فحجز الفاتورة بسببها كان يمنع تصحيح فاتورة تُرك لها مرتجع
      مسودة. المسودة تبقى كما هي، وترحيلها بعد العكس مرفوض أصلًا لأن
      الترحيل يشترط فاتورة مرحّلة، فتُحذف من شاشة المرتجعات.
    - مرتجع مرحّل: العكس المباشر مرفوض — اعكس المرتجع أولًا
      (reverse_sales_return) أو استخدم المسار المرتبط
      reverse_sales_invoice_and_returns الذي يعكس المرتجعات ثم الفاتورة.
    """
    returns = _invoice_returns(invoice)
    posted = [r for r in returns if r.status == SalesReturn.Status.POSTED]
    if posted:
        numbers = ", ".join(r.number for r in posted)
        raise ValueError(
            f"الفاتورة بها مرتجع مرحّل ({numbers}) — العكس المباشر مرفوض؛ "
            "اعكس المرتجع أولًا (عكس المرتجع) أو استخدم المسار المرتبط الذي يعكس المرتجعات ثم الفاتورة."
        )
    return returns


def _invoice_advance_policy(invoice):
    """سياسة عكس فاتورة عليها تخصيص دفعة مقدمة أو اعتراف مرتبط بها (موثقة).

    التخصيص/الاعتراف قيد مستقل عن قيد الفاتورة: عكس الفاتورة وحده
    يلغي الإيراد والذمة ويترك الالتزام 2140 منخفضًا (وقد يصبح 1100
    دائنًا) بلا مستند يفسّره. فيُرفض العكس حتى يُعكس التخصيص أو
    الاعتراف من مساره، على قاعدة عكس فاتورة عليها تحصيل مخصص. الحارس
    مطلوب حتى للاعترافات القديمة المربوطة بفاتورة قبل إلغاء ذلك المسار.
    """
    allocations = list(
        CustomerAdvanceAllocation.objects.filter(invoice=invoice).exclude(reversed=True).select_related("advance")
    )
    if allocations:
        numbers = ", ".join(sorted({row.advance.number for row in allocations}))
        raise ValueError(
            f"الفاتورة عليها تخصيص دفعة مقدمة ({numbers}) — اعكس التخصيص أولًا من شاشة الدفعة المقدمة، "
            "ثم اعكس الفاتورة. عكسها الآن يترك التزام 2140 منخفضًا وذمة العميل مقلوبة بلا مستند يفسّرها."
        )
    recognitions = list(
        CustomerAdvanceRecognition.objects.filter(sales_invoice=invoice)
        .exclude(reversed=True)
        .select_related("advance")
    )
    if recognitions:
        numbers = ", ".join(sorted({row.advance.number for row in recognitions}))
        raise ValueError(
            f"الفاتورة عليها اعتراف إيراد دفعة مقدمة ({numbers}) — اعكس الاعتراف أولًا، ثم اعكس الفاتورة. "
            "عكسها الآن يترك الإيراد المعترف به قائمًا والتزام 2140 منخفضًا رغم إلغاء الفاتورة."
        )
    return allocations


def _postable_reversal_date(reversal_date):
    """تاريخ العكس كما يصل ``reverse_journal``: التاريخ المقرَّر، أو None إن كان مستقبلًا.

    ``reverse_journal`` يرفض تاريخًا مستقبليًا صريحًا، وحين يكون تاريخ العكس
    في المستقبل فهو تاريخ القيد الأصلي نفسه (لا يسبق العكس أصله)، و
    ``reverse_journal`` بلا تاريخ صريح يأخذ ``max(اليوم، تاريخ القيد الأصلي)``
    — أي التاريخ نفسه. فالتمرير الصريح محفوظ لما يُرحَّل فعلًا، والنتيجة
    تاريخ واحد في القيد والحركة في الحالتين.
    """
    if reversal_date is None:
        return None
    return reversal_date if reversal_date <= clock_today() else None


@transaction.atomic
def reverse_sales_invoice(
    invoice: SalesInvoice, *, created_by=None, reason="", unit_cost_override=None, entry_date=None
) -> SalesInvoice:
    """عكس فاتورة مرحّلة: إعادة المخزون بتكلفته الأصلية + عكس القيد.

    الجزء المسلَّم مسبقًا بإذن تسليم لا يُعاد للمخزون (البضاعة عند
    العميل) — فقط يُنقَّص من «المسلَّم المُفوتر» في الأمر، فيعود
    رصيده في 1210 بعكس القيد. والجزء غير المسلَّم يُعاد للمخزون
    (وتُعاد تشغيلته/سيريالاته) كالمعتاد.

    سياسة المرتجعات: انظر _invoice_returns_policy — مرتجع مسودة أو
    مرحّل يمنع العكس المباشر.

    unit_cost_override: تكلفة الوحدة الصريحة لسطر بلا أي تاريخ تكلفة
    (حركة صرف أو طبقة) — لا تُخمَّن بالتكلفة الحالية؛ وبلاها يُرفض.
    """
    invoice = _lock_sales_invoice(invoice)
    if invoice.status != SalesInvoice.Status.POSTED:
        raise ValueError("لا يمكن عكس فاتورة غير مرحّلة.")
    if invoice.journal_entry is None:
        raise ValueError("الفاتورة بلا قيد لعكسه.")
    _invoice_returns_policy(invoice)
    _invoice_receipts_policy(invoice)
    _invoice_advance_policy(invoice)
    # قيود فرق التكلفة (5100) التي أنشأتها الفاتورة تُعكس معها.
    from retail.costing import reverse_cost_variance_journals

    reverse_cost_variance_journals(
        company=invoice.company,
        source_type="sales_invoice",
        source_id=invoice.number,
        created_by=created_by,
        entry_date=entry_date or clock_today(),
        reason=reason or "",
    )
    from .tracking import return_serials

    # تاريخ حركة الاستعادة: يوم العكس نفسه (تاريخ قيد العكس) — لا تاريخ
    # الترحيل، وإلا ظهر أثر العكس في فترة غلط في دفتر الحركة والتقارير.
    # `entry_date` الصريح (عكس بتاريخ سابق أو لاحق) يسبق «اليوم»، وإلا صار
    # القيد في فبراير وحركة المخزون وفروق التكلفة في تاريخ آخر.
    # تاريخ واحد للمستند كله: يُقرَّر هنا مرة واحدة ويصل القيد وحركة المخزون
    # معًا (نفس قاعدة المرتجع — reversal_document_date).
    reversal_date = reversal_document_date(
        entry_date or clock_today(),
        invoice.journal_entry.entry_date if invoice.journal_entry is not None else None,
        label="عكس الفاتورة",
        original_label="قيد الفاتورة",
        on_earlier=REVERSAL_BEFORE_ORIGINAL_CLAMP,
    )
    # حارس مستوى المستند: مرة واحدة قبل الأسطر (كل سطر يعيد شرائحه).
    assert_stock_not_restored(
        company=invoice.company,
        source_type="sales_invoice_reverse",
        source_id=invoice.number,
        kind=StockMovement.Kind.SALES_RETURN,
    )
    # بند أمر البيع لكل رابط: تحرير «المسلَّم المُفوتر» يمشي على رابط بند
    # الفاتورة لا على مطابقة المنتج — أمر فيه الصنف على سطرين كان العكس يخصم
    # من السطر الأول ويترك سطر الفاتورة محمّلًا، فتقع الفاتورة التالية على
    # حالة مسلَّم/مفوتر خطأ وتُكلَّف من بند غير بندها.
    order_lines_by_link = {}
    order_lines_by_product = {}
    if invoice.sales_order_id:
        for ol in invoice.sales_order.lines.select_related("product").all():
            order_lines_by_link[ol.pk] = ol
            order_lines_by_product.setdefault(ol.product_id, []).append(ol)
    for line in invoice.lines.select_related("product").all():
        if line.product.is_service:
            continue
        delivered_qty = line.delivered_quantity or Decimal("0")
        # الكميات هنا كلها بالوحدة الأساسية (المسلَّمة والمُصروفة).
        restore_qty = line.base_quantity() - delivered_qty
        if delivered_qty > 0 and invoice.sales_order_id:
            linked = order_lines_by_link.get(line.sales_order_line_id) if line.sales_order_line_id else None
            candidates = order_lines_by_product.get(line.product_id, [])
            if linked is not None:
                # البند المرتبط أولًا وحده. سطور الصنف الأخرى تُقرأ بعده
                # **لفواتير رُحِّلت قبل هذا الإصلاح فقط**: النسخة القديمة كانت
                # تحمّل «المسلَّم المُفوتر» على بند آخر لنفس الصنف، فالتحرير
                # بالرابط وحده يترك ذلك المبلغ محمّلًا على البند الخطأ أبدًا
                # ويُقفل إعادة فوترة مسلَّمه. الفاتورة المُرحَّلة بعد الإصلاح
                # تُطابق كميتها كمية بندها بالضبط، فلا يبقى متبقٍّ يصل لسطر آخر.
                candidates = [linked] + [ol for ol in candidates if ol.pk != linked.pk]
            for ol in candidates:
                if delivered_qty <= 0:
                    break
                take = min(delivered_qty, ol.delivered_invoiced_quantity or Decimal("0"))
                if take > 0:
                    ol.delivered_invoiced_quantity -= take
                    ol.save(update_fields=["delivered_invoiced_quantity"])
                    delivered_qty -= take
        if restore_qty <= 0:
            continue
        consumed_cogs = line.cogs_amount - (line.delivered_cogs or Decimal("0"))
        unit_cost = (
            (consumed_cogs / restore_qty).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
            if restore_qty
            else Decimal("0")
        )
        if not unit_cost:
            # بيع قديم بلا تكلفة على السطر: تُقرأ من حركة الصرف المسجّلة
            # للمستند أو من طبقة FIFO قائمة — لا من التكلفة الحالية، وإلا
            # اختلف عكس تكلفة البضاعة المباعة عن التكلفة الأصلية. وبلا
            # تاريخ إطلاقًا: تكلفة صريحة من طلب العكس، وإلا رفض واضح.
            try:
                unit_cost = line.unit_cost or historical_sale_unit_cost(
                    company=invoice.company,
                    branch=invoice.branch,
                    product=line.product,
                    source_type="sales_invoice",
                    source_id=invoice.number,
                )
            except ValueError:
                if unit_cost_override is None:
                    raise ValueError(
                        f"لا يمكن تحديد التكلفة الأصلية لبيع «{line.product.name}» — "
                        "حدّد تكلفة الوحدة صراحةً في طلب العكس، أو شغّل init_stock_costs "
                        "لبناء تكلفة المخزون التاريخية."
                    ) from None
                unit_cost = Decimal(str(unit_cost_override))
        # تُعاد الكمية إلى نفس المخزن الذي صُرفت منه عند البيع.
        restore_warehouse = _movement_warehouse(
            invoice.company, line.product, "sales_invoice", invoice.number, kind=StockMovement.Kind.SALE
        )
        if line.layer_breakdown:
            returned_allocations = []
            for rl in SalesReturnLine.objects.filter(invoice_line=line, sales_return__status=SalesReturn.Status.POSTED):
                returned_allocations.extend(rl.layer_breakdown or [])
            remaining_breakdown = subtract_breakdowns(line.layer_breakdown, returned_allocations)
            # المتبقي بعد مرتجعات مرحّلة قد يقل عن restore_qty إن
            # رُدّ جزء؛ نعيد الشرائح المتبقية بعينها فقط.
            if remaining_breakdown:
                restore_stock_layers(
                    company=invoice.company,
                    branch=invoice.branch,
                    product=line.product,
                    breakdown=remaining_breakdown,
                    kind=StockMovement.Kind.SALES_RETURN,
                    source_type="sales_invoice_reverse",
                    source_id=invoice.number,
                    created_by=created_by,
                    movement_date=reversal_date,
                    warehouse=_restore_layer_warehouse(restore_warehouse, remaining_breakdown),
                )
        else:
            restore_stock(
                company=invoice.company,
                branch=invoice.branch,
                product=line.product,
                quantity=restore_qty,
                unit_cost=unit_cost,
                kind=StockMovement.Kind.SALES_RETURN,
                source_type="sales_invoice_reverse",
                source_id=invoice.number,
                created_by=created_by,
                warehouse=restore_warehouse,
                movement_date=reversal_date,
            )
        tracking = line.product.tracking_mode
        if tracking == Product.TrackingMode.BATCH and line.batch_id:
            batch = ProductBatch.objects.select_for_update().get(pk=line.batch_id)
            batch.quantity += restore_qty
            batch.save(update_fields=["quantity"])
        elif tracking == Product.TrackingMode.SERIAL:
            numbers = [row.serial.serial_number for row in line.serials.select_related("serial").all()]
            if numbers:
                return_serials(
                    company=invoice.company, branch=invoice.branch, product=line.product, serial_numbers=numbers
                )
    # القيد بتاريخ العكس نفسه الذي أخذته الحركة — لا بتاريخ الطلب غير المعدّل.
    reversal_entry = reverse_journal(
        invoice.journal_entry, created_by=created_by, entry_date=_postable_reversal_date(reversal_date)
    )
    # بيع عربية: عكس الفاتورة يُرجع الحجز فعّالًا والعربية محجوزة ويُلغي قيد
    # تطبيق العربون — وإلا بقيت العربية مباعة والحجز محوّلًا والـ2140/1100
    # تحمل أثر بيع ملغى.
    from cartrade.services import release_reservations_for_invoice

    release_reservations_for_invoice(invoice, user=created_by)
    from logistics.services import (
        restore_waybill_unbilled_revenue_for_invoice,
        reverse_waybill_costs_for_invoice,
    )

    reverse_waybill_costs_for_invoice(invoice, actor=created_by)
    restore_waybill_unbilled_revenue_for_invoice(invoice, actor=created_by)
    # إعادة أرصدة الخزينة كما كانت قبل الترحيل.
    if invoice.payment_method != SalesInvoice.PaymentMethod.CREDIT:
        from treasury.models import TreasuryAccount

        for payment in invoice.payments.all():
            locked = TreasuryAccount.objects.select_for_update().get(pk=payment.treasury_account_id)
            _assert_treasury_for_document(locked, invoice.branch, label="الفاتورة")
            locked.current_balance -= payment.amount
            locked.save(update_fields=["current_balance"])
    previous_status = invoice.status
    invoice.status = SalesInvoice.Status.REVERSED
    invoice.save(update_fields=["status"])
    # فاتورة خدمات (دورة اشتراك أو أوامر شغل): تُحرَّر أوامرها ودورتها
    # الآن، وإلا بقيت «مفوترة» بفاتورة معكوسة واختفى الشهر من الفوترة
    # بلا إشعار. المنطق في services — لا تكرار هنا.
    from services.services import release_services_for_invoice

    release_services_for_invoice(invoice, actor=created_by)
    _release_order_invoiced(invoice, actor=created_by)
    log_action(
        user=created_by,
        company=invoice.company,
        action="reverse",
        resource_type="sales_invoice",
        object_id=invoice.pk,
        branch=getattr(invoice, "branch", None),
        label=display_number(invoice),
        details={
            # رقم قيد العكس: يظهر في سطر واحد في سجل المستند («عكس · JV-00077»)
            # بلا ما المستخدم يدوّر عليه في شاشة القيود.
            "journal_number": reversal_entry.number,
            "from_status": previous_status,
            "to_status": invoice.status,
            "total": str(invoice.total),
            "reason": (reason or "")[:500],
            # مرتجعات مسودة باقية بلا أثر (L-038): تُذكر في التدقيق حتى
            # يُعرف ما تُرك على الفاتورة بعد عكسها.
            "draft_returns_left": [
                r.number or f"#{r.pk}" for r in _invoice_returns(invoice) if r.status == SalesReturn.Status.DRAFT
            ],
        },
    )
    # فاتورة نقل معكوسة: بوالصها ترجع «مسلمة» لا «مفوترة».
    from logistics.services import sync_waybill_invoice_status

    sync_waybill_invoice_status(invoice)
    return invoice


@transaction.atomic
def reverse_sales_invoice_and_returns(
    invoice: SalesInvoice, *, created_by=None, reason="", unit_cost_override=None
) -> SalesInvoice:
    """المسار المرتبط لعكس فاتورة بها مرتجعات مرحّلة: يعكس كل مرتجع
    مرحّل أولًا (فيعيد المخزون والقيود لحال ما قبل المرتجع)، ثم يعكس
    الفاتورة نفسها — فيتصفّر أثر 1200/1210/5000 ورصيد العميل 1100.
    مرتجع مسودة لا يمنع المسار (L-038): لا يُرحَّل ولا يُعكس — مسودة بلا
    أثر، وترحيلها بعد العكس مرفوض لأن الفاتورة لم تبق مرحّلة.

    L-020: هذا المسار أخطر من العكس المفرد (يعكس الفاتورة **وكل**
    مرتجعاتها)، وكان يمرّ بلا سبب مكتوب ولا أثر في التدقيق بينما
    `POST /reverse/` المفرد يشترطه. السبب إلزامي هنا بنفس الصياغة."""
    if not str(reason or "").strip():
        raise ValueError("عكس الفاتورة مع مرتجعاتها يحتاج سببًا مكتوبًا يُسجَّل في سجل التدقيق.")
    if invoice.status != SalesInvoice.Status.POSTED:
        raise ValueError("لا يمكن عكس فاتورة غير مرحّلة.")
    returns = _invoice_returns(invoice)
    for sales_return in sorted(returns, key=lambda r: r.pk, reverse=True):
        if sales_return.status == SalesReturn.Status.POSTED:
            reverse_sales_return(sales_return, created_by=created_by)
    return reverse_sales_invoice(
        invoice, created_by=created_by, reason=str(reason).strip(), unit_cost_override=unit_cost_override
    )


class _TotalsLine:
    """بند وهمي لـ compute_doc_totals: الإجمالي والنسبة فقط.

    compute_doc_totals لا يقرأ من البند غير line_total وtax_rate، فبند
    غير محفوظ بهذين الحقلين يحسب به نفس معادلة الترحيل بالحرف — لا نسخة
    ثانية من المعادلة في الواجهة ولا في مسار المعاينة.
    """

    __slots__ = ("line_total", "tax_rate")

    def __init__(self, line_total, tax_rate):
        self.line_total = line_total
        self.tax_rate = tax_rate


_POS_PRICE_FIELDS = ("unit_price", "tax_rate")


def _pos_overrides_by_product(price_overrides):
    """خريطة تعديلات السعر المعتمدة: {معرّف الصنف: (السعر, النسبة أو None)}."""
    overrides = {}
    for row in price_overrides or []:
        if not isinstance(row, dict) or row.get("product") in (None, ""):
            raise ValueError("تعديل السعر يحتاج الصنف وسعر الوحدة.")
        try:
            product_id = int(row["product"])
        except (TypeError, ValueError):
            raise ValueError("صنف تعديل السعر غير صحيح.") from None
        if row.get("unit_price") in (None, ""):
            raise ValueError("تعديل السعر يحتاج سعر وحدة.")
        overrides[product_id] = (row["unit_price"], row.get("tax_rate"))
    return overrides


def _resolve_pos_lines(*, company, items, customer, price_overrides=None, can_override_price=False, branch=None):
    """بنود نقطة البيع بعد استبدال سعر وضريبة العميل بكتالوج الأصناف.

    السعر والنسبة يأتيان من قائمة الأسعار أو سعر بيع الصنف ونسبته
    المخزنة دائمًا؛ وأي unit_price أو tax_rate داخل بند الطلب يُرفض —
    المتصفح لا يُملي على الدفتر سعرًا ولا ضريبة. تعديل السعر مسار
    صريح منفصل (price_overrides) محمي بصلاحية retail:approve، ويُسجَّل
    في التدقيق مع بقية التفاصيل.

    يعيد (بنود محسوبة، خريطة التعديلات المستخدمة، قائمة الأسعار التي
    سعّرت السلة أو None إن لم تُسعّرها قائمة واحدة).
    """
    from decimal import InvalidOperation

    from price_lists.services import resolve_line_pricing

    def _decimal(value, label):
        try:
            result = Decimal(str(value))
        except (InvalidOperation, TypeError, ValueError):
            raise ValueError(f"{label} غير صحيح.") from None
        if not result.is_finite():
            raise ValueError(f"{label} غير صحيح.")
        return result

    overrides = _pos_overrides_by_product(price_overrides)
    if overrides and not can_override_price:
        raise ValueError("تعديل سعر الوحدة في نقطة البيع يحتاج صلاحية الاعتماد (retail:approve).")
    resolved = []
    used_overrides = {}
    applied_lists = {}
    seen = set()
    seen_products = set()
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("بند البيع غير صحيح.")
        for field in _POS_PRICE_FIELDS:
            if field in item:
                raise ValueError(
                    "سعر الوحدة ونسبة الضريبة يأتيان من كتالوج الأصناف ولا يُرسلان من العميل؛ "
                    "لتعديل سعر استخدم مسار تعديل السعر المعتمد."
                )
        product = item.get("product")
        if product in (None, ""):
            raise ValueError("كل بند يحتاج صنفًا.")
        if isinstance(product, (int, str)):
            # معرف صنف غلط (أو صنف شركة أخرى) كان يرمي DoesNotExist خامًا
            # فيصل للشاشة نص إنجليزي بلا اسم الصنف؛ رسالة عربية صريحة
            # بالمعرف المرفوض أوضح للمستخدم.
            raw_id = product
            try:
                product = Product.objects.get(pk=product, company=company)
            except (Product.DoesNotExist, ValueError, TypeError):
                raise ValueError(f"الصنف بالمعرف «{raw_id}» غير موجود في هذه الشركة.") from None
        elif product.company_id != company.pk:
            raise ValueError("المنتج لا ينتمي إلى شركة البيع.")
        quantity = _decimal(item.get("quantity"), "الكمية")
        if quantity <= 0:
            raise ValueError("الكمية يجب أن تكون أكبر من صفر.")
        pricing = resolve_line_pricing(
            company=company, kind="SALE", product=product, partner=customer, quantity=quantity
        )
        list_price = pricing.unit_price
        catalog_price = list_price if list_price is not None else product.sale_price
        # القائمة التي سعّرت البند فعلًا — تُحفظ على فاتورة نقطة البيع، فلا
        # أثر يوضّح أي قائمة طبّقت سعر الكاشير (نفس عيب فاتورة البيع).
        if pricing.price_list is not None:
            applied_lists[pricing.price_list.pk] = pricing.price_list
        unit_price = catalog_price
        tax_rate = product.tax_rate
        if product.pk in overrides:
            raw_price, raw_tax = overrides[product.pk]
            unit_price = _decimal(raw_price, "سعر الوحدة المعتمد")
            if raw_tax not in (None, ""):
                tax_rate = _decimal(raw_tax, "نسبة الضريبة المعتمدة")
            # سعر الكتالوج يُحفظ مع التعديل: الفرق عنه خصم فعلي (LM-001)،
            # فلا بد من قياسه على سياسة خصم الشركة ومن تسجيله في التدقيق.
            used_overrides[product.pk] = {
                "unit_price": unit_price,
                "tax_rate": tax_rate,
                "catalog_price": catalog_price,
                "quantity": quantity,
            }
        # تتبع التشغيلة/السيريال من البند نفسه: بند بلا تشغيلة/سيريالات
        # كان يُنشأ ثم يرفضه الترحيل (المنتج متتبع) فتتعطل نقطة البيع.
        batch = None
        serial_numbers = [str(n).strip() for n in (item.get("serial_numbers") or []) if str(n).strip()]
        if product.tracking_mode == Product.TrackingMode.BATCH:
            raw_batch = item.get("batch")
            if raw_batch in (None, "") and branch is not None:
                # «اختر التشغيلة» بلا تشغيلات متاحة رسالة عمياء: الكاشير
                # يفتح القائمة فلا يجد شيئًا. نفرّق بين الحالتين.
                if not ProductBatch.objects.filter(
                    company=company, branch=branch, product=product, quantity__gt=0
                ).exists():
                    raise ValueError(
                        f"الصنف {product.name} متتبع بالتشغيلة ولا توجد تشغيلات متاحة في هذا الفرع — "
                        "استلم بضاعة للصنف أو أنشئ تشغيلة أولًا."
                    )
                raise ValueError(f"المنتج {product.name} متتبع بالتشغيلة — اختر التشغيلة قبل البيع.")
            if raw_batch not in (None, ""):
                try:
                    batch = ProductBatch.objects.get(pk=int(raw_batch), company=company, branch=branch, product=product)
                except (ProductBatch.DoesNotExist, TypeError, ValueError):
                    raise ValueError(
                        f"التشغيلة المختارة للمنتج {product.name} غير صحيحة أو ليست في فرع البيع."
                    ) from None
        elif product.tracking_mode == Product.TrackingMode.SERIAL:
            if len(serial_numbers) != serial_units(product, quantity):
                raise ValueError(f"عدد سيريالات {product.name} ({len(serial_numbers)}) لا يساوي الكمية ({quantity}).")
        discount_amount = _decimal(item.get("discount_amount") or "0", "خصم البند")
        if unit_price < 0 or tax_rate < 0 or discount_amount < 0:
            raise ValueError("السعر والضريبة والخصم لا يمكن أن تكون سالبة.")
        if tax_rate > MAX_LINE_TAX_RATE:
            raise ValueError("نسبة الضريبة لا تتجاوز 100%.")
        gross = (quantity * unit_price).quantize(CENT, rounding=ROUND_HALF_UP)
        if discount_amount > gross:
            raise ValueError("خصم البند أكبر من قيمته.")
        # نفس المنتج (ونفس التشغيلة) مرتين في السلة كان يصطدم بقيد
        # uniq_invoice_product فيرد 500 من قاعدة البيانات.
        key = (product.pk, batch.pk if batch is not None else None)
        if key in seen:
            raise ValueError(f"الصنف {product.name} مكرر في السلة — اجمع كميته في بند واحد.")
        resolved.append((product, quantity, unit_price, tax_rate, discount_amount, batch, serial_numbers))
        seen.add(key)
        seen_products.add(product.pk)
    if set(overrides) - seen_products:
        raise ValueError("تعديل سعر لصنف ليس في السلة.")
    # قائمة واحدة فقط تُحفظ كمرجع: سلة سعّرت بندودها من قائمتين لا مرجع
    # واحد صادق لها، فتبقى بلا قائمة بدل مرجع مضلّل.
    applied_list = next(iter(applied_lists.values())) if len(applied_lists) == 1 else None
    return resolved, used_overrides, applied_list


def _pos_default_adjustment_discount(company, customer, net_before_adjustments):
    """خصم بنود العميل الافتراضية كما ستُطبَّق على الفاتورة — بلا حفظ.

    المعاينة كانت تحسب بلا هذه البنود بينما البيع يطبّقها، فتعدّي الشاشة
    المعاينة ثم يرفض البيع بـ400. نفس شروط `apply_sales_invoice_adjustments`
    ونفس معادلة النسبة (من الصافي بعد خصم المستند وقبل الضريبة).
    """
    if customer is None:
        return Decimal("0")
    from .models import SalesInvoiceAdjustmentItem

    items = SalesInvoiceAdjustmentItem.objects.filter(
        company=company,
        customer=customer,
        is_active=True,
        apply_by_default=True,
        account__company=company,
        account__is_active=True,
    ).order_by("sort_order", "id")
    discount = Decimal("0")
    for item in items:
        if item.kind != SalesInvoiceAdjustmentItem.Kind.DEDUCTION:
            continue
        if item.calc_type == SalesInvoiceAdjustmentItem.CalcType.PERCENT:
            amount = (net_before_adjustments * item.value / Decimal("100")).quantize(CENT, rounding=ROUND_HALF_UP)
        else:
            amount = item.value.quantize(CENT, rounding=ROUND_HALF_UP)
        discount += amount
    return discount


def _pos_effective_discount(
    resolved_items, used_overrides, invoice_discount, adjustments=(), extra_discount=Decimal("0")
):
    """(النسبة %، مبلغ الخصم الفعلي، فرق السعر اليدوي) لسلة نقطة البيع.

    الخصم الفعلي = خصومات البنود + خصم الفاتورة + **فرق السعر اليدوي**
    عن سعر الكتالوج + **بنود الخصم المرنة للعميل**. تعديل السعر لأسفل
    خصم فعلي: كان يمرّ خارج سياسة خصم الشركة تمامًا لأن السعر المخفَّض
    لا يظهر في أي حقل خصم (LM-001)، والنسبة كانت تُقاس على السعر
    المخفَّض نفسه فتبدو أصغر من حقيقتها. وبنود العميل المرنة تُطبَّق بعد
    الإنشاء، فتُحسب هنا من صفوفها المطبَّقة لا تُترك خارج الفحص.
    """
    manual = Decimal("0")
    gross = Decimal("0")
    line_discounts = Decimal("0")
    for product, quantity, unit_price, _tax_rate, discount_amount, _batch, _serials in resolved_items:
        override = used_overrides.get(product.pk)
        catalog_price = override["catalog_price"] if override else unit_price
        gross += quantity * catalog_price
        line_discounts += discount_amount
        if override and catalog_price > unit_price:
            manual += (catalog_price - unit_price) * quantity
    # بند خصم مرن مبلغه سالب في signed_amount (يُضاف للإجمالي الفرعي).
    adjustment_discounts = sum(
        (-adjustment.signed_amount for adjustment in adjustments if (adjustment.signed_amount or 0) < 0),
        Decimal("0"),
    )
    amount = (
        line_discounts + Decimal(invoice_discount or 0) + manual + adjustment_discounts + Decimal(extra_discount or 0)
    ).quantize(CENT, rounding=ROUND_HALF_UP)
    # نفس تقريب الفاتورة والمرتجع (لأعلى) — كانت لأقرب قرشين هنا فقط،
    # فالسلة الواحدة تُحسب 15.00% عند الكاشير و15.01% عند الاعتماد.
    from approvals.services import discount_percentage

    pct = discount_percentage(amount, gross)
    return pct, amount, manual


def _assert_pos_discount_within_policy(company, pct, amount):
    """سياسة خصم الشركة تحكم سلة نقطة البيع قبل ترحيلها (LM-001).

    نقطة البيع تُرحّل البيع فورًا، فلا يوجد مستند بعد لتعليق طلب اعتماد
    مالي عليه؛ فوق الحد تُرفض السلة برسالة توجّه لفاتورة بيع عادية
    تُعتمد ماليًا — لا يُنشأ بيع فوق السياسة بلا اعتماد.
    """
    if amount <= 0:
        return
    from approvals.models import FinancialApprovalRequest
    from approvals.services import check_discount_policy

    blocked, cap_reason = check_discount_policy(company, FinancialApprovalRequest.DocType.SALES_INVOICE, pct, amount)
    if not blocked:
        return
    raise ValueError(
        f"البيع مرفوض: {cap_reason} الخصم الفعلي {pct}% ({amount}) يشمل فرق السعر اليدوي عن سعر الكتالوج. "
        "نقطة البيع لا تُرحّل خصمًا فوق حد الشركة — أنشئ فاتورة بيع عادية واعتمدها ماليًا أولًا."
    )


def preview_pos_sale(
    *, company, items, customer=None, invoice_discount=Decimal("0"), price_overrides=None, can_override_price=False
):
    """إجماليات سلة نقطة البيع على السيرفر قبل البيع.

    نفس تحليل البنود ونفس compute_doc_totals المستخدمين عند الترحيل،
    فلا تُحسب الإجماليات في المتصفح ولا تختلف عمّا سيُسجَّل في الدفتر.
    """
    from decimal import InvalidOperation

    def _decimal(value, label):
        try:
            result = Decimal(str(value))
        except (InvalidOperation, TypeError, ValueError):
            raise ValueError(f"{label} غير صحيح.") from None
        if not result.is_finite():
            raise ValueError(f"{label} غير صحيح.")
        return result

    invoice_discount = _decimal(invoice_discount or "0", "خصم الفاتورة")
    if invoice_discount < 0:
        raise ValueError("خصم الفاتورة لا يمكن أن يكون سالبًا.")
    resolved, used_overrides, _applied_list = _resolve_pos_lines(
        company=company,
        items=items,
        customer=customer,
        price_overrides=price_overrides,
        can_override_price=can_override_price,
        branch=None,
    )
    # نفس سقف السياسة الذي يحكم الترحيل: الشاشة تُظهر الرفض قبل البيع لا بعده.
    totals_lines = []
    rows = []
    for product, quantity, unit_price, tax_rate, discount_amount, _batch, _serials in resolved:
        line_total = (quantity * unit_price - discount_amount).quantize(CENT, rounding=ROUND_HALF_UP)
        totals_lines.append(_TotalsLine(line_total, tax_rate))
        rows.append(
            {
                "product": product.pk,
                "name": product.name,
                "quantity": str(quantity),
                "unit_price": str(unit_price),
                "tax_rate": str(tax_rate),
                "discount_amount": str(discount_amount),
                "line_total": str(line_total),
            }
        )
    subtotal, discount_total, tax_total, total = compute_doc_totals(totals_lines, invoice_discount)
    # نفس سقف السياسة الذي يحكم الترحيل — بعد بنود العميل الافتراضية:
    # الشاشة تُظهر الرفض قبل البيع لا بعده.
    preview_pct, preview_amount, _manual = _pos_effective_discount(
        resolved,
        used_overrides,
        invoice_discount,
        extra_discount=_pos_default_adjustment_discount(company, customer, subtotal - discount_total),
    )
    _assert_pos_discount_within_policy(company, preview_pct, preview_amount)
    return {
        "lines": rows,
        "subtotal": str(subtotal),
        "discount_total": str(discount_total),
        "tax_total": str(tax_total),
        "total": str(total),
    }


@transaction.atomic
def pos_sale(
    *,
    company,
    branch,
    payment_method,
    treasury_account=None,
    items,
    payments=None,
    customer=None,
    invoice_discount=Decimal("0"),
    created_by=None,
    warehouse=None,
    location=None,
    can_override_price=False,
    price_overrides=None,
    override_reason=None,
) -> SalesInvoice:
    """بيع سريع (نقطة بيع): إنشاء فاتورة من items وترحيلها فورًا.

    items: قائمة {product (كائن أو id), quantity, discount_amount?}.
    السعر والنسبة من الكتالوج: أي unit_price أو tax_rate داخل بند يُرفض،
    وتعديل السعر مسار صريح عبر price_overrides (يحتاج can_override_price).
    payments: للدفع المختلط قائمة {method, treasury_account, amount}.
    warehouse/location (اختياريان): مخزن/موقع الصرف — المفقود يُحلّ
    إلى المخزن الافتراضي للفرع.
    override_reason: سبب مكتوب لأي تعديل سعر/ضريبة أو خصم — إلزامي
    ويُسجَّل في سجل التدقيق (LM-001).

    وردية مفتوحة شرط للبيع، ودرج واحد لها: النقدية لا تدخل إلا
    خزينة الجلسة نفسها — اختيار خزينة نقدية أخرى مرفوض حتى لا
    تختلط نقدية درجين في مطابقة إغلاق واحدة.
    """
    payment_method = str(payment_method or SalesInvoice.PaymentMethod.CASH).upper()
    # قفل صف الوردية **مشترك** مع الإغلاق: بيع بدأ قبل الإغلاق ويرحّل بعده
    # كان يزيد الخزينة بعد حساب المتوقع، فيطلع فرق بين الدرج ومحضر الإغلاق.
    # الإغلاق بيقفل نفس الصف (`close_pos_session`)، فالترتيب واحد ولا
    # deadlock. بعد القفل تُعاد قراءة الحالة: وردية اتقفلت أثناء انتظارنا
    # تُرفض، والبيع ما يترحّلش عليها.
    # حارس الدفعات المختلطة (M-040): كانت تُتجاهل صامتة مع طريقة غير
    # مختلطة، وMIXED بلا سطور يمرّ بلا قبض.
    payments = list(payments or [])
    if payment_method == SalesInvoice.PaymentMethod.MIXED and not payments:
        raise ValueError("الدفع المختلط يحتاج سطر دفعة واحدًا على الأقل (نقدي/بنكي).")
    if payments and payment_method != SalesInvoice.PaymentMethod.MIXED:
        # شاشة البيع ترسل سطر الدفعة مع النقدي/البنكي، والخدمة تعيد بناء
        # دفعة النقد/البنك عند الترحيل (_sync_invoice_payments). لا نرفض
        # السطر، لكن لا نمرّره وهو يخالف طريقة الفاتورة أو حساب خزينتها.
        for pay in payments:
            line_method = str(pay.get("method") or SalesPayment.Method.CASH).upper()
            if line_method not in SalesPayment.Method.values:
                raise ValueError("طريقة الدفعة غير معروفة — نقدي (CASH) أو بنكي (BANK).")
            if line_method != payment_method:
                raise ValueError(f"طريقة سطر الدفعة ({line_method}) تخالف طريقة الفاتورة ({payment_method}).")
            account = pay.get("treasury_account")
            if account is None:
                raise ValueError("سطر الدفعة يحتاج حساب خزينة (نقدي أو بنكي).")
            account_id = getattr(account, "pk", account)
            if treasury_account is not None and account_id != getattr(treasury_account, "pk", treasury_account):
                raise ValueError("حساب سطر الدفعة يخالف حساب خزينة الفاتورة.")
    session = (
        PosSession.objects.select_for_update()
        .filter(company=company, branch=branch, status=PosSession.Status.OPEN)
        .order_by("-opened_at")
        .first()
    )
    if session is None:
        raise ValueError("لا توجد وردية نقطة بيع مفتوحة لهذا الفرع — افتح جلسة أولًا.")
    session.refresh_from_db(fields=["status"])
    if session.status != PosSession.Status.OPEN:
        raise ValueError("الوردية اتقفلت — افتح وردية جديدة قبل البيع.")
    from treasury.models import TreasuryAccount

    def _resolve_treasury_account(account):
        if hasattr(account, "kind"):
            return account
        account_id = getattr(account, "pk", account)
        return TreasuryAccount.objects.filter(pk=account_id, company=company).first()

    def _check_payment_account(account, method):
        """طريقة الدفع تطابق نوع الحساب، والنقد لا يدخل إلا درج الجلسة.

        قبل الإصلاح كان الحارس يفحص «نقدي داخل الدرج» فقط: سطر بنكي على
        الدرج النقدي يمر (نوعه صندوق ولا شيء يمنعه)، وسطر نقدي على حساب
        بنكي يمر من المسلسل في الدفعات المختلطة. الحاصل: الدفعة تُقيَّد
        بنكًا والنقد يدخل الدرج — أو العكس — فيظهر الفرق في مطابقة الإغلاق
        بعد شهور لا وقت البيع.
        """
        if account is None:
            return
        resolved = _resolve_treasury_account(account)
        if resolved is None:
            raise PaymentLineError("حساب الخزينة غير موجود في شركتك.")
        if resolved.branch_id is not None and resolved.branch_id != branch.pk:
            raise ValueError("حساب الخزينة لا ينتمي إلى فرع البيع.")
        mismatch = payment_method_account_error(method, resolved)
        if mismatch is not None:
            raise PaymentLineError(mismatch)
        # أي حساب نقدي في البيع هو درج الجلسة نفسه: اختيار صندوق آخر
        # يخلط نقدية درجين في مطابقة إغلاق واحدة (حتى لو كانت طريقة السطر
        # «بنكي» — الحساب نفسه صندوق فلا يُقبل).
        if resolved.kind == TreasuryAccount.Kind.CASH and resolved.pk != session.treasury_account_id:
            raise PaymentLineError("النقدية في الوردية تدخل خزينة الجلسة فقط — لا يمكن اختيار خزينة نقدية أخرى.")

    _check_payment_account(treasury_account, payment_method)
    for pay in payments or []:
        _check_payment_account(pay.get("treasury_account"), pay.get("method", SalesPayment.Method.CASH))
    if payment_method == SalesInvoice.PaymentMethod.CASH and treasury_account is None:
        treasury_account = session.treasury_account
    from decimal import InvalidOperation

    def _decimal(value, label):
        try:
            result = Decimal(str(value))
        except (InvalidOperation, TypeError, ValueError):
            raise ValueError(f"{label} غير صحيح.") from None
        if not result.is_finite():
            raise ValueError(f"{label} غير صحيح.")
        return result

    invoice_discount = _decimal(invoice_discount or "0", "خصم الفاتورة")
    if invoice_discount < 0:
        raise ValueError("خصم الفاتورة لا يمكن أن يكون سالبًا.")
    # IS-01: السعر والضريبة من الكتالوج، ولا قيمة من العميل إلا عبر
    # مسار التعديل المعتمد (price_overrides) بصلاحية retail:approve.
    resolved_items, used_overrides, applied_list = _resolve_pos_lines(
        company=company,
        items=items,
        customer=customer,
        price_overrides=price_overrides,
        can_override_price=can_override_price,
        branch=branch,
    )
    overriding = invoice_discount != 0 or bool(used_overrides)
    if any(row[4] != 0 for row in resolved_items):
        overriding = True
    if overriding and not can_override_price:
        raise ValueError("تعديل سعر الوحدة أو الضريبة أو الخصم في نقطة البيع يحتاج صلاحية الاعتماد.")
    # LM-001: السعر اليدوي والخصم كانا بلا سبب وبلا حد.
    # (١) السبب: تعديل يقلّل الإيراد بلا تفسير مكتوب لا يُسجَّل في الدفتر.
    # (٢) الحد: فرق السعر اليدوي عن سعر الكتالوج خصم فعلي (كان يمرّ
    #     خارج سياسة خصم الشركة تمامًا لأن unit_price المخفَّض لا يظهر
    #     في أي حقل خصم)، فيُقاس مع خصومات البنود وخصم الفاتورة على نفس
    #     حدود سياسة خصم فاتورة البيع.
    reason = str(override_reason or "").strip()
    if overriding:
        reason = validate_override_reason(reason)
    invoice = SalesInvoice.objects.create(
        company=company,
        branch=branch,
        customer=customer,
        invoice_date=clock_today(),
        payment_method=payment_method,
        treasury_account=treasury_account,
        discount_total=Decimal(str(invoice_discount or "0")),
        discount_total_fc=Decimal(str(invoice_discount or "0")),
        # القائمة التي سعّرت السلة — أثر على المستند كفاتورة البيع العادية.
        price_list=applied_list,
        created_by=created_by,
    )
    from .tracking import validate_serials_for_sale

    for product, quantity, unit_price, tax_rate, discount_amount, batch, serial_numbers in resolved_items:
        line = SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=product,
            quantity=quantity,
            unit_price=unit_price,
            tax_rate=tax_rate,
            discount_amount=discount_amount,
            batch=batch,
        )
        if serial_numbers:
            rows = validate_serials_for_sale(
                company=company, branch=branch, product=product, serial_numbers=serial_numbers
            )
            for row in rows:
                InvoiceLineSerial.objects.create(invoice_line=line, serial=row)
    if payment_method == SalesInvoice.PaymentMethod.MIXED and payments:
        from treasury.models import TreasuryAccount

        seen_accounts = set()
        for pay in payments:
            account = pay.get("treasury_account")
            if account is None:
                raise ValueError("سطر الدفعة يحتاج حساب خزينة (نقدي أو بنكي).")
            if isinstance(account, int):
                account = TreasuryAccount.objects.get(pk=account, company=company)
            if account.pk in seen_accounts:
                raise ValueError("حساب خزينة مكرر في الدفعات — اجمع المبلغ في سطر واحد لكل حساب.")
            seen_accounts.add(account.pk)
            method = str(pay.get("method") or SalesPayment.Method.CASH).upper()
            if method not in SalesPayment.Method.values:
                raise ValueError("طريقة الدفعة غير معروفة — نقدي (CASH) أو بنكي (BANK).")
            amount = _decimal(pay.get("amount"), "مبلغ الدفعة")
            if amount <= 0:
                raise ValueError("مبلغ الدفعة يجب أن يكون أكبر من صفر.")
            SalesPayment.objects.create(
                invoice=invoice,
                treasury_account=account,
                method=method,
                amount=amount,
            )
    apply_sales_invoice_adjustments(invoice)
    # الفحص بعد تطبيق بنود العميل المرنة لا قبلها: بند خصم افتراضي على
    # العميل (٢٠% مثلًا) كان يُطبَّق بعد الفحص، فتعدّي السلة بخصم صفر
    # ثم يصبح البيع فوق سياسة الشركة بلا اعتماد (LM-001).
    effective_pct, effective_discount, manual_price_discount = _pos_effective_discount(
        resolved_items, used_overrides, invoice_discount, adjustments=invoice.adjustments.all()
    )
    _assert_pos_discount_within_policy(company, effective_pct, effective_discount)
    # فرق السعر اليدوي يُثبَّت على المستند لا في سجل التدقيق وحده: تقارير
    # الخصم وأي بوابة لاحقة (مرتجع/اعتماد) تقرأ المستند.
    invoice.manual_price_discount = manual_price_discount
    compute_invoice_totals(invoice)
    invoice.save(update_fields=["subtotal", "discount_total", "tax_total", "total", "manual_price_discount"])
    log_action(
        user=created_by,
        company=company,
        action="create",
        resource_type="sales_invoice",
        object_id=invoice.pk,
        branch=getattr(invoice, "branch", None),
        label=display_number(invoice),
        details={
            "total": str(invoice.total),
            "source": "pos",
            "override_reason": reason or None,
            "manual_price_discount": str(manual_price_discount),
            "discount_pct": str(effective_pct),
            "price_overrides": [
                {
                    "product": product_id,
                    "unit_price": str(values["unit_price"]),
                    "tax_rate": str(values["tax_rate"]),
                    "catalog_price": str(values["catalog_price"]),
                }
                for product_id, values in sorted(used_overrides.items())
            ],
        },
    )
    if overriding and created_by is not None:
        # نقطة البيع: تعديل السعر/الخصم يمرّ بصلاحية retail:approve، فالاعتماد
        # هنا قرار شخص معلوم لا مسار تلقائي — يُسجَّل باسمه صريحًا (ولو كان هو
        # منشئ الفاتورة) بدل أن يظهر المستند «اعتمده منشئه» بلا فاعل.
        invoice.approved_by = created_by
        invoice.approved_at = timezone.now()
        invoice.save(update_fields=["approved_by", "approved_at"])
        log_action(
            user=created_by,
            company=company,
            action="approve",
            resource_type="sales_invoice",
            object_id=invoice.pk,
            branch=getattr(invoice, "branch", None),
            label=display_number(invoice),
            # السبب المكتوب في سجل الاعتماد نفسه: من يسأل «مين اعتمد الخصم
            # وليه» يلاقي الجوابين في سجل واحد بدل ربط سجلين.
            details={
                "source": "pos_override",
                "self_approved": True,
                "total": str(invoice.total),
                "override_reason": reason or None,
            },
        )
    return post_sales_invoice(invoice, created_by=created_by, pos=True, warehouse=warehouse, location=location)


# ---------------------------------------------------------------------------
# مرتجعات المبيعات
# ---------------------------------------------------------------------------


def _prior_return_line_values(invoice_id, exclude_pk=None):
    """كميات وقيمة المرتجعات السابقة المرحّلة على بنود فاتورة واحدة.

    يعيد (qty_by_line, net_by_line, unlinked_net): الكمية المرتجعة سابقًا
    لكل بند فاتورة، وصافي قيمة البند كما رُدّ فعلًا (line_total المخزَّن)،
    وقيمة بنود المرتجعات غير المرتبطة ببند فاتورة. المرتجع المعكوس قيده
    غير فعّال فلا يدخل الحساب.
    """
    rows = SalesReturnLine.objects.filter(
        invoice_line__invoice_id=invoice_id,
        sales_return__status=SalesReturn.Status.POSTED,
    ).filter(effective_linked_journal_q("sales_return__journal_entry"))
    if exclude_pk:
        rows = rows.exclude(sales_return_id=exclude_pk)
    qty, net, unlinked = {}, {}, Decimal("0")
    for row in rows.values("invoice_line_id", "quantity", "unit_factor", "line_total"):
        if row["invoice_line_id"] is None:
            unlinked += row["line_total"] or Decimal("0")
            continue
        key = row["invoice_line_id"]
        # الكمية بالوحدة الأساسية: المقارنة مع كمية بند الفاتورة (أساسية)
        # لا تصح لو كان المرتجع السابق بوحدة إدخال مختلفة.
        qty[key] = qty.get(key, Decimal("0")) + (row["quantity"] or Decimal("0")) * (row["unit_factor"] or Decimal("1"))
        net[key] = net.get(key, Decimal("0")) + (row["line_total"] or Decimal("0"))
    return qty, net, unlinked


def _return_adjustment_reversals(sales_return: SalesReturn, lines):
    """نصيب هذا المرتجع من بنود الفاتورة المرنة بحسب سياسة كل بند.

    REVERSE_PROPORTIONALLY: يُعكس البند وضريبته بنسبة قيمة المنتجات
    المرتجعة تراكميًا من صافي منتجات الفاتورة (بعد الخصم التجاري وقبل
    البنود المرنة)، فالمرتجع الكامل يعكس الصافي كله والجزئي نصيبه،
    ومرتجعات جزئية متتالية لا تتجاوز البند أبدًا (الهدف التراكمي ناقص
    ما سبق). السابق والحالي يُقاسان على أساس واحد: صافي بند الفاتورة
    بعد حصته من خصم المستند، لا سعره قبل الخصم — وإلا خرجت النسبة
    التراكمية أكبر من الحقيقة في المرتجعات المتتابعة.
    KEEP: يبقى البند كما هو ولا يدخل المرتجع.
    يعيد (صافي المبلغ، صافي الضريبة، تفصيل JSON، سطور حسابات موقعة).
    """
    invoice_ids = {line.invoice_line.invoice_id for line in lines if line.invoice_line_id}
    if sales_return.sales_invoice_id:
        invoice_ids.add(sales_return.sales_invoice_id)
    if len(invoice_ids) != 1:
        if len(invoice_ids) > 1:
            raise ValueError("بنود المرتجع تخص أكثر من فاتورة — سجّل مرتجعًا مستقلًا لكل فاتورة.")
        return Decimal("0"), Decimal("0"), [], []
    invoice_id = invoice_ids.pop()
    adjustments = list(
        SalesInvoiceAdjustment.objects.filter(invoice_id=invoice_id).select_related("account").order_by("id")
    )
    if not adjustments:
        return Decimal("0"), Decimal("0"), [], []
    invoice = SalesInvoice.objects.get(pk=invoice_id)
    invoice_lines = list(invoice.lines.all())
    line_totals = [line.line_total or Decimal("0") for line in invoice_lines]
    gross_denominator = sum(line_totals, Decimal("0"))
    doc_discount = invoice.discount_total_fc or Decimal("0")
    # أساس النسبة: صافي الفاتورة بعد خصمها التجاري (خصم المستند).
    denominator = gross_denominator - doc_discount
    doc_shares = dict(
        zip([line.pk for line in invoice_lines], _allocate_discount(line_totals, gross_denominator, doc_discount))
    )
    prior_qty, _prior_net_by_line, unlinked_net = _prior_return_line_values(
        invoice_id, exclude_pk=sales_return.pk if sales_return.pk else None
    )
    # كميات هذا المرتجع على كل بند فاتورة، وقيمة بنوده غير المرتبطة
    # ببند فاتورة (مرتجع بلا سند بيع أو فاتورة نقل مجمّعة) كما هي.
    current_qty_by_line = {}
    unlinked_current = Decimal("0")
    for line in lines:
        if line.invoice_line_id:
            current_qty_by_line[line.invoice_line_id] = current_qty_by_line.get(line.invoice_line_id, Decimal("0")) + (
                line.quantity or Decimal("0")
            )
        else:
            unlinked_current += line.line_total or Decimal("0")
    if denominator > 0:
        # السابق والحالي بقيمة الكمية المرتجعة على صافي بند الفاتورة بعد
        # حصته من الخصم التجاري — نفس الأساس، فتصل النسبة إلى 1 عند
        # المرتجع الكامل ولا تتجاوزه في المتتابع.
        prior_value = unlinked_net
        current_value = unlinked_current
        for line in invoice_lines:
            qty = line.quantity or Decimal("0")
            if qty <= 0:
                continue
            net_line = (line.line_total or Decimal("0")) - doc_shares[line.pk]
            returned_before = min(prior_qty.get(line.pk, Decimal("0")), qty)
            returned_now = min(current_qty_by_line.get(line.pk, Decimal("0")), qty - returned_before)
            prior_value += (net_line * returned_before / qty).quantize(CENT, rounding=ROUND_HALF_UP)
            current_value += (net_line * returned_now / qty).quantize(CENT, rounding=ROUND_HALF_UP)
        before = min(max(prior_value / denominator, Decimal("0")), Decimal("1"))
        after = min(max((prior_value + current_value) / denominator, Decimal("0")), Decimal("1"))
    else:
        # منتجات بلا قيمة (مجانية) وبند مرن عليها: النسبة بالكمية.
        invoice_qty = sum((line.quantity or Decimal("0") for line in invoice_lines), Decimal("0"))
        if invoice_qty <= 0:
            return Decimal("0"), Decimal("0"), [], []
        prior_returned = sum(prior_qty.values(), Decimal("0"))
        current_qty = sum((line.quantity or Decimal("0") for line in lines), Decimal("0"))
        before = min(max(prior_returned / invoice_qty, Decimal("0")), Decimal("1"))
        after = min(max((prior_returned + current_qty) / invoice_qty, Decimal("0")), Decimal("1"))
    total_amount = Decimal("0")
    total_tax = Decimal("0")
    detail = []
    account_lines = {}
    for adj in adjustments:
        if adj.return_policy != SalesInvoiceAdjustmentItem.ReturnPolicy.REVERSE_PROPORTIONALLY:
            continue
        amount = (adj.signed_amount * after).quantize(CENT, rounding=ROUND_HALF_UP) - (
            adj.signed_amount * before
        ).quantize(CENT, rounding=ROUND_HALF_UP)
        tax = (adj.signed_tax * after).quantize(CENT, rounding=ROUND_HALF_UP) - (adj.signed_tax * before).quantize(
            CENT, rounding=ROUND_HALF_UP
        )
        if amount == 0 and tax == 0:
            continue
        total_amount += amount
        total_tax += tax
        detail.append(
            {
                "invoice": invoice_id,
                "adjustment": adj.pk,
                "item": adj.item_id,
                "name": adj.name,
                "kind": adj.kind,
                "return_policy": adj.return_policy,
                "account": adj.account_id,
                "account_code": adj.account.code,
                "amount": str(amount),
                "tax": str(tax),
                "proportion": str((after - before).quantize(Decimal("0.000001"))),
                "cumulative_proportion": str(after.quantize(Decimal("0.000001"))),
            }
        )
        if amount != 0:
            account_lines[adj.account_id] = account_lines.get(adj.account_id, (adj.account, Decimal("0")))
            account, signed = account_lines[adj.account_id]
            account_lines[adj.account_id] = (account, signed + amount)
    return total_amount, total_tax, detail, list(account_lines.values())


def return_is_foreign_currency(sales_return: SalesReturn) -> bool:
    """هل المرتجع على فاتورة بعملة أجنبية؟ (مرتجع بلا فاتورة أصل: لا)."""
    invoice = sales_return.sales_invoice if sales_return.sales_invoice_id else None
    if invoice is None or invoice.currency_id is None:
        return False
    return invoice.currency_id != sales_return.company.currency_id


def compute_return_totals(sales_return: SalesReturn) -> SalesReturn:
    """إجماليات المرتجع من بنوده + نصيبه من بنود الفاتورة المرنة.

    يُطبَّق هنا وراثة خصم مستند الفاتورة (A11) لا عند الترحيل وحده،
    فالمعاينة قبل الترحيل تُظهر نفس الصافي الذي سيُرحَّل.

    مرتجع فاتورة أجنبية: بنود المرتجع تحمل سعر بند الفاتورة بعملتها،
    فالإجماليات المحسوبة هنا بعملة الفاتورة تُحفظ في الحقول *_fc وتُحوَّل
    للأساسي بسعر صرف الفاتورة نفسه (لا بسعر يوم المرتجع)، وإلا رُحّل
    المرتجع بمبالغ لا علاقة لها بالبيع الأصلي. المرتجعات القديمة
    ومرتجعات العملة الأساسية تبقى على المسار الأول كما هي.
    """
    lines = list(sales_return.lines.select_related("invoice_line").all()) if sales_return.pk else []
    _inherit_invoice_document_discount(sales_return, lines)
    subtotal, discount_total, tax_total, total = compute_doc_totals(lines, sales_return.discount_total)
    adj_total, adj_tax, detail, account_lines = _return_adjustment_reversals(sales_return, lines)
    if not return_is_foreign_currency(sales_return):
        sales_return.adjustments_total = adj_total
        sales_return.adjustments_tax_total = adj_tax
        sales_return.adjustments_detail = detail
        sales_return._adjustment_account_lines = account_lines
        sales_return.subtotal = subtotal + adj_total
        sales_return.discount_total = discount_total
        sales_return.tax_total = tax_total + adj_tax
        sales_return.total = sales_return.subtotal - discount_total + sales_return.tax_total
        return sales_return
    from currency.services import split_invoice_totals

    invoice = sales_return.sales_invoice
    # سعر الصرف المرحّل من قيد الفاتورة (باتش المرتجع الأجنبي + المانعين).
    rate = _invoice_exchange_rate(invoice)
    sales_return.exchange_rate = rate
    sales_return.subtotal_fc = (subtotal + adj_total).quantize(CENT, rounding=ROUND_HALF_UP)
    sales_return.discount_total_fc = discount_total
    sales_return.adjustments_tax_total_fc = adj_tax.quantize(CENT, rounding=ROUND_HALF_UP)
    sales_return.tax_total_fc = (tax_total + adj_tax).quantize(CENT, rounding=ROUND_HALF_UP)
    sales_return.total_fc = sales_return.subtotal_fc - discount_total + sales_return.tax_total_fc

    def _to_base(amount):
        return (Decimal(amount or "0") * rate).quantize(CENT, rounding=ROUND_HALF_UP)

    split = split_invoice_totals(
        sales_return.company, invoice.currency, rate, subtotal, discount_total, tax_total, total
    )
    sales_return.adjustments_total = _to_base(adj_total)
    sales_return.adjustments_tax_total = _to_base(adj_tax)
    sales_return.adjustments_detail = detail
    sales_return._adjustment_account_lines = [(account, _to_base(amount)) for account, amount in account_lines]
    sales_return.subtotal = split["subtotal"] + sales_return.adjustments_total
    sales_return.discount_total = split["discount_total"]
    sales_return.tax_total = split["tax_total"] + sales_return.adjustments_tax_total
    sales_return.total = sales_return.subtotal - sales_return.discount_total + sales_return.tax_total
    return sales_return


def _validate_return_tracking(sales_return: SalesReturn, lines) -> dict:
    """تحقق ملكية التشغيلة/السيريال قبل أي إعادة مخزون (SAL-RET-03).

    - التشغيلة المحددة يدويًا: نفس الشركة والفرع والمنتج، وإن كان
      لبند الفاتورة الأصلي تشغيلة فهي بعينها — لا تُزاد تشغيلة غريبة.
    - السيريالات المُعادة: من سيريالات بند الفاتورة الأصلي بعينها
      (سيريال بيع في فاتورة A لا يُردّ على فاتورة B)، بعدد الكمية،
      وفرعها وحالتها يُفحصان في return_serials.
    يعيد {line.pk: {"batch_id": ...} أو {"serial_numbers": [...]}}.
    """
    from .tracking import _clean_serials

    plan = {}
    for line in lines:
        if line.product.is_service:
            continue
        invoice_line = line.invoice_line if line.invoice_line_id else None
        if invoice_line is not None:
            if invoice_line.product_id != line.product_id:
                raise ValueError(f"بند الفاتورة الأصلي لا يخص المنتج {line.product.name}.")
            if sales_return.sales_invoice_id and invoice_line.invoice_id != sales_return.sales_invoice_id:
                raise ValueError("بند الفاتورة الأصلي لا ينتمي لفاتورة هذا المرتجع.")
            if invoice_line.invoice.company_id != sales_return.company_id:
                raise ValueError("فاتورة البند الأصلي تابعة لشركة أخرى.")
        tracking = line.product.tracking_mode
        if tracking == Product.TrackingMode.BATCH:
            batch = line.batch
            if batch is None and invoice_line is not None:
                batch = invoice_line.batch
            if batch is None:
                # تشغيلة غير محددة ولا تُستنتج من البيع الأصلي: إعادة الكمية
                # إلى الرصيد العام وحده تترك رصيد التشغيلات أقل من المخزون
                # الفعلي (فرق دائم يمنع الصرف/البيع المحدد بالتشغيلة).
                raise ValueError(
                    f"المنتج {line.product.name} متتبع بالتشغيلة — حدّد التشغيلة المرتجعة في بند المرتجع"
                    + (
                        " أو اربط البند ببند الفاتورة الأصلية لتُستنتج تشغيلتها."
                        if invoice_line is None
                        else " — بند الفاتورة الأصلية بلا تشغيلة محفوظة، فلا تُخترع واحدة."
                    )
                )
            if batch is not None:
                if batch.company_id != sales_return.company_id:
                    raise ValueError(f"التشغيلة {batch.batch_number} تابعة لشركة أخرى.")
                if batch.branch_id != sales_return.branch_id:
                    raise ValueError(f"التشغيلة {batch.batch_number} ليست في فرع المرتجع.")
                if batch.product_id != line.product_id:
                    raise ValueError(f"التشغيلة {batch.batch_number} لا تخص المنتج {line.product.name}.")
                if invoice_line is not None and invoice_line.batch_id and batch.pk != invoice_line.batch_id:
                    raise ValueError(
                        f"التشغيلة {batch.batch_number} ليست تشغيلة بند الفاتورة الأصلي — "
                        "لا يمكن رد الكمية إلى تشغيلة أخرى."
                    )
                plan[line.pk] = {"batch_id": batch.pk}
        elif tracking == Product.TrackingMode.SERIAL:
            numbers = _clean_serials(list(line.serial_numbers or []))
            if invoice_line is not None:
                sold_numbers = [row.serial.serial_number for row in invoice_line.serials.select_related("serial").all()]
                if not numbers:
                    # الافتراضي: سيريالات البند ما تزال مباعة (لم تُردّ قبلًا).
                    still_sold = {
                        row.serial.serial_number
                        for row in invoice_line.serials.select_related("serial").all()
                        if row.serial.status == ProductSerial.Status.SOLD
                    }
                    numbers = [n for n in sold_numbers if n in still_sold][: int(line.base_quantity())]
                foreign = [n for n in numbers if n not in set(sold_numbers)]
                if foreign:
                    raise ValueError(
                        f"السيريال {foreign[0]} لم يُبع في بند الفاتورة الأصلي — لا يمكن ردّه على هذه الفاتورة."
                    )
            if Decimal(len(numbers)) != line.base_quantity():
                raise ValueError(
                    f"عدد السيريالات المُعادة للمنتج {line.product.name} "
                    f"({len(numbers)}) لا يساوي الكمية بالوحدة الأساسية ({line.base_quantity()})."
                )
            plan[line.pk] = {"serial_numbers": numbers}
    return plan


def _invoice_document_discount_shares(invoice):
    """حصص بنود الفاتورة من خصم المستند التجاري، بلا فقد قرش.

    يعيد {invoice_line_pk: الحصة}. التوزيع بأكبر البواقي كما في
    compute_doc_totals، فمجموع الحصص = خصم المستند بالضبط.
    """
    invoice_lines = list(invoice.lines.all())
    totals = [line.line_total or Decimal("0") for line in invoice_lines]
    subtotal = sum(totals, Decimal("0"))
    shares = _allocate_discount(totals, subtotal, invoice.discount_total_fc or Decimal("0"))
    return {line.pk: share for line, share in zip(invoice_lines, shares)}


def _inherit_invoice_document_discount(sales_return: SalesReturn, lines) -> None:
    """بند المرتجع يرث حصته من خصم مستند الفاتورة (A11).

    خصم المستند يوزَّع على بنود الفاتورة بنسبة كل بند عند الترحيل، فسعر
    البند الصافي أقل من سعره الظاهر. مرتجع بسعر البند الكامل يرد للعميل
    أكثر مما دفع فعلًا. هنا يُضبط خصم بند المرتجع بحيث يكون صافيه = صافي
    بند الفاتورة × (الكمية المرتجعة تراكميًا ÷ كمية البند)، والتراكمي
    يخصم ما رُدّ فعلًا في المرتجعات السابقة، فلا يزيد مجموع الخصم الموروث
    على حصة البند من خصم المستند ولو تعددت المرتجعات الجزئية.
    """
    invoice = sales_return.sales_invoice if sales_return.sales_invoice_id else None
    if invoice is None or invoice.status != SalesInvoice.Status.POSTED:
        return
    by_pk = {line.pk: line for line in invoice.lines.all()}
    # بند ورقة القرار ٥: خصم **بند** الفاتورة يُورَّث كخصم المستند بالحرف.
    # كان الشرط يخرج مبكرًا لو الفاتورة بلا خصم مستند، فمرتجع فاتورة
    # مخفّضة على مستوى البند يرد السعر الكامل (١٠٠ بدل ٩٠) — زيادة ردّ
    # وإيراد وذمة غير مسددة.
    line_discounts = {pk: (line.discount_amount or Decimal("0")) for pk, line in by_pk.items()}
    has_doc_discount = (invoice.discount_total_fc or Decimal("0")) > 0
    if not has_doc_discount and not any(amount > 0 for amount in line_discounts.values()):
        return
    shares = _invoice_document_discount_shares(invoice) if has_doc_discount else {}
    prior_qty, prior_net, _unlinked = _prior_return_line_values(
        invoice.pk, exclude_pk=sales_return.pk if sales_return.pk else None
    )
    for line in lines:
        if not line.invoice_line_id:
            continue
        invoice_line = by_pk.get(line.invoice_line_id)
        invoice_base_qty = invoice_line.base_quantity() if invoice_line is not None else Decimal("0")
        if invoice_line is None or invoice_base_qty <= 0:
            continue
        gross_line = invoice_line.line_total or Decimal("0")
        net_line = gross_line - shares.get(invoice_line.pk, Decimal("0"))
        cum_qty = min(
            prior_qty.get(invoice_line.pk, Decimal("0")) + line.base_quantity(),
            invoice_base_qty,
        )
        net_cum = (net_line * cum_qty / invoice_base_qty).quantize(CENT, rounding=ROUND_HALF_UP)
        # المتبقي من صافي البند بعد ما رُدّ فعلًا في المرتجعات السابقة:
        # مرتجع قديم سُجّل بسعر البند قبل الإصلاح لا يُعوَّض هنا بردّ زائد.
        target_net = net_cum - prior_net.get(invoice_line.pk, Decimal("0"))
        gross = ((line.quantity or Decimal("0")) * (line.unit_price or Decimal("0"))).quantize(
            CENT, rounding=ROUND_HALF_UP
        )
        inherited = (gross - target_net).quantize(CENT, rounding=ROUND_HALF_UP)
        # سقف هذا المرتجع: حصته هو من خصم بند الفاتورة بحسب كميته، فلا
        # يبتلع مرتجع واحد خصم مرتجع آخر (كان مرتجع زائد الكمية يظهر
        # بصافي صفر بدل خطأ الكمية).
        cap = (
            (shares.get(invoice_line.pk, Decimal("0")) + line_discounts.get(invoice_line.pk, Decimal("0")))
            * line.base_quantity()
            / invoice_base_qty
        ).quantize(CENT, rounding=ROUND_HALF_UP)
        inherited = min(max(inherited, Decimal("0")), gross, cap)
        # خصم بند أدخله المستخدم أكبر من الموروث يبقى كما هو (ردّ أقل)،
        # فلا يرفع الإصلاح قيمة الردّ فوق ما اختاره المستخدم.
        if inherited > (line.discount_amount or Decimal("0")):
            line.discount_amount = inherited
            # line_total يُحسب في save من الخصم، فيُحفظ بالصافي الجديد.
            line.save(update_fields=["discount_amount", "line_total"])


def _restore_layer_warehouse(restore_warehouse, breakdown):
    """مخزن تُستلم فيه الشرائح عند إعادة طبقات مرتجع.

    إن كانت كل شرائح الصرف من المخزن المختار نفسه، تعود لطبقاتها
    الأصلية (None = أضف لطبقتها) فلا تُفتح طبقة مكررة بنفس المخزن.
    وإن كان المخزن المختار غيره (إيداع المرتجع في مخزن آخر) تُمرَّر
    ليُستلم في المخزن المختار لا في مخزن البيع الأصلي.
    """
    if restore_warehouse is None:
        return None
    ids = {chunk.get("warehouse_id") for chunk in breakdown or []}
    if ids == {restore_warehouse.pk}:
        return None
    return restore_warehouse


def sales_return_ar_decrease(company, sales_return, refund_total) -> tuple[Decimal, Decimal]:
    """ما ينقص من ذمة 1100 بهذا المرتجع، ونصيب فروق إعادة التقييم منه.

    مرتجع فاتورة أجنبية آجلة: 1100 يتحرك بالقيمة الدفترية لا بالصافي
    الأصلي. القيمة الدفترية للمتبقي = المتبقي الأصلي + فروق إعادة
    التقييم المتراكمة − نصيب التسويات − نصيب المرتجعات السابقة، ومنها
    نصيب هذا المرتجع: نصيبه = (ما ينقص من القيمة الدفترية) − (صافي
    المرتجع بسعر الفاتورة). النصيب يُردّ من 4720/5720 معه، وإلا بقي
    ربح/خسارة غير محققة معلّقة في 1100 بعد خروج الذمة.

    دالة واحدة للترحيل ومعاينة الشاشة معًا، فلا يظهر في الشاشة رقم يخالف
    ما يُرحَّل فعلاً.
    """
    if not return_is_foreign_currency(sales_return):
        return refund_total, Decimal("0")
    from currency.services import sales_invoice_carrying

    invoice = sales_return.sales_invoice
    net_sales_fc = (sales_return.subtotal_fc or Decimal("0")) - (sales_return.discount_total_fc or Decimal("0"))
    wht_fc = Decimal("0")
    if (invoice.wht_rate or Decimal("0")) > 0:
        wht_fc = (net_sales_fc * invoice.wht_rate / Decimal("100")).quantize(CENT, rounding=ROUND_HALF_UP)
    return_net_fc = ((sales_return.total_fc or Decimal("0")) - wht_fc).quantize(CENT, rounding=ROUND_HALF_UP)
    remaining_fc, carrying_before = sales_invoice_carrying(company, invoice, sales_return.return_date)
    ar_decrease = refund_total
    fx_reval_share = Decimal("0")
    if remaining_fc > 0 and return_net_fc > 0:
        if return_net_fc >= remaining_fc:
            carrying_after = Decimal("0")
        else:
            carrying_after = (carrying_before * (remaining_fc - return_net_fc) / remaining_fc).quantize(
                CENT, rounding=ROUND_HALF_UP
            )
        ar_decrease = (carrying_before - carrying_after).quantize(CENT, rounding=ROUND_HALF_UP)
        fx_reval_share = (ar_decrease - refund_total).quantize(CENT, rounding=ROUND_HALF_UP)
    return ar_decrease, fx_reval_share


def _sales_return_outstanding_for_excess(company, sales_return) -> Decimal:
    """المستحق فعلًا على فاتورة المرتجع قبل هذا المرتجع (بالقيمة الدفترية للأجنبية)."""
    if return_is_foreign_currency(sales_return):
        from currency.services import sales_invoice_carrying

        _remaining_fc, outstanding = sales_invoice_carrying(
            company,
            sales_return.sales_invoice,
            max(sales_return.return_date, clock_today()),
        )
        return outstanding
    return invoice_remaining_for_allocation(company, sales_return.sales_invoice)


def sales_return_excess_to_advance_preview(sales_return) -> Decimal | None:
    """الزائد فوق المستحق الذي سيُقيَّد دفعة مقدمة (2140) إن اختاره المحاسب.

    للعرض في شاشة الترحيل قبل التنفيذ — بنفس حساب post_sales_return (نفس
    دالة نصيب الذمة ونفس دالة المستحق). None = لا زائد: المرتجع لا يتجاوز
    المستحق، أو بلا فاتورة أصل، أو برد نقدي من خزينة (الرد النقدي مسار آخر).
    """
    if sales_return.status != SalesReturn.Status.DRAFT:
        return None
    if sales_return.sales_invoice_id is None or sales_return.treasury_account_id is not None:
        return None
    company = sales_return.company
    try:
        outstanding = _sales_return_outstanding_for_excess(company, sales_return)
        ar_decrease, _fx_share = sales_return_ar_decrease(company, sales_return, sales_return_net_amount(sales_return))
    except ValueError:
        # فاتورة غير مرحّلة أو بلا مستند: الترحيل نفسه سيرفضها، فلا معاينة.
        return None
    excess = (ar_decrease - min(ar_decrease, max(outstanding, Decimal("0")))).quantize(CENT, rounding=ROUND_HALF_UP)
    return excess if excess > 0 else None


@transaction.atomic
def post_sales_return(
    sales_return: SalesReturn,
    *,
    created_by=None,
    warehouse=None,
    branch=None,
    excess_to_customer_advance=False,
) -> SalesReturn:
    """ترحيل مرتجع: إعادة المخزون بتكلفة البيع الأصلية + قيد عكس البيع.

    الكمية تعود إلى نفس المخزن الذي صُرفت منه عند البيع (من حركة البيع
    الأصلية)؛ warehouse الصريح يتقدم عليها، والمفقود يُحلّ إلى الافتراضي.

    branch: الفرع النشط للطلب (None = كل الفروع) — مرتجع فرع آخر مرفوض.
    excess_to_customer_advance: إشعار دائن بلا رد نقدي (تسوية إنهاء عقد
    خدمة مثلًا) على فاتورة مسدّدة كليًا أو جزئيًا — ما زاد عن الذمة
    المستحقة فعلًا لا يقلب 1100 سالبًا، بل يُقيَّد التزام مقدمة عميل
    (2140 دائن) يُخصم من فواتير لاحقة أو يُردّ بمستند رد مقدمة.
    """
    assert_document_branch(sales_return, branch, label="المرتجع")
    locked = SalesReturn.objects.select_for_update().get(pk=sales_return.pk)
    sales_return.__dict__.update(locked.__dict__)
    sales_return._state.fields_cache.clear()
    if sales_return.status != SalesReturn.Status.DRAFT:
        raise ValueError("لا يمكن ترحيل مرتجع ليس مسودة.")
    # مرتجع بلا فاتورة أصل: لا مستند يثبت البيع ولا سعرًا ولا كمية مباعة،
    # فهو باب إخراج مخزون ورد نقدي بلا سند بيع. يتطلب صلاحية اعتماد مدير
    # (retail:approve) — صلاحية إنشاء/ترحيل المرتجع لا تكفي، وإلا صار أي
    # كاتب مبيعات قادرًا على إنشاء مرتجع كامل بلا بيع أصلي.
    if sales_return.sales_invoice_id is None:
        from permissions.services import user_has_permission

        if created_by is None or not user_has_permission(created_by, sales_return.company, "retail", "approve"):
            raise ValueError(
                "مرتجع بيع بلا فاتورة أصل يتطلب اعتماد مدير — صلاحية الترحيل وحدها لا تكفي. "
                "اربط المرتجع بفاتورته الأصلية، أو رحّله من حساب مدير يملك صلاحية اعتماد المبيعات."
            )
    lines = list(sales_return.lines.select_related("product", "invoice_line__invoice").all())
    if not lines:
        raise ValueError("المرتجع بلا بنود.")
    from currency.services import original_invoice_for_foreign_return

    invoice = original_invoice_for_foreign_return(
        sales_return.company,
        sales_return.sales_invoice if sales_return.sales_invoice_id else None,
        (line.invoice_line.invoice for line in lines if line.invoice_line_id),
    )
    if invoice is not None:
        if invoice.company_id != sales_return.company_id:
            raise ValueError("فاتورة البيع الأصلية لا تنتمي إلى شركة المرتجع.")
        sales_return.sales_invoice = invoice
    # مرتجع فاتورة أجنبية: المدعوم هو الآجل (ذمة 1100). النقدية/البنك
    # بعملة أجنبية مسار آخر: الرد يخرج من خزينة بعملتها، وفرق العملة عليه
    # محقق (4710/5710) لا غير محقق (4720)، ويحتاج قراره واختباره وحده.
    if return_is_foreign_currency(sales_return):
        invoice = sales_return.sales_invoice
        if invoice.payment_method != SalesInvoice.PaymentMethod.CREDIT or sales_return.treasury_account_id is not None:
            raise ValueError("المرتجعات الأجنبية النقدية لسه مش مدعومة — المدعوم مرتجع فاتورة آجلة بعملة أجنبية.")
    # الفاتورة الأصلية يجب أن تكون مرحّلة: مرتجع على مسودة لم تُرحَّل بعد
    # كان يُرحَّل ويصرف نقدًا مقابل بيع لم يدخل الدفاتر ولا خرج من المخزون.
    if sales_return.sales_invoice_id is not None and sales_return.sales_invoice.status != SalesInvoice.Status.POSTED:
        raise ValueError("الفاتورة الأصلية غير مرحّلة — لا يُرحَّل مرتجع عليها؛ رحّل الفاتورة أولًا أو احذف المسودة.")
    # فرع المرتجع هو فرع الفاتورة الأصلية حتمًا: لا إجراء تحويل بين
    # الفروع موثقًا هنا، وردّ المخزون/القيد على فرع آخر يفصل تقارير
    # المبيعات والمرتجعات والمخزون بين الفروع. يُفحص قبل أي حركة.
    if sales_return.sales_invoice_id is not None and sales_return.sales_invoice.branch_id != sales_return.branch_id:
        raise ValueError("فرع المرتجع لا يطابق فرع الفاتورة الأصلية — يُردّ المرتجع على فرع البيع نفسه.")
    # عميل المرتجع هو عميل الفاتورة الأصلية: مرتجع باسم عميل آخر يخصم
    # ذمة من لم يبع له أحد. يُفحص عند الترحيل لأن المسار الخدمي متاح
    # لمن أُنشئ مرتجعه خارج المسلسل.
    if sales_return.sales_invoice_id is not None and sales_return.sales_invoice.customer_id != sales_return.customer_id:
        raise ValueError("عميل المرتجع لا يطابق عميل الفاتورة الأصلية — يُردّ المرتجع على عميل البيع نفسه.")
    # مرتجع مربوط بفاتورة وبنوده بلا ربط بند (مسار الـAPI بمنتج فقط):
    # إن كان للمنتج بند واحد في الفاتورة فهو بند البيع الأصلي بعينه —
    # يُربط هنا حتى ترث التكلفة والطبقات والضريبة وسقف السعر منه، بدل
    # أن يصل الترحيل لتكلفة صفر فيُرفض مرتجع سليم. تعدد بنود المنتج
    # يبقى بلا ربط (لا تخمين أيّها بِيع) وتُحسم تكلفته أدناه بمتوسط
    # تكلفة بنوده الأصلية المرجّح.
    if sales_return.sales_invoice_id is not None:
        invoice_lines_by_product = {}
        for invoice_line in sales_return.sales_invoice.lines.all():
            invoice_lines_by_product.setdefault(invoice_line.product_id, []).append(invoice_line)
        for line in lines:
            if line.invoice_line_id:
                continue
            candidates = invoice_lines_by_product.get(line.product_id, [])
            if len(candidates) == 1 and not line.product.is_service:
                line.invoice_line = candidates[0]
                line.save(update_fields=["invoice_line"])
    # كمية المباع لكل (فاتورة، منتج) في نطاق هذا المرتجع: فاتورة الرأس
    # (إن وُجدت) وكل فاتورة يربط بندًا من بنود المرتجع أحد بنودها.
    return_invoice_ids = sorted(
        {line.invoice_line.invoice_id for line in lines if line.invoice_line_id}
        | ({sales_return.sales_invoice_id} if sales_return.sales_invoice_id else set())
    )
    invoiced_products = {}
    if return_invoice_ids:
        for invoice_line in SalesInvoiceLine.objects.filter(invoice_id__in=return_invoice_ids):
            key = (invoice_line.invoice_id, invoice_line.product_id)
            # السقف بالوحدة الأساسية: بنود الفاتورة والمرتجعات قد تكون
            # بوحدات مختلفة (كرتونة/قطعة)، فالمقارنة لا تصلح إلا بالأساس.
            invoiced_products[key] = invoiced_products.get(key, Decimal("0")) + invoice_line.base_quantity()
    # المرتجعات المرحّلة السابقة على هذه الفواتير — مرتبطة بندًا كانت أو
    # غير مرتبطة. بلا طرحها كان مرتجعان بلا ربط بند (بسعر صفر) يمرّان
    # كلٌّ على حدة فوق المباع: السقف كان يقارن بمباع الفاتورة وحده.
    prior_returned = {}
    for row in (
        _posted_return_lines_for_invoices(return_invoice_ids)
        .exclude(sales_return=sales_return)
        .values("product_id", "quantity", "unit_factor", "sales_return__sales_invoice_id", "invoice_line__invoice_id")
    ):
        key = (row["invoice_line__invoice_id"] or row["sales_return__sales_invoice_id"], row["product_id"])
        if key[0] is None:
            continue
        prior_qty = Decimal(str(row["quantity"])) * Decimal(str(row["unit_factor"] or 1))
        prior_returned[key] = prior_returned.get(key, Decimal("0")) + prior_qty
    requested_by_product = {}
    for line in lines:
        if line.invoice_line_id and line.invoice_line.invoice.branch_id != sales_return.branch_id:
            raise ValueError("فرع المرتجع لا يطابق فرع الفاتورة الأصلية — يُردّ المرتجع على فرع البيع نفسه.")
        # ضريبة بند المرتجع = ضريبة بند الفاتورة المرتبط (A11): نسبة
        # مختلفة ترد ضريبة لم تُحصَّل أو تترك جزءًا منها على العميل.
        if line.invoice_line_id and Decimal(str(line.tax_rate)) != Decimal(str(line.invoice_line.tax_rate)):
            # بند بضريبة صفر (الافتراضي عند إنشاء البند برمجيًا) يورّث
            # ضريبة الفاتورة بدل الرفض؛ نسبة صريحة مختلفة تُرفض.
            if Decimal(str(line.tax_rate)) == 0 and Decimal(str(line.invoice_line.tax_rate)) > 0:
                line.tax_rate = line.invoice_line.tax_rate
                line.save(update_fields=["tax_rate"])
            else:
                raise ValueError(
                    f"نسبة ضريبة بند المرتجع ({line.tax_rate}%) لا تساوي نسبة ضريبة بند الفاتورة "
                    f"({line.invoice_line.tax_rate}%) للمنتج {line.product.name} — المرتجع يعكس ضريبة البيع."
                )
        if line.invoice_line_id and line.invoice_line.invoice.currency_id is not None:
            fx_invoice = line.invoice_line.invoice
            if (
                fx_invoice.currency_id != sales_return.company.currency_id
                and fx_invoice.payment_method != SalesInvoice.PaymentMethod.CREDIT
            ):
                raise ValueError("المرتجعات الأجنبية النقدية لسه مش مدعومة — المدعوم مرتجع فاتورة آجلة بعملة أجنبية.")
        if line.invoice_line_id and line.invoice_line.invoice.status != SalesInvoice.Status.POSTED:
            raise ValueError("بند الفاتورة الأصلية غير مرحّل — لا يُرحَّل مرتجع عليه.")
        # سقف كمية المنتج على الفاتورة: بنود هذا المرتجع (مرتبطة أو لا)
        # + المرتجعات المرحّلة السابقة ≤ المباع. البند غير المرتبط ببند
        # فاتورة يُحسب على منتجه، والبند المرتبط يُحسب أيضًا حتى لا يتجاوز
        # مجموعهما المباع. سطران لنفس المنتج يُجمعان (A8).
        # بنود الخدمات (نقل بضائع وغيره) مرتجعها بالمال لا بالكمية: سطر
        # النقل في الفاتورة كميته 1 مهما كان عدد البوالص، والمرتجع الجزئي
        # يُسجَّل كميةً 1 بمبلغ في unit_price. سقفها سقف إجمالي الفاتورة
        # أدناه، فلا يُقاس عليها سقف الكمية.
        cap_invoice_id = line.invoice_line.invoice_id if line.invoice_line_id else sales_return.sales_invoice_id
        if cap_invoice_id is not None and not line.product.is_service:
            sold = invoiced_products.get((cap_invoice_id, line.product_id))
            if sold is None:
                raise ValueError(f"المنتج {line.product.name} ليس في الفاتورة الأصلية — لا يمكن ردّه عليها.")
            key = (cap_invoice_id, line.product_id)
            requested_by_product[key] = requested_by_product.get(key, Decimal("0")) + line.base_quantity()
            total_returned = prior_returned.get(key, Decimal("0")) + requested_by_product[key]
            if total_returned > sold:
                raise ValueError(
                    f"كمية المرتجع من {line.product.name} ({total_returned}) تتجاوز الكمية المباعة ({sold})."
                )
    # قفل الفاتورة الأصلية يسلسل المرتجعات الجزئية عليها، فلا يعكس
    # مرتجعان متزامنان نصيب البنود المرنة نفسه مرتين.
    invoice_ids = sorted(
        {line.invoice_line.invoice_id for line in lines if line.invoice_line_id}
        | ({sales_return.sales_invoice_id} if sales_return.sales_invoice_id else set())
    )
    locked_invoices = {}
    if invoice_ids:
        locked_invoices = {row.pk: row for row in SalesInvoice.objects.select_for_update().filter(pk__in=invoice_ids)}
    assert_not_before_last_numbered(
        sales_return.company,
        SalesReturn,
        "return_date",
        sales_return.return_date,
        label="مرتجع المبيعات",
        exclude_pk=sales_return.pk,
    )
    assign_number(sales_return, "sales_return_counter", "SR")
    compute_return_totals(sales_return)

    # لا يمكن رد كمية أكبر مما بِيع في بند الفاتورة الأصلي.
    # BUG-037: قفل بنود الفاتورة الأصلية أولًا — مرتجعان متزامنان
    # يتسلسلان، والثاني يقرأ المرتجع قبل الأول بعد ترحيله فيُرفض
    # ما يتجاوز المباع؛ بلا قفل كان كلاهما يقرأ «مرتجع سابق = صفر»
    # فيمرّان معًا ويُرد أكثر مما بِيع.
    from django.db.models import Sum as _Sum

    invoice_line_ids = sorted({line.invoice_line_id for line in lines if line.invoice_line_id})
    locked_invoice_lines = {}
    if invoice_line_ids:
        locked_invoice_lines = {
            row.pk: row for row in SalesInvoiceLine.objects.select_for_update().filter(pk__in=invoice_line_ids)
        }
    # حارس مستوى المستند: مرة واحدة قبل الأسطر (كل سطر يعيد شرائحه).
    assert_stock_not_restored(
        company=sales_return.company,
        source_type="sales_return",
        source_id=sales_return.number,
        kind=StockMovement.Kind.SALES_RETURN,
    )
    # بنود المرتجع الحالي على بند الفاتورة نفسه تُجمَع: سطران بـ2 على بند
    # مباعه 2 كانا يمرّان كلٌّ على حدة فيُرد 4 من 2 (A8).
    requested_by_invoice_line = {}
    requested_value_by_invoice_line = {}
    requested_qty_by_invoice_line = {}
    for line in lines:
        if line.invoice_line_id:
            invoice_line = locked_invoice_lines.get(line.invoice_line_id) or line.invoice_line
            # سقف سعر الوحدة: بند بِيع بـ100 يُردّ بـ1000 يخرج نقدًا بلا مقابل.
            # السقف كان في السيريالايزر وحده، فكان يُمسك طلب الـAPI فقط:
            # استدعاء الخدمة مباشرة (استيراد/مسار داخلي/أكشن آخر) كان يمرّر
            # سعرًا أعلى من البند ويردّ أكثر مما بيع. المرجع هنا.
            # بند الخدمة مستثنى: مرتجعه بالمال لا بالوحدات (M-094 أدناه)،
            # فسعره الاسمي قد يتجاوز سعر وحدة الفاتورة ما دامت القيمة
            # المردودة كلها ≤ قيمة البند — وسقف القيمة أدناه هو الحارس
            # الذي يمنع ردّ أكثر مما بيع، فلا يخرج نقد بلا مقابل.
            if not (line.product.is_service and invoice_line.product.is_service) and Decimal(
                str(line.unit_price or 0)
            ) > Decimal(str(invoice_line.unit_price)):
                raise ValueError(
                    f"سعر الوحدة في مرتجع «{line.product.name}» ({line.unit_price}) يتجاوز سعر بند "
                    f"الفاتورة الأصلية ({invoice_line.unit_price}) — لا يُردّ أكثر مما بيع."
                )
            if line.product.is_service:
                # بند الخدمة يُجمَّع في الفاتورة بكمية ١ ومبلغ كلي (أجرة وخامات
                # على نسبة ضريبة واحدة)، فسقف الكمية كان يستهلكه أول مرتجع
                # جزئي ويُرفض الثاني رغم أن قيمته أقل من المتبقي (مرتجعان
                # بقيمة ٣٠٠ و٢٠٠ على بند ٥٠٠ مستحيلان). الخدمة تُردّ بالمال
                # لا بالوحدات — نفس القاعدة المكتوبة في سقف المنتج أعلاه —
                # فالسقف هنا قيمة: (كمية × سعر) للمرتجعات المرحّلة + هذا
                # المرتجع ≤ قيمة البند الأصلية (M-094).
                prior_value = SalesReturnLine.objects.filter(
                    invoice_line=line.invoice_line,
                    sales_return__status=SalesReturn.Status.POSTED,
                ).aggregate(
                    total=_Sum(ExpressionWrapper(F("quantity") * F("unit_price"), output_field=DecimalField()))
                )["total"] or Decimal("0")
                this_value = Decimal(str(line.quantity)) * Decimal(str(line.unit_price or 0))
                requested_value_by_invoice_line[line.invoice_line_id] = (
                    requested_value_by_invoice_line.get(line.invoice_line_id, Decimal("0")) + this_value
                )
                line_cap = Decimal(str(invoice_line.quantity)) * Decimal(str(invoice_line.unit_price))
                total_value = prior_value + requested_value_by_invoice_line[line.invoice_line_id]
                if total_value > line_cap:
                    # الرسالة تقود بالكمية حين تكون الكمية أيضًا متجاوزة: المستخدم
                    # يرجّع كمية فيقرأ «قيمة» ولا يفهم سبب الرفض (مراجعة ١٦/١٢).
                    # السقف نفسه يبقى سقف قيمة (M-094: خدمة قيمتها ٥٠٠ تُردّ
                    # ٣٠٠ ثم ٢٠٠، وسقف الكمية كان يمنعها)، فلا يتغيّر ما يُرفض —
                    # يتغيّر ما يُقرأ فقط.
                    prior_qty = SalesReturnLine.objects.filter(
                        invoice_line=line.invoice_line,
                        sales_return__status=SalesReturn.Status.POSTED,
                    ).aggregate(
                        total=_Sum(ExpressionWrapper(F("quantity") * F("unit_factor"), output_field=DecimalField()))
                    )["total"] or Decimal("0")
                    requested_qty_by_invoice_line[line.invoice_line_id] = (
                        requested_qty_by_invoice_line.get(line.invoice_line_id, Decimal("0")) + line.base_quantity()
                    )
                    total_qty = prior_qty + requested_qty_by_invoice_line[line.invoice_line_id]
                    if total_qty > invoice_line.base_quantity():
                        raise ValueError(
                            f"كمية المرتجع من {line.product.name} ({total_qty}) "
                            f"تتجاوز الكمية المباعة ({invoice_line.base_quantity()})، "
                            f"وقيمة المرتجع ({total_value}) تتجاوز قيمة البند المباع ({line_cap})."
                        )
                    raise ValueError(
                        f"قيمة المرتجع من {line.product.name} ({total_value}) تتجاوز قيمة البند المباع ({line_cap})."
                    )
                continue
            returned_so_far = SalesReturnLine.objects.filter(
                invoice_line=line.invoice_line,
                sales_return__status=SalesReturn.Status.POSTED,
            ).aggregate(total=_Sum(ExpressionWrapper(F("quantity") * F("unit_factor"), output_field=DecimalField())))[
                "total"
            ] or Decimal("0")
            requested_by_invoice_line[line.invoice_line_id] = (
                requested_by_invoice_line.get(line.invoice_line_id, Decimal("0")) + line.base_quantity()
            )
            if returned_so_far + requested_by_invoice_line[line.invoice_line_id] > invoice_line.base_quantity():
                raise ValueError(
                    f"كمية المرتجع من {line.product.name} "
                    f"({returned_so_far + requested_by_invoice_line[line.invoice_line_id]}) "
                    f"تتجاوز الكمية المباعة ({invoice_line.base_quantity()})."
                )

    # سقف إجمالي المرتجع: فحص الكمية أدناه لا يرى بنودًا غير مرتبطة
    # ببند فاتورة (كمرتجع فاتورة نقل مجمّعة)، فبدون هذا السقف يمكن
    # ترحيل مرتجعين كاملين على الفاتورة نفسها وخصم ذممها مرتين.
    # يُقارن إجمالي هذا المرتجع + المرتجعات المرحّلة الفعّالة السابقة
    # على الفاتورة بإجمالي الفاتورة، قبل أي مخزون أو قيد أو خزينة.
    if len(invoice_ids) == 1:
        invoice = locked_invoices[invoice_ids[0]]
        prior_return_ids = (
            SalesReturn.objects.filter(status=SalesReturn.Status.POSTED)
            .filter(effective_linked_journal_q("journal_entry"))
            .filter(
                models_Q(sales_invoice_id=invoice.pk)
                | models_Q(sales_invoice__isnull=True, lines__invoice_line__invoice_id=invoice.pk)
            )
            .exclude(pk=sales_return.pk)
            .values("pk")
            .distinct()
        )
        prior_returns_total = SalesReturn.objects.filter(pk__in=prior_return_ids).aggregate(total=models_Sum("total"))[
            "total"
        ] or Decimal("0")
        if prior_returns_total + sales_return.total > invoice.total:
            raise ValueError(
                f"إجمالي المرتجعات على الفاتورة ({prior_returns_total + sales_return.total}) "
                f"يتجاوز إجمالي الفاتورة ({invoice.total})."
            )

    # ملكية التشغيلة/السيريال تُحسم قبل إعادة أي مخزون.
    tracking_plan = _validate_return_tracking(sales_return, lines)

    cogs_total = Decimal("0")
    for line in lines:
        if line.product.is_service:
            line.unit_cost = Decimal("0")
            line.cogs_amount = Decimal("0")
            line.save(update_fields=["unit_cost", "cogs_amount"])
            continue
        if line.invoice_line_id:
            line.unit_cost = line.invoice_line.unit_cost or line.unit_cost
        if not line.unit_cost and line.invoice_line_id:
            # تكلفة أصلية مفقودة على سطر بيع قديم: تُقرأ من حركة الصرف
            # المسجّلة للمستند أو من طبقة FIFO قائمة، ولا تُخمَّن بالتكلفة
            # الحالية — عكس COGS بغير التكلفة الأصلية يخالف الدفتر.
            line.unit_cost = historical_sale_unit_cost(
                company=sales_return.company,
                branch=sales_return.branch,
                product=line.product,
                source_type="sales_invoice",
                source_id=line.invoice_line.invoice.number,
                warehouse=warehouse,
            )
        if not line.unit_cost and sales_return.sales_invoice_id:
            # مربوط بفاتورة لكن منتجه على أكثر من بند فيها (فلا ربط بند
            # بعينه أعلاه): التكلفة الأصلية المرجّحة بكمية بنود المنتج في
            # الفاتورة نفسها — من cogs البنود لا من التكلفة الحالية.
            matching = [
                invoice_line
                for invoice_line in sales_return.sales_invoice.lines.all()
                if invoice_line.product_id == line.product_id
            ]
            total_base_qty = sum((invoice_line.base_quantity() for invoice_line in matching), Decimal("0"))
            total_cogs = sum(
                (
                    (invoice_line.cogs_amount or Decimal("0"))
                    if invoice_line.cogs_amount
                    else (invoice_line.unit_cost or Decimal("0")) * invoice_line.base_quantity()
                    for invoice_line in matching
                ),
                Decimal("0"),
            )
            if total_base_qty > 0 and total_cogs > 0:
                line.unit_cost = total_cogs / total_base_qty
        if not line.unit_cost:
            # مرتجع مستقل (بلا سطر فاتورة) بلا تكلفة على السطر: لا تُخمَّن
            # بالتكلفة الحالية — تُطلب تكلفة الوحدة صراحةً، وإلا عكس
            # المرتجع تكلفة لا علاقة لها بالبيع الأصلي.
            raise ValueError(
                f"حدّد تكلفة الوحدة لسطر المرتجع «{line.product.name}» — "
                "لا توجد تكلفة أصلية على سطر فاتورة ولا تكلفة مدخلة، "
                "والتكلفة الحالية لا تُستخدم بديلًا في أي مسار مرتجع."
            )
        # كمية المخزون المُعادة بالوحدة الأساسية (المرتجع قد يكون بكرتونة
        # والبيع بقطعة)؛ والمال يبقى على كمية الإدخال وسعرها.
        ret_base_qty = line.base_quantity()
        restore_warehouse = warehouse
        if restore_warehouse is None and line.invoice_line_id:
            restore_warehouse = _movement_warehouse(
                sales_return.company,
                line.product,
                "sales_invoice",
                line.invoice_line.invoice.number,
                kind=StockMovement.Kind.SALE,
            )
        # مرتجع جزئي: تخصيص دقيق من شرائح طبقات البيع الأصلية
        # (بعد طرح مرتجعات مرحّلة سابقة) وإعادتها بعينها.
        exact_cogs = None
        if line.invoice_line_id and line.invoice_line.layer_breakdown:
            prior = []
            for rl in SalesReturnLine.objects.filter(
                invoice_line=line.invoice_line, sales_return__status=SalesReturn.Status.POSTED
            ).exclude(pk=line.pk):
                prior.extend(rl.layer_breakdown or [])
            available = subtract_breakdowns(line.invoice_line.layer_breakdown, prior)
            available_qty = sum((Decimal(str(c["quantity"])) for c in available), Decimal("0"))
            if available_qty >= ret_base_qty:
                taken, _remaining = allocate_breakdown(available, ret_base_qty)
                line.layer_breakdown = taken
                exact_cogs = sum(
                    (Decimal(str(c["quantity"])) * Decimal(str(c["unit_cost"])) for c in taken), Decimal("0")
                ).quantize(CENT, rounding=ROUND_HALF_UP)
                restore_stock_layers(
                    company=sales_return.company,
                    branch=sales_return.branch,
                    product=line.product,
                    breakdown=taken,
                    kind=StockMovement.Kind.SALES_RETURN,
                    source_type="sales_return",
                    source_id=sales_return.number,
                    created_by=created_by,
                    movement_date=sales_return.return_date,
                    # المخزن المختار للمرتجع: إيداع في مخزن آخر يستلم فيه،
                    # والمرتجع لنفس المخزن يعود لطبقاته الأصلية.
                    warehouse=_restore_layer_warehouse(restore_warehouse, taken),
                )
        if exact_cogs is None:
            # تكلفة المرتجع من التكلفة الأصلية الدقيقة لبند الفاتورة
            # (cogs_amount) بنسبة الكمية المرتجعة — لا من متوسط الوحدة
            # المقرّب لأربع منازل: 1000 وحدة بتكلفة 100.03 تُخزَّن
            # وحدتها 0.1000 فيضيع 3 قروش عند الرد.
            fallback_unit = line.unit_cost
            if line.invoice_line_id and line.invoice_line.base_quantity():
                invoice_cogs = line.invoice_line.cogs_amount or Decimal("0")
                if invoice_cogs > 0:
                    # نصيب الوحدة الأساسية من التكلفة الأصلية الدقيقة مباشرة.
                    fallback_unit = invoice_cogs / line.invoice_line.base_quantity()
                    line.unit_cost = fallback_unit
            restore_stock(
                company=sales_return.company,
                branch=sales_return.branch,
                product=line.product,
                quantity=ret_base_qty,
                unit_cost=fallback_unit,
                kind=StockMovement.Kind.SALES_RETURN,
                source_type="sales_return",
                source_id=sales_return.number,
                created_by=created_by,
                warehouse=restore_warehouse,
                movement_date=sales_return.return_date,
            )
        # إعادة التشغيلة/السيريال — التشغيلة الافتراضية من بند الفاتورة
        # الأصلي، والسيريال إلزامي لمنتج متتبع بالسيريال.
        from .tracking import return_serials

        tracking = line.product.tracking_mode
        if tracking == Product.TrackingMode.BATCH:
            batch_id = tracking_plan.get(line.pk, {}).get("batch_id")
            if batch_id is not None:
                locked = ProductBatch.objects.select_for_update().get(pk=batch_id)
                locked.quantity += ret_base_qty
                locked.save(update_fields=["quantity"])
                # التشغيلة المستنتجة تُحفظ على سطر المرتجع نفسه: بلا حفظها
                # يبقى السطر بلا تشغيلة، فتضيع تشغيلته من التقارير وتتبع
                # التشغيلة ولو كان رصيد التشغيلة نفسه صحيحًا.
                line.batch_id = batch_id
        elif tracking == Product.TrackingMode.SERIAL:
            numbers = tracking_plan.get(line.pk, {}).get("serial_numbers", [])
            return_serials(
                company=sales_return.company, branch=sales_return.branch, product=line.product, serial_numbers=numbers
            )
        if exact_cogs is not None:
            line.cogs_amount = exact_cogs
            line.unit_cost = (
                (exact_cogs / ret_base_qty).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
                if ret_base_qty
                else Decimal("0")
            )
        else:
            line.cogs_amount = (ret_base_qty * line.unit_cost).quantize(CENT, rounding=ROUND_HALF_UP)
        line.save(update_fields=["unit_cost", "cogs_amount", "layer_breakdown", "batch"])
        cogs_total += line.cogs_amount

    company = sales_return.company
    # subtotal يشمل صافي البنود المرنة المعكوسة؛ إيراد 4000 يعكس
    # صافي المنتجات وحده، وكل بند مرن يعكس على حسابه المقابل.
    net_sales = sales_return.subtotal - sales_return.discount_total
    product_net = net_sales - (sales_return.adjustments_total or Decimal("0"))
    # BUG-018: مرتجع فاتورة عليها خصم منبع — جزء الخصم يُعكس دائنًا
    # على 1140، والمردود للعميل/الخزينة هو الصافي بعد الخصم فقط.
    # أساس الخصم يشمل البنود المرنة كما في الفاتورة الأصلية.
    wht_return = Decimal("0")
    if sales_return.sales_invoice_id and (sales_return.sales_invoice.wht_rate or Decimal("0")) > 0:
        wht_return = (net_sales * sales_return.sales_invoice.wht_rate / Decimal("100")).quantize(
            CENT, rounding=ROUND_HALF_UP
        )
    # المبلغ المردود من مصدر واحد يستخدمه الترحيل والعكس معًا: العكس
    # يعيد بالضبط ما خرج، ولا يعيد حساب ضريبة بسعر صرف آخر.
    refund_total = sales_return_net_amount(sales_return)
    # مرتجع فاتورة أجنبية آجلة: 1100 يتحرك بالقيمة الدفترية لا بالصافي
    # الأصلي. القيمة الدفترية للمتبقي = المتبقي الأصلي + فروق إعادة
    # التقييم المتراكمة − نصيب التسويات − نصيب المرتجعات السابقة، ومنها
    # نصيب هذا المرتجع: نصيبه = (ما ينقص من القيمة الدفترية) − (صافي
    # المرتجع بسعر الفاتورة). النصيب يُردّ من 4720/5720 معه، وإلا بقي
    # ربح/خسارة غير محققة معلّقة في 1100 بعد خروج الذمة.
    ar_decrease, fx_reval_share = sales_return_ar_decrease(company, sales_return, refund_total)
    journal_lines = []
    if product_net != 0:
        # الإيراد المعكوس على حساب إيراد كل صنف (منتج > فئة > 4000)،
        # وصافي كل بند يوزّع ليجمّع إلى صافي المرتجع بالضبط.
        resolver = ProductAccountResolver(company)
        net_shares = distribute_total([(line.line_total or Decimal("0")) for line in lines], product_net)
        revenue_groups = {}
        for line, share in zip(lines, net_shares):
            if share == 0:
                continue
            account = resolver.account(line.product, "revenue_account")
            revenue_groups[account.pk] = revenue_groups.get(account.pk, [account, Decimal("0")])
            revenue_groups[account.pk][1] += share
        for account, amount in revenue_groups.values():
            if amount == 0:
                continue
            journal_lines.append(
                {
                    "account": account,
                    "debit": amount if amount > 0 else Decimal("0"),
                    "credit": -amount if amount < 0 else Decimal("0"),
                }
            )
    for account, signed_amount in getattr(sales_return, "_adjustment_account_lines", []):
        if signed_amount == 0:
            continue
        # إضافة معكوسة: مدين حسابها؛ خصم معكوس: دائن حسابه.
        journal_lines.append(
            {
                "account": account,
                "debit": signed_amount if signed_amount > 0 else Decimal("0"),
                "credit": -signed_amount if signed_amount < 0 else Decimal("0"),
            }
        )
    if sales_return.tax_total != 0:
        journal_lines.append(
            {
                "account": vat_account(company),
                "debit": sales_return.tax_total if sales_return.tax_total > 0 else Decimal("0"),
                "credit": -sales_return.tax_total if sales_return.tax_total < 0 else Decimal("0"),
            }
        )
    if sales_return.treasury_account is not None:
        # رد نقدي من الخزينة — تحقق من الرصيد وحدّثه.
        from treasury.models import TreasuryAccount

        locked = TreasuryAccount.objects.select_for_update().get(pk=sales_return.treasury_account.pk)
        _assert_treasury_for_document(locked, sales_return.branch, label="المرتجع")
        # لا رفض نهائي عند نقص الرصيد: الرد صرف كأي صرف، ويمرّ على بوابة
        # الرصيد السالب نفسها في post_journal (رصيد الأستاذ حتى تاريخ
        # المرتجع) فيتوقف برد 409 يطلب تأكيدًا صريحًا بدل حظر دائم.
        refund_account = locked.account
    elif sales_return.customer is not None:
        refund_account = customer_control_account(company)
    else:
        raise ValueError("المرتجع يحتاج عميلًا أو حساب خزينة لرد المبلغ.")
    # الرد النقدي لا يتجاوز ما حُصّل على الفاتورة: الباقي رصيد مدين يخفّض
    # 1100. فاتورة آجلة لم تُحصّل + مرتجع نقدي كامل كانت تُخرج النقد من
    # الخزينة وتُبقي 1100 مدينًا بالثمن — العميل مطالب به والشركة ردّته.
    cash_refund = Decimal("0")
    if sales_return.treasury_account is not None and ar_decrease > 0:
        # الرد النقدي يطلع من الصندوق فعلًا ولا يتحوّل لرصيد مدين على 1100:
        # عميل دفع بتحويل بنكي ورجع يطلب كاش لازم ياخد فلوسه، وإلا بقى مدينًا
        # في كشفه وهو مستلمش حاجة. الحماية بوابة تأكيد صريح، لا تغيير طبيعة
        # الرد: (١) رد نقدي أكبر من النقد المحصَّل على الفاتورة، و(٢) الصندوق
        # هيبقى سالب (بوابة post_journal المركزية). أي واحدة منهم بلا تأكيد
        # توقف الترحيل برد 409.
        cash_refund = ar_decrease
        collected_cash = _sales_return_cash_collected(company, sales_return)
        if cash_refund > collected_cash and not negative_treasury_confirmed():
            raise NegativeTreasuryConfirmationRequired(
                [
                    (
                        "cash_refund_over_collected_cash",
                        f"الرد النقدي {cash_refund} أكبر من النقد المحصَّل على الفاتورة {collected_cash}",
                    )
                ]
            )
    # بوابة الاعتماد (M-035): المرتجع كان خارج بوابة الاعتماد كله — لا نوع
    # مستند له في FinancialApprovalRequest ولا resolver، فمرتجع برد نقدي
    # 100,000 كان يمرّ بلا اعتماد. الحدود من سياسة خصم فاتورة البيع (المرتجع
    # عكس البيع، فلا إعداد جديد)، والمبلغ المحكوم هو الأكبر بين الخصم
    # والرد النقدي المحسوب هنا، وأي تجاوز يحتاج اعتمادًا معتمدًا من غير
    # منشئ المرتجع. تُستدعى بعد حساب الرد النقدي وقبل أي ترحيل أو حركة خزينة.
    from approvals.models import FinancialApprovalRequest
    from approvals.services import assert_approval_gate

    sales_return.refund_cash_amount = cash_refund if sales_return.treasury_account_id else None
    # يُحفظ قبل البوابة: `resolve_document` يعيد قراءة الصف من القاعدة
    # لقطةً للطلب، فقيمة في الذاكرة وحدها تجعل الطلب يسجل ردًا نقديًا صفرًا
    # ولا يغطي البوابة أبدًا — مرتجع فوق الحد بلا أي مخرج.
    if sales_return.pk is not None:
        sales_return.save(update_fields=["refund_cash_amount"])
    assert_approval_gate(
        sales_return,
        FinancialApprovalRequest.DocType.SALES_RETURN,
        require_independent_approver=True,
        document_created_by_id=sales_return.created_by_id or getattr(created_by, "pk", None),
    )
    # زائد المرتجع الذي يُقيَّد 2140: قيمته وحسابه هنا، ومستنده (CustomerAdvance)
    # يُنشأ بعد ترحيل القيد ليحمل رقم المرتجع ورقم قيده.
    advance_portion_to_post = Decimal("0")
    advance_ledger_account = None
    if ar_decrease != 0:
        if (
            ar_decrease > 0
            and excess_to_customer_advance
            and sales_return.treasury_account_id is None
            and sales_return.sales_invoice_id is not None
        ):
            # تسوية بلا رد نقدي: الذمة تُخفَّض بقدر المستحق عليها فقط،
            # والزائد (العميل سدّد أكثر مما بقي مستحقًا بعد التسوية)
            # التزام مقدمة على 2140 — لا ذمة مدينة سالبة على 1100 ولا
            # نقد يخرج بلا مستند رد. المستحق بالقيمة الدفترية للفاتورة
            # الأجنبية، وبمتبقي التخصيص للأساسية (دفعات مباشرة +
            # تخصيصات إيصالات + تخصيصات مقدمات − مرتجعات سابقة).
            outstanding = _sales_return_outstanding_for_excess(company, sales_return)
            ar_portion = min(ar_decrease, max(outstanding, Decimal("0"))).quantize(CENT, rounding=ROUND_HALF_UP)
            advance_portion = (ar_decrease - ar_portion).quantize(CENT, rounding=ROUND_HALF_UP)
            sales_return.refund_ar_amount = ar_portion
            if ar_portion:
                journal_lines.append({"account": customer_control_account(company), "credit": ar_portion})
            if advance_portion:
                # الربط المربوط أولًا (fields-a)، والكود القياسي 2140 سقوطًا
                # أخيرًا — نفس قاعدة `customer_advance_account`.
                advance_ledger_account = customer_advance_account(company)
                advance_portion_to_post = advance_portion
                journal_lines.append({"account": advance_ledger_account, "credit": advance_portion})
        elif ar_decrease > 0:
            # المرتجع إشعار دائن على الذمة: 1100 يُخفَّض بقيمته كاملة، ثم
            # الكاش الخارج يقفل منه ما حُصّل فعلًا فقط. الزيادة رصيد للعميل
            # عندنا ⇒ دفعة مقدمة (2140)، لا ذمة مدينة على 1100.
            journal_lines.append({"account": customer_control_account(company), "credit": ar_decrease})
            cash_part = cash_refund
            collected = _sales_return_cash_collected(company, sales_return)
            settle_ar = min(cash_part, max(collected, Decimal("0")))
            overpaid = cash_part - settle_ar
            # نصيب الذمة يُخزَّن على المستند (انظر refund_ar_amount).
            sales_return.refund_ar_amount = (ar_decrease - settle_ar).quantize(CENT, rounding=ROUND_HALF_UP)
            if settle_ar:
                journal_lines.append({"account": customer_control_account(company), "debit": settle_ar})
            if overpaid:
                journal_lines.append({"account": customer_advance_account(company), "debit": overpaid})
            if cash_part:
                journal_lines.append({"account": refund_account, "credit": cash_part})
        else:
            journal_lines.append({"account": customer_control_account(company), "debit": -ar_decrease})
            if refund_account is not None:
                journal_lines.append({"account": refund_account, "debit": -ar_decrease})
    if fx_reval_share != 0:
        share_account = (
            unrealized_fx_gain_account(company) if fx_reval_share > 0 else unrealized_fx_loss_account(company)
        )
        journal_lines.append(
            {
                "account": share_account,
                "debit": fx_reval_share if fx_reval_share > 0 else Decimal("0"),
                "credit": -fx_reval_share if fx_reval_share < 0 else Decimal("0"),
            }
        )
    if wht_return != 0:
        journal_lines.append(
            {
                "account": wht_receivable_account(company),
                "debit": -wht_return if wht_return < 0 else Decimal("0"),
                "credit": wht_return if wht_return > 0 else Decimal("0"),
            }
        )
    if cogs_total > 0:
        # المخزون العائد على حساب مخزون الصنف، والتكلفة على حساب تكلفته.
        return_resolver = ProductAccountResolver(company)
        cogs_entries = [(line.product, line.cogs_amount or Decimal("0")) for line in lines]
        journal_lines.extend(return_resolver.lines(cogs_entries, field="inventory_account", side="debit"))
        journal_lines.extend(return_resolver.lines(cogs_entries, field="cogs_account", side="credit"))

    entry = post_journal(
        company=company,
        entry_date=sales_return.return_date,
        description=f"مرتجع مبيعات {sales_return.number}",
        lines=journal_lines,
        source_type="sales_return",
        source_id=str(sales_return.pk),
        created_by=created_by,
        branch=sales_return.branch,
    )
    if sales_return.treasury_account is not None:
        locked = TreasuryAccount.objects.select_for_update().get(pk=sales_return.treasury_account.pk)
        locked.current_balance -= cash_refund
        locked.save(update_fields=["current_balance"])
    sales_return.journal_entry = entry
    sales_return.refund_cash_amount = cash_refund if sales_return.treasury_account_id else None
    sales_return.status = SalesReturn.Status.POSTED
    sales_return.save(
        update_fields=[
            "subtotal",
            "discount_total",
            "adjustments_total",
            "adjustments_tax_total",
            "adjustments_detail",
            "tax_total",
            "total",
            "refund_cash_amount",
            "refund_ar_amount",
            # لقطة العملة الأجنبية: الترحيل يعيد حساب الإجماليات، وإغفال
            # حقولها هنا كان يتركها NULL في قاعدة البيانات ويُبقيها في
            # الذاكرة وحدها — فتُقرأ المرتجعات الأجنبية بلا سعر صرف.
            "exchange_rate",
            "subtotal_fc",
            "discount_total_fc",
            "tax_total_fc",
            "adjustments_tax_total_fc",
            "total_fc",
            "journal_entry",
            "status",
            "number",
            "sales_invoice",
            "exchange_rate",
            "subtotal_fc",
            "discount_total_fc",
            "adjustments_tax_total_fc",
            "tax_total_fc",
            "total_fc",
        ]
    )
    # NCAR-1: سجل السيارة يتبع المرتجع (متاحة + فك ربط البيع).
    if advance_portion_to_post > 0:
        # مستند الالتزام: القيد وحده يُظهر دائن 2140 بلا مستند تشغيلي، فلا
        # يظهر في شاشة الدفعات المقدمة ولا يُخصَّص ولا يُردّ، ويبقى التزامًا
        # بلا أثر تشغيلي. المستند هنا بنفس مبلغ سطر القيد وحسابه (2140)
        # وتاريخه وفرعه، ومصدره هذا المرتجع.
        advance = CustomerAdvance.objects.create(
            company=company,
            branch=sales_return.branch,
            customer=sales_return.customer,
            ledger_account=advance_ledger_account,
            source_sales_return=sales_return,
            number=_next_number(company, "customer_advance_counter", "ADV"),
            advance_date=sales_return.return_date,
            amount=advance_portion_to_post,
            tax_rate=Decimal("0"),
            tax_amount=Decimal("0"),
            notes=(
                f"زائد مرتجع البيع {display_number(sales_return)} عن رصيد العميل — "
                f"التزام مقدمة (2140) في قيد المرتجع {entry.number}"
            ),
            created_by=created_by,
            idempotency_key=f"sales_return:{sales_return.pk}",
        )
        log_action(
            user=created_by,
            company=company,
            action="create",
            resource_type="customer_advance",
            object_id=advance.pk,
            branch=sales_return.branch,
            label=advance.number,
            details={"amount": str(advance_portion_to_post), "source_sales_return_id": sales_return.pk},
        )
    from cartrade.services import release_vehicles_on_sales_return

    release_vehicles_on_sales_return(sales_return)
    log_action(
        user=created_by,
        company=sales_return.company,
        action="post",
        resource_type="sales_return",
        object_id=sales_return.pk,
        label=display_number(sales_return),
        details={"total": str(sales_return.total)},
    )
    return sales_return


@transaction.atomic
def reverse_sales_return(
    sales_return: SalesReturn, *, created_by=None, branch=None, reason="", entry_date=None
) -> SalesReturn:
    """عكس مرتجع مرحّل: خصم المخزون مجددًا + عكس قيده + رد مبلغ الخزينة.

    branch: الفرع النشط للطلب (None = كل الفروع) — مرتجع فرع آخر مرفوض.
    reason: سبب العكس — يُسجَّل في تدقيق المرتجع. العكس المرتبط يمرّره
    بصيغة «عكس مرتبط: <سبب الفاتورة>» فلا يبقى في السجل حدث عكس بلا تفسير.
    """
    assert_document_branch(sales_return, branch, label="المرتجع")
    # قفل صف المرتجع قبل قراءة حالته — كترحيله تمامًا. عكسان متزامنان
    # يتسلسلان على القفل، والثاني يقرأ REVERSED بعد حفظ الأول فيُرفض
    # قبل أي خصم مخزون/تشغيلة أو رد خزينة ثانٍ؛ transaction.atomic
    # وحدها لا تمنع قراءة الحالة القديمة POSTED في العمليتين.
    locked = SalesReturn.objects.select_for_update().get(pk=sales_return.pk)
    sales_return.__dict__.update(locked.__dict__)
    sales_return._state.fields_cache.clear()
    if sales_return.status != SalesReturn.Status.POSTED:
        raise ValueError("لا يمكن عكس مرتجع غير مرحّل.")
    if sales_return.journal_entry is None:
        raise ValueError("المرتجع بلا قيد لعكسه.")
    # الدفعة المقدمة التي وُلدت من زائد هذا المرتجع: عكس المرتجع يعكس سطر
    # 2140 في القيد، فتبقى السلفة OPEN بلا التزام تحتها فيُخصَّص أو يُردّ
    # مبلغ ليس في 2140. المستهلكة تمنع العكس (مستند تالٍ لا يُلغى صامتًا)،
    # وغير المستهلكة تُعكس معه.
    linked_advances = list(
        CustomerAdvance.objects.select_for_update()
        .filter(source_sales_return=sales_return)
        .exclude(status=CustomerAdvance.Status.REVERSED)
    )
    for advance in linked_advances:
        consumed = (advance.allocated_amount or Decimal("0")) + (advance.refunded_amount or Decimal("0"))
        consumed += advance.recognized_amount or Decimal("0")
        if consumed:
            raise ValueError(
                f"الدفعة المقدمة {advance.number} الناتجة عن زائد هذا المرتجع استُهلك منها {consumed} — "
                "اعكس تخصيصها أو ردها أولاً ثم اعكس المرتجع."
            )
    from retail.costing import reverse_cost_variance_journals

    # تاريخ العكس: الصريح، وإلا اليوم. تاريخ المرتجع الأصلي كان يُستخدم في
    # حركة المخزون وفروق التكلفة بينما القيد بتاريخ العكس — فيظهر أثر
    # العكس في فترتين مختلفتين وتتغير تقارير الفترة القديمة بعد العكس.
    # تاريخ واحد للمستند كله: يُقرَّر هنا مرة واحدة ويصل القيد وحركة المخزون
    # وفروق التكلفة معًا. كان القيد يأخذ التاريخ المطلوب غير المعدّل بينما
    # المخزون يأخذ المعدّل، فيُرفض القيد وتفشل العملية بعد أن قررت تاريخها.
    reversal_date = reversal_document_date(
        entry_date or clock_today(),
        sales_return.journal_entry.entry_date,
        label="عكس المرتجع",
        original_label="قيد المرتجع",
        on_earlier=REVERSAL_BEFORE_ORIGINAL_CLAMP,
    )
    reverse_cost_variance_journals(
        company=sales_return.company,
        source_type="sales_return",
        source_id=sales_return.number,
        created_by=created_by,
        entry_date=reversal_date,
    )
    for line in sales_return.lines.select_related("product").all():
        if line.product.is_service:
            continue
        # عكس المرتجع يخصم من نفس المخزن الذي عادت إليه الكمية.
        return_warehouse = _movement_warehouse(
            sales_return.company,
            line.product,
            "sales_return",
            sales_return.number,
            kind=StockMovement.Kind.SALES_RETURN,
        )
        if line.layer_breakdown:
            consume_stock_layers(
                company=sales_return.company,
                branch=sales_return.branch,
                product=line.product,
                breakdown=line.layer_breakdown,
                kind=StockMovement.Kind.SALES_RETURN,
                source_type="sales_return_reverse",
                source_id=sales_return.number,
                created_by=created_by,
                entry_date=reversal_date,
            )
        else:
            # بلا تفصيل طبقات: الخصم بقيمة المرتجع المحاسبية الأصلية
            # (cogs_amount) لا بالمتوسط الحالي بعد حركات لاحقة، حتى
            # تنقص قيمة المخزون بمقدار عكس القيد نفسه على 1200.
            reverse_base_qty = line.base_quantity()
            original_unit_cost = (
                line.cogs_amount / reverse_base_qty if reverse_base_qty and line.cogs_amount else line.unit_cost
            )
            consume_stock_at_cost(
                company=sales_return.company,
                branch=sales_return.branch,
                product=line.product,
                quantity=reverse_base_qty,
                unit_cost=original_unit_cost,
                kind=StockMovement.Kind.SALES_RETURN,
                source_type="sales_return_reverse",
                source_id=sales_return.number,
                created_by=created_by,
                warehouse=return_warehouse,
                entry_date=reversal_date,
            )
        # عكس التتبع: خصم التشغيلة مجددًا، والسيريالات إلى مباعة.
        from .tracking import consume_batch, sell_serials, validate_serials_for_sale

        tracking = line.product.tracking_mode
        if tracking == Product.TrackingMode.BATCH:
            batch = line.batch
            if batch is None and line.invoice_line_id:
                batch = line.invoice_line.batch
            if batch is not None:
                consume_batch(
                    batch,
                    line.base_quantity(),
                    product=line.product,
                    branch=sales_return.branch,
                    company=sales_return.company,
                )
        elif tracking == Product.TrackingMode.SERIAL:
            numbers = list(line.serial_numbers or [])
            if not numbers and line.invoice_line_id:
                numbers = [
                    row.serial.serial_number
                    for row in line.invoice_line.serials.select_related("serial").all()[: int(line.base_quantity())]
                ]
            rows = validate_serials_for_sale(
                company=sales_return.company, branch=sales_return.branch, product=line.product, serial_numbers=numbers
            )
            sell_serials(rows)
    if sales_return.treasury_account is not None:
        from treasury.models import TreasuryAccount

        locked = TreasuryAccount.objects.select_for_update().get(pk=sales_return.treasury_account.pk)
        _assert_treasury_for_document(locked, sales_return.branch, label="المرتجع")
        # ما خرج نقدًا فعلًا وقت الترحيل، لا صافي المرتجع: الرد كان مسقوفًا
        # بالمحصّل، وردّ أكثر مما خرج يُدخل نقدًا لم يخرجه المستند.
        # المستندات القديمة (بلا حفظ للسقف) ردّها كله نقدي كما كانت.
        locked.current_balance += (
            sales_return.refund_cash_amount
            if sales_return.refund_cash_amount is not None
            else sales_return_net_amount(sales_return)
        )
        locked.save(update_fields=["current_balance"])
    reverse_journal(
        sales_return.journal_entry, created_by=created_by, entry_date=_postable_reversal_date(reversal_date)
    )
    for advance in linked_advances:
        advance.status = CustomerAdvance.Status.REVERSED
        advance.save(update_fields=["status"])
    sales_return.status = SalesReturn.Status.REVERSED
    sales_return.save(update_fields=["status"])
    from cartrade.services import restore_vehicles_on_return_reversal

    restore_vehicles_on_return_reversal(sales_return)
    log_action(
        user=created_by,
        company=sales_return.company,
        action="reverse",
        resource_type="sales_return",
        object_id=sales_return.pk,
        label=display_number(sales_return),
        details={"total": str(sales_return.total), "reason": str(reason or "").strip() or None},
    )
    return sales_return


# ---------------------------------------------------------------------------
# عروض الأسعار وأوامر البيع
# ---------------------------------------------------------------------------


def compute_quotation_totals(quotation: SalesQuotation) -> SalesQuotation:
    subtotal, discount_total, tax_total, total = compute_doc_totals(quotation.lines.all(), quotation.discount_total)
    quotation.subtotal = subtotal
    quotation.discount_total = discount_total
    quotation.tax_total = tax_total
    quotation.total = total
    return quotation


def compute_order_totals(order: SalesOrder) -> SalesOrder:
    subtotal, discount_total, tax_total, total = compute_doc_totals(order.lines.all(), order.discount_total)
    order.subtotal = subtotal
    order.discount_total = discount_total
    order.tax_total = tax_total
    order.total = total
    return order


def accept_quotation(quotation: SalesQuotation, *, created_by=None, branch=None) -> SalesQuotation:
    """قبول عرض سعر (مع التحقق من صلاحيته).

    العرض المنتهي يُحفظ بحالة EXPIRED ثم يُرفض القبول؛ الحفظ يقع خارج كتلة
    القفل والذرية حتى لا يتراجع مع الاستثناء.

    branch: الفرع النشط للطلب (None = كل الفروع) — عرض فرع آخر مرفوض.
    """
    assert_document_branch(quotation, branch, label="عرض السعر")
    # قفل صف العرض قبل فحص الحالة: قبولان متزامنان كانا يمران معًا فيأخذ
    # العرض رقمين من العدّاد ويُقبل مرتين بلا فحص ثانٍ (بند محتمل في
    # مراجعة ١٦/١٢). القفل يجعل الثاني يرى الحالة ACCEPTED فيُرفض.
    expired = False
    with transaction.atomic():
        locked = SalesQuotation.objects.select_for_update().get(pk=quotation.pk)
        quotation.status = locked.status
        quotation.number = locked.number
        if quotation.status not in (
            SalesQuotation.Status.DRAFT,
            SalesQuotation.Status.SENT,
        ):
            raise ValueError("لا يمكن قبول عرض بهذه الحالة.")
        if quotation.valid_until and quotation.valid_until < clock_today():
            expired = True
        else:
            assign_number(quotation, "quotation_counter", "QUOT")
            quotation.status = SalesQuotation.Status.ACCEPTED
            quotation.save(update_fields=["number", "status"])
    if expired:
        quotation.status = SalesQuotation.Status.EXPIRED
        quotation.save(update_fields=["status"])
        raise ValueError("انتهت صلاحية العرض.")
    return quotation


@transaction.atomic
def convert_quotation_to_order(quotation: SalesQuotation, *, created_by=None, branch=None) -> SalesOrder:
    """تحويل عرض مقبول إلى أمر بيع (بنفس البنود والأسعار).

    branch: الفرع النشط للطلب (None = كل الفروع) — عرض فرع آخر مرفوض.
    """
    assert_document_branch(quotation, branch, label="عرض السعر")
    # قفل صف العرض قبل فحص الحالة (مثل تحويل الأمر إلى فاتورة):
    # تحويلان متزامنان كانا ينشئان أمرَي بيع لنفس العرض فيتضاعف البيع.
    locked = SalesQuotation.objects.select_for_update().get(pk=quotation.pk)
    quotation.status = locked.status
    if quotation.status != SalesQuotation.Status.ACCEPTED:
        raise ValueError("لا يمكن تحويل عرض غير مقبول إلى أمر بيع.")
    number = _next_number(quotation.company, "sales_order_counter", "SO")
    order = SalesOrder.objects.create(
        company=quotation.company,
        branch=quotation.branch,
        customer=quotation.customer,
        quotation=quotation,
        number=number,
        order_date=clock_today(),
        status=SalesOrder.Status.CONFIRMED,
        discount_total=quotation.discount_total,
        created_by=created_by,
    )
    for line in quotation.lines.all():
        SalesOrderLine.objects.create(
            order=order,
            product=line.product,
            quantity=line.quantity,
            unit_price=line.unit_price,
            tax_rate=line.tax_rate,
            discount_amount=line.discount_amount,
        )
    compute_order_totals(order)
    order.save(update_fields=["subtotal", "discount_total", "tax_total", "total"])
    quotation.status = SalesQuotation.Status.CONVERTED
    quotation.save(update_fields=["status"])
    return order


def _requested_order_lines(all_lines, line_quantities):
    """بنود الأمر وكمياتها في هذه الفاتورة — كل المتبقي أو المطلوب جزئيًا.

    يرفض بندًا لا يخص الأمر، وكمية صفرًا أو سالبة، وكمية تتجاوز المتبقي
    غير المفوتر — فلا تُحجز كمية مرتين ولا تُفوتر أكثر مما أُمر به.
    """
    remaining = {line.pk: line.quantity - line.invoiced_quantity for line in all_lines}
    if not line_quantities:
        return [(line, remaining[line.pk]) for line in all_lines if remaining[line.pk] > 0]
    requested = []
    for line in all_lines:
        if line.pk not in line_quantities:
            continue
        quantity = Decimal(str(line_quantities[line.pk])).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
        if quantity <= 0:
            raise ValueError("كمية التحويل الجزئي يجب أن تكون أكبر من صفر — احذف البند بدلًا من تصفيره.")
        if quantity > remaining[line.pk]:
            raise ValueError(
                f"الكمية المطلوبة من {line.product.name} ({quantity}) أكبر من المتبقي غير المفوتر "
                f"({remaining[line.pk]})."
            )
        requested.append((line, quantity))
    unknown = set(line_quantities) - {line.pk for line in all_lines}
    if unknown:
        raise ValueError("بند التحويل لا يخص هذا الأمر.")
    if not requested:
        raise ValueError("حدد كمية لبند واحد على الأقل من بنود الأمر.")
    return requested


def _order_line_discounts_taken(order, order_lines):
    """{معرّف بند الأمر: مجموع خصم بنوده على فواتير التحويل القائمة}.

    الفواتير القائمة = كل حالة تحجز كمية (مسودة/معلّقة/معتمدة/مرفوضة) أو
    مرحلة. الملغاة والمعكوسة حُرِّر حجزها وخصمها، فلا تُحسب.
    """
    ids = [line.pk for line in order_lines]
    if not ids:
        return {}
    rows = (
        SalesInvoiceLine.objects.filter(
            invoice__sales_order_id=order.pk,
            invoice__status__in=_ORDER_RESERVING_INVOICE_STATUSES,
            sales_order_line_id__in=ids,
        )
        .values("sales_order_line_id")
        .annotate(total=models_Sum("discount_amount"))
    )
    return {row["sales_order_line_id"]: row["total"] or Decimal("0") for row in rows}


@transaction.atomic
def convert_order_to_invoice(
    order: SalesOrder, *, created_by=None, invoice_date=None, branch=None, line_quantities=None
) -> SalesInvoice:
    """إنشاء فاتورة مسودة من أمر بيع — بالكميات غير المُفوترة فقط.

    لا ترحيل هنا (الفاتورة مسودة)، فلا ازدواج في القيد أو المخزون.

    branch: الفرع النشط للطلب (None = كل الفروع) — أمر فرع آخر مرفوض.
    line_quantities: تحويل جزئي — {معرّف بند الأمر: الكمية المطلوبة}.
    None أو فراغ = فوترة كل المتبقي (السلوك القديم). الكمية المطلوبة
    لا تتجاوز المتبقي على البند، والبند غير المذكور لا يُفوتَر في هذه
    الفاتورة، فتُفوتر بقية الكمية في تحويل لاحق.
    """
    assert_document_branch(order, branch, label="أمر البيع")
    # قفل صف الأمر: تحويلان متزامنان كانا يُنشئان فاتورتين لنفس الكمية.
    locked = SalesOrder.objects.select_for_update().get(pk=order.pk)
    order.__dict__.update(locked.__dict__)
    order._state.fields_cache.clear()
    if order.status == SalesOrder.Status.CANCELLED:
        raise ValueError("لا يمكن فوترة أمر ملغي.")
    # أمر مسودة لم يُعتمد بعد: فوترته تُثبّت بيعًا لم يوافق عليه أحد.
    if order.status == SalesOrder.Status.DRAFT:
        raise ValueError("لا يمكن فوترة أمر بيع مسودة — أكّد الأمر أولًا.")
    all_lines = list(order.lines.all())
    remaining = [line for line in all_lines if line.quantity - line.invoiced_quantity > 0]
    if not remaining:
        raise ValueError("كل بنود الأمر مُفوترة بالفعل.")
    requested = _requested_order_lines(all_lines, line_quantities)
    # خصم المستند على الأمر يوزَّع على الفواتير بنسبة قيمة ما فُوتر:
    # حصة هذه الفاتورة = حصة الكمية المفوترة بعد هذه الفاتورة − حصة ما
    # سبق فوترته (كلتاهما مقربة)، فمجموع حصص الفواتير يساوي خصم الأمر
    # بالمليم بلا ازدواج ولا بقايا — في التحويل الكلي والجزئي سواء.
    # القيمة = إجمالي البند (بعد خصم البند) بنسبة الكمية المفوترة منه.
    order_discount = (order.discount_total or Decimal("0")).quantize(CENT, rounding=ROUND_HALF_UP)
    total_value = sum((line.line_total or Decimal("0") for line in all_lines), Decimal("0"))

    def _value_of(quantities):
        return sum(
            (
                (line.line_total or Decimal("0")) * quantity / line.quantity
                for line, quantity in quantities
                if line.quantity
            ),
            Decimal("0"),
        )

    before_value = _value_of([(line, min(line.invoiced_quantity, line.quantity)) for line in all_lines])
    after_value = before_value + _value_of(requested)

    def _share(value):
        if total_value <= 0 or order_discount <= 0:
            return Decimal("0")
        return min(
            max((order_discount * value / total_value).quantize(CENT, rounding=ROUND_HALF_UP), Decimal("0")),
            order_discount,
        )

    if total_value > 0 and order_discount > 0:
        discount_share = _share(after_value) - _share(before_value)
    else:
        discount_share = order_discount
    # خصم البند يُوزَّع بالتراكم أيضًا: حصة هذه الفاتورة = حصة الكمية
    # المفوترة بعدها − ما أخذه بنود الفواتير القائمة. التناسب لكل فاتورة
    # على حدة كان يقرّب مليمًا إلى صفر في كل تحويل جزئي، فيضيع خصم البند
    # ولا يظهر في أي فاتورة، ويبقى إجمالي الفواتير أعلى من إجمالي الأمر.
    taken_line_discounts = _order_line_discounts_taken(order, all_lines)
    new_rows = []
    for line, qty in requested:
        cap = line.discount_amount or Decimal("0")
        target = (
            (cap * (line.invoiced_quantity + qty) / line.quantity).quantize(CENT, rounding=ROUND_HALF_UP)
            if line.quantity
            else Decimal("0")
        )
        share = min(cap, target) - taken_line_discounts.get(line.pk, Decimal("0"))
        gross = (line.unit_price * qty).quantize(CENT, rounding=ROUND_HALF_UP)
        if share > gross:
            raise ValueError("حصة خصم البند تتجاوز قيمة الكمية في هذه الفاتورة؛ اختر كمية أكبر.")
        new_rows.append((line, qty, max(share, Decimal("0"))))
    current_subtotal = sum(
        ((line.unit_price * qty - share).quantize(CENT, rounding=ROUND_HALF_UP) for line, qty, share in new_rows),
        Decimal("0"),
    )
    if discount_share > current_subtotal:
        raise ValueError("حصة خصم الأمر تتجاوز إجمالي هذه الفاتورة؛ اختر كمية أكبر قبل الفوترة.")
    invoice = SalesInvoice.objects.create(
        company=order.company,
        branch=order.branch,
        customer=order.customer,
        sales_order=order,
        invoice_date=invoice_date or order.order_date,
        payment_method=SalesInvoice.PaymentMethod.CREDIT,
        # قائمة الأمر تُورّث للفاتورة: أسعار بنودها منه، وتركها فارغة
        # يُفقد أثر القائمة على المستند التالي في السلسلة.
        price_list=order.price_list,
        # أمر البيع بلا عملة أجنبية، فالفاتورة بالعملة الأساسية وحصة
        # الخصم هي نفسها في discount_total_fc الذي يقرأه
        # compute_invoice_totals — وإلا أُعيد حساب الخصم بصفر.
        discount_total=discount_share,
        discount_total_fc=discount_share,
        created_by=created_by,
    )
    for line, qty, share in new_rows:
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=line.product,
            # الرابط بسطر الأمر: التحرير لاحقًا (حذف المسودة/العكس) يمشي
            # عليه لا على مطابقة المنتج.
            sales_order_line=line,
            quantity=qty,
            unit_price=line.unit_price,
            tax_rate=line.tax_rate,
            discount_amount=share,
        )
        line.invoiced_quantity = min(line.invoiced_quantity + qty, line.quantity)
        line.save(update_fields=["invoiced_quantity"])
    apply_sales_invoice_adjustments(invoice)
    compute_invoice_totals(invoice)
    invoice.save(
        update_fields=[
            "subtotal",
            "discount_total",
            "tax_total",
            "total",
            "subtotal_fc",
            "discount_total_fc",
            "tax_total_fc",
            "total_fc",
            "wht_amount",
            "wht_amount_fc",
        ]
    )
    log_action(
        user=created_by,
        company=order.company,
        action="create",
        resource_type="sales_invoice",
        object_id=invoice.pk,
        branch=getattr(invoice, "branch", None),
        label=display_number(invoice),
        details={"total": str(invoice.total), "source": "sales_order", "order": order.number},
    )
    _refresh_order_status(order)
    return invoice


# ---------------------------------------------------------------------------
# إيصالات العملاء
# ---------------------------------------------------------------------------


def post_dated_settled_on_invoice(company, invoice) -> Decimal:
    """بند ٣٢: ما سدّدته الشيكات الواردة المؤجلة الفعّالة على فاتورة بعينها.

    الاستلام يرحّل 1120/1100 بلا إيصال عميل، فالسداد لا يظهر في تخصيصات
    الإيصالات. التوزيع هنا هو نفسه المستخدم في الأعمار
    (`_apply_post_dated_settlements`): خطة الشيك فاتورةً فاتورة، والزيادة
    عن مستحق الفاتورة تُحسب نقدًا محصَّلًا (FIFO) — فلا منطق توزيع ثانٍ.
    """
    return post_dated_settled_map(company, invoice.customer_id, invoice.branch_id).get(invoice.pk, Decimal("0"))


def post_dated_settled_map(company, customer_id, branch_id=None) -> dict:
    """{معرّف الفاتورة: ما سدّدته الشيكات المؤجلة} لعميل واحد.

    التوزيع نفسه في `post_dated_settled_on_invoice`، لكن يُحسب مرة واحدة
    للعميل بدل مرة لكل فاتورة: تقرير الأعمار يمرّ على كل فواتير الخدمة،
    وكان يعيد حساب توزيع شيكات العميل كلها مع كل فاتورة (استعلامات
    N+1).
    """
    from collections import defaultdict

    posted = list(
        SalesInvoice.objects.filter(
            company=company,
            customer_id=customer_id,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
        ).filter(effective_linked_journal_q("journal_entry"))
    )
    stored: dict = {}
    pool = defaultdict(Decimal)
    _apply_post_dated_settlements(
        company,
        as_of_date=None,
        branch=branch_id,
        posted_for=lambda _customer_id: posted,
        stored=stored,
        pool=pool,
        customer_id=customer_id,
    )
    leftover = pool.get(customer_id, Decimal("0"))
    if leftover > 0:
        # الباقي غير الموزَّع (زيادة عن مستحق الفاتورة المربوطة) نقدٌ محصَّل
        # يُوزَّع FIFO على أقدم الفواتير المفتوحة — نفس ترتيب
        # `_carrying_from_parts` في الأعمار، وإلا اختلف متبقي الفاتورة عن
        # التقرير في الحالة نفسها.
        for candidate in sorted(posted, key=lambda inv: (inv.invoice_date, inv.pk)):
            owed = candidate.total - (candidate.wht_amount or Decimal("0"))
            room = owed - stored.get(candidate.pk, Decimal("0"))
            if room <= 0:
                continue
            take = min(room, leftover)
            stored[candidate.pk] = stored.get(candidate.pk, Decimal("0")) + take
            leftover -= take
            if leftover <= 0:
                break
    return stored


def invoice_remaining_precompute(company, invoices) -> dict:
    """خرائط مجمّعة لمتبقي قائمة فواتير — استعلامات ثابتة بدل استعلام لكل فاتورة.

    نفس حسابات `invoice_remaining_for_allocation` بالحرف: المرتجعات
    (بصافي خصم المنبع) والدفعات المباشرة والتخصيصات المخزَّنة وتخصيصات
    الدفعات المقدمة وسداد الشيكات المؤجلة — لكن باستعلام واحد لكل مكوّن
    (`__in`) وتوزيع شيكات المؤجل مرة واحدة لكل عميل.
    """
    from collections import defaultdict

    from django.db.models import F, Sum
    from django.db.models.functions import Coalesce

    invoices = list(invoices)
    maps = {
        "returns": defaultdict(Decimal),
        "direct": {},
        "stored": {},
        "advances": {},
        "post_dated": {},
    }
    if not invoices:
        return maps
    ids = [inv.pk for inv in invoices]
    id_set = set(ids)
    customer_by_invoice = {inv.pk: inv.customer_id for inv in invoices}

    returns_qs = (
        SalesReturn.objects.filter(
            company=company,
            status=SalesReturn.Status.POSTED,
            sales_invoice_id__in=ids,
        )
        .filter(effective_linked_journal_q("journal_entry"))
        .select_related("sales_invoice", "company")
    )
    for ret in returns_qs:
        # نفس شرط المسار المفرد: المرتجع يُخصم من فاتورة عميلها وحده.
        if ret.customer_id != customer_by_invoice.get(ret.sales_invoice_id):
            continue
        maps["returns"][ret.sales_invoice_id] += sales_return_ar_amount(ret)
    maps["direct"] = {
        row["invoice_id"]: row["total"] or Decimal("0")
        for row in SalesPayment.objects.filter(invoice_id__in=ids).values("invoice_id").annotate(total=Sum("amount"))
    }
    maps["stored"] = {
        row["invoice_id"]: row["total"] or Decimal("0")
        for row in ReceiptAllocation.objects.filter(invoice_id__in=ids)
        .filter(effective_linked_journal_q("receipt__treasury_transaction__journal_entry"))
        .values("invoice_id")
        .annotate(total=Sum(Coalesce(F("settled_base"), F("amount"))))
    }
    maps["advances"] = {
        row["invoice_id"]: row["total"] or Decimal("0")
        for row in CustomerAdvanceAllocation.objects.filter(invoice_id__in=ids)
        .filter(effective_linked_journal_q("journal_entry"))
        .values("invoice_id")
        .annotate(total=Sum(Coalesce(F("settled_base"), F("amount"))))
    }
    # توزيع الشيكات المؤجلة يعتمد على العميل وحده: مرة واحدة لكل عميل.
    for customer_id, branch_id in {(inv.customer_id, inv.branch_id) for inv in invoices}:
        settled = post_dated_settled_map(company, customer_id, branch_id)
        for invoice_id, amount in settled.items():
            if invoice_id in id_set:
                maps["post_dated"][invoice_id] = amount
    return maps


def invoice_remaining_for_allocation(company, invoice, *, precomputed=None) -> Decimal:
    """المتبقي على فاتورة مبيعات مرحّلة قبل تخصيص إيصال جديد عليها.

    = الإجمالي − خصم المنبع − المرتجعات الآجلة المرحّلة بصافي خصم
    منبعها − الدفعات المباشرة − التخصيصات المخزَّنة السابقة −
    تخصيصات الدفعات المقدمة القائمة. مرتجع
    الخزينة على فاتورة آجلة لم يمس 1100 فلا يخفّض المتبقي — بنفس
    شروط الأعمار وكشف العميل وحالة السداد. (تجمع FIFO للإيصالات
    بلا تخصيص لا يُخصم هنا — الخريطة تقطع المدفوع عند المستحق.)

    precomputed: خرائط `invoice_remaining_precompute` لقائمة فواتير —
    التقرير الذي يمرّ على مئات الفواتير يمرّرها مرة واحدة بدل استعلامات
    لكل فاتورة (نفس الأرقام).
    """
    if invoice.status != SalesInvoice.Status.POSTED:
        raise ValueError(f"الفاتورة {invoice.number} ليست مرحّلة — لا تُسدَّد.")
    maps = precomputed if precomputed is not None else invoice_remaining_precompute(company, [invoice])
    owed = (invoice.total - (invoice.wht_amount or Decimal("0"))).quantize(CENT, rounding=ROUND_HALF_UP)
    returns = maps["returns"].get(invoice.pk, Decimal("0"))
    direct = maps["direct"].get(invoice.pk, Decimal("0"))
    stored = maps["stored"].get(invoice.pk, Decimal("0"))
    advance_allocations = maps["advances"].get(invoice.pk, Decimal("0"))
    # بند ٣٢: الشيك الوارد المؤجل سدادٌ عند الاستلام بقيد مباشر بلا إيصال
    # عميل، فسدادُه لا يظهر في `stored`. بلا حسمه تبقى الفاتورة مفتوحة في
    # متبقيها (ومعها الأعمار) بينما رصيد العميل مسدَّد.
    post_dated = maps["post_dated"].get(invoice.pk, Decimal("0"))
    return (owed - returns - direct - stored - advance_allocations - post_dated).quantize(CENT, rounding=ROUND_HALF_UP)


def _validate_allocations(company, branch, customer, allocations, amount, receipt_date=None, manual=False):
    """تحقق من قائمة تخصيصات إيصال.

    - كل فاتورة مرحّلة ولنفس العميل، والمبلغ > 0 ولا يتجاوز متبقيها
      (لفاتورة أجنبية: المبلغ الأجنبي المسدد لا يتجاوز متبقيها
      الأجنبي، والنقد قد يتجاوز المتبقي الأصلي بفرق عملة محقق).
    - مجموع التخصيصات يساوي مبلغ الإيصال تمامًا (بلا جزء بلا تخصيص)،
      إلا في التوزيع اليدوي (manual): المستخدم هو من حدّد الفواتير،
      فيجوز أن يقل المجموع والباقي يبقى على الحساب (رصيد دائن للعميل)
      بدل توزيع FIFO صامت على فواتير لم يخترها.
    يعيد [(invoice, amount, fx)] — fx فرق عملة محقق أو None (فاتورة
    أساسية، أو أجنبية بلا سعر صرف في تاريخ التحصيل وبلا amount_fc).
    """
    from currency.services import settled_invoice_fx

    allocations = list(allocations or [])
    # جزء الإيصال الذي سدّد رصيد العميل الافتتاحي لا يُخصَّص على فاتورة،
    # فيُستثنى من شرط «مجموع التخصيصات = مبلغ الإيصال».
    covered_by_opening = Decimal("0")
    if not allocations and manual:
        # توزيع يدوي بلا فواتير: الإيصال كله على حساب العميل.
        return []
    if not allocations:
        # تخصيص تلقائي FIFO على أقدم الفواتير المرحّلة المفتوحة: الإيصال
        # بلا تخصيص كان يُوزَّع FIFO للعرض فقط، فيظهر عمود «الفواتير
        # المسددة» «—» ولا يوجد سجل تخصيص يمكن الرجوع إليه عند العكس.
        auto = []
        left = Decimal(str(amount))
        # الرصيد الافتتاحي أقدم دين على العميل ويُستهلك أولًا (نفس قاعدة
        # sales_invoice_payment_map وخريطة الأعمار). بلا هذا الخصم كان
        # الإيصال كله يُخصَّص على الفواتير فتظهر الفاتورة مسددة أكثر من
        # الواقع ويبقى الرصيد الافتتاحي بلا سداد.
        opening = customer.opening_balance or Decimal("0")
        if opening > 0:
            covered_by_opening = min(left, opening)
            left -= covered_by_opening
        for invoice in (
            SalesInvoice.objects.filter(
                company=company,
                customer_id=customer.pk,
                branch=branch,
                payment_method=SalesInvoice.PaymentMethod.CREDIT,
                status=SalesInvoice.Status.POSTED,
            )
            .filter(effective_linked_journal_q("journal_entry"))
            .order_by("invoice_date", "id")
        ):
            if left <= 0:
                break
            try:
                remaining = invoice_remaining_for_allocation(company, invoice)
            except ValueError:
                continue
            if remaining <= 0:
                continue
            item = {"invoice": invoice.pk, "amount": min(remaining, left)}
            if invoice.currency_id and invoice.currency_id != company.currency_id:
                # فاتورة أجنبية: النقد الذي يقفلها هو قيمتها الدفترية
                # (المتبقي الأصلي + فروق إعادة التقييم غير المحققة)، لا
                # المتبقي بسعر الفاتورة. توزيع المتبقي الأصلي كان يترك
                # فرق إعادة التقييم بلا تخصيص، فيُسقط الشرط «المجموع =
                # مبلغ الإيصال» التوزيع كله، ويصير القبض دفعة مقدمة
                # والفاتورة تبقى مفتوحة رغم تحصيلها كاملة.
                from currency.services import sales_invoice_carrying

                remaining_fc, carrying = sales_invoice_carrying(company, invoice, receipt_date)
                if carrying > 0 and remaining_fc > 0:
                    cash = min(carrying, left)
                    fc_part = (remaining_fc * cash / carrying).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                    item = {"invoice": invoice.pk, "amount": cash, "amount_fc": fc_part}
            take = item["amount"]
            auto.append(item)
            left -= take
        allocations = auto if auto and left == 0 else []
        if not allocations:
            return []
    total = Decimal("0")
    seen = set()
    checked = []
    for item in allocations:
        invoice_id = item.get("invoice") or item.get("invoice_id")
        alloc_amount = Decimal(str(item.get("amount") or "0"))
        if invoice_id in seen:
            raise ValueError("فاتورة مكررة في التخصيصات.")
        seen.add(invoice_id)
        if alloc_amount <= 0:
            raise ValueError("مبلغ التخصيص يجب أن يكون أكبر من صفر.")
        try:
            invoice = SalesInvoice.objects.get(pk=invoice_id, company=company)
        except SalesInvoice.DoesNotExist:
            raise ValueError("فاتورة غير موجودة في التخصيصات.")
        if invoice.customer_id != customer.pk:
            raise ValueError(f"الفاتورة {invoice.number} لا تخص العميل {customer.name}.")
        if branch is None or invoice.branch_id != branch.pk:
            raise ValueError(
                f"فرع الفاتورة {invoice.number} لا يطابق فرع الإيصال — لا يُخصَّص تحصيل فرع على فاتورة فرع آخر."
            )
        remaining = invoice_remaining_for_allocation(company, invoice)
        fx = settled_invoice_fx(
            company,
            kind="SALES",
            invoice=invoice,
            cash_amount=alloc_amount,
            settlement_date=receipt_date,
            remaining_base_original=remaining,
            amount_fc=item.get("amount_fc"),
        )
        if fx is None and alloc_amount > remaining:
            if invoice.currency_id and invoice.currency_id != company.currency_id:
                raise ValueError(
                    f"تخصيص {alloc_amount} على الفاتورة {invoice.number} يتجاوز متبقيها ({remaining}). "
                    "لو المبلغ يشمل فرق عملة، أرسل المبلغ الأجنبي المسدد (amount_fc) مع التخصيص "
                    "أو سجّل التحصيل من شاشة الإيصال مع تحديد المبلغ الأجنبي."
                )
            raise ValueError(f"تخصيص {alloc_amount} على الفاتورة {invoice.number} يتجاوز متبقيها ({remaining}).")
        total += alloc_amount
        checked.append((invoice, alloc_amount, fx))
    if manual:
        # توزيع يدوي: الباقي على الحساب جائز، والزيادة عن مبلغ الإيصال
        # مرفوضة كما كانت.
        if total > Decimal(str(amount)):
            raise ValueError(f"مجموع التخصيصات ({total}) أكبر من مبلغ الإيصال ({amount}).")
        return checked
    if total != Decimal(str(amount)) - covered_by_opening:
        raise ValueError(f"مجموع التخصيصات ({total}) يجب أن يساوي مبلغ الإيصال ({amount}).")
    return checked


def customer_receipt_idempotency_payload_hash(
    *,
    branch,
    customer,
    treasury_account,
    amount,
    receipt_date,
    notes="",
    allocations=None,
    manual_allocations=False,
    currency=None,
    amount_fc=None,
    tax_rate=None,
):
    """بصمة الحقول المؤثرة في إيصال العميل، لمقارنة إعادة الإرسال بنفس المفتاح."""

    def _pk(value):
        return getattr(value, "pk", value)

    def _money(value):
        if value is None:
            return None
        try:
            return format(Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP), "f")
        except (InvalidOperation, TypeError, ValueError):
            # البصمة لا تستبدل تحقق الخدمة: اجعل المدخل غير الصحيح قابلاً للبصم
            # ثم دع _validate_allocations يعيده كخطأ طلب واضح.
            return str(value)

    day = receipt_date
    if isinstance(day, str):
        day = datetime.date.fromisoformat(day)
    normalized_allocations = []
    for item in allocations or []:
        invoice = item.get("invoice") or item.get("invoice_id")
        normalized_allocations.append(
            {
                "invoice": _pk(invoice),
                "amount": _money(item.get("amount")),
                "amount_fc": _money(item.get("amount_fc")),
            }
        )
    normalized_allocations.sort(
        key=lambda item: (
            str(item["invoice"]),
            item["amount"] or "",
            item["amount_fc"] or "",
        )
    )
    payload = {
        "branch": _pk(branch),
        "customer": _pk(customer),
        "treasury_account": _pk(treasury_account),
        "amount": _money(amount),
        # قبضان بالمبلغ نفسه وبضريبة مختلفة مستندان مختلفان. تُضاف للمفتاح
        # فقط حين تُرسل النسبة صراحةً، فبصمات الإيصالات القديمة لا تتغير.
        **(({"tax_rate": _money(tax_rate)}) if tax_rate not in (None, "") else {}),
        # بند ٣٨: قبضان بالمبلغ الأساسي نفسه وبعملتين مختلفتين مستندان
        # مختلفان — بلا هذين الحقلين تُقرأ إعادة الإرسال تطابقًا كاذبًا.
        "currency": _pk(currency),
        "amount_fc": _money(amount_fc),
        "receipt_date": day.isoformat() if day else None,
        "notes": (notes or "").strip(),
        "allocations": normalized_allocations,
        "manual_allocations": bool(manual_allocations),
    }
    serialized = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _invoice_effective_tax_rate(invoice) -> Decimal:
    """نسبة الضريبة الفعلية على فاتورة: الضريبة ÷ الصافي × ١٠٠.

    الفاتورة قد تحمل سطورًا بنسب مختلفة؛ المتوسط المرجَّح على إجماليها هو
    أصدق تقدير متاح من الفاتورة نفسها بلا قراءة سطورها.
    """
    total = Decimal(str(invoice.total or 0))
    tax = Decimal(str(invoice.tax_total or 0))
    net = total - tax
    if tax <= 0 or net <= 0:
        return Decimal("0.00")
    return (tax * Decimal("100") / net).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def receipt_advance_tax_rate(company, customer, invoices, *, explicit=None, day=None) -> Decimal:
    """نسبة ضريبة المخرجات على الزائد من إيصال التحصيل — مصدر واحد للقرار.

    الزائد عن الفاتورة دفعة مقدمة لتوريد قادم، فيستحق الضريبة يوم القبض
    (قانون ٦٧/٢٠١٦ م.١ «أداء الثمن كله أو بعضه» وم.٥، ولائحة ٦٦/٢٠١٧
    م.١٠/١: القيمة = المدفوع فعلًا) بنفس نسبة التوريد:

    ١. النسبة المرسلة صراحةً من الشاشة/الـAPI.
    ٢. نسبة الفواتير المخصصة على الإيصال — وعند اختلافها نسبة أكبر مبلغ
       مخصص، فالزائد يخص التوريد الذي دفع العميل أكثره.
    ٣. نسبة آخر فاتورة مرحّلة للعميل — أقرب دليل على نوع توريده.
    ٤. صفر: عميل بلا أي فاتورة ولا نسبة مرسلة لا نستنبط له نسبة من فراغ
       (الشاشة ترسل النسبة عبر tax_rate، وهي المرجع حين تُرسل).

    النسبة العامة للشركة لا تُستخدم افتراضًا: شركة تبيع معفى أو بسعر صفر
    كانت ستُضري سلف كل عميل جديد بـ ١٤٪ بلا سند.

    invoices: قائمة (الفاتورة، المبلغ المخصص) — تُمرَّر من الإيصال نفسه.
    """
    if explicit not in (None, ""):
        rate = Decimal(str(explicit))
        if rate < 0 or rate > 100:
            raise ValueError("نسبة ضريبة الزائد يجب أن تكون بين 0 و 100.")
        return rate.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    rows = [(invoice, Decimal(str(allocated or 0))) for invoice, allocated in (invoices or []) if invoice is not None]
    if rows:
        rows.sort(key=lambda row: row[1], reverse=True)
        return _invoice_effective_tax_rate(rows[0][0])
    last_invoice = (
        SalesInvoice.objects.filter(company=company, customer=customer, status=SalesInvoice.Status.POSTED)
        .order_by("-invoice_date", "-id")
        .first()
    )
    if last_invoice is not None:
        return _invoice_effective_tax_rate(last_invoice)
    return Decimal("0.00")


@transaction.atomic
def record_customer_advance_from_receipt(receipt, amount, *, created_by=None, tax_rate=None, invoices=None):
    """رصيد دائن من إيصال جزئي التخصيص ⇒ دفعة مقدمة حقيقية قابلة للاستهلاك.

    الإيصال دفع الخزينة وائتمن ذمة العميل (1100) بالمبلغ كله؛ الجزء غير
    الموزَّع يبقى رصيدًا دائنًا قاعدًا بلا مستند ولا استهلاك. هنا يُعاد
    تصنيفه إلى دفعة مقدمة (مدين 1100 / دائن 2140) — لا حركة نقدية جديدة —
    فيصير مستندًا يستهلكه ترحيل فاتورة قادمة أو تخصيص يدوي، ويردّه
    الإيصال عند عكسه.

    ضريبة المخرجات (قرار ٢٦ كانون الأول ٢٠٢٦): الزائد «أداء ثمن» لتوريد
    قادم، فتستحق ضريبته يوم القبض كسلفة شاشة الدفعات المقدمة تمامًا. القيد
    هنا إعادة تصنيف لا قبض جديد، فالمبلغ المقبوض شامل للضريبة ويُقسَّم:
    مدين 1100 بالإجمالي، دائن 2140 بالصافي، دائن 2100 بفرق الضريبة — نفس
    حساب create_customer_advance ونفس حساب الضريبة. والمسدَّد على الفواتير
    يُخصم أولًا (الزائد وحده هو محل الضريبة) فلا تُحتسب ضريبة الفاتورة مرتين.
    """
    from accounting.services import post_journal

    amount = Decimal(str(amount)).quantize(CENT)
    if amount <= 0:
        return None
    company = receipt.company
    rate = receipt_advance_tax_rate(company, receipt.customer, invoices, explicit=tax_rate, day=receipt.receipt_date)
    # المقبوض شامل للضريبة: الضريبة = الإجمالي × النسبة ÷ (١٠٠ + النسبة).
    tax_amount = (
        (amount * rate / (Decimal("100") + rate)).quantize(CENT, rounding=ROUND_HALF_UP)
        if rate > 0
        else Decimal("0.00")
    )
    net_amount = amount - tax_amount
    idempotency_key = f"receipt:{receipt.pk}"
    existing = CustomerAdvance.objects.filter(company=company, idempotency_key=idempotency_key).first()
    if existing is not None:
        if (
            existing.source_receipt_id != receipt.pk
            or existing.amount != amount
            or Decimal(str(existing.tax_amount or 0)) != tax_amount
        ):
            raise ValueError("مفتاح دفعة الإيصال مستخدم لبيانات مختلفة.")
        return existing
    advance_account = resolve_tree_account(company, DEFERRED_REVENUE_CODE, None, label="الدفعة المقدمة: ")
    try:
        with transaction.atomic():
            number = _next_number(company, "customer_advance_counter", "ADV")
            advance = CustomerAdvance.objects.create(
                company=company,
                branch=receipt.branch,
                customer=receipt.customer,
                treasury_account=receipt.treasury_account,
                ledger_account=advance_account,
                source_receipt=receipt,
                number=number,
                advance_date=receipt.receipt_date,
                amount=amount,
                tax_rate=rate,
                tax_amount=tax_amount,
                notes=f"رصيد دائن من إيصال التحصيل {receipt.number}",
                created_by=created_by,
                idempotency_key=idempotency_key,
            )
    except IntegrityError:
        # تكرار عاملين للصف نفسه: القيد الفريد يحسم السباق، ثم نعيد السلفة الموجودة.
        existing = CustomerAdvance.objects.filter(company=company, idempotency_key=idempotency_key).first()
        if existing is None:
            raise
        if (
            existing.source_receipt_id != receipt.pk
            or existing.amount != amount
            or Decimal(str(existing.tax_amount or 0)) != tax_amount
        ):
            raise ValueError("مفتاح دفعة الإيصال مستخدم لبيانات مختلفة.")
        return existing
    advance_lines = [
        {"account": customer_control_account(company), "debit": amount, "credit": Decimal("0")},
        {"account": advance_account, "debit": Decimal("0"), "credit": net_amount},
    ]
    if tax_amount > 0:
        # الضريبة المستحقة على المقبوض تدخل 2100 يوم القبض، وتُطفأ لاحقًا
        # بحصة التخصيص مقابل ضريبة الفاتورة فلا تُحتسب مرتين.
        advance_lines.append({"account": vat_account(company), "debit": Decimal("0"), "credit": tax_amount})
    post_journal(
        company=company,
        entry_date=receipt.receipt_date,
        description=f"دفعة مقدمة من العميل {receipt.customer.name} — {number} (من إيصال {receipt.number})",
        lines=advance_lines,
        source_type="customer_advance",
        source_id=str(advance.pk),
        created_by=created_by,
        branch=receipt.branch,
    )
    log_action(
        user=created_by,
        company=company,
        action="create",
        resource_type="customer_advance",
        object_id=advance.pk,
        branch=receipt.branch,
        label=number,
        details={
            "amount": str(amount),
            "tax_rate": str(rate),
            "tax_amount": str(tax_amount),
            "customer": receipt.customer.name,
            "source_receipt": receipt.number,
        },
    )
    return advance


def sales_invoice_settlements(invoice):
    """بماذا سُدِّدت هذه الفاتورة: شيك وارد / سند قبض / دفعة على الفاتورة / دفعة مقدمة.

    كل سطر: المصدر ورقمه وتاريخ السداد الفعلي (تاريخ التحصيل أو تاريخ
    السند، لا تاريخ الفاتورة) والمبلغ. تُستبعد المستندات المعكوسة —
    أثرها المحاسبي ملغًى فلا تسدّد شيئًا.
    """
    from cheques.models import Cheque

    rows = []
    allocations = list(
        ReceiptAllocation.objects.filter(invoice=invoice)
        .exclude(receipt__status=CustomerReceipt.Status.REVERSED)
        .select_related("receipt")
    )
    receipt_ids = [row.receipt_id for row in allocations]
    cheques = {
        cheque.clearance_receipt_id: cheque for cheque in Cheque.objects.filter(clearance_receipt_id__in=receipt_ids)
    }
    for row in allocations:
        receipt = row.receipt
        cheque = cheques.get(receipt.pk)
        if cheque is not None:
            # `cleared_at` مخزَّن UTC؛ `.date()` عليه يعطي تاريخ UTC لا تاريخ
            # القاهرة — شيك حُرِّر بعد منتصف الليل بقليل كان يظهر بتاريخ الأمس
            # في كشف الفاتورة (وكان بيوقع تستات نافذة ١٢–٢ فجرًا كل يوم).
            settled_on = timezone.localtime(cheque.cleared_at).date() if cheque.cleared_at else receipt.receipt_date
            rows.append(
                {
                    "source": "cheque",
                    "source_id": cheque.pk,
                    "number": cheque.cheque_number,
                    "date": str(settled_on),
                    "amount": str(row.amount),
                    "method": "",
                }
            )
            continue
        rows.append(
            {
                "source": "receipt",
                "source_id": receipt.pk,
                "number": receipt.number,
                "date": str(receipt.receipt_date),
                "amount": str(row.amount),
                "method": receipt.treasury_account.kind.lower() if receipt.treasury_account_id else "",
            }
        )
    for payment in invoice.payments.all():
        rows.append(
            {
                "source": "payment",
                "source_id": payment.pk,
                "number": invoice.number or "",
                "date": str(payment.payment_date),
                "amount": str(payment.amount),
                "method": payment.method.lower(),
            }
        )
    for allocation in (
        CustomerAdvanceAllocation.objects.filter(invoice=invoice)
        .exclude(advance__status=CustomerAdvance.Status.REVERSED)
        .select_related("advance")
    ):
        rows.append(
            {
                "source": "advance",
                "source_id": allocation.advance_id,
                "number": allocation.advance.number,
                "date": str(allocation.allocation_date),
                "amount": str(allocation.amount),
                "method": "",
            }
        )
    rows.sort(key=lambda row: (row["date"], row["source_id"]))
    return rows


@transaction.atomic
def create_customer_receipt(
    *,
    company,
    branch,
    customer,
    treasury_account,
    # المبلغ الأساسي اختياري: قبض بعملة أجنبية قد يوصل بمبلغه الأجنبي وسعره
    # وحدهما، والخدمة تشتق الأساسي منهما. (المسلسل بيسيب `amount` برضه.)
    amount=None,
    receipt_date=None,
    notes="",
    allocations=None,
    currency=None,
    exchange_rate=None,
    amount_fc=None,
    created_by=None,
    confirm_negative_treasury=None,
    manual_allocations=False,
    # نسبة ضريبة المخرجات على الزائد (الدفعة المقدمة). غيابها = تُستنبط من
    # الفواتير المخصصة أو من نوع توريد العميل (receipt_advance_tax_rate).
    tax_rate=None,
    idempotency_key="",
    refuse_above_outstanding=False,
) -> CustomerReceipt:
    """إيصال تحصيل: قبض خزينة مقابل ذمم العميل (حساب 1100).

    الزائد عن المستحق يُسجَّل دفعة مقدمة بتنبيه (`excess_warning`) — إلا حين
    يمرّ النداء من تحصيل شيك (`refuse_above_outstanding=True`): الشيك
    يُخصَّص على فواتير محددة، فمبلغ أكبر من إجمالي المستحق ليس دفعة مقدمة بل
    شيك مسجَّل بأكثر مما يُحصَّل، فيبقى الرفض هناك. allocations اختياري:
    [{invoice, amount, amount_fc?}] — تخصيص مخزَّن على فواتير محددة
    (مجموعه يساوي مبلغ الإيصال)؛ بدونه يبقى الإيصال على مستوى
    العميل ويُوزَّع FIFO للعرض فقط كما كان، وبلا فرق عملة محقق لأن
    مزيج الفواتير غير محدد حينها.

    فاتورة أجنبية مخصصة: تُقفل الذمة (1100) بقيمتها الدفترية بعد
    إعادة التقييم، والفرق بين النقد المحصّل والقيمة الدفترية فرق
    عملة محقق (ربح دائن 4710 / خسارة مدين 5710) في القيد نفسه.

    manual_allocations: المستخدم اختار الفواتير بنفسه (أو لم يجد فاتورة)،
    فيجوز أن يقل مجموع التخصيصات عن المبلغ — والباقي يبقى رصيدًا دائنًا
    للعميل (دفعة مقدمة) ولا يُوزَّع FIFO تلقائيًا. وحارس «المبلغ أكبر من
    المستحق» لا يُطبَّق هنا؛ قبض عميل بلا فاتورة مفتوحة يمرّ.
    """
    from treasury.services import post_treasury_transaction

    if amount in (None, "") and amount_fc in (None, ""):
        raise ValueError("المبلغ مطلوب.")
    amount = Decimal(str(amount)) if amount not in (None, "") else Decimal("0")
    # بند ٣٨: عملة القبض — تُحل بسعر يوم القبض، والمبلغ الأساسي يُشتق من
    # المبلغ الأجنبي إن أُرسل وحده، ويُرفض تناقضهما. لا سعر ١:١ بصمت.
    if currency is not None and currency.pk == getattr(company, "currency_id", None):
        currency = None
    if currency is None:
        if exchange_rate not in (None, "") or amount_fc not in (None, ""):
            raise ValueError("حدد عملة القبض قبل سعر الصرف أو المبلغ الأجنبي.")
        exchange_rate = None
        amount_fc = None
    else:
        from currency.services import resolve_rate_for_invoice

        rate_date = receipt_date or clock_today()
        if isinstance(rate_date, str):
            from django.utils.dateparse import parse_date

            rate_date = parse_date(rate_date) or clock_today()
        try:
            _, rate = resolve_rate_for_invoice(company, currency, rate_date, exchange_rate)
        except ValueError as exc:
            raise ValueError(str(exc)) from exc
        exchange_rate = rate
        if amount_fc in (None, ""):
            amount_fc = (amount / rate).quantize(CENT, rounding=ROUND_HALF_UP) if amount else None
        else:
            amount_fc = Decimal(str(amount_fc)).quantize(CENT, rounding=ROUND_HALF_UP)
            derived = (amount_fc * rate).quantize(CENT, rounding=ROUND_HALF_UP)
            if amount <= 0:
                amount = derived
            elif derived != amount:
                raise ValueError(
                    f"المبلغ الأجنبي ({amount_fc}) × سعر الصرف ({rate}) = {derived} "
                    f"ولا يساوي المبلغ ({amount}) — صحّح أحدهما."
                )
    if amount <= 0:
        raise ValueError("المبلغ يجب أن يكون أكبر من صفر.")
    # فرع الإيصال يجب أن يتبع الشركة نفسها — خزينة مشتركة بلا فرع
    # لا تحجب فرعًا من شركة أخرى، فالفحص صريح هنا لا عبر الخزينة.
    if branch is not None and branch.company_id != company.pk:
        raise ValueError("فرع الإيصال لا يتبع هذه الشركة — اختر فرعًا من فروعها.")
    if branch is not None and treasury_account.branch_id is not None and branch.pk != treasury_account.branch_id:
        raise ValueError("فرع الإيصال لا يطابق فرع حساب الخزينة — اختر خزينة من نفس الفرع.")
    # RISK-011: قفل صف العميل — تحصيلان متزامنان يتسلسلان والثاني
    # يرى المستحق بعد الأول فيُرفض ما يتجاوز المتبقي.
    from partners.models import Customer as _Customer

    customer = _Customer.objects.select_for_update().get(pk=customer.pk)
    if customer.company_id != company.pk:
        raise ValueError("العميل لا يتبع هذه الشركة — لا يمكن تسجيل تحصيل له عليها.")
    idempotency_key = (idempotency_key or "").strip()
    idempotency_payload_hash = ""
    if idempotency_key:
        idempotency_payload_hash = customer_receipt_idempotency_payload_hash(
            branch=branch,
            customer=customer,
            treasury_account=treasury_account,
            amount=amount,
            receipt_date=receipt_date,
            notes=notes,
            allocations=allocations,
            manual_allocations=manual_allocations,
            currency=currency,
            amount_fc=amount_fc,
            tax_rate=tax_rate,
        )
        existing = CustomerReceipt.objects.filter(company=company, idempotency_key=idempotency_key).first()
        if existing is not None:
            if existing.idempotency_payload_hash != idempotency_payload_hash:
                raise ValueError("مفتاح عدم التكرار مستخدم لإيصال ببيانات مختلفة.")
            existing._idempotent_replay = True
            return existing
    receipt_date = receipt_date or clock_today()
    checked_allocations = _validate_allocations(
        company, branch, customer, allocations, amount, receipt_date=receipt_date, manual=manual_allocations
    )
    settled_total = sum(
        (fx["settled_original_base"] if fx else alloc for _inv, alloc, fx in checked_allocations),
        Decimal("0"),
    )
    outstanding = customer_outstanding(company, customer)
    # حارس «لا تحصيل بلا دين» يخصّ التوزيع التلقائي وحده: مع توزيع يدوي
    # (أو عميل لا مستحق عليه أصلًا) يمرّ القبض والباقي يبقى رصيدًا دائنًا
    # — دفعة مقدمة تُستهلك في أول فاتورة. رفض قبض استلمه المستخدم فعليًا
    # يوقفه عن الشغل، والمال لا يختفي من الواقع لأنه مرفوض في البرنامج.
    excess_warning = ""
    excess_to_advance = Decimal("0")
    if not manual_allocations and outstanding > 0:
        guard_amount = settled_total if checked_allocations else amount
        if guard_amount > outstanding:
            if refuse_above_outstanding:
                # تحصيل شيك: الشيك مخصَّص على فواتير، فالمبلغ الأكبر من إجمالي
                # المستحق خطأ تسجيل لا دفعة مقدمة — الرفض هنا هو الحارس القديم
                # نفسه (نفس النص الذي تعتمد عليه الرسائل والتستات).
                raise ValueError(
                    f"المبلغ ({amount}) أكبر من المستحق على العميل ({outstanding}). "
                    f"المتبقي {outstanding} — لو دفعة مقدمة سجّلها من شاشة الدفعات المقدمة."
                )
            # قرار ٢٥ كانون الأول ٢٠٢٦ (بعد قرار ١٩ كانون الأول: «العميل دفع
            # ومفيش فاتورة. لا توقفنى»): لا نردّ نقدًا استلمه المستخدم فعلًا.
            # الزائد عن المستحق يُسجَّل رصيدًا لصالح العميل (دفعة مقدمة)
            # ويُستهلك في أول فاتورة، ويُعاد تنبيه صريح بالمبلغ الزائد بدل
            # رفض يترك المال خارج البرنامج.
            # الزائد عن المستحق لا يزيد عن الجزء **غير الموزَّع** من الإيصال:
            # إيصال موزَّع بالكامل على فواتير لا يولّد سلفة، ولو كان العميل
            # يحمل سلفة قائمة. المقارنة كانت بصافي المستحق (بعد خصم السلف
            # القائمة)، فإيصال 6,000 على فاتورة 6,000 لعميل عنده سلفة 500
            # سجّل سلفة 500 جديدة: 1100 يبقى فيه 500 مدين بلا فاتورة، و2140
            # يتضاعف. السلفة القائمة تبقى كما هي وتُستهلك بمسار
            # recognized_amount وحده (قرار أحمد، ٢٧ ديسمبر ٢٠٢٦).
            allocated_so_far = sum((alloc for _inv, alloc, _fx in checked_allocations), Decimal("0"))
            unallocated_now = amount - allocated_so_far
            excess = (guard_amount - outstanding).quantize(CENT, rounding=ROUND_HALF_UP)
            if unallocated_now <= 0:
                excess = Decimal("0")
            else:
                excess = min(excess, unallocated_now.quantize(CENT, rounding=ROUND_HALF_UP))
            excess_to_advance = excess
            # التحذير يتبنى لما فيه زيادة فعلية فقط: إيصال موزَّع بالكامل
            # لعميل عنده سلفة قائمة يطلع فيه `excess` صفرًا بعد الحد، فلا
            # رسالة «زيادة بصفر» تعد بسلفة لن تُسجَّل — الرسالة تُحفظ على
            # الإيصال وتظهر للمستخدم.
            excess_warning = (
                f"المبلغ يزيد عن المستحق على العميل ({outstanding}) بـ {excess} — "
                "سيُسجَّل الزائد دفعة مقدمة للعميل ويُستهلك في أول فاتورة."
                if excess > 0
                else ""
            )
    # بند ورقة القرار ٧: قبض بلا أي تخصيص كان يدخل دفعة مقدمة بصمت — لا
    # تخصيص مخزَّن ولا تنبيه، فيظن المستخدم أنه سدّد فواتير. التحذير صريح
    # ولا يرفض: النقد استُلم فعلًا، والمبلغ كله يبقى على حساب العميل (2140)
    # ويُستهلك في أول فاتورة.
    if not excess_warning and not checked_allocations and amount > 0:
        excess_warning = (
            f"الإيصال غير مخصَّص على أي فاتورة — المبلغ كله ({amount}) يُسجَّل دفعة مقدمة "
            "للعميل ويُستهلك في أول فاتورة. لو المقصود سداد فواتير قائمة، خصّصها قبل الحفظ."
        )
    counterpart_lines = None
    settled_carrying = None
    if checked_allocations:
        # BUG-046: نظير دفعة المورّد — القيمة الدفترية المحصلة تُحفظ مع
        # الإيصال ليخصمها كشف العميل عند غياب رابط القيد.
        settled_carrying = settled_total
    if any(fx for _inv, _alloc, fx in checked_allocations):
        carrying_total = sum(
            (fx["carrying_settled"] if fx else alloc for _inv, alloc, fx in checked_allocations),
            Decimal("0"),
        )
        settled_carrying = carrying_total
        gains = sum(
            (fx["realized_signed"] for _inv, _alloc, fx in checked_allocations if fx and fx["realized_signed"] > 0),
            Decimal("0"),
        )
        losses = sum(
            (-fx["realized_signed"] for _inv, _alloc, fx in checked_allocations if fx and fx["realized_signed"] < 0),
            Decimal("0"),
        )
        counterpart_lines = [
            {"account": customer_control_account(company), "debit": Decimal("0"), "credit": carrying_total}
        ]
        if gains > 0:
            counterpart_lines.append(
                {"account": linked_account(company, "realized_fx_gain_account"), "debit": Decimal("0"), "credit": gains}
            )
        if losses > 0:
            counterpart_lines.append(
                {
                    "account": linked_account(company, "realized_fx_loss_account"),
                    "debit": losses,
                    "credit": Decimal("0"),
                }
            )
    # سند القبض مستند إصدار: تاريخه لا يسبق آخر سند مُرقَّم.
    # الجزء غير المحقق الذي خرج مع هذا التحصيل يُنقل إلى المحقق (ذمة مدينة:
    # زيادة القيمة الدفترية عن الأصل ربح).
    _settled_unrealized = Decimal("0")
    for _inv, _alloc_amount, fx in checked_allocations:
        if fx and fx.get("carrying_settled") is not None and fx.get("settled_original_base") is not None:
            _settled_unrealized += fx["carrying_settled"] - fx["settled_original_base"]
    assert_not_before_last_numbered(company, CustomerReceipt, "receipt_date", receipt_date, label="سند القبض")
    number = _next_number(company, "receipt_counter", "RCPT")
    txn = post_treasury_transaction(
        company=company,
        treasury_account=treasury_account,
        kind="RECEIPT",
        amount=amount,
        transaction_date=receipt_date,
        description=f"تحصيل من العميل {customer.name} — {number}",
        counterpart_account=customer_control_account(company),
        counterpart_lines=counterpart_lines,
        created_by=created_by,
        confirm_negative_treasury=confirm_negative_treasury,
        # بلا branch: قيد حركة الخزينة يتبع فرع حساب الخزينة نفسه (سلوك
        # post_treasury_transaction في كل الموديولات)؛ الإيصال وحده يأخذ
        # فرع الشيك. تمرير فرع الإيصال هنا كان ينقل قيد بنك مشترك بلا فرع
        # إلى فرع الشيك ويخالف عزل القيود حسب الحساب.
    )
    if _settled_unrealized != 0:
        from currency.services import reclassify_settled_unrealized_fx

        reclassify_settled_unrealized_fx(
            company=company,
            unrealized=_settled_unrealized,
            entry_date=receipt_date,
            settlement_entry=txn.journal_entry,
            user=created_by,
            branch=branch,
            label="تحصيل عميل",
        )
    receipt = CustomerReceipt.objects.create(
        company=company,
        branch=branch,
        customer=customer,
        treasury_account=treasury_account,
        treasury_transaction=txn,
        number=number,
        receipt_date=receipt_date,
        amount=amount,
        currency=currency,
        exchange_rate=exchange_rate,
        amount_fc=amount_fc,
        settled_base=settled_total if checked_allocations else None,
        settled_carrying=settled_carrying,
        notes=notes,
        created_by=created_by,
        idempotency_key=idempotency_key,
        idempotency_payload_hash=idempotency_payload_hash,
    )
    # الجزء غير الموزَّع (توزيع يدوي) يصير دفعة مقدمة مستندية لا رقمًا قاعدًا.
    allocated_total = sum((alloc for _inv, alloc, _fx in checked_allocations), Decimal("0"))
    unallocated = amount - allocated_total
    # الجزء غير الموزَّع يصير دفعة مقدمة مستندية في حالتين: توزيع يدوي
    # تركه المستخدم بلا فواتير، أو إيصال بلا أي فاتورة مفتوحة على العميل
    # (الشاشة ترسل manual_allocations=false حين لا تجد فاتورة تختارها).
    # الحالة الثانية كانت تسجّل المبلغ دائنًا على 1100 بلا مستند: العميل
    # يظهر مدينًا وهو دافع، ولا دفعة مقدمة تُخصم على أول فاتورة.
    # إيصال بتوزيع تلقائي (FIFO) على فواتير قائمة لا يُنشئ دفعة مقدمة،
    # وإلا صار المبلغ مخصومًا مرتين: مرة بالعرض FIFO ومرة بالاستهلاك.
    # الزائد عن المستحق ليس رصيدًا سالبًا على 1100: يُعاد تصنيفه دفعة مقدمة
    # مستندية (مدين 1100 / دائن 2140) تُستهلك في أول فاتورة قادمة، فيبقى حساب
    # العملاء معبّرًا عن الذمم وحدها وحساب السلف عن السلف.
    if excess_to_advance > 0:
        record_customer_advance_from_receipt(
            receipt,
            excess_to_advance,
            created_by=created_by,
            tax_rate=tax_rate,
            invoices=[(inv, alloc) for inv, alloc, _fx in checked_allocations],
        )
    elif unallocated > 0 and (manual_allocations or (not checked_allocations and outstanding <= 0)):
        record_customer_advance_from_receipt(
            receipt,
            unallocated,
            created_by=created_by,
            tax_rate=tax_rate,
            invoices=[(inv, alloc) for inv, alloc, _fx in checked_allocations],
        )
    for invoice, alloc_amount, fx in checked_allocations:
        ReceiptAllocation.objects.create(
            receipt=receipt,
            invoice=invoice,
            amount=alloc_amount,
            amount_fc=fx["fc_settled"] if fx else None,
            settled_base=fx["settled_original_base"] if fx else None,
            carrying_settled=fx["carrying_settled"] if fx else None,
        )
    # التحصيل حركة نقدية على ذمة العميل: من قبض، وبأي مبلغ، وعلى أي فواتير.
    log_action(
        user=created_by,
        company=company,
        action="create",
        resource_type="customer_receipt",
        object_id=receipt.pk,
        branch=getattr(receipt, "branch", None),
        label=receipt.number,
        details={
            "amount": str(receipt.amount),
            "customer": customer.pk,
            "customer_name": customer.name,
            "branch": branch.pk if branch is not None else None,
            "treasury_account": treasury_account.pk,
            "treasury_transaction": txn.pk,
            "allocations": [
                {"invoice": inv.pk, "invoice_number": inv.number, "amount": str(alloc)}
                for inv, alloc, _fx in checked_allocations
            ],
            **({"excess_advance_warning": excess_warning} if excess_warning else {}),
        },
    )
    # التنبيه يُعاد مع المستند في الرد نفسه (الشاشة تعرضه)، ولا يُحفظ حقلًا:
    # إيصال قُبض فعلًا لا يصير مستندًا مختلفًا لأن الزائد صار مقدمة.
    receipt.warning_ar = excess_warning
    return receipt


# ---------------------------------------------------------------------------
# تحويلات وتسويات المخزون
# ---------------------------------------------------------------------------


def _post_transfer_journal(
    transfer, total, entry_date, created_by=None, rounding_difference=Decimal("0"), entries=None
):
    """قيد نقل رصيد المخزون بين الفرعين بقيمة بند التحويل.

    محرك التكلفة ينقل الكمية والطبقات فعليًا، لكن شراء الفرع
    المرسل قيّد المخزون على فرعه وبيع المستلم يقيّد تكلفته على
    فرعه — فبلا هذا القيد يصير رصيد المخزون للفرع المستلم سالبًا
    وميزان كل فرع غير متوازن. داخل الفرع نفسه لا قيد.
    عكس القيد العام ينسخ فرع كل بند فيلغي الأثر بالفرعين.

    entries: [(منتج، قيمة)] — تُجمّع على حساب مخزون كل صنف
    (منتج > فئة > 1200). غيابها يعني حساب المخزون الافتراضي وحده.
    """
    total = Decimal(total).quantize(CENT, rounding=ROUND_HALF_UP)
    if transfer.from_branch_id == transfer.to_branch_id or total <= 0:
        return None
    resolver = ProductAccountResolver(transfer.company)
    inventory_lines = []
    rounding_account = None
    if entries:
        # مجموع الحصص = total بالضبط؛ أي فرق قرش يُحمَّل على أكبر بند.
        shares = distribute_total([value for _product, value in entries], total)
        priced = [(product, share) for (product, _value), share in zip(entries, shares)]
        inventory_lines.extend(
            resolver.lines(priced, field="inventory_account", side="debit", branch=transfer.to_branch)
        )
        inventory_lines.extend(
            resolver.lines(priced, field="inventory_account", side="credit", branch=transfer.from_branch)
        )
        biggest = max(priced, key=lambda item: item[1])[0] if priced else None
        if biggest is not None:
            rounding_account = resolver.account(biggest, "inventory_account")
    if not inventory_lines:
        account = inventory_account(transfer.company)
        inventory_lines = [
            {"account": account, "branch": transfer.to_branch, "debit": total, "credit": Decimal("0")},
            {"account": account, "branch": transfer.from_branch, "debit": Decimal("0"), "credit": total},
        ]
        rounding_account = account
    # حساب جاري بين الفروع: يقفل دورة الفرعين. الفرع المرسل: دائن مخزون
    # (خرج المخزون) / مدين 1900 (مستحق على الفرع المستلم)؛ والمستلم:
    # مدين مخزون / دائن 1900. على مستوى الشركة 1900 = صفر، وعلى مستوى
    # كل فرع ميزانيته متوازنة.
    clearing = inter_branch_clearing_account(transfer.company)
    return post_journal(
        company=transfer.company,
        entry_date=entry_date,
        description=f"تحويل مخزون {transfer.number} من {transfer.from_branch.name} إلى {transfer.to_branch.name}",
        source_type="stock_transfer",
        source_id=transfer.number,
        lines=_transfer_journal_lines(
            transfer,
            inventory_lines,
            clearing,
            total,
            Decimal(str(rounding_difference)).quantize(CENT, rounding=ROUND_HALF_UP),
            rounding_account,
        ),
        created_by=created_by,
    )


def _transfer_journal_lines(transfer, inventory_lines, clearing, total, rounding_difference, rounding_account=None):
    """بنود قيد التحويل — مع سطر صريح لفرق تقريب التكلفة إن وُجد.

    فرق التقريب (كسر قرش بين قيمة الطبقات المصروفة والقيمة المرحّلة
    بالقرش) يُرحَّل على 5100 فروق تكلفة في فرع المصدر، فيطابق حساب
    المخزون قيمة المخزون الفعلية بدل أن يبقى الفرق معلّقًا بلا حساب.
    """
    lines = list(inventory_lines) + [
        {"account": clearing, "branch": transfer.to_branch, "debit": Decimal("0"), "credit": total},
        {"account": clearing, "branch": transfer.from_branch, "debit": total, "credit": Decimal("0")},
    ]
    if rounding_difference != 0:
        account = rounding_account or inventory_account(transfer.company)
        variance = price_variance_account(transfer.company)
        if rounding_difference > 0:
            lines.append(
                {
                    "account": variance,
                    "branch": transfer.from_branch,
                    "debit": rounding_difference,
                    "credit": Decimal("0"),
                }
            )
            lines.append(
                {
                    "account": account,
                    "branch": transfer.from_branch,
                    "debit": Decimal("0"),
                    "credit": rounding_difference,
                }
            )
        else:
            amount = -rounding_difference
            lines.append({"account": variance, "branch": transfer.from_branch, "debit": Decimal("0"), "credit": amount})
            lines.append({"account": account, "branch": transfer.from_branch, "debit": amount, "credit": Decimal("0")})
    return lines


@transaction.atomic
def post_stock_transfer(
    transfer: StockTransfer,
    *,
    created_by=None,
    from_warehouse=None,
    to_warehouse=None,
    line_layer_ids=None,
    extra_inventory=None,
) -> StockTransfer:
    """ترحيل تحويل مخزون: نقل الكمية والتكلفة بين الفرعين مع قيد 1200.

    from_warehouse/to_warehouse (اختياريان): مخزنا المصدر والوجهة —
    المفقود يُحلّ إلى الافتراضي لكل فرع. نفس الفرع مسموح فقط
    بمخزنين مختلفين (انظر محرك التكلفة).

    line_layer_ids: {معرّف بند العكس: [معرّفات طبقات]} — مسار عكس
    التحويل: كل بند يُستهلك من طبقات التحويل الأصلية بعينها (التي
    أنشأها الأصل في الوجهة) لا من أقدم طبقة في مخزن الوجهة. بلا هذا
    الدليل كان العكس يستهلك طبقة أقدم بتكلفة أخرى (٨٠ بدل ١٠٠)، فترجع
    الكمية صح والقيمة غلط.
    extra_inventory: (القيمة، [(منتج، قيمة)]، فرق التقريب) لحركة رجعت
    بالقيد نفسه قبل الترحيل (عجز التحويل من المخزن العابر) — تُضاف إلى
    مجموع القيد وبنوده فيبقى للمستند قيد واحد.
    """
    # قفل صف التحويل قبل فحص الحالة: ترحيلان متزامنان يتسلسلان،
    # والثاني يرى الحالة بعد الأول فيُرفض.
    locked = StockTransfer.objects.select_for_update().get(pk=transfer.pk)
    transfer.__dict__.update(locked.__dict__)
    transfer._state.fields_cache.clear()
    if transfer.status != StockTransfer.Status.DRAFT:
        raise ValueError("لا يمكن ترحيل تحويل ليس مسودة.")
    # مخزنا المستند المحفوظان إن لم يُمرَّرا صراحةً.
    if from_warehouse is None:
        from_warehouse = transfer.from_warehouse
    if to_warehouse is None:
        to_warehouse = transfer.to_warehouse
    # مخزن صريح من شركة/فرع آخر يُرفض قبل أي حركة — لا افتراضي صامت.
    for warehouse, branch, label in (
        (from_warehouse, transfer.from_branch, "مخزن المصدر"),
        (to_warehouse, transfer.to_branch, "مخزن الوجهة"),
    ):
        if warehouse is not None and (warehouse.company_id != transfer.company_id or warehouse.branch_id != branch.pk):
            raise ValueError(f"{label} لا ينتمي إلى شركة التحويل وفرعه.")
    if transfer.from_branch_id == transfer.to_branch_id:
        from warehouses.services import resolve_warehouse

        src = resolve_warehouse(transfer.company, transfer.from_branch, from_warehouse)
        dst = resolve_warehouse(transfer.company, transfer.to_branch, to_warehouse)
        if (src is None and dst is None) or (src is not None and dst is not None and src.pk == dst.pk):
            raise ValueError("فرع المصدر والوجهة هما نفس الفرع.")
    assert_not_before_last_numbered(
        transfer.company,
        StockTransfer,
        "transfer_date",
        transfer.transfer_date,
        label="تحويل المخزون",
        exclude_pk=transfer.pk,
    )
    assign_number(transfer, "transfer_counter", "TRF")
    lines = list(transfer.lines.select_related("product").all())
    if not lines:
        raise ValueError("التحويل بلا بنود.")
    for line in lines:
        if line.product.company_id != transfer.company_id:
            raise ValueError(f"المنتج {line.product.name} لا ينتمي إلى شركة التحويل.")
        if line.product.tracking_mode == Product.TrackingMode.SERIAL:
            _validate_transfer_serials(line)
    # قيد 1200 واحد لكل التحويل بعد اللوب: قيد لكل بند بنفس
    # source_id كان يولّد عدة قيود لنفس المستند (و.get() بيرمي
    # MultipleObjectsReturned، والعكس لازم يلمّها كلها).
    total_all = Decimal("0")
    rounding_total = Decimal("0")
    transfer_entries = []
    for line in lines:
        # تشغيلة البند: تُستهلك طبقاتها بتكلفتها وتُوسم طبقات الوجهة بها.
        transfer_batch = None
        dest_batch = None
        if line.product.tracking_mode == Product.TrackingMode.BATCH and line.batch_id:
            transfer_batch = line.batch
            if transfer.from_branch_id == transfer.to_branch_id:
                dest_batch = line.batch
            else:
                from .tracking import get_or_create_batch

                dest_batch = get_or_create_batch(
                    company=transfer.company,
                    branch=transfer.to_branch,
                    product=line.product,
                    batch_number=line.batch.batch_number,
                    expiry_date=line.batch.expiry_date,
                )
        transfer_detail = transfer_stock(
            company=transfer.company,
            from_branch=transfer.from_branch,
            to_branch=transfer.to_branch,
            product=line.product,
            quantity=line.quantity,
            source_type="stock_transfer",
            # تاريخ حركة التحويل = تاريخ مستنده (بند ٢، ٢٦ ديسمبر): بلا تمريره
            # كانت الحركات الأربع بلا تاريخ تُقرأ بتاريخ إنشائها، فتقرير مخزن
            # تاريخي يُظهر صفرًا ولو كان التحويل قديمًا.
            movement_date=transfer.transfer_date,
            source_id=transfer.number,
            created_by=created_by,
            from_warehouse=from_warehouse,
            to_warehouse=to_warehouse,
            batch=transfer_batch,
            to_batch=dest_batch,
            detail=True,
            from_layer_ids=(line_layer_ids or {}).get(line.pk),
        )
        total = transfer_detail["total"]
        rounding_total += transfer_detail["rounding_difference"]
        total_all += total
        transfer_entries.append((line.product, total))
        # نقل التشغيلة/السيريال مع الكمية — التشغيلة المحددة أو
        # بأقدم صلاحية أولًا؛ والسيريال إلزامي لمنتج متتبع به.
        from .tracking import consume_batch_fifo, move_serials

        tracking = line.product.tracking_mode
        if tracking == Product.TrackingMode.BATCH:
            if line.batch_id:
                from .tracking import consume_batch

                consume_batch(
                    line.batch,
                    line.quantity,
                    product=line.product,
                    branch=transfer.from_branch,
                    company=transfer.company,
                )
                from .tracking import receive_batch

                receive_batch(
                    company=transfer.company,
                    branch=transfer.to_branch,
                    product=line.product,
                    batch_number=line.batch.batch_number,
                    expiry_date=line.batch.expiry_date,
                    quantity=line.quantity,
                    unit_cost=line.batch.unit_cost,
                )
            else:
                consumed = consume_batch_fifo(
                    company=transfer.company, branch=transfer.from_branch, product=line.product, quantity=line.quantity
                )
                for batch, qty in consumed:
                    from .tracking import receive_batch

                    receive_batch(
                        company=transfer.company,
                        branch=transfer.to_branch,
                        product=line.product,
                        batch_number=batch.batch_number,
                        expiry_date=batch.expiry_date,
                        quantity=qty,
                        unit_cost=batch.unit_cost,
                    )
        elif tracking == Product.TrackingMode.SERIAL:
            move_serials(
                to_branch=transfer.to_branch,
                from_branch=transfer.from_branch,
                serial_numbers=list(line.serial_numbers or []),
                company=transfer.company,
                product=line.product,
            )
        line.unit_cost = (
            (total / line.quantity).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
            if line.quantity
            else Decimal("0")
        )
        # خطوة واحدة: المشحون هو المستلم فورًا.
        line.shipped_quantity = line.quantity
        line.received_quantity = line.quantity
        line.save(update_fields=["unit_cost", "shipped_quantity", "received_quantity"])
    if extra_inventory:
        extra_total, extra_entries, extra_rounding = extra_inventory
        total_all += Decimal(str(extra_total))
        rounding_total += Decimal(str(extra_rounding))
        transfer_entries.extend(extra_entries)
    _post_transfer_journal(
        transfer,
        total_all,
        transfer.transfer_date,
        created_by,
        rounding_difference=rounding_total,
        entries=transfer_entries,
    )
    transfer.status = StockTransfer.Status.POSTED
    transfer.save(update_fields=["number", "status"])
    # مسار الخطوة الواحدة كان يمرّ بلا أثر (الشحن والاستلام فقط كان
    # لهما سجل) — الحدث هنا بنفس شكل سجل الشحن.
    log_action(
        user=created_by,
        company=transfer.company,
        action="post",
        resource_type="stock_transfer",
        object_id=transfer.pk,
        branch=getattr(transfer, "branch", None),
        label=display_number(transfer),
        details={"to_branch": transfer.to_branch.name, "status": transfer.status},
    )
    return transfer


def _batch_warehouse_quantities(*, company, branch, product, batch):
    """كميات تشغيلة في كل مخزن بفرعها — من طبقات التكلفة الموسومة بها.

    ProductBatch مربوطة بالفرع لا بالمخزن، فمخزن التشغيلة الفعلي
    يُقرأ من طبقاتها لا من المخزن الافتراضي للفرع. تعيد
    [(warehouse_id, qty)] تنازليًا بالكمية ثم المعرّف (حتمي)، وNone
    للمخزن تعني الصف القديم بلا مخزن.
    """
    rows = (
        StockCostLayer.objects.filter(
            company=company,
            branch=branch,
            product=product,
            batch=batch,
            quantity__gt=0,
        )
        .values("warehouse_id")
        .annotate(total=models_Sum("quantity"))
        .order_by("warehouse_id")
    )
    parts = [(row["warehouse_id"], row["total"]) for row in rows]
    parts.sort(key=lambda row: (-row[1], row[0] if row[0] is not None else -1))
    return parts


def _warehouse_id_or_none(warehouse_arg):
    """معرّف المخزن من وسيط قد يكون كائنًا أو معرّفًا أو _NO_WAREHOUSE."""
    if warehouse_arg is None or warehouse_arg is _NO_WAREHOUSE:
        return None
    return getattr(warehouse_arg, "pk", warehouse_arg)


def _shortage_kind(adjustment):
    """نوع حركة العجز: تلف مصنّف أم عجز جرد/تسوية.

    تسوية نوعها DAMAGE عجزها تلف بضاعة، فيُوسم بذلك في دفتر الحركة
    وتقارير التلف. أي نوع آخر يبقى ADJUSTMENT_LOSS كما كان — لا
    يتغيّر سلوك الجرد والتسوية اليدوية.
    """
    if adjustment.kind == StockAdjustment.Kind.DAMAGE:
        return StockMovement.Kind.DAMAGE
    return StockMovement.Kind.ADJUSTMENT_LOSS


def _consume_batch_shortage(*, adjustment, line, batch, parts, quantity, created_by=None, location=None):
    """عجز تشغيلة موزَّعة على أكثر من مخزن: يخصم من مخازن التشغيلة
    نفسها بنسبة كمياتها (أكبر البواقي) لا من المخزن الافتراضي.

    كل جزء يُصرف من طبقات التشغيلة في مخزنه وبتكلفة وحدتها؛
    والرفض فقط إن لم تكفِ كمية التشغيلة في أي مخزن.
    """
    available = sum((qty for _, qty in parts), Decimal("0"))
    if available < quantity:
        raise ValueError(
            f"رصيد التشغيلة {batch.batch_number} من {line.product.name} لا يكفي للعجز "
            f"({quantity}) — المتاح {available}."
        )
    total_cost = Decimal("0")
    breakdown: list[dict] = []
    for warehouse_id, take in allocate_by_ratio(quantity, parts):
        warehouse_arg = _NO_WAREHOUSE if warehouse_id is None else warehouse_id
        if batch.unit_cost > 0:
            cost = consume_stock_at_cost(
                company=adjustment.company,
                branch=adjustment.branch,
                product=line.product,
                quantity=take,
                unit_cost=batch.unit_cost,
                kind=_shortage_kind(adjustment),
                source_type="stock_adjustment",
                source_id=adjustment.number,
                created_by=created_by,
                warehouse=warehouse_arg,
                location=location,
                allow_inactive_warehouse=True,
                batch=batch,
                entry_date=adjustment.adjustment_date,
                movement_date=adjustment.adjustment_date,
            )
            # صرف بتكلفة تشغيلة معروفة: الشريحة تُحفظ بالتكلفة والمخزن
            # نفسهما (بلا طبقة أصلية) فيُرجعها العكس بنفس القيمة.
            breakdown.append(
                {
                    "layer_id": None,
                    "warehouse_id": _warehouse_id_or_none(warehouse_arg),
                    "quantity": str(take),
                    "unit_cost": str(batch.unit_cost),
                }
            )
        else:
            cost, chunks = consume_stock_detail(
                company=adjustment.company,
                branch=adjustment.branch,
                product=line.product,
                quantity=take,
                kind=_shortage_kind(adjustment),
                source_type="stock_adjustment",
                source_id=adjustment.number,
                created_by=created_by,
                warehouse=warehouse_arg,
                location=location,
                allow_inactive_warehouse=True,
                batch=batch,
                movement_date=adjustment.adjustment_date,
            )
            breakdown.extend(chunks)
        total_cost += cost
    return total_cost, breakdown


def _consume_branch_shortage(*, adjustment, line, quantity, created_by=None):
    """سياسة توزيع عجز جرد/تسوية على مستوى الفرع (بلا مخزن محدد).

    الجرد على مستوى الفرع: العجز يُخصم من أرصدة مخازن الفرع لا من
    المخزن الافتراضي وحده — الافتراضي أولًا حتى رصيده (حفاظًا على
    السلوك القائم حين يكفي)، ثم باقي المخازن تنازليًا حسب الرصيد
    ثم معرّف المخزن (حتمي وموثق)، وكل جزء بتكلفة مخزنه (طبقاته/
    متوسطه). الصف القديم بلا مخزن يُعامل كرصيد فرع ويُخصم منه
    بعينه. يُرفض إن لم يكفِ إجمالي الفرع.
    """
    rows = list(
        Stock.objects.select_for_update(of=("self",))
        .filter(company=adjustment.company, branch=adjustment.branch, product=line.product, quantity__gt=0)
        .select_related("warehouse")
        .order_by("pk")
    )
    total_available = sum((row.quantity for row in rows), Decimal("0"))
    if total_available < quantity:
        raise ValueError(f"رصيد الفرع من {line.product.name} لا يكفي للعجز ({quantity}) — المتاح {total_available}.")
    rows.sort(
        key=lambda row: (
            0 if (row.warehouse_id is not None and row.warehouse.is_default) else 1,
            -row.quantity,
            row.warehouse_id if row.warehouse_id is not None else 0,
        )
    )
    remaining = quantity
    total_cost = Decimal("0")
    breakdown: list[dict] = []
    for row in rows:
        if remaining <= 0:
            break
        take = min(row.quantity, remaining)
        cost, chunks = consume_stock_detail(
            company=adjustment.company,
            branch=adjustment.branch,
            product=line.product,
            quantity=take,
            kind=_shortage_kind(adjustment),
            source_type="stock_adjustment",
            source_id=adjustment.number,
            created_by=created_by,
            warehouse=row.warehouse if row.warehouse_id is not None else _NO_WAREHOUSE,
            # تصحيح جرد لا حركة تشغيلية: رصيد مخزن عُطِّل بعد الاستلام
            # يجب أن يقبل خصم العجز وإلا تعذّر اعتماد الجرد.
            allow_inactive_warehouse=True,
            # تاريخ التسوية لا تاريخ الترحيل: جرد ٣١ ديسمبر يُرحَّل في
            # يناير تبقى حركاته في ديسمبر مع قيده.
            movement_date=adjustment.adjustment_date,
        )
        total_cost += cost
        breakdown.extend(chunks)
        remaining -= take
    return total_cost, breakdown


@transaction.atomic
def create_opening_stock(
    *,
    company,
    branch,
    product,
    quantity,
    unit_cost,
    opening_date,
    warehouse=None,
    notes="",
    created_by=None,
    batch_number="",
    expiry_date=None,
    serial_numbers=None,
):
    """افتتاح مخزون ذري: رصيد + حركة OPENING + طبقة/متوسط + قيد 1200/3100."""
    try:
        quantity = Decimal(str(quantity))
        unit_cost = Decimal(str(unit_cost))
    except InvalidOperation:
        raise ValueError("الكمية والتكلفة يجب أن تكونا رقميتين.") from None
    if quantity <= 0:
        raise ValueError("كمية الرصيد الافتتاحي يجب أن تكون أكبر من صفر.")
    if unit_cost < 0:
        raise ValueError("تكلفة الرصيد الافتتاحي لا يمكن أن تكون سالبة.")
    if branch.company_id != company.pk or product.company_id != company.pk:
        raise ValueError("الفرع والمنتج يجب أن ينتميا إلى الشركة نفسها.")
    if product.is_service:
        raise ValueError("لا رصيد افتتاحي لمنتج خدمي.")
    # الفترة تُفحص صراحةً قبل أي أثر مخزون: القيد يُرحّل بس لما القيمة
    # > صفر، وفحص الفترة/الإقرار جوه post_journal — فرصيد بتكلفة صفر
    # كان يكتب حركة مخزون بتاريخ فترة مقفولة أو إقرار مقدَّم بلا فحص.
    from accounting.services import FILED_PERIOD_EXEMPT_SOURCES, _check_period_open

    if "opening_stock" not in FILED_PERIOD_EXEMPT_SOURCES:
        from tax.services import assert_period_not_filed

        assert_period_not_filed(company, opening_date)
    _check_period_open(company, opening_date)
    # منتج متتبع يُفتتح بأثر تتبعه: رصيد بلا تشغيلة/سيريال لا يُباع لاحقًا
    # (البيع يشترط تشغيلة غير منتهية أو سيريال متاح)، فيبقى الرصيد عالقًا.
    serial_numbers = [str(s).strip() for s in (serial_numbers or []) if str(s).strip()]
    if product.tracking_mode == Product.TrackingMode.BATCH:
        if not (batch_number or "").strip():
            raise ValueError(f"المنتج {product.name} متتبع بالتشغيلة — أدخل رقم التشغيلة الافتتاحية.")
    elif product.tracking_mode == Product.TrackingMode.SERIAL:
        if not serial_numbers:
            raise ValueError(f"المنتج {product.name} متتبع بالسيريال — أدخل أرقام سيريال الرصيد الافتتاحي.")
        if Decimal(len(serial_numbers)) != quantity:
            raise ValueError("عدد أرقام السيريال يجب أن يساوي كمية الرصيد الافتتاحي.")
    entry = OpeningStock.objects.create(
        company=company,
        branch=branch,
        warehouse=warehouse,
        product=product,
        quantity=quantity,
        unit_cost=unit_cost,
        opening_date=opening_date,
        notes=notes or "",
        batch_number=(batch_number or "").strip(),
        expiry_date=expiry_date,
        serial_numbers=serial_numbers,
        created_by=created_by,
    )
    opening_batch = None
    if product.tracking_mode == Product.TrackingMode.BATCH:
        from .tracking import get_or_create_batch

        # التشغيلة تُحلّ قبل حركة المخزون حتى تُوسم طبقة الافتتاح بها
        # فتكون تكلفتها من طبقاتها لا من أقدم طبقة لاحقًا.
        opening_batch = get_or_create_batch(
            company=company,
            branch=branch,
            product=product,
            batch_number=entry.batch_number,
            expiry_date=expiry_date,
        )
    result = receive_stock(
        company=company,
        branch=branch,
        product=product,
        quantity=quantity,
        unit_cost=unit_cost,
        kind=StockMovement.Kind.OPENING,
        source_type="opening_stock",
        source_id=entry.pk,
        created_by=created_by,
        warehouse=warehouse,
        batch=opening_batch,
        # الطبقة بتاريخ الافتتاح لا بتاريخ الإدخال: رصيد افتتاحي مؤرخ في
        # الماضي كان يدخل FIFO كأحدث طبقة فيُصرف بعد مشتريات لاحقة أقدم منه،
        # وتكلفة البيع تصبح من الطبقة الخطأ.
        movement_date=opening_date,
    )
    # أثر التتبع بعد نجاح حركة المخزون (نفس المعاملة الذرية): تشغيلة
    # بالكمية والتكلفة، أو سيريالات متاحة بعدد الوحدات.
    if product.tracking_mode == Product.TrackingMode.BATCH:
        from .tracking import receive_batch

        receive_batch(
            company=company,
            branch=branch,
            product=product,
            batch_number=entry.batch_number,
            expiry_date=expiry_date,
            quantity=quantity,
            unit_cost=unit_cost,
            created_by=created_by,
        )
    elif product.tracking_mode == Product.TrackingMode.SERIAL:
        from .tracking import create_serials

        create_serials(
            company=company,
            branch=branch,
            product=product,
            serial_numbers=serial_numbers,
        )
        # طبقة الافتتاح تُوسم بسيريالاتها مثل الاستلام: بلا هذا الوسم كان
        # الرصيد الافتتاحي للسيريالات يدخل FIFO غير الموسم، فبيع سيارة
        # افتتاحية يتصرف بتكلفة أقدم طبقة في الصنف (عيب CAR-1 على الافتتاحي).
        from .costing import bind_received_layers_to_serials

        bind_received_layers_to_serials(
            company=company,
            branch=branch,
            product=product,
            serial_numbers=serial_numbers,
            source_type="opening_stock",
            source_id=str(entry.pk),
            warehouse=warehouse,
        )
        # سيارات ٥: صنف له سجلات سيارات أصلًا = صنف سيارات، فالسيارة
        # الافتتاحية تُنشأ لها سجل Vehicle متاح (حجز/بيع/ربحية من
        # الموديول) بدل سيريال يتيم لا يُباع إلا من شاشة البيع العادية.
        from cartrade.models import Vehicle

        if Vehicle.objects.filter(company=company, product=product).exists():
            for chassis in serial_numbers:
                Vehicle.objects.get_or_create(
                    company=company,
                    chassis_number=chassis,
                    defaults={
                        "branch": branch,
                        "product": product,
                        "make": product.name[:100],
                        "status": Vehicle.Status.AVAILABLE,
                        "created_by": created_by,
                    },
                )
    # المخزن المحلول فعليًا (الافتراضي عند عدم التحديد) من الحركة.
    movement = StockMovement.objects.get(
        company=company, source_type="opening_stock", source_id=str(entry.pk), kind=StockMovement.Kind.OPENING
    )
    entry.warehouse = movement.warehouse
    entry.value = result["inventory_value"]
    if entry.value > 0:
        entry.journal_entry = post_journal(
            company=company,
            entry_date=opening_date,
            description=f"رصيد مخزون افتتاحي {product.name}",
            lines=[
                {
                    "account": ProductAccountResolver(company).account(product, "inventory_account"),
                    "debit": entry.value,
                    "credit": Decimal("0"),
                },
                {"account": get_or_create_account(company, "3100"), "debit": Decimal("0"), "credit": entry.value},
            ],
            source_type="opening_stock",
            source_id=str(entry.pk),
            created_by=created_by,
            branch=branch,
        )
    entry.save(update_fields=["warehouse", "value", "journal_entry"])
    # رصيد افتتاحي يمسّ المخزون وحساب 3100: يُسجَّل بمن أدخله وقيمته.
    log_action(
        user=created_by,
        company=company,
        action="create",
        resource_type="opening_stock",
        object_id=entry.pk,
        branch=getattr(entry, "branch", None),
        label=f"{product.name} — {quantity}"[:120],
        details={
            "product": product.pk,
            "product_name": product.name,
            "branch": branch.pk,
            "warehouse": entry.warehouse_id,
            "quantity": str(quantity),
            "unit_cost": str(unit_cost),
            "value": str(entry.value),
            "journal_entry": entry.journal_entry.number if entry.journal_entry_id else None,
        },
    )
    return entry


@transaction.atomic
def reverse_opening_stock(entry, *, reason, created_by=None, branch=None, entry_date=None):
    """عكس موثق بدل الحذف: حركة عكس + خصم الطبقة/المتوسط + عكس القيد.

    branch: الفرع النشط للطلب (None = كل الفروع) — رصيد فرع آخر مرفوض.
    entry_date: تاريخ حركة العكس وقيده — الصريح، وإلا يوم العكس الفعلي.
    تاريخ الافتتاح الأصلي كان يُستخدم في حركة المخزون وعكس فروق التكلفة
    بينما القيد يُعكس بتاريخ يوم العكس: أثر العكس يقع في فترتين، ويفشل
    العكس كله إذا كانت فترة الافتتاح مقفلة (`post_journal` يرفض الترحيل
    فيها) فيبقى الرصيد الافتتاحي بلا مسار تصحيح.
    """
    assert_document_branch(entry, branch, label="الرصيد الافتتاحي")
    if not (reason or "").strip():
        raise ValueError("سبب عكس الرصيد الافتتاحي مطلوب.")
    locked = OpeningStock.objects.select_for_update().get(pk=entry.pk)
    if locked.status != OpeningStock.Status.POSTED:
        raise ValueError("الرصيد الافتتاحي معكوس أصلًا.")
    # تاريخ العكس لا يسبق تاريخ الافتتاح (نفس قاعدة `reverse_journal`)، وإلا
    # رفض العكس قيدًا مؤرخًا في المستقبل بلا سبب مفهوم للمستخدم.
    reversal_date = entry_date or max(clock_today(), locked.opening_date)
    if isinstance(reversal_date, str):
        try:
            reversal_date = datetime.date.fromisoformat(reversal_date)
        except ValueError as exc:
            raise ValueError("تاريخ عكس الرصيد الافتتاحي غير صحيح.") from exc
    from retail.costing import reverse_cost_variance_journals

    reverse_cost_variance_journals(
        company=locked.company,
        source_type="opening_stock",
        source_id=locked.pk,
        created_by=created_by,
        entry_date=reversal_date,
        reason=reason,
    )
    # تشغيلة الرصيد الافتتاحي: الصرف بتكلفة وحدتها ومن طبقاتها وحدها،
    # وإلا أخذ العكس تكلفة من طبقة تشغيلة أخرى في المخزن نفسه.
    opening_batch = None
    if locked.product.tracking_mode == Product.TrackingMode.BATCH and (locked.batch_number or "").strip():
        opening_batch = ProductBatch.objects.filter(
            company=locked.company,
            branch=locked.branch,
            product=locked.product,
            batch_number=locked.batch_number,
        ).first()
    consume_stock_at_cost(
        company=locked.company,
        branch=locked.branch,
        product=locked.product,
        quantity=locked.quantity,
        unit_cost=locked.unit_cost,
        kind=StockMovement.Kind.OPENING_REVERSAL,
        source_type="opening_stock",
        source_id=locked.pk,
        created_by=created_by,
        warehouse=locked.warehouse,
        allow_inactive_warehouse=True,
        batch=opening_batch,
        entry_date=reversal_date,
    )
    # عكس أثر التتبع لا الكمية والطبقات فقط: تشغيلة الرصيد الافتتاحي
    # تُنقص بنفس الكمية، وسيريالاته المتاحة تُحذف (وحدات لم تدخل فعلًا).
    # تشغيلة صُرف منها جزء أو سيريال لم يعد متاحًا يمنعان العكس بدل
    # ترك رصيد تتبّع وهمي يفسد البيع والجرد اللاحق.
    if locked.product.tracking_mode == Product.TrackingMode.BATCH and (locked.batch_number or "").strip():
        batch = (
            ProductBatch.objects.select_for_update()
            .filter(
                company=locked.company,
                branch=locked.branch,
                product=locked.product,
                batch_number=locked.batch_number,
            )
            .first()
        )
        if batch is None:
            raise ValueError(
                f"تشغيلة الرصيد الافتتاحي {locked.batch_number} لم تعد موجودة — لا يمكن عكس الرصيد الافتتاحي."
            )
        if batch.quantity < locked.quantity:
            raise ValueError(
                f"رصيد التشغيلة {batch.batch_number} الآن ({batch.quantity}) أقل من كمية الرصيد الافتتاحي "
                f"({locked.quantity}) — صُرف جزء منها؛ اعكس حركاته اللاحقة أولًا."
            )
        batch.quantity -= locked.quantity
        batch.save(update_fields=["quantity"])
    elif locked.product.tracking_mode == Product.TrackingMode.SERIAL:
        numbers = [str(number) for number in (locked.serial_numbers or [])]
        serials = list(
            ProductSerial.objects.select_for_update().filter(
                company=locked.company,
                branch=locked.branch,
                product=locked.product,
                serial_number__in=numbers,
            )
        )
        found = {serial.serial_number for serial in serials}
        missing = [number for number in numbers if number not in found]
        if missing:
            raise ValueError(
                f"سيريالات الرصيد الافتتاحي غير موجودة ({', '.join(missing[:5])}) — لا يمكن عكس الرصيد الافتتاحي."
            )
        blocked = [serial.serial_number for serial in serials if serial.status != ProductSerial.Status.AVAILABLE]
        if blocked:
            raise ValueError(
                f"سيريالات الرصيد الافتتاحي لم تعد متاحة ({', '.join(blocked[:5])}) — "
                "لا يمكن عكس الرصيد الافتتاحي بعد بيعها أو تحويلها."
            )
        ProductSerial.objects.filter(pk__in=[serial.pk for serial in serials]).delete()
    if locked.journal_entry_id:
        locked.reversal_journal_entry = reverse_journal(
            locked.journal_entry, created_by=created_by, entry_date=reversal_date
        )
    locked.status = OpeningStock.Status.REVERSED
    locked.reversal_reason = reason.strip()
    locked.reversed_by = created_by
    locked.reversed_at = timezone.now()
    locked.save(update_fields=["status", "reversal_journal_entry", "reversal_reason", "reversed_by", "reversed_at"])
    log_action(
        user=created_by,
        company=locked.company,
        action="reverse",
        resource_type="opening_stock",
        object_id=locked.pk,
        label=f"{locked.product.name} — {locked.quantity}"[:120],
        details={
            "reason": locked.reversal_reason,
            "quantity": str(locked.quantity),
            "value": str(locked.value),
            "reversal_journal_entry": (
                locked.reversal_journal_entry.number if locked.reversal_journal_entry_id else None
            ),
        },
    )
    return locked


def _locked_stock_total(company, branch, product, *, warehouse=None) -> Decimal:
    """مجموع رصيد منتج بصفوف Stock مقفولة.

    الفحص والمقارنة على أرصدة مقفولة (مثل قفل التشغيلة): تسويتان
    متزامنتان كانتا تعدّان الفحص نفسه على رصيد لم يتغير بعد.
    """
    rows = Stock.objects.select_for_update().filter(company=company, branch=branch, product=product)
    if warehouse is not None:
        rows = rows.filter(warehouse=warehouse)
    return sum((row.quantity for row in rows), Decimal("0"))


@transaction.atomic
def post_stock_adjustment(
    adjustment: StockAdjustment, *, created_by=None, count_session=None, warehouse=None, location=None
) -> StockAdjustment:
    """ترحيل تسوية/جرد: تطبيق الفروقات على المخزون + قيد للفرق.

    الزيادة: مدين مخزون 1200 / دائن إيرادات أخرى 4200.
    العجز: مدين فروقات جرد 5200 / دائن مخزون 1200.
    يُرفض الترحيل إن تغيّر الرصيد الدفتري منذ الجرد (أعد الجرد).
    جلسة جرد مفتوحة (عدّ/مراجعة) تقفل منتجاتها في الفرع عن أي تسوية
    أخرى — إلا التسوية الناتجة عن الجلسة نفسها (count_session).
    بند بتشغيلة محددة يضبط رصيد تلك التشغيلة بالفرق نفسه.
    منتج متتبع بالسيريال لا تُقبل تسويته كميًا (السيريال يُدار
    بالبيع/المرتجع/التحويل فقط).
    warehouse (اختياري): مخزن التسوية — بلا مخزن فالجرد على مستوى
    الفرع: الرصيد المُقارن إجمالي الفرع، والعجز يُوزَّع على أرصدة
    مخازنه (انظر _consume_branch_shortage)، والزيادة تُستلم في
    المخزن الافتراضي. بمخزن محدد فالنطاق ذلك المخزن فقط.
    location (اختياري): موقع تخزين يُوسم على الحركة فقط، وليس له
    رصيد مستقل؛ إرساله يشترط تحديد مخزنه صراحةً، وتتم المقارنة
    والتسوية على رصيد ذلك المخزن لا إجمالي الفرع.
    """
    # مخزن التسوية من المستند (حقل صريح) ما لم يمرّر المستدعي مخزنًا:
    # العجز يُخصم من هذا المخزن وحده ويُرفض إن لم يكفِ رصيده — بلا سحب
    # صامت من الافتراضي أو من مخزن آخر.
    if warehouse is None and getattr(adjustment, "warehouse_id", None):
        warehouse = adjustment.warehouse
    if location is not None and warehouse is None:
        raise ValueError("حدّد المخزن صراحةً عند تحديد موقع التخزين.")

    def _scope_id(value, label):
        raw_id = getattr(value, "pk", value)
        if isinstance(raw_id, bool) or isinstance(raw_id, float):
            raise ValueError(f"{label} غير صحيح.")
        try:
            return int(raw_id)
        except (TypeError, ValueError):
            raise ValueError(f"{label} غير صحيح.") from None

    explicit_warehouse = None
    if warehouse is not None:
        from warehouses.models import Warehouse

        explicit_warehouse = Warehouse.objects.filter(
            pk=_scope_id(warehouse, "المخزن"),
            company=adjustment.company,
            branch=adjustment.branch,
        ).first()
        if explicit_warehouse is None:
            raise ValueError("المخزن غير موجود في شركة وفرع التسوية.")
        if not explicit_warehouse.is_active:
            raise ValueError(f"المخزن {explicit_warehouse.code} غير نشط.")
    if location is not None:
        from warehouses.models import StorageLocation

        location = (
            StorageLocation.objects.select_related("warehouse")
            .filter(pk=_scope_id(location, "موقع التخزين"), company=adjustment.company)
            .first()
        )
        if location is None:
            raise ValueError("موقع التخزين غير موجود في شركة التسوية.")
        if (
            location.warehouse_id != explicit_warehouse.pk
            or location.warehouse.company_id != adjustment.company_id
            or location.warehouse.branch_id != adjustment.branch_id
        ):
            raise ValueError("موقع التخزين لا ينتمي إلى المخزن والفرع والشركة المحددة.")
        if not location.is_active:
            raise ValueError(f"موقع التخزين {location.code} غير نشط.")

    locked = StockAdjustment.objects.select_for_update().get(pk=adjustment.pk)
    adjustment.__dict__.update(locked.__dict__)
    adjustment._state.fields_cache.clear()
    if adjustment.status != StockAdjustment.Status.DRAFT:
        raise ValueError("لا يمكن ترحيل تسوية ليست مسودة.")
    assert_not_before_last_numbered(
        adjustment.company,
        StockAdjustment,
        "adjustment_date",
        adjustment.adjustment_date,
        label="تسوية المخزون",
        exclude_pk=adjustment.pk,
    )
    assign_number(adjustment, "adjustment_counter", "ADJ")
    lines = list(adjustment.lines.select_related("product", "batch").all())
    if not lines:
        raise ValueError("التسوية بلا بنود.")
    # قفل جلسات الجرد المفتوحة.
    open_sessions = StockCountSession.objects.filter(
        company=adjustment.company,
        branch=adjustment.branch,
        status__in=(StockCountSession.Status.COUNTING, StockCountSession.Status.REVIEW),
    )
    if count_session is not None:
        open_sessions = open_sessions.exclude(pk=count_session.pk)
    locked_products = set(StockCountLine.objects.filter(session__in=open_sessions).values_list("product_id", flat=True))
    for line in lines:
        if line.product_id in locked_products:
            raise ValueError(
                f"المنتج {line.product.name} في جلسة جرد مفتوحة — لا يمكن تسويته قبل اعتماد الجلسة أو إلغائها."
            )
        if line.product.tracking_mode == Product.TrackingMode.SERIAL:
            raise ValueError(
                f"المنتج {line.product.name} متتبع بالسيريال — التسوية "
                "الكمية غير مدعومة له؛ أدر سيريالاته بالبيع/المرتجع/التحويل."
            )
        # منتج متتبع بالتشغيلة ببند بلا تشغيلة: محرك التكلفة يحرّك رصيد
        # المخزون وحده ولا يمسّ ProductBatch، فيزيد/ينقص العام وتبقى
        # التشغيلات كما هي — فرق بين الرصيد الفعلي ورصيد التتبع يمنع
        # البيع أو الصرف المحدد بالتشغيلة. لا تُستنتج تشغيلة هنا: لا حركة
        # بيع أصلية تُستنتج منها، والجرد الحقيقي للتشغيلة يُعدّ ببند لها.
        if line.product.tracking_mode == Product.TrackingMode.BATCH and not line.batch_id:
            raise ValueError(
                f"المنتج {line.product.name} متتبع بالتشغيلة — حدّد التشغيلة في بند التسوية؛ "
                "البند الإجمالي يحرّك المخزون العام وحده ويترك أرصدة التشغيلات غير مطابقة."
            )
        # منتج خدمة لا مخزون له: التسوية كانت تُنشئ له رصيدًا وقيد 1200/4200
        # وهميًا — نفس ما يرفضه الافتتاحي وإذن الاستلام.
        if line.product.is_service:
            raise ValueError(f"المنتج {line.product.name} منتج خدمة بلا مخزون — لا تُسوّى كميًا.")
    # تحقق «أعد الجرد» على مستوى النطاق لا على مستوى البند: مستند فيه أكثر
    # من بند لنفس الصنف في نفس النطاق (مخزن البند، وإلا المخزن الصريح، وإلا
    # الفرع) يُقارن مجموع كمياته الدفترية برصيد النطاق مرة واحدة قبل أي أثر.
    # مقارنة كل بند على حدة كانت ترفض البند الثاني بعد أن يغيّر الأول الرصيد،
    # فتُقفل كل تسوية متعددة البنود لنفس الصنف.
    scope_expected = {}
    for line in lines:
        if line.batch_id:
            # بند التشغيلة يُقارن برصيد التشغيلة نفسه داخل الحلقة.
            continue
        scope = line.warehouse if line.warehouse_id else explicit_warehouse
        key = (line.product_id, getattr(scope, "pk", None))
        if key not in scope_expected:
            scope_expected[key] = [line.product, scope, Decimal("0")]
        scope_expected[key][2] += line.system_quantity
    for product, scope, expected in scope_expected.values():
        scope_qty = _locked_stock_total(
            adjustment.company,
            adjustment.branch,
            product,
            warehouse=scope,
        )
        if scope_qty != expected:
            scope_label = scope.code if scope is not None else "الفرع"
            raise ValueError(
                f"تغيّر الرصيد الدفتري لـ {product.name} في {scope_label} منذ الجرد "
                f"({expected} ← {scope_qty}) — أعد الجرد."
            )
    gain_value = Decimal("0")
    loss_value = Decimal("0")
    gain_entries = []
    loss_entries = []
    journal_lines = []
    for line in lines:
        # الرصيد الدفتري: مخزن محدد صراحةً → رصيده فقط؛ بلا مخزن →
        # إجمالي الفرع (جرد/تسوية على مستوى الفرع)، ويُطبَّق الفرق
        # على المخزن الافتراضي.
        from warehouses.services import resolve_warehouse as _resolve_wh

        # مخزن البند يتقدّم على مخزن المستند: مستند واحد قد يحمل بنودًا في
        # أكثر من مخزن، وكل بند يُطبَّق في مخزنه لا في مخزن المستند.
        resolved_wh = (
            line.warehouse
            if line.warehouse_id
            else (explicit_warehouse or _resolve_wh(adjustment.company, adjustment.branch, None))
        )
        current_warehouse_qty = None
        locked_batch = None
        if line.batch_id:
            # بند تشغيلة: دفتريه رصيد التشغيلة وحدها لا إجمالي المنتج —
            # جرد تشغيلة من عدة تشغيلات لا يُقارن بإجمالي الفرع.
            locked_batch = ProductBatch.objects.select_for_update().get(pk=line.batch_id)
            if (
                locked_batch.company_id != adjustment.company_id
                or locked_batch.branch_id != adjustment.branch_id
                or locked_batch.product_id != line.product_id
            ):
                raise ValueError(f"التشغيلة {locked_batch.batch_number} لا تخص {line.product.name} في هذا الفرع.")
            if locked_batch.quantity != line.system_quantity:
                raise ValueError(
                    f"تغيّر رصيد التشغيلة {locked_batch.batch_number} منذ الجرد "
                    f"({line.system_quantity} ← {locked_batch.quantity}) — أعد الجرد."
                )
            if explicit_warehouse is not None:
                current_warehouse_qty = _locked_stock_total(
                    adjustment.company,
                    adjustment.branch,
                    line.product,
                    warehouse=explicit_warehouse,
                )
        else:
            # الرصيد الدفتري للنطاق تحقّق مجمّعًا قبل الحلقة (scope_expected)؛
            # هنا يُقرأ رصيد المخزن الصريح فقط لحاجز العجز أدناه.
            if explicit_warehouse is not None:
                current_warehouse_qty = _locked_stock_total(
                    adjustment.company,
                    adjustment.branch,
                    line.product,
                    warehouse=explicit_warehouse,
                )
        # مخازن التشغيلة الفعلية: بند تشغيلة بلا مخزن محدد يُسوّى من
        # المخازن التي فيها كمية من التشغيلة (لا الافتراضي).
        batch_parts = []
        if locked_batch is not None and explicit_warehouse is None:
            batch_parts = _batch_warehouse_quantities(
                company=adjustment.company,
                branch=adjustment.branch,
                product=line.product,
                batch=locked_batch,
            )
        diff = line.counted_quantity - line.system_quantity
        if diff == 0:
            continue
        # تسوية تلف شطب فقط: زيادة بضاعة في تسوية تلف تعني أن النوع
        # اختير خطأً (تلف لا يُنشئ رصيدًا) — تُرفض بدل ترحيل زيادة مسمّاة تلفًا.
        if diff > 0 and adjustment.kind == StockAdjustment.Kind.DAMAGE:
            raise ValueError(f"تسوية التلف تشطب بضاعة ولا تُنشئ رصيدًا — بند {line.product.name} فيه زيادة ({diff}).")
        if diff < 0 and current_warehouse_qty is not None and -diff > current_warehouse_qty:
            raise ValueError(
                f"عجز {line.product.name} ({-diff}) يتجاوز رصيد المخزن "
                f"{explicit_warehouse.code} ({current_warehouse_qty}) — أعد الجرد."
            )
        if diff > 0:
            # زيادة تشغيلة بتكلفتها الفعلية إن حُفظت، وإلا تكلفة المنتج.
            # تكلفة صفر (صنف بلا سعر شراء ولا طبقات) كانت تُدخل مخزونًا
            # بلا قيمة ولا قيد مقابل، ثم يُباع بتكلفة صفر فيتضخم الربح —
            # فتُطلب تكلفة صريحة على البند أو تُرفض الزيادة.
            if locked_batch is not None and locked_batch.unit_cost > 0:
                unit_cost = locked_batch.unit_cost
            elif line.unit_cost and line.unit_cost > 0:
                unit_cost = line.unit_cost
            else:
                unit_cost = current_unit_cost(
                    adjustment.company,
                    adjustment.branch,
                    line.product,
                    warehouse=resolved_wh,
                )
            # زيادة بلا تكلفة معروفة (صنف بلا طبقات ولا سعر شراء) كانت تُنشئ
            # رصيدًا وطبقة بتكلفة صفر بلا قيد 1200/4200 — ثم يُباع الصنف
            # بتكلفة صفر وربح وهمي. سعر صريح على البند يُقبل، وإلا يُرفض.
            if unit_cost <= 0:
                explicit_cost = line.unit_cost if (line.unit_cost or Decimal("0")) > 0 else Decimal("0")
                if explicit_cost <= 0:
                    raise ValueError(
                        f"زيادة {line.product.name} ({diff}) بلا تكلفة معروفة — "
                        "لا طبقات تكلفة ولا سعر شراء. أدخل سعر التكلفة صراحةً على بند التسوية قبل الترحيل."
                    )
                unit_cost = explicit_cost
            line.unit_cost = unit_cost
            line.save(update_fields=["unit_cost", "warehouse"])
            # زيادة تشغيلة: تُستلم في مخزنها (أكبر كمية من التشغيلة)
            # لا في المخزن الافتراضي الذي قد لا تحمل طبقةً لها.
            gain_warehouse = resolved_wh
            if batch_parts:
                gain_warehouse = _NO_WAREHOUSE if batch_parts[0][0] is None else batch_parts[0][0]
            # batch_parts يحمل معرّفات مخازن لا كائنات (وresolved_wh كائن):
            # الإسناد إلى warehouse يتطلب كائنًا، فالقيمة تُطبَّع إلى معرّف.
            line.warehouse_id = (
                None if gain_warehouse is _NO_WAREHOUSE else getattr(gain_warehouse, "pk", gain_warehouse)
            )
            receive_stock(
                company=adjustment.company,
                branch=adjustment.branch,
                product=line.product,
                quantity=diff,
                unit_cost=unit_cost,
                kind=StockMovement.Kind.ADJUSTMENT_GAIN,
                source_type="stock_adjustment",
                source_id=adjustment.number,
                created_by=created_by,
                warehouse=gain_warehouse,
                location=location,
                batch=locked_batch,
                movement_date=adjustment.adjustment_date,
            )
            gain_amount = (diff * unit_cost).quantize(CENT, rounding=ROUND_HALF_UP)
            gain_value += gain_amount
            if gain_amount:
                gain_entries.append((line.product, gain_amount))
        elif explicit_warehouse is None and locked_batch is not None and batch_parts:
            # عجز تشغيلة بلا مخزن محدد: من مخازن التشغيلة نفسها بنسبة
            # كمياتها — لا من المخزن الافتراضي.
            cogs, breakdown = _consume_batch_shortage(
                adjustment=adjustment,
                line=line,
                batch=locked_batch,
                parts=batch_parts,
                quantity=-diff,
                created_by=created_by,
                location=location,
            )
            line.unit_cost = (cogs / (-diff)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
            line.consumed_breakdown = breakdown
            line.warehouse = None if resolved_wh is _NO_WAREHOUSE else resolved_wh
            line.save(update_fields=["unit_cost", "consumed_breakdown", "warehouse"])
            loss_value += cogs
            if cogs:
                loss_entries.append((line.product, cogs))
        elif explicit_warehouse is None and locked_batch is None:
            # عجز على مستوى الفرع: توزيع على مخازن الفرع لا الافتراضي وحده.
            # بند التشغيلة المحددة لا يدخل هنا: عجزه بتكلفة تشغيلته.
            cogs, breakdown = _consume_branch_shortage(
                adjustment=adjustment, line=line, quantity=-diff, created_by=created_by
            )
            line.unit_cost = (cogs / (-diff)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
            line.consumed_breakdown = breakdown
            line.warehouse = None if resolved_wh is _NO_WAREHOUSE else resolved_wh
            line.save(update_fields=["unit_cost", "consumed_breakdown", "warehouse"])
            loss_value += cogs
            if cogs:
                loss_entries.append((line.product, cogs))
        else:
            # عجز تشغيلة محددة بتكلفة وحدتها هي (لا أقدم طبقة)،
            # مع بقاء الطبقات/المتوسط والأستاذ متسقين؛ تشغيلة قديمة
            # بلا تكلفة محفوظة تبقى على صرف الطريقة المعتاد.
            if locked_batch is not None and locked_batch.unit_cost > 0:
                # التفصيل مطلوب هنا كمان: عجز التشغيلة كان يُصرف بلا
                # consumed_breakdown، فيرفض العكس التسوية نهائيًا برسالة
                # «بلا تفصيل شرائح محفوظ» — بينما نفس التسوية بلا مخزن
                # صريح تتعكس عاديًا. سلوك غير متسق حسب اختيار المستخدم.
                cogs, breakdown = consume_stock_at_cost(
                    company=adjustment.company,
                    branch=adjustment.branch,
                    product=line.product,
                    quantity=-diff,
                    unit_cost=locked_batch.unit_cost,
                    kind=_shortage_kind(adjustment),
                    source_type="stock_adjustment",
                    source_id=adjustment.number,
                    created_by=created_by,
                    warehouse=resolved_wh,
                    location=location,
                    entry_date=adjustment.adjustment_date,
                    movement_date=adjustment.adjustment_date,
                    return_breakdown=True,
                )
                line.consumed_breakdown = breakdown
            else:
                # تفصيل الشرائح محفوظ على البند: بدونه لا يمكن عكس العجز
                # بدقة (M-089) — العكس بلا تفصيل يرجع من أقدم طبقة.
                cogs, breakdown = consume_stock_detail(
                    company=adjustment.company,
                    branch=adjustment.branch,
                    product=line.product,
                    quantity=-diff,
                    kind=_shortage_kind(adjustment),
                    source_type="stock_adjustment",
                    source_id=adjustment.number,
                    created_by=created_by,
                    warehouse=resolved_wh,
                    location=location,
                    movement_date=adjustment.adjustment_date,
                )
                line.consumed_breakdown = breakdown
            line.unit_cost = (cogs / (-diff)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
            line.warehouse = None if resolved_wh is _NO_WAREHOUSE else resolved_wh
            line.save(update_fields=["unit_cost", "consumed_breakdown", "warehouse"])
            loss_value += cogs
            if cogs:
                loss_entries.append((line.product, cogs))
        # ضبط رصيد التشغيلة بالفرق نفسه (إن حُددت تشغيلة للبند) —
        # باقي التشغيلات لا تُمسّ.
        if locked_batch is not None:
            new_qty = locked_batch.quantity + diff
            if new_qty < 0:
                raise ValueError(
                    f"رصيد التشغيلة {locked_batch.batch_number} لا يكفي "
                    f"للعجز ({-diff}) — المتاح {locked_batch.quantity}."
                )
            locked_batch.quantity = new_qty
            locked_batch.save(update_fields=["quantity"])
    resolver = ProductAccountResolver(adjustment.company)
    if gain_value > 0:
        # الزيادة تُدخل على حساب مخزون كل صنف (منتج > فئة > 1200)،
        # ومجموع الحصص = قيمة الزيادة بالضبط.
        journal_lines.extend(resolver.lines(gain_entries, field="inventory_account", side="debit"))
        journal_lines.append(
            {"account": bank_income_account(adjustment.company), "debit": Decimal("0"), "credit": gain_value}
        )
    if loss_value > 0:
        journal_lines.append(
            {"account": stock_count_variance_account(adjustment.company), "debit": loss_value, "credit": Decimal("0")}
        )
        journal_lines.extend(resolver.lines(loss_entries, field="inventory_account", side="credit"))
    if journal_lines:
        reason_label = adjustment.get_reason_kind_display()
        entry = post_journal(
            company=adjustment.company,
            entry_date=adjustment.adjustment_date,
            # رقم المستند وسببه المصنّف في البيان: مصدر القيد كان معرّفًا
            # رقميًا داخليًا فيتعذّر تتبعه من اليومية إلى المستند.
            description=f"تسوية مخزون {adjustment.number} — {reason_label}",
            lines=journal_lines,
            source_type="stock_adjustment",
            source_id=adjustment.number,
            created_by=created_by,
            branch=adjustment.branch,
        )
        adjustment.journal_entry = entry
    adjustment.status = StockAdjustment.Status.POSTED
    adjustment.save(update_fields=["number", "journal_entry", "status"])
    # أثر الترحيل: من رحّل، ومخزن/موقع التسوية، وكل بند بكميته الدفترية
    # والفعلية والفرق وقيمته — الفرق في الجرد فلوس ومخزون، فلا يمرّ بلا
    # سجل يبين من حرّكه وبكم وبأي سبب مدوّن على المستند.
    log_model_change(
        instance=adjustment,
        fields=_STOCK_ADJUSTMENT_AUDIT_FIELDS,
        action="post",
        resource_type="stock_adjustment",
        user=created_by,
        label=display_number(adjustment),
        details={
            "kind": adjustment.kind,
            "reason": adjustment.notes,
            "warehouse": explicit_warehouse.code if explicit_warehouse is not None else "",
            "location": location.full_path if location is not None else "",
            "count_session": count_session.number if count_session is not None else "",
            "journal_entry": adjustment.journal_entry_id,
            "gain_value": str(gain_value),
            "loss_value": str(loss_value),
            "lines": [
                {
                    "product": line.product.name,
                    "batch": line.batch.batch_number if line.batch_id else "",
                    "book_quantity": str(line.system_quantity),
                    "counted_quantity": str(line.counted_quantity),
                    "difference": str(line.difference),
                    "unit_cost": str(line.unit_cost),
                    "difference_value": str(line.difference_value),
                }
                for line in lines
            ],
        },
    )
    return adjustment


# ---------------------------------------------------------------------------
# جلسات نقاط البيع والتقرير اليومي (Z)
# ---------------------------------------------------------------------------


def z_report(*, company, branch, report_date):
    """تقرير الإغلاق اليومي (Z): مبيعات اليوم والدفعات والمرتجعات."""
    invoices = SalesInvoice.objects.filter(
        company=company,
        branch=branch,
        invoice_date=report_date,
        status=SalesInvoice.Status.POSTED,
    ).prefetch_related("payments", "lines")
    returns = SalesReturn.objects.filter(
        company=company,
        branch=branch,
        return_date=report_date,
        status=SalesReturn.Status.POSTED,
    )
    sales_total = sum((inv.total for inv in invoices), Decimal("0"))
    sales_count = invoices.count()
    discount_total = sum((inv.discount_total for inv in invoices), Decimal("0"))
    tax_total = sum((inv.tax_total for inv in invoices), Decimal("0"))
    # الدفعات بتاريخ دفعها لا تاريخ فاتورتها: دفعة اليوم على فاتورة
    # أمس نقدية اليوم، ودفعة غدًا على فاتورة اليوم ليست نقدية اليوم.
    cash_total = Decimal("0")
    bank_total = Decimal("0")
    for pay in SalesPayment.objects.filter(
        invoice__company=company,
        invoice__branch=branch,
        invoice__status=SalesInvoice.Status.POSTED,
        payment_date=report_date,
    ).select_related("treasury_account"):
        if pay.treasury_account.kind == "CASH":
            cash_total += pay.amount
        else:
            bank_total += pay.amount
    returns_total = sum((r.total for r in returns), Decimal("0"))
    returns_count = returns.count()

    # مرتجع على حساب بنكي لا يخفض نقدية الدرج.
    # النقد الخارج فعلًا هو `refund_cash_amount` (بعد خصم المنبع وأي جزء
    # ردّه على الذمة) لا إجمالي المرتجع: مرتجع ١٠٠٠ عليه خصم منبع ١٪ يخرج
    # من الدرج ٩٩٠، وخصم ١٠٠٠ كان يخلق عجزًا وهميًا ١٠ في الوردية وفي Z.
    # السجلات القديمة (NULL) تبقى على السلوك التاريخي (total) — لا إعادة
    # حساب رجعية لورديات مقفولة.
    def _cash_out(row):
        if row.refund_cash_amount is not None:
            return Decimal(str(row.refund_cash_amount))
        return row.total

    cash_returns = sum(
        (
            _cash_out(r)
            for r in returns.select_related("treasury_account")
            if r.treasury_account_id is not None and r.treasury_account.kind == "CASH"
        ),
        Decimal("0"),
    )
    return {
        "date": str(report_date),
        "branch": branch.id,
        "sales_count": sales_count,
        "sales_total": sales_total.quantize(CENT, rounding=ROUND_HALF_UP),
        "discount_total": discount_total.quantize(CENT, rounding=ROUND_HALF_UP),
        "tax_total": tax_total.quantize(CENT, rounding=ROUND_HALF_UP),
        "cash_total": cash_total.quantize(CENT, rounding=ROUND_HALF_UP),
        "bank_total": bank_total.quantize(CENT, rounding=ROUND_HALF_UP),
        "returns_count": returns_count,
        "returns_total": returns_total.quantize(CENT, rounding=ROUND_HALF_UP),
        "cash_returns": cash_returns.quantize(CENT, rounding=ROUND_HALF_UP),
        "net_cash": (cash_total - cash_returns).quantize(CENT, rounding=ROUND_HALF_UP),
        "net_total": (sales_total - returns_total).quantize(CENT, rounding=ROUND_HALF_UP),
    }


@transaction.atomic
def close_pos_session(session: PosSession, *, counted_cash, closed_by=None, branch=None) -> PosSession:
    """إغلاق جلسة نقطة بيع: مطابقة النقدية المتوقعة مع المعدودة.

    branch: الفرع النشط للطلب (None = كل الفروع) — جلسة فرع آخر مرفوضة.
    """
    assert_document_branch(session, branch, label="جلسة نقطة البيع")
    # قفل الصف: إغلاقان متزامنان كانا يحسبان الفرق مرتين ويكتبان فوق بعضهما.
    locked = PosSession.objects.select_for_update().get(pk=session.pk)
    session.__dict__.update(locked.__dict__)
    if session.status != PosSession.Status.OPEN:
        raise ValueError("الجلسة مغلقة بالفعل.")
    counted_cash = Decimal(str(counted_cash))
    if counted_cash < 0:
        raise ValueError("النقدية المعدودة لا تكون سالبة.")
    now = timezone.now()
    # حركات الدرج تُقاس بوقت وقوعها داخل الوردية لا بوقت إنشاء المستند:
    # فاتورة نقدية أُنشئت قبل الوردية ورُحّلت وقُبضت داخلها كانت تسقط من
    # المتوقع (فرق وهمي)، وفاتورة أُنشئت في وردية ورُحّلت في التالية كانت
    # تُحسب في الورديتين. القبض يُقاس بـ`SalesPayment.created_at` (وقت
    # القبض نفسه)، والمرتجع بوقت ترحيل قيده، وحركات الخزينة بوقت إنشائها.
    # وقت القبض = الأحدث بين وقت صف الدفعة ووقت ترحيل فاتورتها: فاتورة
    # النقد/البنك يعيد `_sync_invoice_payments` كتابة دفعاتها عند الترحيل
    # فتصير بصمة وقتها وقت القبض، أما المختلطة فدفعاتها تبقى كما أُنشئت في
    # المسودة — فاتورة مختلطة كُتبت قبل الوردية ورُحّلت داخلها كانت نقديتها
    # تسقط من المتوقع (فرق وهمي +النقدية، بند ٢/٩).
    from accounting.models import JournalEntry as _JournalEntry

    # النافذة تُقيَّد في قاعدة البيانات لا في بايثون: الاستعلام كان يجيب كل
    # دفعات النقد التاريخية للفرع ثم يرمي معظمها بعد الحساب، فتكلفة إغلاق
    # الوردية تكبر مع عمر البيانات. المرشّحون اثنان: دفعة وقعت داخل الوردية،
    # أو دفعة أُنشئت قبلها ورُحّلت فاتورتها داخلها — وهي الحالة التي كان
    # التقييد بوقت الدفعة وحده يُسقطها (فاتورة مختلطة كُتبت قبل الوردية
    # ورُحّلت داخلها فتُسقط نقديتها وتُظهر فرقًا وهميًا).
    posted_in_window_invoice_ids = [
        int(value)
        for value in _JournalEntry.objects.filter(
            company=session.company,
            source_type="sales_invoice",
            created_at__gte=session.opened_at,
            created_at__lte=now,
        ).values_list("source_id", flat=True)
        if str(value).isdigit()
    ]
    cash_payments = list(
        SalesPayment.objects.filter(
            invoice__company=session.company,
            invoice__branch=session.branch,
            invoice__status=SalesInvoice.Status.POSTED,
            method=SalesPayment.Method.CASH,
            treasury_account_id=session.treasury_account_id,
        ).filter(
            models_Q(created_at__gte=session.opened_at, created_at__lte=now)
            | models_Q(invoice_id__in=posted_in_window_invoice_ids)
        )
    )
    invoice_posted_at = dict(
        _JournalEntry.objects.filter(
            company=session.company,
            source_type="sales_invoice",
            source_id__in=[str(p.invoice_id) for p in cash_payments],
            created_at__gte=session.opened_at,
        ).values_list("source_id", "created_at")
    )
    # وردية سابقة مغلقة تحتوي وقت قبض الدفعة: الدفعة اتحسبت هناك بالفعل.
    # بلا ده كانت دفعة قُبضت في وردية أ ورُحّلت فاتورتها في وردية ب تُحسب
    # مرتين (المتوقع يتضخم والفرق وهمي). القاعدة: الوردية الأولى التي
    # قبضت النقد هي التي تحسبه.
    prior_closed = list(
        PosSession.objects.filter(
            company=session.company,
            branch_id=session.branch_id,
            treasury_account_id=session.treasury_account_id,
            status=PosSession.Status.CLOSED,
            closed_at__isnull=False,
        )
        .exclude(pk=session.pk)
        .values_list("opened_at", "closed_at")
    )

    def _counted_in_prior_shift(received_at) -> bool:
        return any(opened <= received_at <= closed for opened, closed in prior_closed)

    cash_sales = Decimal("0")
    for payment in cash_payments:
        received_at = payment.created_at
        posted_at = invoice_posted_at.get(str(payment.invoice_id))
        if posted_at is not None and (received_at is None or posted_at > received_at):
            received_at = posted_at
        if received_at is None:
            # دفعة قديمة بلا وقت قبض ولا قيد فاتورة: لا تُنسَب لوردية.
            continue
        if not (session.opened_at <= received_at <= now):
            continue
        if _counted_in_prior_shift(received_at):
            continue
        cash_sales += payment.amount
    # المرتجع: تاريخ الترحيل (قيده) — مرتجع أُنشئ مسودةً في وردية ورُحّل في
    # التالية ينتمي للتالية، والمرتجع بلا قيد (بيانات قديمة) يُقاس بإنشائه.
    cash_returns = sum(
        (
            # النقد الخارج فعلًا لا إجمالي المرتجع: خصم المنبع (أو أي جزء
            # رُدّ على الذمة) لم يخرج من الدرج، وخصمه كان يخلق عجزًا وهميًا.
            # القديم (NULL) يبقى على total بلا إعادة حساب رجعية.
            (Decimal(str(r.refund_cash_amount)) if r.refund_cash_amount is not None else r.total)
            for r in SalesReturn.objects.filter(
                company=session.company,
                branch=session.branch,
                status=SalesReturn.Status.POSTED,
                treasury_account=session.treasury_account,
            )
            .filter(
                models_Q(
                    journal_entry__created_at__gte=session.opened_at,
                    journal_entry__created_at__lte=now,
                )
                | models_Q(
                    journal_entry__isnull=True,
                    created_at__gte=session.opened_at,
                    created_at__lte=now,
                )
            )
            .exclude(journal_entry__status="REVERSED")
        ),
        Decimal("0"),
    )
    # إيصالات نقدية أخرى على نفس الدرج خلال الوردية (سندات قبض عميل،
    # دفعات مقدمة): نقد حقيقي دخل الدرج ولم يكن يُحتسب في المتوقع،
    # فيظهر فرق وهمي (متوقع 500 والدرج 600). حركات القبض فقط — ردود
    # المرتجعات نقدًا مطروحة أصلًا في cash_returns فلا تُخصم مرتين.
    from django.db.models import Sum as _Sum

    from treasury.models import TreasuryTransaction as _TreasuryTransaction

    # الحركة المعكوسة لا تخص الدرج حين وقع عكسها في الوردية نفسها: العكس
    # يردّ النقد، فاحتساب الحركة الأصلية في «المدفوع» يُنقص المتوقع بمبلغ
    # لم يخرج أصلًا (فرق وهمي +المبلغ). العكس يُكتب قيدًا مصدره
    # `treasury_reversal` بمعرّف الحركة — ويُقرأ داخل زمن الوردية وحده،
    # فقراءته لكل تاريخ الشركة كانت تمسح سجل العكس كله في كل إغلاق
    # (بند ٣/٧)، وتُسقط حركة خرجت فعلًا في وردية أُغلقت بعد عكسها.
    reversed_txn_ids = [
        int(value)
        for value in _JournalEntry.objects.filter(
            company=session.company,
            source_type="treasury_reversal",
            created_at__gte=session.opened_at,
            created_at__lte=now,
        ).values_list("source_id", flat=True)
        if str(value).isdigit()
    ]
    drawer_moves = _TreasuryTransaction.objects.filter(
        company=session.company,
        treasury_account=session.treasury_account,
        created_at__gte=session.opened_at,
        created_at__lte=now,
    ).exclude(pk__in=reversed_txn_ids)
    other_cash_receipts = drawer_moves.filter(kind=_TreasuryTransaction.Kind.RECEIPT).aggregate(total=_Sum("amount"))[
        "total"
    ] or Decimal("0")
    # نقد خرج من الدرج خلال الوردية (مصروف مدفوع نقدًا، عهدة، سداد مورد):
    # كان لا يُطرح أبدًا، فالدرج يعدّ أقل من المتوقع بفرق وهمي في كل وردية
    # فيها صرف (بند ٢/٩).
    drawer_payments = drawer_moves.filter(kind=_TreasuryTransaction.Kind.PAYMENT).aggregate(total=_Sum("amount"))[
        "total"
    ] or Decimal("0")
    # تحويلات الخزينة التي تمس الدرج داخل الوردية: إيداع بنكي من الدرج أو
    # سحب من البنك إلى الدرج. التحويل لا يكتب حركة خزينة على طرفيه، فكان
    # يغيب عن المتوقع كله — إيداع ٥٠٠ من الدرج يُنزل الدرج إلى صفر ويترك
    # المتوقع ٥٠٠ فيظهر عجز وهمي بمبلغ الإيداع. الإيداع (الدرج طرف مُرسل)
    # يقلّل المتوقع، والسحب إلى الدرج يزيده.
    # العكس يُحتسب في نافذته: تحويل عُكس داخل الوردية يلغي أثره، وتحويل
    # سابق عُكس داخلها يعكس اتجاهه — وإلا بقي فرق وهمي بمبلغه.
    from treasury.models import TreasuryTransfer as _TreasuryTransfer

    drawer_transfers_in = Decimal("0")
    drawer_transfers_out = Decimal("0")
    drawer_transfers = (
        _TreasuryTransfer.objects.select_related("journal_entry", "reversal_entry")
        .filter(
            models_Q(from_account_id=session.treasury_account_id) | models_Q(to_account_id=session.treasury_account_id)
        )
        .filter(
            models_Q(journal_entry__created_at__gte=session.opened_at, journal_entry__created_at__lte=now)
            | models_Q(reversal_entry__created_at__gte=session.opened_at, reversal_entry__created_at__lte=now)
        )
    )
    for transfer in drawer_transfers:
        drawer_is_sender = transfer.from_account_id == session.treasury_account_id
        # المبلغ بعملة الطرف الداخل إلى الدرج: من الدرج مبلغ التحويل، وإلى
        # الدرج المبلغ الأساسي المقبوض فيه.
        amount = Decimal(str((transfer.amount if drawer_is_sender else transfer.to_base_amount) or 0))
        entry = transfer.journal_entry
        reversal = transfer.reversal_entry
        if entry is not None and session.opened_at <= entry.created_at <= now:
            if drawer_is_sender:
                drawer_transfers_out += amount
            else:
                drawer_transfers_in += amount
        if reversal is not None and session.opened_at <= reversal.created_at <= now:
            if drawer_is_sender:
                drawer_transfers_in += amount
            else:
                drawer_transfers_out += amount
    # عكس حركة سبقت الوردية: النقد يعود إلى الدرج (عكس صرف) أو يخرج منه
    # (عكس قبض) **داخل هذه الوردية**، والحركة الأصلية في وردية سابقة فلا
    # يراها drawer_moves — بلا احتساب أثر العكس يظهر فرق وهمي بمبلغه
    # (قبض 500 عُكس لاحقًا: ‎-500، وصرف 500 عُكس لاحقًا: +500).
    prior_reversals = _TreasuryTransaction.objects.filter(
        company=session.company,
        treasury_account=session.treasury_account,
        pk__in=reversed_txn_ids,
        created_at__lt=session.opened_at,
    ).values_list("kind", "amount")
    reversal_into_drawer = Decimal("0")
    reversal_out_of_drawer = Decimal("0")
    for kind, amount in prior_reversals:
        if kind == _TreasuryTransaction.Kind.PAYMENT:
            reversal_into_drawer += amount
        elif kind == _TreasuryTransaction.Kind.RECEIPT:
            reversal_out_of_drawer += amount
    expected = (
        session.opening_balance
        + cash_sales
        + other_cash_receipts
        + reversal_into_drawer
        + drawer_transfers_in
        - cash_returns
        - drawer_payments
        - reversal_out_of_drawer
        - drawer_transfers_out
    )
    session.expected_cash = expected.quantize(CENT, rounding=ROUND_HALF_UP)
    session.counted_cash = counted_cash.quantize(CENT, rounding=ROUND_HALF_UP)
    session.cash_difference = (counted_cash - expected).quantize(CENT, rounding=ROUND_HALF_UP)
    session.status = PosSession.Status.CLOSED
    session.closed_at = now
    session.closed_by = closed_by
    # لقطة Z: نفس أرقام الإقفال محفوظة على الجلسة، فإعادة قراءة التقرير
    # بعد شهور لا تتغير بعكس مستند لاحق (M-038).
    session.z_report = {
        "opened_at": session.opened_at.isoformat() if session.opened_at else None,
        "closed_at": now.isoformat(),
        "branch": session.branch_id,
        "treasury_account": session.treasury_account_id,
        "opening_balance": str(session.opening_balance),
        "cash_sales": str(cash_sales),
        "other_cash_receipts": str(other_cash_receipts),
        "cash_returns": str(cash_returns),
        "drawer_payments": str(drawer_payments),
        "drawer_transfers_in": str(drawer_transfers_in),
        "drawer_transfers_out": str(drawer_transfers_out),
        "reversal_into_drawer": str(reversal_into_drawer),
        "reversal_out_of_drawer": str(reversal_out_of_drawer),
        "expected_cash": str(session.expected_cash),
        "counted_cash": str(session.counted_cash),
        "cash_difference": str(session.cash_difference),
    }
    session.save(
        update_fields=[
            "expected_cash",
            "counted_cash",
            "cash_difference",
            "status",
            "closed_at",
            "closed_by",
            "z_report",
        ]
    )
    # إغلاق الوردية ومطابقة الدرج: الفرق بين المتوقع والمعدود هو بيت القصيد.
    log_action(
        user=closed_by,
        company=session.company,
        action="close",
        resource_type="pos_session",
        object_id=session.pk,
        branch=getattr(session, "branch", None),
        label=f"{session.branch.name} — {session.pk}"[:120],
        details={
            "expected_cash": str(session.expected_cash),
            "counted_cash": str(session.counted_cash),
            "cash_difference": str(session.cash_difference),
            "opening_balance": str(session.opening_balance),
            "other_cash_receipts": str(other_cash_receipts),
            "drawer_payments": str(drawer_payments),
            "drawer_transfers_in": str(drawer_transfers_in),
            "drawer_transfers_out": str(drawer_transfers_out),
            "reversal_out_of_drawer": str(reversal_out_of_drawer),
            "treasury_account": session.treasury_account_id,
            "branch": session.branch_id,
        },
    )
    return session


# ---------------------------------------------------------------------------
# الحزمة (ب): أذونات التسليم
# ---------------------------------------------------------------------------


@transaction.atomic
def post_delivery_note(note: DeliveryNote, *, created_by=None, warehouse=None, location=None) -> DeliveryNote:
    """ترحيل إذن تسليم: خصم المخزون عبر محرك التكلفة + قيد
    مدين 1210 «بضاعة مسلّمة لم تُفوتر» / دائن 1200 «المخزون».

    warehouse/location (اختياريان): مخزن/موقع الصرف — المفقود يُحلّ
    إلى المخزن الافتراضي للفرع.
    جزئي مسموح: كل بند يُسلَّم بما لا يتجاوز المتبقي من بند الأمر.
    أمر مُسلَّم لا تُعدَّل كميات بنوده بعدها (يُرفض في تعديل الأمر).
    """
    # قفل الإذن أولًا ثم بنود أمر البيع مرتبة بـ pk: تسليمان
    # متزامنان يتسلسلان بلا تصادم، والثاني يرى delivered_quantity
    # بعد الأول فيُرفض بالمتبقي.
    locked = DeliveryNote.objects.select_for_update().get(pk=note.pk)
    note.__dict__.update(locked.__dict__)
    note._state.fields_cache.clear()
    if note.status != DeliveryNote.Status.DRAFT:
        raise ValueError("لا يمكن ترحيل إذن تسليم ليس مسودة.")
    assert_not_before_last_numbered(
        note.company, DeliveryNote, "delivery_date", note.delivery_date, label="إذن التسليم", exclude_pk=note.pk
    )
    assign_number(note, "delivery_counter", "DN")
    order_line_ids = sorted(note.lines.values_list("order_line_id", flat=True))
    locked_order_lines = {
        line.pk: line
        for line in SalesOrderLine.objects.select_for_update().filter(pk__in=order_line_ids).order_by("pk")
    }
    lines = list(note.lines.select_related("product", "order_line", "order_line__order").all())
    for line in lines:
        if line.order_line_id in locked_order_lines:
            line.order_line = locked_order_lines[line.order_line_id]
    if not lines:
        raise ValueError("إذن التسليم بلا بنود.")
    # تحقق كامل قبل أي خصم مخزون: الشركة والفرع والأمر والمنتج
    # المشتق من بند الأمر — اختلاف أيٍّ منها يوقف الترحيل بلا أثر.
    if note.sales_order.company_id != note.company_id:
        raise ValueError("أمر البيع تابع لشركة أخرى.")
    if note.sales_order.branch_id != note.branch_id or note.branch.company_id != note.company_id:
        raise ValueError("فرع إذن التسليم لا يطابق فرع أمر البيع.")
    for line in lines:
        if line.order_line.order_id != note.sales_order_id:
            raise ValueError("بند إذن التسليم لا ينتمي لأمر البيع.")
        if line.product_id != line.order_line.product_id:
            raise ValueError("منتج بند التسليم يجب أن يكون منتج بند أمر البيع نفسه.")
        if line.product.company_id != note.company_id:
            raise ValueError("منتج بند التسليم تابع لشركة أخرى.")
    if warehouse is None:
        warehouse = note.warehouse
    from .tracking import (
        consume_batch,
        sell_serials,
        validate_batch_for_sale,
        validate_serials_for_sale,
    )

    delivered_value = Decimal("0")
    delivered_entries = []
    for line in lines:
        if line.product.is_service:
            raise ValueError(f"المنتج {line.product.name} خدمة بلا مخزون — لا يدخل إذن تسليم.")
        order_line = line.order_line
        if order_line.order_id != note.sales_order_id:
            raise ValueError("بند إذن التسليم لا ينتمي لأمر البيع.")
        remaining = order_line.quantity - order_line.delivered_quantity
        if line.quantity <= 0:
            raise ValueError("كمية التسليم يجب أن تكون أكبر من صفر.")
        if line.quantity > remaining:
            raise ValueError(
                f"كمية التسليم من {line.product.name} ({line.quantity}) تتجاوز المتبقي من الأمر ({remaining})."
            )
        tracking = line.product.tracking_mode
        serial_rows = []
        if tracking == Product.TrackingMode.BATCH:
            validate_batch_for_sale(
                line.batch,
                product=line.product,
                branch=note.branch,
                quantity=line.quantity,
                on_date=note.delivery_date,
            )
        elif tracking == Product.TrackingMode.SERIAL:
            serial_rows = validate_serials_for_sale(
                company=note.company,
                branch=note.branch,
                product=line.product,
                serial_numbers=list(line.serial_numbers or []),
            )
            if len(serial_rows) != serial_units(line.product, line.quantity):
                raise ValueError(
                    f"عدد السيريالات للمنتج {line.product.name} ({len(serial_rows)}) لا يساوي الكمية ({line.quantity})."
                )
        cogs, breakdown = consume_stock_detail(
            company=note.company,
            branch=note.branch,
            product=line.product,
            quantity=line.quantity,
            kind=StockMovement.Kind.DELIVERY,
            source_type="delivery_note",
            source_id=note.number,
            created_by=created_by,
            warehouse=warehouse,
            location=location,
            # تشغيلة محددة: الصرف من طبقاتها هي لا من أقدم طبقة FIFO.
            batch=line.batch
            if tracking == Product.TrackingMode.BATCH
            and _batch_has_cost_layers(note.company, note.branch, line.product, line.batch)
            else None,
            serials=serial_rows if tracking == Product.TrackingMode.SERIAL else None,
        )
        line.layer_breakdown = breakdown
        line.total_cost = cogs
        line.unit_cost = (
            (cogs / line.quantity).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
            if line.quantity
            else Decimal("0")
        )
        line.save(update_fields=["unit_cost", "total_cost", "layer_breakdown"])
        if tracking == Product.TrackingMode.BATCH:
            consume_batch(line.batch, line.quantity, product=line.product, branch=note.branch, company=note.company)
        elif tracking == Product.TrackingMode.SERIAL:
            sell_serials(serial_rows)
        delivered_value += cogs
        if cogs:
            delivered_entries.append((line.product, cogs))
        order_line.delivered_quantity += line.quantity
        order_line.delivered_cost += cogs
        order_line.save(update_fields=["delivered_quantity", "delivered_cost"])
    entry = post_journal(
        company=note.company,
        entry_date=note.delivery_date,
        description=f"إذن تسليم {note.number} — أمر {note.sales_order.number}",
        lines=[
            {"account": delivered_not_invoiced_account(note.company), "debit": delivered_value, "credit": Decimal("0")},
            *ProductAccountResolver(note.company).lines(delivered_entries, field="inventory_account", side="credit"),
        ],
        source_type="delivery_note",
        source_id=str(note.pk),
        created_by=created_by,
        branch=note.branch,
    )
    note.journal_entry = entry
    note.status = DeliveryNote.Status.POSTED
    note.save(update_fields=["number", "journal_entry", "status"])
    log_action(
        user=created_by,
        company=note.company,
        action="post",
        resource_type="delivery_note",
        object_id=note.pk,
        label=display_number(note),
        details={"total": str(delivered_value)},
    )
    return note


@transaction.atomic
def cancel_delivery_note(note: DeliveryNote, *, created_by=None, entry_date=None) -> DeliveryNote:
    """إلغاء إذن تسليم.

    - المسودة: تُلغى بلا أي أثر.
    - المرحّل: يُعكَس — إعادة الكمية للمخزون بتكلفتها الأصلية
      (وتُعاد تشغيلتها/سيريالاتها) + عكس قيد 1210/1200 + تصفير
      المسلَّم من بنود الأمر.
    - يُرفض إن فُوتر جزء من الكمية المسلَّمة: الفوترة تعني أن
      البضاعة عند العميل بقيد فاتورة، فإلغاء التسليم بعدها يخرب
      1210 — اعكس الفاتورة أولًا ثم ألغِ التسليم.
    """
    if note.status == DeliveryNote.Status.CANCELLED:
        raise ValueError("إذن التسليم ملغي بالفعل.")
    if note.status == DeliveryNote.Status.DRAFT:
        note.status = DeliveryNote.Status.CANCELLED
        note.save(update_fields=["status"])
        return note
    from .tracking import return_serials

    # يوم الإلغاء (العكس) لا تاريخ إنشاء الحركة.
    cancel_date = clock_today()
    assert_stock_not_restored(
        company=note.company,
        source_type="delivery_note_cancel",
        source_id=note.number,
        kind=StockMovement.Kind.DELIVERY,
    )
    lines = list(note.lines.select_related("product", "order_line").all())
    for line in lines:
        if (line.order_line.delivered_invoiced_quantity or Decimal("0")) > 0:
            raise ValueError(f"فُوتر جزء من {line.product.name} من هذا الأمر — اعكس الفاتورة أولًا قبل إلغاء التسليم.")
    for line in lines:
        # تُعاد الكمية إلى نفس المخزن الذي صُرفت منه عند التسليم.
        delivery_warehouse = _movement_warehouse(
            note.company, line.product, "delivery_note", note.number, kind=StockMovement.Kind.DELIVERY
        )
        if line.layer_breakdown:
            restore_stock_layers(
                company=note.company,
                branch=note.branch,
                product=line.product,
                breakdown=line.layer_breakdown,
                kind=StockMovement.Kind.DELIVERY,
                source_type="delivery_note_cancel",
                source_id=note.number,
                created_by=created_by,
                movement_date=cancel_date,
                warehouse=_restore_layer_warehouse(delivery_warehouse, line.layer_breakdown),
            )
        else:
            restore_stock(
                company=note.company,
                branch=note.branch,
                product=line.product,
                quantity=line.quantity,
                unit_cost=line.unit_cost,
                kind=StockMovement.Kind.DELIVERY,
                source_type="delivery_note_cancel",
                source_id=note.number,
                created_by=created_by,
                warehouse=delivery_warehouse,
                movement_date=cancel_date,
            )
        tracking = line.product.tracking_mode
        if tracking == Product.TrackingMode.BATCH and line.batch_id:
            batch = ProductBatch.objects.select_for_update().get(pk=line.batch_id)
            batch.quantity += line.quantity
            batch.save(update_fields=["quantity"])
        elif tracking == Product.TrackingMode.SERIAL and line.serial_numbers:
            return_serials(
                company=note.company, branch=note.branch, product=line.product, serial_numbers=list(line.serial_numbers)
            )
        order_line = line.order_line
        order_line.delivered_quantity -= line.quantity
        # الإجمالي الفعلي المحفوظ عند التسليم؛ البنود القديمة قبل
        # حفظه (صفر) ترجع لأفضل متاح: الكمية × تكلفة الوحدة.
        order_line.delivered_cost -= line.total_cost or (line.quantity * line.unit_cost).quantize(
            CENT, rounding=ROUND_HALF_UP
        )
        order_line.save(update_fields=["delivered_quantity", "delivered_cost"])
    if note.journal_entry_id:
        reverse_journal(note.journal_entry, created_by=created_by, entry_date=entry_date)
    note.status = DeliveryNote.Status.CANCELLED
    note.save(update_fields=["status"])
    log_action(
        user=created_by,
        company=note.company,
        action="cancel",
        resource_type="delivery_note",
        object_id=note.pk,
        label=display_number(note),
        details={},
    )
    return note
    return note


# ---------------------------------------------------------------------------
# الحزمة (ب): الجرد الفعلي (جلسات عدّ أعمى)
# ---------------------------------------------------------------------------


def _open_count_session_for_branch(company, branch, exclude_pk=None, warehouse=None):
    """جلسة جرد مفتوحة تتعارض مع جلسة جديدة.

    بلا مخزن: أي جلسة مفتوحة في الفرع (السلوك القائم).
    بمخزن: جلسة نفس المخزن، أو جلسة على مستوى الفرع كله (تشمله) — أما جلسة
    مخزن آخر في نفس الفرع فلا تتعارض.
    """
    from django.db.models import Q

    qs = StockCountSession.objects.filter(
        company=company,
        branch=branch,
        status__in=(StockCountSession.Status.COUNTING, StockCountSession.Status.REVIEW),
    )
    if exclude_pk is not None:
        qs = qs.exclude(pk=exclude_pk)
    if warehouse is not None:
        qs = qs.filter(Q(warehouse__isnull=True) | Q(warehouse=warehouse))
    return qs.first()


@transaction.atomic
def start_count_session(session: StockCountSession, *, created_by=None, branch=None) -> StockCountSession:
    """بدء العدّ: لقطة الكميات الدفترية لبنود الجلسة (لا تُعرض على العادّ).

    يُرفض إن كانت هناك جلسة مفتوحة أخرى لنفس الفرع.
    COUNT-TEST-03: قفل صف الفرع أولًا يُسلسل بدء جلستين متزامنتين
    لنفس الفرع، ثم إعادة قراءة الجلسة مقفلة والتحقق بعد القفل —
    فلا تجتاز جلستان فحص «لا جلسة مفتوحة» معًا.

    branch: الفرع النشط للطلب (None = كل الفروع) — جلسة فرع آخر مرفوضة.
    """
    assert_document_branch(session, branch, label="جلسة الجرد")
    Branch.objects.select_for_update().get(pk=session.branch_id)
    locked = StockCountSession.objects.select_for_update().get(pk=session.pk)
    # تحديث كائن المستدعي من الصف المقفل (حالته قد تكون قديمة).
    session.company_id = locked.company_id
    session.branch_id = locked.branch_id
    session.status = locked.status
    if session.status != StockCountSession.Status.DRAFT:
        raise ValueError("لا يمكن بدء جلسة ليست مسودة.")
    # جلسة الجرد لا ترحيل لها: رقمها يُمنح عند بدء العدّ (أول خروج من المسودة).
    assert_not_before_last_numbered(
        session.company,
        StockCountSession,
        "count_date",
        session.count_date,
        label="جلسة الجرد",
        exclude_pk=session.pk,
    )
    assign_number(session, "count_counter", "CNT")
    if (
        _open_count_session_for_branch(
            session.company, session.branch, exclude_pk=session.pk, warehouse=session.warehouse
        )
        is not None
    ):
        raise ValueError(
            "توجد جلسة جرد مفتوحة أخرى لنفس المخزن."
            if session.warehouse_id
            else "توجد جلسة جرد مفتوحة أخرى لهذا الفرع."
        )
    if not session.lines.exists():
        raise ValueError("جلسة الجرد بلا بنود.")
    # عزل التشغيلات: لا تكرار لتشغيلة أو منتج بلا تشغيلة، ولا خلط
    # بند تشغيلة مع بند إجمالي لنفس المنتج (ازدواج الفرق على الإجمالي).
    seen_batches = set()
    batch_products = set()
    plain_products = set()
    for line in session.lines.all():
        if line.batch_id:
            if line.batch_id in seen_batches:
                raise ValueError(f"التشغيلة {line.batch.batch_number} مكررة في جلسة الجرد.")
            seen_batches.add(line.batch_id)
            batch_products.add(line.product_id)
        else:
            if line.product_id in plain_products:
                raise ValueError(f"المنتج {line.product.name} مكرر في جلسة الجرد.")
            plain_products.add(line.product_id)
    if batch_products & plain_products:
        raise ValueError("لا يُجمع بند تشغيلة مع بند إجمالي لنفس المنتج في جلسة واحدة.")
    for line in session.lines.select_related("product", "batch").all():
        if line.product.tracking_mode == Product.TrackingMode.BATCH and not line.batch_id:
            raise ValueError(
                f"المنتج {line.product.name} متتبع بالتشغيلة — حدّد التشغيلة "
                "في بند الجرد؛ البند الإجمالي يحرّك المخزون العام وحده "
                "ويترك أرصدة التشغيلات غير مطابقة."
            )
        if line.batch_id and line.batch.branch_id != session.branch_id:
            raise ValueError(f"التشغيلة {line.batch.batch_number} ليست في فرع جلسة الجرد.")
        if line.batch_id and session.warehouse_id and line.batch.warehouse_id != session.warehouse_id:
            raise ValueError(f"التشغيلة {line.batch.batch_number} ليست في مخزن جلسة الجرد.")
        if line.product.tracking_mode == Product.TrackingMode.SERIAL:
            raise ValueError(
                f"المنتج {line.product.name} متتبع بالسيريال — الجرد الكمي "
                "غير مدعوم له؛ أدر سيريالاته بالبيع/المرتجع/التحويل."
            )
        if line.batch_id:
            line.system_quantity = line.batch.quantity
        else:
            # لقطة الفرع الإجمالية (مجموع مخازنه)، أو مخزن الجلسة وحده إن
            # حُدّد — الجرد على مستوى الفرع افتراضيًا وعلى مستوى المخزن باختياره.
            from django.db.models import Sum as _CountSum

            stock_rows = Stock.objects.filter(company=session.company, branch=session.branch, product=line.product)
            if session.warehouse_id:
                stock_rows = stock_rows.filter(warehouse_id=session.warehouse_id)
            total = stock_rows.aggregate(total=_CountSum("quantity"))["total"]
            line.system_quantity = total if total is not None else Decimal("0")
        line.save(update_fields=["system_quantity"])
    session.status = StockCountSession.Status.COUNTING
    session.save(update_fields=["number", "status"])
    # لقطة بدء العدّ: الكميات الدفترية لحظة البدء — هي «قبل» الجرد الذي
    # تُقاس عليه الفروقات عند الاعتماد.
    log_model_change(
        instance=session,
        fields=_STOCK_COUNT_AUDIT_FIELDS,
        action="start",
        resource_type="stock_count_session",
        user=created_by,
        label=display_number(session),
        details={"reason": session.notes, "lines": _count_lines_audit(session)},
    )
    return session


@transaction.atomic
def save_counted_quantities(session: StockCountSession, *, counts, user=None) -> StockCountSession:
    """حفظ الكميات المعدودة (العدّ الأعمى) — أثناء COUNTING فقط.

    counts: [{line_id, counted_quantity}]. الكمية الدفترية لا تُعاد
    ولا تُعرض هنا؛ البند بلا كمية يبقى بلا عدّ حتى يُكمل.
    """
    # قفل الجلسة: حفظ عدّ متزامن مع اعتماد كان يكتب فوق جلسة معتمدة.
    locked = StockCountSession.objects.select_for_update().get(pk=session.pk)
    session.status = locked.status
    if session.status != StockCountSession.Status.COUNTING:
        raise ValueError("لا يمكن إدخال عدّ لجلسة ليست في حالة العدّ.")
    counts = list(counts or [])
    if not counts:
        raise ValueError("أدخل كمية معدودة واحدة على الأقل.")
    lines = {line.pk: line for line in session.lines.all()}
    for item in counts:
        line = lines.get(item.get("line_id"))
        if line is None:
            raise ValueError("بند جرد غير موجود في هذه الجلسة.")
        try:
            qty = Decimal(str(item.get("counted_quantity")))
        except Exception:
            raise ValueError("كمية معدودة غير صحيحة.")
        if qty < 0:
            raise ValueError("الكمية المعدودة لا تكون سالبة.")
        line.counted_quantity = qty
        line.save(update_fields=["counted_quantity"])
    # العدّ الأعمى: يُسجَّل من أدخله وكم بندًا وبأي كميات، فالجرد يبقى قابلًا للمراجعة.
    log_action(
        user=user,
        company=session.company,
        action="update",
        resource_type="stock_count_session",
        object_id=session.pk,
        branch=getattr(session, "branch", None),
        label=display_number(session),
        details={
            "event": "blind_count_entered",
            "lines": len(counts),
            "counts": [{"line": item.get("line_id"), "counted": str(item.get("counted_quantity"))} for item in counts],
        },
    )
    return session


def submit_count_session(session: StockCountSession, *, created_by=None, branch=None) -> StockCountSession:
    """إرسال العدّ للمراجعة: كل البنود يجب أن تحمل كمية معدودة.

    branch: الفرع النشط للطلب (None = كل الفروع) — جلسة فرع آخر مرفوضة.
    """
    assert_document_branch(session, branch, label="جلسة الجرد")
    # قفل الصف قبل فحص الحالة: اعتماد متزامن يمر أولًا فتُرفض هذه.
    locked = StockCountSession.objects.select_for_update().get(pk=session.pk)
    session.status = locked.status
    if session.status != StockCountSession.Status.COUNTING:
        raise ValueError("لا يمكن إرسال جلسة ليست في حالة العدّ للمراجعة.")
    if session.lines.filter(counted_quantity__isnull=True).exists():
        raise ValueError("توجد بنود بلا كمية معدودة — أكمل العدّ أولًا.")
    session.status = StockCountSession.Status.REVIEW
    session.save(update_fields=["status"])
    # الكميات المعدودة كما وصلت للمراجعة — دفتري مقابل معدود لكل بند.
    log_model_change(
        instance=session,
        fields=_STOCK_COUNT_AUDIT_FIELDS,
        action="submit",
        resource_type="stock_count_session",
        user=created_by,
        label=display_number(session),
        details={"reason": session.notes, "lines": _count_lines_audit(session)},
    )
    return session


def count_session_variances(session: StockCountSession) -> list:
    """فروقات الجلسة للمراجعة: بند + دفتري + معدود + فرق + قيمة الفرق."""
    rows = []
    for line in session.lines.select_related("product", "batch").all():
        if line.counted_quantity is None:
            continue
        diff = line.counted_quantity - line.system_quantity
        # بند تشغيلة: تكلفة التشغيلة الفعلية؛ والقديمة بلا تكلفة
        # محفوظة (صفر) ترجع لتكلفة المنتج الحالية كبديل موثق.
        if line.batch_id and line.batch.unit_cost > 0:
            unit_cost = line.batch.unit_cost
        else:
            unit_cost = current_unit_cost(session.company, session.branch, line.product)
        difference_value = (diff * unit_cost).quantize(CENT, rounding=ROUND_HALF_UP)
        if diff < 0 and not line.batch_id and resolve_cost_method(session.company, line.product) == "FIFO":
            # العجز يُستهلك عند الترحيل من أقدم طبقة (FIFO)، لا بآخر طبقة
            # التي يعيدها current_unit_cost — فقيمة الفرق المعروضة كانت
            # تخالف قيد 5200/1200. تُقيَّم بنفس ترتيب الصرف.
            difference_value = -fifo_cost_for_quantity(
                company=session.company,
                branch=session.branch,
                product=line.product,
                quantity=-diff,
            )
        rows.append(
            {
                "line_id": line.pk,
                "product_id": line.product_id,
                "product_name": line.product.name,
                "batch_number": line.batch.batch_number if line.batch_id else None,
                "system_quantity": str(line.system_quantity),
                "counted_quantity": str(line.counted_quantity),
                "difference": str(diff),
                "unit_cost": str(unit_cost),
                "difference_value": str(difference_value),
            }
        )
    return rows


@transaction.atomic
def approve_count_session(session: StockCountSession, *, created_by=None, reason="", branch=None) -> StockCountSession:
    """اعتماد الجرد: إنشاء تسوية (COUNT) من الفروقات وترحيلها عبر
    المسار القائم (post_stock_adjustment) — لا كتابة مباشرة على الأرصدة.

    كل بند جرد بندُ تسوية مستقل مربوط بتشغيلته إن وُجدت — جرد
    تشغيلة واحدة من عدة تشغيلات يحرّك الإجمالي بفرقها فقط ولا
    يمسّ باقي التشغيلات. بنود بلا فرق لا تدخل التسوية.

    reason (اختياري): سبب فرق الجرد كما يذكره المعتمد — يُحفظ على
    التسوية الناتجة وفي سجل التدقيق؛ وبلا سبب يُستخدم بيان الجلسة.

    branch: الفرع النشط للطلب (None = كل الفروع) — جلسة فرع آخر مرفوضة.
    """
    assert_document_branch(session, branch, label="جلسة الجرد")
    locked = StockCountSession.objects.select_for_update().get(pk=session.pk)
    session.__dict__.update(locked.__dict__)
    session._state.fields_cache.clear()
    if session.status != StockCountSession.Status.REVIEW:
        raise ValueError("لا يمكن اعتماد جلسة ليست بانتظار المراجعة.")
    assert_not_self_approval(session.company_id, session.created_by_id, created_by)
    lines = list(session.lines.select_related("product", "batch").all())
    for line in lines:
        if line.product.tracking_mode == Product.TrackingMode.BATCH and not line.batch_id:
            raise ValueError(f"المنتج {line.product.name} متتبع بالتشغيلة — حدّد التشغيلة في بند الجرد قبل الاعتماد.")
        if line.batch_id and line.batch.branch_id != session.branch_id:
            raise ValueError(f"التشغيلة {line.batch.batch_number} ليست في فرع جلسة الجرد.")
    diff_lines = [line for line in lines if (line.counted_quantity or Decimal("0")) != line.system_quantity]
    if not diff_lines:
        # لا فروقات — اعتماد بلا تسوية.
        session.status = StockCountSession.Status.APPROVED
        session.save(update_fields=["status"])
        log_model_change(
            instance=session,
            fields=_STOCK_COUNT_AUDIT_FIELDS,
            action="approve",
            resource_type="stock_count_session",
            user=created_by,
            label=display_number(session),
            details={
                "adjustment": "",
                "reason": reason or session.notes,
                "lines": _count_lines_audit(session),
                "gain_value": "0",
                "loss_value": "0",
            },
        )
        return session
    number = _next_number(session.company, "adjustment_counter", "ADJ")
    adjustment = StockAdjustment.objects.create(
        company=session.company,
        branch=session.branch,
        # جلسة المخزن تُرحّل تسويتها على المخزن نفسه، فلا تُوزَّع على مخازن
        # الفرع (وهو ما يفعله الترحيل بلا مخزن).
        warehouse=session.warehouse,
        kind=StockAdjustment.Kind.COUNT,
        reason_kind=StockAdjustment.Reason.COUNT,
        number=number,
        adjustment_date=session.count_date,
        notes=f"جرد {session.number}" + (f" — {reason}" if reason else ""),
        created_by=created_by,
    )
    from .models import StockAdjustmentLine

    for line in diff_lines:
        StockAdjustmentLine.objects.create(
            adjustment=adjustment,
            product=line.product,
            batch=line.batch,
            system_quantity=line.system_quantity,
            counted_quantity=line.counted_quantity or Decimal("0"),
        )
    post_stock_adjustment(adjustment, created_by=created_by, count_session=session, warehouse=session.warehouse)
    # ضبط أرصدة التشغيلات على المعدود (بعد الترحيل).
    from .tracking import set_batch_quantity

    for line in lines:
        if line.batch_id and line.counted_quantity is not None:
            set_batch_quantity(line.batch, line.counted_quantity)
    session.adjustment = adjustment
    session.status = StockCountSession.Status.APPROVED
    session.save(update_fields=["adjustment", "status"])
    # أثر الاعتماد: من اعتمد الجرد، والتسوية الناتجة، وسبب الفرق، وكل
    # بند بكميته الدفترية والفعلية والفرق وقيمته — قبل/بعد واضحان.
    log_model_change(
        instance=session,
        fields=_STOCK_COUNT_AUDIT_FIELDS,
        action="approve",
        resource_type="stock_count_session",
        user=created_by,
        label=display_number(session),
        details={
            "adjustment": adjustment.number,
            "reason": reason or session.notes,
            "counted_by": session.created_by.username if session.created_by_id else "",
            "lines": _count_lines_audit(session),
        },
    )
    return session


@transaction.atomic
def cancel_count_session(session: StockCountSession, *, created_by=None, branch=None) -> StockCountSession:
    """إلغاء جلسة في المسودة/العدّ/المراجعة — بلا أي أثر مخزني."""
    assert_document_branch(session, branch, label="جلسة الجرد")
    # قفل الصف: إلغاء متزامن مع اعتماد كان يكتب CANCELLED فوق APPROVED
    # بعد ترحيل تسوية الجرد.
    locked = StockCountSession.objects.select_for_update().get(pk=session.pk)
    session.status = locked.status
    if session.status not in (
        StockCountSession.Status.DRAFT,
        StockCountSession.Status.COUNTING,
        StockCountSession.Status.REVIEW,
    ):
        raise ValueError("لا يمكن إلغاء جلسة معتمدة أو ملغاة.")
    from_status = session.status
    session.status = StockCountSession.Status.CANCELLED
    session.save(update_fields=["status"])
    # إلغاء جلسة كان فيها عدّ لا يضيع أثره: ما عُدّ حتى الإلغاء محفوظ
    # في الحدث مع من ألغى ومتى.
    log_model_change(
        instance=session,
        fields=_STOCK_COUNT_AUDIT_FIELDS,
        action="cancel",
        resource_type="stock_count_session",
        user=created_by,
        label=display_number(session),
        details={
            "from_status": from_status,
            "reason": session.notes,
            "lines": _count_lines_audit(session),
        },
    )
    return session


# ---------------------------------------------------------------------------
# الحزمة (ب): سجل حركة المخزون (دفتر أستاذ المخزون)
# ---------------------------------------------------------------------------


def stock_movement_ledger(
    *, company, product=None, branch=None, date_from=None, date_to=None, kind=None, warehouse=None, location=None
) -> dict:
    """دفتر حركة مخزون: رصيد افتتاحي + كل حركة (دخول/خروج) برصيد جارٍ.

    الرصيد الجاري يُحسب من StockMovement نفسها (المصدر الوحيد)،
    فلا مسار ثانٍ. التواريخ على تاريخ الحركة (تاريخ المستند)، والحركة
    بلا تاريخ مستند تُقرأ بتاريخ إنشائها.
    warehouse/location (اختياريان): تصفية الدفتر بمخزن/موقع محدد.
    """
    from django.db.models import Sum
    from django.db.models.functions import Coalesce, TruncDate
    from django.utils import timezone

    qs = StockMovement.objects.filter(company=company).annotate(
        ledger_date=Coalesce("movement_date", TruncDate("created_at"))
    )
    if product is not None:
        qs = qs.filter(product=product)
    if branch is not None:
        qs = qs.filter(branch=branch)
    if warehouse is not None:
        qs = qs.filter(warehouse=warehouse)
    if location is not None:
        qs = qs.filter(location=location)
    if kind:
        qs = qs.filter(kind=kind)
    opening = Decimal("0")
    if date_from is not None:
        opening = qs.filter(ledger_date__lt=date_from).aggregate(total=Sum("quantity"))["total"] or Decimal("0")
        qs = qs.filter(ledger_date__gte=date_from)
    if date_to is not None:
        qs = qs.filter(ledger_date__lte=date_to)
    rows = []
    running = opening
    for mv in qs.select_related("product", "branch", "warehouse", "location").order_by("ledger_date", "id"):
        running += mv.quantity
        rows.append(
            {
                "id": mv.pk,
                "date": (mv.movement_date or timezone.localtime(mv.created_at).date()).isoformat(),
                "product_id": mv.product_id,
                "product_name": mv.product.name,
                "branch_id": mv.branch_id,
                "branch_name": mv.branch.name,
                "warehouse_id": mv.warehouse_id,
                "warehouse_name": mv.warehouse.name if mv.warehouse_id else None,
                "location_id": mv.location_id,
                "location_name": mv.location.name if mv.location_id else None,
                "kind": mv.kind,
                "kind_display": mv.get_kind_display(),
                "quantity_in": str(mv.quantity) if mv.quantity > 0 else "0",
                "quantity_out": str(-mv.quantity) if mv.quantity < 0 else "0",
                "unit_cost": str(mv.unit_cost),
                "total_cost": str(mv.total_cost),
                "source_type": mv.source_type,
                "source_id": mv.source_id,
                "balance": str(running),
            }
        )
    return {
        "opening_balance": str(opening),
        "closing_balance": str(running),
        "count": len(rows),
        "rows": rows,
    }


# ---------------------------------------------------------------------------
# تحويل مخزون بخطوتين: شحن إلى مخزن عابر ثم استلام مؤكد من الوجهة
# ---------------------------------------------------------------------------


def ensure_transit_warehouse(company, branch):
    """مخزن عابر «في الطريق» لفرع الوجهة — يُنشأ عند أول شحن.

    رصيده ظاهر في تقارير المخزون كمخزون عابر (is_transit) لا متاح
    للبيع: البيع يصرف من مخزن الفرع الافتراضي/المحدد لا منه.
    """
    from warehouses.models import Warehouse

    existing = (
        Warehouse.objects.filter(company=company, branch=branch, is_transit=True, is_active=True).order_by("id").first()
    )
    if existing is not None:
        return existing
    code = "TRANSIT"
    if Warehouse.objects.filter(company=company, code=code).exists():
        code = f"TRANSIT-{branch.pk}"
    warehouse, _ = Warehouse.objects.get_or_create(
        company=company,
        code=code,
        defaults={
            "branch": branch,
            "name": "مخزن عابر — في الطريق",
            "is_transit": True,
            "is_default": False,
            "is_active": True,
        },
    )
    if warehouse.branch_id != branch.pk or not warehouse.is_transit:
        raise ValueError("تعذّر تجهيز المخزن العابر لفرع الوجهة — راجع أكواد المخازن.")
    return warehouse


def _batch_layers_present(*, company, branch, product, warehouse, batch):
    """هل للتشغيلة طبقات تكلفة في هذا المخزن؟

    رصيد تشغيلة بلا طبقات موسومة بها (مخزون قديم أُدخل يدويًا، أو طريقة
    تكلفة لا تنشئ طبقات) يُنقل FIFO كما كان بدل رفض الشحن؛ والوسم على
    طبقات الوجهة يبقى بالتشغيلة نفسها.
    """
    if batch is None:
        return False
    qs = StockCostLayer.objects.filter(company=company, branch=branch, product=product, batch=batch, quantity__gt=0)
    qs = qs.filter(warehouse__isnull=True) if warehouse is None else qs.filter(warehouse=warehouse)
    return qs.exists()


def _shipped_source_batch(transfer, line, item):
    """تشغيلة فرع المصدر التي وُسمت بها طبقات الشحن (تشغيلة العابر).

    الشحن ينقل الطبقات إلى المخزن العابر موسومة بتشغيلة المصدر؛ الاستلام
    يستهلك نفس التشغيلة حتى يخرج كل شريحة بتكلفتها. البحث بالمعرّف
    المحفوظ على البند، وبالرقم في فرع المصدر كاحتياط لبند قديم.
    """
    rows = ProductBatch.objects.filter(company=transfer.company, product=line.product)
    batch_id = item.get("batch_id")
    if batch_id:
        row = rows.filter(pk=batch_id).first()
        if row is not None:
            return row
    return rows.filter(branch=transfer.from_branch, batch_number=item["batch_number"]).order_by("id").first()


def _transfer_ship_source_base(transfer, line, product_line_counts):
    """معرّف مصدر طبقات الشحن لبند التحويل في المخزن العابر.

    الشحن يكتب source_type="stock_transfer" وsource_id=رقم التحويل؛ وعند
    تكرار الصنف في نفس التحويل يُميَّز البند بمعرّفه حتى لا تشترك بنود
    الصنف الواحد في طبقة واحدة فيخلط استلامُ بندٍ تكلفةَ بندٍ آخر.
    """
    if product_line_counts.get(line.product_id, 1) == 1:
        return transfer.number
    return f"{transfer.number}#L{line.pk}"


def _transfer_ship_sources(transfer, line, base):
    """مصادر طبقات هذا البند في المخزن العابر، وبها كمية متبقية، بالترتيب.

    الاستلام يقيّد استهلاكه بطبقات شحنته هو — لا بأقدم طبقة في العابر —
    فشحنتان لنفس الصنف في العابر تستلم كل واحدة بتكلفتها ولو استُلمت
    الثانية أولًا. الترتيب يطابق ترتيب شرائح الشحن (source_id أو source_id#n)
    حتى يجد استلامٌ جزئيٌّ لاحق الشريحة التي بقيت لها كمية.
    """
    rows = (
        StockCostLayer.objects.filter(
            company=transfer.company,
            branch=transfer.to_branch,
            warehouse=transfer.transit_warehouse,
            product=line.product,
            source_type="stock_transfer",
            quantity__gt=0,
        )
        .filter(models_Q(source_id=base) | models_Q(source_id__startswith=f"{base}#"))
        .order_by("received_date", "id")
        .values_list("source_id", flat=True)
    )
    return list(dict.fromkeys(rows))


def _validate_transfer_serials(line) -> list:
    """سيريالات بند تحويل: بلا تكرار وعددها يساوي الكمية تمامًا.

    التكرار (مثل ["S1", "S1"] لكمية 2) كان يمرّ لأن فحص العدد
    وحده يطابق، بينما السجل الواحد لا يمثل وحدتين — فيتحرك
    الرصيد بكمية لا يقابلها سيريالات حقيقية.
    """
    serials = [str(s).strip() for s in (line.serial_numbers or []) if str(s).strip()]
    if len(set(serials)) != len(serials):
        raise ValueError(f"أرقام سيريال مكررة للمنتج {line.product.name} — كل وحدة بسيريال مختلف.")
    if len(serials) != serial_units(line.product, line.quantity) or Decimal(len(serials)) != line.quantity:
        raise ValueError(
            f"عدد السيريالات للمنتج {line.product.name} ({len(serials)}) لا يساوي الكمية ({line.quantity})."
        )
    return serials


@transaction.atomic
def ship_stock_transfer(transfer: StockTransfer, *, created_by=None, shipped_date=None) -> StockTransfer:
    """شحن تحويل (الخطوة الأولى): خروج الكمية من المصدر إلى مخزن عابر.

    الكمية والتكلفة تنتقلان عبر محرك التكلفة إلى المخزن العابر
    التابع لفرع الوجهة فتظهر «في الطريق» في تقارير المخزون، ولا
    تصل مخزن الوجهة ولا تشغيلاتها/سيريالاتها إلا بتأكيد الاستلام.
    التشغيلة تُخصم من المصدر عند الشحن وتُسجَّل على البند؛
    والسيريالات تصبح «في الطريق» فلا تُباع من أي فرع.
    """
    # قفل صف التحويل قبل فحص الحالة كما في الترحيل والاستلام: شحن
    # متزامن مع ترحيل يرى الحالة بعد الأول فيُرفض.
    locked = StockTransfer.objects.select_for_update().get(pk=transfer.pk)
    transfer.__dict__.update(locked.__dict__)
    transfer._state.fields_cache.clear()
    if transfer.status != StockTransfer.Status.DRAFT:
        raise ValueError("لا يمكن شحن تحويل ليس مسودة.")
    # رقم المستند يُمنح عند الشحن (A9): بلا رقم كانت حركات المخزون
    # وقيد 1200/1900 تُرحَّل بمصدر فارغ، فلا يمكن تتبعها لمستندها.
    assert_not_before_last_numbered(
        transfer.company,
        StockTransfer,
        "transfer_date",
        transfer.transfer_date,
        label="تحويل المخزون",
        exclude_pk=transfer.pk,
    )
    assign_number(transfer, "transfer_counter", "TRF")
    transfer.save(update_fields=["number"])
    lines = list(transfer.lines.select_related("product").all())
    if not lines:
        raise ValueError("التحويل بلا بنود.")
    product_line_counts = {}
    for row in lines:
        product_line_counts[row.product_id] = product_line_counts.get(row.product_id, 0) + 1
    from warehouses.services import resolve_warehouse

    from_warehouse = resolve_warehouse(transfer.company, transfer.from_branch, transfer.from_warehouse)
    to_warehouse = resolve_warehouse(transfer.company, transfer.to_branch, transfer.to_warehouse)
    transit = ensure_transit_warehouse(transfer.company, transfer.to_branch)
    if from_warehouse is not None and from_warehouse.pk == transit.pk:
        raise ValueError("مخزن المصدر هو المخزن العابر نفسه — لا شحن منه.")
    if to_warehouse is not None and to_warehouse.pk == transit.pk:
        raise ValueError("مخزن الوجهة لا يمكن أن يكون المخزن العابر — حدّد مخزن الوجهة الفعلي.")
    if transfer.from_branch_id == transfer.to_branch_id:
        if (from_warehouse is None and to_warehouse is None) or (
            from_warehouse is not None and to_warehouse is not None and from_warehouse.pk == to_warehouse.pk
        ):
            raise ValueError("تحويل داخل الفرع نفسه يحتاج مخزنين مختلفين للمصدر والوجهة.")

    journal_total = Decimal("0")
    journal_entries = []
    for line in lines:
        if line.product.company_id != transfer.company_id:
            raise ValueError(f"المنتج {line.product.name} لا ينتمي إلى شركة التحويل.")
        if line.quantity <= 0:
            raise ValueError(f"كمية بند {line.product.name} يجب أن تكون أكبر من صفر.")
        if line.product.tracking_mode == Product.TrackingMode.SERIAL:
            _validate_transfer_serials(line)
        tracking = line.product.tracking_mode
        # التشغيلات تُستهلك من المصدر أولًا، ثم تُنقل كل شريحة وحدها إلى
        # المخزن العابر موسومة بتشغيلتها. النقل بلا تشغيلة كان يترك طبقات
        # العابر بلا وسم، فيصل الاستلام إلى الوجهة بطبقات لا تحمل تشغيلة
        # ويبقى رصيد تشغيلة الوجهة بلا طبقات — فيُرفض البيع منها بـ«طبقات
        # تكلفة التشغيلة غير كافية» رغم وجود الكمية.
        consumed = []
        if tracking == Product.TrackingMode.BATCH:
            from .tracking import consume_batch, consume_batch_fifo

            if line.batch_id:
                consume_batch(
                    line.batch,
                    line.quantity,
                    product=line.product,
                    branch=transfer.from_branch,
                    company=transfer.company,
                )
                consumed = [(line.batch, line.quantity)]
            else:
                consumed = consume_batch_fifo(
                    company=transfer.company,
                    branch=transfer.from_branch,
                    product=line.product,
                    quantity=line.quantity,
                )
        moves = consumed or [(None, line.quantity)]
        total = Decimal("0")
        # هوية شحن البند في طبقات العابر: رقم التحويل، ويُميَّز بالبند عند
        # تكرار الصنف في نفس التحويل حتى لا يشترك بندان في طبقة واحدة.
        ship_source_base = _transfer_ship_source_base(transfer, line, product_line_counts)
        for index, (chunk_batch, chunk_quantity) in enumerate(moves, start=1):
            total += transfer_stock(
                company=transfer.company,
                from_branch=transfer.from_branch,
                to_branch=transfer.to_branch,
                product=line.product,
                quantity=chunk_quantity,
                source_type="stock_transfer",
                movement_date=transfer.transfer_date,
                # مصدر مميّز لكل شريحة: تسوية قيمة طبقات الوجهة تُحسب لكل
                # (source_type، source_id)، فمشاركة المصدر بين شريحتين
                # كانت تُعيد ضبط مجموع الشريحة الأولى على قيمة الثانية.
                source_id=(ship_source_base if len(moves) == 1 else f"{ship_source_base}#{index}"),
                created_by=created_by,
                from_warehouse=from_warehouse,
                to_warehouse=transit,
                batch=(
                    chunk_batch
                    if _batch_layers_present(
                        company=transfer.company,
                        branch=transfer.from_branch,
                        product=line.product,
                        warehouse=from_warehouse,
                        batch=chunk_batch,
                    )
                    else None
                ),
                to_batch=chunk_batch,
            )
        # التكلفة انتقلت للمخزن العابر التابع لفرع الوجهة عند
        # الشحن، فالقيد هنا؛ الاستلام داخل فرع الوجهة بلا قيد.
        # القيد يُرحَّل **مرة واحدة بعد اللوب**: قيد لكل بند بنفس
        # source_id كان يولّد عدة قيود لنفس المستند، فيصعب عكسه ويلخبط
        # مطابقة القيد بالمستند.
        journal_total += total
        journal_entries.append((line.product, total))
        if tracking == Product.TrackingMode.BATCH:
            line.shipped_batches = [
                {
                    "batch_id": batch.pk,
                    "batch_number": batch.batch_number,
                    "expiry_date": batch.expiry_date.isoformat() if batch.expiry_date else None,
                    "quantity": str(qty),
                    "unit_cost": str(batch.unit_cost),
                    "received_quantity": "0",
                }
                for batch, qty in consumed
            ]
        elif tracking == Product.TrackingMode.SERIAL:
            serials = _validate_transfer_serials(line)
            rows = list(
                ProductSerial.objects.select_for_update().filter(company=transfer.company, serial_number__in=serials)
            )
            by_number = {row.serial_number: row for row in rows}
            for number in serials:
                row = by_number.get(number)
                if row is None:
                    raise ValueError(f"السيريال {number} غير موجود.")
                if row.product_id != line.product_id:
                    raise ValueError(f"السيريال {number} لا يخص المنتج {line.product.name}.")
                if row.branch_id != transfer.from_branch_id:
                    raise ValueError(f"السيريال {number} ليس في فرع المصدر.")
                if row.status != ProductSerial.Status.AVAILABLE:
                    raise ValueError(f"السيريال {number} ليس متاحًا للشحن (حالته: {row.get_status_display()}).")
            for row in rows:
                row.status = ProductSerial.Status.IN_TRANSIT
                # CAR-11: الكمية عند الشحن تنتقل إلى مخزن عبور **فرع
                # الوجهة**، فالسيريال يتبعها إلى فرع الوجهة (وهو في الطريق)
                # بدل أن يبقى في فرع المصدر: بقاؤه كان يقسم تقارير الفرعين
                # بين مخزون في فرع وسيريال في فرع آخر، ويظهر الفرق صريحًا
                # في تحويل عابر لرأس السنة. الاستلام يكتفي بتحويل الحالة.
                row.branch = transfer.to_branch
                row.save(update_fields=["status", "branch"])
            # NCAR-2: سجل السيارة يتبع سيريالها لفرع الوجهة عند الشحن
            # (نفس لحظة انتقال السيريال)، فلا يبقى في فرع المصدر.
            from .tracking import sync_vehicle_branch

            sync_vehicle_branch(
                company=transfer.company,
                product=line.product,
                serial_numbers=serials,
                to_branch=transfer.to_branch,
            )
        line.unit_cost = (total / line.quantity).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        line.shipped_quantity = line.quantity
        line.received_quantity = Decimal("0")
        line.received_serial_numbers = []
        line.save(
            update_fields=[
                "unit_cost",
                "shipped_quantity",
                "received_quantity",
                "shipped_batches",
                "received_serial_numbers",
            ]
        )
    _post_transfer_journal(
        transfer,
        journal_total,
        shipped_date or transfer.transfer_date,
        created_by,
        entries=journal_entries,
    )
    transfer.transit_warehouse = transit
    transfer.shipped_date = shipped_date or transfer.transfer_date
    transfer.status = StockTransfer.Status.IN_TRANSIT
    transfer.has_discrepancy = False
    transfer.save(update_fields=["transit_warehouse", "shipped_date", "status", "has_discrepancy"])
    log_action(
        user=created_by,
        company=transfer.company,
        action="ship",
        resource_type="stock_transfer",
        object_id=transfer.pk,
        branch=getattr(transfer, "branch", None),
        label=display_number(transfer),
        details={"to_branch": transfer.to_branch.name},
    )
    return transfer


@transaction.atomic
def receive_stock_transfer(
    transfer: StockTransfer,
    *,
    lines_data,
    receipt_date=None,
    received_by=None,
    received_by_name="",
    close_transfer=False,
    notes="",
    created_by=None,
) -> StockTransferReceipt:
    """استلام تحويل مشحون (الخطوة الثانية): تأكيد الوجهة لما وصلها.

    lines_data: [{transfer_line: id, quantity_received: كمية,
    serial_numbers: [...] (اختياري للمتتبع بالسيريال)}]
    الاستلام الجزئي مسموح والباقي يبقى في المخزن العابر؛ الزائد
    عن المشحون يُرفض؛ وإغلاق التحويل بنقص يُسجّل الفرق على بنود
    الاستلام ويعلّم التحويل — والنقص يبقى في المخزن العابر ظاهرًا
    (لا شطب صامت)، ويجوز استلامه لاحقًا إن وصل فعلًا.
    """
    # قفل سجل التحويل وإعادة قراءته داخل المعاملة قبل أي حركة:
    # استلامان متزامنان لنفس الكمية كانا يقرآن المتبقي القديم
    # معًا فيتكرر الاستلام. الثاني ينتظر التزام الأول ثم يرى
    # الحالة/الكميات المحدثة فيُرفض إن لم يتبقَّ شيء.
    transfer = (
        StockTransfer.objects.select_for_update(of=("self",))
        .select_related("company", "from_branch", "to_branch", "from_warehouse", "to_warehouse", "transit_warehouse")
        .get(pk=transfer.pk)
    )
    receivable = (
        StockTransfer.Status.IN_TRANSIT,
        StockTransfer.Status.PARTIALLY_RECEIVED,
        StockTransfer.Status.RECEIVED_WITH_DISCREPANCY,
    )
    if transfer.status not in receivable:
        raise ValueError("هذا التحويل ليس مشحونًا بانتظار الاستلام.")
    if not lines_data:
        raise ValueError("الاستلام يحتاج بندًا واحدًا على الأقل بكمية مستلمة.")
    if transfer.transit_warehouse_id is None:
        raise ValueError("التحويل المشحون بلا مخزن عابر — لا يمكن تأكيد الاستلام.")
    from warehouses.services import resolve_warehouse

    to_warehouse = resolve_warehouse(transfer.company, transfer.to_branch, transfer.to_warehouse)
    if to_warehouse is not None and to_warehouse.pk == transfer.transit_warehouse_id:
        raise ValueError("مخزن الوجهة هو المخزن العابر نفسه — حدّد مخزن الوجهة الفعلي على التحويل.")

    # قفل البنود بترتيب ثابت وإعادة قراءة كمياتها المشحونة/
    # المستلمة تحت قفل التحويل — لا اعتماد على نسخة الواجهة.
    transfer_lines = {
        line.pk: line
        for line in StockTransferLine.objects.select_for_update(of=("self",))
        .select_related("product")
        .filter(transfer=transfer)
        .order_by("pk")
    }
    product_line_counts = {}
    for row in transfer_lines.values():
        product_line_counts[row.product_id] = product_line_counts.get(row.product_id, 0) + 1
    seen = set()
    prepared = []
    for entry in lines_data:
        line_id = entry.get("transfer_line") or entry.get("transfer_line_id")
        line = transfer_lines.get(line_id)
        if line is None:
            raise ValueError("بند استلام لا ينتمي إلى هذا التحويل.")
        if line.pk in seen:
            raise ValueError(f"بند {line.product.name} مكرر في الاستلام نفسه.")
        seen.add(line.pk)
        qty = Decimal(str(entry.get("quantity_received", "0")))
        if qty <= 0:
            raise ValueError(f"الكمية المستلمة من {line.product.name} يجب أن تكون أكبر من صفر.")
        remaining = line.shipped_quantity - line.received_quantity
        if qty > remaining:
            raise ValueError(
                f"الكمية المستلمة من {line.product.name} ({qty}) تتجاوز المتبقي في الطريق "
                f"({remaining} من المشحون {line.shipped_quantity}) — الزيادة لا تُقبل بصمت."
            )
        prepared.append((line, qty, entry))

    receipt = StockTransferReceipt.objects.create(
        company=transfer.company,
        transfer=transfer,
        number="",
        receipt_date=receipt_date or clock_today(),
        received_by=received_by,
        received_by_name=received_by_name or "",
        close_transfer=bool(close_transfer),
        notes=notes or "",
        created_by=created_by,
    )
    receipt.number = f"TRR-{receipt.pk:05d}"
    receipt.save(update_fields=["number"])

    for line, qty, entry in prepared:
        tracking = line.product.tracking_mode
        received_serials = []
        shipped_batches = []
        # حركة استلام لكل تشغيلة مشحونة: تشغيلة العابر ← تشغيلة الوجهة،
        # حتى تصل طبقات الوجهة موسومة بتشغيلتها وبتكلفتها هي — لا أقدم
        # طبقة في المخزن العابر.
        moves = []
        if tracking == Product.TrackingMode.BATCH:
            shipped_batches = [dict(item) for item in (line.shipped_batches or [])]
            remaining_qty = qty
            for item in shipped_batches:
                if remaining_qty <= 0:
                    break
                item_remaining = Decimal(str(item["quantity"])) - Decimal(str(item.get("received_quantity", "0")))
                if item_remaining <= 0:
                    continue
                take = min(item_remaining, remaining_qty)
                expiry = item.get("expiry_date")
                from .tracking import receive_batch

                dest_batch = receive_batch(
                    company=transfer.company,
                    branch=transfer.to_branch,
                    product=line.product,
                    batch_number=item["batch_number"],
                    expiry_date=datetime.date.fromisoformat(expiry) if expiry else None,
                    quantity=take,
                    unit_cost=Decimal(str(item.get("unit_cost") or "0")),
                )
                item["received_quantity"] = str(Decimal(str(item.get("received_quantity", "0"))) + take)
                remaining_qty -= take
                moves.append((_shipped_source_batch(transfer, line, item), dest_batch, take))
            if remaining_qty > 0:
                raise ValueError(f"تشغيلات {line.product.name} المشحونة لا تغطي الكمية المستلمة.")
        # طبقات شحنة هذا البند في العابر: الاستلام يستهلكها هي لا أقدم
        # طبقة في المخزن — شحنتان لنفس الصنف في العابر كانت الثانية تستلم
        # بتكلفة الأولى (فرق ٤٠٠ في السيناريو).
        ship_base = _transfer_ship_source_base(transfer, line, product_line_counts)
        ship_sources = _transfer_ship_sources(transfer, line, ship_base)
        if moves:
            for index, (source_batch, dest_batch, take) in enumerate(moves, start=1):
                ship_source = ship_sources[index - 1] if index <= len(ship_sources) else None
                transfer_stock(
                    company=transfer.company,
                    from_branch=transfer.to_branch,
                    to_branch=transfer.to_branch,
                    product=line.product,
                    quantity=take,
                    source_type="stock_transfer_receipt",
                    movement_date=receipt.receipt_date,
                    # مصدر مميّز لكل شريحة — تسوية قيمة الطبقات تُحسب لكل
                    # (source_type، source_id).
                    source_id=(receipt.number if len(moves) == 1 else f"{receipt.number}#{index}"),
                    created_by=created_by,
                    from_warehouse=transfer.transit_warehouse,
                    to_warehouse=to_warehouse,
                    from_source_type=("stock_transfer" if ship_source else None),
                    from_source_id=ship_source,
                    strict_layers=bool(ship_source),
                    batch=(
                        source_batch
                        if _batch_layers_present(
                            company=transfer.company,
                            branch=transfer.to_branch,
                            product=line.product,
                            warehouse=transfer.transit_warehouse,
                            batch=source_batch,
                        )
                        else None
                    ),
                    to_batch=dest_batch,
                )
        else:
            ship_source = ship_sources[0] if len(ship_sources) == 1 else None
            transfer_stock(
                company=transfer.company,
                from_branch=transfer.to_branch,
                to_branch=transfer.to_branch,
                product=line.product,
                quantity=qty,
                source_type="stock_transfer_receipt",
                movement_date=receipt.receipt_date,
                source_id=receipt.number,
                created_by=created_by,
                from_warehouse=transfer.transit_warehouse,
                to_warehouse=to_warehouse,
                from_source_type=("stock_transfer" if ship_source else None),
                from_source_id=ship_source,
                strict_layers=bool(ship_source),
            )
        if tracking == Product.TrackingMode.BATCH:
            line.shipped_batches = shipped_batches
        elif tracking == Product.TrackingMode.SERIAL:
            shipped_serials = [str(s).strip() for s in (line.serial_numbers or []) if str(s).strip()]
            already = [str(s) for s in (line.received_serial_numbers or [])]
            chosen = [str(s).strip() for s in (entry.get("serial_numbers") or []) if str(s).strip()]
            if len(set(chosen)) != len(chosen):
                raise ValueError(f"أرقام سيريال مكررة في استلام {line.product.name} — كل وحدة بسيريال مختلف.")
            if not chosen:
                chosen = [s for s in shipped_serials if s not in already][: serial_units(line.product, qty)]
            if len(chosen) != serial_units(line.product, qty) or Decimal(len(chosen)) != qty:
                raise ValueError(
                    f"عدد السيريالات المستلمة للمنتج {line.product.name} ({len(chosen)}) "
                    f"لا يساوي الكمية المستلمة ({qty})."
                )
            for number in chosen:
                if number not in shipped_serials:
                    raise ValueError(f"السيريال {number} لم يُشحن في هذا التحويل.")
                if number in already:
                    raise ValueError(f"السيريال {number} استُلم بالفعل في استلام سابق.")
            rows = list(
                ProductSerial.objects.select_for_update().filter(company=transfer.company, serial_number__in=chosen)
            )
            by_number = {row.serial_number: row for row in rows}
            for number in chosen:
                row = by_number.get(number)
                if row is None or row.status != ProductSerial.Status.IN_TRANSIT:
                    raise ValueError(f"السيريال {number} ليس في الطريق — لا يمكن تأكيد استلامه.")
                row.branch = transfer.to_branch
                row.status = ProductSerial.Status.AVAILABLE
                row.save(update_fields=["branch", "status"])
            # NCAR-2: تأكيد الاستلام يعيد تأكيد فرع السيارة (شحنات
            # قديمة شُحنت قبل المزامنة تتصحح عند استلامها).
            from .tracking import sync_vehicle_branch

            sync_vehicle_branch(
                company=transfer.company,
                product=line.product,
                serial_numbers=chosen,
                to_branch=transfer.to_branch,
            )
            received_serials = chosen
            line.received_serial_numbers = already + chosen
        line.received_quantity += qty
        line.save(update_fields=["received_quantity", "shipped_batches", "received_serial_numbers"])
        StockTransferReceiptLine.objects.create(
            receipt=receipt,
            transfer_line=line,
            quantity_received=qty,
            cumulative_received=line.received_quantity,
            shortage_quantity=line.shipped_quantity - line.received_quantity,
            serial_numbers=received_serials,
        )

    # استعلام جديد لا ذاكرة prefetch: بنود الواجهة قد تكون مخزنة
    # مؤقتًا قبل تحديث الكميات المستلمة في هذا الاستلام.
    all_lines = list(StockTransferLine.objects.filter(transfer=transfer))
    fully_received = all(line.received_quantity >= line.shipped_quantity for line in all_lines)
    if fully_received:
        transfer.status = StockTransfer.Status.RECEIVED
        transfer.has_discrepancy = False
    elif close_transfer:
        # إغلاق بنقص: الفرق مُسجَّل على بنود الاستلام والتحويل
        # مُعلَّم، والنقص باقٍ في المخزن العابر — لا يُمتص بصمت.
        transfer.status = StockTransfer.Status.RECEIVED_WITH_DISCREPANCY
        transfer.has_discrepancy = True
    else:
        transfer.status = StockTransfer.Status.PARTIALLY_RECEIVED
    transfer.save(update_fields=["status", "has_discrepancy"])
    log_action(
        user=created_by,
        company=transfer.company,
        action="receive",
        resource_type="stock_transfer",
        object_id=transfer.pk,
        branch=getattr(transfer, "branch", None),
        label=display_number(transfer),
        details={"receipt": receipt.number, "status": transfer.status},
    )
    return receipt


# ---------------------------------------------------------------------------
# تقييم المخزون بصافي القيمة البيعية (NRV)
# ---------------------------------------------------------------------------


def _transfer_reversal_source_layers(transfer, source_lines, received_path):
    """طبقات الوجهة التي أنشأها التحويل الأصلي، لكل بند، بترتيب الصرف.

    تعيد {معرّف البند: [معرّفات الطبقات]} أو {البند: None} للبند الذي
    لا طبقات موسومة له (رصيد قديم بلا طبقات) فيبقى العكس على FIFO.
    الطبقات الموسومة لا تكفي للكمية المطلوبة ⇒ رفض صريح: جزء منها صُرف
    بعد التحويل، فالعكس بتكلفة تقديرية يخلط تكلفة شحنة بأخرى.
    """
    from django.db.models import Q

    from retail.models import StockCostLayer, StockTransferReceipt

    receipts = list(StockTransferReceipt.objects.filter(transfer=transfer).order_by("pk"))
    tags = []
    if transfer.number:
        tags.append(("stock_transfer", transfer.number))
        tags.extend(("stock_transfer_receipt", row.number) for row in receipts if row.number)
    if not tags:
        return {line.pk: None for line in source_lines}
    tagged = Q()
    for source_type, source_id in tags:
        tagged |= Q(source_type=source_type, source_id=source_id)
        tagged |= Q(source_type=source_type, source_id__startswith=f"{source_id}#")
    base = StockCostLayer.objects.filter(
        company=transfer.company,
        branch=transfer.to_branch,
        quantity__gt=0,
    ).filter(tagged)
    if transfer.to_warehouse_id is not None:
        base = base.filter(warehouse_id=transfer.to_warehouse_id)
    elif transfer.transit_warehouse_id is not None:
        # العابر ليس مخزن الوجهة: كميته شحنت ولم تُستلم.
        base = base.exclude(warehouse_id=transfer.transit_warehouse_id)
    result = {}
    for line in source_lines:
        quantity = line.received_quantity if received_path else line.quantity
        if quantity is None or Decimal(str(quantity)) <= 0:
            result[line.pk] = None
            continue
        rows = base.filter(product=line.product)
        if line.batch_id:
            rows = rows.filter(batch_id=line.batch_id)
        rows = list(rows.order_by("received_date", "id"))
        if not rows:
            result[line.pk] = None
            continue
        remaining = Decimal(str(quantity))
        chosen = []
        for layer in rows:
            if remaining <= 0:
                break
            take = min(layer.quantity, remaining)
            chosen.append(layer.pk)
            remaining -= take
        if remaining > 0:
            raise ValueError(
                f"طبقات التحويل الأصلية من {line.product.name} في الوجهة لم تعد تكفي للعكس "
                f"(المتاح {Decimal(str(quantity)) - remaining}، المطلوب {quantity}) — "
                "صُرف جزء منها بعد التحويل؛ اعكس الحركات اللاحقة أولًا."
            )
        result[line.pk] = chosen
    return result


def _transfer_shortage_sources(transfer, line, *, product_line_counts):
    """شرائح العجز المتبقية في المخزن العابر، بمصدر شحنها وكميتها وتشغيلتها.

    العجز (المشحون − المستلم) لم يصل الوجهة أبدًا، فطبقاته باقية في المخزن
    العابر موسومة بمصدر شحنها (رقم التحويل أو رقمه#الشريحة). تُقرأ هي بعينها
    حتى يُستهلك كل شريحة بمصدرها الصريح (strict_layers) فلا يسحب العكس طبقة
    شحنة أخرى في العابر.
    """

    shortage = Decimal(str(line.shipped_quantity or 0)) - Decimal(str(line.received_quantity or 0))
    if shortage <= 0 or transfer.transit_warehouse_id is None:
        return []
    base = _transfer_ship_source_base(transfer, line, product_line_counts)
    plan = []
    remaining = shortage
    for source_id in _transfer_ship_sources(transfer, line, base):
        if remaining <= 0:
            break
        layers = list(
            StockCostLayer.objects.filter(
                company=transfer.company,
                branch=transfer.to_branch,
                warehouse=transfer.transit_warehouse,
                product=line.product,
                source_type="stock_transfer",
                source_id=source_id,
                quantity__gt=0,
            ).order_by("received_date", "id")
        )
        available = sum((layer.quantity for layer in layers), Decimal("0"))
        if available <= 0:
            continue
        take = min(available, remaining)
        plan.append({"source_id": source_id, "quantity": take, "batch": layers[0].batch})
        remaining -= take
    return plan


def _return_transfer_shortage(original, line, *, reversal, product_line_counts, created_by=None, entry_date=None):
    """إرجاع عجز التحويل من المخزن العابر إلى مخزن المصدر عند العكس.

    العكس كان يرجّع المستلم وحده، فيبقى العجز (المشحون − المستلم) معلقًا في
    المخزن العابر أبدًا: كمية وهمية في تقارير المخزون وقيمة في 1200 بلا بضاعة
    تقابلها. العكس الآن يعيد العجز أيضًا — كل شريحة من طبقات شحنها هي
    بتكلفتها — فيعود المخزن العابر صفرًا وترجع حصة فرع الوجهة من 1200 كاملة.

    يعيد (قيمة ما رجع، فرق تقريبه) أو None إن لم يكن على البند عجز.
    """
    plan = _transfer_shortage_sources(original, line, product_line_counts=product_line_counts)
    if not plan:
        return None
    from warehouses.services import resolve_warehouse

    source_warehouse = resolve_warehouse(original.company, original.from_branch, original.from_warehouse)
    total = Decimal("0")
    rounding = Decimal("0")
    for chunk in plan:
        detail = transfer_stock(
            company=original.company,
            from_branch=original.to_branch,
            to_branch=original.from_branch,
            product=line.product,
            quantity=chunk["quantity"],
            source_type="stock_transfer_shortage_return",
            source_id=str(reversal.pk),
            created_by=created_by,
            from_warehouse=original.transit_warehouse,
            to_warehouse=source_warehouse,
            batch=chunk["batch"],
            to_batch=chunk["batch"],
            from_source_type="stock_transfer",
            from_source_id=chunk["source_id"],
            strict_layers=True,
            detail=True,
            movement_date=entry_date,
        )
        total += detail["total"]
        rounding += detail["rounding_difference"]
        if chunk["batch"] is not None:
            # رصيد التشغيلة محفوظ على مستوى الفرع لا المخزن: الشحن خصمه من
            # فرع المصدر، فالإرجاع يزيده فيه بنفس التشغيلة.
            from .tracking import receive_batch

            receive_batch(
                company=original.company,
                branch=original.from_branch,
                product=line.product,
                batch_number=chunk["batch"].batch_number,
                expiry_date=chunk["batch"].expiry_date,
                quantity=chunk["quantity"],
            )
    if line.product.tracking_mode == Product.TrackingMode.SERIAL:
        # سيريالات العجز بقيت «في الطريق» في فرع الوجهة؛ العكس يرجعها لمخزن
        # المصدر متاحة، وإلا بقيت محجوزة في الطريق بلا مستند يلمّها.
        received = {str(number) for number in (line.received_serial_numbers or [])}
        pending = [str(number) for number in (line.serial_numbers or []) if str(number) not in received]
        pending = pending[: int(Decimal(str(line.shipped_quantity or 0)) - Decimal(str(line.received_quantity or 0)))]
        if pending:
            rows = list(
                ProductSerial.objects.select_for_update().filter(company=original.company, serial_number__in=pending)
            )
            for row in rows:
                if row.status == ProductSerial.Status.IN_TRANSIT:
                    row.branch = original.from_branch
                    row.status = ProductSerial.Status.AVAILABLE
                    row.save(update_fields=["branch", "status"])
            if rows:
                from .tracking import sync_vehicle_branch

                sync_vehicle_branch(
                    company=original.company,
                    product=line.product,
                    serial_numbers=pending,
                    to_branch=original.from_branch,
                )
    return (total, rounding)


@transaction.atomic
def reverse_stock_transfer(transfer: StockTransfer, *, created_by=None, reason="", entry_date=None) -> StockTransfer:
    """عكس تحويل مخزون مرحّل/مستلم بمستند عكسي مرتبط (بند ٩).

    entry_date: تاريخ حركة التحويل العكسي وقيده؛ عند غيابه يبقى السلوك القديم كما هو.

    العكس تحويل مستقل برقمه وحركته وقيده، اتجاهه معاكس (الوجهة ← المصدر)
    ويشير للأصل في `reversal_of`، فالأصل لا يُعكس مرتين — قيد قاعدة
    (`uq_retail_stocktransfer_reversal_once`) لا فحص خدمة فقط.

    - تحويل مرحّل بخطوة واحدة: يُعكس بكامل كميات بنوده.
    - تحويل مستلم (كليًا أو بفرق): يُعكس بالمستلم فقط — النقص لم يصل
      الوجهة أصلًا فما فيش ما يُعاد منها.
    - مسودة: تُحذف لا تُعكس. مشحون ولم يُستلم: البضاعة في الطريق، فالعكس
      بلا معنى — يُستلم أولًا ثم يُعكس.
    """
    locked = StockTransfer.objects.select_for_update().get(pk=transfer.pk)
    transfer.__dict__.update(locked.__dict__)
    transfer._state.fields_cache.clear()
    if locked.status == StockTransfer.Status.REVERSED:
        raise ValueError("التحويل معكوس بالفعل.")
    if locked.status == StockTransfer.Status.DRAFT:
        raise ValueError("المسودة لا تُعكس — احذفها.")
    if locked.status in (
        StockTransfer.Status.IN_TRANSIT,
        StockTransfer.Status.PARTIALLY_RECEIVED,
    ):
        raise ValueError("التحويل ما زال في الطريق — استلمه بالكامل أولًا ثم اعكسه.")
    if StockTransfer.objects.filter(reversal_of=locked).exists():
        raise ValueError("لهذا التحويل مستند عكس بالفعل — لا يُعكس مرتين.")
    if not (reason or "").strip():
        raise ValueError("سبب عكس التحويل مطلوب.")
    if isinstance(entry_date, str):
        entry_date = datetime.date.fromisoformat(entry_date.strip()) if entry_date.strip() else None
    elif isinstance(entry_date, datetime.datetime):
        entry_date = entry_date.date()
    if entry_date is not None and entry_date < locked.transfer_date:
        raise ValueError(
            f"تاريخ العكس ({fmt_date_ar(entry_date)}) يسبق تاريخ التحويل الأصلي "
            f"({fmt_date_ar(locked.transfer_date)}) — لا يمكن ترحيل عكس مستند بتاريخ قبل وقوعه. "
            "اختر تاريخًا مساويًا أو لاحقًا."
        )
    source_lines = list(locked.lines.select_related("product", "batch").order_by("pk"))
    if not source_lines:
        raise ValueError("التحويل بلا بنود.")
    received_path = locked.status in (
        StockTransfer.Status.RECEIVED,
        StockTransfer.Status.RECEIVED_WITH_DISCREPANCY,
    )
    reversal = StockTransfer.objects.create(
        company=locked.company,
        from_branch=locked.to_branch,
        to_branch=locked.from_branch,
        from_warehouse=locked.to_warehouse,
        to_warehouse=locked.from_warehouse,
        transfer_date=entry_date if entry_date is not None else clock_today(),
        status=StockTransfer.Status.DRAFT,
        reversal_of=locked,
        reversal_reason=reason.strip()[:255],
        notes=reason.strip(),
        created_by=created_by,
    )
    # طبقات التحويل الأصلية في الوجهة: العكس يستهلكها هي بعينها.
    # الوسم يختلف حسب المسار: الترحيل بخطوة واحدة يوسم
    # (stock_transfer، رقم التحويل)، والشحن والاستلام يوسم الطبقات
    # الواصلة (stock_transfer_receipt، رقم الاستلام) وقد يُلحق بها #n
    # عند تعدد شرائح البند. بدون هذا الدليل كان العكس يسحب أقدم طبقة
    # في مخزن الوجهة، فترجع الكمية صح والقيمة بتكلفة غير تكلفة التحويل.
    layer_map = _transfer_reversal_source_layers(locked, source_lines, received_path)
    # دليل الطبقات يُفتح بمعرّف بند العكس لا بند الأصل: الترحيل يقرأه
    # بمعرّف بند المستند العكسي نفسه.
    reversal_layer_map = {}
    for line in source_lines:
        quantity = line.received_quantity if received_path else line.quantity
        if quantity is None or quantity <= 0:
            continue
        serials = []
        if line.product.tracking_mode == Product.TrackingMode.SERIAL:
            # السيريالات التي وصلت الوجهة هي التي تعود — لا سيريال آخر.
            serials = [str(number) for number in (line.received_serial_numbers or [])][: int(quantity)]
        created = StockTransferLine.objects.create(
            transfer=reversal,
            product=line.product,
            quantity=quantity,
            batch=line.batch,
            serial_numbers=serials,
        )
        reversal_layer_map[created.pk] = layer_map.get(line.pk)
    if not reversal.lines.exists():
        raise ValueError("لا كمية مستلمة تُعكس في هذا التحويل.")
    # العجز في المخزن العابر يرجع مع العكس: حصته من قيمة الشحن ما زالت في
    # 1200 بفرع الوجهة بلا بضاعة وصلت — تُرجَع لمخزن المصدر بنفس قيد العكس
    # (قيد واحد للمستند، لا قيد منفصل يترك نصف العملية بلا أثر).
    shortage_total = Decimal("0")
    shortage_rounding = Decimal("0")
    shortage_entries = {}
    if received_path:
        product_line_counts = {}
        for row in source_lines:
            product_line_counts[row.product_id] = product_line_counts.get(row.product_id, 0) + 1
        for line in source_lines:
            returned = _return_transfer_shortage(
                locked,
                line,
                reversal=reversal,
                product_line_counts=product_line_counts,
                created_by=created_by,
                entry_date=entry_date,
            )
            if returned is None:
                continue
            value, rounding = returned
            shortage_total += value
            shortage_rounding += rounding
            if value:
                shortage_entries[line.product] = shortage_entries.get(line.product, Decimal("0")) + value
    post_stock_transfer(
        reversal,
        created_by=created_by,
        line_layer_ids=reversal_layer_map,
        extra_inventory=(shortage_total, list(shortage_entries.items()), shortage_rounding),
    )
    locked.status = StockTransfer.Status.REVERSED
    locked.save(update_fields=["status"])
    log_action(
        user=created_by,
        company=locked.company,
        action="reverse",
        resource_type="stock_transfer",
        object_id=locked.pk,
        branch=locked.to_branch,
        label=display_number(locked),
        details={"reason": reason.strip()[:255], "reversal_id": reversal.pk},
    )
    return reversal


@transaction.atomic
def post_nrv_assessment(
    assessment: InventoryValuationAssessment, *, created_by=None, branch=None
) -> InventoryValuationAssessment:
    """ترحيل تقييم NRV: تخفيض الطبقات/المتوسط + قيد Dr 5200 / Cr 1200."""
    assert_document_branch(assessment, branch, label="تقييم NRV")
    # قفل صف التقييم قبل فحص الحالة: ترحيلان متزامنان يتسلسلان،
    # والثاني يرى الحالة بعد الأول فيُرفض.
    locked = InventoryValuationAssessment.objects.select_for_update().get(pk=assessment.pk)
    assessment.__dict__.update(locked.__dict__)
    assessment._state.fields_cache.clear()
    if assessment.status != InventoryValuationAssessment.Status.DRAFT:
        raise ValueError("لا يمكن ترحيل تقييم NRV ليس مسودة.")
    assert_not_before_last_numbered(
        assessment.company,
        InventoryValuationAssessment,
        "assessment_date",
        assessment.assessment_date,
        label="تقييم NRV",
        exclude_pk=assessment.pk,
    )
    assign_number(assessment, "nrv_counter", "NRV")
    if assessment.product.company_id != assessment.company_id:
        raise ValueError("المنتج لا ينتمي إلى شركة التقييم.")
    if assessment.warehouse_id and assessment.warehouse.branch_id != assessment.branch_id:
        raise ValueError("مخزن التقييم لا ينتمي إلى فرع التقييم.")
    if assessment.serial_id and assessment.serial.branch_id != assessment.branch_id:
        raise ValueError("سيريال التقييم في فرع آخر.")
    result = apply_nrv_write_down(
        company=assessment.company,
        branch=assessment.branch,
        product=assessment.product,
        nrv_per_unit=assessment.nrv_per_unit,
        warehouse=assessment.warehouse,
        serial=assessment.serial,
        source_type="nrv_assessment",
        source_id=str(assessment.pk),
        created_by=created_by,
        # تاريخ التقييم لا تاريخ الترحيل: الحركة في فترة قيدها.
        movement_date=assessment.assessment_date,
    )
    entry = post_journal(
        company=assessment.company,
        entry_date=assessment.assessment_date,
        description=f"تخفيض مخزون {assessment.product.name} لصافي القيمة البيعية {assessment.number}",
        lines=[
            {
                "account": stock_count_variance_account(assessment.company),
                "debit": result["adjustment_amount"],
                "credit": Decimal("0"),
            },
            {
                "account": ProductAccountResolver(assessment.company).account(assessment.product, "inventory_account"),
                "debit": Decimal("0"),
                "credit": result["adjustment_amount"],
            },
        ],
        source_type="nrv_assessment",
        source_id=str(assessment.pk),
        created_by=created_by,
        branch=assessment.branch,
    )
    assessment.quantity = result["quantity"]
    assessment.book_value_before = result["book_value_before"]
    assessment.book_value_after = result["book_value_after"]
    assessment.adjustment_amount = result["adjustment_amount"]
    assessment.snapshot = result["snapshot"]
    assessment.journal_entry = entry
    assessment.status = InventoryValuationAssessment.Status.POSTED
    assessment.save(
        update_fields=[
            "number",
            "quantity",
            "book_value_before",
            "book_value_after",
            "adjustment_amount",
            "snapshot",
            "journal_entry",
            "status",
        ]
    )
    log_action(
        user=created_by,
        company=assessment.company,
        action="post",
        resource_type="nrv_assessment",
        object_id=assessment.pk,
        label=display_number(assessment),
        details={"adjustment": str(assessment.adjustment_amount)},
    )
    return assessment


@transaction.atomic
def reverse_nrv_assessment(
    assessment: InventoryValuationAssessment, *, created_by=None, branch=None, entry_date=None
) -> InventoryValuationAssessment:
    """عكس تقييم NRV: إعادة الطبقات/المتوسط بالضبط + عكس القيد.

    يُرفض إن صُرف جزء من الكمية المخفَّضة أو تغيّرت التكلفة بعد
    التقييم (انظر restore_nrv_write_down) — لا عكس تقريبي.
    """
    assert_document_branch(assessment, branch, label="تقييم NRV")
    if assessment.status != InventoryValuationAssessment.Status.POSTED:
        raise ValueError("لا يمكن عكس تقييم NRV غير مرحّل.")
    if not assessment.journal_entry_id:
        raise ValueError("تقييم NRV بلا قيد — لا يمكن عكسه.")
    restore_nrv_write_down(
        company=assessment.company,
        branch=assessment.branch,
        product=assessment.product,
        snapshot=assessment.snapshot,
        nrv_per_unit=assessment.nrv_per_unit,
    )
    reversal = reverse_journal(assessment.journal_entry, created_by=created_by, entry_date=entry_date)
    # حركة عكس بكمية صفر: القيمة رجعت للطبقات/المتوسطات، فلولاها لا يظهر
    # ردّ التخفيض في دفتر حركة المخزون ويبقى رصيد الفترة ناقصًا بلا أثر.
    log_stock_movement(
        company=assessment.company,
        branch=assessment.branch,
        product=assessment.product,
        kind=StockMovement.Kind.NRV_REVERSAL,
        quantity=Decimal("0"),
        unit_cost=assessment.nrv_per_unit,
        source_type="nrv_assessment_reversal",
        source_id=str(assessment.pk),
        created_by=created_by,
        warehouse=assessment.warehouse,
        movement_date=reversal.entry_date,
    )
    assessment.reversal_journal_entry = reversal
    assessment.status = InventoryValuationAssessment.Status.REVERSED
    assessment.save(update_fields=["reversal_journal_entry", "status"])
    log_action(
        user=created_by,
        company=assessment.company,
        action="reverse",
        resource_type="nrv_assessment",
        object_id=assessment.pk,
        label=display_number(assessment),
        details={"adjustment": str(assessment.adjustment_amount)},
    )
    return assessment


# ---------------------------------------------------------------------------
# دفعات مقدمة من العملاء (إيراد مقدم — التزام 2140)
# ---------------------------------------------------------------------------

DEFERRED_REVENUE_CODE = "2140"


def _advance_status(advance) -> str:
    """حالة الدفعة من أرصدتها الثلاثة: اعتراف إيراد / تخصيص على فواتير / رد.

    الاستهلاك الكامل (المتبقي صفر): RECOGNIZED إن كان الاعتراف وحده
    غطى المبلغ، وإلا ALLOCATED — والعمودان يبيّنان التوزيع بين اعتراف
    وتخصيص. والمتبقي الموجب يُسمّى بأحدث مسار استُهلك به.
    """
    # الاستهلاك يقاس على الصافي: الاعتراف يستهلك الصافي وحده، فطرحه من
    # الإجمالي كان يُبقي ضريبة الدفعة «متبقيًا» فتبقى الدفعة جزئية بعد
    # إطفاء جدولها كاملًا. الحالة عرض فقط، ولا تُقرأ في أي مسار ضريبي.
    remaining = advance_net_remaining(advance)
    if remaining <= 0:
        if advance.refunded_amount >= advance.amount:
            return CustomerAdvance.Status.REFUNDED
        if advance.recognized_amount >= advance.net_amount:
            return CustomerAdvance.Status.RECOGNIZED
        return CustomerAdvance.Status.ALLOCATED
    if advance.refunded_amount > 0:
        return CustomerAdvance.Status.PARTIALLY_REFUNDED
    if advance.allocated_amount > 0:
        return CustomerAdvance.Status.PARTIALLY_ALLOCATED
    if advance.recognized_amount > 0:
        return CustomerAdvance.Status.PARTIALLY_RECOGNIZED
    return CustomerAdvance.Status.OPEN


def _advance_tax_share(advance, gross) -> Decimal:
    """ضريبة المخرجات داخل مبلغ إجمالي من الدفعة بنسبة الضريبة المخزنة عليها.

    المبلغ المقبوض شامل الضريبة، فحصة الضريبة = الإجمالي × النسبة ÷ (١٠٠+النسبة)
    — نفس حساب recognize_customer_advance حين تُمرَّر نسبة.
    """
    rate = Decimal(str(getattr(advance, "tax_rate", 0) or 0))
    gross = Decimal(str(gross))
    if rate <= 0 or gross <= 0:
        return Decimal("0.00")
    return (gross * rate / (Decimal("100") + rate)).quantize(CENT, rounding=ROUND_HALF_UP)


def _advance_tax_splits(advance):
    """حصة الضريبة في كل تخصيص/رد على الدفعة، بالترتيب الزمني — مصدر واحد.

    يُعيد قائمة (التاريخ، النوع 0=تخصيص/1=رد، الإجمالي، حصة الضريبة، المستند).
    آخر حدث يستهلك الدفعة يستوعب باقي الضريبة كله (تسوية تقريب)، فمجموع
    الحصص = tax_amount بالضبط ولا يبقى مليم معلّق في 2140.
    """
    total_tax = Decimal(str(getattr(advance, "tax_amount", 0) or 0))
    events = [(a.allocation_date, 0, a.pk, Decimal(str(a.amount)), a) for a in advance.allocations.all()]
    events += [(r.refund_date, 1, r.pk, Decimal(str(r.amount)), r) for r in advance.refunds.all()]
    events.sort(key=lambda row: (row[0], row[1], row[2]))
    splits = []
    moved = Decimal("0.00")
    consumed = Decimal("0.00")
    for date, kind, _pk, amount, record in events:
        consumed += amount
        if total_tax <= 0:
            share = Decimal("0.00")
        elif consumed >= advance.amount:
            share = total_tax - moved
        else:
            share = _advance_tax_share(advance, amount)
        moved += share
        splits.append((date, kind, amount, share, record))
    return splits


def _record_reversal_date(record):
    """تاريخ قيد عكس مستند (تخصيص/رد) — منه يُصحَّح الإقرار في شهر العكس.

    التخصيص يحمل قيده في journal_entry، والرد لا يحمله: قيده على حركة
    الخزينة (treasury_transaction.journal_entry). قراءة journal_entry وحدها
    كانت تُرجع None للرد، فيبقى عكس الرد بلا أثر في الإقرار وتظل حصته
    السالبة معلّقة فيه إلى الأبد.
    """
    entry = getattr(record, "journal_entry", None)
    if entry is None:
        txn = getattr(record, "treasury_transaction", None)
        entry = getattr(txn, "journal_entry", None) if txn is not None else None
    if entry is None:
        return None
    return entry.reversals.filter(status="POSTED").order_by("entry_date").values_list("entry_date", flat=True).first()


def customer_advance_tax_events(company, date_from, date_to, branch=None) -> dict:
    """أساس وضريبة الدفعات المقدمة داخل الفترة — سطر «دفعات مقدمة» في الإقرار.

    ضريبة الدفعة تُستحق يوم القبض، فتُعلن في إقرار شهر القبض. ولما تُخصَّص
    الدفعة على فاتورة تُطفأ ضريبتها (مدين 2100) وتُعلن ضريبة الفاتورة في
    إقرار شهرها — فيلزم أن تخرج الدفعة من سطر الدفعات في شهر التخصيص، وإلا
    أُعلنت الضريبة مرتين. والرد يصحّحها سالبةً في شهر الرد.

    المصدر مستندات الدفعة (لا الدفتر): قيد القبض وقيد الرد موسومان
    «treasury_transaction» بلا تمييز عن أي حركة خزينة أخرى، فلا يمكن
    التقاطهما من 2100 بوسم المصدر. وكل حدث يُدخل بإشارته: قبض موجب،
    تخصيص/رد سالب، وعكس أي منها موجب بتاريخ العكس.
    """
    empty = {
        "count": 0,
        "subtotal": Decimal("0.00"),
        "tax": Decimal("0.00"),
        "advances": 0,
        "allocations": 0,
        "refunds": 0,
        "advance_reversals": 0,
    }
    advances = (
        CustomerAdvance.objects.filter(company=company, tax_amount__gt=0, advance_date__lte=date_to)
        .select_related("treasury_transaction")
        .prefetch_related("allocations", "refunds")
    )
    if branch is not None:
        advances = advances.filter(branch=branch)
    base_total = Decimal("0.00")
    tax_total = Decimal("0.00")
    counts = dict.fromkeys(("advances", "allocations", "refunds", "advance_reversals"), 0)
    touched = set()
    for advance in advances:
        net = advance.amount - advance.tax_amount
        events = [(advance.advance_date, "advances", net, advance.tax_amount)]
        if advance.status == CustomerAdvance.Status.REVERSED:
            txn = advance.treasury_transaction
            rev_date = _record_reversal_date(txn) if txn is not None else None
            if rev_date is not None:
                events.append((rev_date, "advance_reversals", -net, -advance.tax_amount))
        for date, kind, gross, share, record in _advance_tax_splits(advance):
            label = "allocations" if kind == 0 else "refunds"
            events.append((date, label, -(gross - share), -share))
            if getattr(record, "reversed", False):
                rev_date = _record_reversal_date(record)
                if rev_date is not None:
                    events.append((rev_date, label, gross - share, share))
        for date, label, base, tax in events:
            if date is None or date < date_from or date > date_to:
                continue
            base_total += base
            tax_total += tax
            counts[label] += 1
            touched.add(advance.pk)
    if not touched:
        return empty
    return {
        "count": len(touched),
        "subtotal": base_total.quantize(CENT, rounding=ROUND_HALF_UP),
        "tax": tax_total.quantize(CENT, rounding=ROUND_HALF_UP),
        **counts,
    }


def _advance_tax_moved(advance) -> Decimal:
    """الضريبة التي انتقلت من 2140 إلى 2100 مع تخصيصات/ردود سابقة.

    لا تُخزَّن على كل مستند: تُحسب بنفس قاعدة النسبة على الإجمالي، وآخر
    جزء يستهلك الدفعة يستوعب الباقي كله (تسوية تقريب) فلا تبقى كسور
    ضريبة معلّقة في 2140 بعد استهلاك الدفعة بالكامل.
    """
    total_tax = Decimal(str(getattr(advance, "tax_amount", 0) or 0))
    if total_tax <= 0:
        return Decimal("0.00")
    moved = sum(
        (
            share
            for _date, _kind, _gross, share, record in _advance_tax_splits(advance)
            if not getattr(record, "reversed", False)
        ),
        Decimal("0.00"),
    )
    return moved.quantize(CENT, rounding=ROUND_HALF_UP)


def _advance_tax_remaining(advance) -> Decimal:
    """ضريبة الدفعة التي لم تُنقل بعد إلى 2100 (لم تُخصَّص ولم تُرد)."""
    total_tax = Decimal(str(getattr(advance, "tax_amount", 0) or 0))
    if total_tax <= 0:
        return Decimal("0.00")
    return (total_tax - _advance_tax_moved(advance)).quantize(CENT, rounding=ROUND_HALF_UP)


def advance_net_remaining(advance) -> Decimal:
    """المتبقي من التزام الدفعة في 2140 — صافيًا، وأساس السقوف كلها.

    مستندات الدفعة تحمل أساسين مختلفين: `recognized_amount` صافٍ (الإيراد
    لا ضريبة له)، و`allocated_amount`/`refunded_amount` إجماليان (المبلغ
    المسدَّد أو المردود نقدًا شاملًا الضريبة). طرح الإجمالي من الصافي كان
    يخصم ضريبة الدفعة مرتين (سقف الرد ينقص)، وطرح الصافي من الإجمالي كان
    لا يخصمها أصلًا (سقف التخصيص يزيد).

    الصافي المستهلك = الإجمالي المستهلك − حصة الضريبة التي خرجت معه إلى 2100
    (`_advance_tax_moved`، بنفس تفقيط قيود التخصيص والرد). فالمتبقي هنا هو
    رصيد 2140 الدفتري بالضبط.
    """
    net_total = advance.net_amount
    if net_total <= 0:
        return Decimal("0.00")
    consumed_net = (advance.allocated_amount + advance.refunded_amount) - _advance_tax_moved(advance)
    return (net_total - advance.recognized_amount - consumed_net).quantize(CENT, rounding=ROUND_HALF_UP)


def advance_gross_remaining(advance) -> Decimal:
    """المتبقي الإجمالي من الدفعة (صافي الالتزام + ضريبته) — سقف التخصيص والرد.

    يُشتق من رصيد 2140 الصافي بنسبة الدفعة نفسها، فلا يزيد على ما قبضته
    الخزينة ولم يُرد. قبل أي استهلاك يعطي الإجمالي كاملًا (فردّ الدفعة كاملة
    يرد الضريبة معها)، وبعد استهلاك الصافي كله يعطي صفرًا.
    """
    net_total = advance.net_amount
    if net_total <= 0:
        return Decimal("0.00")
    net_remaining = advance_net_remaining(advance)
    if net_remaining <= 0:
        return Decimal("0.00")
    gross_remaining = (net_remaining * advance.amount / net_total).quantize(CENT, rounding=ROUND_HALF_UP)
    cash_remaining = (advance.amount - advance.refunded_amount).quantize(CENT, rounding=ROUND_HALF_UP)
    return min(gross_remaining, cash_remaining)


def advance_refundable(advance) -> Decimal:
    """السقف النقدي للرد من دفعة مقدمة — بلا مسّ `remaining_amount`.

    `remaining_amount` إجمالي (الإجمالي − المعترف به − المخصَّص − المردود)،
    والاعتراف يستهلك الصافي وحده، فيبقى بعد إطفاء الجدول كاملًا «متبقٍّ»
    يساوي ضريبة الدفعة وهي ليست في 2140 أصلًا (قُيِّدت في 2100 يوم القبض).

    السقف = المتبقي الصافي مُعادًا إلى إجماليه بنسبة الدفعة نفسها: قبل أي
    اعتراف يعطي الإجمالي كاملًا (فردّ الدفعة كاملة يرد الضريبة معها)، وبعد
    الاعتراف الكامل يعطي صفرًا، وفي المنتصف بنسبة ما لم يُستهلك.

    الأساس صافٍ في الطرفين: التخصيص والرد إجماليان لكن حصة ضريبتهما تخرج
    إلى 2100 معهما، فما يستهلكانه من 2140 هو صافيهما لا إجماليهما.
    """
    return advance_gross_remaining(advance)


def _advance_tax_for(advance, gross) -> Decimal:
    """حصة الضريبة في تخصيص/رد جديد بمبلغ إجمالي `gross` من هذه الدفعة."""
    remaining_tax = _advance_tax_remaining(advance)
    if remaining_tax <= 0:
        return Decimal("0.00")
    gross = Decimal(str(gross))
    left = advance.amount - advance.allocated_amount - advance.refunded_amount
    if gross >= left:
        return remaining_tax
    return min(_advance_tax_share(advance, gross), remaining_tax)


@transaction.atomic
def create_customer_advance(
    *,
    company,
    branch,
    customer,
    treasury_account,
    amount,
    advance_date=None,
    notes="",
    created_by=None,
    confirm_negative_treasury=None,
    ledger_account=None,
    contract=None,
    idempotency_key="",
    service_start_date=None,
    service_months=None,
    tax_rate=None,
) -> CustomerAdvance:
    """دفعة مقدمة قبل الفاتورة: قبض خزينة مقابل التزام إيراد مقدم 2140.

    لا تمس ذمم العميل (1100) ولا الإيراد — الالتزام يبقى حتى
    الاعتراف بالإيراد عند استحقاقه عبر recognize_customer_advance.

    ضريبة المخرجات: تُستحق على المقبوض يوم القبض (م.١ «أداء الثمن كله أو
    بعضه» + م.٥)، فالمبلغ المقبوض شامل للضريبة ويُقسَّم في قيد القبض نفسه:
    مدين الخزينة بالمبلغ، دائن 2140 بالصافي، دائن 2100 بالضريبة. عكس القبض
    يعكس السطور الثلاثة معًا (قيد واحد) فلا تبقى ضريبة معلّقة على دفعة معكوسة.
    """
    from treasury.services import post_treasury_transaction

    amount = Decimal(str(amount))
    if amount <= 0:
        raise ValueError("المبلغ يجب أن يكون أكبر من صفر.")
    # مدة الخدمة إما كاملة (بداية + عدد شهور) فيُولَّد جدول الإطفاء،
    # أو غائبة كلها. نصف مدة كان يُحفظ بلا جدول فيبقى الإيراد المقدم
    # بلا إطفاء شهري ولا خطأ ظاهر.
    if (service_start_date is None) != (not service_months):
        raise ValueError("حدد بداية مدة الخدمة وعدد شهورها معًا — أو اتركهما فارغين بلا جدول إطفاء.")
    if service_months is not None and int(service_months) <= 0:
        raise ValueError("عدد شهور الخدمة يجب أن يكون أكبر من صفر.")
    if branch is None or branch.company_id != company.pk:
        raise ValueError("الفرع لا ينتمي إلى هذه الشركة.")
    if treasury_account.company_id != company.pk:
        raise ValueError("حساب الخزينة لا ينتمي إلى هذه الشركة.")
    if treasury_account.branch_id is not None and branch.pk != treasury_account.branch_id:
        raise ValueError("فرع الدفعة المقدمة لا يطابق فرع حساب الخزينة — اختر خزينة من نفس الفرع.")
    from partners.models import Customer as _Customer

    customer = _Customer.objects.select_for_update().get(pk=customer.pk)
    if customer.company_id != company.pk:
        raise ValueError("العميل لا يتبع هذه الشركة — لا يمكن تسجيل دفعة مقدمة له عليها.")
    advance_date = advance_date or clock_today()
    number = next_number(company, "customer_advance_counter", "ADV")
    # حساب الالتزام داخل شجرة 2140 (المختار، وإلا الجذر).
    advance_account = resolve_tree_account(company, DEFERRED_REVENUE_CODE, ledger_account, label="الدفعة المقدمة: ")
    # الضريبة على المقبوض: المبلغ شامل، فالضريبة = المبلغ × النسبة ÷ (١٠٠+النسبة).
    rate = Decimal(str(tax_rate or 0))
    if rate < 0 or rate > 100:
        raise ValueError("نسبة ضريبة الدفعة المقدمة يجب أن تكون بين 0 و 100.")
    tax_amount = (
        (amount * rate / (Decimal("100") + rate)).quantize(CENT, rounding=ROUND_HALF_UP)
        if rate > 0
        else Decimal("0.00")
    )
    counterpart_lines = None
    if tax_amount > 0:
        counterpart_lines = [
            {"account": advance_account, "debit": Decimal("0"), "credit": amount - tax_amount},
            {"account": vat_account(company), "debit": Decimal("0"), "credit": tax_amount},
        ]
    txn = post_treasury_transaction(
        company=company,
        treasury_account=treasury_account,
        kind="RECEIPT",
        amount=amount,
        transaction_date=advance_date,
        description=f"دفعة مقدمة من العميل {customer.name} — {number}",
        counterpart_account=advance_account,
        counterpart_lines=counterpart_lines,
        created_by=created_by,
        confirm_negative_treasury=confirm_negative_treasury,
        # قيد القبض لفرع الدفعة لا فرع الخزينة: خزينة عامة بلا فرع
        # كانت تترك دائن 2140 بلا فرع ومدين الاعتراف في فرع الدفعة
        # فيظهر ميزان الفرع مدينًا بدل الدائن المتبقي.
        branch=branch,
    )
    advance = CustomerAdvance.objects.create(
        company=company,
        branch=branch,
        customer=customer,
        contract=contract,
        treasury_account=treasury_account,
        treasury_transaction=txn,
        ledger_account=advance_account,
        number=number,
        advance_date=advance_date,
        amount=amount,
        tax_rate=rate,
        tax_amount=tax_amount,
        notes=notes,
        created_by=created_by,
        idempotency_key=(idempotency_key or "").strip(),
        service_start_date=service_start_date,
        service_months=int(service_months) if service_months else None,
    )
    if service_start_date is not None and service_months:
        # الجدول يُولَّد مع الإنشاء في نفس المعاملة: الحقول كانت تُقبل
        # في المسلسل وتُسقَط هنا، وgenerate_advance_schedule بلا أي
        # مستدعٍ في الإنتاج، فلا جدول إطفاء يولد أبدًا من الـAPI.
        generate_advance_schedule(advance, created_by=created_by)
    log_action(
        user=created_by,
        company=company,
        action="create",
        resource_type="customer_advance",
        object_id=advance.pk,
        branch=getattr(advance, "branch", None),
        label=advance.number,
        details={"amount": str(amount), "customer_id": customer.pk, "branch_id": branch.pk},
    )
    return advance


@transaction.atomic
def _recognized_amount_as_of(advance, day=None) -> Decimal:
    """إجمالي الاعترافات غير المعكوسة **حتى تاريخ** — لا كل ما أُنشئ."""
    day = day or clock_today()
    total = CustomerAdvanceRecognition.objects.filter(
        advance=advance, reversed=False, recognition_date__lte=day
    ).aggregate(total=models_Sum("amount"))["total"]
    return Decimal(str(total or "0")).quantize(CENT, rounding=ROUND_HALF_UP)


def recognize_customer_advance(
    advance,
    *,
    amount,
    recognition_date=None,
    revenue_account_code="4000",
    notes="",
    created_by=None,
    sales_invoice=None,
    allow_unlinked=True,
    schedule_line=None,
    tax_rate=None,
) -> CustomerAdvanceRecognition:
    """نقل جزء/كل الالتزام إلى الإيراد عند استحقاقه: مدين 2140 / دائن إيراد.

    هذا مسار الإيراد بلا فاتورة (قرار محاسبي لصلاحية أعلى: allow_unlinked).
    الاعتراف مقابل فاتورة مرفوض: الربط المحاسبي الصحيح هو
    allocate_customer_advance (مدين 2140 / دائن 1100) — الاعتراف بالإيراد
    ثم ترحيل الفاتورة بالإيراد نفسه يضاعف الإيراد ويُبقي الذمة قائمة.
    """
    amount = Decimal(str(amount))
    if amount <= 0:
        raise ValueError("مبلغ الاعتراف يجب أن يكون أكبر من صفر.")
    advance = CustomerAdvance.objects.select_for_update().get(pk=advance.pk)
    if advance.status == CustomerAdvance.Status.REVERSED:
        raise ValueError("الدفعة المقدمة معكوسة — لا يمكن الاعتراف بإيراد منها.")
    # السقف صافٍ — نفس أساس `advance_net_remaining` المستخدم في التخصيص والرد:
    # ضريبة الدفعة سبق استحقاقها يوم القبض في 2100، فالالتزام المتبقي في 2140
    # صافٍ، والاعتراف يقابله بالصافي وحده. طرح الضريبة ثانيةً من سقف صافٍ كان
    # يرفض سطور إطفاء مشروعة ويترك الالتزام عالقًا.
    remaining = advance_net_remaining(advance)
    if amount > remaining:
        raise ValueError(
            f"مبلغ الاعتراف ({amount}) أكبر من الالتزام الصافي المتبقي ({remaining}) — "
            "ضريبة هذه الدفعة مستحقة أصلًا في 2100 يوم القبض ولا تُعترف إيرادًا."
        )
    # بند ٢٢: مقدمة لها جدول إطفاء لا يُعترف بإيرادها دفعة واحدة — وإلا
    # صُفِّر 2140 يوم القبض قبل أداء الخدمة. المسار الوحيد ترحيل سطر الشهر.
    if schedule_line is None and advance.schedule_lines.exists():
        raise ValueError(
            "هذه الدفعة المقدمة لها جدول إطفاء: الإيراد يُعترف به سطرًا سطرًا بترحيل سطر شهره، "
            "لا اعترافًا مجمّعًا يصفّر الالتزام قبل أداء الخدمة."
        )
    recognition_date = recognition_date or clock_today()
    if recognition_date < advance.advance_date:
        raise ValueError("تاريخ الاعتراف بالإيراد لا يسبق تاريخ الدفعة المقدمة.")
    # بند ٢٢: الاعتراف واقعة استحقاق — تاريخه لا يقع في المستقبل. الاعتراف
    # بتاريخ لاحق كان يزيد recognized_amount فورًا، فيُحتسب إيراد لم يُكتسب
    # بعد في متبقي الدفعة وحالتها وتخصيصها.
    if recognition_date > clock_today():
        raise ValueError(
            f"تاريخ الاعتراف ({recognition_date}) في المستقبل — الإيراد لا يُعترف به قبل استحقاقه. "
            "سجّله بتاريخ الاستحقاق أو قبله."
        )
    # أصول-11: اعتراف عُكس بقيد مؤرخ في فترة لاحقة ثم إعادة الاعتراف
    # في الشهر الأصلي يضاعف إيراد الشهر الأصلي (الأصل يبقى فيه والعكس
    # في فترة أخرى) — نفس قاعدة حارس المستحق. اليدوي يُرفض ليُؤرَّخ
    # بتاريخ العكس أو بعده؛ وسطر جدول الإطفاء يُزاح تاريخه لتاريخ
    # العكس (مسار استرداد) حتى لا يبقى السطر محبوسًا بلا مخرج.
    later_reversal_date = (
        CustomerAdvanceRecognition.objects.filter(
            advance=advance,
            reversed=True,
            recognition_date__year=recognition_date.year,
            recognition_date__month=recognition_date.month,
            journal_entry__reversals__entry_date__gt=recognition_date,
            journal_entry__reversals__status="POSTED",
        )
        .order_by("journal_entry__reversals__entry_date")
        .values_list("journal_entry__reversals__entry_date", flat=True)
        .first()
    )
    if later_reversal_date is not None:
        if schedule_line is None:
            raise ValueError(
                "سبق عكس اعتراف إيراد في هذا الشهر بقيد مؤرخ في فترة لاحقة "
                f"({later_reversal_date}) — إعادة الاعتراف بتاريخ الشهر الأصلي تضاعف إيراده. "
                "سجّل الاعتراف البديل بتاريخ قيد العكس أو بعده."
            )
        recognition_date = later_reversal_date
    # الاعتراف على فاتورة كان يُثبت إيرادًا بلا ربط محاسبي بالذمة،
    # فيتضاعف الإيراد عند ترحيل الفاتورة وتبقى ذمة العميل رغم سداده
    # (مراجعة 15 ديسمبر). البديل: تخصيص الدفعة على الفاتورة.
    if sales_invoice is not None:
        raise ValueError(
            "لا يُعترف بإيراد مقابل فاتورة: خصّص الدفعة على الفاتورة (تخصيص دفعة مقدمة) "
            "فيُطفأ الالتزام 2140 وتُسدّد ذمة العميل بلا إيراد جديد، والإيراد يُعترف به في قيد الفاتورة."
        )
    if not allow_unlinked:
        raise ValueError(
            "الاعتراف بإيراد دفعة مقدمة بلا فاتورة صلاحية أعلى (allow_unlinked) — "
            "الاعتراف على فاتورة يتم بتخصيص الدفعة عليها."
        )
    # مقدمة عقد خدمة لا تُعترف إيرادًا بلا فاتورة (MH-008، مراجعة ١٩ ديسمبر):
    # إيراد العقد يثبته قيد الفاتورة. الاعتراف المسبق يثبته مرة ثانية عند
    # الفوترة (إيراد مضاعف)، ويستهلك رصيد المقدمة فلا يبقى ما يُخصَّص على
    # الفاتورة، فتبقى ذمة العميل قائمة رغم سداده.
    if advance.contract_id is not None:
        raise ValueError(
            "دفعة مقدمة عقد خدمة لا يُعترف لها بإيراد بلا فاتورة: إيراد العقد يثبته قيد الفاتورة، "
            "والاعتراف قبله يضاعف الإيراد عند الفوترة ويترك ذمة الفاتورة قائمة رغم سداد العميل. "
            "خصّص الدفعة على فاتورة العقد عند ترحيلها (تخصيص دفعة مقدمة) فيُطفأ 2140 وتُسدَّد الذمة."
        )
    revenue_account = get_or_create_account(advance.company, revenue_account_code)
    if revenue_account.kind != revenue_account.Kind.REVENUE:
        raise ValueError(f"الحساب {revenue_account_code} ليس حساب إيراد.")
    # خدمي ١٠ (دفعة ٣): مبلغ الاعتراف شامل الضريبة إن مُرّرت نسبتها —
    # 11,400 بنسبة 14% إيرادها 10,000 وضريبتها 1,400 على 2100، لا
    # إيراد 11,400 وضريبة صفر. بلا نسبة يبقى السلوك القديم (مبلغ
    # بلا ضريبة) صراحةً باختيار المستخدم.
    tax_amount = Decimal("0")
    revenue_amount = amount
    if tax_rate is not None and Decimal(str(advance.tax_amount or 0)) > 0:
        raise ValueError(
            "ضريبة هذه الدفعة المقدمة سبق استحقاقها يوم القبض (ضريبة مخرجات على المقبوض) — "
            "تمرير نسبة ضريبة عند الاعتراف يضاعف الضريبة في 2100؛ اترك النسبة فارغة."
        )
    if tax_rate is not None:
        rate = Decimal(str(tax_rate))
        if rate < 0 or rate > 100:
            raise ValueError("نسبة الضريبة يجب أن تكون بين 0 و 100.")
        if rate > 0:
            revenue_amount = (amount * Decimal("100") / (Decimal("100") + rate)).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
            tax_amount = amount - revenue_amount
    lines = [
        {
            "account": resolve_tree_account(advance.company, DEFERRED_REVENUE_CODE, advance.ledger_account),
            "debit": amount,
            "credit": Decimal("0"),
        },
        {"account": revenue_account, "debit": Decimal("0"), "credit": revenue_amount},
    ]
    if tax_amount > 0:
        lines.append(
            {
                "account": vat_account(advance.company),
                "debit": Decimal("0"),
                "credit": tax_amount,
            }
        )
    entry = post_journal(
        company=advance.company,
        entry_date=recognition_date,
        description=f"اعتراف بإيراد دفعة مقدمة {advance.number} — {advance.customer.name}",
        lines=lines,
        source_type="customer_advance_recognition",
        source_id=advance.number,
        created_by=created_by,
        branch=advance.branch,
    )
    recognition = CustomerAdvanceRecognition.objects.create(
        advance=advance,
        amount=amount,
        recognition_date=recognition_date,
        sales_invoice=sales_invoice,
        revenue_account_code=revenue_account_code,
        journal_entry=entry,
        notes=notes,
        created_by=created_by,
    )
    # المعترف به يُعاد حسابه من الاعترافات **بتاريخها** حتى اليوم، لا بجمع
    # تراكمي عند الإنشاء: اعتراف قديم بتاريخ مستقبلي (بيانات سابقة للحارس
    # أعلاه) يبقى خارج المتبقي حتى يحين تاريخه.
    advance.recognized_amount = _recognized_amount_as_of(advance)
    advance.status = _advance_status(advance)
    advance.save(update_fields=["recognized_amount", "status"])
    if schedule_line is not None:
        schedule_line.recognition = recognition
        schedule_line.status = CustomerAdvanceScheduleLine.Status.POSTED
        schedule_line.posted_at = timezone.now()
        schedule_line.save(update_fields=["recognition", "status", "posted_at"])
    log_action(
        user=created_by,
        company=advance.company,
        action="recognize",
        resource_type="customer_advance",
        object_id=advance.pk,
        branch=getattr(advance, "branch", None),
        label=advance.number,
        details={
            "amount": str(amount),
            "recognized_amount": str(advance.recognized_amount),
            "customer_id": advance.customer_id,
            "branch_id": advance.branch_id,
            "journal_entry_id": entry.pk,
        },
    )
    return recognition


def _log_advance_recognition_reversal(recognition, advance, created_by):
    log_action(
        user=created_by,
        company=advance.company,
        action="reverse_recognition",
        resource_type="customer_advance",
        object_id=advance.pk,
        branch=getattr(advance, "branch", None),
        label=advance.number,
        details={
            "amount": str(recognition.amount),
            "recognized_amount": str(advance.recognized_amount),
            "customer_id": advance.customer_id,
            "branch_id": advance.branch_id,
        },
    )


def generate_advance_schedule(advance, *, created_by=None):
    """يولّد جدول إطفاء شهري لمقدمة لها مدة خدمة (بند ٢٢/٢٦).

    يقسّم الصافي بعد الضريبة على شهور الخدمة وآخر سطر يستوعب فرق التقريب،
    فلا يضيع قرش ولا يزيد مجموع الأسطر على الصافي. يُشترط أن تكون الدفعة
    بلا أي استهلاك بعد (اعتراف/تخصيص/رد)، وإلا فسد الجدول مع الواقع.
    """
    advance = CustomerAdvance.objects.select_for_update().get(pk=advance.pk)
    if advance.service_start_date is None or not advance.service_months:
        raise ValueError("حدد بداية مدة الخدمة وعدد شهورها أولًا — الجدول يُبنى على المدة.")
    if advance.service_months <= 0:
        raise ValueError("عدد شهور الخدمة يجب أن يكون أكبر من صفر.")
    if advance.status == CustomerAdvance.Status.REVERSED:
        raise ValueError("الدفعة المقدمة معكوسة — لا جدول إطفاء عليها.")
    consumed = advance.recognized_amount + advance.allocated_amount + advance.refunded_amount
    if consumed > 0:
        raise ValueError(
            f"لا يمكن توليد جدول إطفاء بعد بدء استهلاك الدفعة (المستهلك {consumed}) — "
            "الجدول يُولَّد قبل أي اعتراف أو تخصيص أو رد."
        )
    if advance.schedule_lines.exists():
        raise ValueError("لهذه الدفعة جدول إطفاء بالفعل.")
    months = advance.service_months
    # الضريبة استحقت يوم القبض في 2100، فالالتزام الباقي في 2140 صافٍ:
    # الجدول يقسم الصافي وحده. تقسيم الإجمالي كان يعترف بالضريبة إيرادًا
    # مرة ثانية، ويستنزف 2140 بمعدل الإجمالي فيبقى جزء بلا مسار ترحيل،
    # ثم تُرفض آخر سطور بحارس «الالتزام الصافي المتبقي» فيبقى الالتزام
    # عالقًا ويُحجب إقفال السنة (مراجعة ٢٦ ديسمبر — موديول الخدمات).
    net_total = advance.net_amount
    base = (net_total / months).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    year, month = advance.service_start_date.year, advance.service_start_date.month
    lines = []
    allocated = Decimal("0")
    for index in range(months):
        amount = base if index < months - 1 else net_total - allocated
        allocated += amount
        period_end = _month_end_date(year, month)
        lines.append(
            CustomerAdvanceScheduleLine(
                advance=advance,
                sequence=index + 1,
                period_year=year,
                period_month=month,
                period_end=period_end,
                amount=amount,
            )
        )
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    CustomerAdvanceScheduleLine.objects.bulk_create(lines)
    log_action(
        user=created_by,
        company=advance.company,
        action="generate_schedule",
        resource_type="customer_advance",
        object_id=advance.pk,
        branch=getattr(advance, "branch", None),
        label=advance.number,
        details={
            "months": months,
            "amount": str(advance.amount),
            "net_amount": str(net_total),
            "service_start": str(advance.service_start_date),
        },
    )
    return list(advance.schedule_lines.order_by("sequence"))


def _month_end_date(year, month):
    return datetime.date(year + (month == 12), month % 12 + 1, 1) - datetime.timedelta(days=1)


@transaction.atomic
def post_advance_schedule_line(line, *, created_by=None) -> CustomerAdvanceScheduleLine:
    """يرحّل سطر إطفاء: يعترف بإيراد شهره فقط (مدين 2140 / دائن الإيراد).

    لا يُرحَّل سطر شهر لم ينتهِ بعد (إيراد لم يُكتسب)، ولا سطر مرحّل أو
    معكوس، ولا سطر دفعة معكوسة.
    """
    line = CustomerAdvanceScheduleLine.objects.select_for_update().select_related("advance").get(pk=line.pk)
    if line.status == CustomerAdvanceScheduleLine.Status.POSTED:
        raise ValueError("سطر الإطفاء مرحّل بالفعل.")
    if line.status == CustomerAdvanceScheduleLine.Status.REVERSED:
        raise ValueError("سطر الإطفاء معكوس.")
    if line.advance.status == CustomerAdvance.Status.REVERSED:
        raise ValueError("الدفعة المقدمة معكوسة — لا اعتراف إيراد منها.")
    today = clock_today()
    if line.period_end > today:
        raise ValueError(f"شهر {line.period_year}-{line.period_month:02d} لم ينتهِ بعد — لا يُعترف بإيراد لم يُكتسب.")
    recognize_customer_advance(
        line.advance,
        amount=line.amount,
        recognition_date=line.period_end,
        created_by=created_by,
        schedule_line=line,
    )
    line.refresh_from_db()
    log_action(
        user=created_by,
        company=line.advance.company,
        action="post_schedule_line",
        resource_type="customer_advance",
        object_id=line.advance_id,
        branch=getattr(line.advance, "branch", None),
        label=f"{line.advance.number}/{line.sequence}",
        details={"amount": str(line.amount), "period": f"{line.period_year}-{line.period_month:02d}"},
    )
    return line


def due_advance_schedule_lines(company, up_to):
    """سطور إطفاء مستحقة (شهرها انتهى) ولم تُرحَّل — مانع إقفال (بند ٢٦)."""
    return (
        CustomerAdvanceScheduleLine.objects.filter(
            advance__company=company,
            advance__status__in=[
                CustomerAdvance.Status.OPEN,
                CustomerAdvance.Status.PARTIALLY_RECOGNIZED,
                CustomerAdvance.Status.PARTIALLY_ALLOCATED,
                CustomerAdvance.Status.PARTIALLY_REFUNDED,
            ],
            status=CustomerAdvanceScheduleLine.Status.PENDING,
            period_end__lte=up_to,
        )
        .select_related("advance")
        .order_by("period_end", "advance_id", "sequence")
    )


def _reset_schedule_line_for(recognition):
    """عكس اعتراف سطر جدول يعيد السطر PENDING ليُرحَّل من جديد (بند ٢٦)."""
    line = CustomerAdvanceScheduleLine.objects.filter(recognition=recognition).first()
    if line is None:
        return
    line.recognition = None
    line.status = CustomerAdvanceScheduleLine.Status.PENDING
    line.posted_at = None
    line.save(update_fields=["recognition", "status", "posted_at"])


@transaction.atomic
def reverse_customer_advance_recognition(
    recognition, *, created_by=None, entry_date=None
) -> CustomerAdvanceRecognition:
    """عكس اعتراف: قيد عكسي يعيد المبلغ إلى التزام الإيراد المقدم.

    عكس القيد نفسه (reverse_journal) يزامن علم الاعتراف و
    recognized_amount وحالة الدفعة في المعاملة ذاتها، سواء جاء من
    هنا أو من دفتر اليومية مباشرة — فلا خصم مزدوج هنا. وإن كان
    القيد قد عُكس من اليومية قبل هذه المزامنة وبقي السجل غير
    متزامن (recognized_amount ما زال محسوبًا)، يُصلَح السجل وحده
    بلا قيد جديد، فلا يبقى الاعتراف عالقًا لا يُعكس ولا تُعكس دفعته.

    المعترف به يُعاد حسابه من الاعترافات الباقية **بتاريخها** (بند ٢٢)
    لا بخصم مبلغ الاعتراف من الرصيد: اعتراف مسجَّل بتاريخ مستقبلي لم
    يكن محسوبًا في الرصيد أصلًا، فخصمه عند عكسه كان يجعل الرصيد سالبًا
    بمقدار لم يُعترف به قط.
    """
    recognition = CustomerAdvanceRecognition.objects.select_for_update().get(pk=recognition.pk)
    advance = CustomerAdvance.objects.select_for_update().get(pk=recognition.advance_id)
    if not recognition.journal_entry_id:
        if recognition.reversed:
            raise ValueError("الاعتراف معكوس بالفعل.")
        if advance.status == CustomerAdvance.Status.REVERSED:
            raise ValueError("الدفعة المقدمة معكوسة — لا يمكن عكس اعتراف منها.")
        recognition.reversed = True
        recognition.save(update_fields=["reversed"])
        advance.recognized_amount = _recognized_amount_as_of(advance)
        advance.status = _advance_status(advance)
        advance.save(update_fields=["recognized_amount", "status"])
        _log_advance_recognition_reversal(recognition, advance, created_by)
        _reset_schedule_line_for(recognition)
        return recognition
    # رأس سلسلة العكس وعدد قلباتها: فردي = أثر الاعتراف ملغًى في
    # الأستاذ، زوجي = مطبَّق. العكس يكون على الرأس المرحّل وحده.
    head = recognition.journal_entry
    flips = 0
    while True:
        reversal = head.reversals.first()
        if reversal is None:
            break
        head = reversal
        flips += 1
    if flips % 2 == 1:
        if recognition.reversed:
            raise ValueError("الاعتراف معكوس بالفعل.")
        # حالة قديمة: القيد عُكس من اليومية ولم يُزامَن السجل.
        recognition.reversed = True
        recognition.save(update_fields=["reversed"])
        advance.recognized_amount = _recognized_amount_as_of(advance)
        if advance.status != CustomerAdvance.Status.REVERSED:
            advance.status = _advance_status(advance)
        advance.save(update_fields=["recognized_amount", "status"])
        _log_advance_recognition_reversal(recognition, advance, created_by)
        _reset_schedule_line_for(recognition)
        return recognition
    if advance.status == CustomerAdvance.Status.REVERSED:
        raise ValueError("الدفعة المقدمة معكوسة — لا يمكن عكس اعتراف منها.")
    reverse_journal(head, created_by=created_by, entry_date=entry_date)
    recognition.refresh_from_db()
    advance.refresh_from_db()
    _log_advance_recognition_reversal(recognition, advance, created_by)
    _reset_schedule_line_for(recognition)
    return recognition


@transaction.atomic
def reverse_customer_advance(
    advance, *, created_by=None, confirm_negative_treasury=None, entry_date=None
) -> CustomerAdvance:
    """عكس الدفعة المقدمة نفسها: عكس قيد القبض ورد رصيد الخزينة.

    يُرفض إن وُجد اعتراف قائم بالإيراد — اعكس الاعترافات أولًا حتى
    لا يبقى إيراد معترف به بلا التزام يقابله.
    """
    advance = CustomerAdvance.objects.select_for_update().get(pk=advance.pk)
    if advance.status == CustomerAdvance.Status.REVERSED:
        raise ValueError("الدفعة المقدمة معكوسة بالفعل.")
    if advance.recognized_amount > 0:
        raise ValueError("توجد اعترافات إيراد قائمة على الدفعة — اعكسها أولًا ثم اعكس الدفعة.")
    if advance.allocated_amount > 0:
        raise ValueError("الدفعة مخصصة على فواتير — اعكس تخصيصاتها أولًا ثم اعكس الدفعة.")
    if advance.refunded_amount > 0:
        raise ValueError("الدفعة مردود منها للعميل — اعكس الردود أولًا ثم اعكس الدفعة.")
    txn = advance.treasury_transaction
    if txn is not None and txn.journal_entry_id:
        reverse_journal(
            txn.journal_entry,
            created_by=created_by,
            confirm_negative_treasury=confirm_negative_treasury,
            entry_date=entry_date,
        )
    advance.status = CustomerAdvance.Status.REVERSED
    advance.save(update_fields=["status"])
    log_action(
        user=created_by,
        company=advance.company,
        action="reverse",
        resource_type="customer_advance",
        object_id=advance.pk,
        branch=getattr(advance, "branch", None),
        label=advance.number,
        details={"amount": str(advance.amount), "customer_id": advance.customer_id, "branch_id": advance.branch_id},
    )
    return advance


def _post_customer_advance_allocation(
    advance, invoice, amount, *, allocation_date, notes="", created_by=None, origin="AUTO", fx=None
):
    """ترحيل تخصيص واحد: مدين 2140 / دائن 1100 + سجل التخصيص + تحديث الدفعة.

    القيد منفصل عن قيد الفاتورة، فله مسار عكس مستقل (reverse_customer_advance_allocation)
    ومزامنة عند عكسه من دفتر اليومية. القفل على الدفعة مسؤولية المستدعي.

    origin: AUTO (استهلاك تلقائي عند الترحيل) أو MANUAL (قرار محاسب على
    دفعة وفاتورة محددتين). كل تخصيص يدوي يُسجَّل في سجل التدقيق بمن
    أنشأه ووقته والمبلغ والدفعة والفاتورة.
    """
    # فاتورة أجنبية: القيد بعملة الفاتورة وبسعرها، والمبلغ الأجنبي
    # المقابل = الأساسي ÷ سعر الفاتورة — فلا تبقى ذمة 1100 الأجنبية
    # كاملة بعد سداد جزء منها، وتُحسب إعادة التقييم على المتبقي وحده.
    # سعر القيد = المبلغ ÷ المبلغ الأجنبي (فرق تقريب أقل من مليم) حتى
    # يتحقق شرط post_journal: الأساسي = الأجنبي × السعر.
    tax_share = Decimal("0")
    if fx is not None:
        currency = invoice.currency
        rate = fx["rate"]
        # حصة ضريبة الدفعة من هذا الجزء: تُقيَّد بالجنيه في قيد مستقل بعد
        # قيد العملة الأجنبية (القيد الأجنبي يلزمه توازن بالأجنبي، والضريبة
        # لا عملة لها في الفاتورة). أثرها الصافي نفس أثر المسار المحلي:
        # مدين 2140 بالصافي + مدين 2100 بحصة الضريبة / دائن 1100 بالإجمالي.
        tax_share = _advance_tax_for(advance, amount)
        lines = [
            {
                "account": resolve_tree_account(advance.company, DEFERRED_REVENUE_CODE, advance.ledger_account),
                "debit": amount,
                "credit": Decimal("0"),
                "debit_fc": fx["fc_settled"],
                "credit_fc": Decimal("0"),
            },
            {
                "account": customer_control_account(advance.company),
                "debit": Decimal("0"),
                "credit": amount,
                "debit_fc": Decimal("0"),
                "credit_fc": fx["fc_settled"],
            },
        ]
    else:
        currency = None
        rate = None
        # ضريبة الدفعة سبق استحقاقها يوم القبض، والفاتورة تثبت ضريبتها هي عند
        # الترحيل. فالتخصيص يسدّد ذمة الفاتورة بالإجمالي: مدين 2140 بالصافي،
        # ومدين 2100 بحصة الضريبة (إطفاء ضريبة القبض مقابل ضريبة الفاتورة)،
        # دائن 1100 بالإجمالي — بلا ازدواج على 2100 وبلا بقية على 1100.
        tax_share = _advance_tax_for(advance, amount)
        lines = [
            {
                "account": resolve_tree_account(advance.company, DEFERRED_REVENUE_CODE, advance.ledger_account),
                "debit": amount - tax_share,
                "credit": Decimal("0"),
            },
            {"account": customer_control_account(advance.company), "debit": Decimal("0"), "credit": amount},
        ]
        if tax_share > 0:
            lines.insert(
                1,
                {"account": vat_account(advance.company), "debit": tax_share, "credit": Decimal("0")},
            )
    entry = post_journal(
        company=advance.company,
        entry_date=allocation_date,
        description=f"تخصيص دفعة مقدمة {advance.number} على فاتورة {invoice.number}",
        lines=lines,
        source_type="customer_advance_allocation",
        source_id=f"{advance.number}:{invoice.number}",
        created_by=created_by,
        currency=currency,
        exchange_rate=rate,
        branch=advance.branch,
    )
    allocation = CustomerAdvanceAllocation.objects.create(
        advance=advance,
        invoice=invoice,
        amount=amount,
        allocation_date=allocation_date,
        journal_entry=entry,
        origin=origin,
        settled_fc=fx["fc_settled"] if fx else None,
        settled_base=(fx.get("settled_original_base") or amount) if fx else None,
        carrying_settled=(fx.get("carrying_settled") or amount) if fx else None,
        notes=notes,
        created_by=created_by,
    )
    if fx is not None and tax_share > 0:
        # إطفاء ضريبة القبض مقابل ضريبة الفاتورة: 2140 دائن بحصة الضريبة
        # و2100 مدين بها، فتصير ضريبة الدفعة معلنة مرة واحدة يوم القبض
        # وتُخصم من ضريبة الفاتورة يوم ترحيلها — بلا ازدواج على 2100.
        post_journal(
            company=advance.company,
            entry_date=allocation_date,
            description=f"ضريبة تخصيص دفعة مقدمة {advance.number} على فاتورة {invoice.number}",
            lines=[
                {
                    "account": vat_account(advance.company),
                    "debit": tax_share,
                    "credit": Decimal("0"),
                },
                {
                    "account": resolve_tree_account(advance.company, DEFERRED_REVENUE_CODE, advance.ledger_account),
                    "debit": Decimal("0"),
                    "credit": tax_share,
                },
            ],
            source_type="customer_advance_allocation_tax",
            source_id=str(allocation.pk),
            created_by=created_by,
            branch=advance.branch,
        )
    # فرق العملة المحقق عند التخصيص — كما في الإيصال: النقد (المقدم)
    # مقابل القيمة الدفترية للجزء المسدد. القيد الأجنبي يحمل حركة الأجنبي
    # وحدها، وفرق الأساسي لا يدخل قيدًا بعملة أجنبية (يلزمه توازن أجنبي)،
    # فيُرحّل في قيد مستقل بالعملة الأساسية على 4710/5710 و1100.
    if fx is not None and fx.get("realized_signed"):
        realized = Decimal(str(fx["realized_signed"]))
        if realized != 0:
            realized_lines = (
                [
                    {
                        "account": linked_account(advance.company, "realized_fx_loss_account"),
                        "debit": -realized,
                        "credit": Decimal("0"),
                    },
                    {"account": customer_control_account(advance.company), "debit": Decimal("0"), "credit": -realized},
                ]
                if realized < 0
                else [
                    {"account": customer_control_account(advance.company), "debit": realized, "credit": Decimal("0")},
                    {
                        "account": linked_account(advance.company, "realized_fx_gain_account"),
                        "debit": Decimal("0"),
                        "credit": realized,
                    },
                ]
            )
            post_journal(
                company=advance.company,
                entry_date=allocation_date,
                description=f"فرق عملة محقق — تخصيص دفعة مقدمة {advance.number} على فاتورة {invoice.number}",
                lines=realized_lines,
                source_type="customer_advance_allocation_fx",
                source_id=str(allocation.pk),
                created_by=created_by,
                branch=advance.branch,
            )
    # فرق العملة غير المحقق الذي خرج مع الجزء المسدد يُنقل إلى المحقق
    # في نفس وقت التخصيص — كما يفعل الإيصال: بلا هذا يبقى في 4720/5720
    # حتى إعادة التقييم التالية، ويظهر الفرق محققًا هناك متأخرًا.
    if fx is not None and fx.get("carrying_settled") is not None and fx.get("settled_original_base") is not None:
        settled_unrealized = fx["carrying_settled"] - fx["settled_original_base"]
        if settled_unrealized != 0:
            from currency.services import reclassify_settled_unrealized_fx

            reclassify_settled_unrealized_fx(
                company=advance.company,
                unrealized=settled_unrealized,
                entry_date=allocation_date,
                settlement_entry=entry,
                user=created_by,
                branch=advance.branch,
                label=f"تخصيص مقدم {advance.number}",
            )
    advance.allocated_amount += amount
    advance.status = _advance_status(advance)
    advance.save(update_fields=["allocated_amount", "status"])
    log_action(
        user=created_by,
        company=advance.company,
        action="allocate",
        resource_type="customer_advance",
        object_id=advance.pk,
        branch=getattr(advance, "branch", None),
        label=advance.number,
        details={
            "origin": origin,
            "allocation": allocation.pk,
            "advance_number": advance.number,
            "invoice": invoice.pk,
            "invoice_number": invoice.number,
            "amount": str(amount),
            "allocated_after": str(advance.allocated_amount),
            "status": advance.status,
            "journal_entry": entry.number,
        },
    )
    return allocation


@transaction.atomic
def allocate_customer_advance(advance, *, invoice, amount, allocation_date=None, notes="", created_by=None):
    """تخصيص دفعة مقدمة على فاتورة مبيعات مرحّلة: مدين 2140 / دائن 1100.

    يُطفئ التزام الإيراد المقدم ويسدّد ذمة العميل بلا إيراد جديد —
    الإيراد يُعترف به مرة واحدة في قيد الفاتورة. الشروط: نفس الشركة
    والعميل والفرع، فاتورة آجلة مرحّلة، والمبلغ لا يتجاوز متبقي الدفعة
    ولا متبقي الفاتورة (بعد المرتجعات والدفعات والإيصالات وتخصيصات
    الدفعات المقدمة السابقة عليها).
    """
    amount = Decimal(str(amount))
    if amount <= 0:
        raise ValueError("مبلغ التخصيص يجب أن يكون أكبر من صفر.")
    # قفل صف الفاتورة: تخصيصان متزامنان على الفاتورة نفسها يتسلسلان،
    # والثاني يرى متبقيها بعد الأول فلا يتجاوزان إجماليها (مراجعة 15 ديسمبر).
    invoice = SalesInvoice.objects.select_for_update().get(pk=invoice.pk)
    advance = CustomerAdvance.objects.select_for_update().get(pk=advance.pk)
    if advance.status == CustomerAdvance.Status.REVERSED:
        raise ValueError("الدفعة المقدمة معكوسة — لا يمكن التخصيص منها.")
    if invoice.company_id != advance.company_id:
        raise ValueError("فاتورة التخصيص لا تنتمي إلى شركة الدفعة المقدمة.")
    if invoice.customer_id != advance.customer_id:
        raise ValueError("فاتورة التخصيص لعميل آخر غير عميل الدفعة المقدمة.")
    if advance.branch_id is not None and invoice.branch_id != advance.branch_id:
        raise ValueError("فرع الفاتورة لا يطابق فرع الدفعة المقدمة — لا يُخصَّص مقدم فرع على فاتورة فرع آخر.")
    if invoice.payment_method != SalesInvoice.PaymentMethod.CREDIT:
        raise ValueError("الدفعة المقدمة تُخصَّص على فاتورة آجلة فقط — فاتورة النقدي/البنك محصّلة أصلًا.")
    if invoice.status != SalesInvoice.Status.POSTED:
        raise ValueError("الفاتورة غير مرحّلة — التخصيص بعد ترحيلها.")
    remaining_advance = advance_gross_remaining(advance)
    if amount > remaining_advance:
        raise ValueError(f"مبلغ التخصيص ({amount}) أكبر من المتبقي من الدفعة المقدمة ({remaining_advance}).")
    allocation_date = allocation_date or clock_today()
    if allocation_date < advance.advance_date:
        raise ValueError("تاريخ التخصيص لا يسبق تاريخ الدفعة المقدمة.")
    # أصول-10: تخصيص بتاريخ مستقبلي كان يُقيد اليوم فيسدّد ذمة ويطفئ
    # 2140 قبل أوانه (نفس قاعدة الاعتراف المستقبلي المرفوض).
    if allocation_date > clock_today():
        raise ValueError(
            f"تاريخ التخصيص ({allocation_date}) في المستقبل — لا تُسدَّد ذمة ولا يُطفأ "
            "التزام الإيراد المقدم قبل تاريخ التخصيص الفعلي. خصّص بتاريخ اليوم أو قبله."
        )
    # بند ٢٤: تخصيص بتاريخ قبل تاريخ الفاتورة يقع في فترة قبل وجود الفاتورة:
    # ذمة تظهر مسددة والتزام مدين في شهر لم يكن فيه التزام.
    if allocation_date < invoice.invoice_date:
        raise ValueError(
            f"تاريخ التخصيص ({allocation_date}) يسبق تاريخ الفاتورة ({invoice.invoice_date}) — "
            "خصّص بتاريخ الفاتورة أو بعده."
        )
    # متبقي الفاتورة يشمل خصم المنبع والمرتجعات والدفعات والإيصالات
    # وتخصيصات الدفعات المقدمة القائمة — فمجموع التخصيصات لا يتجاوز
    # إجمالي الفاتورة أبدًا.
    remaining_invoice = invoice_remaining_for_allocation(advance.company, invoice)
    if amount > remaining_invoice:
        raise ValueError(f"مبلغ التخصيص ({amount}) أكبر من المتبقي على الفاتورة ({remaining_invoice}).")
    fx = _advance_allocation_fx(
        advance.company, invoice, amount, remaining_base=remaining_invoice, on_date=allocation_date
    )
    # تخصيص يدوي صريح: يتخطى ترتيب الأقدم أولًا، ويخرج الدفعة من
    # الاستهلاك التلقائي بعد ذلك (consume_customer_advances_on_invoice).
    return _post_customer_advance_allocation(
        advance,
        invoice,
        amount,
        allocation_date=allocation_date,
        notes=notes,
        created_by=created_by,
        origin=CustomerAdvanceAllocation.Origin.MANUAL,
        fx=fx,
    )


def _advance_allocation_fx(company, invoice, amount, *, remaining_base=None, on_date=None):
    """المبلغ الأجنبي والقيمة الدفترية لتخصيص دفعة مقدمة على فاتورة أجنبية.

    القاعدة: الذمة والفاتورة بعملة أجنبية، والمقدم بالجنيه. المقارنة
    والسقف بالعملة الأساسية (إجمالي الفاتورة محفوظ أساسيًا)، والمبلغ
    الأجنبي المسدد = المبلغ الأساسي ÷ سعر صرف الفاتورة — فلا يبقى رصيد
    1100 الأجنبي كاملًا بعد السداد. سعر القيد يُضبط على المبلغ ÷
    المبلغ الأجنبي ليبقى الأساسي = الأجنبي × السعر بمليم التقريب.

    ومع remaining_base تُحسب القيمة الدفترية للجزء المسدد بنفس دالة
    الإيصال (settled_invoice_fx): المتبقي الأصلي + نصيبه من فروق إعادة
    التقييم المتراكمة. بلا ذلك كان carrying_settled = settled_base
    فتُحمل فروق الجزء المسدد على المتبقي، وتُسجَّل في إعادة التقييم
    التالية غير محققة بدل أن تتحقق وقت التخصيص.
    """
    if not invoice.currency_id or invoice.currency_id == company.currency_id:
        return None
    invoice_rate = Decimal(str(invoice.exchange_rate or 0))
    if invoice_rate <= 0:
        return None
    fc = (Decimal(str(amount)) / invoice_rate).quantize(CENT, rounding=ROUND_HALF_UP)
    if fc <= 0:
        return None
    simple = {"fc_settled": fc, "rate": (Decimal(str(amount)) / fc).quantize(Decimal("0.000001"))}
    if remaining_base is None:
        return simple
    from currency.services import settled_invoice_fx

    full = settled_invoice_fx(
        company,
        kind="SALES",
        invoice=invoice,
        cash_amount=amount,
        settlement_date=on_date,
        remaining_base_original=remaining_base,
        amount_fc=fc,
    )
    return full or simple


def _service_contract_id_for_invoice(invoice):
    """عقد الخدمة الذي تخصه الفاتورة (أمر شغل أو دورة اشتراك)، أو None.

    استيراد كسول: retail لا يستورد services عند التحميل (services يستورد
    retail) — نفس نمط بقية الفحوص العابرة للموديولات هنا.
    """
    from services.models import ServiceBillingCycle

    contract_id = invoice.service_orders.exclude(contract__isnull=True).values_list("contract_id", flat=True).first()
    if contract_id:
        return contract_id
    return ServiceBillingCycle.objects.filter(sales_invoice=invoice).values_list("contract_id", flat=True).first()


@transaction.atomic
def consume_customer_advances_on_invoice(invoice, user=None):
    """استهلاك أقدم الدفعات المقدمة على فاتورة آجلة عند ترحيلها: مدين 2140 / دائن 1100.

    مرآة consume_supplier_advances: نفس الشركة والعميل والفرع، ودفعة
    بتاريخ لا يلي تاريخ الفاتورة، وبقدر المستحق الصافي (الإجمالي − خصم
    المنبع) فقط — فيبقى الفائض مقدمًا مفتوحًا لفاتورة لاحقة. بلا هذا
    الاستهلاك يبقى الإيراد صحيحًا لكن ذمة العميل قائمة رغم سداده بالدفعة
    المقدمة، فيُطالب مرتين.

    التخصيص اليدوي يستثني مبلغه وحده (allocated_amount)، والباقي يظل
    مؤهلًا للاستهلاك التلقائي. وإخراج الدفعة كلها من التلقائي قرار
    محاسب صريح بمفتاح lock_auto_allocation على الدفعة.
    """
    if invoice.payment_method != SalesInvoice.PaymentMethod.CREDIT:
        return []
    owed = (Decimal(str(invoice.total)) - (invoice.wht_amount or Decimal("0"))).quantize(CENT, rounding=ROUND_HALF_UP)
    if owed <= 0:
        return []
    advances = (
        CustomerAdvance.objects.select_for_update()
        .filter(
            company=invoice.company,
            branch=invoice.branch,
            customer=invoice.customer,
            advance_date__lte=invoice.invoice_date,
        )
        .exclude(status=CustomerAdvance.Status.REVERSED)
        .filter(lock_auto_allocation=False)
        .order_by("advance_date", "id")
    )
    # المقدمة تُستهلك تلقائيًا داخل عقدها فقط (MH-008): مقدمة عقد خدمة
    # على فاتورة عقد آخر كانت تُخصَّص FIFO بمجرد تطابق العميل والفرع،
    # فتُسدد بها فاتورة عقد ثانٍ ويبقى عقدها بلا سداد. الفاتورة بلا عقد
    # خدمة لا تستهلك مقدمة مربوطة بعقد؛ والمقدمة بلا عقد لا تُستهلك
    # تلقائيًا على فاتورة عقد خدمة — كلاهما يحتاج تخصيصًا صريحًا.
    invoice_contract_id = _service_contract_id_for_invoice(invoice)
    if invoice_contract_id is not None:
        advances = advances.filter(contract_id=invoice_contract_id)
    else:
        advances = advances.filter(contract__isnull=True)
    allocations = []
    for advance in advances:
        if owed <= 0:
            break
        remaining = advance_gross_remaining(advance)
        if remaining <= 0:
            continue
        take = min(remaining, owed)
        remaining_invoice = invoice_remaining_for_allocation(invoice.company, invoice)
        fx = _advance_allocation_fx(
            invoice.company, invoice, take, remaining_base=remaining_invoice, on_date=invoice.invoice_date
        )
        allocations.append(
            _post_customer_advance_allocation(
                advance,
                invoice,
                take,
                allocation_date=invoice.invoice_date,
                notes="تخصيص تلقائي عند ترحيل الفاتورة",
                created_by=user,
                origin=CustomerAdvanceAllocation.Origin.AUTO,
                fx=fx,
            )
        )
        owed -= take
    return allocations


@transaction.atomic
def reverse_customer_advance_allocation(allocation, *, created_by=None, entry_date=None) -> CustomerAdvanceAllocation:
    """عكس تخصيص: يعود المبلغ التزامًا مفتوحًا (2140) وتعود ذمة الفاتورة (1100).

    إن كان القيد قائمًا فعكسُه يزامن التخصيص والدفعة في المعاملة نفسها
    (reverse_journal)؛ وهذا المسار يعكس القيد ثم يسجّل الحدث.
    """
    allocation = CustomerAdvanceAllocation.objects.select_for_update().get(pk=allocation.pk)
    if allocation.reversed:
        raise ValueError("تخصيص الدفعة المقدمة معكوس بالفعل.")
    advance = CustomerAdvance.objects.select_for_update().get(pk=allocation.advance_id)
    if advance.status == CustomerAdvance.Status.REVERSED:
        raise ValueError("الدفعة المقدمة معكوسة — لا يمكن عكس تخصيص منها.")
    if allocation.journal_entry_id:
        from accounting.models import JournalEntry

        from currency.services import reverse_settled_unrealized_fx

        journal_number = allocation.journal_entry.number
        settlement_entry = allocation.journal_entry
        reversal = reverse_journal(settlement_entry, created_by=created_by, entry_date=entry_date)
        # فرق العملة المحقق وإعادة التصنيف المرتبطان بالتخصيص يُعكسان معه:
        # بدونهما يبقى 1100 ناقصًا بالقيمة الدفترية بعد عكس التخصيص،
        # والخسارة المحققة قائمة، ونصيب الفرق يخرج من المتبقي في
        # التخصيص التالي (settled_portion من صف لم يعد قائمًا).
        for extra in JournalEntry.objects.filter(
            company_id=advance.company_id,
            source_type__in=("customer_advance_allocation_fx", "customer_advance_allocation_tax"),
            source_id=str(allocation.pk),
            status=JournalEntry.Status.POSTED,
            reversal_of__isnull=True,
        ).order_by("pk"):
            reverse_journal(extra, created_by=created_by, entry_date=reversal.entry_date)
        reverse_settled_unrealized_fx(settlement_entry, reversal, user=created_by)
        allocation.refresh_from_db()
        advance.refresh_from_db()
        log_action(
            user=created_by,
            company=advance.company,
            action="reverse_allocation",
            resource_type="customer_advance",
            object_id=advance.pk,
            branch=getattr(advance, "branch", None),
            label=advance.number,
            details={
                "origin": allocation.origin,
                "allocation": allocation.pk,
                "advance_number": advance.number,
                "invoice": allocation.invoice_id,
                "amount": str(allocation.amount),
                "allocated_after": str(advance.allocated_amount),
                "status": advance.status,
                "journal_entry": journal_number,
            },
        )
        return allocation
    # تخصيص بلا قيد (لا ينشأ في المسار الحالي) — يُلتئم السجل وحده.
    allocation.reversed = True
    allocation.save(update_fields=["reversed"])
    advance.allocated_amount -= allocation.amount
    advance.status = _advance_status(advance)
    advance.save(update_fields=["allocated_amount", "status"])
    log_action(
        user=created_by,
        company=advance.company,
        action="reverse_allocation",
        resource_type="customer_advance",
        object_id=advance.pk,
        branch=getattr(advance, "branch", None),
        label=advance.number,
        details={
            "origin": allocation.origin,
            "allocation": allocation.pk,
            "advance_number": advance.number,
            "invoice": allocation.invoice_id,
            "amount": str(allocation.amount),
            "allocated_after": str(advance.allocated_amount),
            "status": advance.status,
        },
    )
    return allocation


@transaction.atomic
def set_customer_advance_auto_allocation_lock(advance, *, locked, created_by=None) -> CustomerAdvance:
    """قفل/فتح الاستهلاك التلقائي للدفعة: الدفعة كلها تخرج من التخصيص
    التلقائي عند ترحيل الفواتير ما دام المفتاح مفتوحًا، ثم تعود مؤهلة
    عند إقفاله. لا يمس أي رصيد ولا قيد، ويُسجَّل في سجل التدقيق.
    """
    advance = CustomerAdvance.objects.select_for_update().get(pk=advance.pk)
    locked = bool(locked)
    if advance.status == CustomerAdvance.Status.REVERSED:
        raise ValueError("الدفعة المقدمة معكوسة — لا يمكن تغيير قفل التخصيص التلقائي.")
    previous = advance.lock_auto_allocation
    if previous == locked:
        return advance
    advance.lock_auto_allocation = locked
    advance.save(update_fields=["lock_auto_allocation"])
    log_action(
        user=created_by,
        company=advance.company,
        action="lock_auto_allocation" if locked else "unlock_auto_allocation",
        resource_type="customer_advance",
        object_id=advance.pk,
        branch=getattr(advance, "branch", None),
        label=advance.number,
        details={
            "advance_number": advance.number,
            "locked": locked,
            "previous": previous,
            "customer_id": advance.customer_id,
            "remaining_amount": str(advance.remaining_amount),
        },
    )
    return advance


@transaction.atomic
def refund_customer_advance(
    advance,
    *,
    amount,
    refund_date=None,
    treasury_account=None,
    notes="",
    created_by=None,
    confirm_negative_treasury=None,
) -> CustomerAdvanceRefund:
    """رد جزئي/كلي من دفعة مقدمة: مدين 2140 / دائن الخزينة.

    يخفض التزام الإيراد المقدم بالجزء المردود ولا يمس 1100 ولا الإيراد،
    فيبقى الباقي مقدمًا قائمًا (مثال: مقدم 10,000، رد 2,000 ← التزام 8,000).
    السقف هو الرصيد غير المستهلك (بعد الاعتراف والتخصيص والردود السابقة).
    """
    from treasury.services import post_treasury_transaction

    amount = Decimal(str(amount))
    if amount <= 0:
        raise ValueError("مبلغ الرد يجب أن يكون أكبر من صفر.")
    advance = CustomerAdvance.objects.select_for_update().get(pk=advance.pk)
    if advance.status == CustomerAdvance.Status.REVERSED:
        raise ValueError("الدفعة المقدمة معكوسة — لا يمكن الرد منها.")
    # السقف على ما لم يُستهلك فعليًا (الصافي مُعادًا لإجماليه): طرح الاعتراف
    # من الإجمالي كان يترك ضريبة الدفعة «متبقيًا» وهميًا بعد إطفاء الجدول
    # كاملًا، فيُقبل ردّها نقدًا من 2140 وهي ليست فيه.
    remaining = advance_refundable(advance)
    if amount > remaining:
        raise ValueError(f"مبلغ الرد ({amount}) أكبر من الرصيد غير المستهلك من الدفعة ({remaining}).")
    treasury_account = treasury_account or advance.treasury_account
    if treasury_account is None:
        raise ValueError("حدد حساب الخزينة الذي يُرد منه — الدفعة مصدرها شيك بلا حساب خزينة.")
    if treasury_account.company_id != advance.company_id:
        raise ValueError("حساب الخزينة لا ينتمي إلى شركة الدفعة المقدمة.")
    if treasury_account.branch_id is not None and treasury_account.branch_id != advance.branch_id:
        raise ValueError("حساب الخزينة لا يطابق فرع الدفعة المقدمة — اختر خزينة من نفس الفرع.")
    refund_date = refund_date or clock_today()
    if refund_date < advance.advance_date:
        raise ValueError("تاريخ الرد لا يسبق تاريخ الدفعة المقدمة.")
    # رد مبلغ سبق استحقاق ضريبته يوم القبض: الضريبة تُصحَّح بتاريخ الرد
    # (إشعار دائن) — مدين 2100 بحصتها ومدين 2140 بالصافي، فلا تبقى ضريبة
    # مخرجات معلّقة على دفعة ردّها العميل.
    refund_tax = _advance_tax_for(advance, amount)
    refund_counterpart = resolve_tree_account(advance.company, DEFERRED_REVENUE_CODE, advance.ledger_account)
    refund_lines = None
    if refund_tax > 0:
        refund_lines = [
            {"account": refund_counterpart, "debit": amount - refund_tax, "credit": Decimal("0")},
            {"account": vat_account(advance.company), "debit": refund_tax, "credit": Decimal("0")},
        ]
    txn = post_treasury_transaction(
        company=advance.company,
        treasury_account=treasury_account,
        kind="PAYMENT",
        amount=amount,
        transaction_date=refund_date,
        description=f"رد من دفعة مقدمة {advance.number} — {advance.customer.name}",
        counterpart_account=refund_counterpart,
        counterpart_lines=refund_lines,
        created_by=created_by,
        confirm_negative_treasury=confirm_negative_treasury,
        branch=advance.branch,
    )
    refund = CustomerAdvanceRefund.objects.create(
        advance=advance,
        treasury_account=treasury_account,
        treasury_transaction=txn,
        amount=amount,
        refund_date=refund_date,
        notes=notes,
        created_by=created_by,
    )
    advance.refunded_amount += amount
    advance.status = _advance_status(advance)
    advance.save(update_fields=["refunded_amount", "status"])
    log_action(
        user=created_by,
        company=advance.company,
        action="refund",
        resource_type="customer_advance",
        object_id=advance.pk,
        branch=getattr(advance, "branch", None),
        label=advance.number,
        details={
            "amount": str(amount),
            "refund": refund.pk,
            "refunded_after": str(advance.refunded_amount),
            "status": advance.status,
            "treasury_account": treasury_account.pk,
            "treasury_transaction": txn.pk,
        },
    )
    return refund


@transaction.atomic
def reverse_customer_advance_refund(
    refund, *, created_by=None, confirm_negative_treasury=None, entry_date=None
) -> CustomerAdvanceRefund:
    """عكس رد: قيد عكسي يعيد المبلغ إلى التزام الإيراد المقدم ويردّ الخزينة."""
    refund = CustomerAdvanceRefund.objects.select_for_update().get(pk=refund.pk)
    if refund.reversed:
        raise ValueError("الرد معكوس بالفعل.")
    advance = CustomerAdvance.objects.select_for_update().get(pk=refund.advance_id)
    txn = refund.treasury_transaction
    if txn is not None and txn.journal_entry_id:
        reverse_journal(
            txn.journal_entry,
            created_by=created_by,
            confirm_negative_treasury=confirm_negative_treasury,
            entry_date=entry_date,
        )
        refund.refresh_from_db()
        advance.refresh_from_db()
        log_action(
            user=created_by,
            company=advance.company,
            action="reverse_refund",
            resource_type="customer_advance",
            object_id=advance.pk,
            branch=getattr(advance, "branch", None),
            label=advance.number,
            details={
                "refund": refund.pk,
                "amount": str(refund.amount),
                "refunded_after": str(advance.refunded_amount),
                "status": advance.status,
            },
        )
        return refund
    refund.reversed = True
    refund.save(update_fields=["reversed"])
    advance.refunded_amount -= refund.amount
    advance.status = _advance_status(advance)
    advance.save(update_fields=["refunded_amount", "status"])
    log_action(
        user=created_by,
        company=advance.company,
        action="reverse_refund",
        resource_type="customer_advance",
        object_id=advance.pk,
        branch=getattr(advance, "branch", None),
        label=advance.number,
        details={"refund": refund.pk, "amount": str(refund.amount), "status": advance.status},
    )
    return refund


@transaction.atomic
def _reverse_receipt_advance(advance, *, created_by=None):
    """عكس دفعة مقدمة وُلدت من إيصال: عكس قيد إعادة التصنيف 1100/2140.

    الدفعة هنا بلا حركة خزينة (النقد سجّله الإيصال)، فالعكس على قيد
    إعادة التصنيف وحده — والمبلغ يعود من 2140 إلى 1100 فيعكس الإيصال
    أثره كاملًا.
    """
    from accounting.models import JournalEntry
    from accounting.services import reverse_journal

    entry = JournalEntry.objects.filter(
        company=advance.company,
        source_type="customer_advance",
        source_id=str(advance.pk),
        status=JournalEntry.Status.POSTED,
    ).first()
    if entry is not None:
        reverse_journal(entry, created_by=created_by)
    advance.status = CustomerAdvance.Status.REVERSED
    advance.save(update_fields=["status"])
    log_action(
        user=created_by,
        company=advance.company,
        action="reverse",
        resource_type="customer_advance",
        object_id=advance.pk,
        branch=getattr(advance, "branch", None),
        label=advance.number,
        details={"amount": str(advance.amount), "reason": "reversal_of_source_receipt"},
    )
    return advance


@transaction.atomic
def reverse_customer_receipt(
    receipt: CustomerReceipt, *, created_by=None, entry_date=None, allow_cheque_clearance: bool = False
) -> CustomerReceipt:
    """عكس إيصال تحصيل: القيد وحركة الخزينة والمستند معًا.

    الأصل يبقى محفوظًا، وقيد العكس يلغي القيد (reverse_journal يردّ رصيد
    الخزينة التشغيلي). التخصيصات تبقى للسجل، وكل تقارير الذمم تطرح
    التخصيص فقط ما دام قيد إيصاله فعّالًا (effective_linked_journal_q)،
    فتعود ذمة الفاتورة وأعمارها إلى ما كانتا عليه قبل التحصيل. الجديد
    هنا أن الإيصال نفسه يصبح REVERSED ومربوطًا بقيد العكس، فلا يبقى
    إيصال قائم في الشاشة بينما الأستاذ يقول غير ذلك.

    يُرفض العكس عند حركات لاحقة مبنية على الإيصال: فاتورة مخصصة لم تعد
    مرحّلة، أو قيد مطابَق في تسوية بنكية.
    """
    receipt = CustomerReceipt.objects.select_for_update().get(pk=receipt.pk)
    if receipt.status == CustomerReceipt.Status.REVERSED:
        raise ValueError("إيصال التحصيل معكوس بالفعل — لا يُعكس مرتين.")
    txn = receipt.treasury_transaction
    entry = txn.journal_entry if txn is not None else None
    if entry is None:
        raise ValueError("إيصال التحصيل بلا حركة خزينة أو قيد مرتبط — لا يمكن عكسه آليًا، راجع سجل التدقيق.")
    from accounting.models import JournalEntry
    from accounting.services import reverse_journal

    if entry.status != JournalEntry.Status.POSTED:
        raise ValueError("قيد الإيصال غير مرحّل أو معكوس بالفعل — لا يمكن عكس الإيصال.")
    # الإيصال الذي حصّل شيكًا لا يُعكس من شاشة إيصالات العملاء: الورقة
    # ومبلغها المحصَّل وحالتها يملكها مسار الشيك، وعكسه من هنا كان يردّ
    # البنك و١١٠٠ ويترك الشيك يقول إنه حصّل ما لم يُحصّل.
    if not allow_cheque_clearance:
        from cheques.models import Cheque, ChequeClearance

        cheque = Cheque.objects.filter(clearance_receipt_id=receipt.pk).first()
        if cheque is None and ChequeClearance.objects.filter(journal_entry=entry).exists():
            cheque = ChequeClearance.objects.filter(journal_entry=entry).select_related("cheque").first().cheque
        if cheque is not None:
            portion = receipt.amount
            raise ValueError(
                f"هذا الإيصال تحصيلٌ للشيك رقم {cheque.cheque_number} — عكسه من شاشة الشيك "
                f"(عكس التحصيل) لا من شاشة إيصالات العملاء. عكس الجزء المؤرخ "
                f"{cheque.cleared_date or cheque.issue_date} بمبلغ {portion} هناك يردّه على الورقة "
                "ويصحّح حالتها ومبلغها المحصَّل مع القيد والبنك."
            )
    bad_alloc = (
        receipt.allocations.select_related("invoice").exclude(invoice__status=SalesInvoice.Status.POSTED).first()
    )
    if bad_alloc is not None:
        raise ValueError(f"الفاتورة المخصصة {bad_alloc.invoice.number} لم تعد مرحّلة — عالج عكسها أولًا قبل عكس الإيصال.")
    from reconciliation.models import StatementLine, StatementMatchAllocation

    if (
        StatementLine.objects.filter(matched_entry=entry).exists()
        or StatementMatchAllocation.objects.filter(journal_entry=entry).exists()
        or entry.carried_reconciliations.exists()
    ):
        raise ValueError("قيد الإيصال مطابَق في تسوية بنكية — فكّ المطابقة أولًا قبل عكس الإيصال.")
    # الدفعة المقدمة المولودة من الجزء غير الموزَّع تُعكس مع الإيصال:
    # بلا ذلك تبقى OPEN وقابلة للاستهلاك بفلوس رجعت للعميل، ويبقى التزام
    # 2140 قائمًا مقابل ذمة 1100 أُعيدت.
    advances = list(receipt.advances.exclude(status=CustomerAdvance.Status.REVERSED))
    for advance in advances:
        if advance.allocated_amount > 0 or advance.recognized_amount > 0 or advance.refunded_amount > 0:
            raise ValueError(
                f"الدفعة المقدمة {advance.number} المولودة من هذا الإيصال مستخدمة — "
                "اعكس تخصيصاتها/اعترافاتها/ردودها أولًا ثم اعكس الإيصال."
            )
    reversal = reverse_journal(entry, created_by=created_by, entry_date=entry_date)
    from currency.services import reverse_settled_unrealized_fx

    reverse_settled_unrealized_fx(entry, reversal, user=created_by)
    for advance in advances:
        _reverse_receipt_advance(advance, created_by=created_by)
    receipt.status = CustomerReceipt.Status.REVERSED
    receipt.reversal_entry = reversal
    receipt.save(update_fields=["status", "reversal_entry"])
    log_action(
        user=created_by,
        company=receipt.company,
        action="reverse",
        resource_type="customer_receipt",
        object_id=receipt.pk,
        branch=getattr(receipt, "branch", None),
        label=receipt.number,
        details={"amount": str(receipt.amount), "reversal_entry": reversal.number},
    )
    return receipt


@transaction.atomic
def reverse_stock_adjustment(adjustment, *, user=None, reason="", allow_count_session=False):
    """عكس تسوية/جرد مرحّلة بمستند عكسي مرتبط (M-089).

    - بند زيادة: تُخصم الطبقات التي أنشأها ترحيل الأصل بعينه (مصدر
      المستند نفسه) — لا أقدم طبقة في المخزن.
    - بند عجز: تُرجَّع الشرائح المحفوظة في `consumed_breakdown` إلى
      طبقاتها ومخازنها، فإن لم يكن التفصيل محفوظًا يُرفض العكس برسالة
      صريحة بدل تقدير.
    - القيد يُعكس بقيد عكسي مرتبط، والأصل يصير REVERSED فلا يُعكس مرتين.
    """
    from accounting.services import reverse_journal
    from retail.costing import restore_stock_layers

    locked = StockAdjustment.objects.select_for_update().get(pk=adjustment.pk)
    adjustment.__dict__.update(locked.__dict__)
    adjustment._state.fields_cache.clear()
    if locked.status == StockAdjustment.Status.REVERSED:
        raise ValueError("التسوية معكوسة بالفعل.")
    if locked.status != StockAdjustment.Status.POSTED:
        raise ValueError("لا تُعكس إلا تسوية مرحّلة.")
    if not allow_count_session and StockCountSession.objects.filter(adjustment=locked).exists():
        # جلسة الجرد تضبط أرصدة التشغيلات مباشرة أيضًا؛ عكس التسوية
        # وحدها يتركها على المعدود — العكس من شاشة الجلسة. مسار عكس
        # الجلسة نفسه يمر من هنا بـallow_count_session فيعكس التسوية
        # وأرصدة التشغيلات معًا (كان يرفض نفسه: تناقض داخلي).
        raise ValueError("هذه التسوية ناتجة عن جلسة جرد — اعكس جلسة الجرد من شاشتها حتى ترجع أرصدة التشغيلات معها.")
    if StockAdjustment.objects.filter(reversal_of=locked).exists():
        raise ValueError("لهذه التسوية مستند عكس بالفعل — لا تُعكس مرتين.")
    if not (reason or "").strip():
        raise ValueError("سبب عكس التسوية مطلوب.")
    if not locked.journal_entry_id:
        raise ValueError("التسوية بلا قيد — لا يمكن عكسها.")
    lines = list(locked.lines.select_related("product", "batch").all())
    if not lines:
        raise ValueError("التسوية بلا بنود.")

    # تحقق كامل قبل أي أثر: كل زيادة يجب أن تكون طبقاتها الموسومة
    # بالمستند كافية، وكل عجز يجب أن يكون له تفصيل محفوظ.
    from retail.models import ProductBatch, Stock, StockAdjustmentLine, StockCostLayer

    gain_layers = {}
    for line in lines:
        diff = line.counted_quantity - line.system_quantity
        if diff > 0:
            base = StockCostLayer.objects.select_for_update().filter(
                company=locked.company,
                branch=locked.branch,
                product=line.product,
                source_type="stock_adjustment",
                quantity__gt=0,
            )
            if line.warehouse_id is not None:
                # بند مرحّل بعد وجود الحقل: مخزنه معروف فيُقصّ عليه.
                base = base.filter(warehouse_id=line.warehouse_id)
            # بند تاريخي بلا مخزن: يبقى السلوك القديم (المصدر وحده) بدل
            # رفض عكس كل التسويات القديمة.
            layers = list(base.filter(source_id=str(locked.pk)).order_by("received_date", "id"))
            if not layers and locked.number:
                # سجل قديم وُسم برقم المستند لا بالمعرّف: يُقبل فقط إن كان
                # الرقم لا يخص تسوية أخرى، وإلا العكس قد يسحب طبقات غيرها.
                if StockAdjustment.objects.filter(company=locked.company, number=locked.number).count() == 1:
                    layers = list(base.filter(source_id=locked.number).order_by("received_date", "id"))
            available = sum((layer.quantity for layer in layers), Decimal("0"))
            if available < diff:
                raise ValueError(
                    f"طبقات الزيادة الأصلية من {line.product.name} غير كافية للعكس "
                    f"(المتاح {available}، المطلوب {diff}) — صُرف جزء منها بعد التسوية؛ "
                    "اعكس الحركات اللاحقة أولًا."
                )
            gain_layers[line.pk] = (diff, layers)
        elif diff < 0 and not line.consumed_breakdown:
            raise ValueError(
                f"بند العجز في {line.product.name} بلا تفصيل شرائح محفوظ — "
                "لا يمكن عكس العجز بدقة. راجع حركة التسوية أو اعكس الحركات اللاحقة يدويًا."
            )

    reversal = StockAdjustment.objects.create(
        company=locked.company,
        branch=locked.branch,
        kind=locked.kind,
        adjustment_date=clock_today(),
        # المسودة أولًا: بند التسوية يرفض الحفظ تحت مستند غير مسودة
        # (حارس StockAdjustmentLine)، فيُرقّى المستند بعد بناء بنوده.
        status=StockAdjustment.Status.DRAFT,
        reversal_of=locked,
        reversal_reason=reason.strip()[:255],
        notes=reason.strip(),
        created_by=user,
    )
    assign_number(reversal, "adjustment_counter", "ADJ")
    for line in lines:
        StockAdjustmentLine.objects.create(
            adjustment=reversal,
            product=line.product,
            system_quantity=line.counted_quantity,
            counted_quantity=line.system_quantity,
            unit_cost=line.unit_cost,
            batch=line.batch,
        )
    reversal.status = StockAdjustment.Status.POSTED
    reversal.save(update_fields=["status"])

    for line in lines:
        diff = line.counted_quantity - line.system_quantity
        if diff > 0:
            needed, layers = gain_layers[line.pk]
            remaining = needed
            # طبقات البند تُقرأ مقفولةً **لحظة الاستخدام** لا من قائمة
            # التحقق: بندان لنفس الصنف والمخزن يتقاسمان الطبقات نفسها،
            # فقائمة التحقق للبند الثاني قُرئت قبل خصم الأول، والكتابة
            # منها كانت تكتب كمية قديمة فوق نتيجة البند السابق — فيبقى في
            # الطبقات جزء من الزيادة بينما الرصيد نزل بالزيادة كلها.
            locked_layers = {
                row.pk: row
                for row in StockCostLayer.objects.select_for_update().filter(pk__in=[layer.pk for layer in layers])
            }
            layers = [locked_layers[layer.pk] for layer in layers if layer.pk in locked_layers]
            for layer in layers:
                if remaining <= 0:
                    break
                take = min(layer.quantity, remaining)
                layer.quantity -= take
                layer.save(update_fields=["quantity"])
                stock = (
                    Stock.objects.select_for_update()
                    .filter(
                        company=locked.company,
                        branch=locked.branch,
                        warehouse_id=layer.warehouse_id,
                        product=line.product,
                    )
                    .first()
                )
                if stock is None:
                    # طبقة في مخزن بلا صف رصيد: التخطّي الصامت كان يترك
                    # الكمية معلّقة بلا رصيد يقابلها. الصف يُنشأ عند الحاجة
                    # كي ينقص الرصيد بالزيادة المعكوسة، والكمية السالبة
                    # تُرفض برسالة صريحة بدل أثر نصفي.
                    stock = Stock.objects.create(
                        company=locked.company,
                        branch=locked.branch,
                        warehouse_id=layer.warehouse_id,
                        product=line.product,
                        quantity=Decimal("0"),
                    )
                stock.quantity -= take
                if stock.quantity < 0:
                    raise ValueError(
                        f"رصيد {line.product.name} في مخزن الطبقة ({layer.warehouse_id}) "
                        f"لا يكفي لعكس الزيادة ({take}) — راجع حركة التسوية قبل العكس."
                    )
                # القيمة الدفترية تخرج مع الكمية المعكوسة: القيد يرجع 1200 إلى
                # ما كان، فبقاء book_value كان يترك المخزون أعلى من الأستاذ
                # بكل قيمة الزيادة المعكوسة (فرق وهمي دائم في المطابقة).
                if stock.quantity == 0:
                    stock.book_value = Decimal("0")
                else:
                    stock.book_value = (stock.book_value - (take * layer.unit_cost)).quantize(
                        CENT, rounding=ROUND_HALF_UP
                    )
                stock.save(update_fields=["quantity", "book_value"])
                remaining -= take
            if line.batch_id:
                batch = ProductBatch.objects.select_for_update().get(pk=line.batch_id)
                batch.quantity -= needed
                batch.save(update_fields=["quantity"])
        elif diff < 0:
            restore_stock_layers(
                company=locked.company,
                branch=locked.branch,
                product=line.product,
                breakdown=line.consumed_breakdown,
                kind=StockMovement.Kind.ADJUSTMENT_GAIN,
                source_type="stock_adjustment_reversal",
                source_id=reversal.number,
                created_by=user,
                movement_date=reversal.adjustment_date,
            )
            if line.batch_id:
                batch = ProductBatch.objects.select_for_update().get(pk=line.batch_id)
                batch.quantity += -diff
                batch.save(update_fields=["quantity"])

    reverse_journal(locked.journal_entry, created_by=user)
    locked.status = StockAdjustment.Status.REVERSED
    locked.save(update_fields=["status"])
    log_action(
        user=user,
        company=locked.company,
        action="reverse",
        resource_type="stock_adjustment",
        object_id=locked.pk,
        branch=locked.branch,
        label=locked.display_number,
        details={"reason": reason.strip()[:255], "reversal_id": reversal.pk},
    )
    return reversal


def reverse_count_session(session, *, user=None, reason=""):
    """عكس جلسة جرد معتمدة: عكس تسويتها الناتجة بكل أثرها.

    الاعتماد ينشئ تسوية مخزون مرحّلة لكل بند فيه فرق، والتسوية نفسها
    تحرّك المخزون وتشغيلته معًا. فعكس التسوية يرجّع الرصيدين معًا،
    والجلسة تصير REVERSED فلا تُعتمد ولا تُعدّل بعدها. ضبط التشغيلات
    مرة ثانية هنا كان يرجّعها مرتين ويفصلها عن المخزون.
    """
    from .models import StockAdjustment

    locked = StockCountSession.objects.select_for_update().get(pk=session.pk)
    session.__dict__.update(locked.__dict__)
    session._state.fields_cache.clear()
    if session.status == StockCountSession.Status.REVERSED:
        raise ValueError("جلسة الجرد معكوسة بالفعل.")
    if session.status != StockCountSession.Status.APPROVED:
        raise ValueError("لا تُعكس إلا جلسة جرد معتمدة.")
    if not (reason or "").strip():
        raise ValueError("سبب عكس جلسة الجرد مطلوب.")
    adjustment = session.adjustment
    if adjustment is None:
        # جلسة باعتماد بلا فروقات: لا تسوية ولا أثر مخزون — الإلغاء
        # يكفي، ولا يُدّعى عكس حركة لم تحدث.
        session.status = StockCountSession.Status.REVERSED
        session.save(update_fields=["status"])
        log_action(
            user=user,
            company=session.company,
            action="reverse",
            resource_type="stock_count_session",
            object_id=session.pk,
            branch=session.branch,
            label=display_number(session),
            details={"reason": reason.strip()[:255], "adjustment": ""},
        )
        return session
    if adjustment.status == StockAdjustment.Status.REVERSED:
        raise ValueError("تسوية الجلسة معكوسة بالفعل — راجع الجلسة قبل العكس.")
    reverse_stock_adjustment(
        adjustment,
        user=user,
        reason=f"عكس جلسة جرد {session.number}: {reason.strip()}",
        allow_count_session=True,
    )
    # أرصدة التشغيلات ترجع مع التسوية نفسها: `reverse_stock_adjustment`
    # يعكس تشغيلة كل بند بقيمته المعاكسة (فرعا الزيادة والعجز). إعادة
    # ضبطها هنا مرة ثانية كانت ترجّع التشغيلة مرتين: جرد ١٠ بعدّ ٧ كان
    # يرجع للمخزون ١٠ وللتشغيلة ١٣ — فينفصل الرصيدان بلا حركة تفسّرهما.
    # حركة استلام أو صرف بعد الاعتماد تبقى قائمة لأن العكس يضيف الفرق
    # المعاكس ولا يضبط رصيدًا مطلقًا.
    session.status = StockCountSession.Status.REVERSED
    session.save(update_fields=["status"])
    log_action(
        user=user,
        company=session.company,
        action="reverse",
        resource_type="stock_count_session",
        object_id=session.pk,
        branch=session.branch,
        label=display_number(session),
        details={"reason": reason.strip()[:255], "adjustment": adjustment.number},
    )
    return session


# ---------------------------------------------------------------------------
# استبدال منتج (بند هـ٣) — مرتجع + بديل، والفرق وحده يُحصَّل أو يُرد
# ---------------------------------------------------------------------------

# مفتاح ربط حساب فرق الاستبدال في إعدادات المحاسبة (لا كود محفور).
EXCHANGE_DIFFERENCE_SETTING = "exchange_difference_account"


def _exchange_side_lines(exchange: ProductExchange, side: str):
    return [line for line in exchange.lines.select_related("product", "invoice_line__invoice") if line.side == side]


def compute_exchange_totals(exchange: ProductExchange) -> ProductExchange:
    """إجماليات الطرفين والفرق من البنود — معاينة قبل الترحيل.

    الضريبة والخصم في طرف المرتجع يورَثان من الفاتورة الأصلية عند
    الترحيل، فتُقرأ الإجماليات النهائية من المستندين الفعليين حينها؛
    هذه الدالة للمعاينة وقبل الترحيل (وشاشة المستند).
    """
    returned = _exchange_side_lines(exchange, ProductExchangeLine.Side.RETURNED)
    replacement = _exchange_side_lines(exchange, ProductExchangeLine.Side.REPLACEMENT)
    r_subtotal, _r_discount, r_tax, r_total = compute_doc_totals(returned)
    p_subtotal, _p_discount, p_tax, p_total = compute_doc_totals(replacement)
    exchange.returned_subtotal = r_subtotal
    exchange.returned_tax_total = r_tax
    exchange.returned_total = r_total
    exchange.replacement_subtotal = p_subtotal
    exchange.replacement_tax_total = p_tax
    exchange.replacement_total = p_total
    exchange.difference = (p_total - r_total).quantize(CENT, rounding=ROUND_HALF_UP)
    return exchange


def _exchange_approval_required(company, created_by) -> None:
    """فاتورة البديل تمر ببوابة اعتماد فاتورة البيع — لا يُتجاوزها بصمت.

    الشركة التي تطلب اعتمادًا قبل الترحيل: من يُرحّل الاستبدال يجب أن
    يملك صلاحية اعتماد المبيعات، وإلا توقّف المستند برسالة صريحة بدل أن
    تُعتمد فاتورة البديل نيابةً عنه.
    """
    if not company.sales_invoice_approval_required:
        return
    from permissions.services import user_has_permission

    if created_by is None or not user_has_permission(created_by, company, "retail", "approve"):
        raise ValueError(
            "فاتورة البديل تحتاج اعتماد المدير قبل الترحيل في هذه الشركة — "
            "رحّل الاستبدال من حساب يملك صلاحية اعتماد المبيعات (retail:approve)."
        )


@transaction.atomic
def post_product_exchange(exchange: ProductExchange, *, created_by=None, branch=None) -> ProductExchange:
    """ترحيل استبدال منتج: مرتجع بيع على الفاتورة الأصلية + فاتورة البديل + فرق.

    لا يُكرَّر أي منطق مخزون أو ذمم هنا: المرتجع يُرحَّل بـ
    ``post_sales_return`` (كميته تعود بطبقة تكلفتها الأصلية، والإيراد
    والضريبة يُعكسان، والذمة تنقص)، وفاتورة البديل تُرحَّل بـ
    ``post_sales_invoice`` (تخرج بطبقتها وتزيد الإيراد والذمة). الفرق
    بين إجمالي المستندين وحده يُقيَّد على حساب مربوط من إعدادات الشركة،
    أو على خزينة يحدّدها المستخدم فيتحرك النقد فعليًا.
    """
    assert_document_branch(exchange, branch, label="الاستبدال")
    locked = ProductExchange.objects.select_for_update().get(pk=exchange.pk)
    exchange.__dict__.update(locked.__dict__)
    exchange._state.fields_cache.clear()
    if exchange.status != ProductExchange.Status.DRAFT:
        raise ValueError("لا يمكن ترحيل استبدال ليس مسودة.")
    lines = list(exchange.lines.select_related("product", "invoice_line__invoice"))
    returned = [line for line in lines if line.side == ProductExchangeLine.Side.RETURNED]
    replacement = [line for line in lines if line.side == ProductExchangeLine.Side.REPLACEMENT]
    if not returned:
        raise ValueError("مستند الاستبدال بلا صنف مُرتجع — الاستبدال يبدأ بردّ صنف من الفاتورة الأصلية.")
    if not replacement:
        raise ValueError("مستند الاستبدال بلا صنف بديل — أضف الصنف الذي يستلمه العميل.")
    invoice = exchange.sales_invoice
    if invoice is None or invoice.company_id != exchange.company_id:
        raise ValueError("الفاتورة الأصلية غير موجودة في هذه الشركة.")
    if invoice.status != SalesInvoice.Status.POSTED:
        raise ValueError("الفاتورة الأصلية غير مرحّلة — لا يُستبدل على فاتورة لم تدخل الدفاتر ولا خرجت من المخزون.")
    if invoice.branch_id != exchange.branch_id:
        raise ValueError("فرع الاستبدال لا يطابق فرع الفاتورة الأصلية — يُستبدل على فرع البيع نفسه.")
    if invoice.customer_id != exchange.customer_id:
        raise ValueError("عميل الاستبدال لا يطابق عميل الفاتورة الأصلية — يُستبدل على عميل البيع نفسه.")
    company = exchange.company
    if invoice.currency_id is not None and invoice.currency_id != company.currency_id:
        raise ValueError("استبدال فاتورة بعملة أجنبية لسه مش مدعوم — سجّله مرتجعًا وفاتورة بعملة الفاتورة نفسها.")
    for line in lines:
        if line.quantity is None or Decimal(str(line.quantity)) <= 0:
            raise ValueError(f"كمية بند «{line.product.name}» يجب أن تكون أكبر من صفر.")
        if line.product.tracking_mode == Product.TrackingMode.SERIAL:
            raise ValueError(
                f"«{line.product.name}» متتبع بالسيريال — استبداله لسه مش مدعوم؛ سجّله مرتجعًا وفاتورة لتُحدَّد السيريالات."
            )
    # طرف المرتجع: بند الفاتورة الأصلية هو مصدر التكلفة الأصلية والضريبة
    # وسقف الكمية. البند غير المربوط يُربط بمنتجه إن كان للمنتج بند واحد.
    invoice_lines_by_product = {}
    for invoice_line in invoice.lines.all():
        invoice_lines_by_product.setdefault(invoice_line.product_id, []).append(invoice_line)
    for line in returned:
        if line.invoice_line_id:
            if line.invoice_line.invoice_id != invoice.pk:
                raise ValueError("بند الفاتورة الأصلية لا ينتمي لفاتورة هذا الاستبدال.")
            if line.invoice_line.product_id != line.product_id:
                raise ValueError("بند الفاتورة الأصلية لا يخص منتج البند — لا يُستبدل منتج بآخر مكانه.")
            continue
        candidates = invoice_lines_by_product.get(line.product_id, [])
        if not candidates:
            raise ValueError(f"المنتج «{line.product.name}» ليس في الفاتورة الأصلية — لا يمكن ردّه عليها.")
        if len(candidates) > 1:
            raise ValueError(f"المنتج «{line.product.name}» على أكثر من بند في الفاتورة — حدّد بند الفاتورة المرتجع.")
        line.invoice_line = candidates[0]
        line.save(update_fields=["invoice_line"])
    _exchange_approval_required(company, created_by)
    assert_not_before_last_numbered(
        company,
        ProductExchange,
        "exchange_date",
        exchange.exchange_date,
        label="استبدال المنتجات",
        exclude_pk=exchange.pk,
    )
    assign_number(exchange, "product_exchange_counter", "EX")
    compute_exchange_totals(exchange)

    # 1) المرتجع — مستند بيع حقيقي على الفاتورة الأصلية.
    sales_return = SalesReturn.objects.create(
        company=company,
        branch=exchange.branch,
        customer=exchange.customer,
        sales_invoice=invoice,
        price_list=invoice.price_list,
        return_date=exchange.exchange_date,
        notes=f"استبدال منتج {exchange.number}",
        created_by=created_by,
    )
    for line in returned:
        SalesReturnLine.objects.create(
            sales_return=sales_return,
            product=line.product,
            invoice_line=line.invoice_line,
            unit=line.unit,
            quantity=line.quantity,
            unit_price=line.unit_price,
            tax_rate=line.tax_rate,
            unit_cost=line.invoice_line.unit_cost if line.invoice_line_id else Decimal("0"),
        )
    post_sales_return(sales_return, created_by=created_by, branch=branch)

    # 2) فاتورة البديل — مستند بيع حقيقي، آجل حتى يُسوَّى الفرق وحده.
    replacement_invoice = SalesInvoice.objects.create(
        company=company,
        branch=exchange.branch,
        customer=exchange.customer,
        invoice_date=exchange.exchange_date,
        payment_method=SalesInvoice.PaymentMethod.CREDIT,
        notes=f"بديل استبدال منتج {exchange.number}",
        created_by=created_by,
    )
    for line in replacement:
        SalesInvoiceLine.objects.create(
            invoice=replacement_invoice,
            product=line.product,
            unit=line.unit,
            quantity=line.quantity,
            unit_price=line.unit_price,
            tax_rate=line.tax_rate,
        )
    if company.sales_invoice_approval_required:
        replacement_invoice.status = SalesInvoice.Status.APPROVED
        replacement_invoice.approved_by = created_by
        replacement_invoice.approved_at = timezone.now()
        replacement_invoice.save(update_fields=["status", "approved_by", "approved_at"])
    post_sales_invoice(replacement_invoice, created_by=created_by)

    # 3) الإجماليات من المستندين الفعليين، والفرق وحده يُقيَّد.
    exchange.sales_return = sales_return
    exchange.replacement_invoice = replacement_invoice
    exchange.returned_subtotal = (sales_return.subtotal - sales_return.discount_total).quantize(
        CENT, rounding=ROUND_HALF_UP
    )
    exchange.returned_tax_total = sales_return.tax_total
    exchange.returned_total = sales_return.total
    exchange.replacement_subtotal = (replacement_invoice.subtotal - replacement_invoice.discount_total).quantize(
        CENT, rounding=ROUND_HALF_UP
    )
    exchange.replacement_tax_total = replacement_invoice.tax_total
    exchange.replacement_total = replacement_invoice.total
    difference = (replacement_invoice.total - sales_return.total).quantize(CENT, rounding=ROUND_HALF_UP)
    exchange.difference = difference
    # الفرق وحده هو ما يُحصَّل: ذمة العميل بعده = الفاتورة الأصلية + الفرق،
    # وكلاهما مسجَّل بمستند (مرتجع/فاتورة)، فكشف العميل و1100 يطابقان.
    # تحصيل الفرق نقدًا مع المستند = سند قبض حقيقي على الخزينة المختارة
    # مخصَّص على فاتورة البديل — لا قيد يدوي على 1100 يفصل الكشف عن الدفتر.
    receipt = None
    if difference < 0 and exchange.treasury_account_id is not None:
        raise ValueError(
            "الفرق لصالح العميل (البديل أرخص) — لا يُرد نقدًا داخل مستند الاستبدال؛ "
            "الفرق يُسجَّل على حساب العميل ويُرد بمستند استرداد من الخزينة. "
            "شيل حساب الخزينة من المستند."
        )
    if difference > 0 and exchange.treasury_account_id is not None:
        from treasury.models import TreasuryAccount

        treasury = TreasuryAccount.objects.select_for_update().get(pk=exchange.treasury_account_id)
        _assert_treasury_for_document(treasury, exchange.branch, label="الاستبدال")
        receipt = create_customer_receipt(
            company=company,
            branch=exchange.branch,
            customer=exchange.customer,
            treasury_account=treasury,
            amount=difference,
            receipt_date=exchange.exchange_date,
            created_by=created_by,
            allocations=[{"invoice": replacement_invoice.pk, "amount": difference}],
            manual_allocations=True,
            notes=f"تحصيل فرق استبدال منتج {exchange.number}",
        )
    exchange.receipt = receipt
    exchange.status = ProductExchange.Status.POSTED
    exchange.save(
        update_fields=[
            "number",
            "status",
            "sales_return",
            "replacement_invoice",
            "receipt",
            "returned_subtotal",
            "returned_tax_total",
            "returned_total",
            "replacement_subtotal",
            "replacement_tax_total",
            "replacement_total",
            "difference",
        ]
    )
    log_action(
        user=created_by,
        company=company,
        action="post",
        resource_type="product_exchange",
        object_id=exchange.pk,
        label=display_number(exchange),
        details={
            "returned_total": str(exchange.returned_total),
            "replacement_total": str(exchange.replacement_total),
            "difference": str(difference),
            "sales_return": sales_return.number,
            "replacement_invoice": replacement_invoice.number,
        },
    )
    return exchange


@transaction.atomic
def reverse_product_exchange(
    exchange: ProductExchange, *, created_by=None, branch=None, reason="", entry_date=None
) -> ProductExchange:
    """عكس استبدال: عكس سند القبض + فاتورة البديل + المرتجع.

    العكس يعكس كل أثر المستند: البضاعة البديلة تعود للمخزون بطبقتها،
    والبضاعة المرتجعة تخرج ثانية بطبقتها الأصلية، والذمة والإيراد
    والضريبة تعود كما كانت، وسند تحصيل الفرق (إن وُجد) يُعكس فيرجع
    النقد للخزينة.
    """
    assert_document_branch(exchange, branch, label="الاستبدال")
    locked = ProductExchange.objects.select_for_update().get(pk=exchange.pk)
    exchange.__dict__.update(locked.__dict__)
    exchange._state.fields_cache.clear()
    if exchange.status != ProductExchange.Status.POSTED:
        raise ValueError("لا يمكن عكس استبدال غير مرحّل.")
    note = reason or f"عكس استبدال منتج {exchange.display_number}"
    # سند القبض أولًا: عكس الفاتورة ممنوع ما دام عليها إيصال. ثم فاتورة
    # البديل (تعود بضاعتها للمخزون)، ثم المرتجع (تخرج البضاعة المرتجعة
    # ثانية)، فيعود كل شيء لموضعه قبل المستند.
    if exchange.receipt_id and exchange.receipt.status == CustomerReceipt.Status.POSTED:
        reverse_customer_receipt(exchange.receipt, created_by=created_by, entry_date=entry_date)
    if exchange.replacement_invoice_id and exchange.replacement_invoice.status == SalesInvoice.Status.POSTED:
        reverse_sales_invoice(
            exchange.replacement_invoice,
            created_by=created_by,
            reason=note,
            entry_date=entry_date,
        )
    if exchange.sales_return_id and exchange.sales_return.status == SalesReturn.Status.POSTED:
        reverse_sales_return(
            exchange.sales_return,
            created_by=created_by,
            branch=branch,
            reason=note,
            entry_date=entry_date,
        )
    exchange.status = ProductExchange.Status.REVERSED
    exchange.save(update_fields=["status"])
    log_action(
        user=created_by,
        company=exchange.company,
        action="reverse",
        resource_type="product_exchange",
        object_id=exchange.pk,
        label=display_number(exchange),
        details={"reason": note, "difference": str(exchange.difference)},
    )
    return exchange
