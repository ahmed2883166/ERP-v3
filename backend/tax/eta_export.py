"""شيت إقرار القيمة المضافة بصيغة مصلحة الضرائب المصرية (نموذج ١٠).

البرنامج يعبّي نفس ملفي المصلحة الرسميين (مستندات المبيعات ومستندات
المشتريات) بأرقامه، جاهزين للرفع على البوابة، مثل إقرار المرتبات.

الملفات الأصلية محفوظة كما نزّلناها من eta.gov.eg في ``eta_templates``،
والكتابة تبدأ من الصف ٣ فلا يتغيّر عمود ولا ترتيب ولا قائمة تحقق: صف ١
عناوين عربية، صف ٢ الأسماء التقنية (DOC_TYP_S … TOTAL)، والبيانات بعده.

كل الأكواد أدناه مأخوذة من قوائم التحقق (Data Validation) داخل ملفي
المصلحة نفسيهما، لأن صفحة النماذج لا تنشر دليلًا للأكواد:
- نوع المستند مبيعات: 1 فاتورة، 2 إشعار إضافة، 3 إشعار خصم، 5 مستهلك
  نهائي محلي، 6 جهة حكومية، 7 و8 مستهلك نهائي أجنبي.
- نوع المستند مشتريات: 1 فاتورة، 2 إشعار إضافة، 3 إشعار خصم، 4 إذن إفراج.
- نوع الضريبة: 1 سلع عامة، 2 سلع جدول (المشتريات: 1 فقط).
- نوع سلع الجدول: 0 لا يوجد، 1 جدول أول، 2 جدول ثاني (المشتريات: 0).
- نوع البيان مبيعات: 3 سلعة، 4 خدمة، 5 تسويات (مع نوع مستند 2 أو 3).
- نوع البيان مشتريات: 1 محلي، 2 مستورد، 5 تسويات.
- نوع السلعة مشتريات: 3 سلع، 4 خدمات، 5 آلات ومعدات، 6 أجزاء آلات، 7 إعفاءات.

المبالغ هنا بالجنيه دائمًا: فاتورة بعملة أجنبية تُحوَّل بسعر صرفها
المخزَّن على الفاتورة، وهو نفس ما يقرأه إقرار القيمة المضافة الداخلي.

هذا الملف تصدير فقط: لا يحسب ضريبة من جديد ولا يغيّر أي رقم محاسبي.
الأرقام من البنود كما رُحّلت، والمجاميع تُطابَق مع أرقام الإقرار في
``reconcile`` حتى يرى المستخدم بعينه أي فرق ومن أين جاء.
"""

from __future__ import annotations

import datetime
import io
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from openpyxl import load_workbook

from core.excel import neutralise_formula_cells

CENT = Decimal("0.01")
TEMPLATE_DIR = Path(__file__).resolve().parent / "eta_templates"
SALES_TEMPLATE = TEMPLATE_DIR / "Sales_Template.xlsx"
PURCHASE_TEMPLATE = TEMPLATE_DIR / "Purchase_Template.xlsx"
# صف ١ عناوين وصف ٢ أسماء تقنية في ملفي المصلحة — البيانات من صف ٣.
DATA_START_ROW = 3
COLUMN_COUNT = 24
XLSX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

# نوع المستند
DOC_SALES_INVOICE = 1
DOC_CREDIT_ADD = 2
DOC_CREDIT_DEDUCT = 3
DOC_PURCHASE_INVOICE = 1
DOC_LOCAL_CONSUMER = 5
DOC_GOVERNMENT = 6
# نوع الضريبة
TAX_TYPE_GENERAL = 1
TAX_TYPE_SCHEDULE = 2
# نوع البيان
STAT_GOODS = 3
STAT_SERVICE = 4
STAT_ADJUSTMENT = 5
PURCHASE_STAT_LOCAL = 1
PURCHASE_STAT_IMPORTED = 2
# نوع السلعة (مشتريات)
COMM_GOODS = 3
COMM_SERVICE = 4

DATE_FORMAT = "%d.%m.%Y"


def _money(value) -> Decimal:
    """قيمة نقدية بالقرش (نصف لأعلى) — كل مبلغ في الشيت قرشان لا كسور."""
    return Decimal(str(value or "0")).quantize(CENT, rounding=ROUND_HALF_UP)


