"""بيانات المستند المطبوع الموحّدة لكل نوع مستند.

الورقة تُطبع في المتصفح من معاينة واحدة (components/PrintPreview في
الواجهة)، لكن ترويستها ومبالغها تُبنى هنا: الشركة، الفرع، العملة،
المبلغ بالحروف، وسطور الجدول والإجماليات. سبب البناء في الخادم:

- المبلغ بالحروف يُحسب مرة واحدة بقاعدة واحدة (printing.tafqeet) لا
  تختلف بين الواجهة والتقارير، ولا يُترك لصيغة عميل قد تنحرف.
- نطاق الشركة والفرع يُفرض هنا (branch_read_scope)، فلا تُطبع ورقة
  بمستند خارج نطاق المستخدم.
- رمز QR للفاتورة الإلكترونية حمولته تُبنى في الخادم
  (integrations.services.build_qr_payload)، فيُعاد استخدامها بدل نسخة ثانية.

كل باني يُرجع القاموس نفسه (title/company/branch/currency/meta/columns/
rows/charges/totals/amount_in_words/qr_svg)، فتقرأ الواجهة شكلًا واحدًا
لكل المستندات. `charges` بنود الإضافة/الخصم المرنة المطبقة على المستند
(فارغة لغير فاتورة البيع).
"""

import base64
import logging
import mimetypes
from decimal import Decimal

from core.numbering import display_number

from .qr import qr_svg_data_uri
from .tafqeet import amount_in_words

logger = logging.getLogger(__name__)

MONEY = Decimal("0.01")


def _money(value) -> Decimal:
    return Decimal(value or 0).quantize(MONEY)


def fmt_money(value) -> str:
    """صيغة المال في الورقة: فاصل آلاف وقرشان، بلا رمز عملة (له عموده)."""
    return f"{_money(value):,.2f}"


def fmt_qty(value) -> str:
    """الكمية على الورقة: بلا أصفار زائدة («5» لا «5.000»، و«1.25» تبقى)."""
    quantity = Decimal(value or 0)
    normalized = quantity.normalize()
    if normalized == normalized.to_integral_value():
        return f"{int(normalized)}"
    return f"{normalized:f}"


def fmt_percent(value) -> str:
    """نسبة على الورقة بلا أصفار زائدة («14» لا «14.0000»)."""
    rate = Decimal(value or 0)
    if rate == rate.to_integral_value():
        return f"{int(rate)}"
    return f"{rate.normalize():f}"


# نوع بند الإضافة/الخصم كما يُطبع على الورقة.
CHARGE_KIND_LABELS = {"ADDITION": "إضافة", "DEDUCTION": "خصم"}


# طرق الدفع كما تُطبع على الورقة (القيم المخزّنة إنجليزية).
PAYMENT_METHOD_LABELS = {
    "cash": "نقدي",
    "bank": "تحويل بنكي",
    "credit": "آجل",
    "cheque": "شيك",
    "card": "بطاقة",
    "wallet": "محفظة إلكترونية",
}


def payment_method_label(invoice) -> str:
    """اسم طريقة الدفع بالعربية، وأي قيمة غير معروفة تظهر كما هي."""
    raw = (getattr(invoice, "payment_method", "") or "").strip()
    return PAYMENT_METHOD_LABELS.get(raw, raw or "—")


def _date(value) -> str:
    """تاريخ المستند المطبوع بصيغة يوم/شهر/سنة (dd/mm/yyyy) بأرقام لاتينية.

    الورقة تُطبع للعميل، وisoformat كان يطبع 2026-12-01 — صيغة غير مصرية.
    """
    return value.strftime("%d/%m/%Y") if value else "—"


def _text(value, empty="—") -> str:
    value = (value or "").strip() if isinstance(value, str) else value
    return value if value not in (None, "") else empty


def logo_data_uri(company) -> str:
    """شعار الشركة كـdata URI لترويسة الورقة (فارغ لو لا شعار).

    يُقرأ الملف من الخادم ويُضمَّن في الورقة نفسها بدل رابط /media/ عام:
    الورقة تُطبع من المتصفح، ورابط ملف مفتوح للجميع ليس لازمًا لعرض شعار.
    """
    logo = getattr(company, "logo", None)
    if not logo:
        return ""
    try:
        with logo.open("rb") as handle:
            data = handle.read()
    except (FileNotFoundError, OSError, ValueError):
        return ""
    if not data:
        return ""
    mime = mimetypes.guess_type(logo.name)[0] or "image/png"
    return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"


def company_block(company) -> dict:
    return {
        "name": company.name,
        "name_en": company.name_en or "",
        "tax_number": company.tax_number or "",
        "phone": company.phone or "",
        "email": company.email or "",
        "address": company.address or "",
        "logo": logo_data_uri(company),
    }


def branch_block(branch) -> dict | None:
    if branch is None:
        return None
    return {"name": branch.name, "address": branch.address or "", "phone": branch.phone or ""}


def currency_block(currency) -> dict:
    if currency is None:
        return {"code": "", "name_ar": "", "symbol": ""}
    return {"code": currency.code, "name_ar": currency.name_ar, "symbol": currency.symbol or ""}


def party_block(party) -> dict | None:
    if party is None:
        return None
    return {
        "name": party.name,
        "phone": party.phone or "",
        "address": party.address or "",
        "tax_number": party.tax_number or "",
    }


def _row(*cells, strong=False) -> dict:
    return {"cells": [str(cell) for cell in cells], "strong": strong}


def _totals(rows) -> list[dict]:
    return [{"label": label, "value": fmt_money(value), "strong": bool(strong)} for label, value, strong in rows]


def _document_branch(obj, branch_path: str):
    """فرع المستند من مسار حقله (بعض المستندات تورّث فرعها من مشروعها)."""
    current = obj
    for part in branch_path.split("__"):
        current = getattr(current, part, None)
        if current is None:
            return None
    return current


# جهات الفاتورة الإلكترونية المعروفة بتسميتها الظاهرة على الورقة.
EINVOICE_AUTHORITY_LABELS = {
    "EG": ("eta", "رمز الفاتورة الإلكترونية (ETA)"),
    "SA": ("zatca", "رمز الفاتورة الإلكترونية (ZATCA)"),
}
# حالات المستند الرسمي التي يجوز أن تحمل رمزًا رسميًا. المسودة وما بعد
# الإلغاء/العكس ليست مستندًا صادرًا، فرمز رسمي عليها يوهم بأنها كذلك.
EINVOICE_QR_STATUSES = ("APPROVED", "POSTED")


