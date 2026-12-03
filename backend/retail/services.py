"""خدمات التجزئة: ترحيل فاتورة مبيعات وعكسها ونقطة البيع.

قيد الفاتورة (آجلة): مدين العملاء 1100 / دائن مبيعات 4000 + ضريبة مستحقة 2100.
قيد الفاتورة (نقدي/بنك): مدين حساب الخزينة / دائن مبيعات 4000 + ضريبة 2100.
تكلفة البضاعة: مدين تكلفة مبيعات 5000 / دائن مخزون 1200 (بسعر الشراء).
العكس يعيد المخزون ويعكس القيد.
"""
import datetime
from decimal import Decimal

from django.db import transaction

from accounting.services import get_account, post_journal, reverse_journal

from .models import Product, SalesInvoice, SalesInvoiceLine, Stock

CENT = Decimal("0.01")


def compute_invoice_totals(invoice: SalesInvoice) -> SalesInvoice:
    """حساب الإجماليات من البنود (قبل الضريبة + الضريبة + الإجمالي)."""
    subtotal = Decimal("0")
    tax_total = Decimal("0")
    for line in invoice.lines.all():
        line_total = (line.quantity * line.unit_price).quantize(CENT)
        subtotal += line_total
        tax_total += (line_total * line.tax_rate / Decimal("100")).quantize(CENT)
    invoice.subtotal = subtotal.quantize(CENT)
    invoice.tax_total = tax_total.quantize(CENT)
    invoice.total = (subtotal + tax_total).quantize(CENT)
    return invoice


@transaction.atomic
def post_sales_invoice(invoice: SalesInvoice, *, created_by=None) -> SalesInvoice:
    """ترحيل فاتورة مسودة: خصم المخزون + قيد محاسبي. ذري بالكامل."""
    if invoice.status != SalesInvoice.Status.DRAFT:
        raise ValueError("لا يمكن ترحيل فاتورة ليست مسودة.")
    lines = list(invoice.lines.select_related("product").all())
    if not lines:
        raise ValueError("الفاتورة بلا بنود.")
    compute_invoice_totals(invoice)

    # 1) خصم المخزون — صف مقفول لكل منتج، والرصيد غير الكافي يرفض الترحيل.
    cogs_total = Decimal("0")
    for line in lines:
        stock = Stock.objects.select_for_update().filter(
            branch=invoice.branch, product=line.product
        ).first()
        available = stock.quantity if stock else Decimal("0")
        if available < line.quantity:
            raise ValueError(
                f"الكمية المتاحة من {line.product.name} غير كافية "
                f"(المتاح {available}، المطلوب {line.quantity})."
            )
        stock.quantity -= line.quantity
        stock.save(update_fields=["quantity"])
        cogs_total += line.quantity * line.product.purchase_price

    # 2) القيد المحاسبي.
    company = invoice.company
    if invoice.payment_method == SalesInvoice.PaymentMethod.CREDIT:
        if invoice.customer is None:
            raise ValueError("الفاتورة الآجلة تحتاج عميلًا.")
        debit_account = get_account(company, "1100")  # العملاء
    else:
        if invoice.treasury_account is None:
            raise ValueError("فاتورة النقد/البنك تحتاج حساب خزينة.")
        debit_account = invoice.treasury_account.account

    journal_lines = [
        {"account": debit_account, "debit": invoice.total, "credit": Decimal("0")},
        {"account": get_account(company, "4000"), "debit": Decimal("0"), "credit": invoice.subtotal},
    ]
    if invoice.tax_total > 0:
        journal_lines.append(
            {"account": get_account(company, "2100"), "debit": Decimal("0"), "credit": invoice.tax_total}
        )
    if cogs_total > 0:
        journal_lines.append(
            {"account": get_account(company, "5000"), "debit": cogs_total, "credit": Decimal("0")}
        )
        journal_lines.append(
            {"account": get_account(company, "1200"), "debit": Decimal("0"), "credit": cogs_total}
        )

    entry = post_journal(
        company=company,
        entry_date=invoice.invoice_date,
        description=f"فاتورة مبيعات {invoice.number}",
        lines=journal_lines,
        source_type="sales_invoice",
        source_id=str(invoice.pk),
        created_by=created_by,
    )
    invoice.journal_entry = entry
    invoice.status = SalesInvoice.Status.POSTED
    invoice.save(update_fields=["subtotal", "tax_total", "total", "journal_entry", "status"])
    return invoice


@transaction.atomic
def reverse_sales_invoice(invoice: SalesInvoice, *, created_by=None) -> SalesInvoice:
    """عكس فاتورة مرحّلة: إعادة المخزون + عكس القيد."""
    if invoice.status != SalesInvoice.Status.POSTED:
        raise ValueError("لا يمكن عكس فاتورة غير مرحّلة.")
    if invoice.journal_entry is None:
        raise ValueError("الفاتورة بلا قيد لعكسه.")
    for line in invoice.lines.select_related("product").all():
        stock, _ = Stock.objects.select_for_update().get_or_create(
            company=invoice.company, branch=invoice.branch, product=line.product,
            defaults={"quantity": Decimal("0")},
        )
        stock.quantity += line.quantity
        stock.save(update_fields=["quantity"])
    reverse_journal(invoice.journal_entry, created_by=created_by)
    invoice.status = SalesInvoice.Status.REVERSED
    invoice.save(update_fields=["status"])
    return invoice


@transaction.atomic
def pos_sale(*, company, branch, payment_method, treasury_account=None,
             items, customer=None, created_by=None) -> SalesInvoice:
    """بيع سريع (نقطة بيع): إنشاء فاتورة من items وترحيلها فورًا.

    items: قائمة {product (كائن أو id), quantity}.
    """
    from core.models import Company

    locked = Company.objects.select_for_update().get(pk=company.pk)
    locked.invoice_counter += 1
    number = f"INV-{locked.invoice_counter:05d}"
    locked.save(update_fields=["invoice_counter"])

    invoice = SalesInvoice.objects.create(
        company=company, branch=branch, customer=customer, number=number,
        invoice_date=datetime.date.today(),
        payment_method=payment_method, treasury_account=treasury_account,
        created_by=created_by,
    )
    for item in items:
        product = item["product"]
        if isinstance(product, int):
            product = Product.objects.get(pk=product, company=company)
        SalesInvoiceLine.objects.create(
            invoice=invoice, product=product,
            quantity=Decimal(str(item["quantity"])),
            unit_price=product.sale_price, tax_rate=product.tax_rate,
        )
    compute_invoice_totals(invoice)
    invoice.save(update_fields=["subtotal", "tax_total", "total"])
    return post_sales_invoice(invoice, created_by=created_by)