def eta_tax_category(rate) -> Decimal:
    """فئة الضريبة (TAX_CAT): النسبة كما هي — قرار مؤقت.

    ملف المصلحة لا ينشر قائمة قيم لهذا العمود (لا قائمة تحقق ولا شرح)،
    فالقيمة هنا provisional: تُكتب النسبة (14 أو 5 أو 0). كل استعمال
    يمرّ من هذه الدالة وحدها، فلو ثبت من البوابة أنها كود فئة (1، 2، …)
    يتغيّر سطر واحد هنا ولا يتغيّر شيء آخر.
    """
    return _money(rate)


def _allocate(total: Decimal, weights: list) -> list:
    """توزيع مبلغ على أوزان بأكبر البواقي — نفس قاعدة المستندات.

    مجموع الحصص = المبلغ بالضبط، فلا يظهر فرق قرش بين صفوف الشيت
    ومجموع الفاتورة.
    """
    total = _money(total)
    weights = [Decimal(str(w or "0")) for w in weights]
    base = sum(weights, Decimal("0"))
    if not weights:
        return []
    if base == 0:
        return [Decimal("0")] * len(weights)
    raw = [total * w / base for w in weights]
    shares = [r.quantize(CENT, rounding=ROUND_HALF_UP) for r in raw]
    diff = total - sum(shares, Decimal("0"))
    if diff:
        order = sorted(
            range(len(weights)),
            key=lambda i: raw[i] - shares[i],
            reverse=True,
        )
        step = CENT if diff > 0 else -CENT
        for i in range(int((abs(diff) / CENT))):
            shares[order[i % len(order)]] += step
    return shares


def _line_is_service(product) -> bool:
    return bool(getattr(product, "is_service", False))


def _statement_types(product) -> tuple:
    """(نوع البيان، نوع السلعة): خدمة 4، وسلع 3."""
    if _line_is_service(product):
        return STAT_SERVICE, COMM_SERVICE
    return STAT_GOODS, COMM_GOODS


def _schedule_type(product) -> int:
    """نوع سلع الجدول من الصنف (0/1/2) — حقل اختياري، الافتراضي 0."""
    try:
        value = int(getattr(product, "schedule_goods_type", 0) or 0)
    except (TypeError, ValueError):
        return 0
    return value if value in (0, 1, 2) else 0


def _tax_type(line) -> int:
    """نوع الضريبة: كود جدول = 2، وأي كود آخر = 1 (سلع عامة).

    بنود المرتجع بلا كود ضريبي على السطر نفسه — الكود يُقرأ من بند
    الفاتورة الأصلية، وإلا صار كل مرتجع «سلع عامة» حتى لو كان جدولًا.
    """
    code = getattr(line, "tax_code", None)
    if code is None:
        code = getattr(getattr(line, "invoice_line", None), "tax_code", None)
    category = getattr(code, "category", None)
    if category == "SCHEDULE":
        return TAX_TYPE_SCHEDULE
    return TAX_TYPE_GENERAL


def _date_text(value) -> str:
    """التاريخ بصيغة المصلحة DD.MM.YYYY (كما في وصف عمود التاريخ)."""
    if isinstance(value, datetime.datetime):
        value = value.date()
    if not isinstance(value, datetime.date):
        return ""
    return value.strftime(DATE_FORMAT)


def _unit_name(line) -> str:
    unit = getattr(line, "unit", None)
    if unit is not None:
        return getattr(unit, "name", "") or ""
    product = getattr(line, "product", None)
    return getattr(product, "unit", "") or ""


def _product_name(line) -> str:
    product = getattr(line, "product", None)
    name = getattr(product, "name", "") or ""
    description = (getattr(line, "description", "") or "").strip()
    return name or description


def _product_code(line) -> str:
    product = getattr(line, "product", None)
    return getattr(product, "sku", "") or ""


def _clean(value) -> str:
    """نص خلية بلا فواصل أسطر — البوابة ترفض الفواصل داخل الأسماء."""
    text = "" if value is None else str(value)
    return " ".join(text.split())


