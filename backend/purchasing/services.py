"""خدمات المشتريات — ترحيل فواتير الشراء والمرتجعات ومدفوعات الموردين."""

import datetime
import hashlib
import json
from decimal import Decimal, InvalidOperation, ROUND_DOWN, ROUND_HALF_UP

from django.db import transaction
from django.db.models import Q

from accounting.services import (
    unrealized_fx_gain_account,
    unrealized_fx_loss_account,
    EFFECTIVE_STATUSES,
    effective_linked_journal_q,
    entry_active_as_of,
    get_account,
    get_or_create_account,
    input_vat_account,
    inventory_account,
    journal_reversal_flips,
    linked_account,
    post_journal,
    price_variance_account,
    resolve_tree_account,
    reverse_journal,
    supplier_control_account,
    treasury_journal_is_effective,
    withholding_tax_account,
)
from audit.services import log_action, log_model_change
from core.dates_ar import fmt_date_ar
from core.numbering import assign_number, assert_not_before_last_numbered, claim_manual_number, display_number
from core.posting_dates import assert_not_future
from core.services import assert_not_self_approval, next_number
from partners.models import Supplier
from retail.models import StockMovement
from retail.tracking import serial_units

from retail.costing import (
    _resolve_warehouse,
    adjust_stock_value,
    bind_received_layers_to_serials,
    consume_stock,
    receive_stock,
    remove_receipt_layers,
    resolve_cost_method,
    reverse_stock_value_adjustment,
    restore_receipt_layers,
    standard_unit_cost,
)
from treasury.services import post_treasury_transaction

from .audit_trail import PURCHASE_ORDER_AUDIT_FIELDS, SUPPLIER_QUOTE_AUDIT_FIELDS, quote_label
from retail.accounts import ProductAccountResolver, distribute_total
from .models import (
    BranchPurchasePolicy,
    GoodsReceiptLine,
    GoodsReceiptNote,
    PaymentAllocation,
    PurchaseInvoice,
    PurchaseInvoiceLine,
    PurchaseOrder,
    PurchaseOrderLine,
    PurchaseReturn,
    PurchaseReturnLine,
    SupplierAdvance,
    SupplierAdvanceConsumption,
    SupplierExchange,
    SupplierExchangeLine,
    SupplierPayment,
    SupplierQuote,
    SupplierRFQ,
)
from core.clock import today as clock_today
from django.utils import timezone

CENT = Decimal("0.01")


def _normalize_reversal_entry_date(entry_date, original_date, document_label):
    """طبّع تاريخ العكس الصريح وارفض ما يسبق تاريخ المستند الأصلي."""
    if isinstance(entry_date, str):
        entry_date = datetime.date.fromisoformat(entry_date.strip()) if entry_date.strip() else None
    elif isinstance(entry_date, datetime.datetime):
        entry_date = entry_date.date()
    if entry_date is not None and entry_date < original_date:
        raise ValueError(
            f"تاريخ العكس ({fmt_date_ar(entry_date)}) يسبق تاريخ {document_label} الأصلي "
            f"({fmt_date_ar(original_date)}) — لا يمكن ترحيل عكس مستند بتاريخ قبل وقوعه. "
            "اختر تاريخًا مساويًا أو لاحقًا."
        )
    return entry_date


def _inventory_entries_lines(company, entries, amount, *, side):
    """سطور قيد بمبلغ موزّع على بنود المخزون بحساب مخزون كل صنف.

    amount: مبلغ إجمالي (ضريبة غير قابلة للاسترداد تُرسمل مثلًا) يوزّع
    بنسبة قيمة كل بند، فمجموع السطور = المبلغ بالضبط بلا قرش فرق.
    """
    amount = Decimal(amount or "0")
    if amount == 0:
        return []
    if not entries:
        # بلا بنود مخزون (كل البنود بخدمة أو بتكلفة صفرية): المبلغ على
        # حساب المخزون الافتراضي كما كان، فلا يختل توازن القيد.
        return [
            {
                "account": inventory_account(company),
                "debit": amount if side == "debit" else Decimal("0"),
                "credit": amount if side == "credit" else Decimal("0"),
            }
        ]
    shares = distribute_total([value for _product, value in entries], amount)
    priced = [(product, share) for (product, _value), share in zip(entries, shares)]
    return ProductAccountResolver(company).lines(priced, field="inventory_account", side=side)


def _lock_goods_receipt(grn_id):
    """قفل موحّد: إذن الاستلام ثم بنوده بترتيب pk.

    كل مسار يقرأ/يغيّر invoiced_quantity أو حالة الإذن (ترحيل
    فاتورة مرتبطة، عكس فاتورة، عكس إذن، ترحيل إذن) يمر من هنا
    أولًا، فلا يقرأ طلبان الكمية المفوترة نفسها في اللحظة نفسها
    ولا يتعارض عكس الإذن مع فوترته. القفل على الصفوف وحدها
    (ids أولًا) ثم جلب العلاقات، حتى لا تُقفل جداول المنتجات.
    """
    grn = GoodsReceiptNote.objects.select_for_update().get(pk=grn_id)
    line_ids = list(
        GoodsReceiptLine.objects.select_for_update()
        .filter(goods_receipt_id=grn.pk)
        .order_by("pk")
        .values_list("pk", flat=True)
    )
    lines = list(
        GoodsReceiptLine.objects.filter(pk__in=line_ids).select_related("product", "purchase_order_line").order_by("pk")
    )
    return grn, {line.pk: line for line in lines}


def _lock_purchase_order(order_id):
    """قفل أمر الشراء ثم بنوده بترتيب pk (بعد قفل الإذن دائمًا)."""
    order = PurchaseOrder.objects.select_for_update().get(pk=order_id)
    line_ids = list(
        PurchaseOrderLine.objects.select_for_update()
        .filter(order_id=order.pk)
        .order_by("pk")
        .values_list("pk", flat=True)
    )
    lines = list(PurchaseOrderLine.objects.filter(pk__in=line_ids).select_related("product").order_by("pk"))
    return order, {line.pk: line for line in lines}


def _lock_purchase_invoice(invoice_id):
    """قفل صف الفاتورة وإعادة قراءته: ترحيلان/عكسان متزامنان
    للفاتورة نفسها يتسلسلان، والثاني يرى الحالة الجديدة فيُرفض."""
    return PurchaseInvoice.objects.select_for_update().get(pk=invoice_id)


def _adopt_locked(obj, locked):
    """نقل حالة الصف المقفل إلى كائن المستدعي نفسه.

    إعادة القراءة بعد القفل تنشئ كائنًا جديدًا؛ المستدعون يعتمدون
    على تحديث كائنهم (status/journal_entry) بعد الترحيل/العكس.
    """
    obj.__dict__.update(locked.__dict__)
    return obj


def _line_net(line) -> Decimal:
    """صافي بند شراء بعملة الفاتورة بعد خصم البند نفسه."""
    discount = getattr(line, "discount_amount", None) or Decimal("0")
    return (line.quantity * line.unit_cost - discount).quantize(CENT, rounding=ROUND_HALF_UP)


def compute_totals(lines, discount=Decimal("0")) -> dict:
    """إجماليات مستند شراء من بنوده (صافي + ضريبة لكل بند).

    discount: خصم المورّد على الفاتورة (بعملة الفاتورة). يُوزَّع على
    البنود نسبيًا بصافي كل بند، **ثم** تُحسب ضريبته على الصافي بعد
    الخصم — فأساس الضريبة صحيح، ومجموع البنود يظل مساويًا للمستند.
    خصم البند (``line.discount_amount``) يُطرح من قيمة البند أولًا.
    """
    lines = list(lines)
    nets = [_line_net(line) for line in lines]
    for line, net in zip(lines, nets):
        if net < 0:
            raise ValueError(f"خصم البند {line.product.name} أكبر من قيمة البند — راجع الخصم.")
    subtotal = sum(nets, Decimal("0")).quantize(CENT, rounding=ROUND_HALF_UP)
    discount = Decimal(str(discount or "0")).quantize(CENT, rounding=ROUND_HALF_UP)
    if discount < 0:
        raise ValueError("خصم المورّد لا يكون سالبًا.")
    if discount > subtotal:
        raise ValueError(f"خصم المورّد ({discount}) أكبر من إجمالي البنود ({subtotal}).")
    if discount:
        shares = distribute_total(nets, discount)
    else:
        shares = [Decimal("0") for _ in nets]
    tax_total = Decimal("0")
    for line, net, share in zip(lines, nets, shares):
        taxable = net - share
        tax_total += (taxable * line.tax_rate / Decimal("100")).quantize(CENT, rounding=ROUND_HALF_UP)
    tax_total = tax_total.quantize(CENT, rounding=ROUND_HALF_UP)
    return {
        "subtotal": subtotal,
        "discount_total": discount,
        "tax_total": tax_total,
        "total": (subtotal - discount + tax_total).quantize(CENT, rounding=ROUND_HALF_UP),
    }


def invoice_discount_fc(invoice) -> Decimal:
    """خصم المورّد بعملة الفاتورة (بنود الفاتورة بعملة الفاتورة).

    نفس قاعدة ``apply_invoice_currency_totals``: فاتورة بالعملة الأساسية
    خصمها الأساسي، وفاتورة أجنبية خصمها الأجنبي. تُستدعى من الترحيل
    والتقارير معًا حتى لا يقرأ أحدهما الخصم من حقل غير الذي كُتب به.
    """
    currency = invoice.currency or invoice.company.currency
    if currency.pk == invoice.company.currency_id:
        return Decimal(str(invoice.discount_amount_fc or invoice.discount_amount or "0"))
    return Decimal(str(invoice.discount_amount_fc or "0"))


def line_discount_shares(lines, discount) -> list:
    """نصيب كل بند من خصم المورّد — بنفس توزيع ``compute_totals``.

    أساس الضريبة في ``compute_totals`` هو الصافي **بعد** الخصم، فكل من
    يقسّم الضريبة أو يحسب غير القابلة للاسترداد يلزمه نصيب البند من
    الخصم؛ وإلا حسب ضريبة على أساس أكبر من أساس الفاتورة نفسها
    (فاتورة ١٠٠٠ بخصم ١٠٠: ضريبة ٥٪ = ٤٥ لا ٥٠).
    """
    lines = list(lines)
    nets = [_line_net(line) for line in lines]
    discount = Decimal(str(discount or "0")).quantize(CENT, rounding=ROUND_HALF_UP)
    if not lines or discount == 0:
        return [Decimal("0") for _ in nets]
    subtotal = sum(nets, Decimal("0")).quantize(CENT, rounding=ROUND_HALF_UP)
    if discount < 0:
        raise ValueError("خصم المورّد لا يكون سالبًا.")
    if discount > subtotal:
        raise ValueError(f"خصم المورّد ({discount}) أكبر من إجمالي البنود ({subtotal}).")
    return distribute_total(nets, discount)


def purchase_return_discount_fc(invoice, lines) -> Decimal:
    """خصم المورّد المطبَّق على بنود المرتجع بعملة الفاتورة — مسار واحد.

    نصيب كل بند من الخصم المحفوظ على بند فاتورته (``_return_discount_share``،
    تراكميًا بلا بقية تقريب) — نفس الرقم الذي يُنقص من المخزون والذمة في
    القيد، فلا يبقى للمرتجع الكامل أثر على الذمة. المستند الذي أُرحّل قبل
    هجرة purchasing/0032 بلا نصيب محفوظ يرجع إلى نسبة خصمه على **صافي**
    بنود المرتجع بعد خصم البند (لا على إجماليها) — وإلا زاد الخصم فخرج
    المرتجع بأقل من قيمة الفاتورة.
    """
    if invoice is None:
        return Decimal("0")
    lines = list(lines)
    stored = sum(
        (_return_discount_share(getattr(line, "invoice_line", None), line.quantity) for line in lines), Decimal("0")
    )
    if stored:
        return stored.quantize(CENT, rounding=ROUND_HALF_UP)
    discount = invoice_discount_fc(invoice)
    if not invoice.subtotal or not discount:
        return Decimal("0")
    net = sum((_line_net(line) for line in lines), Decimal("0")).quantize(CENT, rounding=ROUND_HALF_UP)
    ratio = (invoice.subtotal - discount) / invoice.subtotal
    return (net * (Decimal("1") - ratio)).quantize(CENT, rounding=ROUND_HALF_UP)


def split_tax_totals(lines, discount=Decimal("0")) -> dict:
    """تقسيم ضريبة بنود الشراء إلى قابلة للاسترداد وغير قابلة للاسترداد.

    البنود بعملة الفاتورة؛ الناتج بنفس العملة. بند بلا كود ضريبي أو
    بكود قابل للاسترداد → قابلة للاسترداد (السلوك القديم). بند بكود
    غير قابل للاسترداد (مثال: ضريبة جدول 5%) → ضريبته تكلفة لا
    تدخل ضريبة المدخلات القابلة للخصم (2100)، بل تُرسمل على
    المخزون (1200) عند ترحيل الفاتورة وتُعكَس منه عند المرتجع.
    لبنود المرتجع يُؤخذ الكود من بند الفاتورة الأصلية.

    discount: خصم المورّد على المستند (بعملة الفاتورة). يُوزَّع على
    البنود نسبيًا، وتُحسب ضريبة كل بند على صافيه بعد نصيبه من الخصم —
    نفس أساس ``compute_totals`` بالضبط، فلا يزيد غير القابل ولا يصير
    القابل سالبًا في فاتورة مخصومة.
    """
    lines = list(lines)
    shares = line_discount_shares(lines, discount)
    recoverable = Decimal("0")
    non_recoverable = Decimal("0")
    for line, share in zip(lines, shares):
        net = _line_net(line) - share
        tax = (net * line.tax_rate / Decimal("100")).quantize(CENT, rounding=ROUND_HALF_UP)
        code = getattr(line, "tax_code", None)
        if code is None:
            code = getattr(getattr(line, "invoice_line", None), "tax_code", None)
        if code is not None and not code.is_recoverable:
            non_recoverable += tax
        else:
            recoverable += tax
    return {
        "recoverable": recoverable.quantize(CENT, rounding=ROUND_HALF_UP),
        "non_recoverable": non_recoverable.quantize(CENT, rounding=ROUND_HALF_UP),
    }


def line_non_recoverable_tax(line, discount_share=Decimal("0")) -> Decimal:
    """ضريبة البند غير القابلة للاسترداد (بعملة الفاتورة) أو صفر.

    discount_share: نصيب البند من خصم المورّد (من ``line_discount_shares``)
    — الأساس بعد الخصم كما في الفاتورة، لا قبلها.
    """
    code = getattr(line, "tax_code", None)
    if code is None:
        code = getattr(getattr(line, "invoice_line", None), "tax_code", None)
    if code is None or code.is_recoverable:
        return Decimal("0")
    net = _line_net(line)
    net -= Decimal(str(discount_share or "0")).quantize(CENT, rounding=ROUND_HALF_UP)
    return (net * line.tax_rate / Decimal("100")).quantize(CENT, rounding=ROUND_HALF_UP)


@transaction.atomic
def refresh_order_receipt_status(order: PurchaseOrder, user=None) -> None:
    """حالة الأمر من كميات بنوده المقفلة — نفس قفل مسارات الاستلام.

    القفل الموحّد (_lock_purchase_order: الرأس ثم البنود بترتيب pk)
    هو ما تستخدمه إذون الاستلام والفواتير المباشرة وعكسها، فلا
    تُقرأ كمية مستلمة بلا قفل ولا تُكتب حالة من قراءة قديمة.
    الحكم لكل بند على حدة لا بمجموع الكميات: بند تجاوز كميته لا
    يعوّض بندًا لم يُستلم. صفر مستلم يعيد الأمر معتمدًا، والمسودة
    والملغى لا تُبعث حالتهما من هنا.
    """
    locked, locked_lines = _lock_purchase_order(order.pk)
    _adopt_locked(order, locked)
    lines = list(locked_lines.values())
    if not lines or order.status in (PurchaseOrder.Status.DRAFT, PurchaseOrder.Status.CANCELLED):
        return
    # المقارنة بالوحدة الأساسية: بند بـ١٠ كراتين استُلم منه ١٢٠ قطعة مكتمل.
    if all(line.base_received_quantity() >= line.base_quantity() for line in lines):
        status = PurchaseOrder.Status.RECEIVED
    elif any(line.received_quantity > 0 for line in lines):
        status = PurchaseOrder.Status.PARTIAL
    else:
        status = PurchaseOrder.Status.APPROVED
    if order.status != status:
        previous_status = order.status
        order.status = status
        order.save(update_fields=["status"])
        # حالة الأمر تتغيّر من استلام/فاتورة/عكس — تُسجَّل بمن حرّكها
        # ومن أي حالة إلى أي حالة، لا تُستنتج من كميات البنود لاحقًا.
        log_action(
            user=user,
            company=order.company,
            action="update",
            resource_type="purchase_order",
            object_id=order.pk,
            branch=getattr(order, "branch", None),
            label=display_number(order),
            details={
                "event": "receipt_status_refresh",
                "status_from": previous_status,
                "status_to": status,
            },
        )


# ---------------------------------------------------------------- أوامر الشراء
@transaction.atomic
def approve_purchase_order(order: PurchaseOrder, user=None) -> PurchaseOrder:
    # قفل الرأس والبنود وإعادة القراءة قبل فحص الحالة: اعتماد
    # وإلغاء/استلام متزامنان يتسلسلان، والثاني يرى الحالة الجديدة.
    locked, locked_lines = _lock_purchase_order(order.pk)
    order = _adopt_locked(order, locked)
    if order.status != PurchaseOrder.Status.DRAFT:
        raise ValueError("لا يمكن اعتماد أمر شراء ليس في حالة مسودة.")
    assert_not_self_approval(order.company_id, order.created_by_id, user)
    from approvals.models import FinancialApprovalRequest
    from approvals.services import assert_approval_gate

    assert_approval_gate(order, FinancialApprovalRequest.DocType.PURCHASE_ORDER)
    if not locked_lines:
        raise ValueError("أمر الشراء بلا بنود.")
    # رقم أمر الشراء يُمنح عند الاعتماد (أول خروج من المسودة).
    # بلا حارس ترتيب تاريخ: أمر الشراء ليس مستندًا مُرقَّمًا عند الترحيل،
    # وحارس التاريخ كان يمنع اعتماد أوامر قديمة بلا سبب.
    assign_number(order, "purchase_order_counter", "PO")
    order.status = PurchaseOrder.Status.APPROVED
    order.save(update_fields=["number", "status"])
    log_action(
        user=user,
        company=order.company,
        action="approve",
        resource_type="purchase_order",
        object_id=order.pk,
        branch=getattr(order, "branch", None),
        label=display_number(order),
        details={"total": str(order.total)},
    )
    return order


@transaction.atomic
def cancel_purchase_order(order: PurchaseOrder, user=None) -> PurchaseOrder:
    # نفس قفل مسارات الاستلام وإعادة قراءة الحالة والكميات
    # المستلمة قبل الحكم: إلغاء متزامن مع إذن استلام لا يكتب
    # CANCELLED فوق أمر استُلمت بنوده، ولا يعتمد على حالة قديمة.
    locked, locked_lines = _lock_purchase_order(order.pk)
    order = _adopt_locked(order, locked)
    if order.status == PurchaseOrder.Status.CANCELLED:
        raise ValueError("أمر الشراء ملغى أصلًا.")
    if order.status in (PurchaseOrder.Status.RECEIVED, PurchaseOrder.Status.PARTIAL) or any(
        line.received_quantity > 0 for line in locked_lines.values()
    ):
        raise ValueError("لا يمكن إلغاء أمر شراء تم استلام بنود منه.")
    previous_status = order.status
    order.status = PurchaseOrder.Status.CANCELLED
    order.save(update_fields=["status"])
    log_action(
        user=user,
        company=order.company,
        action="cancel",
        resource_type="purchase_order",
        object_id=order.pk,
        branch=getattr(order, "branch", None),
        label=display_number(order),
        details={"total": str(order.total), "previous_status": previous_status},
    )
    return order


# -------------------------------------------------------------- فاتورة الشراء
def apply_invoice_currency_totals(invoice: PurchaseInvoice) -> PurchaseInvoice:
    """حساب إجماليات فاتورة الشراء من بنودها.

    البنود بعملة الفاتورة؛ الإجماليات *_fc بالعملة الأصلية،
    والإجماليات (subtotal/tax_total/total) بالعملة الأساسية بعد
    التحويل بسعر صرف الفاتورة — فالدفاتر والتقارير بالأساسي دائمًا.
    وخصم المنبع نسبة على الصافي قبل الضريبة بعملة الفاتورة.
    """
    from currency.services import compute_wht_amounts, split_invoice_totals

    # الخصم يُدخل بعملة الفاتورة: فاتورة بالأساسي خصمها بالأساسي نفسه،
    # وفاتورة أجنبية خصمها بالأجنبي (والأساسي محسوب من سعر الصرف).
    currency = invoice.currency or invoice.company.currency
    if currency.pk == invoice.company.currency_id:
        discount_fc = Decimal(str(invoice.discount_amount_fc or invoice.discount_amount or "0"))
    else:
        discount_fc = Decimal(str(invoice.discount_amount_fc or "0"))
    totals = compute_totals(invoice.lines.all(), discount=discount_fc)
    split = split_invoice_totals(
        invoice.company,
        invoice.currency,
        invoice.exchange_rate,
        totals["subtotal"],
        totals["discount_total"],
        totals["tax_total"],
        totals["total"],
    )
    invoice.discount_amount = split["discount_total"]
    invoice.discount_amount_fc = split["discount_total_fc"]
    invoice.subtotal = split["subtotal"]
    invoice.tax_total = split["tax_total"]
    invoice.total = split["total"]
    invoice.subtotal_fc = split["subtotal_fc"]
    invoice.tax_total_fc = split["tax_total_fc"]
    invoice.total_fc = split["total_fc"]
    wht_fc, wht_base = compute_wht_amounts(split["subtotal_fc"], invoice.wht_rate, invoice.exchange_rate)
    invoice.wht_amount_fc = wht_fc
    invoice.wht_amount = wht_base
    return invoice


def _allocate_base_cents(raw, target):
    """Round line amounts to cents without changing the document total."""
    rounded = [amount.quantize(CENT, rounding=ROUND_DOWN) for amount in raw]
    cents = int((target - sum(rounded, Decimal("0"))) / CENT)
    if not 0 <= cents <= len(raw):
        raise ValueError("تعذّر توزيع فرق تقريب فاتورة الشراء على البنود دون تغيير قيمتها.")
    if cents:
        indices = sorted(range(len(raw)), key=lambda i: (raw[i] - rounded[i], raw[i]), reverse=True)
        for i in indices[:cents]:
            rounded[i] += CENT
    return rounded


def _post_cash_purchase_payment(invoice, user=None):
    """شراء نقدي: دفعة **بالمتبقي** للمورّد في معاملة ترحيل الفاتورة نفسها.

    بدل مستندين يدويين (فاتورة آجلة ثم دفعة بكاملها) — بتاريخ واحد
    وذمة تُقفل فورًا. الدفعة تمرّ بمسار دفعات المورّد نفسه (تخصيص كامل،
    حركة خزينة، قيد 2000/الخزينة) فتبقى تقارير السداد وأعمار الذمم
    صحيحة، وأي فشل في الدفعة يُرجع الفاتورة كلها (معاملة واحدة).

    المبلغ = المتبقي على الفاتورة لا الإجمالي: مورّد عليه سلفة استُهلكت على
    الفاتورة دي مسدَّد منها أصلًا، والنقد يكمّل الباقي فقط. ولو غطّت السلفة
    الفاتورة كلها لا تُنشأ دفعة (مبلغ صفر) وتُرحّل الفاتورة عادي.
    """
    if invoice.treasury_account_id is None:
        raise ValueError("فاتورة الشراء النقدية تحتاج حساب خزينة يُدفع منه.")
    # المبلغ النقدي = **المتبقي** على الفاتورة بعد استهلاك السلف (والمرتجعات
    # والدفعات إن وُجدت)، لا الإجمالي: السلفة فلوس اتدفعت للمورّد قبل كده،
    # فدفعها نقدًا مرة تانية يخلّي التخصيص يتجاوز المتبقي فترفض الدفعة
    # وترجع الفاتورة كلها. `consume_supplier_advances` بيشتغل قبلنا مباشرة،
    # فالمتبقي هنا = الإجمالي − خصم المنبع − السلف المستهلكة على الفاتورة.
    amount = purchase_invoice_remaining_for_allocation(invoice.company, invoice)
    if amount <= 0:
        return None
    payment = SupplierPayment(
        company=invoice.company,
        branch=invoice.branch,
        supplier=invoice.supplier,
        treasury_account=invoice.treasury_account,
        payment_date=invoice.invoice_date,
        amount=amount,
        status=SupplierPayment.Status.DRAFT,
        notes=f"سداد فاتورة شراء نقدية {display_number(invoice)}",
    )
    payment.save()
    PaymentAllocation.objects.create(payment=payment, invoice=invoice, amount=amount)
    return post_supplier_payment(payment, user=user)


