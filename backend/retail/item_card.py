"""كارت الصنف: كل ما يخص صنفًا واحدًا في رد واحد.

تفاصيل الصنف وصورته، مخزونه في كل مخزن بقيمته الدفترية، إجمالي
الوارد والصادر، حركاته (تاريخ/مستند/عميل أو مورد/مخزن/كمية/سعر/رصيد
بعد الحركة)، من اشترى ومن ورّد، آخر الأسعار، والربحية.

مصدر الحركات الوحيد StockMovement (نفس دفتر الحركة)، والرصيد بعد كل
حركة يُحسب تراكميًا من أول حركة حتى مع فلاتر العرض — الفلتر يخفي
صفوفًا ولا يعيد حساب الرصيد من الصفر. سعر الحركة: سعر البيع لحركة
البيع وسعر الشراء لحركة الاستلام (من بنود المستند المصدر)، وإلا تكلفة
الوحدة المسجلة على الحركة نفسها.
"""

from decimal import Decimal, ROUND_HALF_UP

from django.db.models import Count, Max, Sum
from django.db.models.functions import Coalesce, TruncDate
from django.utils import timezone

from .models import SalesInvoice, SalesInvoiceLine, Stock, StockMovement

CENT = Decimal("0.01")
ZERO = Decimal("0")

# أسماء المستندات المصدر بالعربية لعرضها في عمود «المستند».
SOURCE_LABELS = {
    "sales_invoice": "فاتورة بيع",
    "sales_invoice_reverse": "عكس فاتورة بيع",
    "sales_return": "مرتجع مبيعات",
    "sales_return_reverse": "عكس مرتجع مبيعات",
    "purchase_invoice": "فاتورة شراء",
    "purchase_invoice_line": "فاتورة شراء",
    "purchase_return": "مرتجع مشتريات",
    "purchase_return_reversal": "عكس مرتجع مشتريات",
    "goods_receipt": "إذن استلام",
    "goods_receipt_line": "إذن استلام",
    "delivery_note": "إذن تسليم",
    "delivery_note_cancel": "إلغاء إذن تسليم",
    "opening_stock": "رصيد افتتاحي",
    "stock_adjustment": "تسوية مخزون",
    "stock_adjustment_reversal": "عكس تسوية مخزون",
    "stock_count_session": "جرد مخزون",
    "stock_transfer": "تحويل مخزون",
    "stock_transfer_receipt": "استلام تحويل",
    "nrv_assessment": "تخفيض قيمة مخزون",
}


def _money(value):
    return str((value or ZERO).quantize(CENT, rounding=ROUND_HALF_UP))


def _qty(value):
    return str((value or ZERO).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP))