def _einvoice_qr(invoice) -> tuple[str, str]:
    """(رمز QR، تسميته) — أو ("", "") لغير مستند إلكتروني.

    - بلد بلا فاتورة إلكترونية (أو غير معروف) ⇒ بلا رمز.
    - مسودة/ملغاة/معكوسة/مرفوضة ⇒ بلا رمز: الرمز الرسمي يُولَد مع المستند
      الصادر (كالختم والترقيم)، لا مع كل ورقة تُفتح للعرض.
    - الرمز الرسمي المسجَّل عند الإرسال (سجل الجهة) أولى من إعادة بنائه.
    - التسمية تتبع جهة البلد: ETA لمصر وZATCA للسعودية، لا اسم جهة واحدة.
    """
    company = invoice.company
    from countries.services import einvoice_authority

    entry = einvoice_authority((company.country or "").upper())
    if entry is None:
        return "", ""
    authority, note = entry
    if getattr(invoice, "status", "") not in EINVOICE_QR_STATUSES:
        return "", ""
    payload = ""
    try:
        from integrations.models import EInvoiceRecord

        record = EInvoiceRecord.objects.filter(sales_invoice=invoice).first()
        if record is not None and record.authority == authority and record.qr_payload:
            payload = record.qr_payload
    except Exception:  # noqa: BLE001 — غياب السجل لا يمنع الطباعة
        payload = ""
    if not payload:
        from integrations.services import build_qr_payload

        try:
            payload = build_qr_payload(invoice)
        except Exception as exc:  # noqa: BLE001 — أي فشل هنا يعني رمزًا ناقصًا
            logger.exception("تعذّر بناء رمز QR للفاتورة %s", getattr(invoice, "number", ""))
            raise ValueError(
                "تعذّر توليد رمز QR للفاتورة الإلكترونية — لا تُطبع نسخة رسمية بلا رمز. "
                f"راجع بيانات الشركة والفاتورة ثم أعد المحاولة ({type(exc).__name__})."
            ) from exc
    return qr_svg_data_uri(payload), note


def _qr_for_sales_invoice(invoice) -> str:
    """رمز QR للفاتورة الإلكترونية — سلسلة SVG أو "" لغير المستند الرسمي."""
    return _einvoice_qr(invoice)[0]


def _base(company, doc_type: str, title: str, branch, currency, template: str) -> dict:
    return {
        "doc_type": doc_type,
        "title": title,
        "template": template,
        "company": company_block(company),
        "branch": branch_block(branch),
        "currency": currency_block(currency),
        "meta": [],
        "columns": [],
        # عرض الأعمدة بالنسبة المئوية (اختياري): بطول عدد الأعمدة، فيُثبَّت
        # الجدول (table-layout: fixed) ولا يخرج عمود عن عرض الورقة. أنواع
        # لا تضبطه تبقى بعرض تلقائي كما كانت.
        "column_widths": [],
        # فهارس أعمدة الأرقام: تُحاذى في عمود واحد بأرقام جدولية.
        "numeric_columns": [],
        "rows": [],
        "charges": [],
        "totals": [],
        "amount_in_words": "",
        "qr_svg": "",
    }


def _invoice_currency(invoice, company):
    """عملة المستند ومبلغه للتفقيط: الأجنبي بعملته، وإلا عملة الشركة."""
    if invoice.currency_id and invoice.currency_id != company.currency_id and invoice.total_fc is not None:
        return invoice.currency, invoice.total_fc
    return company.currency, invoice.total


# ---------------------------------------------------------------------------
# المبيعات
# ---------------------------------------------------------------------------


def _applied_charges(invoice):
    """بنود الإضافة/الخصم المطبقة على الفاتورة: بيع/خدمة ثم نقل.

    كلاهما بنود مرنة مطبقة بعملة الفاتورة، ومجمولهما داخل الإجمالي
    الفرعي المحفوظ (retail.services.compute_invoice_totals) — فتُطبع
    سطورًا مستقلة ويُطرح صافيها من الفرعي، فلا ازدواج ولا انحراف عن
    الإجمالي المحفوظ.
    """
    return list(invoice.transport_adjustments.all()) + list(invoice.adjustments.all())


def _charge_row(adj) -> dict:
    """سطر بند إضافة/خصم على الورقة بعملة الفاتورة.

    اللقطة تحفظ الاسم والنوع والمبلغ ونسبة الضريبة وطريقة الحساب وقيمة
    التعريف وقت التطبيق؛ فالورقة تطبع «2%» التي حُسب بها المبلغ فعلًا، لا
    نسبة تعريف قد تغيّر بعد الفاتورة.
    """
    return {
        "name": _text(adj.name),
        "kind": adj.kind,
        "kind_label": CHARGE_KIND_LABELS.get(adj.kind, adj.kind),
        # النسبة تُعرض لبند نسبي فقط؛ البند المقطوع قيمته بالعملة الأساسية
        # وقت التعريف فلا تُطبع كنسبة.
        "percent": fmt_percent(adj.value) if adj.calc_type == "PERCENT" else "",
        "amount": fmt_money(adj.signed_amount),
        "tax_rate": fmt_percent(adj.tax_rate),
        "tax_amount": fmt_money(adj.signed_tax),
    }