@transaction.atomic
def post_purchase_invoice(invoice: PurchaseInvoice, user=None, *, asset_replacement=False) -> PurchaseInvoice:
    """ترحيل فاتورة شراء: استلام البضاعة + قيد Dr مخزون / Dr ضريبة / Cr مورّد.

    فروقات التكلفة المعيارية (STD) تُرحّل على 5100.
    """
    _passed_total = invoice.total
    invoice = _adopt_locked(invoice, _lock_purchase_invoice(invoice.pk))
    if invoice.asset_id and _passed_total is not None and Decimal(str(_passed_total)) > 0:
        # مسار اقتناء الأصل قد يمرر الإجمالي على الكائن قبل الحفظ.
        invoice.total = _passed_total
    if invoice.branch_id is not None and invoice.branch.company_id != invoice.company_id:
        raise ValueError("فرع الفاتورة لا يتبع شركة الفاتورة — اختر فرعًا من فروعها.")
    if invoice.supplier_id is None or invoice.supplier.company_id != invoice.company_id:
        raise ValueError("المورّد من شركة أخرى — اختر مورّدًا من شركة الفاتورة.")
    if invoice.status != PurchaseInvoice.Status.DRAFT:
        raise ValueError("فاتورة الشراء هذه ليست في حالة مسودة.")
    # شراء نقدي: بلا خزينة محددة لا يوجد من يُدفع منه — يُرفض قبل أي
    # ترحيل ويبقى المستند مسودة بصفر أثر (لا مخزون ولا ذمة ولا خزينة).
    if invoice.payment_method == PurchaseInvoice.PaymentMethod.CASH:
        if invoice.treasury_account_id is None:
            raise ValueError("الشراء النقدي يحتاج حساب خزينة يُدفع منه قبل الترحيل.")
        if invoice.treasury_account.company_id != invoice.company_id:
            raise ValueError("حساب خزينة الشراء النقدي لا يتبع شركة الفاتورة.")
        if invoice.branch_id is not None and invoice.treasury_account.branch_id not in (None, invoice.branch_id):
            raise ValueError("حساب خزينة الشراء النقدي يتبع فرعًا آخر — اختر خزينة من فرع الفاتورة.")
    # الرقم يُمنح عند الترحيل، بلا حارس ترتيب تاريخ: فاتورة المورّد تصل
    # متأخرة وبحمل تاريخها الحقيقي، ومنع ترحيلها لأن قيدًا أحدث سبقها
    # يخالف واقع المستند.
    # رقم كتبه المستخدم بيده يُثبَّت هنا: فحص تكراره في الشركة لنفس نوع
    # المستند وتقديم العدّاد عليه حتى لا يصطدم الرقم التلقائي التالي به.
    claim_manual_number(invoice, "purchase_invoice_counter", "PI", label="فاتورة الشراء")
    assign_number(invoice, "purchase_invoice_counter", "PI")
    from approvals.models import FinancialApprovalRequest
    from approvals.services import assert_approval_gate

    assert_approval_gate(invoice, FinancialApprovalRequest.DocType.PURCHASE_INVOICE)
    if invoice.asset_id and invoice.goods_receipt_id:
        raise ValueError("فاتورة اقتناء أصل لا تُربط بإذن استلام بضاعة — افصل أحدهما عن الفاتورة.")
    # مخزن الاستلام (MH-007): فاتورة مباشرة تستلم في مخزنها المحدد؛
    # وفاتورة إذن استلام لا تستلم شيئًا فمخزنها يجب أن يطابق مخزن الإذن
    # إن حُدد، وإلا كان الحقل زينة تُوهم بمخزن غير الذي استُلم فيه.
    if invoice.warehouse_id is not None:
        if invoice.warehouse.company_id != invoice.company_id:
            raise ValueError("مخزن الاستلام لا يتبع شركة الفاتورة.")
        if invoice.branch_id is not None and invoice.warehouse.branch_id != invoice.branch_id:
            raise ValueError("مخزن الاستلام لا يتبع فرع الفاتورة — اختر مخزنًا من نفس الفرع.")
        if not invoice.warehouse.is_active:
            raise ValueError(f"مخزن الاستلام {invoice.warehouse.code} غير نشط.")
        if invoice.goods_receipt_id is not None and invoice.goods_receipt.warehouse_id != invoice.warehouse_id:
            raise ValueError(
                f"مخزن الاستلام ({invoice.warehouse.code}) لا يطابق مخزن إذن الاستلام "
                f"({invoice.goods_receipt.warehouse.code}) — البضاعة استُلمت في مخزن الإذن."
            )
    if invoice.asset_id:
        # فاتورة اقتناء أصل: بلا بنود مخزون — القيد مدين حساب الأصل
        # (1400 أو حساب الأصل نفسه) / دائن الموردين (2000) بإجمالي الفاتورة.
        # فاتورة أصل بعملة أجنبية: الإجمالي المُدخل بعملة الفاتورة،
        # وتكلفة الأصل والذمة بالأساسي بسعر صرف الفاتورة، والذمة
        # تحمل مبلغها الأجنبي أيضًا لإعادة التقييم/السداد.
        from assets.models import Asset
        from assets.services import (
            mark_asset_acquired_by_invoice,
            recalculate_depreciation_after_capitalization,
            sync_asset_cost_from_invoice,
        )

        if invoice.total is None or Decimal(str(invoice.total)) <= 0:
            raise ValueError("فاتورة الأصل تحتاج إجماليًا أكبر من صفر.")
        # ضريبة الفاتورة جزء من المبلغ المدفوع للمورّد لا من تكلفة الأصل:
        # ترحيلها على حساب الأصل يرسملها في الإهلاك ويُضيّع خصمها من 2100.
        tax_total = Decimal(str(invoice.tax_total or "0")).quantize(CENT, rounding=ROUND_HALF_UP)
        if tax_total < 0 or tax_total > Decimal(str(invoice.total)):
            raise ValueError("ضريبة فاتورة الأصل لا تكون سالبة ولا أكبر من إجماليها.")
        # قفل صف الأصل: مجموع فواتير الاقتناء المرحّلة أساس مزامنة
        # تكلفة السجل، فلا يترحّل فاتورتان متزامنتان على مجموع قديم.
        asset = Asset.objects.select_for_update().get(pk=invoice.asset_id)
        invoice.asset = asset
        if asset.company_id != invoice.company_id or asset.branch_id != invoice.branch_id:
            raise ValueError("الأصل لا يتبع شركة الفاتورة وفرعها.")
        if asset.status != "ACTIVE":
            raise ValueError("الأصل مستبعد — لا يمكن ربط فاتورة شراء به.")
        is_replacement = asset_replacement or invoice.asset_replacements.exists()
        if invoice.currency_id is not None:
            from currency.services import convert_to_base

            total_fc = Decimal(str(invoice.total))
            tax_fc = Decimal(str(invoice.tax_total or "0"))
            net_fc = (total_fc - tax_fc).quantize(CENT, rounding=ROUND_HALF_UP)
            invoice.total_fc = total_fc
            invoice.subtotal_fc = net_fc
            invoice.total = convert_to_base(total_fc, invoice.exchange_rate)
            # تحويل واحد على الصافي: تحويل الإجمالي ناقص تحويل الضريبة كان
            # يفرق قرشًا في التقريب فيختلف subtotal عن تكلفة الأصل المسجلة.
            net_cost = convert_to_base(net_fc, invoice.exchange_rate)
            invoice.subtotal = net_cost
            tax_total = (invoice.total - net_cost).quantize(CENT, rounding=ROUND_HALF_UP)
        else:
            net_cost = (Decimal(str(invoice.total)) - tax_total).quantize(CENT, rounding=ROUND_HALF_UP)
            invoice.subtotal = net_cost
        # تكلفة السجل = صافي فواتير الاقتناء المرحّلة بالأساسي (بعد الضريبة)
        # (بما فيها هذه)، فلا ينفصل 1400 عن أساس الإهلاك. فاتورة
        # استبدال مكوّن مستثناة: تكلفتها دخلت السجل مكوّنًا جديدًا.
        sync_asset_cost_from_invoice(asset, net_cost, is_replacement=is_replacement)
        journal_lines = [
            {
                "account": asset.asset_account,
                "debit": net_cost,
                "credit": Decimal("0"),
                "debit_fc": invoice.subtotal_fc,
                "credit_fc": Decimal("0"),
            },
        ]
        if tax_total > 0:
            # ضريبة المدخلات على 2100 — بها تُخصم في الإقرار.
            journal_lines.append(
                {
                    "account": input_vat_account(invoice.company),
                    "debit": tax_total,
                    "credit": Decimal("0"),
                }
            )
        journal_lines.append(
            {
                "account": supplier_control_account(invoice.company),
                "debit": Decimal("0"),
                "credit": invoice.total,
                "debit_fc": Decimal("0"),
                "credit_fc": invoice.total_fc,
            }
        )
        entry = post_journal(
            company=invoice.company,
            entry_date=invoice.invoice_date,
            description=f"فاتورة شراء أصل {asset.code}: {invoice.number}",
            lines=journal_lines,
            source_type="purchase_invoice",
            source_id=str(invoice.pk),
            created_by=user,
            currency=invoice.currency,
            exchange_rate=invoice.exchange_rate,
            branch=invoice.branch,
        )
        # الحقلان يُكتبان صريحًا: `tax_total` بالأساسي و`tax_total_fc` بعملة
        # الفاتورة. بلا حفظهما كان الصف يحمل عملتين في حقول مختلفة
        # (subtotal بالأساسي وtax_total بالأجنبي)، فكل تقرير يقرأ
        # `tax_total` يقرأ 28 دولارًا بدل 1,400 جنيه، وsubtotal + tax_total
        # لا يساوي total.
        invoice.tax_total = tax_total
        if invoice.currency_id is not None:
            invoice.tax_total_fc = tax_fc
        invoice.journal_entry = entry
        invoice.status = PurchaseInvoice.Status.POSTED
        invoice.save(
            update_fields=[
                "number",
                "journal_entry",
                "status",
                "total",
                "subtotal",
                "total_fc",
                "subtotal_fc",
                "tax_total",
                "tax_total_fc",
            ]
        )
        if not is_replacement:
            mark_asset_acquired_by_invoice(asset, entry, user=user)
            recalculate_depreciation_after_capitalization(asset, invoice.invoice_date, user=user)
        consume_supplier_advances(invoice, user=user)
        return invoice
    lines = list(
        invoice.lines.select_related(
            "product", "tax_code", "purchase_order_line__order", "goods_receipt_line__goods_receipt"
        ).all()
    )
    if not lines:
        raise ValueError("فاتورة الشراء بلا بنود.")
    # رأس أمر مرتبط لا يطابق الفاتورة: رسالة المطابقة الأصلية أولًا
    # (قبل فحص بنوده) حتى لا تتغير رسالة الرفض على المسار القائم.
    if invoice.purchase_order_id:
        _po = invoice.purchase_order
        if (
            _po.company_id != invoice.company_id
            or _po.branch_id != invoice.branch_id
            or _po.supplier_id != invoice.supplier_id
        ):
            raise ValueError("أمر الشراء لا يطابق شركة الفاتورة وفرعها ومورّدها.")
    # PP-02: بند أمر/إذن من شركة أخرى لا يمر ولو أُنشئت الفاتورة
    # خارج المسلسل وبلا رأس أمر/إذن يفحصه مسار الربط.
    for line in lines:
        if line.purchase_order_line_id and line.purchase_order_line.order.company_id != invoice.company_id:
            raise ValueError("بند أمر الشراء المرتبط لا يتبع شركة الفاتورة.")
        if line.goods_receipt_line_id and line.goods_receipt_line.goods_receipt.company_id != invoice.company_id:
            raise ValueError("بند إذن الاستلام المرتبط لا يتبع شركة الفاتورة.")
    # إذن استلام مرتبط: البضاعة في المخزون أصلًا — الفاتورة تُقفل
    # حساب 2020 مقابل المورّد ولا تستلم مخزونًا ثانيةً. وبلا إذن:
    # فاتورة مباشرة تستلم عند ترحيلها كما كانت، ولا تتجاوز المتبقي
    # غير المستلم من أمر الشراء (فلا استلام مزدوج لكمية استلمها إذن).
    # فاتورة مرتبطة بأمر شراء استُلم كاملًا بإذن استلام مرحّل ولم
    # تُربط بالإذن صراحةً: اربطها تلقائيًا بالإذن الوحيد الذي يغطي
    # بنودها غير المفوترة — وإلا رُفضت بحالة الأمر RECEIVED وبقي
    # 2020 مفتوحًا وذمة المورد غير مثبتة رغم استلام البضاعة.
    # الربط التلقائي بعد الاستلام الكامل فقط: أمر مستلم جزئيًا
    # فاتورته المباشرة بالمتبقي تستلم مخزونًا، وربطها بإذن جزئي
    # يغطي كميتها يمنع الاستلام فيبقى المخزون ناقصًا بالمتبقي.
    _po_fully_received = (
        invoice.purchase_order_id
        and PurchaseOrder.objects.filter(pk=invoice.purchase_order_id, status=PurchaseOrder.Status.RECEIVED).exists()
    )
    if not invoice.goods_receipt_id and _po_fully_received:
        candidates = GoodsReceiptNote.objects.filter(
            purchase_order_id=invoice.purchase_order_id,
            company=invoice.company,
            branch=invoice.branch,
            supplier=invoice.supplier,
            status=GoodsReceiptNote.Status.POSTED,
        ).order_by("pk")
        for candidate in candidates:
            grls = list(candidate.lines.all())
            available = {grl.pk: grl.base_quantity() - grl.invoiced_quantity for grl in grls}
            matched = {}
            for line in lines:
                match = None
                for grl in grls:
                    if available[grl.pk] < line.base_quantity():
                        continue
                    if line.purchase_order_line_id and grl.purchase_order_line_id != line.purchase_order_line_id:
                        continue
                    if grl.product_id != line.product_id:
                        continue
                    match = grl
                    break
                if match is None:
                    matched = None
                    break
                available[match.pk] -= line.base_quantity()
                matched[line.pk] = match
            if matched is not None:
                invoice.goods_receipt = candidate
                invoice.save(update_fields=["goods_receipt"])
                for line in lines:
                    line.goods_receipt_line = matched[line.pk]
                    if not line.purchase_order_line_id:
                        line.purchase_order_line_id = matched[line.pk].purchase_order_line_id
                    line.save(update_fields=["goods_receipt_line", "purchase_order_line"])
                break
    grn = None
    locked_grls = {}
    if invoice.goods_receipt_id:
        # قفل الإذن وبنوده قبل أي تحقق من الكمية المفوترة: فاتورتان
        # متزامنتان على البند نفسه تتسلسلان، والثانية ترى
        # invoiced_quantity بعد الأولى فلا تتجاوز المستلم.
        grn, locked_grls = _lock_goods_receipt(invoice.goods_receipt_id)
        invoice.goods_receipt = grn
        for line in lines:
            if line.goods_receipt_line_id in locked_grls:
                line.goods_receipt_line = locked_grls[line.goods_receipt_line_id]
    if grn is None and any(line.goods_receipt_line_id for line in lines):
        raise ValueError("بنود الفاتورة مرتبطة ببنود إذن استلام دون ربط الفاتورة نفسها بالإذن.")
    if grn is not None:
        if invoice.currency_id is not None:
            raise ValueError(
                "فاتورة مرتبطة بإذن استلام بعملة أجنبية غير مدعومة بعد — "
                "أدخلها بعملة الشركة الأساسية حتى يُقفل حساب البضاعة المستلمة بدقة."
            )
        if grn.status != GoodsReceiptNote.Status.POSTED:
            raise ValueError("إذن الاستلام المرتبط غير مرحّل — رحّله أولًا أو افصل الفاتورة عنه.")
        if (
            grn.company_id != invoice.company_id
            or grn.branch_id != invoice.branch_id
            or grn.supplier_id != invoice.supplier_id
        ):
            raise ValueError("إذن الاستلام لا يطابق شركة الفاتورة وفرعها ومورّدها.")
        if invoice.purchase_order_id and invoice.purchase_order_id != grn.purchase_order_id:
            raise ValueError("أمر شراء الفاتورة يختلف عن أمر شراء إذن الاستلام المرتبط.")
        # التجميع على بند الإذن نفسه: تكرار البند في الفاتورة لا
        # يسمح بتجاوز المستلم غير المفوتر بمجموع الكميات.
        invoiced_by_grl = {}
        for line in lines:
            if not line.goods_receipt_line_id:
                raise ValueError(
                    f"بند {line.product.name} في فاتورة مرتبطة بإذن استلام يحتاج ربطه ببند إذن الاستلام الذي يفوتره."
                )
            grl = line.goods_receipt_line
            if grl.goods_receipt_id != grn.pk:
                raise ValueError(f"بند إذن الاستلام المرتبط بـ {line.product.name} لا ينتمي إلى إذن هذه الفاتورة.")
            if grl.product_id != line.product_id:
                raise ValueError(f"بند إذن الاستلام لا يخص المنتج {line.product.name}.")
            if not line.purchase_order_line_id:
                # بند إذن الاستلام نفسه مرتبط ببند أمر شراء واحد
                # لا لبس فيه؛ تثبيته على بند الفاتورة يجعل ربط
                # الفاتورة بالأمر كاملًا قبل فحص الكمية والترحيل.
                line.purchase_order_line_id = grl.purchase_order_line_id
                line.save(update_fields=["purchase_order_line"])
            # الكميات تُقارن بالوحدة الأساسية: بند الفاتورة قد يكون بكرتونة
            # والإذن بقطعة، وجمع الكميات الخام كان يخلط الوحدتين.
            total_for_grl = invoiced_by_grl.get(grl.pk, Decimal("0")) + line.base_quantity()
            invoiced_by_grl[grl.pk] = total_for_grl
            uninvoiced = grl.base_quantity() - grl.invoiced_quantity
            if total_for_grl > uninvoiced:
                raise ValueError(
                    f"الكمية المفوترة من {line.product.name} ({total_for_grl}) تتجاوز "
                    f"المستلم غير المفوتر بإذن الاستلام ({uninvoiced} من {grl.base_quantity()}) — "
                    "لا فوترة لما لم يُستلم."
                )
    locked_pols = {}
    if invoice.purchase_order_id:
        # قفل الأمر وبنوده قبل فحص المتبقي: فاتورة مباشرة وإذن
        # استلام متزامنان على البند نفسه لا يستلمان الكمية مرتين.
        po, locked_pols = _lock_purchase_order(invoice.purchase_order_id)
        invoice.purchase_order = po
        if (
            po.company_id != invoice.company_id
            or po.branch_id != invoice.branch_id
            or po.supplier_id != invoice.supplier_id
        ):
            raise ValueError("أمر الشراء لا يطابق شركة الفاتورة وفرعها ومورّدها.")
        for line in lines:
            if line.purchase_order_line_id in locked_pols:
                line.purchase_order_line = locked_pols[line.purchase_order_line_id]
        allowed_statuses = (
            (
                PurchaseOrder.Status.APPROVED,
                PurchaseOrder.Status.PARTIAL,
                # بإذن استلام: الأمر قد يكون مستلمًا بالكامل بالإذن
                # والفاتورة تأتي بعده — هذا هو المسار الطبيعي.
                PurchaseOrder.Status.RECEIVED,
            )
            if grn is not None
            else (
                PurchaseOrder.Status.APPROVED,
                PurchaseOrder.Status.PARTIAL,
                PurchaseOrder.Status.RECEIVED,
            )
        )
        if po.status not in allowed_statuses:
            raise ValueError("أمر الشراء المرتبط غير معتمد أو مكتمل الاستلام.")
        # فاتورة مرتبطة بأمر شراء: كل بند مخزني يجب أن يرتبط ببند
        # صحيح من الأمر نفسه وبالمنتج نفسه. بلا هذا الربط كان البند
        # يتجاوز فحص الكمية المتبقية ولا تُحدَّث كميته المستلمة في
        # الأمر، فيمكن استلام كمية أكبر من المطلوبة وتكرارها.
        quantity_by_pol = {}
        for line in lines:
            if not line.purchase_order_line_id:
                if not line.product.is_service:
                    raise ValueError(
                        f"بند {line.product.name} في فاتورة مرتبطة بأمر شراء يحتاج ربطه ببند من أمر الشراء نفسه."
                    )
                continue
            pol = locked_pols.get(line.purchase_order_line_id)
            if pol is None:
                raise ValueError(f"بند أمر الشراء المرتبط بـ {line.product.name} لا ينتمي إلى أمر شراء هذه الفاتورة.")
            line.purchase_order_line = pol
            if pol.product_id != line.product_id:
                raise ValueError(f"بند أمر الشراء المرتبط لا يخص المنتج {line.product.name}.")
            total_for_pol = quantity_by_pol.get(pol.pk, Decimal("0")) + line.base_quantity()
            quantity_by_pol[pol.pk] = total_for_pol
            if total_for_pol > pol.base_quantity():
                raise ValueError(
                    f"الكمية المفوترة من {line.product.name} ({total_for_pol}) تتجاوز "
                    f"كمية بند أمر الشراء ({pol.base_quantity()})."
                )
            if grn is None:
                remaining = pol.base_quantity() - pol.base_received_quantity()
                if total_for_pol > remaining:
                    raise ValueError(
                        f"الكمية المستلمة من {line.product.name} تتجاوز المتبقي من أمر الشراء ({remaining})."
                    )
        # بوابة استلام الخدمة (حزمة النواقص — البند 10): إن وُجد استلام
        # خدمة على أمر الشراء فيلزم استلام معتمد يغطي كميات الفاتورة؛
        # وأمر بلا أي استلام يُرحَّل عاديًا (بضاعة).
        from procurement.services import require_service_acceptance

        require_service_acceptance(invoice)

    apply_invoice_currency_totals(invoice)
    totals = {
        "subtotal": invoice.subtotal,
        "discount_total": invoice.discount_amount,
        "tax_total": invoice.tax_total,
        "total": invoice.total,
    }

    inventory_value = Decimal("0")
    variance_total = Decimal("0")
    grni_clearing = Decimal("0")
    # بنود أمر شراء لم تُستلم بضاعتها بعد: قيمتها تُعلَّق على 2020 لا 1200.
    parked_on_grni = Decimal("0")
    nonrec_applied_to_stock = Decimal("0")
    # قيمة المخزون لكل بند: بها يُرحَّل المخزون على حساب صنفه
    # (منتج > فئة > 1200) بدل كود ثابت للشركة كلها.
    inventory_entries = []
    service_cost_base = Decimal("0")
    rate = Decimal(str(invoice.exchange_rate or "1"))
    # خصم المورّد على المستند: أساس الضريبة هو الصافي بعده. يُوزّع على
    # البنود مرة واحدة هنا، وكل حساب ضريبة بعده (غير القابلة المرسملة
    # والتقسيم القابل/غير القابل) يأخذ نصيب بنده من هذا التوزيع.
    discount_fc = invoice_discount_fc(invoice)
    discount_shares = line_discount_shares(lines, discount_fc)
    # حصة كل بند من خصم المستند تُحفظ على البند عند الترحيل: المرتجع يأخذ
    # نصيب الكمية المرتجعة منها (بنسبة تراكمية بلا بقية تقريب) بدل إعادة
    # ضرب نسبة الخصم. بلا الحفظ تبقى صفرًا فيرجع المرتجع بسعر البند قبل
    # الخصم فيسحب من المخزون أكثر مما دخل به.
    if discount_fc > 0:
        for line, share in zip(lines, discount_shares):
            line.doc_discount_share = share.quantize(CENT, rounding=ROUND_HALF_UP)
            line.save(update_fields=["doc_discount_share"])
    if grn is None:
        net_raw = [(line.quantity * line.unit_cost).quantize(CENT, rounding=ROUND_HALF_UP) * rate for line in lines]
        nonrec_raw = [line_non_recoverable_tax(line, discount_shares[index]) * rate for index, line in enumerate(lines)]
        net_target = (totals["total"] - totals["tax_total"]).quantize(CENT, rounding=ROUND_HALF_UP)
        if net_target == sum(net_raw, Decimal("0")).quantize(CENT, rounding=ROUND_HALF_UP):
            # بلا خصم: توزيع فرق تقريب القرش كما كان.
            net_costs = _allocate_base_cents(net_raw, net_target)
        else:
            # خصم المورّد: قيمة المخزون بعد الخصم تُوزَّع نسبيًا على البنود،
            # فتنزل قيمة طبقة كل بند بنصيبها (لا يُحمَّل الخصم على بند واحد).
            net_costs = distribute_total(net_raw, net_target)
        nonrec_costs = _allocate_base_cents(
            nonrec_raw,
            (split_tax_totals(lines, discount_fc)["non_recoverable"] * rate).quantize(CENT, rounding=ROUND_HALF_UP),
        )
    for index, line in enumerate(lines):
        if line.product.is_service:
            # الخدمات مصروف (5300)، لا تدخل المخزون.
            if grn is None:
                service_cost_base += net_costs[index] + nonrec_costs[index]
            else:
                service_cost_base += (
                    (
                        line.quantity * line.unit_cost
                        - discount_shares[index]
                        + line_non_recoverable_tax(line, discount_shares[index])
                    )
                    * rate
                ).quantize(CENT, rounding=ROUND_HALF_UP)
            line.price_variance = Decimal("0")
            line.nonrec_tax_applied_to_stock = Decimal("0")
            line.nonrec_tax_applied_quantity = Decimal("0")
            line.save(update_fields=["nonrec_tax_applied_to_stock", "nonrec_tax_applied_quantity", "price_variance"])
            continue
        # كمية المخزون بالوحدة الأساسية (الطبقات والتقييم بها دائمًا)؛
        # والمال يبقى على كمية الإدخال × سعرها أعلاه.
        base_qty = line.base_quantity()
        base_unit_cost = line.base_unit_cost()
        if grn is not None:
            # لا استلام مخزون هنا: القيمة التي دخلت 2020 عند إذن
            # الاستلام (تكلفة الإذن × الكمية المفوترة) هي ما يُقفل.
            # تكلفة الاستلام الأساسية بدقتها الكاملة: قيمة 2020 كما رُحّلت.
            grni_clearing += (base_qty * line.goods_receipt_line.base_unit_cost()).quantize(
                CENT, rounding=ROUND_HALF_UP
            )
            # الضريبة غير القابلة للاسترداد تكلفة: تُضاف لقيمة
            # طبقة/متوسط الاستلام حتى يساوي دفتر المخزون 1200 —
            # في مخزن إذن الاستلام نفسه لا المخزن الافتراضي.
            from currency.services import convert_to_base

            line_nonrec_base = convert_to_base(
                line_non_recoverable_tax(line, discount_shares[index]), invoice.exchange_rate or Decimal("1")
            )
            applied_detail = {"applied": Decimal("0"), "quantity": Decimal("0")}
            if line_nonrec_base > 0:
                applied_detail = adjust_stock_value(
                    company=invoice.company,
                    branch=invoice.branch,
                    product=line.product,
                    amount=line_nonrec_base,
                    source_type="goods_receipt_line",
                    source_id=str(line.goods_receipt_line_id),
                    warehouse=grn.warehouse,
                    detail=True,
                    batch_number=(line.goods_receipt_line.batch_number or "").strip() or None,
                )
                nonrec_applied_to_stock += applied_detail["applied"]
            # حفظ المطبَّق فعليًا وكمية توزيعه: مرتجع لاحق يأخذ
            # نصيبه منهما، لا ضريبة الوحدة الأصلية كاملة.
            line.nonrec_tax_applied_to_stock = applied_detail["applied"]
            line.nonrec_tax_applied_quantity = applied_detail["quantity"]
            # فرق سعر هذا البند عن تكلفة استلامه كما سيُرحَّل على
            # 5100 — يُربط بالبند (وبند الإذن) ليعكس المرتجع نصيبه.
            _rate = Decimal(str(invoice.exchange_rate)) if invoice.exchange_rate else Decimal("1")
            # خصم المورّد يخفّض قيمة الفاتورة عن تكلفة الاستلام، فهو فرق
            # سعر سالب على 5100 مثل أي فرق سعر — إسقاطه كان يترك القيد
            # غير متوازن بمقدار الخصم كله (مدين 1045 ≠ دائن 945).
            line.price_variance = (
                (base_qty * base_unit_cost * _rate).quantize(CENT, rounding=ROUND_HALF_UP)
                - (base_qty * line.goods_receipt_line.base_unit_cost()).quantize(CENT, rounding=ROUND_HALF_UP)
                - (discount_shares[index] * _rate).quantize(CENT, rounding=ROUND_HALF_UP)
            ).quantize(CENT, rounding=ROUND_HALF_UP)
            line.save(update_fields=["nonrec_tax_applied_to_stock", "nonrec_tax_applied_quantity", "price_variance"])
            continue
        # لا نقرّب سعر الوحدة قبل ضربه في الكمية. الطبقة والقيد
        # يأخذان نفس مبلغ البند الموزَّع، بما فيه الضريبة المرسملة.
        line_nonrec_base = nonrec_costs[index]
        allocated_cost = net_costs[index] + line_nonrec_base
        # تكلفة الوحدة الأساسية = سعر وحدة الإدخال ÷ المعامل (بلا تقريب
        # مبكر)، والضريبة المرسملة تُوزَّع على الكمية الأساسية.
        unit_cost_base = base_unit_cost * rate + line_nonrec_base / base_qty
        if (unit_cost_base * base_qty).quantize(CENT, rounding=ROUND_HALF_UP) != allocated_cost:
            unit_cost_base = allocated_cost / base_qty
        # المطبَّق فعليًا على المخزون: كامل الضريبة موزعة على كمية
        # البند (STD: لا رسملة، الفرق على 5100) — للمرتجع لاحقًا.
        if resolve_cost_method(invoice.company, line.product) == "STD":
            line.nonrec_tax_applied_to_stock = Decimal("0")
            line.nonrec_tax_applied_quantity = Decimal("0")
        else:
            line.nonrec_tax_applied_to_stock = line_nonrec_base
            line.nonrec_tax_applied_quantity = base_qty
        # فاتورة مباشرة: المخزون دخل بسعر الفاتورة نفسه فلا فرق سعر.
        line.price_variance = Decimal("0")
        line.save(update_fields=["nonrec_tax_applied_to_stock", "nonrec_tax_applied_quantity", "price_variance"])
        if line.purchase_order_line_id:
            # بند ورقة القرار ٢: بند مربوط ببند أمر شراء لم تُستلم بضاعته بعد.
            # إدخال المخزون هنا اعتراف مبكر بالبضاعة قبل وصولها؛ فالقيمة
            # تُعلَّق على 2020 «بضاعة مفوترة لم تُستلم» حتى إذن الاستلام،
            # ويبقى 1200 مطابقًا للمخزون الفعلي. الفاتورة المباشرة بلا أمر
            # (الفاتورة هي مستند الاستلام) تبقى كما هي.
            parked_on_grni += allocated_cost
            continue
        # تتبع التشغيلة/السيريال عند الاستلام (في نفس المعاملة).
        from retail.tracking import create_serials, get_or_create_batch, receive_batch

        tracking = line.product.tracking_mode
        receipt_batch = None
        if tracking == "BATCH":
            if not (line.batch_number or "").strip():
                raise ValueError(f"المنتج {line.product.name} متتبع بالتشغيلة — أدخل رقم التشغيلة في بند الفاتورة.")
            # التشغيلة تُحلّ قبل حركة المخزون حتى تُوسم طبقة التكلفة بها.
            receipt_batch = get_or_create_batch(
                company=invoice.company,
                branch=invoice.branch,
                product=line.product,
                batch_number=line.batch_number.strip(),
                expiry_date=line.expiry_date,
            )
        result = receive_stock(
            company=invoice.company,
            branch=invoice.branch,
            product=line.product,
            quantity=base_qty,
            unit_cost=unit_cost_base,
            source_type="purchase_invoice_line",
            source_id=str(line.pk),
            created_by=user,
            batch=receipt_batch,
            # مخزن الفاتورة المحدد، وإلا المخزن الافتراضي للفرع (MH-007).
            warehouse=invoice.warehouse,
            movement_date=invoice.invoice_date,
        )
        inventory_value += result["inventory_value"]
        variance_total += result["variance"]
        if result["inventory_value"]:
            inventory_entries.append((line.product, result["inventory_value"]))
        if tracking == "BATCH":
            receive_batch(
                company=invoice.company,
                branch=invoice.branch,
                product=line.product,
                batch_number=line.batch_number.strip(),
                expiry_date=line.expiry_date,
                quantity=base_qty,
                unit_cost=unit_cost_base,
            )
        elif tracking == "SERIAL":
            serials = [str(number).strip() for number in (line.serial_numbers or [])]
            # رقم مكرر في نفس البند يمرّ فحص العدد (سيريالان بكمية ٢) ثم
            # يُنشئ سيريالًا واحدًا ويترك الآخر بلا تتبع — يُرفض صراحةً.
            duplicates = sorted({number for number in serials if serials.count(number) > 1})
            if duplicates:
                raise ValueError(
                    f"أرقام سيريال مكررة في البند: {', '.join(duplicates[:5])} — كل سيريال يُذكر مرة واحدة."
                )
            if len(serials) != serial_units(line.product, base_qty):
                raise ValueError(
                    f"عدد السيريالات للمنتج {line.product.name} "
                    f"({len(serials)}) لا يساوي الكمية المستلمة بالوحدة الأساسية ({base_qty})."
                )
            create_serials(company=invoice.company, branch=invoice.branch, product=line.product, serial_numbers=serials)
            # طبقة كل سيريال موسومة بسيريالها: تكلفة بعينها عند البيع (CAR-1).
            bind_received_layers_to_serials(
                company=invoice.company,
                branch=invoice.branch,
                product=line.product,
                serial_numbers=serials,
                source_type="purchase_invoice_line",
                source_id=str(line.pk),
                warehouse=invoice.warehouse,
            )

    if grn is not None:
        # إقفال 2020 بقيمة الاستلام؛ وفرق سعر الفاتورة عن تكلفة
        # الاستلام فرق سعر شراء على 5100 (مدين إن زاد سعر الفاتورة).
        # الأساس صافي بعد خصم المورّد: الخصم يخفّض قيمة الفاتورة،
        # فإهماله هنا يُبقي القيد غير متوازن بمقدار الخصم.
        entry_lines = [
            {"account": grni_account(invoice.company), "debit": grni_clearing, "credit": Decimal("0")},
        ]
        price_variance = (totals["subtotal"] - Decimal(str(invoice.discount_amount or "0")) - grni_clearing).quantize(
            CENT, rounding=ROUND_HALF_UP
        )
        # مجموع فروق البنود المحفوظة يساوي فرق القيد بالضبط: فرق
        # تقريب التحويل (سنت) يُحمَّل على أكبر بند فرقًا.
        _stored = sum((line.price_variance or Decimal("0") for line in lines), Decimal("0"))
        if lines and _stored != price_variance:
            _biggest = max(lines, key=lambda line: abs(line.price_variance or Decimal("0")))
            _biggest.price_variance = (_biggest.price_variance or Decimal("0")) + (price_variance - _stored)
            _biggest.save(update_fields=["price_variance"])
        if price_variance > 0:
            entry_lines.append(
                {"account": price_variance_account(invoice.company), "debit": price_variance, "credit": Decimal("0")}
            )
        elif price_variance < 0:
            entry_lines.append(
                {"account": price_variance_account(invoice.company), "debit": Decimal("0"), "credit": -price_variance}
            )
    else:
        entry_lines = list(
            ProductAccountResolver(invoice.company).lines(inventory_entries, field="inventory_account", side="debit")
        )
        if parked_on_grni > 0:
            # مدين 2020 مقابل البنود التي لم تُستلم بضاعتها بعد (بند ٢).
            entry_lines.append(
                {"account": grni_account(invoice.company), "debit": parked_on_grni, "credit": Decimal("0")}
            )
    # الضريبة غير القابلة للاسترداد تكلفة لا ضريبة مدخلات: تُرسمل
    # على المخزون (1200)، ولا تدخل 2100 إلا القابلة للاسترداد.
    tax_split_fc = split_tax_totals(lines, discount=discount_fc)
    rate = Decimal(str(invoice.exchange_rate)) if invoice.exchange_rate else Decimal("1")
    nonrec_base = (tax_split_fc["non_recoverable"] * rate).quantize(CENT, rounding=ROUND_HALF_UP)
    rec_base = (totals["tax_total"] - nonrec_base).quantize(CENT, rounding=ROUND_HALF_UP)
    if totals["tax_total"] > 0:
        entry_lines.append(
            {
                "account": input_vat_account(invoice.company),
                "debit": rec_base,
                "credit": Decimal("0"),
                "debit_fc": tax_split_fc["recoverable"],
                "credit_fc": Decimal("0"),
            }
        )
    if nonrec_base > 0 and grn is not None:
        # بإذن استلام: ما طُبّق على الطبقات/المتوسط مدين 1200،
        # وما لم يجد مخزونًا متبقيًا (بيع قبل الفاتورة/STD) مصروف
        # فرق تكلفة 5100 — لا مخزون وهمي.
        applied = min(nonrec_applied_to_stock, nonrec_base).quantize(CENT, rounding=ROUND_HALF_UP)
        if applied > 0:
            # تُرسمل على حساب مخزون كل بند بنسبة ما طُبّق عليه فعلًا.
            # بفاتورة مرتبطة بإذن استلام لا قيمة مخزون على بنودها (الكمية
            # استُلمت بالإذن)، فقائمة `inventory_entries` فارغة و`net_costs`
            # لا وجود لها في هذا الفرع أصلًا (تُحسب للفاتورة المباشرة فقط) —
            # والأوزان الصحيحة هنا هي نصيب كل بند من الضريبة المطبَّقة على
            # مخزونه. السقوط إلى 1200 المحفور كان يضع الضريبة على حساب غير
            # حساب مخزون الصنف إن كان مخصصًا.
            stock_entries = [
                (line.product, line.nonrec_tax_applied_to_stock)
                for line in lines
                if line.product_id
                and not line.product.is_service
                and (line.nonrec_tax_applied_to_stock or Decimal("0")) > 0
            ]
            if not stock_entries:
                # لا بند طُبّق عليه شيء (STD أو بيع قبل الفاتورة): قيمة البند
                # الصافية هي الوزن، فيبقى الحساب تابعًا للصنف لا للكود العام.
                stock_entries = [
                    (
                        line.product,
                        (line.base_quantity() * line.base_unit_cost()).quantize(CENT, rounding=ROUND_HALF_UP),
                    )
                    for line in lines
                    if line.product_id and not line.product.is_service
                ]
            entry_lines.extend(_inventory_entries_lines(invoice.company, stock_entries, applied, side="debit"))
        unapplied = (nonrec_base - applied).quantize(CENT, rounding=ROUND_HALF_UP)
        if unapplied > 0:
            entry_lines.append(
                {"account": price_variance_account(invoice.company), "debit": unapplied, "credit": Decimal("0")}
            )
    if variance_total > 0:
        entry_lines.append(
            {"account": price_variance_account(invoice.company), "debit": variance_total, "credit": Decimal("0")}
        )
    elif variance_total < 0:
        entry_lines.append(
            {"account": price_variance_account(invoice.company), "debit": Decimal("0"), "credit": -variance_total}
        )
    if service_cost_base > 0:
        entry_lines.append(
            {
                "account": get_or_create_account(invoice.company, "5300"),
                "debit": service_cost_base,
                "credit": Decimal("0"),
            }
        )
    # المستحق للمورّد بعد خصم المنبع؛ والمخصوم دائن على 2130.
    entry_lines.append(
        {
            "account": supplier_control_account(invoice.company),
            "debit": Decimal("0"),
            "credit": totals["total"] - invoice.wht_amount,
            "debit_fc": Decimal("0"),
            "credit_fc": invoice.total_fc - invoice.wht_amount_fc,
        }
    )
    if invoice.wht_amount > 0:
        entry_lines.append(
            {
                "account": withholding_tax_account(invoice.company),
                "debit": Decimal("0"),
                "credit": invoice.wht_amount,
                "debit_fc": Decimal("0"),
                "credit_fc": invoice.wht_amount_fc,
            }
        )

    entry = post_journal(
        company=invoice.company,
        entry_date=invoice.invoice_date,
        description=f"فاتورة شراء {invoice.number}",
        lines=entry_lines,
        created_by=user,
        currency=invoice.currency,
        exchange_rate=invoice.exchange_rate,
        source_type="purchase_invoice",
        source_id=str(invoice.pk),
        branch=invoice.branch,
    )
    invoice.journal_entry = entry
    previous_status = invoice.status
    invoice.status = PurchaseInvoice.Status.POSTED
    invoice.save(
        update_fields=[
            "number",
            "subtotal",
            "tax_total",
            "total",
            "subtotal_fc",
            "tax_total_fc",
            "total_fc",
            "wht_amount",
            "wht_amount_fc",
            "journal_entry",
            "status",
        ]
    )
    log_action(
        user=user,
        company=invoice.company,
        action="post",
        resource_type="purchase_invoice",
        object_id=invoice.pk,
        branch=getattr(invoice, "branch", None),
        label=display_number(invoice),
        details={
            "from_status": previous_status,
            "to_status": invoice.status,
            "total": str(invoice.total),
        },
    )
    # فاتورة خدمة بلا أمر شراء: مسموحة عمدًا (شراء خدمة مباشر بلا أمر
    # شراء واقع كثير من الشركات)، لكنها تُوسم في سجل التدقيق ليراها
    # المراجع: البوابة لم تُفحص عليها لأن لا أمر شراء تُربط به (قرار
    # أحمد ١٧/١٢/٢٠٢٦). تُسجَّل كحدث تدقيق مستقل لا كتحذير مخفي.
    if not invoice.purchase_order_id and any(line.product.is_service for line in lines):
        log_action(
            user=user,
            company=invoice.company,
            action="post",
            resource_type="purchase_invoice_without_po",
            object_id=invoice.pk,
            branch=getattr(invoice, "branch", None),
            label=display_number(invoice),
            details={
                "flag": "service_invoice_without_purchase_order",
                "note": "فاتورة خدمة بلا أمر شراء — لم تُفحص بوابة استلام الخدمة",
                "supplier": invoice.supplier.name if invoice.supplier_id else "",
                "total": str(invoice.total),
            },
        )

    if grn is not None:
        for line in lines:
            grl = line.goods_receipt_line
            grl.invoiced_quantity += line.base_quantity()
            grl.save(update_fields=["invoiced_quantity"])
    # بند ورقة القرار ٢: فاتورة على أمر لم تُستلم بضاعته لا تُعلن الأمر
    # «مستلمًا». كانت تزيد المستلم على بند الأمر، فيصير الأمر RECEIVED
    # ويُرفض إذن الاستلام الحقيقي بعدها («أمر مكتمل الاستلام») — والبضاعة
    # كانت تدخل المخزون بالفاتورة. البند يبقى مفتوحًا حتى يصل الإذن.
    consume_supplier_advances(invoice, user=user)
    if invoice.payment_method == PurchaseInvoice.PaymentMethod.CASH:
        _post_cash_purchase_payment(invoice, user=user)
    return invoice


def _invoice_payments_policy(invoice: PurchaseInvoice):
    """سياسة عكس فاتورة شراء عليها دفعة مخصَّصة (موثقة).

    التخصيص المخزَّن يربط الدفعة بهذه الفاتورة. عكسها وهو قائم يترك
    التخصيص معلّقًا على فاتورة ملغاة، ويصير 2000 مدينًا بالمبلغ المدفوع
    بلا مستند يقابله (مستحق المورد صفر)، بينما تقارير أعمار الموردين
    تقرأ التخصيص على فاتورة معكوسة. فيُرفض العكس حتى تُعكس الدفعة أو
    يُلغى تخصيصها — نفس قاعدة عكس فاتورة البيع عليها تحصيل مخصص.
    """
    # التخصيص الساري وحده يمنع العكس: دفعة معكوسة (أو قيدها معكوس) تخصيصها
    # لم يعد قائمًا، فحارسها يمنع عكسًا مشروعًا. يُقرأ الحالة الحيّة لا
    # سجل التخصيص وحده.
    allocations = [
        row
        for row in PaymentAllocation.objects.filter(
            invoice=invoice,
            payment__status=SupplierPayment.Status.POSTED,
            payment__reversal_entry__isnull=True,
        ).select_related("payment", "payment__treasury_transaction__journal_entry")
        if row.payment.treasury_transaction is None
        or row.payment.treasury_transaction.journal_entry is None
        or row.payment.treasury_transaction.journal_entry.status == "POSTED"
    ]
    if allocations:
        numbers = ", ".join(sorted({row.payment.number for row in allocations}))
        raise ValueError(
            f"الفاتورة عليها دفعة مخصَّصة ({numbers}) — اعكس الدفعة أو ألغِ تخصيصها أولًا، "
            "ثم اعكس الفاتورة. عكسها الآن يترك التخصيص على فاتورة ملغاة ويفصل الموردين (2000) عن مستحق المورّد."
        )
    return allocations


@transaction.atomic
def copy_purchase_invoice(invoice: PurchaseInvoice, *, user=None, invoice_date=None) -> PurchaseInvoice:
    """نسخ فاتورة شراء إلى مسودة جديدة برقم جديد وتاريخ اليوم (الجهاز).

    تُنسخ كل البيانات والبنود، ولا تُنسخ آثار التنفيذ: القيد وأمر
    الشراء وإذن الاستلام والأصل والسيريالات المستلمة وفرق السعر —
    النسخة فاتورة مباشرة مسودة لم تستلم شيئًا بعد. الرقم الجديد يُمنح
    فورًا من العدّاد ويُثبَّت عند الترحيل كما هو.
    """
    from partners.services import due_date_for

    source = PurchaseInvoice.objects.select_related("supplier").get(pk=invoice.pk)
    new_date = invoice_date or clock_today()
    clone = PurchaseInvoice(
        company=source.company,
        branch=source.branch,
        supplier=source.supplier,
        warehouse=source.warehouse,
        invoice_date=new_date,
        price_list=source.price_list,
        due_date=due_date_for(source.supplier, new_date),
        status=PurchaseInvoice.Status.DRAFT,
        currency=source.currency,
        exchange_rate=source.exchange_rate,
        wht_rate=source.wht_rate,
        # الخصم وطريقة الدفع تُنسخان: نسخة بلا خصم تُغيّر المستند بلا أن يطلبه
        # أحد، ونسخة نقدية تُنسخ آجلة فتبقى ذمة لم تُقفل.
        discount_amount=source.discount_amount,
        discount_amount_fc=source.discount_amount_fc,
        payment_method=source.payment_method,
        treasury_account=source.treasury_account,
        notes=source.notes,
        created_by=user,
    )
    clone.save()
    assign_number(clone, "purchase_invoice_counter", "PI")
    for line in source.lines.all().order_by("id"):
        PurchaseInvoiceLine.objects.create(
            invoice=clone,
            product=line.product,
            quantity=line.quantity,
            unit=line.unit,
            unit_factor=line.unit_factor,
            unit_cost=line.unit_cost,
            discount_amount=line.discount_amount,
            tax_rate=line.tax_rate,
            tax_code=line.tax_code,
            batch_number=line.batch_number,
            expiry_date=line.expiry_date,
        )
    apply_invoice_currency_totals(clone)
    clone.save()
    log_action(
        user=user,
        company=clone.company,
        action="create",
        resource_type="purchase_invoice",
        object_id=clone.pk,
        branch=clone.branch,
        label=display_number(clone),
        details={"copied_from": source.pk, "copied_from_number": source.number, "total": str(clone.total)},
    )
    return clone