def _doc_maps(company, product, movements):
    """خريطة (نوع المصدر، رقمه) ← (رقم المستند، اسم الشريك، سعر الوحدة).

    تُبنى باستعلام واحد لكل نوع مستند ظهر في الحركات، لا استعلام لكل حركة.
    """
    ids = {}
    for mv in movements:
        if mv.source_type and mv.source_id:
            ids.setdefault(mv.source_type, set()).add(mv.source_id)
    result = {}

    def put(source_type, source_id, number, partner, price):
        result[(source_type, str(source_id))] = (number, partner, price)

    def nums(values):
        # source_id قد يكون رقم المستند نفسه (ترحيل البيع يكتب INV-00001)
        # لا pk — بحث pk__in بقيمة غير رقمية يرفع ValueError (500).
        return {v for v in values if str(v).isdigit()}

    if "sales_invoice" in ids or "sales_invoice_reverse" in ids:
        wanted = ids.get("sales_invoice", set()) | ids.get("sales_invoice_reverse", set())
        lines = SalesInvoiceLine.objects.filter(invoice_id__in=nums(wanted), product=product).select_related(
            "invoice", "invoice__customer"
        )
        by_invoice = {}
        for line in lines:
            by_invoice.setdefault(line.invoice_id, []).append(line)
        # حركات مصدرها رقم الفاتورة لا معرفها: تُحل بالرقم وتُسجَّل بمفتاحه.
        by_number = {}
        for line in SalesInvoiceLine.objects.filter(
            invoice__number__in=wanted - nums(wanted),
            invoice__company=company,
            product=product,
        ).select_related("invoice", "invoice__customer"):
            by_number.setdefault(line.invoice.number, []).append(line)
        for number_key, rows in by_number.items():
            invoice = rows[0].invoice
            total_qty = sum((r.quantity for r in rows), ZERO)
            price = (
                sum((r.quantity * r.unit_price for r in rows), ZERO) / total_qty if total_qty else rows[0].unit_price
            )
            partner = invoice.customer.name if invoice.customer_id else None
            for source_type in ("sales_invoice", "sales_invoice_reverse"):
                put(source_type, number_key, invoice.number, partner, price)
        for invoice_id, rows in by_invoice.items():
            invoice = rows[0].invoice
            total_qty = sum((r.quantity for r in rows), ZERO)
            price = (
                sum((r.quantity * r.unit_price for r in rows), ZERO) / total_qty if total_qty else rows[0].unit_price
            )
            partner = invoice.customer.name if invoice.customer_id else None
            for source_type in ("sales_invoice", "sales_invoice_reverse"):
                put(source_type, invoice_id, invoice.number or f"#{invoice_id}", partner, price)

    if "sales_return" in ids or "sales_return_reverse" in ids:
        from .models import SalesReturn, SalesReturnLine

        wanted = ids.get("sales_return", set()) | ids.get("sales_return_reverse", set())
        returns = {
            r.pk: r for r in SalesReturn.objects.filter(pk__in=nums(wanted), company=company).select_related("customer")
        }
        prices = {}
        for line in SalesReturnLine.objects.filter(sales_return_id__in=nums(wanted), product=product):
            prices.setdefault(line.sales_return_id, line.unit_price)
        for return_id, ret in returns.items():
            partner = ret.customer.name if ret.customer_id else None
            for source_type in ("sales_return", "sales_return_reverse"):
                put(source_type, return_id, ret.number or f"#{return_id}", partner, prices.get(return_id))

    purchase_types = {"purchase_invoice", "purchase_invoice_line", "purchase_return", "purchase_return_reversal"}
    if ids.keys() & purchase_types:
        from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine, PurchaseReturn, PurchaseReturnLine

        invoice_ids = nums(ids.get("purchase_invoice", set()))
        line_ids = nums(ids.get("purchase_invoice_line", set()))
        if line_ids:
            for line in PurchaseInvoiceLine.objects.filter(pk__in=line_ids, product=product).select_related(
                "invoice", "invoice__supplier"
            ):
                put(
                    "purchase_invoice_line",
                    line.pk,
                    line.invoice.number or f"#{line.invoice_id}",
                    line.invoice.supplier.name,
                    line.base_unit_cost(),
                )
                invoice_ids.add(str(line.invoice_id))
        if invoice_ids:
            prices = {}
            for line in PurchaseInvoiceLine.objects.filter(invoice_id__in=invoice_ids, product=product):
                prices.setdefault(line.invoice_id, line.base_unit_cost())
            for invoice in PurchaseInvoice.objects.filter(pk__in=invoice_ids, company=company).select_related(
                "supplier"
            ):
                put(
                    "purchase_invoice",
                    invoice.pk,
                    invoice.number or f"#{invoice.pk}",
                    invoice.supplier.name,
                    prices.get(invoice.pk),
                )
        return_ids = nums(ids.get("purchase_return", set()) | ids.get("purchase_return_reversal", set()))
        if return_ids:
            prices = {}
            for line in PurchaseReturnLine.objects.filter(purchase_return_id__in=return_ids, product=product):
                prices.setdefault(line.purchase_return_id, line.unit_cost)
            for ret in PurchaseReturn.objects.filter(pk__in=return_ids, company=company).select_related("supplier"):
                for source_type in ("purchase_return", "purchase_return_reversal"):
                    put(
                        source_type,
                        ret.pk,
                        ret.number or f"#{ret.pk}",
                        ret.supplier.name if ret.supplier_id else None,
                        prices.get(ret.pk),
                    )

    if "goods_receipt" in ids or "goods_receipt_line" in ids:
        from purchasing.models import GoodsReceiptLine, GoodsReceiptNote

        line_ids = nums(ids.get("goods_receipt_line", set()))
        receipt_ids = nums(ids.get("goods_receipt", set()))
        if line_ids:
            for line in GoodsReceiptLine.objects.filter(pk__in=line_ids, product=product).select_related(
                "goods_receipt", "goods_receipt__supplier"
            ):
                receipt = line.goods_receipt
                put(
                    "goods_receipt_line",
                    line.pk,
                    getattr(receipt, "number", "") or f"#{receipt.pk}",
                    receipt.supplier.name if receipt.supplier_id else None,
                    getattr(line, "unit_cost", None),
                )
                receipt_ids.add(str(receipt.pk))
        if receipt_ids:
            for receipt in GoodsReceiptNote.objects.filter(pk__in=receipt_ids, company=company).select_related(
                "supplier"
            ):
                put(
                    "goods_receipt",
                    receipt.pk,
                    getattr(receipt, "number", "") or f"#{receipt.pk}",
                    receipt.supplier.name if receipt.supplier_id else None,
                    None,
                )

    if "delivery_note" in ids or "delivery_note_cancel" in ids:
        from .models import DeliveryNote

        wanted = ids.get("delivery_note", set()) | ids.get("delivery_note_cancel", set())
        for note in DeliveryNote.objects.filter(pk__in=nums(wanted), company=company):
            customer = getattr(note, "customer", None)
            for source_type in ("delivery_note", "delivery_note_cancel"):
                put(
                    source_type,
                    note.pk,
                    note.number or f"#{note.pk}",
                    customer.name if customer is not None else None,
                    None,
                )
    return result