def _sales_invoice_totals(invoice, company, charges, net_charges) -> list[tuple]:
    """سطور إجماليات فاتورة البيع بعملة الفاتورة، مرتّبة كما تُقرأ محاسبيًا.

    الترتيب: الإجمالي الفرعي للأصناف، ثم صافي بنود الإضافة/الخصم، ثم خصم
    المستند، ثم الضريبة، ثم الإجمالي. مجموع سطور الورقة يساوي الإجمالي
    المطبوع بالحرف: أصناف + صافي البنود = الإجمالي الفرعي المحفوظ، ثم
    − الخصم + الضريبة = الإجمالي.
    """
    foreign = bool(invoice.currency_id and invoice.currency_id != company.currency_id)
    if foreign and invoice.total_fc is not None:
        # الورقة بعملة الفاتورة: سطور الأصناف والبنود بها، فالإجماليات
        # أيضًا؛ والإجمالي بالأساسي يبقى سطرًا مستقلًا للقراءة المحاسبية.
        subtotal = invoice.subtotal_fc
        discount = invoice.discount_total_fc
        tax = invoice.tax_total_fc
        wht = invoice.wht_amount_fc
        total = invoice.total_fc
        base_total = invoice.total
    else:
        subtotal = invoice.subtotal
        discount = invoice.discount_total
        tax = invoice.tax_total
        wht = invoice.wht_amount
        total = invoice.total
        base_total = None
    # بلا بنود تبقى الورقة كما هي اليوم («الإجمالي الفرعي»)؛ ومع البنود
    # يتضح أن السطر للأصناف وحدها لأن صافي البنود صار سطرًا مستقبلًا.
    subtotal_label = "الإجمالي الفرعي للأصناف" if charges else "الإجمالي الفرعي"
    totals = [(subtotal_label, subtotal - net_charges, False)]
    if charges:
        totals.append(("صافي الإضافات والخصومات", net_charges, False))
    totals.append(("الخصم", discount, False))
    totals.append(("الضريبة", tax, False))
    if wht:
        totals.append(("خصم ضريبة الخصم والإضافة", wht, False))
    totals.append(("الإجمالي", total, True))
    if base_total is not None:
        totals.append(("الإجمالي بالأساسي", base_total, True))
    return totals


def build_sales_invoice(invoice, company, template: str) -> dict:
    currency, words_total = _invoice_currency(invoice, company)
    doc = _base(
        company,
        "sales_invoice",
        f"فاتورة بيع رقم {invoice.number or invoice.pk}",
        invoice.branch,
        currency,
        template,
    )
    doc["meta"] = [
        {"label": "التاريخ", "value": _date(invoice.invoice_date)},
        {"label": "تاريخ الاستحقاق", "value": _date(invoice.due_date)},
        {"label": "العميل", "value": _text(invoice.customer.name if invoice.customer_id else "")},
        {"label": "الرقم الضريبي للعميل", "value": _text(invoice.customer.tax_number if invoice.customer_id else "")},
        {"label": "طريقة الدفع", "value": payment_method_label(invoice)},
        {"label": "الحالة", "value": _text(invoice.get_status_display())},
    ]
    if invoice.currency_id and invoice.currency_id != company.currency_id:
        doc["meta"].append({"label": "سعر الصرف", "value": f"{invoice.exchange_rate}"})
    doc["columns"] = ["المنتج", "الكمية", "السعر", "الخصم", "الضريبة %", "الإجمالي"]
    doc["column_widths"] = [34, 10, 15, 12, 10, 19]
    doc["numeric_columns"] = [1, 2, 3, 4, 5]
    doc["rows"] = [
        _row(
            _text(line.description or (line.product.name if line.product_id else "")),
            fmt_qty(line.quantity),
            fmt_money(line.unit_price),
            fmt_money(line.discount_amount),
            line.tax_rate,
            fmt_money(line.line_total),
        )
        for line in invoice.lines.all()
    ]
    applied = _applied_charges(invoice)
    doc["charges"] = [_charge_row(adj) for adj in applied]
    net_charges = sum((adj.signed_amount for adj in applied), Decimal("0"))
    doc["totals"] = _totals(_sales_invoice_totals(invoice, company, doc["charges"], net_charges))
    doc["amount_in_words"] = amount_in_words(words_total, currency)
    doc["qr_svg"], doc["qr_note"] = _einvoice_qr(invoice)
    return doc


def build_sales_quotation(quotation, company, template: str) -> dict:
    doc = _base(
        company,
        "sales_quotation",
        f"عرض سعر رقم {quotation.number or quotation.pk}",
        quotation.branch,
        company.currency,
        template,
    )
    doc["meta"] = [
        {"label": "التاريخ", "value": _date(quotation.quotation_date)},
        {"label": "صالح حتى", "value": _date(quotation.valid_until)},
        {"label": "العميل", "value": _text(quotation.customer.name)},
        {"label": "الرقم الضريبي للعميل", "value": _text(quotation.customer.tax_number)},
        {"label": "الحالة", "value": _text(quotation.get_status_display())},
    ]
    doc["columns"] = ["المنتج", "الكمية", "السعر", "الخصم", "الضريبة %", "الإجمالي"]
    doc["rows"] = [
        _row(
            _text(line.product.name if line.product_id else ""),
            fmt_qty(line.quantity),
            fmt_money(line.unit_price),
            fmt_money(line.discount_amount),
            line.tax_rate,
            fmt_money(line.line_total),
        )
        for line in quotation.lines.all()
    ]
    doc["totals"] = _totals(
        [
            ("الإجمالي الفرعي", quotation.subtotal, False),
            ("الخصم", quotation.discount_total, False),
            ("الضريبة", quotation.tax_total, False),
            ("الإجمالي", quotation.total, True),
        ]
    )
    doc["amount_in_words"] = amount_in_words(quotation.total, company.currency)
    return doc


def build_sales_order(order, company, template: str) -> dict:
    doc = _base(
        company,
        "sales_order",
        f"أمر بيع رقم {order.number or order.pk}",
        order.branch,
        company.currency,
        template,
    )
    doc["meta"] = [
        {"label": "التاريخ", "value": _date(order.order_date)},
        {"label": "العميل", "value": _text(order.customer.name)},
        {"label": "الرقم الضريبي للعميل", "value": _text(order.customer.tax_number)},
        {"label": "عرض السعر", "value": _text(order.quotation.number if order.quotation_id else "")},
        {"label": "الحالة", "value": _text(order.get_status_display())},
    ]
    doc["columns"] = ["المنتج", "الكمية", "المفوتر", "المسلَّم", "السعر", "الضريبة %", "الإجمالي"]
    doc["rows"] = [
        _row(
            _text(line.product.name if line.product_id else ""),
            line.quantity,
            fmt_qty(line.invoiced_quantity),
            fmt_qty(line.delivered_quantity),
            fmt_money(line.unit_price),
            line.tax_rate,
            fmt_money(line.line_total),
        )
        for line in order.lines.all()
    ]
    doc["totals"] = _totals(
        [
            ("الإجمالي الفرعي", order.subtotal, False),
            ("الخصم", order.discount_total, False),
            ("الضريبة", order.tax_total, False),
            ("الإجمالي", order.total, True),
        ]
    )
    doc["amount_in_words"] = amount_in_words(order.total, company.currency)
    return doc