@transaction.atomic
def reverse_purchase_invoice(
    invoice: PurchaseInvoice, user=None, *, entry_date=None, _asset_replacement_reversal=False
) -> PurchaseInvoice:
    """عكس فاتورة شراء: سحب الكميات المستلمة وعكس قيدها.

    فاتورة مرتبطة باستبدال مكوّن أصل قائم لا تُعكس من هذا المسار
    العادي: عكس قيد الشراء وحده يترك المكوّن الجديد نشطًا والقديم
    مستبدَلًا وسجل الاستبدال قائمًا فينفصل سجل الأصول عن الدفتر.
    تُعكس عملية الاستبدال كاملة من مسارها المخصص، وهو وحده الذي
    يمرر ``_asset_replacement_reversal`` عند عكس فاتورتها داخليًا.
    """
    invoice = _adopt_locked(invoice, _lock_purchase_invoice(invoice.pk))
    if invoice.status != PurchaseInvoice.Status.POSTED:
        raise ValueError("لا يمكن عكس فاتورة شراء غير مرحّلة.")
    if not invoice.journal_entry_id:
        raise ValueError("فاتورة الشراء بلا قيد.")
    if not _asset_replacement_reversal and invoice.asset_replacements.filter(status="POSTED").exists():
        raise ValueError(
            "هذه الفاتورة مرتبطة باستبدال مكوّن أصل — لا يمكن عكسها من مسار عكس الفاتورة العادي؛ "
            "اعكس عملية الاستبدال كاملة من مسارها المخصص في الأصول الثابتة."
        )
    # دفعة مخصَّصة على الفاتورة: عكسها وحدها يترك التخصيص على فاتورة
    # ملغاة ويفصل 2000 عن مستحق المورّد — يُرفض كجانب المبيعات.
    _invoice_payments_policy(invoice)
    # مستند تكاليف إضافية مرحّل على الفاتورة يرفع تكلفة طبقاتها/متوسطها
    # ويسجّل دائنًا للمورّد على 2000. عكس الفاتورة وحدها يترك التكلفة
    # الإضافية ودائن 2000 قائمين بلا مخزون يقابلهما (A5) — يُعكس المستند
    # أولًا فيُعاد المخزون لتكلفته الأصلية ثم تُعكس الفاتورة.
    posted_landed = list(invoice.landed_costs.filter(status="POSTED"))
    if posted_landed:
        numbers = "، ".join(display_number(doc) for doc in posted_landed)
        raise ValueError(
            f"على هذه الفاتورة مستند تكاليف إضافية مرحّل ({numbers}) — اعكسه أولًا ثم اعكس الفاتورة، "
            "وإلا بقيت التكلفة الإضافية ودائن الموردين (2000) قائمين بلا مخزون."
        )
    _reverse_invoice_advance_consumptions(invoice, user=user)
    # تاريخ عكس واحد للقيد وسحب المخزون معًا: التاريخ الممرَّر صريحًا، وإلا
    # اليوم ولا يسبق تاريخ القيد الأصلي — نفس قاعدة reverse_journal. عكس
    # القيد بتاريخ وسحب المخزون بتاريخ آخر كان يفصل دفتر المخزون عن 1200
    # في الفترة (المخزون يُسحب اليوم و1200 يُعاد في تاريخ العكس أو العكس).
    reversal_date = entry_date or max(clock_today(), invoice.journal_entry.entry_date)
    if invoice.asset_id:
        # فاتورة أصل: عكس القيد فقط (بلا مخزون). إن كانت هي قيد اقتناء
        # الأصل فلا يجوز عكسها بعد ترحيل أي إهلاك عليه، وتكلفة السجل
        # تعود لمجموع فواتير الاقتناء المتبقية المرحّلة.
        from assets.services import sync_asset_cost_from_invoice_reversal, unmark_asset_acquired_by_invoice

        is_replacement = invoice.asset_replacements.exists()
        sync_asset_cost_from_invoice_reversal(invoice.asset, invoice.pk, is_replacement=is_replacement)
        unmark_asset_acquired_by_invoice(invoice.asset, invoice.journal_entry)
        reverse_journal(
            invoice.journal_entry,
            created_by=user,
            entry_date=reversal_date,
            _asset_replacement_reversal=_asset_replacement_reversal,
        )
        invoice.status = PurchaseInvoice.Status.REVERSED
        invoice.save(update_fields=["status"])
        return invoice
    lines = list(invoice.lines.select_related("product").all())
    if invoice.goods_receipt_id:
        # نفس قفل ترحيل الفاتورة/عكس الإذن: إنقاص المفوتر لا
        # يتعارض مع فوترة أو عكس إذن متزامنين.
        _grn, locked_grls = _lock_goods_receipt(invoice.goods_receipt_id)
        for line in lines:
            if line.goods_receipt_line_id in locked_grls:
                line.goods_receipt_line = locked_grls[line.goods_receipt_line_id]
        # فاتورة إذن استلام: لم تستلم مخزونًا فلا سحب مخزون عند
        # عكسها — لكن الضريبة غير القابلة التي رُسملت على طبقة/
        # متوسط الاستلام عند ترحيلها يجب أن تُعكس بالمبلغ المحفوظ
        # وكمية توزيعه، وإلا بقي دفتر المخزون أعلى من 1200 بعد
        # عكس القيد. مرتجع مرحّل على البند أزال نصيبه أصلًا:
        # يُعكس أولًا حتى لا يُخصم النصيب مرتين.
        for line in lines:
            applied = line.nonrec_tax_applied_to_stock
            if applied is None:
                if line_non_recoverable_tax(line) > 0:
                    raise ValueError(
                        "الضريبة غير القابلة المرسملة على المخزون غير محفوظة لهذه الفاتورة القديمة "
                        "— لا يمكن عكسها بدقة."
                    )
                continue
            if applied <= 0:
                continue
            if PurchaseReturnLine.objects.filter(
                invoice_line=line, purchase_return__status=PurchaseReturn.Status.POSTED
            ).exists():
                raise ValueError("يوجد مرتجع مرحّل على بند هذه الفاتورة — اعكسه قبل عكس فاتورة إذن الاستلام.")
            reverse_stock_value_adjustment(
                company=invoice.company,
                branch=invoice.branch,
                product=line.product,
                amount=applied,
                quantity=line.nonrec_tax_applied_quantity or Decimal("0"),
                source_type="goods_receipt_line",
                source_id=str(line.goods_receipt_line_id),
                warehouse=_grn.warehouse,
            )
        # عكس القيد (يُعيد رصيد 2020) وإنقاص المفوتر على بنود
        # الإذن حتى يمكن فوترة الكمية من جديد. البند يُقرأ من
        # locked_grls (الصف المقفل) لا من النسخة المحمّلة مع
        # الفاتورة، ويُرفض الطرح إن كان المفوتر أقل من كمية العكس
        # (مرتجع مرحّل أو عكس سابق) حتى لا يصير المفوتر سالبًا.
        for line in lines:
            if not line.goods_receipt_line_id:
                continue
            grl = locked_grls.get(line.goods_receipt_line_id)
            if grl is None:
                raise ValueError("بند إذن الاستلام غير موجود — لا يمكن عكس الفاتورة.")
            if grl.invoiced_quantity < line.base_quantity():
                raise ValueError(
                    f"المفوتر على بند الإذن ({grl.invoiced_quantity}) أقل من كمية العكس "
                    f"({line.base_quantity()}) — راجع المرتجعات أو العكس السابق على هذا البند."
                )
            grl.invoiced_quantity -= line.base_quantity()
            grl.save(update_fields=["invoiced_quantity"])
        reverse_journal(invoice.journal_entry, created_by=user, entry_date=reversal_date)
        invoice.status = PurchaseInvoice.Status.REVERSED
        invoice.save(update_fields=["status"])
        log_action(
            user=user,
            company=invoice.company,
            action="reverse",
            resource_type="purchase_invoice",
            object_id=invoice.pk,
            branch=getattr(invoice, "branch", None),
            label=display_number(invoice),
            details={"total": str(invoice.total)},
        )
        return invoice
    # بند ورقة القرار ٢: فاتورة على أمر لم تُستلم بضاعته علّقت قيمتها على
    # 2020 ولم تدخل المخزون — عكسها يعكس القيد وحده، بلا سحب طبقات ولا
    # خصم من «مستلم» بند الأمر (لم يُزَد أصلًا).
    parked_on_grni_invoice = not invoice.goods_receipt_id and any(line.purchase_order_line_id for line in lines)
    for line in lines:
        # مرتجع مرحّل على بند الفاتورة خصم نصيبه من المخزون أصلًا؛ عكس
        # الفاتورة بعده يسحب الكمية كاملة فيُخصم النصيب مرتين وينقص
        # المخزون عن 1200. نفس حارس مسار إذن الاستلام يُطبَّق هنا.
        if PurchaseReturnLine.objects.filter(
            invoice_line=line, purchase_return__status=PurchaseReturn.Status.POSTED
        ).exists():
            raise ValueError("يوجد مرتجع مرحّل على بند هذه الفاتورة — اعكسه قبل عكس الفاتورة.")
        # تكلفة الوحدة التي دخل بها المخزون فعلًا: سعر البند محوَّلًا
        # للعملة الأساسية + نصيب الوحدة من الضريبة غير القابلة
        # للاسترداد التي رُسملت عليه عند الترحيل. السحب بسعر البند
        # وحده كان يترك نصيب الضريبة في متوسط التكلفة فيصير دفتر
        # المخزون أعلى من 1200 بعد عكس الفاتورة.
        from currency.services import convert_to_base

        # السحب من المخزون بالوحدة الأساسية — نفس ما استُلم عند الترحيل.
        reverse_base_qty = line.base_quantity()
        unit_cost_base = convert_to_base(line.base_unit_cost(), invoice.exchange_rate)
        applied_tax = line.nonrec_tax_applied_to_stock or Decimal("0")
        if applied_tax > 0 and reverse_base_qty > 0:
            unit_cost_base = (unit_cost_base + applied_tax / reverse_base_qty).quantize(
                Decimal("0.0001"), rounding=ROUND_HALF_UP
            )
        if line.product.is_service or parked_on_grni_invoice:
            # خدمة: لم تُستلم مخزنيًا عند الترحيل، فلا شيء يُسحب عند العكس؛
            # عكس القيد وحده يعيد 5300/2000. المرور بمسار المخزون كان
            # يرفض عكس فاتورة مختلطة فيها بند خدمة.
            # وكذلك بند فاتورة معلَّقة على 2020 (بند ٢): لا طبقة تُسحب.
            continue
        remove_receipt_layers(
            company=invoice.company,
            branch=invoice.branch,
            product=line.product,
            quantity=reverse_base_qty,
            unit_cost=unit_cost_base,
            source_type="purchase_invoice_line",
            source_id=str(line.pk),
            created_by=user,
            # مخزن الاستلام الأصلي من حركة الترحيل لا الافتراضي الحالي:
            # لو تغيّر الافتراضي بعد الترحيل كان العكس يسحب من مخزن آخر
            # أو يفشل والرصيد في مخزن الاستلام.
            warehouse=_receipt_movement_warehouse(
                company=invoice.company,
                branch=invoice.branch,
                product=line.product,
                source_type="purchase_invoice_line",
                source_id=line.pk,
            ),
            # يوم عكس الفاتورة لا تاريخ الترحيل — وهو نفسه تاريخ قيد العكس.
            movement_date=reversal_date,
        )
        # عكس التتبع: خصم الكمية من التشغيلة المستلمة (يُرفض إن
        # صُرف جزء منها بالفعل)، وحذف السيريالات المنشأة عند الاستلام
        # (يُرفض إن بِيع أحدها).
        from retail.models import ProductBatch, ProductSerial

        tracking = line.product.tracking_mode
        if tracking == "BATCH" and (line.batch_number or "").strip():
            batch = ProductBatch.objects.filter(
                company=invoice.company,
                branch=invoice.branch,
                product=line.product,
                batch_number=line.batch_number.strip(),
            ).first()
            if batch is not None:
                if batch.quantity < reverse_base_qty:
                    raise ValueError(f"تم صرف جزء من تشغيلة {batch.batch_number} — لا يمكن عكس فاتورة الشراء.")
                batch.quantity -= reverse_base_qty
                batch.save(update_fields=["quantity"])
        elif tracking == "SERIAL":
            serials = list(line.serial_numbers or [])
            if serials:
                # السيريال يُحدد بمنتجه وفرعه أيضًا لا برقمه وحده: الصف
                # نفسه ينتقل إلى فرع آخر بتحويل مخزون مستلَم، فعكس فاتورة
                # قديمة كان يحذف سيريالًا صار ملك فرع آخر. (الرقم فريد
                # على مستوى الشركة اليوم، والتضييق يحمي لو صار فريدًا
                # لكل فرع.)
                scope = {
                    "company": invoice.company,
                    "branch": invoice.branch,
                    "product": line.product,
                    "serial_number__in": serials,
                }
                rows = list(ProductSerial.objects.filter(**scope))
                sold = [r.serial_number for r in rows if r.status != ProductSerial.Status.AVAILABLE]
                if sold:
                    raise ValueError(f"السيريال {sold[0]} مباع — لا يمكن عكس فاتورة الشراء.")
                ProductSerial.objects.filter(**scope).delete()
    reversal_entry = reverse_journal(invoice.journal_entry, created_by=user, entry_date=reversal_date)
    previous_status = invoice.status
    invoice.status = PurchaseInvoice.Status.REVERSED
    invoice.save(update_fields=["status"])
    log_action(
        user=user,
        company=invoice.company,
        action="reverse",
        resource_type="purchase_invoice",
        object_id=invoice.pk,
        branch=getattr(invoice, "branch", None),
        label=display_number(invoice),
        details={
            "journal_number": reversal_entry.number,
            "from_status": previous_status,
            "to_status": invoice.status,
            "total": str(invoice.total),
        },
    )
    if invoice.purchase_order_id and not parked_on_grni_invoice:
        po, locked_pols = _lock_purchase_order(invoice.purchase_order_id)
        for line in lines:
            if line.purchase_order_line_id in locked_pols:
                pol = locked_pols[line.purchase_order_line_id]
                pol.received_quantity -= pol.to_order_unit(line.base_quantity())
                pol.save(update_fields=["received_quantity"])
        invoice.purchase_order = po
        refresh_order_receipt_status(po, user=user)
    return invoice


# --------------------------------------------------------------- مرتجع مورّد
def validate_purchase_return_invoice_match(company_id, branch_id, supplier_id, invoice) -> None:
    """فاتورة مرتجع الشراء المرتبطة تطابق شركته وفرعه ومورّده حتمًا.

    بلا هذا يُخصم مخزون فاتورة مورّد بينما تُخفَّض ذمة مورّد آخر،
    أو يُردّ على فرع غير فرع الشراء فتنفصل تقارير الفروع. الفرع
    مطابق تمامًا كمرتجع البيع (لا تحويل بين الفروع موثق هنا).
    """
    if invoice is None:
        return
    if invoice.company_id != company_id:
        raise ValueError("فاتورة الشراء المرتبطة لا تنتمي إلى شركة المرتجع.")
    if invoice.supplier_id != supplier_id:
        raise ValueError("مورّد المرتجع لا يطابق مورّد فاتورة الشراء المرتبطة.")
    if invoice.branch_id != branch_id:
        raise ValueError("فرع المرتجع لا يطابق فرع فاتورة الشراء المرتبطة — يُردّ المرتجع على فرع الشراء نفسه.")
    # فاتورة مسودة أو معكوسة لا ذمة لها ولا طبقة مخزون: المرتجع عليها
    # كان يُرفض لاحقًا برسالة نقص مخزون مضلِّلة، أو — على AVG/STD —
    # يخفّض ذمة مورّد لم تُستحق بعد.
    if invoice.status == invoice.Status.DRAFT:
        raise ValueError("فاتورة الشراء المرتبطة مسودة — رحّل الفاتورة أولًا، لا مرتجع على فاتورة لم تُرحَّل.")
    if invoice.status != invoice.Status.POSTED:
        raise ValueError("فاتورة الشراء المرتبطة معكوسة — لا مرتجع على فاتورة معكوسة؛ أصدر فاتورة جديدة.")


def _return_invoice_line(pr, line):
    """بند فاتورة الشراء الذي يخصه بند المرتجع — أو None لمرتجع مستقل.

    الربط الصريح invoice_line أولًا؛ وإلا إن كان المرتجع مرتبطًا
    بفاتورة يُبحث عن بندها للمنتج نفسه (وبسعر المرتجع عند التكرار).
    غموض بلا ربط صريح يُرفض بدل تخمين طبقة تكلفة خاطئة.
    """
    if line.invoice_line_id:
        invoice_line = line.invoice_line
        if pr.purchase_invoice_id and invoice_line.invoice_id != pr.purchase_invoice_id:
            raise ValueError("بند فاتورة الشراء المرتبط لا ينتمي إلى فاتورة هذا المرتجع.")
        if invoice_line.product_id != line.product_id:
            raise ValueError("بند فاتورة الشراء المرتبط لا يخص منتج بند المرتجع.")
        return invoice_line
    if not pr.purchase_invoice_id:
        return None
    candidates = list(pr.purchase_invoice.lines.filter(product=line.product))
    if len(candidates) == 1:
        return candidates[0]
    priced = [c for c in candidates if c.unit_cost == line.unit_cost]
    if len(priced) == 1:
        return priced[0]
    raise ValueError(
        f"حدّد بند فاتورة الشراء الذي يخصه مرتجع {line.product.name} — الفاتورة فيها أكثر من بند للمنتج نفسه."
    )


def _validate_return_prices(lines, resolved_invoice_lines) -> None:
    """بند المرتجع المرتبط بفاتورة يعكس سعر الفاتورة وضريبتها بالضبط.

    الذمة تُخفَّض بما كان مستحقًا للمورّد على بند الفاتورة، لا بسعر
    يكتبه المستخدم في المرتجع: مرتجع 4 وحدات اشتراها بـ100 وسعرها
    في المرتجع 250 كان يخصم 1000 من 2000 — أكثر مما اشتراه أصلًا —
    ويفتح 600 إيرادًا وهميًا على 4200. نفس المنطق للضريبة: نسبة
    أعلى من نسبة الفاتورة تُعكس من 2100 بما لم تُفوتر به.
    مرتجع مستقل بلا فاتورة يبقى بسعره الحر (لا فاتورة يعكسها).
    """
    for line in lines:
        invoice_line = resolved_invoice_lines.get(line.pk)
        if invoice_line is None:
            continue
        if Decimal(str(line.unit_cost)) != Decimal(str(invoice_line.unit_cost)):
            raise ValueError(
                f"سعر بند المرتجع ({line.unit_cost}) لا يساوي سعر بند فاتورة الشراء "
                f"({invoice_line.unit_cost}) للمنتج {line.product.name} — المرتجع يعكس الفاتورة، "
                "وسعر مختلف يخفّض ذمة المورّد بما لم يُشترَ."
            )
        if Decimal(str(line.tax_rate)) != Decimal(str(invoice_line.tax_rate)):
            raise ValueError(
                f"نسبة ضريبة بند المرتجع ({line.tax_rate}%) لا تساوي نسبة ضريبة بند فاتورة الشراء "
                f"({invoice_line.tax_rate}%) للمنتج {line.product.name} — الضريبة المرتجعة تُعكس بنسبة الفاتورة."
            )


def _serial_set(raw) -> set:
    """أرقام السيريال كنصوص مقصوصة بلا فراغات ولا تكرار."""
    if raw is None:
        return set()
    if isinstance(raw, str):
        raw = raw.replace(",", "\n").splitlines()
    return {str(item).strip() for item in raw if str(item).strip()}


def _receipt_tracking(invoice_line):
    """ما استُلم فعليًا على بند فاتورة الشراء: (رقم التشغيلة، أرقام السيريال).

    بند فاتورة إذن استلام قد يحمل التشغيلة/السيريال على بند الإذن لا
    على نفسه (الفواتير القديمة قبل حفظها على البند)، فيُقرأ من بند
    الإذن المرتبط عند فراغ بند الفاتورة.
    """
    grl = invoice_line.goods_receipt_line if invoice_line is not None else None
    batch_number = (invoice_line.batch_number or "").strip() if invoice_line is not None else ""
    if not batch_number and grl is not None:
        batch_number = (grl.batch_number or "").strip()
    serials = _serial_set(invoice_line.serial_numbers) if invoice_line is not None else set()
    if not serials and grl is not None:
        serials = _serial_set(grl.serial_numbers)
    return batch_number, serials


def _validate_return_tracking(lines, resolved_invoice_lines) -> None:
    """تشغيلة/سيريال المرتجع من استلام بند الفاتورة نفسه لا من غيره.

    التشغيلة والسيريال رصيد فرع قابل للتبادل من ناحية الخصم: تمرير
    رقم تشغيلة أو سيريال استُلم على فاتورة مورّد آخر (أو استلام أقدم)
    كان يُنقص رصيد تلك التشغيلة/يُعلّم ذلك السيريال مرتجعًا للمورّد،
    فيخرج من مخزون المورد الأول ويظهر ناقصًا عند الثاني. الحارس هنا
    قبل أي حركة مخزون: المرتجع يعيد ما استُلم على بند الفاتورة
    المرتبط فقط. بند قديم بلا تشغيلة/سيريال محفوظ لا يُحكم عليه.
    """
    for line in lines:
        invoice_line = resolved_invoice_lines.get(line.pk)
        if invoice_line is None:
            continue
        receipt_batch, receipt_serials = _receipt_tracking(invoice_line)
        tracking = line.product.tracking_mode
        if tracking == "BATCH":
            if line.batch_id is None:
                raise ValueError(f"المنتج {line.product.name} متتبع بالتشغيلة — حدّد التشغيلة المرتجعة في بند المرتجع.")
            returned_batch = (line.batch.batch_number or "").strip()
            if receipt_batch and returned_batch != receipt_batch:
                raise ValueError(
                    f"التشغيلة {returned_batch} لا تخص استلام بند فاتورة الشراء للمنتج {line.product.name} "
                    f"(المستلمة على البند: {receipt_batch}) — المرتجع يعيد ما استُلم على الفاتورة."
                )
        elif tracking == "SERIAL":
            serials = _serial_set(line.serial_numbers)
            if not serials:
                raise ValueError(f"المنتج {line.product.name} متتبع بالسيريال — حدّد أرقام السيريال المرتجعة.")
            foreign = sorted(serials - receipt_serials) if receipt_serials else []
            if foreign:
                raise ValueError(
                    f"السيريال {foreign[0]} لم يُستلم على بند فاتورة الشراء للمنتج {line.product.name} "
                    f"(عدد الأرقام خارج استلام الفاتورة: {len(foreign)}) — المرتجع يعيد ما استُلم على الفاتورة."
                )


def _validate_return_quantities(pr, lines):
    """سقف مرتجع كل بند فاتورة أصلية: كميتها ناقص مرتجعات مرحّلة سابقة.

    AVG/STD يسحبان من رصيد المخزن العام، فبلا هذا السقف يمكن إرجاع
    15 وحدة على فاتورة اشترت 10 لمجرد أن مخزون مورد آخر رفع الرصيد
    العام إلى 20 — فينقص المخزون وتُخفَّض ذمة المورد الأول بكمية لم
    يشترها أصلًا. FIFO محمي جزئيًا بطبقة الاستلام، لكن السقف واحد
    لكل الطرق. بنود المرتجع الحالي على بند الفاتورة نفسه تُجمَع،
    وبنود الفاتورة تُقفل حتى لا يتجاوز ترحيلان متزامنان السقف معًا.
    السقف يشمل بنود الخدمة أيضًا: الخدمة لا تُسحب من مخزون، لكن
    إرجاع كمية أكبر مما اشتريناه يخفّض ذمة المورّد بما لم يُشترَ —
    فيُقاس السقف على الكمية المفوترة لبند الفاتورة مهما كان نوعه.
    يعيد {pk بند المرتجع: بند الفاتورة أو None لمرتجع مستقل}.
    """
    resolved = {line.pk: _return_invoice_line(pr, line) for line in lines}
    invoice_line_ids = sorted({il.pk for il in resolved.values() if il is not None})
    if not invoice_line_ids:
        return resolved
    locked = {
        il.pk: il
        for il in PurchaseInvoiceLine.objects.select_for_update().filter(pk__in=invoice_line_ids).order_by("pk")
    }
    requested = {}
    for line in lines:
        if line.quantity <= 0:
            raise ValueError("كمية بند المرتجع يجب أن تكون أكبر من صفر.")
        invoice_line = resolved[line.pk]
        if invoice_line is not None:
            resolved[line.pk] = locked[invoice_line.pk]
            # السقف بالوحدة الأساسية: بند الفاتورة والمرتجع قد يكونان
            # بوحدتين مختلفتين (كرتونة شراء/قطعة إرجاع).
            requested[invoice_line.pk] = requested.get(invoice_line.pk, Decimal("0")) + line.base_quantity()
    for invoice_line_id, quantity in requested.items():
        invoice_line = locked[invoice_line_id]
        prior = Decimal("0")
        prior_lines = (
            PurchaseReturnLine.objects.filter(purchase_return__status=PurchaseReturn.Status.POSTED)
            .exclude(purchase_return=pr)
            .filter(
                Q(invoice_line_id=invoice_line_id)
                | Q(
                    invoice_line__isnull=True,
                    purchase_return__purchase_invoice_id=invoice_line.invoice_id,
                    product_id=invoice_line.product_id,
                )
            )
            .select_related("purchase_return", "product", "invoice_line")
        )
        for prior_line in prior_lines:
            if prior_line.invoice_line_id == invoice_line_id:
                prior += prior_line.quantity * prior_line.resolve_unit_factor()
                continue
            # مرتجع قديم مرتبط بالفاتورة بلا بند صريح: يُحسب فقط إن
            # كان يُحلّ إلى بند الفاتورة نفسه بقاعدة الربط نفسها.
            try:
                if _return_invoice_line(prior_line.purchase_return, prior_line).pk == invoice_line_id:
                    prior += prior_line.quantity * prior_line.resolve_unit_factor()
            except ValueError:
                continue
        returnable = invoice_line.base_quantity() - prior
        if quantity > returnable:
            raise ValueError(
                f"كمية مرتجع {invoice_line.product.name} ({quantity}) تتجاوز المتبقي القابل للإرجاع "
                f"من بند فاتورة الشراء الأصلية ({returnable} من أصل {invoice_line.base_quantity()}، "
                f"بعد مرتجعات مرحّلة سابقة {prior})."
            )
    return resolved


def _applied_nonrec_share(invoice_line, return_quantity):
    """نصيب كمية مرتجعة من الضريبة غير القابلة المطبَّقة فعليًا على
    المخزون (بالأساسي) — أو None لبند قديم بلا حفظ فيُرجع لضريبة
    الوحدة الأصلية. التوزيع كان على كمية وقت التعديل (المتبقي بعد
    بيع جزئي مثلًا)، فالنصيب = الكمية × المطبَّق/كمية التوزيع،
    بسقف المتبقي بعد مرتجعات مرحّلة سابقة على البند نفسه."""
    if invoice_line is None or invoice_line.nonrec_tax_applied_to_stock is None:
        return None
    applied = invoice_line.nonrec_tax_applied_to_stock
    applied_qty = invoice_line.nonrec_tax_applied_quantity or Decimal("0")
    if applied <= 0 or applied_qty <= 0:
        return Decimal("0")
    # الكميات بالوحدة الأساسية — نفس أساس كمية التوزيع المحفوظة.
    prior_qty = sum(
        (
            rl.quantity * rl.resolve_unit_factor()
            for rl in PurchaseReturnLine.objects.filter(
                invoice_line=invoice_line, purchase_return__status=PurchaseReturn.Status.POSTED
            )
        ),
        Decimal("0"),
    )
    per_unit = applied / applied_qty
    prior_share = min(applied, prior_qty * per_unit)
    if prior_qty + return_quantity >= applied_qty:
        return (applied - prior_share).quantize(CENT, rounding=ROUND_HALF_UP)
    return min(applied - prior_share, return_quantity * per_unit).quantize(CENT, rounding=ROUND_HALF_UP)


def _price_variance_share(invoice_line, return_quantity, prior_quantity=Decimal("0")):
    """نصيب مرتجع من فرق سعر الفاتورة الأصلي المرحَّل على 5100.

    الفرق محفوظ على بند الفاتورة المرتبط ببند إذن الاستلام؛ وبند
    قديم بلا حفظ يُشتق فرقه من سعر الفاتورة وتكلفة الاستلام.
    النصيب بنسبة الكمية المرتجعة إلى كمية بند الفاتورة، بسقف
    المتبقي بعد مرتجعات مرحّلة سابقة (وprior_quantity لبنود
    المرتجع نفسه على البند نفسه) — فعكس المرتجعات كلها يعيد
    5100 لصفر بالضبط بلا بقايا تقريب. بلا إذن استلام: صفر.
    """
    if invoice_line is None or not invoice_line.goods_receipt_line_id:
        return Decimal("0")
    total_variance = invoice_line.price_variance
    # كل الكميات هنا بالوحدة الأساسية — نفس أساس ترحيل الفاتورة.
    invoice_base_qty = invoice_line.base_quantity()
    if total_variance is None:
        from currency.services import posted_invoice_exchange_rate

        rate = posted_invoice_exchange_rate(invoice_line.invoice)
        total_variance = (
            (invoice_base_qty * invoice_line.base_unit_cost() * Decimal(str(rate))).quantize(
                CENT, rounding=ROUND_HALF_UP
            )
            - (invoice_base_qty * invoice_line.goods_receipt_line.base_unit_cost()).quantize(
                CENT, rounding=ROUND_HALF_UP
            )
        ).quantize(CENT, rounding=ROUND_HALF_UP)
    if total_variance == 0 or invoice_base_qty <= 0:
        return Decimal("0")
    prior_posted = Decimal("0")
    for rl in (
        PurchaseReturnLine.objects.filter(purchase_return__status=PurchaseReturn.Status.POSTED)
        .filter(
            Q(invoice_line_id=invoice_line.pk)
            | Q(
                invoice_line__isnull=True,
                purchase_return__purchase_invoice_id=invoice_line.invoice_id,
                product_id=invoice_line.product_id,
            )
        )
        .select_related("purchase_return")
    ):
        if rl.invoice_line_id == invoice_line.pk:
            prior_posted += rl.quantity * rl.resolve_unit_factor()
            continue
        try:
            if _return_invoice_line(rl.purchase_return, rl).pk == invoice_line.pk:
                prior_posted += rl.quantity * rl.resolve_unit_factor()
        except ValueError:
            continue
    prior = prior_posted + prior_quantity

    def _cumulative(qty):
        if qty >= invoice_base_qty:
            return total_variance
        return (total_variance * qty / invoice_base_qty).quantize(CENT, rounding=ROUND_HALF_UP)

    return (_cumulative(prior + return_quantity) - _cumulative(prior)).quantize(CENT, rounding=ROUND_HALF_UP)


def _receipt_movement_warehouse(*, company, branch, product, source_type, source_id):
    """مخزن الاستلام كما سُجّل في حركة المخزون الأصلية — لا الافتراضي الحالي.

    الافتراضي يتغيّر بعد الترحيل (مخزن جديد يُعلَّم افتراضيًا، أو تعطيل
    القديم)، فالعكس الذي يحلّ المخزن من الافتراضي يسحب من مخزن آخر أو
    يفشل والرصيد موجود في غيره. الحركة الأصلية هي المصدر الصحيح.
    """
    from retail.models import StockMovement

    movement = (
        StockMovement.objects.filter(
            company=company,
            branch=branch,
            product=product,
            source_type=source_type,
            source_id=str(source_id),
            kind=StockMovement.Kind.PURCHASE_RECEIPT,
        )
        .order_by("id")
        .first()
    )
    if movement is None or movement.warehouse_id is None:
        return None
    from warehouses.models import Warehouse

    return Warehouse.objects.filter(pk=movement.warehouse_id).first()


def _legacy_doc_discount_share(invoice_line) -> Decimal:
    """نصيب بند أُرحّل قبل هجرة purchasing/0032 من خصم مستنده (بعملة الفاتورة).

    البند القديم لا يحمل نصيبه المحفوظ، فقراءته صفرًا تجعل المرتجع يقارن
    طبقة المخزون (سُجّلت بالصافي) بسعر البند قبل الخصم فيسجّل فرق سعر
    وهميًا، بينما إجماليات المرتجع تأخذ الخصم بنسبة المستند. الاشتقاق هنا
    بنفس ``line_discount_shares`` الذي كُتب به الحقل، فالبند القديم والجديد
    يعطيان نفس النصيب لنفس البيانات.
    """
    invoice = getattr(invoice_line, "invoice", None)
    if invoice is None:
        return Decimal("0")
    discount_fc = invoice_discount_fc(invoice)
    if discount_fc <= 0:
        return Decimal("0")
    siblings = list(invoice.lines.all().order_by("pk"))
    for line, share in zip(siblings, line_discount_shares(siblings, discount_fc)):
        if line.pk == invoice_line.pk:
            return share
    return Decimal("0")


def _invoice_line_doc_share(invoice_line) -> Decimal:
    """نصيب بند الفاتورة من خصم المستند بعملة الفاتورة — **بلا خصم البند نفسه**.

    خصم البند مكانه حقل البند (``discount_amount``) ويدخل في ``_line_net``؛
    جمعه هنا كان يخصمه مرتين على سطر المرتجع (مرة في الصافي ومرة في خصم
    المستند)، فيخرج فرق سعر وهمي وذمة مفتوحة بعد مرتجع كامل.
    """
    if invoice_line is None:
        return Decimal("0")
    stored = invoice_line.doc_discount_share or Decimal("0")
    if stored:
        return stored
    return _legacy_doc_discount_share(invoice_line).quantize(CENT, rounding=ROUND_HALF_UP)


def _return_line_discount_share(invoice_line, quantity) -> Decimal:
    """نصيب الكمية المرتجعة من خصم بند الفاتورة نفسه (بعملة الفاتورة).

    تراكمي كـ``_return_discount_share``: مجموع المرتجعات يأخذ خصم البند
    كاملًا بلا بقية تقريب. بلا ذلك يرجع المرتجع بسعر البند قبل خصمه،
    فيسحب من المخزون أكثر مما دخل به ويترك أثرًا على الذمة.
    """
    if invoice_line is None:
        return Decimal("0")
    total = invoice_line.discount_amount or Decimal("0")
    if total <= 0 or not invoice_line.quantity or invoice_line.quantity <= 0:
        return Decimal("0")
    prior = Decimal("0")
    for rl in PurchaseReturnLine.objects.filter(
        invoice_line=invoice_line, purchase_return__status=PurchaseReturn.Status.POSTED
    ):
        prior += rl.quantity

    def _cumulative(qty):
        if qty >= invoice_line.quantity:
            return total
        return (total * qty / invoice_line.quantity).quantize(CENT, rounding=ROUND_HALF_UP)

    return (_cumulative(prior + quantity) - _cumulative(prior)).quantize(CENT, rounding=ROUND_HALF_UP)


def _return_discount_share(invoice_line, quantity) -> Decimal:
    """نصيب الكمية المرتجعة من خصم بند الفاتورة (بعملة الفاتورة).

    تراكمي على المرتجعات المرحّلة السابقة لنفس البند: share(prior+qty)
    − share(prior)، فمجموع المرتجعات يأخذ الخصم كاملًا بلا زيادة ولا
    بقية تقريب. بلا ذلك كان المرتجع يخفّض الذمة بسعر الفاتورة كاملًا
    رغم أن المخزون دخل بتكلفته الصافية بعد الخصم.
    """
    total = _invoice_line_doc_share(invoice_line)
    if invoice_line is None or total <= 0 or invoice_line.quantity <= 0:
        return Decimal("0")
    prior = Decimal("0")
    for rl in PurchaseReturnLine.objects.filter(
        invoice_line=invoice_line, purchase_return__status=PurchaseReturn.Status.POSTED
    ):
        prior += rl.quantity

    def _cumulative(qty):
        if qty >= invoice_line.quantity:
            return total
        return (total * qty / invoice_line.quantity).quantize(CENT, rounding=ROUND_HALF_UP)

    return (_cumulative(prior + quantity) - _cumulative(prior)).quantize(CENT, rounding=ROUND_HALF_UP)


@transaction.atomic
def _grn_warehouse(invoice_line, company=None, branch=None):
    """المخزن الذي استُلمت فيه بضاعة بند الفاتورة فعلًا.

    المصدر الأول حركة الاستلام نفسها (StockMovement) — نفس ما يفعل مسار
    توزيع التكلفة الإضافية: المخزن الذي دخلته البضاعة وقت الاستلام يبقى
    هو مخزنها ولو تغيّر المخزن الافتراضي للفرع بعدها. حلّ الافتراضي هنا
    كان يبحث عن طبقة الفاتورة في المخزن الافتراضي الجديد فيرفض المرتجع
    «كمية غير كافية» والكمية في مخزنها الأصلي، وعكس المرتجع كان يعيد
    الكمية إلى مخزن لم تدخله قط.

    وإلا: مخزن إذن الاستلام، وإلا الافتراضي (فاتورة قديمة/مباشرة قبل
    تسجيل الحركة) — كما استلمت هي بضاعتها.
    """
    from retail.models import StockMovement

    grl = invoice_line.goods_receipt_line if invoice_line is not None else None
    if invoice_line is not None:
        if grl is not None:
            source_type, source_id = "goods_receipt_line", str(grl.pk)
        else:
            source_type, source_id = "purchase_invoice_line", str(invoice_line.pk)
        if company is None:
            company = invoice_line.invoice.company
        if branch is None:
            branch = invoice_line.invoice.branch
        movement = (
            StockMovement.objects.filter(
                company=company,
                branch=branch,
                product_id=invoice_line.product_id,
                kind=StockMovement.Kind.PURCHASE_RECEIPT,
                source_type=source_type,
                source_id=source_id,
            )
            .exclude(warehouse__isnull=True)
            .order_by("id")
            .first()
        )
        if movement is not None:
            return movement.warehouse
    if grl is not None and grl.goods_receipt.warehouse_id:
        return grl.goods_receipt.warehouse
    if company is not None and branch is not None:
        # إذن بلا مخزن أو فاتورة مباشرة: مخزن الاستلام كما سُجّل في حركة
        # الترحيل، لا الافتراضي الحالي الذي قد يكون تغيّر بعده.
        if invoice_line is not None:
            source_type = "goods_receipt_line" if grl is not None else "purchase_invoice_line"
            source_id = grl.pk if grl is not None else invoice_line.pk
            recorded = _receipt_movement_warehouse(
                company=company,
                branch=branch,
                product=invoice_line.product,
                source_type=source_type,
                source_id=source_id,
            )
            if recorded is not None:
                return recorded
        return _resolve_warehouse(company, branch)
    return None


