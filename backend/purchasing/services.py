"""خدمات المشتريات — ترحيل فواتير الشراء والمرتجعات ومدفوعات الموردين."""

from decimal import Decimal

from django.db import transaction

from accounting.services import get_account, post_journal, reverse_journal
from audit.services import log_action
from core.services import next_number
from partners.models import Supplier
from retail.costing import consume_stock, receive_stock, remove_receipt_layers
from treasury.services import post_treasury_transaction

from .models import (
    PaymentAllocation,
    PurchaseInvoice,
    PurchaseOrder,
    PurchaseReturn,
    SupplierPayment,
    SupplierQuote,
    SupplierRFQ,
)

CENT = Decimal("0.01")


def compute_totals(lines) -> dict:
    """إجماليات مستند شراء من بنوده (صافي + ضريبة لكل بند)."""
    subtotal = Decimal("0")
    tax_total = Decimal("0")
    for line in lines:
        net = (line.quantity * line.unit_cost).quantize(CENT)
        tax = (net * line.tax_rate / Decimal("100")).quantize(CENT)
        subtotal += net
        tax_total += tax
    return {
        "subtotal": subtotal.quantize(CENT),
        "tax_total": tax_total.quantize(CENT),
        "total": (subtotal + tax_total).quantize(CENT),
    }


def refresh_order_receipt_status(order: PurchaseOrder) -> None:
    lines = list(order.lines.all())
    if not lines:
        return
    received = sum((l.received_quantity for l in lines), Decimal("0"))
    ordered = sum((l.quantity for l in lines), Decimal("0"))
    if received <= 0:
        return
    if received >= ordered:
        order.status = PurchaseOrder.Status.RECEIVED
    else:
        order.status = PurchaseOrder.Status.PARTIAL
    order.save(update_fields=["status"])


# ---------------------------------------------------------------- أوامر الشراء
@transaction.atomic
def approve_purchase_order(order: PurchaseOrder, user=None) -> PurchaseOrder:
    if order.status != PurchaseOrder.Status.DRAFT:
        raise ValueError("لا يمكن اعتماد أمر شراء ليس في حالة مسودة.")
    if not order.lines.exists():
        raise ValueError("أمر الشراء بلا بنود.")
    order.status = PurchaseOrder.Status.APPROVED
    order.save(update_fields=["status"])
    log_action(
        user=user,
        company=order.company,
        action="approve",
        resource_type="purchase_order",
        object_id=order.pk,
        label=order.number,
        details={"total": str(order.total)},
    )
    return order


@transaction.atomic
def cancel_purchase_order(order: PurchaseOrder) -> PurchaseOrder:
    if order.status in (PurchaseOrder.Status.RECEIVED, PurchaseOrder.Status.PARTIAL):
        raise ValueError("لا يمكن إلغاء أمر شراء تم استلام بنود منه.")
    order.status = PurchaseOrder.Status.CANCELLED
    order.save(update_fields=["status"])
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

    totals = compute_totals(invoice.lines.all())
    split = split_invoice_totals(
        invoice.company,
        invoice.currency,
        invoice.exchange_rate,
        totals["subtotal"],
        Decimal("0"),
        totals["tax_total"],
        totals["total"],
    )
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