def _row(
    *,
    doc_type,
    tax_type,
    schedule_type,
    number,
    party_name,
    party_tax_no,
    party_file_no,
    address,
    national_id,
    phone,
    date_text,
    product_name,
    product_code,
    statement_type,
    commodity_type,
    unit,
    unit_price,
    quantity,
    gross,
    discount,
    net,
    tax,
    total,
    tax_rate,
) -> list:
    """صف واحد بالترتيب الرسمي للأعمدة الـ24 (عمود لكل خانة)."""
    return [
        doc_type,
        tax_type,
        schedule_type,
        _clean(number),
        _clean(party_name),
        _clean(party_tax_no),
        _clean(party_file_no),
        _clean(address),
        _clean(national_id),
        _clean(phone),
        date_text,
        _clean(product_name),
        _clean(product_code),
        statement_type,
        commodity_type,
        _clean(unit),
        float(_money(unit_price)),
        float(eta_tax_category(tax_rate)),
        float(quantity or 0),
        float(_money(gross)),
        float(_money(discount)),
        float(_money(net)),
        float(_money(tax)),
        float(_money(total)),
    ]


def _invoice_rate(invoice, company) -> Decimal:
    """سعر تحويل الفاتورة إلى الجنيه (١ للفاتورة بالعملة الأساسية)."""
    currency_id = getattr(invoice, "currency_id", None)
    if currency_id in (None, getattr(company, "currency_id", None)):
        return Decimal("1")
    return Decimal(str(getattr(invoice, "exchange_rate", None) or "1"))


def _party(customer) -> dict:
    """بيانات الطرف (عميل/مورّد) كما تكتبها خانات الشيت."""
    return {
        "name": getattr(customer, "name", "") or "",
        "tax_no": getattr(customer, "tax_number", "") or "",
        "file_no": "",
        "address": getattr(customer, "address", "") or "",
        "national_id": getattr(customer, "national_id", "") or "",
        "phone": getattr(customer, "phone", "") or "",
    }


def _sales_doc_type(invoice) -> int:
    """نوع المستند: فاتورة برقم ضريبي للعميل = 1، وإلا مستهلك نهائي محلي 5."""
    customer = getattr(invoice, "customer", None)
    if customer is not None and (getattr(customer, "tax_number", "") or "").strip():
        return DOC_SALES_INVOICE
    return DOC_LOCAL_CONSUMER


def _sales_document_rows(invoice, company, *, doc_type, statement_type, date_value=None) -> list:
    """صفوف فاتورة/مرتجع بيع واحد — سطر لكل بند.

    الأساس والضريبة بنفس قاعدة الترحيل: صافي البند ناقص حصته من خصم
    المستند، ثم النسبة المخزنة على البند. أي فرق قرش بين مجموع البنود
    وضريبة المستند المخزنة يُردّ على أكبر بند، فيطابق الشيت الفاتورة.
    """
    party = _party(getattr(invoice, "customer", None))
    rate = _invoice_rate(invoice, company)
    lines = list(invoice.lines.all())
    if not lines:
        return []
    totals = [getattr(line, "line_total", Decimal("0")) or Decimal("0") for line in lines]
    foreign = rate != Decimal("1")
    header_discount = (
        getattr(invoice, "discount_total_fc", None) if foreign else getattr(invoice, "discount_total", None)
    )
    header_discount = _money(header_discount)
    shares = _allocate(header_discount, totals) if header_discount else [Decimal("0")] * len(lines)
    built = []
    for line, share in zip(lines, shares):
        base_fc = (getattr(line, "line_total", Decimal("0")) or Decimal("0")) - share
        tax_fc = (base_fc * (getattr(line, "tax_rate", Decimal("0")) or Decimal("0")) / Decimal("100")).quantize(
            CENT, rounding=ROUND_HALF_UP
        )
        net = _money(base_fc * rate)
        tax = _money(tax_fc * rate)
        quantity = getattr(line, "quantity", Decimal("0")) or Decimal("0")
        unit_price = getattr(line, "unit_price", Decimal("0")) or Decimal("0")
        gross = _money(quantity * unit_price * rate)
        discount = gross - net
        if discount < 0:
            discount = Decimal("0")
        built.append(
            {
                "line": line,
                "unit_price": unit_price * rate,
                "quantity": quantity,
                "gross": gross,
                "discount": discount,
                "net": net,
                "tax": tax,
            }
        )
    # فرق التقريب: مجموع ضريبة البنود = ضريبة المستند المخزنة بالقرش.
    stored_tax = _money(getattr(invoice, "tax_total", Decimal("0")))
    diff = stored_tax - sum((item["tax"] for item in built), Decimal("0"))
    if diff:
        target = max(built, key=lambda item: item["net"])
        target["tax"] += diff
    rows = []
    for item in built:
        line = item["line"]
        product = getattr(line, "product", None)
        stat, comm = _statement_types(product)
        rows.append(
            _row(
                doc_type=doc_type,
                tax_type=_tax_type(line),
                schedule_type=_schedule_type(product),
                number=getattr(invoice, "number", ""),
                party_name=party["name"] or ("مستهلك نهائي" if doc_type == DOC_LOCAL_CONSUMER else ""),
                party_tax_no=party["tax_no"],
                party_file_no=party["file_no"],
                address=party["address"],
                national_id=party["national_id"],
                phone=party["phone"],
                date_text=_date_text(date_value or getattr(invoice, "invoice_date", None)),
                product_name=_product_name(line),
                product_code=_product_code(line),
                statement_type=statement_type or stat,
                commodity_type=comm,
                unit=_unit_name(line),
                unit_price=item["unit_price"],
                quantity=item["quantity"],
                gross=item["gross"],
                discount=item["discount"],
                net=item["net"],
                tax=item["tax"],
                total=item["net"] + item["tax"],
                tax_rate=getattr(line, "tax_rate", Decimal("0")),
            )
        )
    return rows