def build_sales_return(sales_return, company, template: str) -> dict:
    doc = _base(
        company,
        "sales_return",
        f"مردود بيع رقم {sales_return.number or sales_return.pk}",
        sales_return.branch,
        company.currency,
        template,
    )
    doc["meta"] = [
        {"label": "التاريخ", "value": _date(sales_return.return_date)},
        {"label": "العميل", "value": _text(sales_return.customer.name if sales_return.customer_id else "")},
        {
            "label": "الفاتورة الأصلية",
            "value": _text(sales_return.sales_invoice.number if sales_return.sales_invoice_id else ""),
        },
        {"label": "الحالة", "value": _text(sales_return.get_status_display())},
    ]
    doc["columns"] = ["المنتج", "الكمية", "السعر", "الضريبة %", "الإجمالي"]
    doc["column_widths"] = [36, 12, 18, 12, 22]
    doc["numeric_columns"] = [1, 2, 3, 4]
    doc["rows"] = [
        _row(
            _text(line.product.name if line.product_id else ""),
            fmt_qty(line.quantity),
            fmt_money(line.unit_price),
            line.tax_rate,
            fmt_money(line.line_total),
        )
        for line in sales_return.lines.all()
    ]
    totals = [
        ("الإجمالي الفرعي", sales_return.subtotal, False),
        ("الخصم", sales_return.discount_total, False),
    ]
    if sales_return.adjustments_total:
        totals.append(("تسويات", sales_return.adjustments_total, False))
        totals.append(("ضريبة التسويات", sales_return.adjustments_tax_total, False))
    totals.append(("الضريبة", sales_return.tax_total, False))
    totals.append(("الإجمالي", sales_return.total, True))
    doc["totals"] = _totals(totals)
    doc["amount_in_words"] = amount_in_words(sales_return.total, company.currency)
    return doc


def build_customer_receipt(receipt, company, template: str) -> dict:
    doc = _base(
        company,
        "customer_receipt",
        f"سند قبض رقم {receipt.number or receipt.pk}",
        receipt.branch,
        company.currency,
        template,
    )
    doc["meta"] = [
        {"label": "التاريخ", "value": _date(receipt.receipt_date)},
        {"label": "العميل", "value": _text(receipt.customer.name)},
        {
            "label": "الخزينة/البنك",
            "value": _text(receipt.treasury_account.name if receipt.treasury_account_id else ""),
        },
        {"label": "الحالة", "value": _text(receipt.get_status_display())},
    ]
    allocations = list(receipt.allocations.all())
    if allocations:
        doc["columns"] = ["الفاتورة", "المبلغ المسدد"]
        doc["column_widths"] = [62, 38]
        doc["numeric_columns"] = [1]
        doc["rows"] = [
            _row(_text(allocation.invoice.number if allocation.invoice_id else ""), fmt_money(allocation.amount))
            for allocation in allocations
        ]
    doc["totals"] = _totals([("المبلغ المحصَّل", receipt.amount, True)])
    doc["amount_in_words"] = amount_in_words(receipt.amount, company.currency)
    return doc


# ---------------------------------------------------------------------------
# المشتريات
# ---------------------------------------------------------------------------


def build_purchase_invoice(invoice, company, template: str) -> dict:
    """فاتورة شراء — نفس شكل ورقة فاتورة البيع (ترويسة الفرع والإجماليات
    والمبلغ بالحروف) لأنها المستند الذي يصل للمورّد. لا رمز QR هنا: رمز
    الفاتورة الإلكترونية (ETA) للمبيعات فقط."""
    currency, words_total = _invoice_currency(invoice, company)
    doc = _base(
        company,
        "purchase_invoice",
        f"فاتورة شراء رقم {display_number(invoice)}",
        invoice.branch,
        currency,
        template,
    )
    doc["meta"] = [
        {"label": "التاريخ", "value": _date(invoice.invoice_date)},
        {"label": "تاريخ الاستحقاق", "value": _date(invoice.due_date)},
        {"label": "المورّد", "value": _text(invoice.supplier.name)},
        {"label": "الرقم الضريبي للمورّد", "value": _text(invoice.supplier.tax_number)},
        {"label": "الحالة", "value": _text(invoice.get_status_display())},
    ]
    if invoice.journal_entry_id:
        doc["meta"].append({"label": "رقم القيد", "value": _text(getattr(invoice.journal_entry, "number", ""))})
    if invoice.currency_id and invoice.currency_id != company.currency_id:
        doc["meta"].append({"label": "سعر الصرف", "value": f"{invoice.exchange_rate}"})
    doc["columns"] = ["المنتج", "الكمية", "تكلفة الوحدة", "الضريبة %", "الإجمالي"]
    doc["column_widths"] = [36, 12, 20, 12, 20]
    doc["numeric_columns"] = [1, 2, 3, 4]
    doc["rows"] = [
        _row(
            _text(line.product.name if line.product_id else ""),
            fmt_qty(line.quantity),
            fmt_money(line.unit_cost),
            line.tax_rate,
            fmt_money(line.line_total),
        )
        for line in invoice.lines.all()
    ]
    totals = [
        ("الإجمالي الفرعي", invoice.subtotal, False),
        ("الضريبة", invoice.tax_total, False),
    ]
    if invoice.wht_amount:
        totals.append(("خصم ضريبة الخصم والإضافة", invoice.wht_amount, False))
    totals.append(("الإجمالي", invoice.total, True))
    if invoice.currency_id and invoice.currency_id != company.currency_id:
        # `invoice.total` أساسي أصلًا (والأجنبي في `total_fc`)؛ ضربه في سعر
        # الصرف مرة ثانية كان يُظهر 5,700 × 50 = 285,000 في ورقة العميل.
        totals.append(("الإجمالي بالأساسي", invoice.total, True))
    doc["totals"] = _totals(totals)
    doc["amount_in_words"] = amount_in_words(words_total, currency)
    if (invoice.notes or "").strip():
        doc["meta"].append({"label": "ملاحظات", "value": invoice.notes.strip()})
    return doc