def _partners(company, product, branch):
    """من اشترى (فواتير بيع مرحّلة) ومن ورّد (فواتير شراء مرحّلة)."""
    sale_lines = SalesInvoiceLine.objects.filter(
        product=product,
        invoice__company=company,
        invoice__status=SalesInvoice.Status.POSTED,
        invoice__customer__isnull=False,
    )
    if branch is not None:
        sale_lines = sale_lines.filter(invoice__branch=branch)
    buyers = [
        {
            "partner_name": row["invoice__customer__name"],
            "quantity": _qty(row["quantity"]),
            "amount": _money(row["amount"]),
            "documents": row["documents"],
            "last_date": row["last_date"].isoformat() if row["last_date"] else None,
            "last_price": None,
        }
        for row in sale_lines.values("invoice__customer__name")
        .annotate(
            quantity=Sum("quantity"),
            amount=Sum("line_total"),
            documents=Count("invoice", distinct=True),
            last_date=Max("invoice__invoice_date"),
        )
        .order_by("-amount")
    ]
    # آخر سعر بيع لكل عميل: أحدث بند مرحّل له.
    last_prices = {}
    for line in sale_lines.select_related("invoice", "invoice__customer").order_by(
        "invoice__invoice_date", "invoice_id", "id"
    ):
        last_prices[line.invoice.customer.name] = line.unit_price
    for buyer in buyers:
        price = last_prices.get(buyer["partner_name"])
        buyer["last_price"] = _money(price) if price is not None else None

    from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine

    purchase_lines = PurchaseInvoiceLine.objects.filter(
        product=product,
        invoice__company=company,
        invoice__status=PurchaseInvoice.Status.POSTED,
    )
    if branch is not None:
        purchase_lines = purchase_lines.filter(invoice__branch=branch)
    suppliers = [
        {
            "partner_name": row["invoice__supplier__name"],
            "quantity": _qty(row["quantity"]),
            "amount": _money(row["amount"]),
            "documents": row["documents"],
            "last_date": row["last_date"].isoformat() if row["last_date"] else None,
            "last_price": None,
        }
        for row in purchase_lines.values("invoice__supplier__name")
        .annotate(
            quantity=Sum("quantity"),
            amount=Sum("line_total"),
            documents=Count("invoice", distinct=True),
            last_date=Max("invoice__invoice_date"),
        )
        .order_by("-amount")
    ]
    last_purchase = {}
    for line in purchase_lines.select_related("invoice", "invoice__supplier").order_by(
        "invoice__invoice_date", "invoice_id", "id"
    ):
        last_purchase[line.invoice.supplier.name] = line.base_unit_cost()
    for supplier in suppliers:
        price = last_purchase.get(supplier["partner_name"])
        supplier["last_price"] = _money(price) if price is not None else None
    return buyers, suppliers