def _reversal_date(doc, period_start, period_end):
    """تاريخ قيد العكس داخل الفترة — الشيت يؤرّخ الإشعار يوم العكس."""
    entry = getattr(doc, "journal_entry", None)
    if entry is None:
        return None
    reversal = (
        entry.reversals.filter(entry_date__gte=period_start, entry_date__lte=period_end).order_by("entry_date").first()
    )
    return reversal.entry_date if reversal is not None else None


def _party_notes(party, doc_label, notes, *, doc_type, net) -> None:
    """ملاحظات التحقق على بيانات الطرف — تظهر في تقرير المطابقة."""
    tax_no = (party["tax_no"] or "").strip()
    if doc_type == DOC_SALES_INVOICE and len(tax_no) != 9:
        notes.append(
            {
                "level": "warning",
                "text": f"{doc_label}: الرقم الضريبي للعميل «{tax_no or 'فارغ'}» ليس ٩ أرقام — البوابة ترفض نوع المستند 1 بدونه.",
            }
        )
    if not party["address"]:
        notes.append({"level": "warning", "text": f"{doc_label}: عنوان الطرف فارغ، وهو عمود إلزامي في الشيت."})
    if doc_type == DOC_LOCAL_CONSUMER and net <= Decimal("50000") and not party["national_id"]:
        notes.append(
            {
                "level": "info",
                "text": f"{doc_label}: الرقم القومي فارغ — إلزامي لفاتورة مستهلك نهائي محلي صافيها ٥٠٬٠٠٠ جم أو أقل.",
            }
        )


