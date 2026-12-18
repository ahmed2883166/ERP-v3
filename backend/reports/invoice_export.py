"""تصدير قوائم الفواتير (بيع/شراء) إلى Excel وCSV.

نفس محرك التقارير (export_engine) ونفس الترويسة (exporting.build_header)،
فتخرج الأرقام أرقامًا في الخلية، والعربي سليمًا، والتواريخ dd/mm/yyyy —
والملف بنفس فلاتر الشاشة ونفس نطاق الفرع لأن الاستعلام يصل مُفلترًا من
نفس get_queryset الذي تعرض به القائمة.
"""

from __future__ import annotations

from decimal import Decimal

from approvals.services import invoice_gross_before_discount

from .export_engine import DATE, MONEY, TEXT, Column, Document, Section
from .exporting import file_response, requested_format

ZERO = Decimal("0")


def _sum(rows, key):
    total = ZERO
    for row in rows:
        total += row.get(key) or ZERO
    return total


def _status_label(obj) -> str:
    getter = getattr(obj, "get_status_display", None)
    return getter() if callable(getter) else str(getattr(obj, "status", "") or "")


def _payment_label(obj) -> str:
    getter = getattr(obj, "get_payment_method_display", None)
    return getter() if callable(getter) else str(getattr(obj, "payment_method", "") or "")


def sales_invoice_document(invoices) -> Document:
    columns = [
        Column("number", "رقم الفاتورة", TEXT),
        Column("invoice_date", "التاريخ", DATE),
        Column("due_date", "تاريخ الاستحقاق", DATE),
        Column("customer_name", "العميل", TEXT),
        Column("status", "الحالة", TEXT),
        Column("payment_method", "طريقة الدفع", TEXT),
        Column("subtotal", "قبل الضريبة", MONEY),
        Column("discount_total", "الخصم", MONEY),
        Column("manual_price_discount", "خصم تعديل السعر", MONEY),
        Column("gross_before_discount", "الإجمالي قبل الخصم", MONEY),
        Column("tax_total", "الضريبة", MONEY),
        Column("total", "الإجمالي", MONEY),
    ]
    rows = []
    for invoice in invoices:
        customer = getattr(invoice, "customer", None)
        rows.append(
            {
                "number": getattr(invoice, "number", "") or "",
                "invoice_date": getattr(invoice, "invoice_date", None),
                "due_date": getattr(invoice, "due_date", None),
                "customer_name": getattr(customer, "name", "") or "بيع نقدي",
                "status": _status_label(invoice),
                "payment_method": _payment_label(invoice),
                "subtotal": getattr(invoice, "subtotal", ZERO),
                "discount_total": getattr(invoice, "discount_total", ZERO),
                "manual_price_discount": getattr(invoice, "manual_price_discount", ZERO),
                "gross_before_discount": invoice_gross_before_discount(invoice),
                "tax_total": getattr(invoice, "tax_total", ZERO),
                "total": getattr(invoice, "total", ZERO),
            }
        )
    totals = {
        "number": "الإجمالي",
        "subtotal": _sum(rows, "subtotal"),
        "discount_total": _sum(rows, "discount_total"),
        "manual_price_discount": _sum(rows, "manual_price_discount"),
        "gross_before_discount": _sum(rows, "gross_before_discount"),
        "tax_total": _sum(rows, "tax_total"),
        "total": _sum(rows, "total"),
    }
    return Document(
        title="فواتير البيع",
        sections=[Section(title="فواتير البيع", columns=columns, rows=rows, totals=totals)],
    )


def purchase_invoice_document(invoices) -> Document:
    columns = [
        Column("number", "رقم الفاتورة", TEXT),
        Column("invoice_date", "التاريخ", DATE),
        Column("due_date", "تاريخ الاستحقاق", DATE),
        Column("supplier_name", "المورّد", TEXT),
        Column("status", "الحالة", TEXT),
        Column("subtotal", "قبل الضريبة", MONEY),
        Column("tax_total", "الضريبة", MONEY),
        Column("total", "الإجمالي", MONEY),
    ]
    rows = []
    for invoice in invoices:
        supplier = getattr(invoice, "supplier", None)
        rows.append(
            {
                "number": getattr(invoice, "number", "") or "",
                "invoice_date": getattr(invoice, "invoice_date", None),
                "due_date": getattr(invoice, "due_date", None),
                "supplier_name": getattr(supplier, "name", "") or "",
                "status": _status_label(invoice),
                "subtotal": getattr(invoice, "subtotal", ZERO),
                "tax_total": getattr(invoice, "tax_total", ZERO),
                "total": getattr(invoice, "total", ZERO),
            }
        )
    totals = {
        "number": "الإجمالي",
        "subtotal": _sum(rows, "subtotal"),
        "tax_total": _sum(rows, "tax_total"),
        "total": _sum(rows, "total"),
    }
    return Document(
        title="فواتير الشراء",
        sections=[Section(title="فواتير الشراء", columns=columns, rows=rows, totals=totals)],
    )


def invoice_export_response(request, queryset, kind, *, company=None, branch=None):
    """ملف التصدير إن طُلب ?export=xlsx|csv، وإلا None ليكمل العرض العادي."""
    if requested_format(request) is None:
        return None
    if kind == "sales":
        document, key = sales_invoice_document(queryset), "sales-invoices"
    else:
        document, key = purchase_invoice_document(queryset), "purchase-invoices"
    return file_response(request, document, key, company=company, branch=branch)