def build_purchase_order(order, company, template: str) -> dict:
    doc = _base(
        company,
        "purchase_order",
        f"أمر شراء رقم {order.display_number}",
        order.branch,
        company.currency,
        template,
    )
    doc["meta"] = [
        {"label": "التاريخ", "value": _date(order.order_date)},
        {"label": "المورّد", "value": _text(order.supplier.name)},
        {"label": "الرقم الضريبي للمورّد", "value": _text(order.supplier.tax_number)},
        {"label": "الحالة", "value": _text(order.get_status_display())},
    ]
    doc["columns"] = ["المنتج", "الكمية", "المستلم", "سعر الوحدة", "الضريبة %", "الإجمالي"]
    doc["rows"] = [
        _row(
            _text(line.product.name if line.product_id else ""),
            fmt_qty(line.quantity),
            fmt_qty(line.received_quantity),
            fmt_money(line.unit_cost),
            line.tax_rate,
            fmt_money(line.line_total),
        )
        for line in order.lines.all()
    ]
    doc["totals"] = _totals(
        [
            ("الإجمالي الفرعي", order.subtotal, False),
            ("الضريبة", order.tax_total, False),
            ("الإجمالي", order.total, True),
        ]
    )
    doc["amount_in_words"] = amount_in_words(order.total, company.currency)
    return doc


def build_goods_receipt(receipt, company, template: str) -> dict:
    doc = _base(
        company,
        "goods_receipt",
        f"إذن استلام رقم {receipt.display_number}",
        receipt.branch,
        company.currency,
        template,
    )
    doc["meta"] = [
        {"label": "التاريخ", "value": _date(receipt.receipt_date)},
        {"label": "المورّد", "value": _text(receipt.supplier.name)},
        {
            "label": "أمر الشراء",
            "value": _text(receipt.purchase_order.display_number if receipt.purchase_order_id else ""),
        },
        {"label": "المخزن", "value": _text(receipt.warehouse.name if receipt.warehouse_id else "")},
        {"label": "المستلم", "value": _text(receipt.received_by_name)},
        {"label": "الحالة", "value": _text(receipt.get_status_display())},
    ]
    doc["columns"] = ["المنتج", "الكمية المستلمة", "سعر الوحدة", "الإجمالي", "الدفعة", "الصلاحية"]
    lines = list(receipt.lines.all())
    doc["rows"] = [
        _row(
            _text(line.product.name if line.product_id else ""),
            fmt_qty(line.received_quantity),
            fmt_money(line.unit_cost),
            fmt_money(Decimal(line.received_quantity or 0) * Decimal(line.unit_cost or 0)),
            _text(line.batch_number),
            _date(line.expiry_date),
        )
        for line in lines
    ]
    total = sum((Decimal(line.received_quantity or 0) * Decimal(line.unit_cost or 0) for line in lines), Decimal("0"))
    doc["totals"] = _totals([("قيمة المستلم", total, True)])
    doc["amount_in_words"] = amount_in_words(total, company.currency)
    return doc


def build_purchase_return(purchase_return, company, template: str) -> dict:
    doc = _base(
        company,
        "purchase_return",
        f"مردود شراء رقم {purchase_return.display_number}",
        purchase_return.branch,
        company.currency,
        template,
    )
    doc["meta"] = [
        {"label": "التاريخ", "value": _date(purchase_return.return_date)},
        {"label": "المورّد", "value": _text(purchase_return.supplier.name)},
        {
            "label": "الفاتورة الأصلية",
            "value": _text(
                purchase_return.purchase_invoice.display_number if purchase_return.purchase_invoice_id else ""
            ),
        },
        {"label": "الحالة", "value": _text(purchase_return.get_status_display())},
    ]
    doc["columns"] = ["المنتج", "الكمية", "سعر الوحدة", "الضريبة %", "الإجمالي"]
    doc["column_widths"] = [36, 12, 20, 12, 20]
    doc["numeric_columns"] = [1, 2, 3, 4]
    doc["rows"] = [
        _row(
            _text(line.product.name if line.product_id else ""),
            fmt_qty(line.quantity),
            fmt_money(line.unit_cost),
            line.tax_rate,
            fmt_money(line.line_total),
        )
        for line in purchase_return.lines.all()
    ]
    doc["totals"] = _totals(
        [
            ("الإجمالي الفرعي", purchase_return.subtotal, False),
            ("الضريبة", purchase_return.tax_total, False),
            ("الإجمالي", purchase_return.total, True),
        ]
    )
    doc["amount_in_words"] = amount_in_words(purchase_return.total, company.currency)
    return doc


def build_supplier_payment(payment, company, template: str) -> dict:
    doc = _base(
        company,
        "supplier_payment",
        f"سند صرف رقم {payment.display_number}",
        payment.branch,
        company.currency,
        template,
    )
    doc["meta"] = [
        {"label": "التاريخ", "value": _date(payment.payment_date)},
        {"label": "المورّد", "value": _text(payment.supplier.name)},
        {
            "label": "الخزينة/البنك",
            "value": _text(payment.treasury_account.name if payment.treasury_account_id else ""),
        },
        {"label": "الحالة", "value": _text(payment.get_status_display())},
    ]
    allocations = list(payment.allocations.all())
    if allocations:
        doc["columns"] = ["الفاتورة", "المبلغ المسدد"]
        doc["column_widths"] = [62, 38]
        doc["numeric_columns"] = [1]
        doc["rows"] = [
            _row(_text(allocation.invoice.number if allocation.invoice_id else ""), fmt_money(allocation.amount))
            for allocation in allocations
        ]
    doc["totals"] = _totals([("المبلغ المصروف", payment.amount, True)])
    doc["amount_in_words"] = amount_in_words(payment.amount, company.currency)
    return doc


# ---------------------------------------------------------------------------
# المحاسبة
# ---------------------------------------------------------------------------