def collect_sales(company, period_start, period_end) -> dict:
    """صفوف شيت المبيعات: فواتير البيع المرحّلة + المرتجعات + عكس فواتير سابقة.

    المستند المعكوس داخل نفس الفترة لا يظهر أصلًا (ضريبته أُلغيت في نفس
    الشهر)، وفاتورة شهر سابق عُكست هذا الشهر تظهر إشعار خصم بتاريخ العكس
    — نفس منطق إقرار القيمة المضافة الداخلي، فتتطابق المجاميع.
    """
    from reports.services import _reversed_within_period
    from retail.models import SalesInvoice, SalesReturn

    notes = []
    rows = []
    invoices = (
        SalesInvoice.objects.filter(
            company=company,
            status__in=("POSTED", "REVERSED"),
            invoice_date__gte=period_start,
            invoice_date__lte=period_end,
        )
        .select_related("customer", "journal_entry")
        .prefetch_related("lines__product", "lines__unit", "lines__tax_code")
        .order_by("invoice_date", "pk")
    )
    reversed_docs = list(
        _reversed_within_period(SalesInvoice, company, period_start, period_end).select_related(
            "customer", "journal_entry"
        )
    )
    reversed_ids = {doc.pk for doc in reversed_docs}
    for invoice in invoices:
        if invoice.pk in reversed_ids:
            continue
        party = _party(invoice.customer)
        doc_type = _sales_doc_type(invoice)
        doc_rows = _sales_document_rows(invoice, company, doc_type=doc_type, statement_type=None)
        if not doc_rows:
            continue
        net = sum(Decimal(str(row[21])) for row in doc_rows)
        _party_notes(party, f"فاتورة بيع {invoice.number or invoice.pk}", notes, doc_type=doc_type, net=net)
        rows.extend(doc_rows)
    for invoice in reversed_docs:
        # عكس فاتورة من شهر سابق: إشعار خصم (3) بنوع بيان تسويات (5).
        if invoice.invoice_date and period_start <= invoice.invoice_date <= period_end:
            continue
        reversal_date = _reversal_date(invoice, period_start, period_end)
        if reversal_date is None:
            continue
        doc_rows = _sales_document_rows(
            invoice,
            company,
            doc_type=DOC_CREDIT_DEDUCT,
            statement_type=STAT_ADJUSTMENT,
            date_value=reversal_date,
        )
        if doc_rows:
            notes.append(
                {
                    "level": "info",
                    "text": f"فاتورة بيع {invoice.number or invoice.pk} عُكست يوم {_date_text(reversal_date)} — أُدرجت إشعار خصم بقيمتها.",
                }
            )
            rows.extend(doc_rows)
    returns = (
        SalesReturn.objects.filter(
            company=company,
            status__in=("POSTED", "REVERSED"),
            return_date__gte=period_start,
            return_date__lte=period_end,
        )
        .select_related("customer", "journal_entry")
        # بند المرتجع لا حقل tax_code له: الكود من بند الفاتورة الأصلية.
        .prefetch_related("lines__product", "lines__unit", "lines__invoice_line__tax_code")
        .order_by("return_date", "pk")
    )
    reversed_returns = {doc.pk for doc in _reversed_within_period(SalesReturn, company, period_start, period_end)}
    for doc in returns:
        if doc.pk in reversed_returns:
            continue
        doc_rows = _sales_document_rows(
            doc,
            company,
            doc_type=DOC_CREDIT_DEDUCT,
            statement_type=STAT_ADJUSTMENT,
            date_value=doc.return_date,
        )
        if doc_rows:
            notes.append(
                {
                    "level": "info",
                    "text": f"مرتجع بيع {doc.number or doc.pk} — أُدرج إشعار خصم بنوع بيان تسويات.",
                }
            )
            rows.extend(doc_rows)
    return {
        "rows": rows,
        "count": len(rows),
        "totals": _rows_totals(rows),
        "notes": notes,
    }


def _row_sign(row) -> int:
    """إشارة الصف في مجاميع الإقرار: الإشعارات (2 إضافة، 3 خصم) تُخصم.

    المبالغ داخل الشيت موجبة دائمًا كما تطلب المصلحة، والاتجاه من نوع
    المستند: إشعار خصم (مرتجع) يقلّل المبيعات/المشتريات، وإشعار إضافة
    يزيدها. جمع العمود بلا إشارة كان يجعل المرتجع يزيد الإقرار بدل أن
    ينقصه (٣٥ + ١٤ = ٤٩ بدل ٣٥ − ١٤ = ٢١).
    """
    return -1 if row[0] in (DOC_CREDIT_ADD, DOC_CREDIT_DEDUCT) else 1


def _rows_totals(rows) -> dict:
    """مجاميع الشيت بإشارة نوع المستند (الصافي 22 والضريبة 23 والإجمالي 24)."""
    net = sum((_row_sign(row) * Decimal(str(row[21])) for row in rows), Decimal("0"))
    tax = sum((_row_sign(row) * Decimal(str(row[22])) for row in rows), Decimal("0"))
    total = sum((_row_sign(row) * Decimal(str(row[23])) for row in rows), Decimal("0"))
    return {"net": _money(net), "tax": _money(tax), "total": _money(total)}