# حدّ انحراف سعر المرتجع المستقل عن التكلفة الدفترية: فرق أكبر يلزمه
# مستند مرجعي (فاتورة الشراء أو اعتماد صريح) لا سعر يكتبه المستخدم.
INDEPENDENT_RETURN_PRICE_TOLERANCE = Decimal("0.20")


def _validate_independent_return_prices(pr, lines, resolved_invoice_lines) -> None:
    """مرتجع مستقل بلا فاتورة: سعره تكلفته الدفترية، لا سعر حر.

    مرتجع بلا فاتورة أصل لا مستند يثبت سعر الشراء، فسعر يكتبه المستخدم
    كان يخفّض ذمة المورّد بما لم يُشترَ ويفتح 4200 «إيراد مرتجعات» وهميًا
    (10 × 1,000 على مخزون تكلفته 100 = 9,000 إيراد). القاعدة:
    - سعر صفر/غير محدد: يُملأ بالتكلفة الدفترية الحالية للصنف.
    - سعر مختلف في حدود 20%: مسموح، وفرقه يُقيَّد على 5100 (فرق سعر)
      لا على 4200/5200 إيرادًا أو مصروفًا.
    - فرق أكبر من 20%: يُرفض — لا سبب اقتصادي لمرتجع بضعف التكلفة،
      ويلزم ربط المرتجع بفاتورة الشراء أو مستند مرجعي.
    القيد نفسه يُبنى دائمًا على التكلفة الفعلية المسحوبة من المخزون،
    فهذا الفحص بوابة على السعر المُدخل لا مصدرًا للتكلفة.
    """
    from retail.costing import current_unit_cost

    for line in lines:
        if resolved_invoice_lines.get(line.pk) is not None:
            continue
        if line.product.is_service:
            continue
        book_unit = Decimal(str(current_unit_cost(pr.company, pr.branch, line.product) or 0)).quantize(
            Decimal("0.0001"), rounding=ROUND_HALF_UP
        )
        unit_cost = Decimal(str(line.unit_cost or 0))
        if unit_cost <= 0:
            line.unit_cost = book_unit
            line.save(update_fields=["unit_cost"])
            continue
        if book_unit <= 0:
            continue
        if abs(unit_cost - book_unit) > (book_unit * INDEPENDENT_RETURN_PRICE_TOLERANCE):
            raise ValueError(
                f"سعر مرتجع {line.product.name} ({unit_cost}) يختلف عن تكلفته الدفترية ({book_unit}) "
                f"بأكثر من {int(INDEPENDENT_RETURN_PRICE_TOLERANCE * 100)}% — مرتجع بلا فاتورة أصل يُردّ "
                "بتكلفته الدفترية؛ اربط المرتجع بفاتورة الشراء أو أرفق مستندًا مرجعيًا."
            )


def _return_line_invoice(lines, resolved_invoice_lines):
    """فاتورة الشراء التي تحكم عملة المرتجع حين لا تُربط على رأسه.

    المرتجع قد يُربط ببنود فاتورة أجنبية دون ربط رأسه بها، فكان يُحسب
    بسعر صرف ١: 2000 تُخفَّض بمبلغ بعملة الفاتورة (400) بدل قيمته
    بالأساسي (20,000) ويبقى الباقي معلّقًا على المورّد. الربط البندي
    بفاتورة واحدة يعطي العملة وسعر الصرف والقيمة الدفترية نفسها التي
    يعطيها الربط على الرأس.

    بنود من فاتورتين مختلفتين: المحلي يبقى كما كان (بلا عملة)، والأجنبي
    يُرفض — القيمة الدفترية وسعر الصرف يُحسبان لفاتورة واحدة، فمرتجع
    واحد على فاتورتين أجنبيتين لا يوصّل رقمًا صحيحًا لأي منهما.
    """
    invoices = {}
    for line in lines:
        invoice_line = resolved_invoice_lines.get(line.pk)
        if invoice_line is not None:
            invoices[invoice_line.invoice_id] = invoice_line.invoice
    if not invoices:
        return None
    if len(invoices) == 1:
        return next(iter(invoices.values()))
    if any(inv.currency_id is not None for inv in invoices.values()):
        raise ValueError(
            "مرتجع ببنود من أكثر من فاتورة شراء بعملة أجنبية غير مدعوم — "
            "أنشئ مرتجعًا لكل فاتورة، أو اربط رأس المرتجع بفاتورته."
        )
    return None


def _invoice_unrealized_fx_balance(company, invoice):
    """صافي الفرق غير المحقق المسجَّل على 4720/5720 لهذه الفاتورة.

    موجب = خسارة غير محققة (رصيد مدين على 5720)، سالب = ربح (دائن 4720).
    صفر يعني أن إعادة التقييم لم تُرحَّل على حسابي غير المحقق (أو لم تحدث)،
    فما يظهر عند الارتجاع فرق محقق لا يُردّ من رصيد غير موجود.
    """
    if invoice is None:
        return Decimal("0")
    from accounting.models import JournalLine
    from currency.models import FxInvoiceRevaluation

    entry_ids = [
        row
        for row in FxInvoiceRevaluation.objects.filter(company=company, purchase_invoice=invoice).values_list(
            "journal_entry_id", flat=True
        )
        if row
    ]
    if not entry_ids:
        return Decimal("0")
    rows = JournalLine.objects.filter(entry_id__in=entry_ids, account__code__in=("4720", "5720"))
    return sum((row.debit - row.credit for row in rows), Decimal("0")).quantize(CENT, rounding=ROUND_HALF_UP)


@transaction.atomic
def post_purchase_return(pr: PurchaseReturn, user=None) -> PurchaseReturn:
    """ترحيل مرتجع مورّد: خصم المخزون وتخفيض الذمم بسعر الفاتورة.

    مرتجع مرتبط بفاتورة شراء: تُزال الكمية بتكلفة تلك الفاتورة
    بعينها (تحديد خاص) — FIFO من طبقة بند الفاتورة نفسها، وAVG
    بتكلفة وحدة الفاتورة مع إعادة حساب المتوسط — فلا فرق وهمي على
    4200/5200 في الحالة العادية. إن كانت طبقة الفاتورة قد صُرف
    جزء منها وبقي فيها أقل من كمية المرتجع يُرفض الترحيل برسالة
    واضحة (لا سحب من طبقات أخرى بسعر مختلف). مرتجع مستقل بلا
    فاتورة: صرف عادي بطريقة تقييم المنتج، وفرقه عن سعر المورّد
    على 4200/5200 كما كان (قاعدة موثقة). منتج STD: الإزالة
    بالتكلفة المعيارية وفرقها عن سعر الفاتورة فرق تكلفة على 5100.
    مرتجع فاتورة إذن استلام بسعر يختلف عن تكلفة الاستلام: نصيب
    الكمية المرتجعة من فرق السعر الأصلي المحفوظ على بند الفاتورة
    يُعكَس من 5100، وما زاد (اختلاف سعر المرتجع عن الفاتورة)
    وحده على 4200/5200.
    """
    # قفل صف المرتجع قبل فحص الحالة: ترحيلان متزامنان يتسلسلان،
    # والثاني يرى الحالة بعد الأول فيُرفض.
    pr = _adopt_locked(pr, PurchaseReturn.objects.select_for_update().get(pk=pr.pk))
    pr._state.fields_cache.clear()
    if pr.status != PurchaseReturn.Status.DRAFT:
        raise ValueError("المرتجع ليس في حالة مسودة.")
    # الرقم يُمنح عند الترحيل، بلا حارس ترتيب تاريخ: المرتجع يتبع تاريخ
    # فاتورة المورّد التي قد تصل متأخرة.
    assign_number(pr, "purchase_return_counter", "PR")
    lines = list(
        pr.lines.select_related(
            "product",
            "invoice_line",
            "invoice_line__invoice",
            "invoice_line__tax_code",
            "invoice_line__goods_receipt_line__goods_receipt",
        ).all()
    )
    if not lines:
        raise ValueError("المرتجع بلا بنود.")
    from currency.services import original_invoice_for_foreign_return, posted_invoice_exchange_rate

    invoice = original_invoice_for_foreign_return(
        pr.company,
        pr.purchase_invoice if pr.purchase_invoice_id else None,
        (line.invoice_line.invoice for line in lines if line.invoice_line_id),
    )
    if invoice is not None:
        pr.purchase_invoice = invoice
    # تطابق الفاتورة المرتبطة (رأسًا وبنودًا) قبل أي حركة مخزون/قيد.
    validate_purchase_return_invoice_match(
        pr.company_id, pr.branch_id, pr.supplier_id, pr.purchase_invoice if pr.purchase_invoice_id else None
    )
    for line in lines:
        if line.invoice_line_id:
            validate_purchase_return_invoice_match(
                pr.company_id, pr.branch_id, pr.supplier_id, line.invoice_line.invoice
            )
    # سقف كمية بند الفاتورة الأصلية قبل أي خصم مخزون (AVG/STD
    # يسحبان من الرصيد العام فلا يحميهما رصيد المخزن وحده).
    resolved_invoice_lines = _validate_return_quantities(pr, lines)
    # مرتجع مستقل (بند بلا فاتورة شراء أصل) بسعر حر: صلاحية الترحيل وحدها
    # لا تكفي — المرتجع المستقل يخفّض ذمة المورّد ويصرف مخزونًا بلا سند
    # شراء، فبسعر يكتبه المستخدم صار 2000 مدينًا بما لم يُشترَ و4200
    # إيرادًا وهميًا. يلزم اعتماد مشتريات كما في مرتجع البيع المستقل.
    if any(invoice_line is None for invoice_line in resolved_invoice_lines.values()):
        from permissions.services import user_has_permission

        if user is None or not user_has_permission(user, pr.company, "purchasing", "approve"):
            raise ValueError(
                "مرتجع مورّد ببند بلا فاتورة شراء أصل يتطلب اعتماد مدير — صلاحية الترحيل وحدها لا تكفي. "
                "اربط البند بفاتورته الأصلية، أو رحّل المرتجع من حساب مدير يملك صلاحية اعتماد المشتريات."
            )
    _validate_return_prices(lines, resolved_invoice_lines)
    # تشغيلة/سيريال من استلام بند الفاتورة نفسه — قبل أي خصم مخزون.
    _validate_return_tracking(lines, resolved_invoice_lines)
    _validate_independent_return_prices(pr, lines, resolved_invoice_lines)
    # مرتجع فاتورة أجنبية: بنود المرتجع بعملة الفاتورة؛ الإجماليات
    # بالأساسي بسعر صرف الفاتورة الأصلي، والذمة تُخفَّض بقيمتها
    # الدفترية (الأصلي + إعادة التقييم التراكمية) والفرق عملة محقق.
    invoice = pr.purchase_invoice if pr.purchase_invoice_id else None
    if invoice is None:
        invoice = _return_line_invoice(lines, resolved_invoice_lines)
    # سعر الصرف من قيد الفاتورة لا من حقل متغيّر (باتش المانعين)، والمستند
    # يُستنتج من بنوده لو المرتجع بلا فاتورة صريحة (بند ٣).
    is_fc = bool(invoice is not None and invoice.currency_id not in (None, pr.company.currency_id))
    rate = posted_invoice_exchange_rate(invoice) if is_fc else Decimal("1")
    # فاتورة أصل عليها خصم مورّد: المرتجع يخرج بنفس نصيبه من الخصم — وإلا
    # رجع بسعر البند قبل الخصم فسحب من المخزون أكثر مما دخل به، وخفّض
    # ذمة المورّد بأكثر من قيمتها. الحساب في purchase_return_discount_fc
    # (نصيب الكمية المرتجعة تراكميًا)، فلا حاجة لنسبة خصم مستندية هنا.
    # نصيب كل بند مرتجع من خصم بند فاتورته نفسه — في الذاكرة فقط (الموديل
    # بلا حقل خصم بند)، حتى يشترك compute_totals والتوزيع وسحب المخزون في
    # أساس واحد، ويخرج المرتجع الكامل مساويًا لإجمالي الفاتورة.
    for line in lines:
        line.discount_amount = _return_line_discount_share(resolved_invoice_lines.get(line.pk), line.quantity)
        line.save(update_fields=["discount_amount"])
    return_discount_fc = purchase_return_discount_fc(invoice, lines)
    totals_fc = compute_totals(lines, discount=return_discount_fc)
    totals = {k: (v * rate).quantize(CENT, rounding=ROUND_HALF_UP) for k, v in totals_fc.items()}
    # نصيب كل بند مرتجع من خصم المورّد: تقسيم الضريبة وضريبتها غير القابلة
    # يُحسبان على الأساس بعد الخصم (نفس أساس الإجماليات أعلاه)، لا على
    # الصافي قبل الخصم ثم يُضرب الناتج في النسبة مرة ثانية.
    return_discount_shares = line_discount_shares(lines, return_discount_fc)
    pr.subtotal = totals["subtotal"]
    pr.tax_total = totals["tax_total"]
    pr.total = totals["total"]

    removed_total = Decimal("0")
    removed_entries = []
    std_diff = Decimal("0")
    other_diff = Decimal("0")
    variance_diff = Decimal("0")
    variance_prior_qty = {}
    nonrec_shortfall = Decimal("0")
    service_return_base = Decimal("0")
    for index, line in enumerate(lines):
        invoice_line = resolved_invoice_lines[line.pk]
        # صافي البند بعملة الفاتورة بعد نصيبه من خصم المورّد — أساس
        # ضريبته وأساس مقارنة تكلفة المخزون الخارجة.
        line_net_fc = _line_net(line) - return_discount_shares[index]
        if line.product.is_service:
            # بند خدمة: لم يدخل مخزنًا قط، فلا كمية تُسحب ولا طبقة تُلغى.
            # المرور بمسار المخزون كان يرفض مرتجع الخدمة بـ«الكمية
            # المتاحة 0» فلا يبقى مخرج تصحيح إلا قيد يدوي. المرتجع يعكس
            # المصروف (5300) والذمة (2000) فقط.
            service_line_base = (line_net_fc * rate).quantize(CENT, rounding=ROUND_HALF_UP)
            service_nonrec_base = (line_non_recoverable_tax(line, return_discount_shares[index]) * rate).quantize(
                CENT, rounding=ROUND_HALF_UP
            )
            service_return_base += service_line_base + service_nonrec_base
            line.removed_cost = Decimal("0")
            line.removed_layers = []
            line.save(update_fields=["removed_cost", "removed_layers"])
            continue
        # كمية المخزون المرتجعة بالوحدة الأساسية (المرتجع قد يكون بكرتونة
        # والشراء بالقطعة أو العكس)؛ والمال يبقى على كمية الإدخال وسعرها.
        ret_base_qty = line.base_quantity()
        applied_share = None
        removed_layers = []
        # فرق سعر الاستلام عن متوسط المخزون (AVG) — يُملأ من محرك التكلفة.
        price_difference = []
        method = resolve_cost_method(pr.company, line.product)
        # نصيب الكمية المرتجعة من خصم بندها بالأساسي — يدخل في قيمة
        # المرتجع وسحب الطبقة وتقسيم الضريبة.
        discount_share_base = (return_discount_shares[index] * rate).quantize(CENT, rounding=ROUND_HALF_UP)
        if invoice_line is not None:
            # طبقة الاستلام: بند الفاتورة مباشرة، أو بند إذن الاستلام
            # إن استلمت البضاعة بإذن وفُوترت بعده.
            if invoice_line.goods_receipt_line_id:
                source_type, source_id = "goods_receipt_line", str(invoice_line.goods_receipt_line_id)
                receipt_unit_cost = invoice_line.goods_receipt_line.base_unit_cost()
            else:
                source_type, source_id = "purchase_invoice_line", str(invoice_line.pk)
                # طبقة الاستلام بالأساسي: سعر بند الفاتورة الأجنبي × سعرها،
                # بعد نصيب الوحدة من خصم المورّد (الطبقة سُجّلت بالصافي).
                # الطبقة سُجّلت بصافي البند بعد خصم البند وخصم المستند معًا،
                # فنصيب الوحدة من الاثنين يُطرح هنا — وإلا ظهر فرق سعر وهمي.
                line_discount_base = ((line.discount_amount or Decimal("0")) * rate).quantize(
                    CENT, rounding=ROUND_HALF_UP
                )
                receipt_unit_cost = invoice_line.unit_cost * rate - (
                    (line_discount_base + discount_share_base) / line.quantity if line.quantity else Decimal("0")
                )
            # تكلفة الاستلام شاملة نصيب الوحدة من الضريبة غير القابلة
            # المطبَّقة فعليًا على المخزون — بفاتورة إذن بعد بيع جزئي
            # وُزّعت الضريبة على المتبقي، فنصيب وحدة المرتجع أكبر من
            # ضريبة الوحدة الأصلية؛ وبند قديم بلا حفظ يرجع للأصلية.
            applied_share = _applied_nonrec_share(invoice_line, ret_base_qty)
            if applied_share is not None:
                nonrec_per_unit = (
                    (applied_share / ret_base_qty).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
                    if ret_base_qty
                    else Decimal("0")
                )
            else:
                nonrec_per_unit = Decimal("0")
                inv_code = getattr(invoice_line, "tax_code", None)
                if inv_code is not None and not inv_code.is_recoverable:
                    nonrec_per_unit = (invoice_line.unit_cost * invoice_line.tax_rate / Decimal("100") * rate).quantize(
                        Decimal("0.0001")
                    )
            receipt_unit_cost = receipt_unit_cost + nonrec_per_unit
            unit_cost = standard_unit_cost(line.product) if method == "STD" else receipt_unit_cost
            # بضاعة AVG قابلة للتبادل: تُسحب بمتوسط المخزون الحالي
            # فيبقى المتوسط سليمًا، وفرق سعر الاستلام عن المتوسط فرق
            # سعر على 5100. المرتجع بالأجنبي يبقى على أساس القيمة
            # الدفترية للذمة (انظر fx_diff) فلا يُستخدم معه.
            removed = remove_receipt_layers(
                company=pr.company,
                branch=pr.branch,
                product=line.product,
                quantity=ret_base_qty,
                unit_cost=unit_cost,
                source_type=source_type,
                source_id=source_id,
                created_by=user,
                at_average=not is_fc,
                price_difference_out=price_difference,
                # مخزن الإذن لا الافتراضي: طبقة الاستلام في مخزن الإذن،
                # والمتوسط يُخصم من مخزنه لا من مخزن آخر.
                warehouse=_grn_warehouse(invoice_line, pr.company, pr.branch),
                removed_layers=removed_layers,
                # تاريخ المرتجع لا تاريخ الترحيل: الحركة تظهر في فترتها.
                movement_date=pr.return_date,
                insufficient_layer_message=(
                    f"الكمية المتبقية في طبقة فاتورة الشراء من {line.product.name} "
                    f"لا تكفي لمرتجع {ret_base_qty} — صُرف جزء منها بالفعل، "
                    "فلا يُسحب الباقي من طبقات أخرى بسعر مختلف."
                ),
            )
        else:
            removed = consume_stock(
                company=pr.company,
                branch=pr.branch,
                product=line.product,
                quantity=ret_base_qty,
                # مرتجع مشتريات صريح: كان الافتراضي SALE، فظهرت الحركة في
                # دفتر المخزون بيعًا وخرجت من فلتر «مرتجع مشتريات».
                kind=StockMovement.Kind.PURCHASE_RETURN,
                source_type="purchase_return",
                source_id=str(line.pk),
                created_by=user,
            )
        line.removed_cost = removed
        line.removed_layers = removed_layers
        if removed:
            removed_entries.append((line.product, removed))
        line.save(update_fields=["removed_cost", "removed_layers"])
        removed_total += removed
        # الفرق بين القيمة المسحوبة ومتوسط المخزون (AVG): يمشي على 5100،
        # وباقي الحسابات تبقى على أساس تكلفة الاستلام كما كانت.
        average_price_diff = sum((entry["amount"] for entry in price_difference), Decimal("0"))
        removed_at_receipt = removed - average_price_diff
        # قيمة البند بسعر الفاتورة بعد نصيبه من خصم المورّد — الطبقة
        # سُجّلت بالصافي، فمقارنتها بسعر البند قبل الخصم كانت تخلق
        # «فرق سعر» وهميًا على 5100 في كل مرتجع من فاتورة مخصومة.
        line_subtotal = (line_net_fc * rate).quantize(CENT, rounding=ROUND_HALF_UP)
        line_nonrec = (line_non_recoverable_tax(line, return_discount_shares[index]) * rate).quantize(
            CENT, rounding=ROUND_HALF_UP
        )
        # المتوقع إزالته = الصافي + غير القابلة للاسترداد (داخلة
        # في الطبقة). طبقة قديمة بلا ضريبة: النقص يُعكَس من 1200
        # صراحة حتى لا يبقى رصيد وهمي، والباقي فرق عادي.
        expected_removed = line_subtotal + line_nonrec
        shortfall = Decimal("0")
        if method != "STD" and expected_removed > removed_at_receipt:
            # سقف النقص نصيب المرتجع من المطبَّق فعليًا إن حُفظ،
            # وإلا ضريبة المرتجع الأصلية (طبقة قديمة).
            shortfall_cap = applied_share if applied_share is not None else line_nonrec
            shortfall = min(shortfall_cap, expected_removed - removed_at_receipt)
            nonrec_shortfall += shortfall
        if method == "STD":
            std_diff += expected_removed - removed_at_receipt
        else:
            # نصيب فرق سعر الفاتورة الأصلي يُعكَس من 5100 بنسبة
            # الكمية، لا يُخلق إيراد/مصروف على 4200/5200؛ والباقي
            # (سعر مرتجع يختلف عن سعر الفاتورة مثلًا) فرق عادي.
            line_diff = expected_removed - removed_at_receipt - shortfall
            share = Decimal("0")
            if invoice_line is not None and invoice_line.goods_receipt_line_id:
                share = _price_variance_share(
                    invoice_line,
                    ret_base_qty,
                    prior_quantity=variance_prior_qty.get(invoice_line.pk, Decimal("0")),
                )
                variance_prior_qty[invoice_line.pk] = (
                    variance_prior_qty.get(invoice_line.pk, Decimal("0")) + ret_base_qty
                )
            # فرق القيمة المسحوبة عن تكلفة الاستلام + نصيب فرق سعر
            # الفاتورة الأصلي: كلاهما على 5100. موجب = خرجت البضاعة بأعلى
            # من سعر المورد، وهو مصروف (5100 مدين) لا دائن.
            variance_diff += share - average_price_diff
            if not is_fc:
                other_diff += line_diff - share
        # تتبع التشغيلة/السيريال عند الارتجاع — التشغيلة إلزامية
        # لمنتج متتبع بها (حتى يُعاد إليها عند عكس المرتجع)،
        # والسيريالات إلزامية لمنتج متتبع بها.
        from retail.tracking import (
            consume_batch,
            return_serials_to_supplier,
        )

        tracking = line.product.tracking_mode
        if tracking == "BATCH":
            if line.batch_id is None:
                raise ValueError(f"المنتج {line.product.name} متتبع بالتشغيلة — حدّد التشغيلة المرتجعة في بند المرتجع.")
            consume_batch(line.batch, ret_base_qty, product=line.product, branch=pr.branch, company=pr.company)
        elif tracking == "SERIAL":
            serials = list(line.serial_numbers or [])
            if len(serials) != serial_units(line.product, ret_base_qty):
                raise ValueError(
                    f"عدد السيريالات للمنتج {line.product.name} "
                    f"({len(serials)}) لا يساوي الكمية المرتجعة بالوحدة الأساسية ({ret_base_qty})."
                )
            return_serials_to_supplier(
                company=pr.company, branch=pr.branch, product=line.product, serial_numbers=serials
            )
            # سجل العربية يتبع سيريالها: مرتجع شراء سيارة كان يخرجها من
            # المخزون وسجلها يبقى «متاحة» قابلًا للحجز والبيع.
            from cartrade.services import mark_vehicles_returned_to_supplier

            mark_vehicles_returned_to_supplier(
                company=pr.company, branch=pr.branch, product=line.product, serial_numbers=serials
            )

    # الذمة المدينة: بالأساسي العادي، أو بالقيمة الدفترية للأجنبي.
    ap_debit = totals["total"]
    wht_return_base = Decimal("0")
    wht_return_fc = Decimal("0")
    if invoice is not None and not is_fc and (invoice.wht_rate or Decimal("0")) > 0:
        # BUG-019: مرتجع محلي بخصم منبع — الذمة تُخفَّض بصافي ما كان
        # مستحقًا للمورّد، وجزء الخصم يُعكس مدينًا على 2130.
        wht_return_base = (totals["subtotal"] * invoice.wht_rate / Decimal("100")).quantize(
            CENT, rounding=ROUND_HALF_UP
        )
        ap_debit = totals["total"] - wht_return_base
    if is_fc:
        # الذمة تُخفَّض بالقيمة الدفترية للمتبقي (لا بالقيمة الدفترية
        # الكاملة للفاتورة): جزء من فرق إعادة التقييم خرج مع التسويات
        # السابقة، فتوزيع الفرق الكامل على الفاتورة الأصلية يضخّم
        # المدين — نفس صنف إصلاح المبيعات في fixes6.
        _owed_c, remaining_carrying, remaining_orig = _invoice_carrying_remaining(pr.company, invoice.supplier)[
            invoice.pk
        ]
        wht_return_fc = (totals_fc["subtotal"] * (invoice.wht_rate or Decimal("0")) / Decimal("100")).quantize(
            CENT, rounding=ROUND_HALF_UP
        )
        wht_return_base = (wht_return_fc * rate).quantize(CENT, rounding=ROUND_HALF_UP)
        return_owed_fc = totals_fc["total"] - wht_return_fc
        # المتبقي بالأجنبي = المتبقي الأصلي (بسعر الفاتورة الأصلي) / السعر.
        remaining_fc = (remaining_orig / rate).quantize(CENT, rounding=ROUND_HALF_UP) if rate > 0 else Decimal("0")
        ap_debit = (
            (remaining_carrying * return_owed_fc / remaining_fc).quantize(CENT, rounding=ROUND_HALF_UP)
            if remaining_fc > 0
            else totals["total"]
        )
    entry_lines = [
        {
            "account": supplier_control_account(pr.company),
            "debit": ap_debit,
            "credit": Decimal("0"),
            "debit_fc": totals_fc["total"] - wht_return_fc if is_fc else Decimal("0"),
            "credit_fc": Decimal("0"),
        },
    ]
    if wht_return_base > 0:
        entry_lines.append(
            {
                "account": withholding_tax_account(pr.company),
                "debit": wht_return_base,
                "credit": Decimal("0"),
            }
        )
    entry_lines.extend(
        ProductAccountResolver(pr.company).lines(removed_entries, field="inventory_account", side="credit")
    )
    if service_return_base > 0:
        # خدمات مرتجعة: عكس مصروفها (5300) — لا حساب مخزون، فبلا هذا
        # السطر يبقى القيد غير متوازن أو يُحمَّل الفرق على المخزون.
        entry_lines.append(
            {
                "account": get_or_create_account(pr.company, "5300"),
                "debit": Decimal("0"),
                "credit": service_return_base,
            }
        )
    # الضريبة المرتجعة تُقسَّم مثل الفاتورة: القابلة للاسترداد تُعكَس
    # من 2100، وغير القابلة للاسترداد (كانت مرسملة على 1200) تُعكَس
    # من 1200 — لا من 2100.
    return_tax_split = split_tax_totals(lines, discount=return_discount_fc)
    return_nonrec_base = (return_tax_split["non_recoverable"] * rate).quantize(CENT, rounding=ROUND_HALF_UP)
    return_rec_base = (totals["tax_total"] - return_nonrec_base).quantize(CENT, rounding=ROUND_HALF_UP)
    if return_rec_base > 0:
        entry_lines.append(
            {
                "account": input_vat_account(pr.company),
                "debit": Decimal("0"),
                "credit": return_rec_base,
            }
        )
    # غير القابلة للاسترداد داخل removed_total أصلًا (طبقة شاملة)؛
    # لا يُعكَس من 1200 إلا نقص طبقة قديمة لم تحملها.
    if nonrec_shortfall > 0:
        entry_lines.extend(
            _inventory_entries_lines(
                pr.company, removed_entries, nonrec_shortfall.quantize(CENT, rounding=ROUND_HALF_UP), side="credit"
            )
        )
    if is_fc:
        # فرق العملة المحقق: القيمة الدفترية للذمة مقابل المخزون
        # والضريبة المزالين بسعر الفاتورة الأصلي.
        fx_diff = (
            ap_debit
            + wht_return_base
            - removed_total
            - service_return_base
            - nonrec_shortfall
            - return_rec_base
            - std_diff
            - variance_diff
        ).quantize(CENT)
        # نصيب إعادة التقييم من الفرق = ما خرجت به الذمة فوق/دون قيمتها
        # بسعر الفاتورة الأصلي. هذا النصيب يقفل 4720/5720 (ربح/خسارة
        # غير محققة سابقة على الذمة) — وتركه كله على 4710/5710 كان يُبقي
        # نصيب الجزء المرتجع معلّقًا في 4720/5720 للأبد (٢٠٠ في السيناريو)
        # ويحوّل ربحًا غير محقق إلى محقق.
        return_owed_base = (return_owed_fc * rate).quantize(CENT, rounding=ROUND_HALF_UP)
        fx_reval_share = (ap_debit - return_owed_base).quantize(CENT, rounding=ROUND_HALF_UP)
        # لا يُردّ من 4720/5720 إلا بقدر ما هو مسجَّل عليهما فعلًا لهذه
        # الفاتورة: فرق نشأ عن قيد محقَّق (5710/4710) ليس رصيدًا غير محقق
        # فيبقى محققًا.
        unrealized_pool = _invoice_unrealized_fx_balance(pr.company, invoice)
        if not unrealized_pool or (fx_reval_share > 0) != (unrealized_pool > 0):
            fx_reval_share = Decimal("0")
        elif abs(fx_reval_share) > abs(unrealized_pool):
            fx_reval_share = unrealized_pool
        if fx_reval_share:
            # عكسُ ما سُجّل على الذمة: ربح غير محقق (4720 دائن) يُردّ مدينًا،
            # وخسارة غير محققة (5720 مدين) تُردّ دائنة.
            entry_lines.append(
                {
                    "account": (
                        unrealized_fx_gain_account(pr.company)
                        if fx_reval_share < 0
                        else unrealized_fx_loss_account(pr.company)
                    ),
                    "debit": -fx_reval_share if fx_reval_share < 0 else Decimal("0"),
                    "credit": fx_reval_share if fx_reval_share > 0 else Decimal("0"),
                }
            )
        fx_diff = (fx_diff - fx_reval_share).quantize(CENT)
        if fx_diff > 0:
            entry_lines.append(
                {
                    "account": linked_account(pr.company, "realized_fx_gain_account"),
                    "debit": Decimal("0"),
                    "credit": fx_diff,
                }
            )
        elif fx_diff < 0:
            entry_lines.append(
                {
                    "account": linked_account(pr.company, "realized_fx_loss_account"),
                    "debit": -fx_diff,
                    "credit": Decimal("0"),
                }
            )
    std_diff = std_diff.quantize(CENT, rounding=ROUND_HALF_UP)
    if std_diff > 0:
        entry_lines.append({"account": price_variance_account(pr.company), "debit": Decimal("0"), "credit": std_diff})
    elif std_diff < 0:
        entry_lines.append({"account": price_variance_account(pr.company), "debit": -std_diff, "credit": Decimal("0")})
    variance_diff = variance_diff.quantize(CENT, rounding=ROUND_HALF_UP)
    if variance_diff > 0:
        entry_lines.append(
            {"account": price_variance_account(pr.company), "debit": Decimal("0"), "credit": variance_diff}
        )
    elif variance_diff < 0:
        entry_lines.append(
            {"account": price_variance_account(pr.company), "debit": -variance_diff, "credit": Decimal("0")}
        )
    # فرق سعر المرتجع المستقل عن تكلفته الدفترية فرق تكلفة (5100) —
    # لا إيراد مرتجعات (4200) ولا مصروف مرتجعات (5200): إرجاع بضاعة
    # بتكلفتها لا يولّد إيرادًا، والفرق الصغير فرق شراء يُسوّى على 5100.
    other_diff = other_diff.quantize(CENT, rounding=ROUND_HALF_UP)
    if other_diff > 0:
        entry_lines.append({"account": price_variance_account(pr.company), "debit": Decimal("0"), "credit": other_diff})
    elif other_diff < 0:
        entry_lines.append(
            {"account": price_variance_account(pr.company), "debit": -other_diff, "credit": Decimal("0")}
        )

    entry = post_journal(
        company=pr.company,
        entry_date=pr.return_date,
        description=f"مرتجع مورّد {pr.number}",
        lines=entry_lines,
        created_by=user,
        currency=invoice.currency if is_fc else None,
        # سعر القيد = القيمة الدفترية لكل وحدة أجنبية مرتجعة، حتى
        # يتسق سطر الذمة (مدين بالقيمة الدفترية) مع مبلغه الأجنبي.
        exchange_rate=(ap_debit / (totals_fc["total"] - wht_return_fc))
        if is_fc and (totals_fc["total"] - wht_return_fc) > 0
        else (rate if is_fc else None),
        branch=pr.branch,
    )
    pr.journal_entry = entry
    pr.status = PurchaseReturn.Status.POSTED
    pr.save(
        update_fields=[
            "number",
            "subtotal",
            "tax_total",
            "total",
            "journal_entry",
            "status",
            "purchase_invoice",
        ]
    )
    log_action(
        user=user,
        company=pr.company,
        action="post",
        resource_type="purchase_return",
        object_id=pr.pk,
        branch=getattr(pr, "branch", None),
        label=display_number(pr),
        details={"total": str(pr.total)},
    )
    return pr


@transaction.atomic
def _return_line_warehouse(line, company, branch):
    """المخزن الذي خرجت منه كمية بند المرتجع فعلًا.

    من حركة المرتجع الأصلية (StockMovement) — تغيير المخزن الافتراضي بعد
    ترحيل المرتجع لا يغيّر مخزنه. بلا حركة (مستند قديم): None فيحلّ
    الافتراضي كما كان.
    """
    from retail.models import StockMovement

    movement = (
        StockMovement.objects.filter(
            company=company,
            branch=branch,
            product_id=line.product_id,
            # بلا تصفية بالنوع: المرتجع المستقل يُسجَّل حاليًا بنوع البيع
            # الافتراضي للمحرك، والمصدر وحده يحدد الحركة.
            source_type="purchase_return",
            source_id=str(line.pk),
        )
        .exclude(warehouse__isnull=True)
        .order_by("id")
        .first()
    )
    return movement.warehouse if movement is not None else None