def _account_cell(line) -> str:
    """الحساب على سطر القيد: «الكود — الاسم».

    الكود أولًا لأنه ما يقرأه المحاسب في الدليل، والاسم وحده لا يميّز
    حسابين متشابهين (مصروفات إدارية/مصروفات بيع).
    """
    account = getattr(line, "account", None)
    if account is None:
        return _text(getattr(line, "account_name", ""), "")
    code = str(getattr(account, "code", "") or "").strip()
    name = str(getattr(account, "name", "") or "").strip()
    if code and name:
        return f"{code} — {name}"
    return name or code or "—"


def _cost_center_cell(line) -> str:
    """مركز التكلفة على السطر (فارغ لسطور الميزانية التي لا مركز لها)."""
    center = getattr(line, "cost_center", None)
    if center is None:
        return ""
    code = str(getattr(center, "code", "") or "").strip()
    name = str(getattr(center, "name", "") or "").strip()
    if code and name:
        return f"{code} — {name}"
    return name or code or ""


def _creator_name(entry) -> str:
    """اسم منشئ القيد كما يُطبع في الورقة (فارغ لو حُذف المستخدم)."""
    user = getattr(entry, "created_by", None)
    if user is None:
        return ""
    full_name = getattr(user, "full_name", "") or ""
    if not full_name:
        getter = getattr(user, "get_full_name", None)
        if callable(getter):
            full_name = getter() or ""
    return str(full_name or getattr(user, "username", "") or "").strip()


def build_journal_entry(entry, company, template: str) -> dict:
    """قيد يومية — الورقة الرسمية للقيد: رقمه وتاريخه وبيانه، ثم سطوره
    (حساب/مدين/دائن/مركز تكلفة/بيان السطر)، ثم إجمالي المدين والدائن.

    لا رمز QR: القيد ليس مستندًا ضريبيًا صادرًا، والرمز الرسمي للفاتورة
    وحدها. والمبلغ بالحروف يُكتب للقيد المتوازن فقط — قيد غير متوازن (مسودة)
    لا مبلغ واحد له يُكتب بالحروف، فطبعه بالحروف سيكون ادعاءً غير صحيح.
    """
    # استيراد موضعي: الطباعة لا تعتمد على المحاسبة عند التحميل، والقيد هو
    # الوحيد الذي يحتاج تسمية مصدره العربية.
    from accounting.journal_sources import source_label

    doc = _base(
        company,
        "journal_entry",
        f"قيد يومية رقم {entry.display_number}",
        entry.branch,
        company.currency,
        template,
    )
    meta = [
        {"label": "التاريخ", "value": _date(entry.entry_date)},
        {"label": "البيان", "value": _text(entry.description)},
        {"label": "الحالة", "value": _text(entry.get_status_display())},
    ]
    label = source_label(entry.source_type)
    if label:
        meta.append({"label": "المصدر", "value": label})
    if entry.reversal_of_id:
        meta.append({"label": "عكس القيد", "value": _text(entry.reversal_of.display_number)})
    if entry.currency_id and entry.currency_id != company.currency_id:
        # المبالغ على الورقة بعملة الشركة الأساسية (كما في الدفاتر)، وعملة
        # القيد الأصلية وسعرها يُذكران للتوضيح لا للتحويل.
        meta.append({"label": "عملة القيد", "value": f"{entry.currency.code} (سعر {entry.exchange_rate})"})
    creator = _creator_name(entry)
    if creator:
        meta.append({"label": "أنشأه", "value": creator})
    doc["meta"] = meta

    # عمود «الطرف» يُضاف فقط حين يحمله سطر واحد على الأقل: الورقة التي
    # لا أطراف فيها تبقى كما هي (خمسة أعمدة) بلا عمود فارغ.
    entry_lines = list(entry.lines.all())
    partner_names = {(line.partner_name or "").strip() for line in entry_lines}
    partner_names.discard("")
    has_partner = bool(partner_names)
    if len(partner_names) == 1:
        # طرف واحد للقيد كله (فاتورة، إيصال، قيد يدوي على حساب طرف):
        # يُكتب في ترويسة الورقة كما في المستندات الأخرى.
        doc["meta"] = [*doc["meta"], {"label": "الطرف", "value": next(iter(partner_names))}]
    if has_partner:
        doc["columns"] = ["الحساب", "الطرف", "مدين", "دائن", "مركز التكلفة", "البيان"]
        doc["column_widths"] = [32, 18, 12, 12, 14, 12]
        doc["numeric_columns"] = [2, 3]
    else:
        doc["columns"] = ["الحساب", "مدين", "دائن", "مركز التكلفة", "البيان"]
        doc["column_widths"] = [38, 14, 14, 16, 18]
        doc["numeric_columns"] = [1, 2]
    rows = []
    total_debit = Decimal("0")
    total_credit = Decimal("0")
    for line in entry_lines:
        debit = _money(line.debit)
        credit = _money(line.credit)
        total_debit += debit
        total_credit += credit
        cells = [
            _account_cell(line),
            _text(line.partner_name, ""),
            fmt_money(debit),
            fmt_money(credit),
            _cost_center_cell(line),
            _text(line.description, ""),
        ]
        if not has_partner:
            # بلا عمود طرف: نفس الخمس خانات السابقة بلا خانة فارغة.
            cells = [cells[0], cells[2], cells[3], cells[4], cells[5]]
        rows.append(_row(*cells))
    doc["rows"] = rows
    doc["totals"] = _totals(
        [
            ("إجمالي المدين", total_debit, True),
            ("إجمالي الدائن", total_credit, True),
        ]
    )
    if total_debit > 0 and total_debit == total_credit:
        doc["amount_in_words"] = amount_in_words(total_debit, company.currency)
    return doc


# ---------------------------------------------------------------------------
# الشيكات والمقاولات والنقل
# ---------------------------------------------------------------------------


def build_cheque(cheque, company, template: str) -> dict:
    doc = _base(
        company,
        "cheque",
        f"شيك رقم {cheque.cheque_number}",
        cheque.branch,
        company.currency,
        template,
    )
    party = cheque.customer or cheque.supplier
    doc["meta"] = [
        {"label": "النوع", "value": _text(cheque.get_kind_display())},
        {"label": "البنك المسحوب عليه", "value": _text(cheque.bank_name)},
        {"label": "الطرف", "value": _text(party.name if party else "")},
        {"label": "تاريخ الإصدار", "value": _date(cheque.issue_date)},
        {"label": "تاريخ الاستحقاق", "value": _date(cheque.due_date)},
        {"label": "الفاتورة المرتبطة", "value": _text(cheque.related_invoice_number)},
        {"label": "الحالة", "value": _text(cheque.get_status_display())},
    ]
    doc["totals"] = _totals([("قيمة الشيك", cheque.amount, True)])
    doc["amount_in_words"] = amount_in_words(cheque.amount, company.currency)
    return doc