def _purchase_document_rows(doc, company, *, doc_type, statement_type, date_value, discount_fc) -> list:
    """صفوف فاتورة/مرتجع شراء — سطر لكل بند بالجنيه.

    صافي البند = الكمية × تكلفة الوحدة − خصم البند − حصته من خصم المورّد،
    والضريبة على الصافي بالنسبة المخزنة على البند: نفس قاعدة الترحيل
    (purchasing.services.compute_totals)، ثم يُردّ فرق القرش إلى أكبر بند
    حتى يساوي مجموع الشيت ضريبة المستند المخزنة.
    """
    from purchasing.services import line_discount_shares

    party = _party(getattr(doc, "supplier", None))
    rate = _invoice_rate(doc, company)
    lines = list(doc.lines.all())
    if not lines:
        return []
    nets = []
    for line in lines:
        discount = getattr(line, "discount_amount", Decimal("0")) or Decimal("0")
        quantity = getattr(line, "quantity", Decimal("0")) or Decimal("0")
        unit_cost = getattr(line, "unit_cost", Decimal("0")) or Decimal("0")
        nets.append((quantity * unit_cost - discount).quantize(CENT, rounding=ROUND_HALF_UP))
    shares = line_discount_shares(lines, _money(discount_fc)) if discount_fc else [Decimal("0")] * len(lines)
    built = []
    for line, net_fc, share in zip(lines, nets, shares):
        base_fc = net_fc - share
        tax_fc = (base_fc * (getattr(line, "tax_rate", Decimal("0")) or Decimal("0")) / Decimal("100")).quantize(
            CENT, rounding=ROUND_HALF_UP
        )
        quantity = getattr(line, "quantity", Decimal("0")) or Decimal("0")
        unit_cost = getattr(line, "unit_cost", Decimal("0")) or Decimal("0")
        gross = _money(quantity * unit_cost * rate)
        net = _money(base_fc * rate)
        discount = gross - net
        if discount < 0:
            discount = Decimal("0")
        built.append(
            {
                "line": line,
                "unit_price": unit_cost * rate,
                "quantity": quantity,
                "gross": gross,
                "discount": discount,
                "net": net,
                "tax": _money(tax_fc * rate),
            }
        )
    stored_tax = _money(getattr(doc, "tax_total", Decimal("0")))
    diff = stored_tax - sum((item["tax"] for item in built), Decimal("0"))
    if diff:
        target = max(built, key=lambda item: item["net"])
        target["tax"] += diff
    rows = []
    for item in built:
        line = item["line"]
        product = getattr(line, "product", None)
        stat, comm = _statement_types(product)
        rows.append(
            _row(
                doc_type=doc_type,
                tax_type=TAX_TYPE_GENERAL,
                schedule_type=0,
                number=_purchase_number(doc),
                party_name=party["name"],
                party_tax_no=party["tax_no"],
                party_file_no=party["file_no"],
                address=party["address"],
                national_id=party["national_id"],
                phone=party["phone"],
                date_text=_date_text(date_value),
                product_name=_product_name(line),
                product_code=_product_code(line),
                statement_type=statement_type or stat,
                commodity_type=comm,
                unit=_unit_name(line),
                unit_price=item["unit_price"],
                quantity=item["quantity"],
                gross=item["gross"],
                discount=item["discount"],
                net=item["net"],
                tax=item["tax"],
                total=item["net"] + item["tax"],
                tax_rate=getattr(line, "tax_rate", Decimal("0")),
            )
        )
    return rows


def _purchase_number(doc) -> str:
    """رقم فاتورة المورّد إن كُتب، وإلا رقم البرنامج (لا نتركه فارغًا)."""
    supplier_number = (getattr(doc, "supplier_invoice_number", "") or "").strip()
    return supplier_number or (getattr(doc, "number", "") or "")