@transaction.atomic
def post_purchase_invoice(invoice: PurchaseInvoice, user=None) -> PurchaseInvoice:
    """ترحيل فاتورة شراء: استلام البضاعة + قيد Dr مخزون / Dr ضريبة / Cr مورّد.

    فروقات التكلفة المعيارية (STD) تُرحّل على 5100.
    """
    if invoice.status != PurchaseInvoice.Status.DRAFT:
        raise ValueError("فاتورة الشراء هذه ليست في حالة مسودة.")
    if invoice.asset_id:
        # فاتورة اقتناء أصل: بلا بنود مخزون — القيد مدين حساب الأصل
        # (1400 أو حساب الأصل نفسه) / دائن الموردين (2000) بإجمالي الفاتورة.
        # فواتير الأصول بعملة أجنبية غير مدعومة بعد (إجماليها يُدخل
        # يدويًا بلا بنود تُحوَّل) — تُرفض برسالة واضحة بدل سعر خاطئ.
        if invoice.currency is not None:
            raise ValueError("فاتورة اقتناء الأصل بعملة أجنبية غير مدعومة بعد — أدخلها بعملة الشركة الأساسية.")
        from assets.services import mark_asset_acquired_by_invoice

        if invoice.total is None or Decimal(str(invoice.total)) <= 0:
            raise ValueError("فاتورة الأصل تحتاج إجماليًا أكبر من صفر.")
        asset = invoice.asset
        if asset.company_id != invoice.company_id or asset.branch_id != invoice.branch_id:
            raise ValueError("الأصل لا يتبع شركة الفاتورة وفرعها.")
        if asset.status != "ACTIVE":
            raise ValueError("الأصل مستبعد — لا يمكن ربط فاتورة شراء به.")
        entry = post_journal(
            company=invoice.company,
            entry_date=invoice.invoice_date,
            description=f"فاتورة شراء أصل {asset.code}: {invoice.number}",
            lines=[
                {"account": asset.asset_account, "debit": invoice.total, "credit": Decimal("0")},
                {"account": get_account(invoice.company, "2000"), "debit": Decimal("0"), "credit": invoice.total},
            ],
            source_type="purchase_invoice",
            source_id=str(invoice.pk),
            created_by=user,
        )
        invoice.journal_entry = entry
        invoice.status = PurchaseInvoice.Status.POSTED
        invoice.save(update_fields=["journal_entry", "status"])
        mark_asset_acquired_by_invoice(asset, entry)
        return invoice
    lines = list(invoice.lines.select_related("product").all())
    if not lines:
        raise ValueError("فاتورة الشراء بلا بنود.")
    if invoice.purchase_order_id:
        po = invoice.purchase_order
        if po.status not in (
            PurchaseOrder.Status.APPROVED,
            PurchaseOrder.Status.PARTIAL,
        ):
            raise ValueError("أمر الشراء المرتبط غير معتمد أو مكتمل الاستلام.")
        for line in lines:
            if line.purchase_order_line_id:
                pol = line.purchase_order_line
                remaining = pol.quantity - pol.received_quantity
                if line.quantity > remaining:
                    raise ValueError(
                        f"الكمية المستلمة من {line.product.name} تتجاوز المتبقي من أمر الشراء ({remaining})."
                    )
        # بوابة استلام الخدمة (حزمة النواقص — البند 10): إن وُجد استلام
        # خدمة على أمر الشراء فيلزم استلام معتمد يغطي كميات الفاتورة؛
        # وأمر بلا أي استلام يُرحَّل عاديًا (بضاعة).
        from procurement.services import require_service_acceptance

        require_service_acceptance(invoice)

    apply_invoice_currency_totals(invoice)
    totals = {"subtotal": invoice.subtotal, "tax_total": invoice.tax_total, "total": invoice.total}

    inventory_value = Decimal("0")
    variance_total = Decimal("0")
    for line in lines:
        # تكلفة المخزون بالعملة الأساسية دائمًا: سعر الوحدة في البند
        # بعملة الفاتورة، فيُحوَّل قبل الاستلام.
        from currency.services import convert_to_base

        unit_cost_base = convert_to_base(line.unit_cost, invoice.exchange_rate)
        result = receive_stock(
            company=invoice.company,
            branch=invoice.branch,
            product=line.product,
            quantity=line.quantity,
            unit_cost=unit_cost_base,
            source_type="purchase_invoice_line",
            source_id=str(line.pk),
            created_by=user,
        )
        inventory_value += result["inventory_value"]
        variance_total += result["variance"]
        # تتبع التشغيلة/السيريال عند الاستلام (في نفس المعاملة).
        from retail.tracking import create_serials, receive_batch

        tracking = line.product.tracking_mode
        if tracking == "BATCH":
            if not (line.batch_number or "").strip():
                raise ValueError(f"المنتج {line.product.name} متتبع بالتشغيلة — أدخل رقم التشغيلة في بند الفاتورة.")
            receive_batch(
                company=invoice.company,
                branch=invoice.branch,
                product=line.product,
                batch_number=line.batch_number.strip(),
                expiry_date=line.expiry_date,
                quantity=line.quantity,
            )
        elif tracking == "SERIAL":
            serials = list(line.serial_numbers or [])
            if len(serials) != int(line.quantity):
                raise ValueError(
                    f"عدد السيريالات للمنتج {line.product.name} "
                    f"({len(serials)}) لا يساوي الكمية المستلمة ({line.quantity})."
                )
            create_serials(company=invoice.company, branch=invoice.branch, product=line.product, serial_numbers=serials)

    entry_lines = [
        {"account": get_account(invoice.company, "1200"), "debit": inventory_value, "credit": Decimal("0")},
    ]
    if totals["tax_total"] > 0:
        entry_lines.append(
            {
                "account": get_account(invoice.company, "2100"),
                "debit": totals["tax_total"],
                "credit": Decimal("0"),
                "debit_fc": invoice.tax_total_fc,
                "credit_fc": Decimal("0"),
            }
        )
    if variance_total > 0:
        entry_lines.append(
            {"account": get_account(invoice.company, "5100"), "debit": variance_total, "credit": Decimal("0")}
        )
    elif variance_total < 0:
        entry_lines.append(
            {"account": get_account(invoice.company, "5100"), "debit": Decimal("0"), "credit": -variance_total}
        )
    # المستحق للمورّد بعد خصم المنبع؛ والمخصوم دائن على 2130.
    entry_lines.append(
        {
            "account": get_account(invoice.company, "2000"),
            "debit": Decimal("0"),
            "credit": totals["total"] - invoice.wht_amount,
            "debit_fc": Decimal("0"),
            "credit_fc": invoice.total_fc - invoice.wht_amount_fc,
        }
    )
    if invoice.wht_amount > 0:
        entry_lines.append(
            {
                "account": get_account(invoice.company, "2130"),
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
    )
    invoice.journal_entry = entry
    invoice.status = PurchaseInvoice.Status.POSTED
    invoice.save(
        update_fields=[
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
        label=invoice.number,
        details={"total": str(invoice.total)},
    )

    if invoice.purchase_order_id:
        for line in lines:
            if line.purchase_order_line_id:
                pol = line.purchase_order_line
                pol.received_quantity += line.quantity
                pol.save(update_fields=["received_quantity"])
        refresh_order_receipt_status(invoice.purchase_order)
    return invoice


@transaction.atomic
def reverse_purchase_invoice(invoice: PurchaseInvoice, user=None) -> PurchaseInvoice:
    """عكس فاتورة شراء: سحب الكميات المستلمة وعكس قيدها."""
    if invoice.status != PurchaseInvoice.Status.POSTED:
        raise ValueError("لا يمكن عكس فاتورة شراء غير مرحّلة.")
    if not invoice.journal_entry_id:
        raise ValueError("فاتورة الشراء بلا قيد.")
    if invoice.asset_id:
        # فاتورة أصل: عكس القيد فقط (بلا مخزون). إن كانت هي قيد اقتناء
        # الأصل فلا يجوز عكسها بعد ترحيل أي إهلاك عليه.
        from assets.services import unmark_asset_acquired_by_invoice

        unmark_asset_acquired_by_invoice(invoice.asset, invoice.journal_entry)
        reverse_journal(invoice.journal_entry, created_by=user)
        invoice.status = PurchaseInvoice.Status.REVERSED
        invoice.save(update_fields=["status"])
        return invoice
    lines = list(invoice.lines.select_related("product").all())
    for line in lines:
        remove_receipt_layers(
            company=invoice.company,
            branch=invoice.branch,
            product=line.product,
            quantity=line.quantity,
            unit_cost=line.unit_cost,
            source_type="purchase_invoice_line",
            source_id=str(line.pk),
            created_by=user,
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
                if batch.quantity < line.quantity:
                    raise ValueError(f"تم صرف جزء من تشغيلة {batch.batch_number} — لا يمكن عكس فاتورة الشراء.")
                batch.quantity -= line.quantity
                batch.save(update_fields=["quantity"])
        elif tracking == "SERIAL":
            serials = list(line.serial_numbers or [])
            if serials:
                rows = list(ProductSerial.objects.filter(company=invoice.company, serial_number__in=serials))
                sold = [r.serial_number for r in rows if r.status != ProductSerial.Status.AVAILABLE]
                if sold:
                    raise ValueError(f"السيريال {sold[0]} مباع — لا يمكن عكس فاتورة الشراء.")
                ProductSerial.objects.filter(company=invoice.company, serial_number__in=serials).delete()
    reverse_journal(invoice.journal_entry, created_by=user)
    invoice.status = PurchaseInvoice.Status.REVERSED
    invoice.save(update_fields=["status"])
    log_action(
        user=user,
        company=invoice.company,
        action="reverse",
        resource_type="purchase_invoice",
        object_id=invoice.pk,
        label=invoice.number,
        details={"total": str(invoice.total)},
    )
    if invoice.purchase_order_id:
        for line in lines:
            if line.purchase_order_line_id:
                pol = line.purchase_order_line
                pol.received_quantity -= line.quantity
                pol.save(update_fields=["received_quantity"])
        po = invoice.purchase_order
        if sum((l.received_quantity for l in po.lines.all()), Decimal("0")) == 0:
            po.status = PurchaseOrder.Status.APPROVED
            po.save(update_fields=["status"])
        else:
            refresh_order_receipt_status(po)
    return invoice


# --------------------------------------------------------------- مرتجع مورّد
@transaction.atomic
def post_purchase_return(pr: PurchaseReturn, user=None) -> PurchaseReturn:
    """ترحيل مرتجع مورّد: خصم المخزون بالتكلفة الفعلية + تخفيض الذمم.

    الدائن (المورّد) يُخفَّض بسعر الفاتورة الأصلي؛ فإن اختلفت التكلفة
    الفعلية المخصومة عن سعر المورّد يُرحَّل الفرق على 4200 (مكسب) أو
    5200 (خسارة) — وعمليًا يكون الفرق صفرًا ما لم تتغير الأسعار.
    """
    if pr.status != PurchaseReturn.Status.DRAFT:
        raise ValueError("المرتجع ليس في حالة مسودة.")
    # مرتجع فاتورة بعملة أجنبية غير مدعوم بعد: أسعار بنود المرتجع
    # منسوخة من الفاتورة بعملتها، وترحيلها كأنها بالأساسي يرحّل
    # مبالغ خاطئة — يُرفض برسالة واضحة بدل قيد خاطئ.
    if pr.purchase_invoice_id is not None and pr.purchase_invoice.currency_id is not None:
        raise ValueError("مرتجع فاتورة بعملة أجنبية غير مدعوم بعد — سجّل المرتجع كقيد يدوي بعملة الشركة.")
    lines = list(pr.lines.select_related("product").all())
    if not lines:
        raise ValueError("المرتجع بلا بنود.")
    totals = compute_totals(lines)
    pr.subtotal = totals["subtotal"]
    pr.tax_total = totals["tax_total"]
    pr.total = totals["total"]

    removed_total = Decimal("0")
    for line in lines:
        removed = consume_stock(
            company=pr.company,
            branch=pr.branch,
            product=line.product,
            quantity=line.quantity,
            source_type="purchase_return",
            source_id=str(line.pk),
            created_by=user,
        )
        line.removed_cost = removed
        line.save(update_fields=["removed_cost"])
        removed_total += removed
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
            consume_batch(line.batch, line.quantity)
        elif tracking == "SERIAL":
            serials = list(line.serial_numbers or [])
            if len(serials) != int(line.quantity):
                raise ValueError(
                    f"عدد السيريالات للمنتج {line.product.name} "
                    f"({len(serials)}) لا يساوي الكمية المرتجعة ({line.quantity})."
                )
            return_serials_to_supplier(
                company=pr.company, branch=pr.branch, product=line.product, serial_numbers=serials
            )

    entry_lines = [
        {"account": get_account(pr.company, "2000"), "debit": totals["total"], "credit": Decimal("0")},
    ]
    entry_lines.append({"account": get_account(pr.company, "1200"), "debit": Decimal("0"), "credit": removed_total})
    if totals["tax_total"] > 0:
        entry_lines.append(
            {"account": get_account(pr.company, "2100"), "debit": Decimal("0"), "credit": totals["tax_total"]}
        )
    diff = (totals["subtotal"] - removed_total).quantize(CENT)
    if diff > 0:
        entry_lines.append({"account": get_account(pr.company, "4200"), "debit": Decimal("0"), "credit": diff})
    elif diff < 0:
        entry_lines.append({"account": get_account(pr.company, "5200"), "debit": -diff, "credit": Decimal("0")})

    entry = post_journal(
        company=pr.company,
        entry_date=pr.return_date,
        description=f"مرتجع مورّد {pr.number}",
        lines=entry_lines,
        created_by=user,
    )
    pr.journal_entry = entry
    pr.status = PurchaseReturn.Status.POSTED
    pr.save(
        update_fields=[
            "subtotal",
            "tax_total",
            "total",
            "journal_entry",
            "status",
        ]
    )
    return pr


@transaction.atomic
def reverse_purchase_return(pr: PurchaseReturn, user=None) -> PurchaseReturn:
    """عكس مرتجع مورّد: إعادة الكمية للمخزون وعكس قيد المرتجع."""
    if pr.status != PurchaseReturn.Status.POSTED:
        raise ValueError("لا يمكن عكس مرتجع غير مرحّل.")
    if not pr.journal_entry_id:
        raise ValueError("المرتجع بلا قيد.")
    from retail.costing import restore_stock

    lines = list(pr.lines.select_related("product").all())
    for line in lines:
        restore_stock(
            company=pr.company,
            branch=pr.branch,
            product=line.product,
            quantity=line.quantity,
            unit_cost=line.removed_cost / line.quantity if line.quantity else Decimal("0"),
            source_type="purchase_return_reversal",
            source_id=str(line.pk),
            created_by=user,
        )
        # إعادة التتبع: التشغيلة إلى رصيدها، والسيريالات إلى متاحة.
        from retail.models import ProductBatch, ProductSerial

        tracking = line.product.tracking_mode
        if tracking == "BATCH" and line.batch_id:
            batch = ProductBatch.objects.select_for_update().get(pk=line.batch_id)
            batch.quantity += line.quantity
            batch.save(update_fields=["quantity"])
        elif tracking == "SERIAL":
            serials = list(line.serial_numbers or [])
            if serials:
                ProductSerial.objects.filter(
                    company=pr.company,
                    serial_number__in=serials,
                    status=ProductSerial.Status.RETURNED,
                ).update(status=ProductSerial.Status.AVAILABLE)
    reverse_journal(pr.journal_entry, created_by=user)
    pr.status = PurchaseReturn.Status.REVERSED
    pr.save(update_fields=["status"])
    return pr


# ------------------------------------------------------------ مدفوعات الموردين
def supplier_outstanding(company, supplier) -> Decimal:
    """الرصيد المستحق لمورّد: افتتاحي + فواتير مرحّلة − مرتجعات مرحّلة − مدفوعات.

    يضم الرصيد الافتتاحي مثل جانب العملاء تمامًا (كان مستثنًى خطأً،
    فكان حارس الدفع يرفض سدادًا مشروعًا مقابل الرصيد الافتتاحي).
    """
    from django.db.models import Sum

    agg = PurchaseInvoice.objects.filter(
        company=company,
        supplier=supplier,
        status=PurchaseInvoice.Status.POSTED,
    ).aggregate(total=Sum("total"), wht=Sum("wht_amount"))
    invoices = agg["total"] or Decimal("0")
    # خصم المنبع يخفّض المستحق للمورّد (يُسدد به لمصلحة الضرائب).
    invoices -= agg["wht"] or Decimal("0")
    returns = PurchaseReturn.objects.filter(
        company=company,
        supplier=supplier,
        status=PurchaseReturn.Status.POSTED,
    ).aggregate(total=Sum("total"))["total"] or Decimal("0")
    paid = SupplierPayment.objects.filter(
        company=company,
        supplier=supplier,
    ).aggregate(total=Sum("amount"))["total"] or Decimal("0")
    return (supplier.opening_balance + invoices - returns - paid).quantize(CENT)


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


def purchase_invoice_payment_map(company, invoices):
    """خريطة {معرّف الفاتورة: {payment_status, paid_amount, remaining_amount}}.

    تُحسب لكل مورّد مرة واحدة: كل فواتيره المرحّلة (لاكتمال التخصيص
    عبر الصفحات)، ومدفوعاته، ومرتجعاته — فلا استعلامات N+1.
    """
    from django.db.models import Sum

    invoices = list(invoices)
    result = {}
    if not invoices:
        return result
    by_supplier = {}
    for inv in invoices:
        by_supplier.setdefault(inv.supplier_id, []).append(inv)
    for supplier_id, requested in by_supplier.items():
        posted = list(
            PurchaseInvoice.objects.filter(
                company=company,
                supplier_id=supplier_id,
                status=PurchaseInvoice.Status.POSTED,
            ).order_by("invoice_date", "id")
        )
        # مرتجعات مرحّلة مربوطة بفاتورة تخفّض المستحق عليها.
        returns = {
            row["purchase_invoice_id"]: row["total"] or Decimal("0")
            for row in PurchaseReturn.objects.filter(
                company=company,
                supplier_id=supplier_id,
                status=PurchaseReturn.Status.POSTED,
                purchase_invoice__isnull=False,
            )
            .values("purchase_invoice_id")
            .annotate(total=Sum("total"))
        }
        # مجمع مدفوعات المورّد (بلا ربط بفاتورة) — يُخصَّص FIFO.
        # المدفوعات تستهلك أولًا الرصيد الافتتاحي (أقدم دين)، مثل جانب
        # العملاء تمامًا — بعد إصلاح supplier_outstanding ليشمله.
        # الدفعات ذات التخصيصات المخزَّنة مستثناة من التجمع (مجموع
        # تخصيصاتها يساوي مبلغها تمامًا)، فلا تُحسب مرتين.
        allocated_payment_ids = set(
            PaymentAllocation.objects.filter(
                payment__company=company,
                payment__supplier_id=supplier_id,
            ).values_list("payment_id", flat=True)
        )
        pool = sum(
            (
                p.amount
                for p in SupplierPayment.objects.filter(
                    company=company,
                    supplier_id=supplier_id,
                ).exclude(pk__in=allocated_payment_ids)
            ),
            Decimal("0"),
        )
        # التخصيصات المخزَّنة على فواتير محددة.
        stored = {
            row["invoice_id"]: row["total"] or Decimal("0")
            for row in PaymentAllocation.objects.filter(
                invoice__supplier_id=supplier_id,
                invoice__company=company,
            )
            .values("invoice_id")
            .annotate(total=Sum("amount"))
        }
        opening = Decimal("0")
        supplier = Supplier.objects.filter(pk=supplier_id).first()
        if supplier is not None:
            opening = supplier.opening_balance or Decimal("0")
        if opening > 0 and pool > 0:
            pool -= min(opening, pool)
        allocated = {}
        for inv in posted:
            owed = (inv.total - (inv.wht_amount or Decimal("0")) - returns.get(inv.pk, Decimal("0"))).quantize(CENT)
            paid_stored = stored.get(inv.pk, Decimal("0"))
            take = Decimal("0")
            if owed > paid_stored and pool > 0:
                take = min(owed - paid_stored, pool)
                pool -= take
            allocated[inv.pk] = (owed, paid_stored + take)
        for inv in requested:
            if inv.status == PurchaseInvoice.Status.REVERSED:
                result[inv.pk] = {
                    "payment_status": PAYMENT_STATUS_REVERSED,
                    "paid_amount": Decimal("0"),
                    "remaining_amount": Decimal("0"),
                }
            elif inv.status != PurchaseInvoice.Status.POSTED:
                result[inv.pk] = {
                    "payment_status": None,
                    "paid_amount": Decimal("0"),
                    "remaining_amount": Decimal("0"),
                }
            else:
                owed, paid = allocated.get(inv.pk, (inv.total, Decimal("0")))
                remaining = (owed - paid).quantize(CENT)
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
                    "paid_amount": paid.quantize(CENT),
                    "remaining_amount": max(remaining, Decimal("0")).quantize(CENT),
                }
    return result


def purchase_invoice_payment_for(context, invoice):
    """حالة سداد فاتورة شراء واحدة مع تخزين مؤقت لكل مورّد في سياق الطلب."""
    cache = context.setdefault("_purchase_payment_map", {})
    key = invoice.supplier_id
    if key not in cache:
        cache[key] = purchase_invoice_payment_map(invoice.company, [invoice])
    return cache[key].get(
        invoice.pk,
        {
            "payment_status": None,
            "paid_amount": Decimal("0"),
            "remaining_amount": Decimal("0"),
        },
    )


def purchase_invoice_remaining_for_allocation(company, invoice) -> Decimal:
    """المتبقي على فاتورة شراء مرحّلة قبل تخصيص دفعة جديدة عليها."""
    from django.db.models import Sum

    if invoice.status != PurchaseInvoice.Status.POSTED:
        raise ValueError(f"الفاتورة {invoice.number} ليست مرحّلة — لا تُسدَّد.")
    owed = (invoice.total - (invoice.wht_amount or Decimal("0"))).quantize(CENT)
    returns = PurchaseReturn.objects.filter(
        company=company,
        supplier=invoice.supplier,
        status=PurchaseReturn.Status.POSTED,
        purchase_invoice=invoice,
    ).aggregate(total=Sum("total"))["total"] or Decimal("0")
    stored = PaymentAllocation.objects.filter(invoice=invoice).aggregate(total=Sum("amount"))["total"] or Decimal("0")
    return (owed - returns - stored).quantize(CENT)


def _validate_payment_allocations(company, supplier, allocations, amount):
    """تحقق من تخصيصات دفعة مورّد — مجموعها يساوي مبلغ الدفعة تمامًا."""
    allocations = list(allocations or [])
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
            invoice = PurchaseInvoice.objects.get(pk=invoice_id, company=company)
        except PurchaseInvoice.DoesNotExist:
            raise ValueError("فاتورة غير موجودة في التخصيصات.")
        if invoice.supplier_id != supplier.pk:
            raise ValueError(f"الفاتورة {invoice.number} لا تخص المورّد {supplier.name}.")
        remaining = purchase_invoice_remaining_for_allocation(company, invoice)
        if alloc_amount > remaining:
            raise ValueError(f"تخصيص {alloc_amount} على الفاتورة {invoice.number} يتجاوز متبقيها ({remaining}).")
        total += alloc_amount
        checked.append((invoice, alloc_amount))
    if total != Decimal(str(amount)):
        raise ValueError(f"مجموع التخصيصات ({total}) يجب أن يساوي مبلغ الدفعة ({amount}).")
    return checked


@transaction.atomic
def create_supplier_payment(
    *, company, branch, supplier, treasury_account, payment_date, amount, notes="", user=None, allocations=None
) -> SupplierPayment:
    """دفعة لمورّد عبر الخزينة — مرفوضة عند عدم كفاية الرصيد أو تجاوز المستحق.

    allocations اختياري: [{invoice, amount}] — تخصيص مخزَّن على فواتير
    محددة (مجموعه يساوي مبلغ الدفعة)؛ بدونه تبقى الدفعة على مستوى
    المورّد وتُوزَّع FIFO للعرض فقط كما كانت.
    """
    amount = Decimal(str(amount))
    if amount <= 0:
        raise ValueError("المبلغ يجب أن يكون أكبر من صفر.")
    outstanding = supplier_outstanding(company, supplier)
    if amount > outstanding:
        raise ValueError(f"المبلغ ({amount}) يتجاوز المستحق للمورّد ({outstanding}).")
    checked_allocations = _validate_payment_allocations(company, supplier, allocations, amount)
    txn = post_treasury_transaction(
        company=company,
        treasury_account=treasury_account,
        kind="PAYMENT",
        amount=amount,
        transaction_date=payment_date,
        counterpart_account=get_account(company, "2000"),
        description=f"دفعة للمورّد {supplier.name}",
        created_by=user,
    )
    payment = SupplierPayment.objects.create(
        company=company,
        branch=branch,
        supplier=supplier,
        treasury_account=treasury_account,
        treasury_transaction=txn,
        number=next_number(company, "supplier_payment_counter", "SP"),
        payment_date=payment_date,
        amount=amount,
        notes=notes,
        created_by=user,
    )
    for invoice, alloc_amount in checked_allocations:
        PaymentAllocation.objects.create(payment=payment, invoice=invoice, amount=alloc_amount)
    log_action(
        user=user,
        company=company,
        action="create",
        resource_type="supplier_payment",
        object_id=payment.pk,
        label=payment.number,
        details={"amount": str(amount), "supplier": supplier.name},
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
                    "line_total": str((qline.unit_price * line.quantity).quantize(CENT)),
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
        total = sum((l.unit_price * l.rfq_line.quantity for l in quote.lines.all()), Decimal("0")).quantize(CENT)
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


@transaction.atomic
def award_rfq(rfq: SupplierRFQ, *, quote_id, user=None) -> PurchaseOrder:
    """ترسية طلب RFQ على عرض فائز — ينشئ أمر شراء مسودة ببنود العرض.

    يُرفض إن لم يغطِّ العرض كل بنود الطلب، أو كان الطلب غير قابل
    للترسية (مُلغى/مرسّى بالفعل).
    """
    if rfq.status not in (SupplierRFQ.Status.SENT, SupplierRFQ.Status.QUOTED):
        raise ValueError("لا يمكن الترسية على طلب بهذه الحالة.")
    try:
        quote = SupplierQuote.objects.select_related("supplier").get(pk=quote_id, rfq=rfq)
    except SupplierQuote.DoesNotExist:
        raise ValueError("العرض غير موجود في هذا الطلب.")
    if quote.status == SupplierQuote.Status.DECLINED:
        raise ValueError("لا يمكن الترسية على عرض مرفوض.")
    rfq_lines = list(rfq.lines.all())
    quote_lines = {l.rfq_line_id: l for l in quote.lines.all()}
    if len(quote_lines) != len(rfq_lines):
        raise ValueError("العرض لا يغطي كل بنود الطلب — أكمل أسعاره أولًا.")
    order = PurchaseOrder.objects.create(
        company=rfq.company,
        branch=rfq.branch,
        supplier=quote.supplier,
        rfq=rfq,
        number=next_number(rfq.company, "purchase_order_counter", "PO"),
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
    quote.status = SupplierQuote.Status.AWARDED
    quote.save(update_fields=["status"])
    rfq.quotes.exclude(pk=quote.pk).filter(status=SupplierQuote.Status.SENT).update(
        status=SupplierQuote.Status.DECLINED
    )
    rfq.status = SupplierRFQ.Status.AWARDED
    rfq.save(update_fields=["status"])
    log_action(
        user=user,
        company=rfq.company,
        action="approve",
        resource_type="supplier_rfq",
        object_id=rfq.pk,
        label=rfq.number,
        details={"quote": quote.pk, "supplier": quote.supplier.name, "order": order.number, "total": str(order.total)},
    )
    return order