def build_subcontractor_certificate(certificate, company, template: str) -> dict:
    contract = certificate.contract
    project = getattr(contract, "project", None)
    branch = _document_branch(certificate, "contract__project__branch")
    doc = _base(
        company,
        "subcontractor_certificate",
        f"مستخلص مقاول باطن رقم {certificate.display_number}",
        branch,
        company.currency,
        template,
    )
    doc["meta"] = [
        {"label": "التاريخ", "value": _date(certificate.certificate_date)},
        {"label": "المشروع", "value": _text(project.name if project else "")},
        {"label": "العقد", "value": _text(contract.display_number if hasattr(contract, "display_number") else "")},
        {
            "label": "مقاول الباطن",
            "value": _text(contract.subcontractor.name if getattr(contract, "subcontractor", None) else ""),
        },
        {"label": "الحالة", "value": _text(certificate.get_status_display())},
    ]
    net = _money(certificate.amount) - _money(certificate.retention_amount)
    doc["columns"] = ["البيان", "المبلغ"]
    doc["rows"] = [
        _row("قيمة الأعمال المعتمَدة", fmt_money(certificate.amount)),
        _row("محجوز الضمان", fmt_money(certificate.retention_amount)),
    ]
    doc["totals"] = _totals(
        [
            ("قيمة الأعمال", certificate.amount, False),
            ("محجوز الضمان", certificate.retention_amount, False),
            ("الصافي المستحق", net, True),
        ]
    )
    doc["amount_in_words"] = amount_in_words(net, company.currency)
    return doc


def build_owner_settlement(settlement, company, template: str) -> dict:
    """ورقة تصفية صاحب العربية: بوالصها وكل احتجاز وخصم بنوعه حتى الصافي.

    الأعمدة تقرأ المستند لا تُحسب من جديد: البوالص التي دخلت التسوية
    بمستحقاتها واحتجازها ومصروفها، ثم كتلة إجماليات تفصل التأمين عن
    الادخار عن خصم المنبع — وهو ما تحتاجه الشركة للاطمئنان إلى ما
    احتُجز ومن أين، ولأن الورقة دليل يُسلَّم لصاحب العربية.
    """
    doc = _base(
        company,
        "owner_settlement",
        f"تصفية صاحب عربية رقم {display_number(settlement)}",
        settlement.branch,
        company.currency,
        template,
    )
    doc["meta"] = [
        {"label": "التاريخ", "value": _date(settlement.settlement_date)},
        {"label": "صاحب العربية", "value": _text(settlement.owner.name if settlement.owner_id else "")},
        {"label": "الحالة", "value": _text(settlement.get_status_display())},
        {
            "label": "الخزينة",
            "value": _text(settlement.treasury_account.name if settlement.treasury_account_id else ""),
        },
    ]
    doc["columns"] = ["البوليصة", "الخط", "المستحق", "احتجاز", "مصروف عليه"]
    doc["numeric_columns"] = [2, 3, 4]
    rows = []
    for line in settlement.lines.select_related("waybill", "waybill__shipper").all():
        waybill = line.waybill
        route = f"{waybill.origin} → {waybill.destination}"
        rows.append(
            _row(
                _text(display_number(waybill)),
                _text(route),
                fmt_money(line.entitlement),
                fmt_money(line.withholding),
                fmt_money(line.owner_extras),
            )
        )
    doc["rows"] = rows
    totals = [("إجمالي المستحق", settlement.gross_entitlement, True)]
    if _money(settlement.commission_total) > 0:
        totals.append(("العمولة", settlement.commission_total, False))
    if _money(settlement.insurance_total) > 0:
        totals.append(("تأمين محتجَز", settlement.insurance_total, False))
    if _money(settlement.savings_total) > 0:
        totals.append(("ادخار محتجَز", settlement.savings_total, False))
    if _money(settlement.wht_amount) > 0:
        totals.append((f"خصم منبع {fmt_percent(settlement.wht_rate)}%", settlement.wht_amount, False))
    for label, value in (
        ("عهد سائق مخصومة", settlement.custody_total),
        ("مطالبات مخصومة", settlement.claims_total),
        ("دفعات مقدمة مخصومة", settlement.advances_total),
        ("مصروفات على صاحب العربية", settlement.owner_extras_total),
    ):
        if _money(value) > 0:
            totals.append((label, value, False))
    totals.append(("الصافي المدفوع", settlement.net_paid, True))
    doc["totals"] = _totals(totals)
    doc["amount_in_words"] = amount_in_words(settlement.net_paid, company.currency)
    return doc


def build_waybill(waybill, company, template: str) -> dict:
    doc = _base(
        company,
        "waybill",
        f"بوليصة نقل رقم {display_number(waybill)}",
        waybill.branch,
        company.currency,
        template,
    )
    vehicle = waybill.vehicle
    driver = waybill.driver
    doc["meta"] = [
        {"label": "التاريخ", "value": _date(waybill.pickup_date)},
        {"label": "الشركة المشحون لها", "value": _text(waybill.shipper.name if waybill.shipper_id else "")},
        {"label": "من", "value": _text(waybill.origin)},
        {"label": "إلى", "value": _text(waybill.destination)},
        {
            "label": "العربية",
            "value": _text(vehicle.plate_number if vehicle is not None and hasattr(vehicle, "plate_number") else ""),
        },
        {"label": "السائق", "value": _text(driver.name if driver is not None and hasattr(driver, "name") else "")},
        {"label": "المندوب", "value": _text(waybill.delegate_name)},
        {"label": "الحالة", "value": _text(waybill.get_status_display())},
    ]
    doc["columns"] = ["البيان", "العدد", "الوزن", "القيمة"]
    doc["rows"] = [
        _row(
            _text(waybill.cargo_description),
            fmt_qty(waybill.pieces),
            fmt_qty(waybill.weight),
            fmt_money(waybill.client_price),
        ),
    ]
    totals = [("قيمة النقل", waybill.client_price, True)]
    total = _money(waybill.client_price)
    if waybill.tax_rate:
        tax = total * _money(waybill.tax_rate) / Decimal("100")
        total += tax
        totals.append((f"ضريبة القيمة المضافة ({waybill.tax_rate}%)", tax, False))
        totals.append(("الإجمالي", total, True))
    doc["totals"] = _totals(totals)
    doc["amount_in_words"] = amount_in_words(total, company.currency)
    return doc


