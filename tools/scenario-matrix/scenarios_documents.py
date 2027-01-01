"""سيناريوهات المصفوفة — الموجة الثانية: المبيعات والمشتريات (مسارات المستندات).

هذه الموجة تمر بمسارات المستندات الحقيقية، ففحص «Stock = مجموع أرصدة
التشغيلات» فيها هو الفحص الحاسم الفعلي: كل مستند يخصم/يزيد الكمية
والتشغيلة معًا أو يرفض.
"""

from __future__ import annotations


from harness import (
    D,
    TODAY,
    journal_balanced,
    layer_qty,
    layers_cover_stock,
    stock_equals_batches,
    stock_qty,
)


def _customer(ctx, name="عميل"):
    from partners.models import Customer

    return Customer.objects.create(
        company=ctx.company, name=f"{name} {ctx.tag}", credit_limit=D("1000000")
    )


def _supplier(ctx, name="مورد"):
    from partners.models import Supplier

    return Supplier.objects.create(company=ctx.company, name=f"{name} {ctx.tag}")


def _cash_account(ctx):
    """حساب خزينة للفواتير النقدية — الفاتورة النقدية ترفض بلا خزينة."""
    from accounting.services import get_account
    from treasury.models import TreasuryAccount

    existing = TreasuryAccount.objects.filter(company=ctx.company, kind=TreasuryAccount.Kind.CASH).first()
    if existing:
        return existing
    return TreasuryAccount.objects.create(
        company=ctx.company, name=f"صندوق {ctx.tag}", kind=TreasuryAccount.Kind.CASH, account=get_account(ctx.company, "1000")
    )


def _invoice(ctx, product, quantity, unit_price, *, customer=None, payment="CREDIT", batch=None):
    from retail.models import SalesInvoice
    from retail.services import post_sales_invoice

    ctx._n += 1
    invoice = SalesInvoice.objects.create(
        company=ctx.company,
        branch=ctx.branch,
        customer=customer or _customer(ctx),
        number=f"{ctx.tag}-SI{ctx._n}",
        invoice_date=TODAY(),
        payment_method=getattr(SalesInvoice.PaymentMethod, payment),
    )
    line = invoice.lines.create(
        product=product,
        quantity=D(str(quantity)),
        unit_price=D(str(unit_price)),
        tax_rate=D("0"),
        batch=batch,
    )
    total = D(str(quantity)) * D(str(unit_price))
    invoice.subtotal = total
    invoice.total = total
    invoice.save(update_fields=["subtotal", "total"])
    _cash_account(ctx)
    post_sales_invoice(invoice, created_by=ctx.user, warehouse=ctx.wh_a)
    return invoice, line


def sal01_credit_invoice_batch(ctx, ck):
    """بيع بفاتورة على صنف متتبع: المخزون والتشغيلة ينقصان معًا."""
    product = ctx.product(tracking="BATCH")
    batch = ctx.batch(product, "S-1", quantity=10, unit_cost=50)
    ctx.receive(product, 10, 50, batch=batch)

    invoice, _line = _invoice(ctx, product, 4, 150, batch=batch)
    ck.eq("رصيد المخزون بعد البيع", stock_qty(ctx, product), D("6"))
    stock_equals_batches(ck, ctx, product, "بيع بفاتورة")
    layers_cover_stock(ck, ctx, product, "بيع بفاتورة")
    # مفتاح القيد هو رقم الصف (pk) لا رقم المستند المعروض، وغياب القيد
    # فشل لا تخطّي (كان الفحص يمرّ أخضر بلا قيد أصلًا).
    balanced, detail = journal_balanced(ctx, "sales_invoice", invoice.pk)
    ck.true("قيد الفاتورة متوازن", balanced, detail)


def sal02_full_return_restores_stock(ctx, ck):
    """مرتجع كامل مربوط بالفاتورة يعيد الكمية والتشغيلة."""
    from retail.models import SalesReturn
    from retail.services import post_sales_return

    product = ctx.product(tracking="BATCH")
    batch = ctx.batch(product, "S-2", quantity=10, unit_cost=50)
    ctx.receive(product, 10, 50, batch=batch)
    invoice, line = _invoice(ctx, product, 4, 150, batch=batch)

    ret = SalesReturn.objects.create(
        company=ctx.company,
        branch=ctx.branch,
        customer=invoice.customer,
        sales_invoice=invoice,
        number=f"{ctx.tag}-SR1",
        return_date=TODAY(),
    )
    ret.lines.create(
        product=product,
        invoice_line=line,
        quantity=D("4"),
        unit_price=D("150"),
        tax_rate=D("0"),
        batch=batch,
    )
    post_sales_return(ret, created_by=ctx.user, warehouse=ctx.wh_a)

    ck.eq("المخزون رجع كامل", stock_qty(ctx, product), D("10"))
    ck.eq("التشغيلة رجعت", layer_qty(ctx, product), D("10"))
    stock_equals_batches(ck, ctx, product, "مرتجع كامل")


def sal03_partial_return(ctx, ck):
    """مرتجع جزئي: يعيد المبلغ المرتجع فقط ويترك الباقي مبيعًا."""
    from retail.models import SalesReturn
    from retail.services import post_sales_return

    product = ctx.product(tracking="BATCH")
    batch = ctx.batch(product, "S-3", quantity=10, unit_cost=50)
    ctx.receive(product, 10, 50, batch=batch)
    invoice, line = _invoice(ctx, product, 6, 150, batch=batch)

    ret = SalesReturn.objects.create(
        company=ctx.company,
        branch=ctx.branch,
        customer=invoice.customer,
        sales_invoice=invoice,
        number=f"{ctx.tag}-SR2",
        return_date=TODAY(),
    )
    ret.lines.create(
        product=product,
        invoice_line=line,
        quantity=D("2"),
        unit_price=D("150"),
        tax_rate=D("0"),
        batch=batch,
    )
    post_sales_return(ret, created_by=ctx.user, warehouse=ctx.wh_a)

    ck.eq("المخزون بعد المرتجع الجزئي", stock_qty(ctx, product), D("6"))
    stock_equals_batches(ck, ctx, product, "مرتجع جزئي")