def collect_purchases(company, period_start, period_end) -> dict:
    """صفوف شيت المشتريات: فواتير الشراء المرحّلة + المرتجعات + عكس فواتير سابقة."""
    from purchasing.models import PurchaseInvoice, PurchaseReturn
    from purchasing.services import invoice_discount_fc, purchase_return_discount_fc
    from reports.services import _reversed_within_period

    notes = []
    rows = []
    invoices = (
        PurchaseInvoice.objects.filter(
            company=company,
            status__in=("POSTED", "REVERSED"),
            invoice_date__gte=period_start,
            invoice_date__lte=period_end,
        )
        .select_related("supplier", "journal_entry")
        .prefetch_related("lines__product", "lines__unit", "lines__tax_code")
        .order_by("invoice_date", "pk")
    )
    reversed_docs = list(
        _reversed_within_period(PurchaseInvoice, company, period_start, period_end).select_related(
            "supplier", "journal_entry"
        )
    )
    reversed_ids = {doc.pk for doc in reversed_docs}
    for invoice in invoices:
        if invoice.pk in reversed_ids:
            continue
        doc_rows = _purchase_document_rows(
            invoice,
            company,
            doc_type=DOC_PURCHASE_INVOICE,
            statement_type=PURCHASE_STAT_LOCAL,
            date_value=invoice.invoice_date,
            discount_fc=invoice_discount_fc(invoice),
        )
        if not doc_rows:
            continue
        party = _party(invoice.supplier)
        if not (invoice.supplier_invoice_number or "").strip():
            notes.append(
                {
                    "level": "warning",
                    "text": f"فاتورة شراء {invoice.number or invoice.pk}: رقم فاتورة المورّد فارغ — كُتب رقم البرنامج بدلًا منه.",
                }
            )
        _party_notes(
            party,
            f"فاتورة شراء {invoice.number or invoice.pk}",
            notes,
            doc_type=DOC_PURCHASE_INVOICE,
            net=sum((Decimal(str(row[21])) for row in doc_rows), Decimal("0")),
        )
        rows.extend(doc_rows)
    for invoice in reversed_docs:
        if invoice.invoice_date and period_start <= invoice.invoice_date <= period_end:
            continue
        reversal_date = _reversal_date(invoice, period_start, period_end)
        if reversal_date is None:
            continue
        doc_rows = _purchase_document_rows(
            invoice,
            company,
            doc_type=DOC_CREDIT_DEDUCT,
            statement_type=STAT_ADJUSTMENT,
            date_value=reversal_date,
            discount_fc=invoice_discount_fc(invoice),
        )
        if doc_rows:
            notes.append(
                {
                    "level": "info",
                    "text": f"فاتورة شراء {invoice.number or invoice.pk} عُكست يوم {_date_text(reversal_date)} — أُدرجت إشعار خصم بقيمتها.",
                }
            )
            rows.extend(doc_rows)
    returns = (
        PurchaseReturn.objects.filter(
            company=company,
            status__in=("POSTED", "REVERSED"),
            return_date__gte=period_start,
            return_date__lte=period_end,
        )
        .select_related("supplier", "purchase_invoice", "journal_entry")
        .prefetch_related("lines__product", "lines__unit", "lines__invoice_line__tax_code")
        .order_by("return_date", "pk")
    )
    reversed_returns = {doc.pk for doc in _reversed_within_period(PurchaseReturn, company, period_start, period_end)}
    for doc in returns:
        if doc.pk in reversed_returns:
            continue
        doc_rows = _purchase_document_rows(
            doc,
            company,
            doc_type=DOC_CREDIT_DEDUCT,
            statement_type=STAT_ADJUSTMENT,
            date_value=doc.return_date,
            discount_fc=purchase_return_discount_fc(getattr(doc, "purchase_invoice", None), list(doc.lines.all())),
        )
        if doc_rows:
            notes.append(
                {
                    "level": "info",
                    "text": f"مرتجع شراء {doc.number or doc.pk} — أُدرج إشعار خصم بنوع بيان تسويات.",
                }
            )
            rows.extend(doc_rows)
    return {"rows": rows, "count": len(rows), "totals": _rows_totals(rows), "notes": notes}


def _write_rows(template_path, rows) -> bytes:
    """قالب المصلحة كما هو + الصفوف من صف ٣، ثم بايتات الملف."""
    workbook = load_workbook(template_path)
    sheet = workbook.worksheets[0]
    sheet.sheet_view.rightToLeft = True
    for offset, row in enumerate(rows):
        excel_row = DATA_START_ROW + offset
        for column, value in enumerate(row, start=1):
            cell = sheet.cell(row=excel_row, column=column, value=value)
            if column in (17, 20, 21, 22, 23, 24):
                cell.number_format = "#,##0.00"
        neutralise_formula_cells(sheet[excel_row])
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def sales_file_name(period_key: str) -> str:
    return f"ETA-VAT-Sales-{period_key}.xlsx"


def purchase_file_name(period_key: str) -> str:
    return f"ETA-VAT-Purchases-{period_key}.xlsx"


def build_sales_file(company, period_start, period_end) -> tuple:
    """(بايتات شيت المبيعات، نتيجة التجميع) — جاهز للرفع على البوابة."""
    collected = collect_sales(company, period_start, period_end)
    return _write_rows(SALES_TEMPLATE, collected["rows"]), collected