# ---------------------------------------------------------------------------
# سجل الأنواع: النموذج + الصلاحية + مسار الفرع + الباني
# ---------------------------------------------------------------------------


class DocumentSpec:
    """وصف نوع مستند مطبوع واحد."""

    def __init__(self, label: str, model_path: str, permission: tuple, builder, branch_path: str = "branch"):
        self.label = label
        self.model_path = model_path
        self.permission = permission
        self.builder = builder
        self.branch_path = branch_path

    def model(self):
        app_label, model_name = self.model_path.split(".")
        from django.apps import apps

        return apps.get_model(app_label, model_name)

    def branch_of(self, obj):
        return _document_branch(obj, self.branch_path)


def _select_related(model, paths):
    return model.objects.select_related(*paths)


DOCUMENTS = {
    "sales_invoice": DocumentSpec(
        "فاتورة بيع",
        "retail.SalesInvoice",
        ("retail", "view"),
        build_sales_invoice,
    ),
    "purchase_invoice": DocumentSpec(
        "فاتورة شراء",
        "purchasing.PurchaseInvoice",
        ("purchasing", "view"),
        build_purchase_invoice,
    ),
    "sales_quotation": DocumentSpec(
        "عرض سعر",
        "retail.SalesQuotation",
        ("retail", "view"),
        build_sales_quotation,
    ),
    "sales_order": DocumentSpec(
        "أمر بيع",
        "retail.SalesOrder",
        ("retail", "view"),
        build_sales_order,
    ),
    "sales_return": DocumentSpec(
        "مردود بيع",
        "retail.SalesReturn",
        ("retail", "view"),
        build_sales_return,
    ),
    "customer_receipt": DocumentSpec(
        "سند قبض",
        "retail.CustomerReceipt",
        ("retail", "view"),
        build_customer_receipt,
    ),
    "purchase_order": DocumentSpec(
        "أمر شراء",
        "purchasing.PurchaseOrder",
        ("purchasing", "view"),
        build_purchase_order,
    ),
    "goods_receipt": DocumentSpec(
        "إذن استلام",
        "purchasing.GoodsReceiptNote",
        ("purchasing", "view"),
        build_goods_receipt,
    ),
    "purchase_return": DocumentSpec(
        "مردود شراء",
        "purchasing.PurchaseReturn",
        ("purchasing", "view"),
        build_purchase_return,
    ),
    "supplier_payment": DocumentSpec(
        "سند صرف",
        "purchasing.SupplierPayment",
        ("purchasing", "view"),
        build_supplier_payment,
    ),
    "journal_entry": DocumentSpec(
        "قيد يومية",
        "accounting.JournalEntry",
        ("accounting", "view"),
        build_journal_entry,
    ),
    "cheque": DocumentSpec(
        "شيك",
        "cheques.Cheque",
        ("cheques", "view"),
        build_cheque,
    ),
    "subcontractor_certificate": DocumentSpec(
        "مستخلص مقاول",
        "contracting.SubcontractorCertificate",
        ("contracting", "view"),
        build_subcontractor_certificate,
        branch_path="contract__project__branch",
    ),
    "waybill": DocumentSpec(
        "بوليصة نقل",
        "logistics.Waybill",
        ("logistics", "view"),
        build_waybill,
    ),
    "owner_settlement": DocumentSpec(
        "تصفية صاحب عربية",
        "logistics.OwnerSettlement",
        ("logistics", "view"),
        build_owner_settlement,
    ),
}


def document_payload(doc_type: str, obj, company, template: str) -> dict:
    """بيانات الورقة لنوع مستند وكائن واحد."""
    spec = DOCUMENTS[doc_type]
    return spec.builder(obj, company, template)


def fetch_document(doc_type: str, company, pk: int):
    """المستند داخل شركة المستخدم (select_related كافٍ للترويسة والسطور)."""
    spec = DOCUMENTS[doc_type]
    model = spec.model()
    queryset = _select_related(model, _SELECT_RELATED.get(doc_type, ()))
    prefetch = _PREFETCH.get(doc_type, ())
    if prefetch:
        queryset = queryset.prefetch_related(*prefetch)
    return queryset.filter(pk=pk, company=company).first()


# مسارات select_related لكل نوع: ترويسة الورقة تقرأ الطرف والفرع،
# وسطورها تُقرأ باستعلام منفصل (prefetch غير مطلوب لعدد سطور الورقة).
_SELECT_RELATED = {
    "sales_invoice": ("branch", "customer", "currency"),
    "sales_quotation": ("branch", "customer"),
    "sales_order": ("branch", "customer", "quotation"),
    "sales_return": ("branch", "customer", "sales_invoice"),
    "customer_receipt": ("branch", "customer", "treasury_account"),
    "purchase_order": ("branch", "supplier"),
    "goods_receipt": ("branch", "supplier", "purchase_order", "warehouse"),
    "purchase_return": ("branch", "supplier", "purchase_invoice"),
    "supplier_payment": ("branch", "supplier", "treasury_account"),
    "cheque": ("branch", "customer", "supplier"),
    "subcontractor_certificate": ("contract__project__branch", "contract__subcontractor"),
    "waybill": ("branch", "shipper", "vehicle", "driver"),
    "owner_settlement": ("branch", "owner", "treasury_account"),
    "journal_entry": ("branch", "currency", "reversal_of", "created_by"),
}

# سطور مستندات تُجلب مع المستند في استعلام واحد بدل استعلام لكل سطر
# (القيد قد يحمل عشرات السطور، وكل سطر يقرأ حسابه ومركز تكلفته).
_PREFETCH = {
    "journal_entry": (
        "lines__account",
        "lines__cost_center",
        "lines__customer",
        "lines__supplier",
    ),
}