def sal04_delivery_note_cancel(ctx, ck):
    """إذن تسليم مُرحّل ثم ملغى: الكمية ترجع للمخزون والتشغيلة."""
    from retail.models import DeliveryNote, DeliveryNoteLine, SalesOrder, SalesOrderLine
    from retail.services import cancel_delivery_note, post_delivery_note

    product = ctx.product(tracking="BATCH")
    batch = ctx.batch(product, "S-4", quantity=10, unit_cost=50)
    ctx.receive(product, 10, 50, batch=batch)

    ctx._n += 1
    order = SalesOrder.objects.create(
        company=ctx.company,
        branch=ctx.branch,
        customer=_customer(ctx),
        number=f"{ctx.tag}-SO{ctx._n}",
        order_date=TODAY(),
        status=SalesOrder.Status.CONFIRMED,
    )
    order_line = SalesOrderLine.objects.create(
        order=order, product=product, quantity=D("10"), unit_price=D("150"), tax_rate=D("0")
    )
    note = DeliveryNote.objects.create(
        company=ctx.company,
        branch=ctx.branch,
        sales_order=order,
        number=f"{ctx.tag}-DN{ctx._n}",
        delivery_date=TODAY(),
    )
    DeliveryNoteLine.objects.create(
        delivery_note=note, order_line=order_line, product=product, quantity=D("10"), batch=batch
    )
    post_delivery_note(note, created_by=ctx.user)
    ck.eq("المخزون بعد إذن التسليم", stock_qty(ctx, product), D("0"))

    cancel_delivery_note(note, created_by=ctx.user)
    ck.eq("المخزون بعد إلغاء الإذن", stock_qty(ctx, product), D("10"))
    stock_equals_batches(ck, ctx, product, "إلغاء إذن تسليم")


def pur01_purchase_invoice(ctx, ck):
    """فاتورة شراء: الكمية تدخل المخزون وتُنشئ طبقة تكلفة."""
    from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
    from purchasing.services import post_purchase_invoice

    product = ctx.product()
    ctx._n += 1
    invoice = PurchaseInvoice.objects.create(
        company=ctx.company,
        branch=ctx.branch,
        supplier=_supplier(ctx),
        number=f"{ctx.tag}-PI{ctx._n}",
        invoice_date=TODAY(),
    )
    PurchaseInvoiceLine.objects.create(
        invoice=invoice,
        product=product,
        quantity=D("10"),
        unit_cost=D("50"),
        tax_rate=D("0"),
    )
    post_purchase_invoice(invoice, user=ctx.user)

    ck.eq("المخزون بعد فاتورة الشراء", stock_qty(ctx, product), D("10"))
    stock_equals_batches(ck, ctx, product, "فاتورة شراء")


def pur02_goods_receipt(ctx, ck):
    """إذن استلام بكمية وتشغيلة: يدخل المخزون ثم يُعكس فيرجعه."""
    from purchasing.models import (
        GoodsReceiptLine,
        GoodsReceiptNote,
        PurchaseOrder,
        PurchaseOrderLine,
    )
    from purchasing.services import post_goods_receipt, reverse_goods_receipt

    product = ctx.product(tracking="BATCH")
    ctx._n += 1
    order = PurchaseOrder.objects.create(
        company=ctx.company,
        branch=ctx.branch,
        supplier=_supplier(ctx),
        number=f"{ctx.tag}-PO{ctx._n}",
        order_date=TODAY(),
        status=PurchaseOrder.Status.APPROVED,
    )
    pol = PurchaseOrderLine.objects.create(
        order=order, product=product, quantity=D("10"), unit_cost=D("50"), tax_rate=D("0")
    )
    grn = GoodsReceiptNote.objects.create(
        company=ctx.company,
        branch=ctx.branch,
        supplier=order.supplier,
        purchase_order=order,
        number=f"{ctx.tag}-GRN{ctx._n}",
        receipt_date=TODAY(),
    )
    GoodsReceiptLine.objects.create(
        goods_receipt=grn,
        purchase_order_line=pol,
        product=product,
        received_quantity=D("10"),
        unit_cost=D("50"),
        batch_number=f"{ctx.tag}-GB1",
    )
    post_goods_receipt(grn, user=ctx.user)
    ck.eq("المخزون بعد إذن الاستلام", stock_qty(ctx, product), D("10"))
    stock_equals_batches(ck, ctx, product, "إذن استلام")

    reverse_goods_receipt(grn, user=ctx.user)
    ck.eq("المخزون بعد عكس الإذن", stock_qty(ctx, product), D("0"))
    stock_equals_batches(ck, ctx, product, "عكس إذن استلام")


SCENARIOS_SALES = [
    ("SAL-01", "بيع بفاتورة على تشغيلة", sal01_credit_invoice_batch),
    ("SAL-02", "مرتجع كامل مربوط بالفاتورة", sal02_full_return_restores_stock),
    ("SAL-03", "مرتجع جزئي", sal03_partial_return),
    ("SAL-04", "إذن تسليم وإلغاؤه", sal04_delivery_note_cancel),
    ("PUR-01", "فاتورة شراء", pur01_purchase_invoice),
    ("PUR-02", "إذن استلام وعكسه", pur02_goods_receipt),
]