@transaction.atomic
def reverse_purchase_return(pr: PurchaseReturn, user=None, *, entry_date=None) -> PurchaseReturn:
    """عكس مرتجع مورّد: إعادة الكمية لطبقتها الأصلية وعكس قيد المرتجع.

    entry_date: تاريخ حركة العكس وقيده؛ عند غيابه يبقى السلوك القديم كما هو.
    """
    pr = _adopt_locked(pr, PurchaseReturn.objects.select_for_update().get(pk=pr.pk))
    pr._state.fields_cache.clear()
    if pr.status != PurchaseReturn.Status.POSTED:
        raise ValueError("لا يمكن عكس مرتجع غير مرحّل.")
    if not pr.journal_entry_id:
        raise ValueError("المرتجع بلا قيد.")
    # استرداد نقدي مرحّل على المرتجع: الاسترداد قبض من المورّد ما دفعه، وعكس
    # المرتجع وحده يعيد إثبات الذمة دائنة بمبلغ استُردّ فعلًا — مستحق مكرر
    # للمورّد (2000 دائن 100,000 بعد أن صفّره الاسترداد). يُعكس الاسترداد
    # أولًا، فيعود المستحق مدينًا، ثم يُعكس المرتجع.
    from procurement.models import SupplierRefund

    posted_refund = pr.refunds.filter(status=SupplierRefund.Status.POSTED).first()
    if posted_refund is not None:
        raise ValueError(
            f"المرتجع {pr.number} عليه استرداد نقدي مرحّل ({posted_refund.display_number}) — "
            "اعكس الاسترداد أولًا ثم اعكس المرتجع، وإلا عاد مستحق للمورّد بمبلغ استُردّ فعلًا."
        )
    from retail.costing import restore_stock

    entry_date = _normalize_reversal_entry_date(entry_date, pr.return_date, "المرتجع")
    # بلا تاريخ صريح: حافظ على التاريخ القديم للحركة؛ القيد يحسم افتراضيه
    # داخل reverse_journal. وبالتاريخ الصريح، الحركة والقيد يستخدمان اليوم نفسه.
    reversal_date = entry_date if entry_date is not None else clock_today()
    lines = list(
        pr.lines.select_related("product", "invoice_line", "invoice_line__goods_receipt_line__goods_receipt").all()
    )
    for line in lines:
        invoice_line = _return_invoice_line(pr, line)
        # الكمية بالوحدة الأساسية: التكلفة المسحوبة وُزّعت على الكمية
        # الأساسية وقت الترحيل، فالعكس يعيدها بنفس الأساس.
        reverse_ret_qty = line.base_quantity()
        unit_cost = line.removed_cost / reverse_ret_qty if reverse_ret_qty else Decimal("0")
        if invoice_line is not None:
            if invoice_line.goods_receipt_line_id:
                source_type, source_id = "goods_receipt_line", str(invoice_line.goods_receipt_line_id)
            else:
                source_type, source_id = "purchase_invoice_line", str(invoice_line.pk)
            restore_receipt_layers(
                company=pr.company,
                branch=pr.branch,
                product=line.product,
                quantity=reverse_ret_qty,
                unit_cost=unit_cost,
                source_type=source_type,
                source_id=source_id,
                created_by=user,
                warehouse=_grn_warehouse(invoice_line, pr.company, pr.branch),
                removed_layers=line.removed_layers,
                movement_date=reversal_date,
            )
        else:
            restore_stock(
                company=pr.company,
                branch=pr.branch,
                product=line.product,
                quantity=reverse_ret_qty,
                unit_cost=unit_cost,
                source_type="purchase_return_reversal",
                source_id=str(line.pk),
                created_by=user,
                # مخزن المرتجع نفسه من حركته، لا الافتراضي الحالي: تغيير
                # الافتراضي بعد ترحيل المرتجع كان يعيد الكمية إلى مخزن لم
                # تخرج منه، ويترك مخزنها الأصلي ناقصًا.
                warehouse=_return_line_warehouse(line, pr.company, pr.branch),
                movement_date=reversal_date,
            )
        # إعادة التتبع: التشغيلة إلى رصيدها، والسيريالات إلى متاحة.
        from retail.models import ProductBatch, ProductSerial

        tracking = line.product.tracking_mode
        if tracking == "BATCH" and line.batch_id:
            batch = ProductBatch.objects.select_for_update().get(pk=line.batch_id)
            batch.quantity += reverse_ret_qty
            batch.save(update_fields=["quantity"])
        elif tracking == "SERIAL":
            serials = list(line.serial_numbers or [])
            if serials:
                ProductSerial.objects.filter(
                    company=pr.company,
                    serial_number__in=serials,
                    status=ProductSerial.Status.RETURNED,
                ).update(status=ProductSerial.Status.AVAILABLE)
                # عكس المرتجع يعيد سجل العربية «متاحة» بعد أن كان مرتجعًا.
                from cartrade.services import restore_vehicles_on_purchase_return_reversal

                restore_vehicles_on_purchase_return_reversal(
                    company=pr.company, product=line.product, serial_numbers=serials
                )
    if entry_date is None:
        reverse_journal(pr.journal_entry, created_by=user)
    else:
        reverse_journal(pr.journal_entry, created_by=user, entry_date=entry_date)
    pr.status = PurchaseReturn.Status.REVERSED
    pr.save(update_fields=["status"])
    log_action(
        user=user,
        company=pr.company,
        action="reverse",
        resource_type="purchase_return",
        object_id=pr.pk,
        branch=getattr(pr, "branch", None),
        label=display_number(pr),
        details={"total": str(pr.total)},
    )
    return pr


# ------------------------------------------------------------ مدفوعات الموردين
def _returned_revaluation_portion(invoice, as_of_date=None) -> Decimal:
    """نصيب مرتجعات فاتورة شراء أجنبية السابقة من فروق إعادة التقييم.

    كل مرتجع مرحّل خفّض الذمة بقيمته الدفترية (مدين 2000 في قيده)،
    لا بصافيها الأصلي — الفرق بينهما هو نصيب المرتجع من فرق إعادة
    التقييم، وقد خرج مع المرتجع فلا يبقى في القيمة الدفترية للمتبقي
    ولا في معاينة إعادة التقييم التالية. مرتجع معكوس يُستبعد (حالته
    REVERSED أو قيد غير مرحّل). as_of_date اختياري: مرتجعات حتى
    ذلك التاريخ فقط.
    """
    from accounting.models import JournalEntry, JournalLine
    from django.db.models import Sum

    if invoice.currency_id is None or invoice.currency_id == invoice.company.currency_id:
        return Decimal("0")
    wht_rate = invoice.wht_rate or Decimal("0")
    returns = PurchaseReturn.objects.filter(
        company=invoice.company,
        purchase_invoice=invoice,
        status=PurchaseReturn.Status.POSTED,
        journal_entry__status=JournalEntry.Status.POSTED,
    )
    if as_of_date is not None:
        returns = returns.filter(return_date__lte=as_of_date)
    total = Decimal("0")
    for pr in returns:
        ap_debit = JournalLine.objects.filter(
            entry=pr.journal_entry, account=supplier_control_account(invoice.company)
        ).aggregate(total=Sum("debit"))["total"] or Decimal("0")
        wht_return_base = (pr.subtotal * wht_rate / Decimal("100")).quantize(CENT, rounding=ROUND_HALF_UP)
        total += (ap_debit - (pr.total - wht_return_base)).quantize(CENT, rounding=ROUND_HALF_UP)
    return total


def _returns_net_of_wht_detail(returns_qs):
    """مجموع المرتجعات المرحّلة وخصم المنبع المرتجع منها، لكل فاتورة + مورّدها.

    قيد المرتجع يخصم من 2000 صافي المرتجع بعد خصم المنبع (المرتجع يعكس
    نصيب الخصم أيضًا). فطرح إجمالي المرتجع من المستحق الفرعي كان يترك
    فرقًا بقدر خصم المنبع المرتجع: الدفتر 565 والمستحق 560.

    يُرجع (المجاميع لكل فاتورة، خصم المنبع لكل فاتورة، مورّد كل فاتورة) —
    الخريطة الأخيرة تسمح بتجميع نتائج استعلام واحد على مستوى الشركة
    بحسب المورّد في `_purchase_carrying_prefetch`.
    """
    totals = {}
    wht = {}
    supplier_of = {}
    for row in returns_qs.values(
        "purchase_invoice_id", "subtotal", "total", "purchase_invoice__wht_rate", "supplier_id"
    ):
        invoice_id = row["purchase_invoice_id"]
        supplier_of[invoice_id] = row["supplier_id"]
        totals[invoice_id] = totals.get(invoice_id, Decimal("0")) + (row["total"] or Decimal("0"))
        rate = row["purchase_invoice__wht_rate"] or Decimal("0")
        if rate > 0:
            share = ((row["subtotal"] or Decimal("0")) * rate / Decimal("100")).quantize(CENT, rounding=ROUND_HALF_UP)
            wht[invoice_id] = wht.get(invoice_id, Decimal("0")) + share
    return totals, wht, supplier_of


def _returns_net_of_wht(returns_qs):
    """مجموع المرتجعات المرحّلة وخصم المنبع المرتجع منها، لكل فاتورة.

    قيد المرتجع يخصم من 2000 صافي المرتجع بعد خصم المنبع (المرتجع يعكس
    نصيب الخصم أيضًا). فطرح إجمالي المرتجع من المستحق الفرعي كان يترك
    فرقًا بقدر خصم المنبع المرتجع: الدفتر 565 والمستحق 560.
    """
    totals, wht, _supplier_of = _returns_net_of_wht_detail(returns_qs)
    return totals, wht


def _invoice_active_as_of_q(model, as_of_date):
    """فواتير شراء فعّالة حتى تاريخ: المرحّلة الآن أو المعكوسة التي عُكست بعده.

    مرآة قاعدة أعمار المبيعات: كشف تاريخ يسبق عكس الفاتورة يجب أن يُظهرها.
    """
    if as_of_date is None:
        return Q(status=model.Status.POSTED)
    return Q(status=model.Status.POSTED) | Q(
        status=model.Status.REVERSED, journal_entry__reversals__entry_date__gt=as_of_date
    )


def _payment_entry(payment):
    """قيد حركة سداد المورّد (None إن كانت بلا حركة أو بلا قيد)."""
    txn = payment.treasury_transaction if payment.treasury_transaction_id else None
    return txn.journal_entry if txn is not None and txn.journal_entry_id else None


def _documents_active_as_of(rows, as_of_date, entry_of, reversed_status):
    """مستندات سداد فعّالة حتى تاريخ — بالحركة المؤرخة لا بالحالة الجارية.

    خدمة العكس تنقل حالة المستند إلى REVERSED وتعكس قيده بتاريخ. تقرير
    تاريخ يسبق ذلك التاريخ يجب أن يظل يرى السداد: فلتر `status=POSTED`
    كان يُسقطه فيظهر مستحق المورّد أكبر من حقيقته في ذلك اليوم، والفائض
    (السداد الزائد) صفرًا. نفس قاعدة `_invoice_active_as_of_q`، لكن
    بالتاريخ نفسه لأن الحالة وحدها لا تحمل متى وقع العكس.
    """
    if as_of_date is None:
        return [row for row in rows if row.status != reversed_status]
    flips = journal_reversal_flips([getattr(entry_of(row), "pk", None) for row in rows])
    active = []
    for row in rows:
        entry = entry_of(row)
        if row.status == reversed_status and entry is None:
            # عكس بلا قيد مرتبط: لا تاريخ له، فيُعامل كملغًى (سلوك الفلتر القديم).
            continue
        if entry_active_as_of(
            getattr(entry, "pk", None),
            flips,
            as_of_date,
            entry_status=getattr(entry, "status", None),
        ):
            active.append(row)
    return active


def landed_docs_as_of(company, *, supplier=None, branch=None, as_of_date=None):
    """مستندات التكاليف الإضافية الفعّالة حتى تاريخ — قائمة مرتبة.

    بند ١٨٢ (التكاليف): مستند عُكس لاحقًا كان يسقط من كل التواريخ
    (`status=POSTED`)، فيختفي التزامه من تقرير يسبق العكس. فعّال حتى
    تاريخ عكس قيده ثم يسقط — نفس قاعدة المرتجعات والإيصالات.
    """
    from django.db.models import Q

    from procurement.models import LandedCostDocument

    qs = LandedCostDocument.objects.filter(company=company, **({"supplier": supplier} if supplier else {}))
    if branch is not None:
        qs = qs.filter(branch=branch)
    if as_of_date is None:
        return list(
            qs.filter(status=LandedCostDocument.Status.POSTED)
            .filter(effective_linked_journal_q("journal_entry"))
            .order_by("document_date", "id")
        )
    candidates = list(
        qs.filter(
            status__in=(LandedCostDocument.Status.POSTED, LandedCostDocument.Status.REVERSED),
            document_date__lte=as_of_date,
        )
        .filter(Q(journal_entry__isnull=True) | Q(journal_entry__status__in=EFFECTIVE_STATUSES))
        .select_related("journal_entry")
        .order_by("document_date", "id")
    )
    flips = journal_reversal_flips([doc.journal_entry_id for doc in candidates])
    return [
        doc
        for doc in candidates
        if entry_active_as_of(
            doc.journal_entry_id,
            flips,
            as_of_date,
            entry_status=doc.journal_entry.status if doc.journal_entry_id else None,
        )
    ]


def advance_consumptions_active_as_of(consumption_qs, as_of_date):
    """صفوف استهلاك مقدمات المورّدين الفعّالة حتى تاريخ — قائمة مرتبة.

    بند ١٨٢: صف عُكس لاحقًا كان يُستبعد من كل التواريخ (`reversed=False`)،
    فيختفي من كشف مورّد تاريخي يسبق العكس. فعّال حتى تاريخ عكس قيده ثم
    يسقط — نفس قاعدة المرتجعات والإيصالات.
    """
    from django.db.models import Q

    if as_of_date is None:
        return list(
            consumption_qs.filter(reversed=False)
            .filter(effective_linked_journal_q("journal_entry"))
            .order_by("consumption_date", "id")
        )
    candidates = list(
        consumption_qs.filter(consumption_date__lte=as_of_date)
        .filter(Q(journal_entry__isnull=True) | Q(journal_entry__status__in=EFFECTIVE_STATUSES))
        .select_related("journal_entry")
        .order_by("consumption_date", "id")
    )
    flips = journal_reversal_flips([row.journal_entry_id for row in candidates])
    return [
        row
        for row in candidates
        if entry_active_as_of(
            row.journal_entry_id,
            flips,
            as_of_date,
            entry_status=row.journal_entry.status if row.journal_entry_id else None,
        )
    ]


def _advance_consumption_as_of(consumption_qs, as_of_date):
    """استهلاك مقدمات الموردين الفعّال حتى تاريخ — {invoice_id: مبلغ}.

    بند ١٨٢: استهلاك عُكس لاحقًا كان يُستبعد من كل التواريخ (`reversed=False`)،
    فتُعاد فاتورة المورّد مفتوحة في تقرير تاريخي يسبق العكس. فعّال حتى
    تاريخ العكس ثم يسقط — نفس قاعدة المرتجعات والإيصالات.
    """
    from collections import defaultdict

    out = defaultdict(Decimal)
    for row in advance_consumptions_active_as_of(consumption_qs, as_of_date):
        out[row.invoice_id] += row.settled_base if row.settled_base is not None else row.amount
    return out


def _payment_pool_remainders(payment_ids):
    """نقد كل دفعة متبقٍ لسداد ما لم يُخصَّص صراحةً: المبلغ − التخصيصات − السلفة.

    الدفعة المخصَّصة جزئيًا كانت تُستبعد من تجمّع المدفوعات كليًا، فباقيها
    غير المخصَّص (الرصيد الافتتاحي غالبًا) لا يُستهلك ويبقى في شريحة
    الأعمار بينما 2000 في الدفتر مصفَّر. ويُستثنى ما سُجِّل سلفةً لأنه خرج
    من الذمة إلى 1190 بقيده، وإلا استُهلك مرتين.
    """
    from django.db.models import Sum

    ids = list(payment_ids)
    if not ids:
        return []
    allocated = {
        row["payment_id"]: row["total"] or Decimal("0")
        for row in PaymentAllocation.objects.filter(payment_id__in=ids)
        .values("payment_id")
        .annotate(total=Sum("amount"))
    }
    advanced = {
        row["source_payment_id"]: row["total"] or Decimal("0")
        for row in SupplierAdvance.objects.filter(source_payment_id__in=ids)
        .exclude(status=SupplierAdvance.Status.REVERSED)
        .values("source_payment_id")
        .annotate(total=Sum("amount"))
    }
    rows = []
    for pay in SupplierPayment.objects.filter(pk__in=ids).values("pk", "supplier_id", "amount"):
        remainder = (
            (pay["amount"] or Decimal("0"))
            - allocated.get(pay["pk"], Decimal("0"))
            - advanced.get(pay["pk"], Decimal("0"))
        )
        rows.append((pay["pk"], pay["supplier_id"], remainder if remainder > 0 else Decimal("0")))
    return rows


def _invoice_carrying_remaining(company, supplier, as_of_date=None, branch=None, opening_balance=None, prefetched=None):
    """المتبقي بالقيمة الدفترية لكل فاتورة شراء مرحّلة لمورّد.

    فاتورة أجنبية أُعيد تقييمها: المستحق الأصلي + الفرق التراكمي
    مطروحًا منه نصيب التسويات السابقة من الفرق — فالفرق المحقق عند
    السداد لا يبقى في المتبقي. {invoice_id: (owed_carrying, remaining_carrying)}.
    as_of_date اختياري: فواتير ومرتجعات ومدفوعات وإعادة تقييم حتى
    ذلك التاريخ فقط (لتقارير الأعمار حتى تاريخ).
    prefetched اختياري: بيانات `_purchase_carrying_prefetch` لكل
    المورّدين — نفس الحساب بلا استعلام لكل مورّد (تقرير الأعمار).
    """
    from django.db.models import F, Sum
    from django.db.models.functions import Coalesce

    if prefetched is not None:
        return _carrying_from_parts(
            company,
            supplier,
            posted=prefetched["posted"].get(supplier.pk, []),
            returns=prefetched["returns"].get(supplier.pk, {}),
            returns_wht=prefetched["returns_wht"].get(supplier.pk, {}),
            stored=prefetched["stored"],
            pool=prefetched["pool"].get(supplier.pk, Decimal("0")),
            landed=prefetched["landed"].get(supplier.pk, []),
            as_of_date=as_of_date,
            branch=branch,
            opening_balance=opening_balance,
        )

    posted = list(
        PurchaseInvoice.objects.filter(
            company=company,
            supplier=supplier,
            **({"branch": branch} if branch is not None else {}),
        )
        .filter(_invoice_active_as_of_q(PurchaseInvoice, as_of_date))
        .distinct()
        .order_by("invoice_date", "id")
    )
    if as_of_date is not None:
        posted = [inv for inv in posted if inv.invoice_date <= as_of_date]
    returns_qs = PurchaseReturn.objects.filter(
        company=company,
        supplier=supplier,
        purchase_invoice__isnull=False,
        **({"branch": branch} if branch is not None else {}),
    )
    if as_of_date is None:
        returns_qs = returns_qs.filter(status=PurchaseReturn.Status.POSTED).filter(
            effective_linked_journal_q("journal_entry")
        )
    else:
        # مرتجع معكوس: يخصم من فاتورته في الفترات السابقة لتاريخ عكسه
        # فقط، فلا تنتفخ أعمار تلك الفترة عن رصيد 2000 في الأستاذ.
        candidates = list(
            returns_qs.filter(status__in=(PurchaseReturn.Status.POSTED, PurchaseReturn.Status.REVERSED))
            .filter(Q(journal_entry__isnull=True) | Q(journal_entry__status__in=EFFECTIVE_STATUSES))
            .filter(return_date__lte=as_of_date)
            .select_related("journal_entry")
        )
        return_flips = journal_reversal_flips([ret.journal_entry_id for ret in candidates])
        returns_qs = PurchaseReturn.objects.filter(
            pk__in=[
                ret.pk
                for ret in candidates
                if entry_active_as_of(
                    ret.journal_entry_id,
                    return_flips,
                    as_of_date,
                    entry_status=ret.journal_entry.status if ret.journal_entry_id else None,
                )
            ]
        )
    returns, returns_wht = _returns_net_of_wht(returns_qs)
    # مدفوعات فعّالة حتى التاريخ: الدفعة المعكوسة كانت فعّالة قبل تاريخ
    # قيد عكسها، فتخصم من فواتيرها في تقرير تاريخي سابق للعكس — وإلا
    # اختلفت الأعمار عن رصيد 2000 في الأستاذ لنفس الفترة (فاتورة 10,000
    # ودفعة 4,000 عُكست في مارس: أعمار فبراير 6,000 لا 10,000). ومن تاريخ
    # العكس فصاعدًا تُستبعد. بلا as_of_date السلوك كما كان: المعكوسة
    # مستبعدة تمامًا لأنها ليست دينًا قائمًا الآن.
    payment_qs = SupplierPayment.objects.filter(
        company=company, supplier=supplier, **({"branch": branch} if branch is not None else {})
    )
    if as_of_date is None:
        active_payment_ids = set(
            payment_qs.filter(status=SupplierPayment.Status.POSTED)
            .filter(effective_linked_journal_q("treasury_transaction__journal_entry"))
            .values_list("pk", flat=True)
        )
    else:
        candidates = list(
            payment_qs.filter(status__in=(SupplierPayment.Status.POSTED, SupplierPayment.Status.REVERSED))
            .filter(
                Q(treasury_transaction__isnull=True)
                | Q(treasury_transaction__journal_entry__isnull=True)
                | Q(treasury_transaction__journal_entry__status__in=EFFECTIVE_STATUSES)
            )
            .select_related("treasury_transaction__journal_entry")
        )
        payment_flips = journal_reversal_flips(
            [p.treasury_transaction.journal_entry_id if p.treasury_transaction_id else None for p in candidates]
        )
        active_payment_ids = {
            p.pk
            for p in candidates
            if p.payment_date <= as_of_date
            and entry_active_as_of(
                p.treasury_transaction.journal_entry_id if p.treasury_transaction_id else None,
                payment_flips,
                as_of_date,
                entry_status=(
                    p.treasury_transaction.journal_entry.status
                    if p.treasury_transaction_id and p.treasury_transaction.journal_entry_id
                    else None
                ),
            )
        }
    stored_qs = PaymentAllocation.objects.filter(
        payment_id__in=active_payment_ids,
        invoice__supplier_id=supplier.pk,
        invoice__company=company,
        **({"payment__branch": branch} if branch is not None else {}),
    )
    stored = {
        row["invoice_id"]: row["total"] or Decimal("0")
        for row in stored_qs.values("invoice_id").annotate(total=Sum(Coalesce(F("settled_base"), F("amount"))))
    }
    # استهلاك الدفعات المقدمة تسوية للفاتورة كالدفع تمامًا، وإلا ظهرت
    # الفاتورة غير مسددة وسُمح بدفعها نقدًا مرة ثانية.
    consumption_qs = SupplierAdvanceConsumption.objects.filter(
        invoice__supplier_id=supplier.pk,
        invoice__company=company,
        **({"advance__branch": branch} if branch is not None else {}),
    )
    for invoice_id, amount in _advance_consumption_as_of(consumption_qs, as_of_date).items():
        stored[invoice_id] = stored.get(invoice_id, Decimal("0")) + amount
    pool = sum((row[2] for row in _payment_pool_remainders(active_payment_ids)), Decimal("0"))
    # PP-01: التكاليف الإضافية المرحّلة دائنة على 2000 لمستحقها
    # (قد يكون ناقلًا غير مورّد الفاتورة) فهي ذمة قائمة كالفاتورة:
    # تدخل المستحق والأعمار، ويستهلكها فائض تجمع الدفعات بعد
    # الفواتير FIFO بتاريخ المستند. المعكوسة/غير الفعّالة القيد
    # مستبعدة، فعكس المستند يزيلها من الذمة كما يزيلها من الدفتر.
    landed = landed_docs_as_of(company, supplier=supplier, branch=branch, as_of_date=as_of_date)
    return _carrying_from_parts(
        company,
        supplier,
        posted=posted,
        returns=returns,
        returns_wht=returns_wht,
        stored=stored,
        pool=pool,
        landed=landed,
        as_of_date=as_of_date,
        branch=branch,
        opening_balance=opening_balance,
    )


def _purchase_carrying_prefetch(company, as_of_date=None, branch=None):
    """بيانات مساعد القيمة الدفترية لكل مورّدي الشركة — استعلامات مجمّعة.

    تقرير الأعمار كان ينادي `_invoice_carrying_remaining` لكل مورّد (~٦
    استعلامات لكل واحد: فواتير، مرتجعات، مدفوعات، تخصيصات، مقدمات،
    تكاليف إضافية)؛ هنا تُحمَّل نفس البيانات مرة واحدة لكل المورّدين
    وتُمرَّر عبر `prefetched`، والحساب نفسه لا يتغيّر — نفس
    `_carrying_from_parts` يعمل على الشرائح المحمّلة (مرآة
    `retail.services._carrying_prefetch` لجانب العملاء).
    """
    from collections import defaultdict

    from django.db.models import F, Sum
    from django.db.models.functions import Coalesce

    posted = defaultdict(list)
    posted_qs = (
        PurchaseInvoice.objects.filter(company=company, **({"branch": branch} if branch is not None else {}))
        .filter(_invoice_active_as_of_q(PurchaseInvoice, as_of_date))
        .distinct()
        .order_by("invoice_date", "id")
    )
    if as_of_date is not None:
        posted_qs = posted_qs.filter(invoice_date__lte=as_of_date)
    for invoice in posted_qs:
        posted[invoice.supplier_id].append(invoice)

    returns_qs = PurchaseReturn.objects.filter(
        company=company,
        purchase_invoice__isnull=False,
        **({"branch": branch} if branch is not None else {}),
    )
    if as_of_date is None:
        returns_qs = returns_qs.filter(status=PurchaseReturn.Status.POSTED).filter(
            effective_linked_journal_q("journal_entry")
        )
    else:
        candidates = list(
            returns_qs.filter(status__in=(PurchaseReturn.Status.POSTED, PurchaseReturn.Status.REVERSED))
            .filter(Q(journal_entry__isnull=True) | Q(journal_entry__status__in=EFFECTIVE_STATUSES))
            .filter(return_date__lte=as_of_date)
            .select_related("journal_entry")
        )
        return_flips = journal_reversal_flips([ret.journal_entry_id for ret in candidates])
        returns_qs = PurchaseReturn.objects.filter(
            pk__in=[
                ret.pk
                for ret in candidates
                if entry_active_as_of(
                    ret.journal_entry_id,
                    return_flips,
                    as_of_date,
                    entry_status=ret.journal_entry.status if ret.journal_entry_id else None,
                )
            ]
        )
    totals, wht, supplier_of = _returns_net_of_wht_detail(returns_qs)
    returns = defaultdict(dict)
    returns_wht = defaultdict(dict)
    for invoice_id, amount in totals.items():
        returns[supplier_of.get(invoice_id)][invoice_id] = amount
    for invoice_id, amount in wht.items():
        returns_wht[supplier_of.get(invoice_id)][invoice_id] = amount

    # مدفوعات فعّالة حتى التاريخ — نفس قاعدة `_invoice_carrying_remaining`.
    payment_qs = SupplierPayment.objects.filter(company=company, **({"branch": branch} if branch is not None else {}))
    if as_of_date is None:
        active_payment_ids = set(
            payment_qs.filter(status=SupplierPayment.Status.POSTED)
            .filter(effective_linked_journal_q("treasury_transaction__journal_entry"))
            .values_list("pk", flat=True)
        )
    else:
        candidates = list(
            payment_qs.filter(status__in=(SupplierPayment.Status.POSTED, SupplierPayment.Status.REVERSED))
            .filter(
                Q(treasury_transaction__isnull=True)
                | Q(treasury_transaction__journal_entry__isnull=True)
                | Q(treasury_transaction__journal_entry__status__in=EFFECTIVE_STATUSES)
            )
            .select_related("treasury_transaction__journal_entry")
        )
        payment_flips = journal_reversal_flips(
            [p.treasury_transaction.journal_entry_id if p.treasury_transaction_id else None for p in candidates]
        )
        active_payment_ids = {
            p.pk
            for p in candidates
            if p.payment_date <= as_of_date
            and entry_active_as_of(
                p.treasury_transaction.journal_entry_id if p.treasury_transaction_id else None,
                payment_flips,
                as_of_date,
                entry_status=(
                    p.treasury_transaction.journal_entry.status
                    if p.treasury_transaction_id and p.treasury_transaction.journal_entry_id
                    else None
                ),
            )
        }
    # التخصيصات ومقدمات المورّدين مفتاحها رقم الفاتورة، وهو فريد على
    # مستوى الشركة، فتُجمَّع مرة واحدة بلا تصفية بالمورّد.
    stored = defaultdict(Decimal)
    stored_qs = PaymentAllocation.objects.filter(
        payment_id__in=active_payment_ids,
        invoice__company=company,
        **({"payment__branch": branch} if branch is not None else {}),
    )
    for row in stored_qs.values("invoice_id").annotate(total=Sum(Coalesce(F("settled_base"), F("amount")))):
        stored[row["invoice_id"]] += row["total"] or Decimal("0")
    consumption_qs = SupplierAdvanceConsumption.objects.filter(
        invoice__company=company,
        **({"advance__branch": branch} if branch is not None else {}),
    )
    for invoice_id, amount in _advance_consumption_as_of(consumption_qs, as_of_date).items():
        stored[invoice_id] += amount

    pool = defaultdict(Decimal)
    for _payment_id, supplier_id, remainder in _payment_pool_remainders(active_payment_ids):
        pool[supplier_id] += remainder

    landed = defaultdict(list)
    for doc in landed_docs_as_of(company, branch=branch, as_of_date=as_of_date):
        landed[doc.supplier_id].append(doc)

    return {
        "posted": posted,
        "returns": returns,
        "returns_wht": returns_wht,
        "stored": stored,
        "pool": pool,
        "landed": landed,
    }


def _carrying_from_parts(
    company,
    supplier,
    *,
    posted,
    returns,
    returns_wht,
    stored,
    pool,
    landed,
    as_of_date=None,
    branch=None,
    opening_balance=None,
):
    """حساب المتبقي بالقيمة الدفترية من شرائح محمّلة — بلا أي استعلام.

    نفس منطق `_invoice_carrying_remaining` بالحرف؛ يفصله ليعمل على
    بيانات مورّد واحد (المسار القديم) أو على شرائح مُحمّلة مسبقًا لكل
    المورّدين (`_purchase_carrying_prefetch`). الاستعلامان الوحيدان
    الممكنان هنا هما فروق إعادة تقييم الفواتير الأجنبية، ولا يُنفَّذان
    إلا لفاتورة أجنبية.
    """
    from currency.services import _cumulative_invoice_difference

    opening = opening_balance if opening_balance is not None else (supplier.opening_balance or Decimal("0"))
    # الرصيد الافتتاحي بلا فرع: لا يُستهلك في نطاق فرع واحد.
    opening_consumed = min(opening, pool) if branch is None and opening > 0 and pool > 0 else Decimal("0")
    pool -= opening_consumed
    # رصيد افتتاحي مدين (سالب) = دفعة مقدمة للمورّد: يُستهلك على
    # أقدم الفواتير أولًا قبل تجمع المدفوعات، فيطابق حالة الفاتورة
    # صافي حساب المورّد (SUP-02).
    advance = -opening if branch is None and opening < 0 else Decimal("0")
    advance_initial = advance
    result = {}
    for inv in posted:
        owed_orig = (
            inv.total
            - (inv.wht_amount or Decimal("0"))
            - returns.get(inv.pk, Decimal("0"))
            + returns_wht.get(inv.pk, Decimal("0"))
        ).quantize(CENT, rounding=ROUND_HALF_UP)
        settled = stored.get(inv.pk, Decimal("0"))
        if owed_orig > settled and advance > 0:
            take = min(owed_orig - settled, advance)
            advance -= take
            settled += take
        unsettled_orig = owed_orig - settled
        cumulative = Decimal("0")
        if inv.currency_id and inv.currency_id != company.currency_id:
            cumulative = _cumulative_invoice_difference("PURCHASE", inv.pk, as_of_date=as_of_date)
        settled_portion = Decimal("0")
        returned_portion = Decimal("0")
        if inv.currency_id and inv.currency_id != company.currency_id:
            from currency.services import _settled_revaluation_portion

            settled_portion = _settled_revaluation_portion("PURCHASE", inv.pk, as_of_date=as_of_date)
            returned_portion = _returned_revaluation_portion(inv, as_of_date=as_of_date)
        # التجمع نقد مدفوع فعلًا، وقيدُه خفّض 2000 بكامل النقد؛ فيُوزَّع
        # على القيمة الدفترية غير المسددة لا على الأصلي. توزيع فرق
        # إعادة التقييم تناسبيًا بعد خصم النقد كاملًا من الأصلي كان
        # يخصم نصيب الدفعة من الفرق مرتين (مرآة جانب العملاء).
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
    # PP-01: التكاليف الإضافية المرحّلة دائنة على 2000 لمستحقها
    # (قد يكون ناقلًا غير مورّد الفاتورة) فهي ذمة قائمة كالفاتورة:
    # تدخل المستحق والأعمار، ويستهلكها فائض تجمع الدفعات بعد
    # الفواتير FIFO بتاريخ المستند. المعكوسة/غير الفعّالة القيد
    # مستبعدة، فعكس المستند يزيلها من الذمة كما يزيلها من الدفتر.
    landed_remaining = []
    for doc in landed:
        remaining = doc.total_amount or Decimal("0")
        if remaining > 0 and pool > 0:
            take = min(remaining, pool)
            remaining -= take
            pool -= take
        if remaining > 0:
            landed_remaining.append(
                {
                    "supplier_id": supplier.pk,
                    "document_date": doc.document_date,
                    "number": doc.number,
                    "remaining": remaining.quantize(CENT, rounding=ROUND_HALF_UP),
                }
            )
    result["_landed_remaining"] = landed_remaining
    # المستهلك من المقدم يُسجَّل سالبًا: المستحق = الافتتاحي − المستهلك + المتبقي،
    # فيعود المقدم المستهلك إلى الصافي.
    opening_consumed -= advance_initial - advance
    result["_opening_consumed"] = opening_consumed
    return result


def supplier_outstanding(company, supplier) -> Decimal:
    """الرصيد المستحق لمورّد: افتتاحي + فواتير مرحّلة − مرتجعات مرحّلة − مدفوعات.

    يضم الرصيد الافتتاحي مثل جانب العملاء تمامًا (كان مستثنًى خطأً،
    فكان حارس الدفع يرفض سدادًا مشروعًا مقابل الرصيد الافتتاحي).
    """
    # المستحق = الافتتاحي + مجموع المتبقي بالقيمة الدفترية لكل فاتورة
    # (أصلي + فروق إعادة تقييم غير محققة) — فيطابق رصيد 2000 في الدفتر.
    # مرتجعات بلا فاتورة مربوطة تخصم من أول فاتورة مفتوحة ضمن المتبقي.
    from django.db.models import Sum

    unlinked_returns = PurchaseReturn.objects.filter(
        company=company, supplier=supplier, status=PurchaseReturn.Status.POSTED, purchase_invoice__isnull=True
    ).filter(effective_linked_journal_q("journal_entry")).aggregate(total=Sum("total"))["total"] or Decimal("0")
    carrying = _invoice_carrying_remaining(company, supplier)
    opening_consumed = carrying.pop("_opening_consumed", Decimal("0"))
    landed_remaining = carrying.pop("_landed_remaining", [])
    remaining = sum((rem for _owed, rem, _orig in carrying.values()), Decimal("0"))
    remaining += sum((row["remaining"] for row in landed_remaining), Decimal("0"))
    # استرداد نقدي من مورّد مرحّل: قيده دائن 2000 (قبض مقابل الموردين)،
    # فهو يعكس الرصيد المدين الذي فتحه المرتجع. بلا إضافته هنا يبقى
    # المستحق الفرعي على رصيد المرتجع المدين بينما الدفتر صفّره.
    from procurement.models import SupplierRefund

    refunds = SupplierRefund.objects.filter(
        company=company,
        supplier=supplier,
        status=SupplierRefund.Status.POSTED,
    ).filter(effective_linked_journal_q("treasury_transaction__journal_entry")).aggregate(total=Sum("amount"))[
        "total"
    ] or Decimal("0")
    # شحنات الاستيراد المستلمة: قيد الاستلام يفتح 2000 دائنًا بقيمة البضاعة،
    # والشحنة ليست فاتورة شراء فلا تدخل `remaining` أعلاه — فكان المستحق
    # صفرًا والدفتر دائنًا بمئة ألف. تُقرأ من مستند الشحنة نفسه.
    from foreigntrade.services import shipment_supplier_liabilities

    shipments_remaining = sum(
        (row["remaining"] for row in shipment_supplier_liabilities(company) if row["supplier_id"] == supplier.pk),
        Decimal("0"),
    )
    # مقاصة مبادلة عربية (بند ٥٤): مدين 2000 / دائن 1100 بلا دفعة مورّد،
    # فلا يراها حساب الفواتير — تُخصم ليطابق مستحق المورّد رصيد 2000.
    from cartrade.services import tradein_supplier_offsets

    return (
        supplier.opening_balance
        - opening_consumed
        + remaining
        - unlinked_returns
        + refunds
        + shipments_remaining
        - tradein_supplier_offsets(company, supplier)
    ).quantize(CENT, rounding=ROUND_HALF_UP)


# ---------------------------------------------------------------------------
# حالة سداد فواتير الشراء — للعرض فقط (لا تغيّر أي ترحيل).
#
# حقيقة الربط: مدفوعات المورّد (SupplierPayment) على مستوى المورّد بلا
# ربط بفاتورة؛ والمرتجعات مربوطة بالفاتورة (PurchaseReturn.purchase_invoice).
# لذلك تُخصَّص مدفوعات المورّد بتسلسل الأقدم أولًا (FIFO) على فواتيره
# المرحّلة المفتوحة — للعرض فقط، ولا يغيّر التخصيص أي ترحيل.
# والمدفوعات تستهلك أولًا الرصيد الافتتاحي (أقدم دين)، مثل جانب العملاء
# تمامًا — بعد إصلاح supplier_outstanding ليشمل الافتتاحي.
# فاتورة معكوسة حالتها معكوسة ومغلقة، لا "غير مسددة".
# ---------------------------------------------------------------------------

PAYMENT_STATUS_PAID = "paid"
PAYMENT_STATUS_PARTIAL = "partial"
PAYMENT_STATUS_UNPAID = "unpaid"
PAYMENT_STATUS_REVERSED = "reversed"
PAYMENT_STATUS_RETURNED = "returned"


