"""حالة سداد الفاتورة بجانب رقمها في مستندات التحصيل.

الشاشات التي تعرض «الفاتورة الفلانية» (شيك، سند قبض، دفعة مورّد) تعرض
حالتها أيضًا — من نفس خريطة شاشة الفواتير، فلا تتناقض شاشتان لنفس
الفاتورة. الحالة مشتقة من التخصيصات ولا تُخزَّن في حقل.
"""


def invoice_payment_statuses(company, kind, invoice_ids):
    """{معرّف الفاتورة: paid | partial | unpaid | paid_with_return | ...}.

    kind: "sales" لفاتورة بيع، "purchase" لفاتورة شراء.
    """
    ids = [pk for pk in invoice_ids if pk]
    if company is None or not ids:
        return {}
    if kind == "sales":
        from retail.models import SalesInvoice
        from retail.services import sales_invoice_payment_map

        invoices = SalesInvoice.objects.filter(company=company, pk__in=ids)
        return {pk: row.get("payment_status") for pk, row in sales_invoice_payment_map(company, invoices).items()}
    from purchasing.models import PurchaseInvoice
    from purchasing.services import purchase_invoice_payment_map

    invoices = PurchaseInvoice.objects.filter(company=company, pk__in=ids)
    return {pk: row.get("payment_status") for pk, row in purchase_invoice_payment_map(company, invoices).items()}


def attach_status(rows, statuses, id_key="invoice_id"):
    """يضع invoice_payment_status على كل سطر توزيع/تخصيص."""
    for row in rows or []:
        row["invoice_payment_status"] = statuses.get(row.get(id_key))