def build_purchase_file(company, period_start, period_end) -> tuple:
    """(بايتات شيت المشتريات، نتيجة التجميع)."""
    collected = collect_purchases(company, period_start, period_end)
    return _write_rows(PURCHASE_TEMPLATE, collected["rows"]), collected


def _extra_sales_components(company, period_start, period_end) -> list:
    """بنود الإقرار الداخلي التي لا سطور فواتير لها في شيت المصلحة."""
    from reports.services import _contracting_tax_totals, _medical_tax_totals, _restaurant_tax_totals
    from retail.services import customer_advance_tax_events

    components = []
    for label, data in (
        ("مستخلصات مقاولات", _contracting_tax_totals(company, period_start, period_end)),
        ("فواتير زيارات طبية", _medical_tax_totals(company, period_start, period_end)),
        ("طلبات مطعم", _restaurant_tax_totals(company, period_start, period_end)),
    ):
        tax = _money(data.get("tax") or 0)
        if tax:
            components.append(
                {
                    "name": label,
                    "tax": str(tax),
                    "note": "ضريبة في الإقرار الداخلي بلا سطر فاتورة في الشيت — لا تُرفع هنا.",
                }
            )
    advances = customer_advance_tax_events(company, period_start, period_end)
    advances_tax = _money(advances.get("tax") or 0)
    if advances_tax:
        components.append(
            {
                "name": "دفعات مقدمة من العملاء",
                "tax": str(advances_tax),
                "note": "ضريبة استحقت يوم القبض — لا سطر فاتورة لها في الشيت.",
            }
        )
    return components


def _extra_purchase_components(company, period_start, period_end) -> list:
    """ضريبة مشتريات غير قابلة للاسترداد: في الشيت، وخارج صافي الإقرار."""
    from purchasing.models import PurchaseInvoice, PurchaseReturn
    from reports.services import _purchase_tax_split

    invoices = _purchase_tax_split(PurchaseInvoice, company, period_start, period_end, "invoice_date")
    returns = _purchase_tax_split(PurchaseReturn, company, period_start, period_end, "return_date")
    non_rec = _money(invoices["non_recoverable"]) - _money(returns["non_recoverable"])
    if not non_rec:
        return []
    return [
        {
            "name": "ضريبة مشتريات غير قابلة للاسترداد",
            "tax": str(non_rec),
            "note": "مدرجة في شيت المشتريات (هي ضريبة الفاتورة) وغير محسوبة في ضريبة مدخلات الإقرار — تُرسمل على المخزون.",
        }
    ]


def reconcile(company, vat_return) -> dict:
    """مطابقة ملفات الشيت مع أرقام الإقرار الداخلي، بالقرش وسبب كل فرق."""
    start = vat_return.period_start
    end = vat_return.period_end
    sales = collect_sales(company, start, end)
    purchases = collect_purchases(company, start, end)
    sales_extra = _extra_sales_components(company, start, end)
    purchase_extra = _extra_purchase_components(company, start, end)
    sales_file_tax = sales["totals"]["tax"]
    purchase_file_tax = purchases["totals"]["tax"]
    sales_return_tax = _money(vat_return.output_tax)
    purchase_return_tax = _money(vat_return.input_tax)
    sales_diff = sales_file_tax + sum((Decimal(item["tax"]) for item in sales_extra), Decimal("0")) - sales_return_tax
    purchase_diff = (
        purchase_file_tax + sum((Decimal(item["tax"]) for item in purchase_extra), Decimal("0")) - purchase_return_tax
    )
    return {
        "period_key": vat_return.period_key,
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "sales": {
            "rows": sales["count"],
            "file_tax": str(sales_file_tax),
            "file_net": str(sales["totals"]["net"]),
            "return_tax": str(sales_return_tax),
            "difference": str(_money(sales_diff)),
            "components": sales_extra,
            "notes": sales["notes"],
            "file_name": sales_file_name(vat_return.period_key),
        },
        "purchases": {
            "rows": purchases["count"],
            "file_tax": str(purchase_file_tax),
            "file_net": str(purchases["totals"]["net"]),
            "return_tax": str(purchase_return_tax),
            "difference": str(_money(purchase_diff)),
            "components": purchase_extra,
            "notes": purchases["notes"],
            "file_name": purchase_file_name(vat_return.period_key),
        },
        "matched": _money(sales_diff) == 0 and _money(purchase_diff) == 0,
    }