def _purchase_payment_map_parts(company, supplier_id, as_of_date=None, branch=None, prefetched=None):
    """شرائح خريطة سداد فواتير الشراء لمورّد واحد — بلا استعلامات إن حُمّلت.

    `purchase_invoice_payment_map` تعيد بناء نفس الشرائح لكل مورّد
    (~٧ استعلامات لكل واحد)؛ تقرير الأعمار يناديها بكل فواتير الشركة،
    فتُحمَّل الشرائح مرة واحدة عبر `_purchase_payment_map_prefetch`
    وتُقرأ من هنا بلا استعلام — والحساب نفسه لا يتغيّر.
    """
    if prefetched is not None:
        return {
            "posted": prefetched["posted"].get(supplier_id, []),
            "returns": prefetched["returns"].get(supplier_id, {}),
            "returns_wht": prefetched["returns_wht"].get(supplier_id, {}),
            "pool": prefetched["pool"].get(supplier_id, Decimal("0")),
            "stored": prefetched["stored"].get(supplier_id, {}),
            "explicit": prefetched["explicit"].get(supplier_id, {}),
            "opening": prefetched["opening"].get(supplier_id, Decimal("0")),
            "carrying": prefetched["carrying"].get(supplier_id, {}),
            "pool_returns": prefetched["pool_returns"].get(supplier_id, Decimal("0")),
            "allocated": {},
        }

    from django.db.models import Sum

    posted_qs = (
        PurchaseInvoice.objects.filter(company=company, supplier_id=supplier_id)
        .filter(_invoice_active_as_of_q(PurchaseInvoice, as_of_date))
        .order_by("invoice_date", "id")
    )
    if as_of_date is not None:
        posted_qs = posted_qs.filter(invoice_date__lte=as_of_date)
    if branch is not None:
        posted_qs = posted_qs.filter(branch=branch)
    posted = list(posted_qs)
    # مرتجعات مرحّلة مربوطة بفاتورة تخفّض المستحق عليها.
    returns_qs = PurchaseReturn.objects.filter(
        company=company,
        supplier_id=supplier_id,
        status=PurchaseReturn.Status.POSTED,
        purchase_invoice__isnull=False,
    ).filter(effective_linked_journal_q("journal_entry"))
    if as_of_date is not None:
        returns_qs = returns_qs.filter(return_date__lte=as_of_date)
    if branch is not None:
        returns_qs = returns_qs.filter(branch=branch)
    returns, returns_wht = _returns_net_of_wht(returns_qs)
    # مجمع مدفوعات المورّد (بلا ربط بفاتورة) — يُخصَّص FIFO.
    # المدفوعات تستهلك أولًا الرصيد الافتتاحي (أقدم دين)، مثل جانب
    # العملاء تمامًا — بعد إصلاح supplier_outstanding ليشمله.
    # الدفعات ذات التخصيصات المخزَّنة مستثناة من التجمع (مجموع
    # تخصيصاتها يساوي مبلغها تمامًا)، فلا تُحسب مرتين.
    allocated_qs = PaymentAllocation.objects.filter(
        payment__company=company,
        payment__supplier_id=supplier_id,
    )
    if as_of_date is not None:
        allocated_qs = allocated_qs.filter(payment__payment_date__lte=as_of_date)
    if branch is not None:
        allocated_qs = allocated_qs.filter(payment__branch=branch)
    allocated_payment_ids = set(allocated_qs.values_list("payment_id", flat=True))
    pool_qs = (
        SupplierPayment.objects.filter(company=company, supplier_id=supplier_id)
        .exclude(pk__in=allocated_payment_ids)
        .select_related("treasury_transaction__journal_entry")
    )
    if as_of_date is None:
        pool_qs = pool_qs.filter(status=SupplierPayment.Status.POSTED)
    else:
        # المعكوسة بعد تاريخ التقرير كانت سدادًا قائمًا فيه.
        pool_qs = pool_qs.filter(
            status__in=(SupplierPayment.Status.POSTED, SupplierPayment.Status.REVERSED),
            payment_date__lte=as_of_date,
        )
    if branch is not None:
        pool_qs = pool_qs.filter(branch=branch)
    pool_candidates = list(pool_qs)
    if as_of_date is None:
        active_pool = [p for p in pool_candidates if treasury_journal_is_effective(p.treasury_transaction)]
    else:
        active_pool = _documents_active_as_of(
            pool_candidates, as_of_date, _payment_entry, SupplierPayment.Status.REVERSED
        )
    pool = sum(
        ((p.settled_base if p.settled_base is not None else p.amount) for p in active_pool),
        Decimal("0"),
    )
    # التخصيصات المخزَّنة على فواتير محددة.
    from django.db.models import F
    from django.db.models.functions import Coalesce

    stored_base_qs = PaymentAllocation.objects.filter(
        invoice__supplier_id=supplier_id,
        invoice__company=company,
    ).select_related("payment__treasury_transaction__journal_entry")
    if as_of_date is None:
        stored_qs = stored_base_qs.filter(payment__status=SupplierPayment.Status.POSTED).filter(
            effective_linked_journal_q("payment__treasury_transaction__journal_entry")
        )
    else:
        stored_qs = stored_base_qs.filter(
            payment__status__in=(SupplierPayment.Status.POSTED, SupplierPayment.Status.REVERSED),
            payment__payment_date__lte=as_of_date,
        )
    if branch is not None:
        stored_qs = stored_qs.filter(invoice__branch=branch)
    if as_of_date is None:
        stored = {
            row["invoice_id"]: row["total"] or Decimal("0")
            for row in stored_qs.values("invoice_id").annotate(total=Sum(Coalesce(F("settled_base"), F("amount"))))
        }
    else:
        # تخصيص دفعة عُكست بعد التقرير كان قائمًا فيه: التصفية بتاريخ العكس.
        stored_rows = list(stored_qs)
        active_payment_ids = {
            p.pk
            for p in _documents_active_as_of(
                list({row.payment for row in stored_rows}), as_of_date, _payment_entry, SupplierPayment.Status.REVERSED
            )
        }
        stored = {}
        for row in stored_rows:
            if row.payment_id not in active_payment_ids:
                continue
            amount = row.settled_base if row.settled_base is not None else row.amount
            stored[row.invoice_id] = stored.get(row.invoice_id, Decimal("0")) + (amount or Decimal("0"))

    # التسويات الصريحة على فاتورة بعينها (تخصيصات مخزَّنة +
    # استهلاك دفعات مقدمة) — منها يُحسب الفائض إن خفّض مرتجع
    # لاحق المستحق تحت المسدد. مجمع FIFO مسقَّف بالمستحق فلا فائض منه.
    explicit = dict(stored)
    consumption_qs = SupplierAdvanceConsumption.objects.filter(
        effective_linked_journal_q("journal_entry"),
        invoice__supplier_id=supplier_id,
        invoice__company=company,
        reversed=False,
    )
    if as_of_date is not None:
        consumption_qs = consumption_qs.filter(consumption_date__lte=as_of_date)
    if branch is not None:
        consumption_qs = consumption_qs.filter(invoice__branch=branch)
    for row in consumption_qs.annotate(total=Sum(Coalesce(F("settled_base"), F("amount")))).values(
        "invoice_id", "total"
    ):
        explicit[row["invoice_id"]] = explicit.get(row["invoice_id"], Decimal("0")) + (row["total"] or Decimal("0"))
    opening = Decimal("0")
    supplier = Supplier.objects.filter(company=company, pk=supplier_id).first()
    if supplier is not None:
        opening = (supplier.opening_balance or Decimal("0")) if branch is None else Decimal("0")
    if opening > 0 and pool > 0:
        pool -= min(opening, pool)
    elif opening < 0:
        # مقدم افتتاحي مدين يغطي أقدم الفواتير (SUP-02).
        pool += -opening
    allocated = {}
    for inv in posted:
        owed = (
            inv.total
            - (inv.wht_amount or Decimal("0"))
            - returns.get(inv.pk, Decimal("0"))
            + returns_wht.get(inv.pk, Decimal("0"))
        ).quantize(CENT, rounding=ROUND_HALF_UP)
        paid_stored = stored.get(inv.pk, Decimal("0"))
        take = Decimal("0")
        if owed > paid_stored and pool > 0:
            take = min(owed - paid_stored, pool)
            pool -= take
        allocated[inv.pk] = (owed, paid_stored + take)
    # المتبقي بالقيمة الدفترية (بعد إعادة التقييم) لا بالأصلي:
    # فاتورة أجنبية أُعيد تقييمها يظهر متبقيها مساويًا لرصيد 2000.
    carrying = _invoice_carrying_remaining(company, supplier, as_of_date=as_of_date, branch=branch)
    # مرتجعات مرحّلة بلا فاتورة مربوطة: مجمع يُخصم FIFO من
    # متبقي فواتير المورّد — قيدها خفّض 2000، فبدون خصمها
    # هنا يبقى مجموع المتبقي أكبر من رصيد 2000.
    unlinked_qs = PurchaseReturn.objects.filter(
        company=company,
        supplier_id=supplier_id,
        status=PurchaseReturn.Status.POSTED,
        purchase_invoice__isnull=True,
    ).filter(effective_linked_journal_q("journal_entry"))
    if as_of_date is not None:
        unlinked_qs = unlinked_qs.filter(return_date__lte=as_of_date)
    if branch is not None:
        unlinked_qs = unlinked_qs.filter(branch=branch)
    pool_returns = unlinked_qs.aggregate(total=Sum("total"))["total"] or Decimal("0")

    return {
        "posted": posted,
        "returns": returns,
        "returns_wht": returns_wht,
        "pool": pool,
        "stored": stored,
        "explicit": explicit,
        "opening": opening,
        "carrying": carrying,
        "pool_returns": pool_returns,
        "allocated": allocated,
    }


def _purchase_payment_map_prefetch(company, supplier_ids, as_of_date=None, branch=None):
    """شرائح خريطة سداد فواتير الشراء لكل المورّدين — استعلامات مجمّعة.

    مرآة `retail.services._payment_map_prefetch`: نفس شرائح
    `_purchase_payment_map_parts` لكن باستعلام واحد لكل نوع بدل استعلام
    لكل مورّد. الحساب نفسه يعمل بعدها في `purchase_invoice_payment_map`
    بلا أي تغيير.
    """
    from collections import defaultdict

    from django.db.models import F, Sum
    from django.db.models.functions import Coalesce

    from partners.models import Supplier

    supplier_ids = [sid for sid in supplier_ids if sid is not None]
    posted = defaultdict(list)
    posted_qs = (
        PurchaseInvoice.objects.filter(company=company, supplier_id__in=supplier_ids)
        .filter(_invoice_active_as_of_q(PurchaseInvoice, as_of_date))
        .order_by("invoice_date", "id")
    )
    if as_of_date is not None:
        posted_qs = posted_qs.filter(invoice_date__lte=as_of_date)
    if branch is not None:
        posted_qs = posted_qs.filter(branch=branch)
    for invoice in posted_qs:
        posted[invoice.supplier_id].append(invoice)

    returns_qs = (
        PurchaseReturn.objects.filter(
            company=company,
            supplier_id__in=supplier_ids,
            status=PurchaseReturn.Status.POSTED,
            purchase_invoice__isnull=False,
        )
        .filter(effective_linked_journal_q("journal_entry"))
        .select_related("purchase_invoice")
    )
    if as_of_date is not None:
        returns_qs = returns_qs.filter(return_date__lte=as_of_date)
    if branch is not None:
        returns_qs = returns_qs.filter(branch=branch)
    totals, wht, supplier_of = _returns_net_of_wht_detail(returns_qs)
    returns = defaultdict(dict)
    returns_wht = defaultdict(dict)
    for invoice_id, amount in totals.items():
        returns[supplier_of.get(invoice_id)][invoice_id] = amount
    for invoice_id, amount in wht.items():
        returns_wht[supplier_of.get(invoice_id)][invoice_id] = amount

    # التخصيصات المخزَّنة على فواتير محددة.
    stored = defaultdict(dict)
    stored_base_qs = PaymentAllocation.objects.filter(
        invoice__company=company,
        invoice__supplier_id__in=supplier_ids,
    ).select_related("invoice", "payment__treasury_transaction__journal_entry")
    if as_of_date is None:
        stored_qs = stored_base_qs.filter(payment__status=SupplierPayment.Status.POSTED).filter(
            effective_linked_journal_q("payment__treasury_transaction__journal_entry")
        )
    else:
        # دفعة عُكست بعد تاريخ التقرير كانت قائمة فيه: التصفية بتاريخ العكس.
        stored_qs = stored_base_qs.filter(
            payment__status__in=(SupplierPayment.Status.POSTED, SupplierPayment.Status.REVERSED),
            payment__payment_date__lte=as_of_date,
        )
    if branch is not None:
        stored_qs = stored_qs.filter(invoice__branch=branch)
    if as_of_date is None:
        for row in stored_qs.values("invoice__supplier_id", "invoice_id").annotate(
            total=Sum(Coalesce(F("settled_base"), F("amount")))
        ):
            stored[row["invoice__supplier_id"]][row["invoice_id"]] = row["total"] or Decimal("0")
    else:
        stored_rows = list(stored_qs)
        active_payment_ids = {
            p.pk
            for p in _documents_active_as_of(
                list({row.payment for row in stored_rows}), as_of_date, _payment_entry, SupplierPayment.Status.REVERSED
            )
        }
        for row in stored_rows:
            if row.payment_id not in active_payment_ids:
                continue
            amount = row.settled_base if row.settled_base is not None else row.amount
            per_supplier = stored[row.invoice.supplier_id]
            per_supplier[row.invoice_id] = per_supplier.get(row.invoice_id, Decimal("0")) + (amount or Decimal("0"))

    # التسويات الصريحة = التخصيصات المخزَّنة + استهلاك الدفعات المقدمة.
    explicit = defaultdict(dict)
    for supplier_id, rows in stored.items():
        explicit[supplier_id] = dict(rows)
    consumption_qs = (
        SupplierAdvanceConsumption.objects.filter(
            effective_linked_journal_q("journal_entry"),
            invoice__company=company,
            invoice__supplier_id__in=supplier_ids,
            reversed=False,
        )
        .values("invoice__supplier_id", "invoice_id")
        .annotate(total=Sum(Coalesce(F("settled_base"), F("amount"))))
    )
    if as_of_date is not None:
        consumption_qs = consumption_qs.filter(consumption_date__lte=as_of_date)
    if branch is not None:
        consumption_qs = consumption_qs.filter(invoice__branch=branch)
    for row in consumption_qs:
        per_supplier = explicit[row["invoice__supplier_id"]]
        per_supplier[row["invoice_id"]] = per_supplier.get(row["invoice_id"], Decimal("0")) + (
            row["total"] or Decimal("0")
        )

    # مجمع المدفوعات غير المخصَّصة والقيمة الدفترية يأتيان من تحميل
    # الأعمار نفسه (نفس التعريف) — بلا استعلام إضافي.
    carrying_prefetch = _purchase_carrying_prefetch(company, as_of_date=as_of_date, branch=branch)
    suppliers = {sup.pk: sup for sup in Supplier.objects.filter(company=company, pk__in=supplier_ids)}
    opening = {}
    carrying = {}
    for supplier_id, sup in suppliers.items():
        opening[supplier_id] = (sup.opening_balance or Decimal("0")) if branch is None else Decimal("0")
        carrying[supplier_id] = _carrying_from_parts(
            company,
            sup,
            posted=carrying_prefetch["posted"].get(supplier_id, []),
            returns=carrying_prefetch["returns"].get(supplier_id, {}),
            returns_wht=carrying_prefetch["returns_wht"].get(supplier_id, {}),
            stored=carrying_prefetch["stored"],
            pool=carrying_prefetch["pool"].get(supplier_id, Decimal("0")),
            landed=carrying_prefetch["landed"].get(supplier_id, []),
            as_of_date=as_of_date,
            branch=branch,
        )

    # مرتجعات مرحّلة بلا فاتورة مربوطة — مجمع لكل مورّد.
    pool_returns = defaultdict(Decimal)
    unlinked_qs = (
        PurchaseReturn.objects.filter(
            company=company,
            supplier_id__in=supplier_ids,
            status=PurchaseReturn.Status.POSTED,
            purchase_invoice__isnull=True,
        )
        .filter(effective_linked_journal_q("journal_entry"))
        .values("supplier_id")
        .annotate(total=Sum("total"))
    )
    if as_of_date is not None:
        unlinked_qs = unlinked_qs.filter(return_date__lte=as_of_date)
    if branch is not None:
        unlinked_qs = unlinked_qs.filter(branch=branch)
    for row in unlinked_qs:
        pool_returns[row["supplier_id"]] += row["total"] or Decimal("0")

    return {
        "posted": posted,
        "returns": returns,
        "returns_wht": returns_wht,
        "pool": carrying_prefetch["pool"],
        "stored": stored,
        "explicit": explicit,
        "opening": opening,
        "carrying": carrying,
        "pool_returns": pool_returns,
    }


def _supplier_refunds_by_invoice(company, as_of_date=None, branch=None):
    """استرداد نقدي مرحّل لكل فاتورة شراء — عبر مرتجعها المربوط.

    فاتورة سُددت ثم رُدّت كليًا ثم استُردّ نقدها: المرتجع يفتح رصيدًا مدينًا
    على 2000، والاسترداد يقفله بقيد دائن. خريطة السداد تحسب الفائض
    = التخصيص الصريح − (الإجمالي − المرتجعات)، فبلا خصم الاسترداد يظهر
    «فائض سداد» وهمي وصافٍ سالب في الأعمار رغم أن المستحق والدفتر صفر
    (بند متوسط — موديول المشتريات). نفس قاعدة supplier_outstanding.
    """
    from collections import defaultdict

    from procurement.models import SupplierRefund

    qs = SupplierRefund.objects.filter(
        company=company,
        purchase_return__purchase_invoice__isnull=False,
    ).select_related("purchase_return", "treasury_transaction__journal_entry")
    if as_of_date is None:
        qs = qs.filter(status=SupplierRefund.Status.POSTED).filter(
            effective_linked_journal_q("treasury_transaction__journal_entry")
        )
    else:
        # الاسترداد المعكوس لاحقًا كان نقدًا قائمًا قبل عكسه: يُقرأ بتاريخ
        # حركته، لا بحالته الحالية.
        qs = qs.filter(
            status__in=(SupplierRefund.Status.POSTED, SupplierRefund.Status.REVERSED),
            refund_date__lte=as_of_date,
        )
    if branch is not None:
        qs = qs.filter(branch=branch)
    totals = defaultdict(Decimal)
    for refund in _documents_active_as_of(qs, as_of_date, _payment_entry, SupplierRefund.Status.REVERSED):
        totals[refund.purchase_return.purchase_invoice_id] += refund.amount or Decimal("0")
    return dict(totals)


def purchase_invoice_payment_map(company, invoices, as_of_date=None, branch=None, prefetched=None):
    """خريطة {معرّف الفاتورة: {payment_status, paid_amount, remaining_amount, excess_amount}}.

    تُحسب لكل مورّد مرة واحدة: كل فواتيره المرحّلة (لاكتمال التخصيص
    عبر الصفحات)، ومدفوعاته، ومرتجعاته — فلا استعلامات N+1.
    as_of_date اختياري: فواتير ومرتجعات ومدفوعات (مخصصة ومجمعة)
    وإعادة تقييم حتى ذلك التاريخ فقط، فلا تتسرب تسويات لاحقة إلى
    معاينة تاريخية (إعادة تقييم عملة مثلًا). None = السلوك الحالي.
    """
    invoices = list(invoices)
    result = {}
    if not invoices:
        return result
    by_supplier = {}
    for inv in invoices:
        by_supplier.setdefault(inv.supplier_id, []).append(inv)
    refunds_by_invoice = _supplier_refunds_by_invoice(company, as_of_date=as_of_date, branch=branch)
    for supplier_id, requested in by_supplier.items():
        parts = _purchase_payment_map_parts(
            company, supplier_id, as_of_date=as_of_date, branch=branch, prefetched=prefetched
        )
        posted = parts["posted"]
        returns = parts["returns"]
        returns_wht = parts["returns_wht"]
        explicit = parts["explicit"]
        carrying = parts["carrying"]
        pool_returns = parts["pool_returns"]
        allocated = parts["allocated"]
        for inv in posted:
            owed_carrying, remaining_carrying = carrying.get(inv.pk, (Decimal("0"), Decimal("0"), Decimal("0")))[:2]
            if remaining_carrying > 0 and pool_returns > 0:
                take_r = min(remaining_carrying, pool_returns)
                remaining_carrying -= take_r
                pool_returns -= take_r
                owed_carrying -= take_r
            owed_orig = (
                inv.total
                - (inv.wht_amount or Decimal("0"))
                - returns.get(inv.pk, Decimal("0"))
                + returns_wht.get(inv.pk, Decimal("0"))
            ).quantize(CENT, rounding=ROUND_HALF_UP)
            # استرداد نقدي مرحّل على مرتجع هذه الفاتورة يعكس الرصيد المدين
            # الذي فتحه المرتجع، فلا يكون تخصيصًا زائدًا (بند متوسط).
            excess = max(
                explicit.get(inv.pk, Decimal("0")) - refunds_by_invoice.get(inv.pk, Decimal("0")) - owed_orig,
                Decimal("0"),
            ).quantize(CENT, rounding=ROUND_HALF_UP)
            paid_capped = min(max(owed_carrying - remaining_carrying, Decimal("0")), max(owed_carrying, Decimal("0")))
            allocated[inv.pk] = (owed_carrying, paid_capped, excess)
        # ملاحظة: _invoice_carrying_remaining يعيد أيضًا مفتاح
        # "_opening_consumed" — لا يخص فاتورة ولا يدخل allocated.
        for inv in requested:
            if inv.status == PurchaseInvoice.Status.REVERSED:
                result[inv.pk] = {
                    "payment_status": PAYMENT_STATUS_REVERSED,
                    "paid_amount": Decimal("0"),
                    "remaining_amount": Decimal("0"),
                    "excess_amount": Decimal("0"),
                }
            elif inv.status != PurchaseInvoice.Status.POSTED:
                result[inv.pk] = {
                    "payment_status": None,
                    "paid_amount": Decimal("0"),
                    "remaining_amount": Decimal("0"),
                    "excess_amount": Decimal("0"),
                }
            else:
                owed, paid, excess = allocated.get(inv.pk, (inv.total, Decimal("0"), Decimal("0")))
                remaining = (owed - paid).quantize(CENT, rounding=ROUND_HALF_UP)
                if owed <= 0:
                    status = PAYMENT_STATUS_RETURNED
                elif paid <= 0:
                    status = PAYMENT_STATUS_UNPAID
                elif paid >= owed:
                    status = PAYMENT_STATUS_PAID
                else:
                    status = PAYMENT_STATUS_PARTIAL
                result[inv.pk] = {
                    "payment_status": status,
                    "paid_amount": paid.quantize(CENT, rounding=ROUND_HALF_UP),
                    "remaining_amount": max(remaining, Decimal("0")).quantize(CENT, rounding=ROUND_HALF_UP),
                    "excess_amount": excess.quantize(CENT, rounding=ROUND_HALF_UP),
                    # شيك صادر مربوط بالفاتورة ولم يُحصَّل: الحالة تبقى «مستحق»
                    # (الشيك الصادر لا يسدد الذمة إلا عند التحصيل)، والوسم
                    # يقول إن عليها شيكًا. يُملأ أسفل الحلقة من نفس مصدر
                    # بيانات الشيكات — لا حساب موازٍ هنا.
                    "pending_cheque_amount": Decimal("0"),
                    "pending_cheques": [],
                }
    _attach_pending_issued_cheques(company, invoices, result)
    return result


# حالات الشيك الصادر التي لم تُقفل الالتزام بعد: الورقة خرجت ولم يُحصَّل
# مقابلها. المصفّى/المرتد/الملغى/الموقوف لا تدخل: الأول انتهى، والباقي لن
# يُحصَّل فلا يصح وسمه «بانتظار التحصيل».
PENDING_ISSUED_CHEQUE_STATUSES = ("PENDING", "UNDER_COLLECTION", "DUE", "PARTIAL")


def _attach_pending_issued_cheques(company, invoices, result):
    """يضع على كل فاتورة شيكاتها الصادرة غير المحصّلة والمبلغ المعلّق.

    المصدر هو `Cheque` نفسه الذي تقرأه شاشة الشيكات: المعلّق = قيمة الورقة
    ناقص ما حُصّل منها. لا يمس `payment_status` ولا `paid_amount`.
    """
    from cheques.models import Cheque

    ids = [inv.pk for inv in invoices if inv.pk]
    if not ids:
        return
    cheques = Cheque.objects.filter(
        company=company,
        kind=Cheque.Kind.ISSUED,
        related_invoice_id__in=ids,
        status__in=PENDING_ISSUED_CHEQUE_STATUSES,
    ).order_by("due_date", "pk")
    for cheque in cheques:
        pending = (cheque.amount or Decimal("0")) - (cheque.collected_amount or Decimal("0"))
        if pending <= 0:
            continue
        row = result.get(cheque.related_invoice_id)
        if row is None:
            continue
        row["pending_cheques"].append(
            {
                "id": cheque.pk,
                "number": cheque.cheque_number,
                "amount": pending.quantize(CENT, rounding=ROUND_HALF_UP),
                "due_date": cheque.due_date.isoformat() if cheque.due_date else None,
                "status": cheque.status,
            }
        )
        row["pending_cheque_amount"] = (row["pending_cheque_amount"] + pending).quantize(CENT, rounding=ROUND_HALF_UP)


def purchase_invoice_payment_for(context, invoice):
    """حالة سداد فاتورة شراء واحدة مع تخزين مؤقت لكل مورّد في سياق الطلب."""
    cache = context.setdefault("_purchase_payment_map", {})
    key = invoice.supplier_id
    if key not in cache:
        # كل فواتير المورّد لا الفاتورة المطلوبة وحدها، وإلا
        # رجعت كل فاتورة تالية لنفس المورّد أصفارًا من الذاكرة.
        siblings = list(PurchaseInvoice.objects.filter(company_id=invoice.company_id, supplier_id=key))
        cache[key] = purchase_invoice_payment_map(invoice.company, siblings or [invoice])
    return cache[key].get(
        invoice.pk,
        {
            "payment_status": None,
            "paid_amount": Decimal("0"),
            "remaining_amount": Decimal("0"),
            "excess_amount": Decimal("0"),
        },
    )


def purchase_invoice_remaining_for_allocation(company, invoice) -> Decimal:
    """المتبقي على فاتورة شراء مرحّلة قبل تخصيص دفعة جديدة عليها."""
    from django.db.models import Sum

    if invoice.status != PurchaseInvoice.Status.POSTED:
        raise ValueError(f"الفاتورة {invoice.number} ليست مرحّلة — لا تُسدَّد.")
    owed = (invoice.total - (invoice.wht_amount or Decimal("0"))).quantize(CENT, rounding=ROUND_HALF_UP)
    returns = PurchaseReturn.objects.filter(
        company=company,
        supplier=invoice.supplier,
        status=PurchaseReturn.Status.POSTED,
        purchase_invoice=invoice,
    ).filter(effective_linked_journal_q("journal_entry")).aggregate(total=Sum("total"))["total"] or Decimal("0")
    from django.db.models import F
    from django.db.models.functions import Coalesce

    stored = (
        PaymentAllocation.objects.filter(invoice=invoice, payment__status=SupplierPayment.Status.POSTED).filter(
            effective_linked_journal_q("payment__treasury_transaction__journal_entry")
        )
    ).aggregate(total=Sum(Coalesce(F("settled_base"), F("amount"))))["total"] or Decimal("0")
    consumed = SupplierAdvanceConsumption.objects.filter(
        effective_linked_journal_q("journal_entry"), invoice=invoice, reversed=False
    ).aggregate(total=Sum(Coalesce(F("settled_base"), F("amount"))))["total"] or Decimal("0")
    return (owed - returns - stored - consumed).quantize(CENT, rounding=ROUND_HALF_UP)


def _supplier_opening_left(company, supplier, as_of_date):
    """الرصيد الافتتاحي المتبقي للمورّد حتى تاريخ الدفع (بلا فرع).

    الرصيد الافتتاحي دين قديم لا يخص فرعًا، ويُستهلك من المدفوعات غير
    المخصَّصة — نفس قاعدة ``_invoice_carrying_remaining``.
    """
    from reports.services import _opening_balance_as_of

    if as_of_date is None:
        return Decimal("0")
    opening_balance = _opening_balance_as_of(company, "supplier", supplier, as_of_date)
    if opening_balance <= 0:
        return Decimal("0")
    carrying = _invoice_carrying_remaining(company, supplier, as_of_date=as_of_date, opening_balance=opening_balance)
    consumed = carrying.pop("_opening_consumed", Decimal("0"))
    left = opening_balance - consumed
    return left if left > 0 else Decimal("0")


def _validate_payment_allocations(company, branch, supplier, allocations, amount, payment_date=None, manual=False):
    """تحقق من تخصيصات دفعة مورّد — مجموعها يساوي مبلغ الدفعة تمامًا.

    manual=True: المستخدم حدّد الفواتير بنفسه، فيجوز أن يقل المجموع عن
    مبلغ الدفعة والباقي يبقى على حساب المورّد (سلفة/رصيد دائن) بدل
    توزيع FIFO صامت على فواتير لم يخترها.

    يعيد [(invoice, amount, fx)] حيث fx نتيجة settled_invoice_fx
    لفاتورة أجنبية (فرق عملة محقق) أو None. فاتورة أجنبية بلا سعر
    صرف في تاريخ الدفع وبلا amount_fc صريح: fx=None ويبقى السداد
    بالنقد كما كان — القيمة الدفترية غير قابلة للتحديد حينها.
    """
    from currency.services import settled_invoice_fx

    allocations = list(allocations or [])
    skipped = Decimal("0")
    if not allocations and manual:
        # توزيع يدوي بلا فواتير: الدفعة كلها على حساب المورّد.
        return [], skipped
    if not allocations:
        # تخصيص تلقائي FIFO: سند الدفعة بلا تخصيص صريح كان يُرحَّل بلا ربط
        # بأي فاتورة، فيظهر عمود «الفواتير المسددة» «—» وتبقى الفاتورة
        # غير مسددة في نظر المستخدم رغم أن المبلغ = إجماليها. التوزيع هنا
        # على أقدم الفواتير المرحّلة غير المسددة — نفس ترتيب أعمار الذمم.
        auto = []
        left = Decimal(str(amount))
        # الرصيد الافتتاحي أقدم دين على المورّد، فتُستهلك منه أولًا قبل أي
        # تخصيص لفاتورة — نفس قاعدة أعمار الذمم. بلا هذا السطر تُخصَّص
        # الدفعة على الفاتورة ويبقى الافتتاحي كاملًا في شريحة 90+.
        opening_left = _supplier_opening_left(company, supplier, payment_date)
        if opening_left > 0:
            left -= min(opening_left, left)
        for invoice in (
            PurchaseInvoice.objects.filter(
                company=company,
                supplier=supplier,
                branch=branch,
                status=PurchaseInvoice.Status.POSTED,
            )
            .filter(effective_linked_journal_q("journal_entry"))
            .order_by("invoice_date", "id")
        ):
            if left <= 0:
                break
            # الفاتورة الأجنبية لا تدخل التوزيع التلقائي: تسويتها تحتاج
            # سعر الصرف وفرق العملة المحقق، ومسارها المعتمد التخصيص
            # الصريح. تركها على تجمّع المدفوعات كما كان قبل التعديل.
            if invoice.currency_id and invoice.currency_id != company.currency_id:
                try:
                    skipped += max(purchase_invoice_remaining_for_allocation(company, invoice), Decimal("0"))
                except ValueError:
                    pass
                continue
            try:
                remaining = purchase_invoice_remaining_for_allocation(company, invoice)
            except ValueError:
                continue
            if remaining <= 0:
                continue
            take = min(remaining, left)
            auto.append({"invoice": invoice.pk, "amount": take})
            left -= take
        # التوزيع يستهلك الافتتاحي أولًا ثم الفواتير، وما يبقى بعدها سلفة؛
        # فلا تُسقط التخصيصات الجزئية: دفعة ٨٠٠ على مستحق ٧٠٠ تُخصَّص
        # ٧٠٠ (افتتاحي ٥٠٠ + فاتورة ٢٠٠) و١٠٠ سلفة.
        allocations = auto
        if not allocations:
            return [], skipped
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
            invoice = PurchaseInvoice.objects.get(pk=invoice_id, company=company)
        except PurchaseInvoice.DoesNotExist:
            raise ValueError("فاتورة غير موجودة في التخصيصات.")
        if invoice.supplier_id != supplier.pk:
            raise ValueError(f"الفاتورة {invoice.number} لا تخص المورّد {supplier.name}.")
        if branch is None or invoice.branch_id != branch.pk:
            raise ValueError(
                f"فرع الفاتورة {invoice.number} لا يطابق فرع الدفعة — لا تُخصَّص دفعة فرع على فاتورة فرع آخر."
            )
        remaining = purchase_invoice_remaining_for_allocation(company, invoice)
        fx = settled_invoice_fx(
            company,
            kind="PURCHASE",
            invoice=invoice,
            cash_amount=alloc_amount,
            settlement_date=payment_date,
            remaining_base_original=remaining,
            amount_fc=item.get("amount_fc"),
        )
        if fx is None and alloc_amount > remaining:
            raise ValueError(f"تخصيص {alloc_amount} على الفاتورة {invoice.number} يتجاوز متبقيها ({remaining}).")
        total += alloc_amount
        checked.append((invoice, alloc_amount, fx))
    # قاعدة واحدة للمسار اليدوي والتلقائي: مجموع التخصيصات لا يتجاوز مبلغ
    # الدفعة، والباقي يستهلك الرصيد الافتتاحي ثم يصير سلفة. المساواة
    # التامة كانت ترفض دفعة سليمة على مورّد عليه افتتاحي + فاتورة، لأن
    # الافتتاحي لا يُخزَّن تخصيصًا على فاتورة (مجموع التخصيصات ٢٠٠ ≠ ٧٠٠).
    if total > Decimal(str(amount)):
        raise ValueError(f"مجموع التخصيصات ({total}) أكبر من مبلغ الدفعة ({amount}).")
    return checked, skipped


def _validate_supplier_payment(
    company, branch, supplier, treasury_account, payment_date, amount, allocations, manual_allocations=False
):
    """تحقق مشترك لإنشاء مسودة دفعة مورّد وترحيلها: فرع/خزينة/مورّد
    من الشركة، تخصيصات سليمة، والمبلغ لا يتجاوز المستحق الحالي.
    يقفل صف المورّد (RISK-011) ويعيد (supplier, checked, settled_total)."""
    amount = Decimal(str(amount))
    if amount <= 0:
        raise ValueError("المبلغ يجب أن يكون أكبر من صفر.")
    if branch is not None and branch.company_id != company.pk:
        raise ValueError("فرع الدفعة لا يتبع هذه الشركة — اختر فرعًا من فروعها.")
    if branch is not None and treasury_account.branch_id is not None and branch.pk != treasury_account.branch_id:
        raise ValueError("فرع الدفعة لا يطابق فرع حساب الخزينة — اختر خزينة من نفس الفرع.")
    if treasury_account.company_id != company.pk:
        raise ValueError("حساب الخزينة لا يتبع هذه الشركة.")
    from partners.models import Supplier as _Supplier

    supplier = _Supplier.objects.select_for_update().get(pk=supplier.pk)
    if supplier.company_id != company.pk:
        raise ValueError("المورّد لا يتبع هذه الشركة — لا يمكن تسجيل دفعة له عليها.")
    checked_allocations, skipped_foreign = _validate_payment_allocations(
        company, branch, supplier, allocations, amount, payment_date=payment_date, manual=manual_allocations
    )
    settled_total = sum(
        (fx["settled_original_base"] if fx else alloc for _inv, alloc, fx in checked_allocations),
        Decimal("0"),
    )
    # لا حارس على مبلغ الدفعة مقابل المستحق: التجاوز يتحول سلفة عند
    # المورّد (1190) لا يُرفض — الدفعة الزيادة رصيد له عندنا، ورفضها
    # يجبر المستخدم على مستند سلفة منفصل لأجل مبلغ صغير. حارس رصيد
    # الخزينة السالب باقٍ في treasury (409 negative_treasury_confirmation_required)
    # فلا دفع أكبر من الكاش المتاح بلا تأكيد صريح.
    #
    # المبلغ غير المخصَّص على فواتير يوزَّع بالترتيب: الرصيد الافتتاحي
    # (دين قديم) ثم التكاليف الإضافية المرحّلة (ذمة بلا فاتورة) — وكلاهما
    # ليس سلفة — وما يبقى بعدها سلفة.
    allocated_total = sum((alloc for _inv, alloc, _fx in checked_allocations), Decimal("0"))
    left = max(amount - allocated_total, Decimal("0"))
    opening_left = _supplier_opening_left(company, supplier, payment_date)
    opening_take = min(opening_left, left)
    left -= opening_take
    landed_take = min(_supplier_landed_left(company, supplier, branch, payment_date), left)
    left -= landed_take
    # فاتورة أجنبية استُبعدت من التوزيع التلقائي (تسويتها بتخصيص صريح):
    # ما يغطيه تجمّع المدفوعات منها ليس سلفة.
    left = max(left - skipped_foreign, Decimal("0"))
    # دفعة بلا أي تخصيص وليست يدوية تبقى «على حساب المورّد» كما كانت:
    # التجمّع يوزّعها على الفواتير والافتتاحي والتكاليف الإضافية.
    if not checked_allocations and not manual_allocations:
        left = Decimal("0")
    return supplier, checked_allocations, settled_total, opening_take, landed_take, left