def item_card(
    company,
    product,
    *,
    branch=None,
    date_from=None,
    date_to=None,
    warehouse_id=None,
    direction=None,
    partner_query="",
    can_view_cost=True,
):
    """رد كارت الصنف كاملًا. branch=None يعني كل الفروع (لمن يملكها)."""
    stock_rows = Stock.objects.filter(company=company, product=product).select_related("branch", "warehouse")
    if branch is not None:
        stock_rows = stock_rows.filter(branch=branch)
    stock_by_warehouse = []
    total_qty = ZERO
    total_value = ZERO
    for row in stock_rows.order_by("branch__name", "warehouse__name"):
        value = row.book_value or ZERO
        total_qty += row.quantity
        total_value += value
        stock_by_warehouse.append(
            {
                "warehouse_id": row.warehouse_id,
                "warehouse_name": row.warehouse.name if row.warehouse_id else "بدون مخزن محدد",
                "branch_name": row.branch.name,
                "quantity": _qty(row.quantity),
                "average_cost": _money(value / row.quantity) if can_view_cost and row.quantity else None,
                "value": _money(value) if can_view_cost else None,
            }
        )
    average_cost = (total_value / total_qty) if total_qty else None

    movements_qs = (
        StockMovement.objects.filter(company=company, product=product)
        .annotate(ledger_date=Coalesce("movement_date", TruncDate("created_at")))
        .select_related("branch", "warehouse")
        .order_by("ledger_date", "id")
    )
    if branch is not None:
        movements_qs = movements_qs.filter(branch=branch)
    movements = list(movements_qs)
    doc_map = _doc_maps(company, product, movements)

    rows = []
    running = ZERO
    quantity_in = ZERO
    quantity_out = ZERO
    query = (partner_query or "").strip()
    for mv in movements:
        running += mv.quantity
        number, partner, price = doc_map.get((mv.source_type, mv.source_id), (None, None, None))
        if price is None:
            price = mv.unit_cost
        label = SOURCE_LABELS.get(mv.source_type, mv.get_kind_display())
        document = f"{number}" if number else (f"#{mv.source_id}" if mv.source_id else "—")
        date = mv.movement_date or timezone.localtime(mv.created_at).date()
        if date_from and date.isoformat() < str(date_from):
            continue
        if date_to and date.isoformat() > str(date_to):
            continue
        if warehouse_id and str(mv.warehouse_id or "") != str(warehouse_id):
            continue
        if direction == "in" and mv.quantity <= 0:
            continue
        if direction == "out" and mv.quantity >= 0:
            continue
        if query and query not in (partner or "") and query not in document:
            continue
        if mv.quantity > 0:
            quantity_in += mv.quantity
        elif mv.quantity < 0:
            quantity_out += -mv.quantity
        rows.append(
            {
                "id": mv.pk,
                "date": date.isoformat(),
                "kind": mv.kind,
                "kind_display": mv.get_kind_display(),
                "direction": "in" if mv.quantity > 0 else "out" if mv.quantity < 0 else "zero",
                "quantity": _qty(abs(mv.quantity)),
                "signed_quantity": _qty(mv.quantity),
                "unit_price": _money(price),
                "warehouse_name": mv.warehouse.name if mv.warehouse_id else "بدون مخزن محدد",
                "branch_name": mv.branch.name,
                "document": document,
                "document_label": label,
                "partner_name": partner,
                "balance_after": _qty(running),
            }
        )
    # الأحدث أولًا للعرض؛ الرصيد بعد كل حركة محسوب بترتيبها الزمني.
    rows.reverse()

    buyers, suppliers = _partners(company, product, branch)

    sale_lines = SalesInvoiceLine.objects.filter(
        product=product, invoice__company=company, invoice__status=SalesInvoice.Status.POSTED
    )
    if branch is not None:
        sale_lines = sale_lines.filter(invoice__branch=branch)
    revenue = sale_lines.aggregate(total=Sum("line_total"))["total"] or ZERO
    cogs = sale_lines.aggregate(total=Sum("cogs_amount"))["total"] or ZERO
    gross = revenue - cogs
    margin = (gross / revenue * 100) if revenue else None

    last_sale = sale_lines.order_by("-invoice__invoice_date", "-invoice_id", "-id").first()
    from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine

    purchase_lines = PurchaseInvoiceLine.objects.filter(
        product=product, invoice__company=company, invoice__status=PurchaseInvoice.Status.POSTED
    )
    if branch is not None:
        purchase_lines = purchase_lines.filter(invoice__branch=branch)
    last_purchase = purchase_lines.order_by("-invoice__invoice_date", "-invoice_id", "-id").first()

    return {
        "product": {
            "id": product.pk,
            "name": product.name,
            "sku": product.sku,
            "barcode": product.barcode,
            "unit": product.base_unit.name if product.base_unit_id else product.unit,
            "category_name": product.category.name if product.category_id else None,
            "sale_price": _money(product.sale_price),
            "purchase_price": _money(product.purchase_price) if can_view_cost else None,
            "average_cost": _money(average_cost) if can_view_cost and average_cost is not None else None,
            "tax_rate": str(product.tax_rate),
            "is_service": product.is_service,
            "has_image": bool(product.image),
        },
        "stock_by_warehouse": stock_by_warehouse,
        "totals": {
            "quantity": _qty(total_qty),
            "value": _money(total_value) if can_view_cost else None,
            "quantity_in": _qty(quantity_in),
            "quantity_out": _qty(quantity_out),
        },
        "movements": rows,
        "buyers": buyers,
        "suppliers": suppliers,
        "last_prices": {
            "last_sale_price": _money(last_sale.unit_price) if last_sale else None,
            "last_sale_date": last_sale.invoice.invoice_date.isoformat() if last_sale else None,
            "last_purchase_price": _money(last_purchase.base_unit_cost()) if last_purchase else None,
            "last_purchase_date": last_purchase.invoice.invoice_date.isoformat() if last_purchase else None,
        },
        "profitability": {
            "revenue": _money(revenue),
            "cogs": _money(cogs) if can_view_cost else None,
            "gross_profit": _money(gross) if can_view_cost else None,
            "margin_percent": _money(margin) if can_view_cost and margin is not None else None,
        },
    }