def _supplier_landed_left(company, supplier, branch, as_of_date):
    """متبقي التكاليف الإضافية المرحّلة (PP-01) على المورّد حتى تاريخ الدفع.

    ذمة بلا فاتورة: تدخل المستحق والأعمار، فيجب أن يغطيها فائض الدفعة
    قبل أن يصير سلفة — وإلا صار المتبقي سلفة وبقيت التكلفة في المستحق.
    """
    carrying = _invoice_carrying_remaining(company, supplier, as_of_date=as_of_date, branch=branch)
    landed = carrying.get("_landed_remaining", [])
    return sum((row["remaining"] for row in landed), Decimal("0"))


def record_supplier_advance_from_payment(payment, amount, *, user=None):
    """الجزء غير الموزَّع من دفعة مورّد ⇒ سلفة مستندية قابلة للاستهلاك.

    الدفعة دائنت ذمة المورّد (2000) بالمبلغ كله؛ الباقي غير الموزَّع يُعاد
    تصنيفه إلى دفعات مقدمة للموردين (مدين 1190 / دائن 2000) بلا حركة نقدية
    جديدة، فيستهلكه ترحيل فاتورة شراء قادمة بنفس مسار السلف القائم.
    """
    from accounting.services import post_journal

    amount = Decimal(str(amount)).quantize(CENT)
    if amount <= 0:
        return None
    company = payment.company
    advance_account = resolve_tree_account(company, SUPPLIER_ADVANCE_CODE, None, label="الدفعة المقدمة: ")
    number = next_number(company, "supplier_advance_counter", "SADV")
    advance = SupplierAdvance.objects.create(
        company=company,
        branch=payment.branch,
        supplier=payment.supplier,
        treasury_account=payment.treasury_account,
        ledger_account=advance_account,
        source_payment=payment,
        number=number,
        advance_date=payment.payment_date,
        amount=amount,
        notes=f"رصيد دائن من دفعة المورّد {payment.number or payment.pk}",
        created_by=user,
    )
    post_journal(
        company=company,
        entry_date=payment.payment_date,
        description=f"دفعة مقدمة للمورّد {payment.supplier.name} — {number} (من دفعة {payment.number or payment.pk})",
        lines=[
            {"account": advance_account, "debit": amount, "credit": Decimal("0")},
            {"account": supplier_control_account(company), "debit": Decimal("0"), "credit": amount},
        ],
        source_type="supplier_advance",
        source_id=str(advance.pk),
        created_by=user,
        branch=payment.branch,
    )
    log_action(
        user=user,
        company=company,
        action="create",
        resource_type="supplier_advance",
        object_id=advance.pk,
        branch=payment.branch,
        label=number,
        details={
            "amount": str(amount),
            "supplier": payment.supplier.name,
            "source_payment": payment.number or payment.pk,
        },
    )
    return advance


def purchase_invoice_settlements(invoice):
    """بماذا سُدِّدت فاتورة الشراء: شيك صادر / دفعة مورّد / استهلاك سلفة — بالرقم والتاريخ والمبلغ.

    تاريخ السداد هو تاريخ الصرف/الدفعة الفعلي لا تاريخ الفاتورة،
    والمستندات المعكوسة مستبعدة لأن أثرها المحاسبي ملغًى.
    """
    from cheques.models import Cheque

    rows = []
    allocations = list(
        PaymentAllocation.objects.filter(invoice=invoice)
        .exclude(payment__status=SupplierPayment.Status.REVERSED)
        .select_related("payment")
    )
    payment_ids = [row.payment_id for row in allocations]
    cheques = {
        cheque.clearance_payment_id: cheque for cheque in Cheque.objects.filter(clearance_payment_id__in=payment_ids)
    }
    for row in allocations:
        payment = row.payment
        cheque = cheques.get(payment.pk)
        if cheque is not None:
            # نفس سبب نظيره في retail: `cleared_at` مخزَّن UTC، و`.date()`
            # عليه يعطي تاريخ الأمس لدقيقة ما بعد منتصف الليل بالقاهرة.
            settled_on = timezone.localtime(cheque.cleared_at).date() if cheque.cleared_at else payment.payment_date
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
                "source": "payment",
                "source_id": payment.pk,
                "number": payment.number or "",
                "date": str(payment.payment_date),
                "amount": str(row.amount),
                "method": payment.treasury_account.kind.lower() if payment.treasury_account_id else "",
            }
        )
    # استهلاك الدفعة المقدمة سدادٌ كذلك (مدين 2000 / دائن 1190): كان الجدول
    # يعرض دفعة الخزينة وحدها، ففاتورة ٢٠٠٠ مسدَّدة بـ١٠٠٠ خزينة + ١٠٠٠ سلفة
    # كانت تظهر مسدَّدة بـ١٠٠٠ فقط. نفس شكل سطر الدفع بالضبط.
    consumptions = (
        SupplierAdvanceConsumption.objects.filter(invoice=invoice, reversed=False)
        .filter(effective_linked_journal_q("journal_entry"))
        .select_related("advance")
    )
    for row in consumptions:
        advance = row.advance
        rows.append(
            {
                "source": "advance",
                "source_id": advance.pk,
                "number": advance.number or "",
                "date": str(row.consumption_date),
                "amount": str(row.amount),
                "method": "",
            }
        )
    # ترتيب ثابت: التاريخ أولًا، ثم نوع السداد (السلفة تُستهلك عند الترحيل
    # قبل دفعة الخزينة في نفس اليوم)، ثم المعرّف. الترتيب بالتاريخ والمعرّف
    # وحدهما كان يعتمد على ترتيب UUID عشوائي، فكان الجدول يقلب سطرين في
    # نفس اليوم بين تشغيل وآخر.
    source_rank = {"advance": 0, "payment": 1, "cheque": 2}
    rows.sort(key=lambda row: (row["date"], source_rank.get(row["source"], 9), row["source_id"]))
    return rows


@transaction.atomic
def create_supplier_payment(
    *,
    company,
    branch,
    supplier,
    treasury_account,
    payment_date,
    amount,
    notes="",
    user=None,
    allocations=None,
    confirm_negative_treasury=None,
    draft=False,
    manual_allocations=False,
    journal_source_type=None,
    journal_source_id=None,
) -> SupplierPayment:
    """دفعة لمورّد عبر الخزينة — مرفوضة عند تجاوز المستحق.

    draft=True: تُنشأ مسودة بلا حركة خزينة ولا قيد، فتتاح فرصة
    إنشاء طلب اعتماد مالي عليها قبل التنفيذ؛ الترحيل لاحقًا بـ
    post_supplier_payment وبوابة الاعتماد مفروضة عنده. الافتراضي
    (draft=False) السلوك القائم: إنشاء وترحيل في خطوة واحدة.

    allocations اختياري: [{invoice, amount, amount_fc?}] — تخصيص
    مخزَّن على فواتير محددة (مجموعه يساوي مبلغ الدفعة)؛ بدونه تبقى
    الدفعة على مستوى المورّد وتُوزَّع FIFO للعرض فقط كما كانت،
    وبلا فرق عملة محقق لأن مزيج الفواتير غير محدد حينها.

    فاتورة أجنبية مخصصة: تُقفل الذمة (2000) بقيمتها الدفترية بعد
    إعادة التقييم، والفرق بين النقد المدفوع والقيمة الدفترية فرق
    عملة محقق (خسارة مدين 5710 / ربح دائن 4710) في القيد نفسه.
    """
    amount = Decimal(str(amount))
    supplier, checked_allocations, settled_total, _opening_take, _landed_take, _advance = _validate_supplier_payment(
        company,
        branch,
        supplier,
        treasury_account,
        payment_date,
        amount,
        allocations,
        manual_allocations=manual_allocations,
    )
    payment = SupplierPayment.objects.create(
        company=company,
        branch=branch,
        supplier=supplier,
        treasury_account=treasury_account,
        payment_date=payment_date,
        amount=amount,
        settled_base=settled_total if checked_allocations else None,
        notes=notes,
        created_by=user,
        manual_allocations=manual_allocations,
        status=SupplierPayment.Status.DRAFT,
    )
    for invoice, alloc_amount, fx in checked_allocations:
        PaymentAllocation.objects.create(
            payment=payment,
            invoice=invoice,
            amount=alloc_amount,
            amount_fc=fx["fc_settled"] if fx else None,
            settled_base=fx["settled_original_base"] if fx else None,
            carrying_settled=fx["carrying_settled"] if fx else None,
        )
    log_action(
        user=user,
        company=company,
        action="create",
        resource_type="supplier_payment",
        object_id=payment.pk,
        branch=getattr(payment, "branch", None),
        label=display_number(payment),
        details={"amount": str(amount), "supplier": supplier.name, "draft": bool(draft)},
    )
    if draft:
        return payment
    return post_supplier_payment(
        payment,
        user=user,
        confirm_negative_treasury=confirm_negative_treasury,
        journal_source_type=journal_source_type,
        journal_source_id=journal_source_id,
    )


@transaction.atomic
def post_supplier_payment(
    payment: SupplierPayment,
    user=None,
    confirm_negative_treasury=None,
    journal_source_type=None,
    journal_source_id=None,
) -> SupplierPayment:
    """ترحيل مسودة دفعة مورّد: بوابة الاعتماد أولًا (طلب مفتوح/مرفوض
    أو اعتماد لا يغطي المبلغ يرفض قبل أي حركة خزينة أو قيد)، ثم
    إعادة التحقق من المستحق والتخصيصات تحت قفل المورّد، ثم حركة
    الخزينة والقيد وتحويل الحالة إلى POSTED."""
    from approvals.models import FinancialApprovalRequest
    from approvals.services import assert_approval_gate

    payment = (
        SupplierPayment.objects.select_for_update()
        .select_related("company", "branch", "supplier", "treasury_account")
        .get(pk=payment.pk)
    )
    if payment.status == SupplierPayment.Status.POSTED:
        raise ValueError("دفعة المورّد مرحّلة بالفعل.")
    if payment.status == SupplierPayment.Status.REVERSED:
        raise ValueError("دفعة المورّد معكوسة — لا تُرحَّل.")
    # تاريخ مستقبلي كان يُدخل الخزينة اليوم بحركة مؤرخة بعدين.
    payment.payment_date = assert_not_future(payment.payment_date, label="تاريخ دفعة المورّد", today=clock_today())
    # الرقم يُمنح عند الترحيل لا عند الإنشاء.
    assert_not_before_last_numbered(
        payment.company,
        SupplierPayment,
        "payment_date",
        payment.payment_date,
        label="دفعة المورّد",
        exclude_pk=payment.pk,
    )
    assign_number(payment, "supplier_payment_counter", "SP")
    assert_approval_gate(payment, FinancialApprovalRequest.DocType.SUPPLIER_PAYMENT)
    stored_allocations = [
        {"invoice": alloc.invoice_id, "amount": alloc.amount, "amount_fc": alloc.amount_fc}
        for alloc in payment.allocations.all()
    ]
    # مسودة وُزِّعت توزيعًا يدويًا جزئيًا: الباقي يبقى على حساب المورّد عند
    # الترحيل أيضًا، فلا تُرفض مسودة سليمة لأن مجموعها أقل من المبلغ.
    manual_allocations = payment.manual_allocations
    supplier, checked_allocations, settled_total, opening_take, landed_take, advance_amount = (
        _validate_supplier_payment(
            payment.company,
            payment.branch,
            payment.supplier,
            payment.treasury_account,
            payment.payment_date,
            payment.amount,
            stored_allocations or None,
            manual_allocations=manual_allocations,
        )
    )
    counterpart_lines = None
    settled_carrying = None
    if checked_allocations:
        settled_carrying = settled_total
    if any(fx for _inv, _alloc, fx in checked_allocations):
        carrying_total = sum(
            (fx["carrying_settled"] if fx else alloc for _inv, alloc, fx in checked_allocations),
            Decimal("0"),
        )
        settled_carrying = carrying_total
        losses = sum(
            (fx["realized_signed"] for _inv, _alloc, fx in checked_allocations if fx and fx["realized_signed"] > 0),
            Decimal("0"),
        )
        gains = sum(
            (-fx["realized_signed"] for _inv, _alloc, fx in checked_allocations if fx and fx["realized_signed"] < 0),
            Decimal("0"),
        )
        counterpart_lines = [
            {"account": supplier_control_account(payment.company), "debit": carrying_total, "credit": Decimal("0")}
        ]
        if losses > 0:
            counterpart_lines.append(
                {
                    "account": linked_account(payment.company, "realized_fx_loss_account"),
                    "debit": losses,
                    "credit": Decimal("0"),
                }
            )
        if gains > 0:
            counterpart_lines.append(
                {
                    "account": linked_account(payment.company, "realized_fx_gain_account"),
                    "debit": Decimal("0"),
                    "credit": gains,
                }
            )
    txn = post_treasury_transaction(
        company=payment.company,
        treasury_account=payment.treasury_account,
        kind="PAYMENT",
        amount=payment.amount,
        transaction_date=payment.payment_date,
        counterpart_account=supplier_control_account(payment.company),
        counterpart_lines=counterpart_lines,
        description=f"دفعة للمورّد {supplier.name}",
        created_by=user,
        confirm_negative_treasury=confirm_negative_treasury,
        branch=payment.branch,
        journal_source_type=journal_source_type,
        journal_source_id=journal_source_id,
    )
    # الجزء غير المحقق الذي خرج مع هذه الدفعة يُنقل إلى المحقق: الرصيد
    # المسدد خرج من الميزانية، فلا يجوز أن يبقى فرقه في 4720/5720.
    _settled_unrealized = Decimal("0")
    for _inv, _alloc_amount, fx in checked_allocations:
        if fx and fx.get("carrying_settled") is not None and fx.get("settled_original_base") is not None:
            # التزام: زيادة القيمة الدفترية عن الأصل خسارة.
            _settled_unrealized -= fx["carrying_settled"] - fx["settled_original_base"]
    if _settled_unrealized != 0:
        from currency.services import reclassify_settled_unrealized_fx

        reclassify_settled_unrealized_fx(
            company=payment.company,
            unrealized=_settled_unrealized,
            entry_date=payment.payment_date,
            settlement_entry=txn.journal_entry,
            user=user,
            branch=payment.branch,
            label=f"دفعة {payment.number}",
        )
    for alloc, (_invoice, _alloc_amount, fx) in zip(payment.allocations.all(), checked_allocations, strict=True):
        alloc.amount_fc = fx["fc_settled"] if fx else alloc.amount_fc
        alloc.settled_base = fx["settled_original_base"] if fx else None
        alloc.carrying_settled = fx["carrying_settled"] if fx else None
        alloc.save(update_fields=["amount_fc", "settled_base", "carrying_settled"])
    payment.treasury_transaction = txn
    payment.settled_base = settled_total if checked_allocations else None
    payment.settled_carrying = settled_carrying
    payment.status = SupplierPayment.Status.POSTED
    payment.save(update_fields=["number", "treasury_transaction", "settled_base", "settled_carrying", "status"])
    # الجزء غير الموزَّع (توزيع يدوي) يصير سلفة مستندية تُستهلك في فاتورة
    # قادمة — لا رصيد دائن قاعد بلا مستند.
    # السلفة = مبلغ الدفعة − ما خُصِّص على فواتير − ما استهلك الرصيد
    # الافتتاحي − ما غطّى تكاليف إضافية − ما يغطيه تجمّع المدفوعات من
    # فاتورة أجنبية. كانت تُسجَّل في التوزيع اليدوي وحده، فتخرج دفعة آلية
    # فيها فائض بلا سلفة (رصيد دائن بلا مستند)؛ والافتتاحي والتكاليف
    # الإضافية ليستا سلفة.
    if advance_amount > 0:
        record_supplier_advance_from_payment(payment, advance_amount, user=user)
    log_action(
        user=user,
        company=payment.company,
        action="post",
        resource_type="supplier_payment",
        object_id=payment.pk,
        branch=getattr(payment, "branch", None),
        label=display_number(payment),
        details={"amount": str(payment.amount), "supplier": supplier.name},
    )
    return payment


@transaction.atomic
def _reverse_payment_advance(advance, *, user=None):
    """عكس سلفة وُلدت من دفعة مورّد: عكس قيد إعادة التصنيف 1190/2000."""
    from accounting.models import JournalEntry
    from accounting.services import reverse_journal

    entry = JournalEntry.objects.filter(
        company=advance.company,
        source_type="supplier_advance",
        source_id=str(advance.pk),
        status=JournalEntry.Status.POSTED,
    ).first()
    if entry is not None:
        reverse_journal(entry, created_by=user)
    advance.status = SupplierAdvance.Status.REVERSED
    advance.save(update_fields=["status"])
    log_action(
        user=user,
        company=advance.company,
        action="reverse",
        resource_type="supplier_advance",
        object_id=advance.pk,
        branch=getattr(advance, "branch", None),
        label=advance.number,
        details={"amount": str(advance.amount), "reason": "reversal_of_source_payment"},
    )
    return advance


def _is_cheque_clearance_payment(payment) -> bool:
    """هل هذه الدفعة صرفُ شيك صادر؟

    الشيك الصادر يُصرف عبر دفعة مورّد واحدة لكل جزء، وكل جزء يُسجَّل صفًا
    دائمًا في `ChequeClearance`. الصف يبقى بعد عكس التحصيل (سجل تاريخي)،
    و`clearance_payment_id` يحمل آخر دفعة فقط — فالفحص عليه وحده كان يترك
    الدفعات الأقدم بلا حارس.
    """
    from cheques.models import Cheque, ChequeClearance

    entry = payment.treasury_transaction.journal_entry if payment.treasury_transaction_id else None
    if entry is not None and ChequeClearance.objects.filter(journal_entry=entry).exists():
        return True
    return Cheque.objects.filter(clearance_payment_id=payment.pk).exists()


def _cheque_for_clearance_payment(payment):
    """الشيك الذي صُرف بهذه الدفعة (لرسالة التوجيه: رقم الورقة وتاريخ الجزء)."""
    from cheques.models import Cheque, ChequeClearance

    cheque = Cheque.objects.filter(clearance_payment_id=payment.pk).first()
    if cheque is not None:
        return cheque
    entry = payment.treasury_transaction.journal_entry if payment.treasury_transaction_id else None
    if entry is None:
        return None
    row = ChequeClearance.objects.filter(journal_entry=entry).select_related("cheque").first()
    return row.cheque if row is not None else None


def reverse_supplier_payment(
    payment: SupplierPayment,
    user=None,
    entry_date=None,
    allow_cheque_clearance: bool = False,
) -> SupplierPayment:
    """عكس مترابط لدفعة مورّد: الأصل محفوظ، وقيد العكس يلغي القيد
    وحركة الخزينة (reverse_journal يردّ رصيد الخزينة التشغيلي)،
    فتعود المستحقات والتخصيصات كما كانت لأن كل حسابات المستحق
    والكشف والأعمار تستبعد الدفعة ذات القيد المعكوس أصلًا.

    يُرفض العكس عند حركات لاحقة مبنية على الدفعة: شيك مصروف بها
    (يُرتَدّ الشيك أولًا)، أو فاتورة مخصصة عُكست لاحقًا، أو قيد
    مطابَق في تسوية بنكية.
    """
    payment = SupplierPayment.objects.select_for_update().get(pk=payment.pk)
    if payment.status == SupplierPayment.Status.DRAFT:
        raise ValueError("دفعة المورّد مسودة لم تُرحَّل — لا عكس لها.")
    if payment.status == SupplierPayment.Status.REVERSED:
        raise ValueError("دفعة المورّد معكوسة بالفعل — لا تُعكس مرتين.")
    txn = payment.treasury_transaction
    entry = txn.journal_entry if txn is not None else None
    if entry is None:
        raise ValueError("دفعة المورّد بلا حركة خزينة أو قيد مرتبط — لا يمكن عكسها آليًا، راجع سجل التدقيق.")
    from accounting.models import JournalEntry

    if entry.status != JournalEntry.Status.POSTED:
        raise ValueError("قيد دفعة المورّد غير مرحّل أو معكوس بالفعل — لا يمكن عكس الدفعة.")
    # الدفعة التي صرفت شيكًا لا تُعكس من شاشة دفعات الموردين: مسار الشيك هو
    # صاحب حالة الورقة (`collected_amount` والحالة وخط التحصيل)، وعكسه من هنا
    # كان يردّ البنك و٢٠٠٠ ويترك الشيك محصَّلًا بالكامل — ثلاثة أرقام تتفق
    # والورقة على غيرها. مسار الشيك يمرّ بهذه الدالة بعلم صريح
    # (`allow_cheque_clearance`) بعد أن يكتب حالة الشيك ومبلغه المحصَّل.
    if not allow_cheque_clearance and _is_cheque_clearance_payment(payment):
        cheque = _cheque_for_clearance_payment(payment)
        raise ValueError(
            f"هذه الدفعة صرفُ الشيك رقم {cheque.cheque_number if cheque else ''} — عكسها من شاشة الشيك "
            f"(عكس التحصيل) لا من شاشة دفعات الموردين. عكس الجزء المؤرخ "
            f"{payment.payment_date} بمبلغ {payment.amount} هناك يردّه على الورقة ويصحّح حالتها "
            "ومبلغها المحصَّل مع القيد والبنك."
        )
    reversed_alloc = (
        payment.allocations.select_related("invoice").exclude(invoice__status=PurchaseInvoice.Status.POSTED).first()
    )
    if reversed_alloc is not None:
        raise ValueError(
            f"الفاتورة المخصصة {reversed_alloc.invoice.number} لم تعد مرحّلة — عالج عكسها أولًا قبل عكس الدفعة."
        )
    from reconciliation.models import StatementLine, StatementMatchAllocation

    if (
        StatementLine.objects.filter(matched_entry=entry).exists()
        or StatementMatchAllocation.objects.filter(journal_entry=entry).exists()
        or entry.carried_reconciliations.exists()
    ):
        raise ValueError("قيد الدفعة مطابَق في تسوية بنكية — فكّ المطابقة أولًا قبل عكس الدفعة.")
    # السلفة المولودة من الجزء غير الموزَّع تُعكس مع الدفعة — وإلا بقيت
    # قابلة للاستهلاك بفلوس رجعت وللمورّد.
    advances = list(payment.advances.exclude(status=SupplierAdvance.Status.REVERSED))
    for advance in advances:
        consumed = advance.amount - advance.remaining_amount if hasattr(advance, "remaining_amount") else Decimal("0")
        if consumed > 0:
            raise ValueError(
                f"السلفة {advance.number} المولودة من هذه الدفعة مستخدمة — اعكس استهلاكها أولًا ثم اعكس الدفعة."
            )
    reversal = reverse_journal(entry, created_by=user, entry_date=entry_date)
    from currency.services import reverse_settled_unrealized_fx

    reverse_settled_unrealized_fx(entry, reversal, user=user)
    for advance in advances:
        _reverse_payment_advance(advance, user=user)
    payment.status = SupplierPayment.Status.REVERSED
    payment.reversal_entry = reversal
    payment.save(update_fields=["status", "reversal_entry"])
    log_action(
        user=user,
        company=payment.company,
        action="reverse",
        resource_type="supplier_payment",
        object_id=payment.pk,
        branch=getattr(payment, "branch", None),
        label=display_number(payment),
        details={"amount": str(payment.amount), "reversal_entry": reversal.number},
    )
    return payment


# ---------------------------------------------------------------------------
# الحزمة (ب): طلبات عروض أسعار الموردين (RFQ)
# ---------------------------------------------------------------------------


def rfq_comparison(rfq: SupplierRFQ) -> dict:
    """مقارنة عروض الموردين على طلب RFQ — مرتبة بالسعر ثم مدة التوريد.

    لكل بند: أفضل عرض (أرخص سعر، ثم أقصر مدة). والفائز الإجمالي:
    أقل إجمالي لعرض يغطي كل بنود الطلب (ثم أقصر مدة توريد).
    العروض المرفوضة/المسودة لا تدخل المقارنة.
    """

    lines = list(rfq.lines.select_related("product").all())
    quotes = list(
        rfq.quotes.filter(
            status__in=(SupplierQuote.Status.SENT, SupplierQuote.Status.AWARDED),
        )
        .select_related("supplier")
        .prefetch_related("lines__rfq_line")
    )
    per_line = []
    for line in lines:
        offers = []
        for quote in quotes:
            qline = next((l for l in quote.lines.all() if l.rfq_line_id == line.pk), None)
            if qline is None:
                continue
            offers.append(
                {
                    "quote_id": quote.pk,
                    "supplier_id": quote.supplier_id,
                    "supplier_name": quote.supplier.name,
                    "unit_price": str(qline.unit_price),
                    "line_total": str((qline.unit_price * line.quantity).quantize(CENT, rounding=ROUND_HALF_UP)),
                    "delivery_days": quote.delivery_days,
                    "valid_until": str(quote.valid_until) if quote.valid_until else None,
                }
            )
        offers.sort(key=lambda o: (Decimal(o["unit_price"]), o["delivery_days"]))
        per_line.append(
            {
                "rfq_line_id": line.pk,
                "product_id": line.product_id,
                "product_name": line.product.name,
                "quantity": str(line.quantity),
                "best": offers[0] if offers else None,
                "offers": offers,
            }
        )
    # الفائز الإجمالي: عرض يغطي كل البنود بأقل إجمالي.
    totals = []
    for quote in quotes:
        if len(quote.lines.all()) != len(lines):
            continue
        total = sum((l.unit_price * l.rfq_line.quantity for l in quote.lines.all()), Decimal("0")).quantize(
            CENT, rounding=ROUND_HALF_UP
        )
        totals.append(
            {
                "quote_id": quote.pk,
                "supplier_id": quote.supplier_id,
                "supplier_name": quote.supplier.name,
                "total": str(total),
                "delivery_days": quote.delivery_days,
            }
        )
    totals.sort(key=lambda t: (Decimal(t["total"]), t["delivery_days"]))
    return {
        "rfq_id": rfq.pk,
        "rfq_number": rfq.number,
        "status": rfq.status,
        "lines": per_line,
        "best_overall": totals[0] if totals else None,
        "totals": totals,
    }


def assert_rfq_in_branch(rfq, branch, label="طلب عرض الأسعار"):
    """طلب عروض فرع آخر خارج نطاق مستخدم محدود بفرع — يُرفض.

    branch=None تعني كل الفروع (مدير الشركة/صلاحية branch:all) فيمر
    الفحص كما كان. عرض المورّد فرعُه فرعُ طلبه (لا عمود فرع عليه)،
    فحارس الكتابة على الطلب المرجعي هو ما يمنع ربط عرض بطلب فرع آخر.
    """
    if branch is None or rfq is None:
        return
    if rfq.branch_id != branch.pk:
        raise ValueError(f"{label} تابع لفرع آخر خارج نطاقك.")


@transaction.atomic
def award_rfq(rfq: SupplierRFQ, *, quote_id, user=None) -> PurchaseOrder:
    """ترسية طلب RFQ على عرض فائز — ينشئ أمر شراء مسودة ببنود العرض.

    يُرفض إن لم يغطِّ العرض كل بنود الطلب، أو كان الطلب غير قابل
    للترسية (مُلغى/مرسّى بالفعل)، أو لم يكن العرض مُرسلًا من المورد
    (مسودة/مرفوض/فائز سابقًا)، أو انتهت صلاحيته.
    """
    # القفل قبل قراءة الحالة: ترسيتان متزامنتان كانتا تريان
    # SENT/QUOTED معًا فتنشئان أمرَي شراء لنفس الطلب. الصف المقفل
    # يجعل الثانية ترى AWARDED فترفض.
    rfq = SupplierRFQ.objects.select_for_update().get(pk=rfq.pk)
    if rfq.status not in (SupplierRFQ.Status.SENT, SupplierRFQ.Status.QUOTED):
        raise ValueError("لا يمكن الترسية على طلب بهذه الحالة.")
    try:
        quote = SupplierQuote.objects.select_related("supplier").get(pk=quote_id, rfq=rfq)
    except SupplierQuote.DoesNotExist:
        raise ValueError("العرض غير موجود في هذا الطلب.")
    if quote.status != SupplierQuote.Status.SENT:
        raise ValueError("لا يمكن الترسية إلا على عرض مُرسل من المورد.")
    if quote.valid_until is not None and quote.valid_until < clock_today():
        raise ValueError("انتهت صلاحية هذا العرض — لا يمكن الترسية عليه.")
    rfq_lines = list(rfq.lines.all())
    quote_lines = {l.rfq_line_id: l for l in quote.lines.all()}
    if len(quote_lines) != len(rfq_lines):
        raise ValueError("العرض لا يغطي كل بنود الطلب — أكمل أسعاره أولًا.")
    check_branch_purchase_policy(rfq.company, rfq.branch, quote.supplier)
    order = PurchaseOrder.objects.create(
        company=rfq.company,
        branch=rfq.branch,
        supplier=quote.supplier,
        rfq=rfq,
        order_date=rfq.rfq_date,
        status=PurchaseOrder.Status.DRAFT,
        notes=f"ترسية طلب عروض الأسعار {rfq.number} — {quote.supplier.name}",
        created_by=user,
    )
    from .models import PurchaseOrderLine

    for rfq_line in rfq_lines:
        qline = quote_lines[rfq_line.pk]
        PurchaseOrderLine.objects.create(
            order=order,
            product=rfq_line.product,
            quantity=rfq_line.quantity,
            unit_cost=qline.unit_price,
            tax_rate=rfq_line.product.tax_rate,
        )
    totals = compute_totals(order.lines.all())
    order.subtotal = totals["subtotal"]
    order.tax_total = totals["tax_total"]
    order.total = totals["total"]
    order.save(update_fields=["subtotal", "tax_total", "total"])
    # أمر الشراء الناتج عن الترسية: حدث إنشاء كامل كأي أمر من الواجهة.
    log_model_change(
        instance=order,
        fields=PURCHASE_ORDER_AUDIT_FIELDS,
        action="create",
        resource_type="purchase_order",
        user=user,
        company=rfq.company,
        label=display_number(order),
        details={"rfq": rfq.number, "quote": quote.pk, "supplier": quote.supplier.name},
    )
    quote.status = SupplierQuote.Status.AWARDED
    quote.save(update_fields=["status"])
    log_model_change(
        instance=quote,
        fields=SUPPLIER_QUOTE_AUDIT_FIELDS,
        action="approve",
        resource_type="supplier_quote",
        user=user,
        company=rfq.company,
        label=quote_label(quote),
        details={"rfq": rfq.number, "order": order.number, "total": str(order.total)},
    )
    # العروض المرسلة الأخرى ترفض بالترسية: تسجل واحدًا واحدًا
    # بدل تحديث جماعي صامت يغيّر حالة عروض بلا أثر.
    declined_quotes = list(
        rfq.quotes.exclude(pk=quote.pk).filter(status=SupplierQuote.Status.SENT).select_related("supplier", "rfq")
    )
    for other in declined_quotes:
        other.status = SupplierQuote.Status.DECLINED
        other.save(update_fields=["status"])
        log_model_change(
            instance=other,
            fields=SUPPLIER_QUOTE_AUDIT_FIELDS,
            action="reject",
            resource_type="supplier_quote",
            user=user,
            company=rfq.company,
            label=quote_label(other),
            details={"rfq": rfq.number, "reason": "awarded_other_quote", "awarded_quote": quote.pk},
        )
    rfq.status = SupplierRFQ.Status.AWARDED
    rfq.save(update_fields=["status"])
    log_action(
        user=user,
        company=rfq.company,
        action="approve",
        resource_type="supplier_rfq",
        object_id=rfq.pk,
        branch=getattr(rfq, "branch", None),
        label=display_number(rfq),
        details={"quote": quote.pk, "supplier": quote.supplier.name, "order": order.number, "total": str(order.total)},
    )
    return order


# ---------------------------------------------------------------------------
# سياسة شراء الفرع + إذن استلام البضاعة (GRN)
# ---------------------------------------------------------------------------

GRNI_ACCOUNT_CODE = "2020"
GRNI_ACCOUNT_NAME = "بضاعة مستلمة لم تُفوتر"


def grni_account(company):
    """حساب 2020 «بضاعة مستلمة لم تُفوتر» — يُنشأ بالاسم الافتراضي
    إن لم يوجد (نفس نمط حساب صندوق النثريات 1020)."""
    from accounting.models import ChartOfAccount

    account, _ = ChartOfAccount.objects.get_or_create(
        company=company,
        code=GRNI_ACCOUNT_CODE,
        defaults={"name_ar": GRNI_ACCOUNT_NAME, "kind": ChartOfAccount.Kind.LIABILITY},
    )
    return account


def check_branch_purchase_policy(company, branch, supplier) -> None:
    """بوابة سياسة شراء الفرع عند إنشاء أمر/فاتورة شراء.

    لا سياسة للفرع = غير مقيد. سياسة معطّلة ترفض الشراء كله في
    الفرع؛ وقائمة موردين مسموحين غير فارغة ترفض من خارجها —
    برسالة عربية واضحة في الحالتين.
    """
    if branch is None or supplier is None:
        return
    policy = (
        BranchPurchasePolicy.objects.filter(company=company, branch=branch)
        .prefetch_related("allowed_suppliers")
        .first()
    )
    if policy is None:
        return
    if not policy.purchasing_enabled:
        raise ValueError(f"الشراء معطّل في فرع {branch.name} بسياسة شراء الفرع — لا يمكن إنشاء مستند شراء له.")
    allowed_ids = {s.pk for s in policy.allowed_suppliers.all()}
    if allowed_ids and supplier.pk not in allowed_ids:
        raise ValueError(
            f"المورّد {supplier.name} غير مسموح به في فرع {branch.name} "
            "بسياسة شراء الفرع — اختر مورّدًا من المسموحين أو عدّل السياسة."
        )


@transaction.atomic
def post_goods_receipt(grn: GoodsReceiptNote, user=None) -> GoodsReceiptNote:
    """ترحيل إذن استلام: بضاعة إلى المخزون مقابل 2020 — بلا ذمم مورّد.

    الاستلام عبر محرك التكلفة (طبقات/متوسط + تشغيلة/سيريال كفاتورة
    الشراء تمامًا)، ولا يتجاوز المتبقي غير المستلم من أمر الشراء،
    ويُحدِّث كمية بنود الأمر المستلمة وحالته.
    """
    _locked_grn, locked_grls = _lock_goods_receipt(grn.pk)
    grn = _adopt_locked(grn, _locked_grn)
    if grn.status != GoodsReceiptNote.Status.DRAFT:
        raise ValueError("إذن الاستلام هذا ليس في حالة مسودة.")
    # بلا حارس ترتيب تاريخ: إذن الاستلام يتبع تسليم المورّد وقد يصل متأخرًا.
    assign_number(grn, "goods_receipt_counter", "GRN")
    order, locked_pols = _lock_purchase_order(grn.purchase_order_id)
    grn.purchase_order = order
    if order.company_id != grn.company_id or order.branch_id != grn.branch_id or order.supplier_id != grn.supplier_id:
        raise ValueError("إذن الاستلام لا يطابق شركة أمر الشراء وفرعه ومورّده.")
    if order.status not in (PurchaseOrder.Status.APPROVED, PurchaseOrder.Status.PARTIAL):
        raise ValueError("أمر الشراء المرتبط غير معتمد أو مكتمل الاستلام — لا يمكن استلام بضاعة عليه.")
    if grn.warehouse_id and grn.warehouse.branch_id != grn.branch_id:
        raise ValueError("مخزن الاستلام لا ينتمي إلى فرع إذن الاستلام.")
    lines = list(locked_grls.values())
    for line in lines:
        if line.purchase_order_line_id in locked_pols:
            line.purchase_order_line = locked_pols[line.purchase_order_line_id]
    if not lines:
        raise ValueError("إذن الاستلام بلا بنود.")
    received_by_pol = {}
    for line in lines:
        pol = line.purchase_order_line
        if pol.order_id != order.pk:
            raise ValueError(f"بند أمر الشراء المرتبط بـ {line.product.name} لا ينتمي إلى أمر هذا الإذن.")
        if pol.product_id != line.product_id:
            raise ValueError(f"بند أمر الشراء لا يخص المنتج {line.product.name}.")
        if line.received_quantity <= 0:
            raise ValueError(f"الكمية المستلمة من {line.product.name} يجب أن تكون أكبر من صفر.")
        # المقارنة كلها بالوحدة الأساسية: أمر بالكرتونة (١٠) واستلام بالقطعة
        # (١٢٠) مكتمل، و١٣٠ يتجاوز المتبقي — لا خلط بين الوحدتين.
        total_for_pol = received_by_pol.get(pol.pk, Decimal("0")) + line.base_quantity()
        received_by_pol[pol.pk] = total_for_pol
        remaining = pol.base_quantity() - pol.base_received_quantity()
        if total_for_pol > remaining:
            raise ValueError(
                f"الكمية المستلمة من {line.product.name} ({total_for_pol}) تتجاوز المتبقي من أمر الشراء ({remaining})."
            )

    inventory_value = Decimal("0")
    variance_total = Decimal("0")
    inventory_entries = []
    for line in lines:
        if line.product.is_service:
            # إذن الاستلام للبضاعة: خدمة لا تُستلم مخزنيًا ولا تدخل 1200.
            raise ValueError(
                f"بند {line.product.name} منتج خدمة — لا يُستلم بمخزون؛ أزله من إذن الاستلام وفاتورته كخدمة."
            )
        from retail.tracking import create_serials, get_or_create_batch, receive_batch

        tracking = line.product.tracking_mode
        # التشغيلة تُحلّ قبل حركة المخزون حتى تُوسم طبقة التكلفة بها
        # (تكلفة التشغيلة تُقرأ من طبقاتها لا من أقدم طبقة في المخزن).
        receipt_batch = None
        if tracking == "BATCH":
            if not (line.batch_number or "").strip():
                raise ValueError(f"المنتج {line.product.name} متتبع بالتشغيلة — أدخل رقم التشغيلة في بند إذن الاستلام.")
            receipt_batch = get_or_create_batch(
                company=grn.company,
                branch=grn.branch,
                product=line.product,
                batch_number=line.batch_number.strip(),
                expiry_date=line.expiry_date,
            )
        # المخزون والطبقات بالوحدة الأساسية: الكمية × المعامل، والتكلفة ÷ المعامل.
        received_base = line.base_quantity()
        base_cost = line.base_unit_cost()
        result = receive_stock(
            company=grn.company,
            branch=grn.branch,
            product=line.product,
            quantity=received_base,
            unit_cost=base_cost,
            source_type="goods_receipt_line",
            source_id=str(line.pk),
            created_by=user,
            warehouse=grn.warehouse,
            batch=receipt_batch,
            movement_date=grn.receipt_date,
        )
        inventory_value += result["inventory_value"]
        variance_total += result["variance"]
        if result["inventory_value"]:
            inventory_entries.append((line.product, result["inventory_value"]))
        if tracking == "BATCH":
            receive_batch(
                company=grn.company,
                branch=grn.branch,
                product=line.product,
                batch_number=line.batch_number.strip(),
                expiry_date=line.expiry_date,
                quantity=received_base,
                unit_cost=base_cost,
            )
        elif tracking == "SERIAL":
            serials = list(line.serial_numbers or [])
            if len(serials) != serial_units(line.product, received_base):
                raise ValueError(
                    f"عدد السيريالات للمنتج {line.product.name} "
                    f"({len(serials)}) لا يساوي الكمية المستلمة ({received_base})."
                )
            create_serials(company=grn.company, branch=grn.branch, product=line.product, serial_numbers=serials)
            bind_received_layers_to_serials(
                company=grn.company,
                branch=grn.branch,
                product=line.product,
                serial_numbers=serials,
                source_type="goods_receipt_line",
                source_id=str(line.pk),
                warehouse=getattr(grn, "warehouse", None),
            )

    entry_lines = list(
        ProductAccountResolver(grn.company).lines(inventory_entries, field="inventory_account", side="debit")
    )
    if variance_total > 0:
        entry_lines.append(
            {"account": price_variance_account(grn.company), "debit": variance_total, "credit": Decimal("0")}
        )
    elif variance_total < 0:
        entry_lines.append(
            {"account": price_variance_account(grn.company), "debit": Decimal("0"), "credit": -variance_total}
        )
    # الدائن 2020 لا 2000: لا ذمم مورّد قبل الفاتورة.
    grni_value = (inventory_value + variance_total).quantize(CENT, rounding=ROUND_HALF_UP)
    entry_lines.append({"account": grni_account(grn.company), "debit": Decimal("0"), "credit": grni_value})
    entry = post_journal(
        company=grn.company,
        entry_date=grn.receipt_date,
        description=f"إذن استلام بضاعة {grn.number} — أمر شراء {order.number}",
        lines=entry_lines,
        source_type="goods_receipt",
        source_id=str(grn.pk),
        created_by=user,
        branch=grn.branch,
    )
    grn.journal_entry = entry
    grn.status = GoodsReceiptNote.Status.POSTED
    grn.save(update_fields=["number", "journal_entry", "status"])
    for line in lines:
        pol = line.purchase_order_line
        # المستلم يُخزَّن بوحدة بند الأمر: ١٢٠ قطعة = ١٠ كراتين.
        pol.received_quantity += pol.to_order_unit(line.base_quantity())
        pol.save(update_fields=["received_quantity"])
    refresh_order_receipt_status(order, user=user)
    log_action(
        user=user,
        company=grn.company,
        action="post",
        resource_type="goods_receipt",
        object_id=grn.pk,
        branch=getattr(grn, "branch", None),
        label=display_number(grn),
        details={"value": str(grni_value), "purchase_order": order.number},
    )
    return grn


@transaction.atomic
def reverse_goods_receipt(grn: GoodsReceiptNote, user=None, *, entry_date=None) -> GoodsReceiptNote:
    """عكس إذن استلام: سحب البضاعة وعكس قيد 1200/2020.

    يُرفض إن فُوتر أي جزء منه بفاتورة مرحّلة — اعكس الفاتورة أولًا.
    entry_date: تاريخ حركة العكس وقيده؛ عند غيابه يبقى السلوك القديم كما هو.
    """
    # القفل الموحّد نفسه لترحيل الفاتورة: لا يقرأ العكس
    # invoiced_quantity صفرًا بينما فوترة متزامنة تُرحَّل.
    _locked_grn, locked_grls = _lock_goods_receipt(grn.pk)
    grn = _adopt_locked(grn, _locked_grn)
    if grn.status != GoodsReceiptNote.Status.POSTED:
        raise ValueError("لا يمكن عكس إذن استلام غير مرحّل.")
    if not grn.journal_entry_id:
        raise ValueError("إذن الاستلام بلا قيد.")
    entry_date = _normalize_reversal_entry_date(entry_date, grn.receipt_date, "إذن الاستلام")
    reversal_date = entry_date if entry_date is not None else clock_today()
    lines = list(locked_grls.values())
    for line in lines:
        if line.invoiced_quantity > 0:
            raise ValueError(f"فُوتر جزء من {line.product.name} المستلم بهذا الإذن — اعكس الفاتورة المرتبطة أولًا.")
    for line in lines:
        remove_receipt_layers(
            company=grn.company,
            branch=grn.branch,
            product=line.product,
            quantity=line.base_quantity(),
            unit_cost=line.base_unit_cost(),
            source_type="goods_receipt_line",
            source_id=str(line.pk),
            created_by=user,
            # مخزن الاستلام الفعلي: إذن بلا مخزن يُقرأ من حركة الاستلام
            # الأصلية قبل السقوط على الافتراضي — وإلا عكس الإذن يسحب من
            # مخزن غير مخزن الاستلام.
            warehouse=(
                grn.warehouse
                or _receipt_movement_warehouse(
                    company=grn.company,
                    branch=grn.branch,
                    product=line.product,
                    source_type="goods_receipt_line",
                    source_id=line.pk,
                )
            ),
            # يوم عكس الإذن لا تاريخ الترحيل، إلا إذا اختير تاريخ صريح.
            movement_date=reversal_date,
        )
        from retail.models import ProductBatch, ProductSerial

        tracking = line.product.tracking_mode
        if tracking == "BATCH" and (line.batch_number or "").strip():
            batch = ProductBatch.objects.filter(
                company=grn.company,
                branch=grn.branch,
                product=line.product,
                batch_number=line.batch_number.strip(),
            ).first()
            if batch is not None:
                if batch.quantity < line.base_quantity():
                    raise ValueError(f"تم صرف جزء من تشغيلة {batch.batch_number} — لا يمكن عكس إذن الاستلام.")
                batch.quantity -= line.base_quantity()
                batch.save(update_fields=["quantity"])
        elif tracking == "SERIAL":
            serials = list(line.serial_numbers or [])
            if serials:
                # مثل عكس الفاتورة: السيريال بمنتجه وفرعه، فسيريال انتقل
                # إلى فرع آخر بتحويل مخزون لا يُحذف بعكس استلام قديم.
                scope = {
                    "company": grn.company,
                    "branch": grn.branch,
                    "product": line.product,
                    "serial_number__in": serials,
                }
                rows = list(ProductSerial.objects.filter(**scope))
                not_available = [r.serial_number for r in rows if r.status != ProductSerial.Status.AVAILABLE]
                if not_available:
                    raise ValueError(f"السيريال {not_available[0]} غير متاح — لا يمكن عكس إذن الاستلام.")
                ProductSerial.objects.filter(**scope).delete()
    if entry_date is None:
        reverse_journal(grn.journal_entry, created_by=user)
    else:
        reverse_journal(grn.journal_entry, created_by=user, entry_date=entry_date)
    grn.status = GoodsReceiptNote.Status.REVERSED
    grn.save(update_fields=["status"])
    order, locked_pols = _lock_purchase_order(grn.purchase_order_id)
    grn.purchase_order = order
    for line in lines:
        pol = locked_pols.get(line.purchase_order_line_id, line.purchase_order_line)
        # كفاية قبل الطرح: عكس مزدوج أو استلام مُعدَّل كان ينزل
        # received_quantity تحت الصفر فيسمح باستلام أكثر من المطلوب.
        reversal_in_order_unit = pol.to_order_unit(line.base_quantity())
        if pol.received_quantity < reversal_in_order_unit:
            raise ValueError(
                f"المستلم على بند الأمر ({pol.received_quantity}) أقل من كمية عكس الإذن "
                f"({reversal_in_order_unit}) — راجع الاستلامات أو العكس السابق."
            )
        pol.received_quantity -= reversal_in_order_unit
        pol.save(update_fields=["received_quantity"])
    refresh_order_receipt_status(order, user=user)
    log_action(
        user=user,
        company=grn.company,
        action="reverse",
        resource_type="goods_receipt",
        object_id=grn.pk,
        branch=getattr(grn, "branch", None),
        label=display_number(grn),
        details={"purchase_order": order.number},
    )
    return grn


# ---------------------------------------------------------------------------
# دفعات مقدمة للموردين (أصل 1190)
# ---------------------------------------------------------------------------

SUPPLIER_ADVANCE_CODE = "1190"


def _supplier_advance_status(advance) -> str:
    if advance.consumed_amount <= 0:
        return SupplierAdvance.Status.OPEN
    if advance.consumed_amount >= advance.amount:
        return SupplierAdvance.Status.CONSUMED
    return SupplierAdvance.Status.PARTIALLY_CONSUMED


def supplier_advance_idempotency_payload_hash(
    *, branch, supplier, treasury_account, amount, advance_date=None, notes="", ledger_account=None
):
    """بصمة الحقول المؤثرة في الدفعة المقدمة، لمقارنة إعادة الإرسال بنفس المفتاح."""

    def _pk(value):
        return getattr(value, "pk", value)

    def _money(value):
        if value is None:
            return None
        try:
            return format(Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP), "f")
        except (InvalidOperation, TypeError, ValueError):
            # البصمة لا تستبدل تحقق الخدمة: اجعل المدخل غير الصحيح قابلاً للبصم
            # ثم دع الخدمة تعيده كخطأ طلب واضح.
            return str(value)

    day = advance_date
    if isinstance(day, str):
        day = datetime.date.fromisoformat(day)
    payload = {
        "branch": _pk(branch),
        "supplier": _pk(supplier),
        "treasury_account": _pk(treasury_account),
        "ledger_account": _pk(ledger_account),
        "amount": _money(amount),
        "advance_date": day.isoformat() if day else None,
        "notes": (notes or "").strip(),
    }
    serialized = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


@transaction.atomic
def create_supplier_advance(
    *,
    company,
    branch,
    supplier,
    treasury_account,
    amount,
    advance_date=None,
    notes="",
    user=None,
    confirm_negative_treasury=None,
    ledger_account=None,
    idempotency_key="",
) -> SupplierAdvance:
    """دفعة قبل الفاتورة: مدين 1190 / دائن الخزينة، بلا مساس بـ2000."""
    amount = Decimal(str(amount)).quantize(CENT)
    if amount <= 0:
        raise ValueError("المبلغ يجب أن يكون أكبر من صفر.")
    if branch is None or branch.company_id != company.pk:
        raise ValueError("الفرع لا ينتمي إلى هذه الشركة.")
    if treasury_account.company_id != company.pk:
        raise ValueError("حساب الخزينة لا ينتمي إلى هذه الشركة.")
    if treasury_account.branch_id is not None and branch.pk != treasury_account.branch_id:
        raise ValueError("فرع الدفعة المقدمة لا يطابق فرع حساب الخزينة — اختر خزينة من نفس الفرع.")
    supplier = Supplier.objects.select_for_update().get(pk=supplier.pk)
    if supplier.company_id != company.pk:
        raise ValueError("المورّد لا يتبع هذه الشركة — لا يمكن تسجيل دفعة مقدمة له عليها.")
    # إعادة إرسال بنفس المفتاح (ضغطة مزدوجة أو retry شبكة) لا تُنشئ دفعة ثانية
    # ولا حركة خزينة ثانية: نرجّع الدفعة القائمة إن كانت البصمة هي نفسها.
    idempotency_key = (idempotency_key or "").strip()
    idempotency_payload_hash = ""
    if idempotency_key:
        idempotency_payload_hash = supplier_advance_idempotency_payload_hash(
            branch=branch,
            supplier=supplier,
            treasury_account=treasury_account,
            amount=amount,
            advance_date=advance_date,
            notes=notes,
            ledger_account=ledger_account,
        )
        existing = SupplierAdvance.objects.filter(company=company, idempotency_key=idempotency_key).first()
        if existing is not None:
            if existing.idempotency_payload_hash != idempotency_payload_hash:
                raise ValueError("مفتاح عدم التكرار مستخدم لدفعة مقدمة ببيانات مختلفة.")
            existing._idempotent_replay = True
            return existing
    advance_date = assert_not_future(advance_date or clock_today(), label="تاريخ الدفعة المقدمة", today=clock_today())
    number = next_number(company, "supplier_advance_counter", "SADV")
    # حساب الدفعة المقدمة داخل شجرة 1190 (المختار، وإلا الجذر).
    advance_account = resolve_tree_account(company, SUPPLIER_ADVANCE_CODE, ledger_account, label="الدفعة المقدمة: ")
    txn = post_treasury_transaction(
        company=company,
        treasury_account=treasury_account,
        kind="PAYMENT",
        amount=amount,
        transaction_date=advance_date,
        description=f"دفعة مقدمة للمورّد {supplier.name} — {number}",
        counterpart_account=advance_account,
        created_by=user,
        confirm_negative_treasury=confirm_negative_treasury,
        branch=branch,
    )
    advance = SupplierAdvance.objects.create(
        company=company,
        branch=branch,
        supplier=supplier,
        treasury_account=treasury_account,
        treasury_transaction=txn,
        ledger_account=advance_account,
        number=number,
        advance_date=advance_date,
        amount=amount,
        notes=notes,
        created_by=user,
        idempotency_key=idempotency_key,
        idempotency_payload_hash=idempotency_payload_hash,
    )
    log_action(
        user=user,
        company=company,
        action="create",
        resource_type="supplier_advance",
        object_id=advance.pk,
        branch=getattr(advance, "branch", None),
        label=display_number(advance),
        details={"amount": str(amount), "supplier": supplier.name},
    )
    return advance


def _supplier_consumption_fx(invoice, amount, *, remaining_base=None):
    """المبلغ الأجنبي والقيمة الدفترية لاستهلاك مقدم على فاتورة شراء أجنبية.

    نفس قاعدة تخصيص مقدم العميل: المبلغ الأساسي ÷ سعر صرف الفاتورة،
    وسعر القيد = المبلغ ÷ المبلغ الأجنبي ليتحقق شرط post_journal.
    ومع remaining_base تُحسب القيمة الدفترية للجزء المستهلك بنفس دالة
    دفعة المورّد (settled_invoice_fx): المتبقي الأصلي + نصيبه من فروق
    إعادة التقييم المتراكمة، فلا تُحمل فروق الجزء المسدد على المتبقي.
    """
    if not invoice.currency_id or invoice.currency_id == invoice.company.currency_id:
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
        invoice.company,
        kind="PURCHASE",
        invoice=invoice,
        cash_amount=amount,
        settlement_date=invoice.invoice_date,
        remaining_base_original=remaining_base,
        amount_fc=fc,
    )
    return full or simple


@transaction.atomic
def consume_supplier_advances(invoice, user=None):
    """استهلاك أقدم الدفعات المقدمة على فاتورة مرحّلة: مدين 2000/دائن 1190.

    نفس الشركة والمورّد والفرع، ودفعة بتاريخ لا يلي تاريخ الفاتورة.
    الاستهلاك بقدر المستحق الصافي (الإجمالي − خصم المنبع) فقط،
    فيبقى الفائض مقدمًا مفتوحًا لفاتورة لاحقة.
    """
    owed = (Decimal(str(invoice.total)) - (invoice.wht_amount or Decimal("0"))).quantize(CENT)
    if owed <= 0:
        return []
    advances = (
        SupplierAdvance.objects.select_for_update()
        .filter(
            company=invoice.company,
            branch=invoice.branch,
            supplier=invoice.supplier,
            advance_date__lte=invoice.invoice_date,
        )
        .exclude(status=SupplierAdvance.Status.REVERSED)
        .order_by("advance_date", "id")
    )
    consumptions = []
    for advance in advances:
        if owed <= 0:
            break
        remaining = advance.amount - advance.consumed_amount
        if remaining <= 0:
            continue
        take = min(remaining, owed)
        # فاتورة أجنبية: القيد بعملة الفاتورة وبسعرها مع المبلغ الأجنبي
        # المقابل (المبلغ ÷ سعر الفاتورة)، فتنقص ذمة 2000 الأجنبية
        # بالمقدار المستهلك ولا تبقى كاملة في إعادة التقييم.
        remaining_invoice = purchase_invoice_remaining_for_allocation(invoice.company, invoice)
        fx = _supplier_consumption_fx(invoice, take, remaining_base=remaining_invoice)
        if fx is not None:
            currency = invoice.currency
            rate = fx["rate"]
            lines = [
                {
                    "account": supplier_control_account(invoice.company),
                    "debit": take,
                    "credit": Decimal("0"),
                    "debit_fc": fx["fc_settled"],
                    "credit_fc": Decimal("0"),
                },
                {
                    "account": resolve_tree_account(invoice.company, SUPPLIER_ADVANCE_CODE, advance.ledger_account),
                    "debit": Decimal("0"),
                    "credit": take,
                    "debit_fc": Decimal("0"),
                    "credit_fc": fx["fc_settled"],
                },
            ]
        else:
            currency = None
            rate = None
            lines = [
                {"account": supplier_control_account(invoice.company), "debit": take, "credit": Decimal("0")},
                {
                    "account": resolve_tree_account(invoice.company, SUPPLIER_ADVANCE_CODE, advance.ledger_account),
                    "debit": Decimal("0"),
                    "credit": take,
                },
            ]
        entry = post_journal(
            company=invoice.company,
            entry_date=invoice.invoice_date,
            description=f"استهلاك دفعة مقدمة {advance.number} على فاتورة شراء {invoice.number}",
            lines=lines,
            source_type="supplier_advance_consumption",
            source_id=str(advance.pk),
            created_by=user,
            currency=currency,
            exchange_rate=rate,
            branch=invoice.branch,
        )
        consumptions.append(
            SupplierAdvanceConsumption.objects.create(
                advance=advance,
                invoice=invoice,
                amount=take,
                consumption_date=invoice.invoice_date,
                journal_entry=entry,
                settled_fc=fx["fc_settled"] if fx else None,
                settled_base=(fx.get("settled_original_base") or take) if fx else None,
                carrying_settled=(fx.get("carrying_settled") or take) if fx else None,
                created_by=user,
            )
        )
        # فرق العملة المحقق عند الاستهلاك كما في دفعة المورّد: النقد
        # مقابل القيمة الدفترية للجزء المستهلك، في قيد مستقل بالعملة
        # الأساسية لأن القيد الأجنبي يلزمه توازن أجنبي.
        if fx is not None and fx.get("realized_signed"):
            realized = Decimal(str(fx["realized_signed"]))
            if realized != 0:
                if realized > 0:
                    realized_lines = [
                        {
                            "account": linked_account(invoice.company, "realized_fx_loss_account"),
                            "debit": realized,
                            "credit": Decimal("0"),
                        },
                        {
                            "account": supplier_control_account(invoice.company),
                            "debit": Decimal("0"),
                            "credit": realized,
                        },
                    ]
                else:
                    realized_lines = [
                        {
                            "account": supplier_control_account(invoice.company),
                            "debit": -realized,
                            "credit": Decimal("0"),
                        },
                        {
                            "account": linked_account(invoice.company, "realized_fx_gain_account"),
                            "debit": Decimal("0"),
                            "credit": -realized,
                        },
                    ]
                post_journal(
                    company=invoice.company,
                    entry_date=invoice.invoice_date,
                    description=(f"فرق عملة محقق — استهلاك مقدم {advance.number} على فاتورة شراء {invoice.number}"),
                    lines=realized_lines,
                    source_type="supplier_advance_consumption_fx",
                    source_id=f"{advance.number}:{invoice.number}",
                    created_by=user,
                    branch=invoice.branch,
                )
        # فرق العملة غير المحقق الذي خرج مع الجزء المستهلك يُنقل إلى
        # المحقق في نفس وقت الاستهلاك كما في دفعة المورّد: التزام، فزيادة
        # القيمة الدفترية عن الأصل خسارة (unrealized سالب).
        if fx is not None and fx.get("carrying_settled") is not None and fx.get("settled_original_base") is not None:
            settled_unrealized = -(fx["carrying_settled"] - fx["settled_original_base"])
            if settled_unrealized != 0:
                from currency.services import reclassify_settled_unrealized_fx

                reclassify_settled_unrealized_fx(
                    company=invoice.company,
                    unrealized=settled_unrealized,
                    entry_date=invoice.invoice_date,
                    settlement_entry=entry,
                    user=user,
                    branch=invoice.branch,
                    label=f"استهلاك مقدم {advance.number}",
                )
        previous_consumed = advance.consumed_amount
        advance.consumed_amount += take
        advance.status = _supplier_advance_status(advance)
        advance.save(update_fields=["consumed_amount", "status"])
        log_action(
            user=user,
            company=advance.company,
            action="update",
            resource_type="supplier_advance",
            object_id=advance.pk,
            branch=getattr(advance, "branch", None),
            label=display_number(advance),
            details={
                "event": "consume_on_invoice",
                "invoice": invoice.pk,
                "invoice_number": invoice.number,
                "amount": str(take),
                "consumed_before": str(previous_consumed),
                "consumed_after": str(advance.consumed_amount),
                "status": advance.status,
                "journal_entry": entry.number,
            },
        )
        owed -= take
    return consumptions


@transaction.atomic
def reverse_supplier_advance_consumption(consumption, user=None):
    """عكس استهلاك واحد: يعود المبلغ مقدمًا مفتوحًا وتعود الذمة."""
    consumption = SupplierAdvanceConsumption.objects.select_for_update().get(pk=consumption.pk)
    if consumption.reversed:
        raise ValueError("استهلاك الدفعة المقدمة معكوس بالفعل.")
    advance = SupplierAdvance.objects.select_for_update().get(pk=consumption.advance_id)
    if advance.status == SupplierAdvance.Status.REVERSED:
        raise ValueError("الدفعة المقدمة معكوسة — لا يمكن عكس استهلاك منها.")
    if consumption.journal_entry_id:
        # reverse_journal يزامن الاستهلاك والدفعة بنفسه.
        from accounting.models import JournalEntry

        from currency.services import reverse_settled_unrealized_fx

        journal_number = consumption.journal_entry.number
        settlement_entry = consumption.journal_entry
        reversal = reverse_journal(settlement_entry, created_by=user)
        # فرق العملة المحقق وإعادة التصنيف المرتبطان بالاستهلاك يُعكسان
        # معه: بدونهما يبقى 2000 ناقصًا بالقيمة الدفترية، والخسارة
        # المحققة قائمة، ونصيب الفرق يخرج من المتبقي في المرة القادمة.
        for extra in JournalEntry.objects.filter(
            company_id=advance.company_id,
            source_type="supplier_advance_consumption_fx",
            source_id=f"{advance.number}:{consumption.invoice.number}",
            status=JournalEntry.Status.POSTED,
            reversal_of__isnull=True,
        ).order_by("pk"):
            reverse_journal(extra, created_by=user, entry_date=reversal.entry_date)
        reverse_settled_unrealized_fx(settlement_entry, reversal, user=user)
        consumption.refresh_from_db()
        _log_advance_consumption_reversed(consumption, advance, user, journal_number)
        return consumption
    consumption.reversed = True
    consumption.save(update_fields=["reversed"])
    advance.consumed_amount -= consumption.amount
    advance.status = _supplier_advance_status(advance)
    advance.save(update_fields=["consumed_amount", "status"])
    _log_advance_consumption_reversed(consumption, advance, user, None)
    return consumption


def _log_advance_consumption_reversed(consumption, advance, user, journal_number):
    """عكس استهلاك دفعة مقدمة: من عكسه، وأي دفعة/فاتورة، وبأي مبلغ."""
    log_action(
        user=user,
        company=advance.company,
        action="reverse",
        resource_type="supplier_advance",
        object_id=advance.pk,
        branch=getattr(advance, "branch", None),
        label=display_number(advance),
        details={
            "event": "reverse_consumption",
            "invoice": consumption.invoice_id,
            "consumption": consumption.pk,
            "amount": str(consumption.amount),
            "consumed_after": str(advance.consumed_amount),
            "status": advance.status,
            "journal_entry": journal_number,
        },
    )


def _reverse_invoice_advance_consumptions(invoice, user=None):
    for consumption in invoice.advance_consumptions.filter(reversed=False).order_by("id"):
        reverse_supplier_advance_consumption(consumption, user=user)


@transaction.atomic
def reverse_supplier_advance(advance, user=None, confirm_negative_treasury=None) -> SupplierAdvance:
    """عكس الدفعة نفسها ورد النقدية — يُرفض مع استهلاك قائم."""
    advance = SupplierAdvance.objects.select_for_update().get(pk=advance.pk)
    if advance.status == SupplierAdvance.Status.REVERSED:
        raise ValueError("الدفعة المقدمة معكوسة بالفعل.")
    if advance.consumed_amount > 0:
        raise ValueError("توجد استهلاكات قائمة على الدفعة — اعكس الفاتورة المستهلكة أولًا ثم اعكس الدفعة.")
    txn = advance.treasury_transaction
    if txn is not None and txn.journal_entry_id:
        reverse_journal(txn.journal_entry, created_by=user, confirm_negative_treasury=confirm_negative_treasury)
    advance.status = SupplierAdvance.Status.REVERSED
    advance.save(update_fields=["status"])
    log_action(
        user=user,
        company=advance.company,
        action="reverse",
        resource_type="supplier_advance",
        object_id=advance.pk,
        branch=getattr(advance, "branch", None),
        label=display_number(advance),
        details={"amount": str(advance.amount)},
    )
    return advance


# ---------------------------------------------------------------------------
# تبديل مورّد — مرتجع شراء + فاتورة بديل، والفرق وحده على حساب المورّد
# ---------------------------------------------------------------------------


def _exchange_side_lines(exchange: SupplierExchange, side: str):
    return [line for line in exchange.lines.select_related("product", "invoice_line__invoice") if line.side == side]


def compute_supplier_exchange_totals(exchange: SupplierExchange) -> SupplierExchange:
    """إجماليات الطرفين والفرق من البنود — معاينة قبل الترحيل."""
    returned = _exchange_side_lines(exchange, SupplierExchangeLine.Side.RETURNED)
    replacement = _exchange_side_lines(exchange, SupplierExchangeLine.Side.REPLACEMENT)
    returned_totals = compute_totals(returned)
    replacement_totals = compute_totals(replacement)
    exchange.returned_subtotal = returned_totals["subtotal"]
    exchange.returned_tax_total = returned_totals["tax_total"]
    exchange.returned_total = returned_totals["total"]
    exchange.replacement_subtotal = replacement_totals["subtotal"]
    exchange.replacement_tax_total = replacement_totals["tax_total"]
    exchange.replacement_total = replacement_totals["total"]
    exchange.difference = (replacement_totals["total"] - returned_totals["total"]).quantize(
        CENT, rounding=ROUND_HALF_UP
    )
    return exchange


@transaction.atomic
def post_supplier_exchange(exchange: SupplierExchange, *, created_by=None) -> SupplierExchange:
    """ترحيل تبديل مورّد: مرتجع شراء على الفاتورة الأصلية + فاتورة البديل.

    البضاعة الراجعة تخرج بطبقة تكلفتها، والبديلة تدخل بطبقتها، والفرق
    بين إجمالي المستندين وحده يبقى على حساب المورّد.
    """
    exchange = _adopt_locked(exchange, SupplierExchange.objects.select_for_update().get(pk=exchange.pk))
    exchange._state.fields_cache.clear()
    if exchange.status != SupplierExchange.Status.DRAFT:
        raise ValueError("لا يمكن ترحيل تبديل ليس مسودة.")
    lines = list(exchange.lines.select_related("product", "invoice_line__invoice"))
    returned = [line for line in lines if line.side == SupplierExchangeLine.Side.RETURNED]
    replacement = [line for line in lines if line.side == SupplierExchangeLine.Side.REPLACEMENT]
    if not returned:
        raise ValueError("مستند التبديل بلا صنف مُرتجع — التبديل يبدأ بردّ صنف للمورّد.")
    if not replacement:
        raise ValueError("مستند التبديل بلا صنف بديل — أضف الصنف الذي يدخل المخزن بدلًا منه.")
    invoice = exchange.purchase_invoice
    if invoice is None or invoice.company_id != exchange.company_id:
        raise ValueError("فاتورة الشراء الأصلية غير موجودة في هذه الشركة.")
    if invoice.status != PurchaseInvoice.Status.POSTED:
        raise ValueError("فاتورة الشراء الأصلية غير مرحّلة — لا يُبدّل على فاتورة لم تدخل المخزون.")
    if invoice.branch_id != exchange.branch_id:
        raise ValueError("فرع التبديل لا يطابق فرع فاتورة الشراء الأصلية.")
    if invoice.supplier_id != exchange.supplier_id:
        raise ValueError("مورّد التبديل لا يطابق مورّد فاتورة الشراء الأصلية.")
    company = exchange.company
    for line in lines:
        if line.quantity is None or Decimal(str(line.quantity)) <= 0:
            raise ValueError(f"كمية بند «{line.product.name}» يجب أن تكون أكبر من صفر.")
        if line.product.tracking_mode == "SERIAL":
            raise ValueError(f"«{line.product.name}» متتبع بالسيريال — تبديله لسه مش مدعوم؛ سجّله مرتجعًا وفاتورة.")
    invoice_lines_by_product = {}
    for invoice_line in invoice.lines.all():
        invoice_lines_by_product.setdefault(invoice_line.product_id, []).append(invoice_line)
    for line in returned:
        if line.invoice_line_id:
            if line.invoice_line.invoice_id != invoice.pk:
                raise ValueError("بند فاتورة الشراء الأصلية لا ينتمي لفاتورة هذا التبديل.")
            if line.invoice_line.product_id != line.product_id:
                raise ValueError("بند فاتورة الشراء الأصلية لا يخص منتج البند.")
            continue
        candidates = invoice_lines_by_product.get(line.product_id, [])
        if not candidates:
            raise ValueError(f"المنتج «{line.product.name}» ليس في فاتورة الشراء الأصلية — لا يمكن ردّه عليها.")
        if len(candidates) > 1:
            raise ValueError(f"المنتج «{line.product.name}» على أكثر من بند — حدّد بند الفاتورة المرتجع.")
        line.invoice_line = candidates[0]
        line.save(update_fields=["invoice_line"])
    assert_not_before_last_numbered(
        company,
        SupplierExchange,
        "exchange_date",
        exchange.exchange_date,
        label="تبديل الموردين",
        exclude_pk=exchange.pk,
    )
    assign_number(exchange, "supplier_exchange_counter", "SX")
    compute_supplier_exchange_totals(exchange)

    purchase_return = PurchaseReturn.objects.create(
        company=company,
        branch=exchange.branch,
        supplier=exchange.supplier,
        purchase_invoice=invoice,
        return_date=exchange.exchange_date,
        notes=f"تبديل مورّد {exchange.number}",
        created_by=created_by,
    )
    for line in returned:
        PurchaseReturnLine.objects.create(
            purchase_return=purchase_return,
            product=line.product,
            invoice_line=line.invoice_line,
            unit=line.unit,
            quantity=line.quantity,
            unit_cost=line.unit_price,
            tax_rate=line.tax_rate,
        )
    post_purchase_return(purchase_return, user=created_by)

    replacement_invoice = PurchaseInvoice.objects.create(
        company=company,
        branch=exchange.branch,
        supplier=exchange.supplier,
        invoice_date=exchange.exchange_date,
        payment_method=PurchaseInvoice.PaymentMethod.CREDIT,
        notes=f"بديل تبديل مورّد {exchange.number}",
        # البديل يقوم مقام الأصل بنفس شروطه: فاتورة أصلية خاضعة لخصم
        # المنبع بديلها خاضع بالنسبة نفسها. البدء بصفر كان يعطي التزامًا
        # أكبر من الحقيقي على حساب المورّد بفرق الخصم.
        wht_rate=invoice.wht_rate or Decimal("0"),
        created_by=created_by,
    )
    for line in replacement:
        PurchaseInvoiceLine.objects.create(
            invoice=replacement_invoice,
            product=line.product,
            unit=line.unit,
            quantity=line.quantity,
            unit_cost=line.unit_price,
            tax_rate=line.tax_rate,
        )
    post_purchase_invoice(replacement_invoice, user=created_by)

    exchange.purchase_return = purchase_return
    exchange.replacement_invoice = replacement_invoice
    exchange.returned_subtotal = purchase_return.subtotal
    exchange.returned_tax_total = purchase_return.tax_total
    exchange.returned_total = purchase_return.total
    exchange.replacement_subtotal = (replacement_invoice.subtotal - replacement_invoice.discount_amount).quantize(
        CENT, rounding=ROUND_HALF_UP
    )
    exchange.replacement_tax_total = replacement_invoice.tax_total
    exchange.replacement_total = replacement_invoice.total
    # الفرق = التغيّر الفعلي في حساب المورّد لا فرق الإجماليين: المرتجع
    # يخفّض 2000 بصافيه بعد خصم المنبع، وفاتورة البديل تزيده بصافيها.
    # فرق الإجماليين كان يضيف خصم المنبع مرة في الطرفين فيخرج الرقم المحفوظ
    # عن حركة الحساب (مرتجع ١٠٠٠ بخصم ٣٠ وبديل ٨٠٠ بخصم ٢٤: الفرق الحقيقي
    # −١٩٤ لا −٢٠٠).
    from accounting.services import supplier_control_account

    control = supplier_control_account(company)

    def _supplier_effect(entry):
        if entry is None:
            return Decimal("0")
        return sum(
            (line.credit - line.debit for line in entry.lines.filter(account=control)),
            Decimal("0"),
        )

    exchange.difference = (
        _supplier_effect(replacement_invoice.journal_entry) + _supplier_effect(purchase_return.journal_entry)
    ).quantize(CENT, rounding=ROUND_HALF_UP)
    exchange.status = SupplierExchange.Status.POSTED
    exchange.save(
        update_fields=[
            "number",
            "status",
            "purchase_return",
            "replacement_invoice",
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
        resource_type="supplier_exchange",
        object_id=exchange.pk,
        label=display_number(exchange),
        details={
            "returned_total": str(exchange.returned_total),
            "replacement_total": str(exchange.replacement_total),
            "difference": str(exchange.difference),
            "purchase_return": purchase_return.number,
            "replacement_invoice": replacement_invoice.number,
        },
    )
    return exchange


@transaction.atomic
def reverse_supplier_exchange(exchange: SupplierExchange, *, created_by=None, reason="", entry_date=None):
    """عكس تبديل مورّد: عكس فاتورة البديل ثم المرتجع."""
    exchange = _adopt_locked(exchange, SupplierExchange.objects.select_for_update().get(pk=exchange.pk))
    exchange._state.fields_cache.clear()
    if exchange.status != SupplierExchange.Status.POSTED:
        raise ValueError("لا يمكن عكس تبديل غير مرحّل.")
    note = reason or f"عكس تبديل مورّد {exchange.display_number}"
    if exchange.replacement_invoice_id and exchange.replacement_invoice.status == PurchaseInvoice.Status.POSTED:
        reverse_purchase_invoice(exchange.replacement_invoice, user=created_by, entry_date=entry_date)
    if exchange.purchase_return_id and exchange.purchase_return.status == PurchaseReturn.Status.POSTED:
        # نفس تاريخ العكس للطرفين: تمرير التاريخ لفاتورة البديل وحده كان
        # يضع قيد الفاتورة في تاريخ والمرتجع في تاريخ آخر، فيقع طرفا
        # التبديل في فترتين ويختلف التقرير بينهما.
        reverse_purchase_return(exchange.purchase_return, user=created_by, entry_date=entry_date)
    exchange.status = SupplierExchange.Status.REVERSED
    exchange.save(update_fields=["status"])
    log_action(
        user=created_by,
        company=exchange.company,
        action="reverse",
        resource_type="supplier_exchange",
        object_id=exchange.pk,
        label=display_number(exchange),
        details={"reason": note, "difference": str(exchange.difference)},
    )
    return exchange
