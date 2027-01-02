"""فحص سلامة البيانات المحاسبية — **قراءة فقط، بلا أي إصلاح تلقائي**.

الأمر `check_data_integrity` يعرض جدول فروق بالأرقام لكل شركة (وكل فرع)
في سبعة فحوص:

1. كمية طبقات التكلفة مقابل كمية رصيد المخزون لكل (فرع، مخزن، صنف).
2. تقييم المخزون من الطبقات مقابل القيمة الدفترية للصفوف مقابل رصيد
   حساب المخزون (1200 أو الحساب المربوط) لكل فرع.
3. كشف المورّد (من المستندات) مقابل رصيد حساب الموردين (2000) لكل مورّد.
4. رصيد العميل (من المستندات) مقابل رصيد حساب العملاء (1100) لكل عميل.
5. أي قيد فعّال غير متوازن (مدين ≠ دائن).
6. أي مستند مرحّل من غير قيد، أو قيد يشير إلى مستند غير موجود.
7. أي قيد فعّال في فترة مقفلة أو بتاريخ مستقبلي.

قواعد ثابتة:
- لا كتابة على قاعدة البيانات. التشغيل كله داخل معاملة تُلغى في النهاية
  (`transaction.set_rollback(True)`)، فأي `get_or_create` عرضي في دالة
  مساعدة يُطرح ولا يُثبَّت.
- الفرق يُعلَن ولا يُسوّى: هذا تقرير للمحاسب، لا مصلّح بيانات.
- `--json` للاستخدام الآلي: نفس الأرقام بلا تنسيق نصّي.
"""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP

from django.apps import apps
from django.db.models import Sum
from django.utils import timezone

from core.clock import today as clock_today

from accounting.models import ChartOfAccount, JournalEntry
from accounting.services import EFFECTIVE_STATUSES, branch_line_q, effective_journal_lines, linked_account_code
from retail.accounts import account_tree_ids

CENT = Decimal("0.01")
QTY = Decimal("0.001")

# المستندات التي يجب أن يكون لكل مستند مرحّل منها قيد. النموذج والحقل
# يُقرآن من سجل التطبيقات فلا استيراد دائري، والاسم يظهر في التقرير.
DOCUMENT_REGISTRY: tuple[tuple[str, str], ...] = (
    ("فاتورة بيع", "retail.SalesInvoice"),
    ("مرتجع بيع", "retail.SalesReturn"),
    ("إذن تسليم", "retail.DeliveryNote"),
    ("تسوية مخزون", "retail.StockAdjustment"),
    ("تقييم مخزون (NRV)", "retail.InventoryValuationAssessment"),
    ("فاتورة شراء", "purchasing.PurchaseInvoice"),
    ("مرتجع شراء", "purchasing.PurchaseReturn"),
    ("دفعة مورّد", "purchasing.SupplierPayment"),
)

CHECK_TITLES: dict[str, str] = {
    "layer_quantity": "كمية طبقات التكلفة مقابل كمية رصيد المخزون",
    "inventory_value": "تقييم المخزون (الطبقات) مقابل القيمة الدفترية وحساب المخزون",
    "supplier_balance": "كشف المورّد مقابل رصيد حساب الموردين (2000)",
    "customer_balance": "رصيد العميل مقابل رصيد حساب العملاء (1100)",
    "unbalanced_entries": "قيود غير متوازنة (مدين ≠ دائن)",
    "documents": "مستندات مرحّلة بلا قيد وقيود بلا مستند",
    "periods": "قيود في فترة مقفلة أو بتاريخ مستقبلي",
}

CHECK_ORDER: tuple[str, ...] = tuple(CHECK_TITLES)


def _money(value) -> str:
    return str(Decimal(value or "0").quantize(CENT, rounding=ROUND_HALF_UP))


def _qty(value) -> str:
    return str(Decimal(value or "0").quantize(QTY, rounding=ROUND_HALF_UP))


def _result(check: str, rows: list[dict], *, warnings: list[str] | None = None, extra: dict | None = None) -> dict:
    payload = {
        "check": check,
        "title": CHECK_TITLES[check],
        "rows": rows,
        "rows_with_difference": sum(1 for row in rows if row.get("needs_review")),
        "ok": not any(row.get("needs_review") for row in rows),
    }
    if warnings:
        payload["warnings"] = warnings
    if extra:
        payload.update(extra)
    return payload


def _default_warehouse_ids(company) -> dict:
    from warehouses.models import Warehouse

    return dict(Warehouse.objects.filter(company=company, is_default=True).values_list("branch_id", "pk"))


def check_layer_quantity(company, branch_id=None) -> dict:
    """كمية الطبقات مقابل كمية صف المخزون — لكل (فرع، مخزن، صنف).

    صف مخزون بلا مخزن يُقارن بمخزن الفرع الافتراضي: محرك التكلفة نفسه
    يحلّ المخزن المفقود إلى الافتراضي، فمقارنته بمفتاح NULL كانت
    ستُظهر كل صف قديم كفرق وهمي.
    """
    from retail.models import Stock, StockCostLayer

    default_wh = _default_warehouse_ids(company)

    def _key(branch, warehouse, product):
        return (branch, warehouse if warehouse is not None else default_wh.get(branch), product)

    stock_qs = Stock.objects.filter(company=company)
    layer_qs = StockCostLayer.objects.filter(company=company)
    if branch_id:
        stock_qs = stock_qs.filter(branch_id=branch_id)
        layer_qs = layer_qs.filter(branch_id=branch_id)

    stock_map = defaultdict(Decimal)
    for row in stock_qs.values("branch_id", "warehouse_id", "product_id").annotate(total=Sum("quantity")):
        stock_map[_key(row["branch_id"], row["warehouse_id"], row["product_id"])] += row["total"] or Decimal("0")
    layer_map = defaultdict(Decimal)
    for row in layer_qs.values("branch_id", "warehouse_id", "product_id").annotate(total=Sum("quantity")):
        layer_map[_key(row["branch_id"], row["warehouse_id"], row["product_id"])] += row["total"] or Decimal("0")

    keys = set(stock_map) | set(layer_map)
    if not keys:
        return _result("layer_quantity", [])

    from core.models import Branch
    from retail.models import Product
    from warehouses.models import Warehouse

    branch_names = dict(Branch.objects.filter(company=company).values_list("pk", "name"))
    warehouse_names = dict(Warehouse.objects.filter(company=company).values_list("pk", "name"))
    product_names = dict(
        Product.objects.filter(company=company, pk__in={key[2] for key in keys}).values_list("pk", "name")
    )

    rows = []
    for key in sorted(keys, key=lambda item: (str(item[0]), str(item[1]), str(item[2]))):
        stock_qty = stock_map.get(key, Decimal("0"))
        layer_qty = layer_map.get(key, Decimal("0"))
        difference = (layer_qty - stock_qty).quantize(QTY, rounding=ROUND_HALF_UP)
        if difference == 0:
            continue
        rows.append(
            {
                "branch_id": key[0],
                "branch_name": branch_names.get(key[0], ""),
                "warehouse_id": key[1],
                "warehouse_name": warehouse_names.get(key[1], "") or "—",
                "product_id": key[2],
                "product_name": product_names.get(key[2], ""),
                "stock_quantity": _qty(stock_qty),
                "layers_quantity": _qty(layer_qty),
                "difference": _qty(difference),
                "needs_review": True,
            }
        )
    return _result("layer_quantity", rows)


def check_inventory_value(company, branch_id=None) -> dict:
    """قيمة الطبقات مقابل القيمة الدفترية مقابل رصيد حساب المخزون — لكل فرع.

    حساب المخزون ليس 1200 وحده: شجرته كلها (حساب فرعي مثل «مخزون مواد
    طبية») وأي حساب مخزون مربوط بفئة أو صنف، كما في تقرير المطابقة.
    """
    from retail.accounts import account_tree_ids as _tree_ids
    from retail.models import Stock, StockCostLayer

    root_code = linked_account_code(company, "inventory_account", "1200")
    account_ids = _tree_ids(company, (root_code,))
    linked = set(ChartOfAccount.objects.filter(company=company, code=root_code).values_list("pk", flat=True))
    account_ids |= linked

    layer_rows = StockCostLayer.objects.filter(company=company)
    stock_rows = Stock.objects.filter(company=company)
    lines = effective_journal_lines(company).filter(account_id__in=account_ids)
    if branch_id:
        layer_rows = layer_rows.filter(branch_id=branch_id)
        stock_rows = stock_rows.filter(branch_id=branch_id)
        lines = lines.filter(branch_line_q(branch_id))

    layer_value = defaultdict(Decimal)
    for row in layer_rows.values("branch_id", "quantity", "unit_cost"):
        layer_value[row["branch_id"]] += (row["quantity"] or Decimal("0")) * (row["unit_cost"] or Decimal("0"))
    book_value = defaultdict(Decimal)
    for row in stock_rows.values("branch_id").annotate(total=Sum("book_value")):
        book_value[row["branch_id"]] = row["total"] or Decimal("0")
    gl_value = defaultdict(Decimal)
    for row in lines.values("branch_id").annotate(debit=Sum("debit"), credit=Sum("credit")):
        gl_value[row["branch_id"]] = (row["debit"] or Decimal("0")) - (row["credit"] or Decimal("0"))

    from core.models import Branch

    branches = Branch.objects.filter(company=company)
    if branch_id:
        branches = branches.filter(pk=branch_id)
    names = dict(branches.values_list("pk", "name"))

    rows = []
    totals = {"layers": Decimal("0"), "book": Decimal("0"), "gl": Decimal("0")}
    for pk in sorted(set(layer_value) | set(book_value) | set(gl_value), key=str):
        layers = layer_value.get(pk, Decimal("0")).quantize(CENT, rounding=ROUND_HALF_UP)
        book = book_value.get(pk, Decimal("0")).quantize(CENT, rounding=ROUND_HALF_UP)
        gl = gl_value.get(pk, Decimal("0")).quantize(CENT, rounding=ROUND_HALF_UP)
        totals["layers"] += layers
        totals["book"] += book
        totals["gl"] += gl
        diff_layers_book = (layers - book).quantize(CENT, rounding=ROUND_HALF_UP)
        diff_book_gl = (book - gl).quantize(CENT, rounding=ROUND_HALF_UP)
        rows.append(
            {
                "branch_id": pk,
                "branch_name": names.get(pk, ""),
                "account_code": root_code,
                "layers_value": _money(layers),
                "book_value": _money(book),
                "gl_balance": _money(gl),
                "difference_layers_vs_book": _money(diff_layers_book),
                "difference_book_vs_gl": _money(diff_book_gl),
                "needs_review": bool(diff_layers_book or diff_book_gl),
            }
        )
    total_row = {
        "branch_id": None,
        "branch_name": "الإجمالي",
        "account_code": root_code,
        "layers_value": _money(totals["layers"]),
        "book_value": _money(totals["book"]),
        "gl_balance": _money(totals["gl"]),
        "difference_layers_vs_book": _money(totals["layers"] - totals["book"]),
        "difference_book_vs_gl": _money(totals["book"] - totals["gl"]),
        "needs_review": bool(
            (totals["layers"] - totals["book"]).quantize(CENT, rounding=ROUND_HALF_UP)
            or (totals["book"] - totals["gl"]).quantize(CENT, rounding=ROUND_HALF_UP)
        ),
    }
    return _result("inventory_value", rows + [total_row])


def _partner_rows(company, partner_type: str, branch_id=None) -> dict:
    """كشف الطرف (من المستندات) مقابل رصيد حساب المراقبة لكل طرف.

    الكشف يأتي من `reports.services.partner_statement` — نفس دالة شاشة
    الكشف، فلا يظهر فرق بين ما يراه المحاسب في الشاشة وما يقيسه الفحص.
    تعذّر كشف طرف واحد لا يُسقط الفحص: يُذكر في `warnings`.

    نسبة السطور للطرف: السطر يحمل طرفه (`customer_id`/`supplier_id`)، وسطور
    إيصالات التحصيل/الدفعات/الاسترداد على حساب المراقبة تُرحَّل بلا طرف.
    فما لم يكن على السطر يُنسب من الكشف نفسه: كشف كل طرف يعرض قيوده
    (`journal_entry_id`)، فالقيد اللي ظاهر في كشف طرف واحد يُنسب له. اللي
    يفضل بلا نسبة يظهر في صف واحد «غير منسوب» بإجماليه، **ولا تُعرض فروق
    لأي طرف** في وجوده: الفرق ساعتها مش إثبات خطأ على طرف بعينه.
    """
    from core.models import Branch
    from partners.models import Customer, Supplier
    from reports.services import partner_statement

    if partner_type == "supplier":
        check = "supplier_balance"
        field = "supplier_control_account"
        fallback = "2000"
        model = Supplier
        sign = -1  # المورّد: دائن موجب
    else:
        check = "customer_balance"
        field = "customer_control_account"
        fallback = "1100"
        model = Customer
        sign = 1  # العميل: مدين موجب

    code = linked_account_code(company, field, fallback)
    account_ids = account_tree_ids(company, (code,))
    lines = effective_journal_lines(company).filter(account_id__in=account_ids)
    if branch_id:
        lines = lines.filter(branch_line_q(branch_id))
    partner_field = "supplier_id" if partner_type == "supplier" else "customer_id"

    warnings = []
    branch = Branch.objects.filter(pk=branch_id).first() if branch_id else None
    today = clock_today()

    # ١) كشوف الأطراف أولًا: منها تُقرأ نسبة القيود بلا طرف.
    statements: dict[int, dict] = {}
    statement_errors: dict[int, str] = {}
    entry_partners: dict[int, set[int]] = defaultdict(set)
    partners = list(model.objects.filter(company=company).order_by("name"))
    for partner in partners:
        try:
            payload = partner_statement(company, partner_type, partner, None, today, branch)
        except Exception as exc:  # noqa: BLE001 — طرف واحد لا يُسقط الفحص
            statement_errors[partner.pk] = f"{type(exc).__name__}: {exc}"
            warnings.append(f"تعذّر كشف «{partner.name}» (#{partner.pk}): {statement_errors[partner.pk]}")
            continue
        statements[partner.pk] = payload
        for line in list(payload.get("lines") or []) + list(payload.get("advance_lines") or []):
            entry_id = line.get("journal_entry_id")
            if entry_id:
                entry_partners[int(entry_id)].add(partner.pk)

    # ٢) الأرصدة: طرف السطر إن وُجد، وإلا الطرف الوحيد اللي كشفه يعرض القيد.
    ledger = defaultdict(Decimal)
    unattributed = Decimal("0")
    ambiguous_entries = 0
    for row in lines.values("entry_id", partner_field).annotate(debit=Sum("debit"), credit=Sum("credit")):
        amount = ((row["debit"] or Decimal("0")) - (row["credit"] or Decimal("0"))) * sign
        partner_pk = row[partner_field]
        if partner_pk is None:
            candidates = entry_partners.get(row["entry_id"]) or set()
            if len(candidates) == 1:
                partner_pk = next(iter(candidates))
            elif len(candidates) > 1:
                ambiguous_entries += 1
        if partner_pk is None:
            unattributed += amount
        else:
            ledger[partner_pk] += amount

    unattributed = unattributed.quantize(CENT, rounding=ROUND_HALF_UP)
    if unattributed != 0:
        warnings.append(
            f"سطور على حساب {code} بلا طرف بعد النسبة من الكشوف: {_money(unattributed)} — "
            "تظهر في صف «غير منسوب»، ولا تُعرض فروق للأطراف في وجودها."
        )
    if ambiguous_entries:
        warnings.append(f"{ambiguous_entries} قيدًا على حساب {code} ظاهر في كشف أكثر من طرف — عُومل كغير منسوب.")

    # ٣) المقارنة. وجود رصيد غير منسوب يوقف الحكم على الأطراف: الفرق ساعتها
    #    قد يكون من السطور غير المنسوبة لا من الطرف.
    rows = []
    for partner in partners:
        statement_balance = Decimal("0")
        statement_error = statement_errors.get(partner.pk, "")
        if partner.pk in statements:
            statement_balance = Decimal(statements[partner.pk]["closing_balance"])
        ledger_balance = ledger.get(partner.pk, Decimal("0")).quantize(CENT, rounding=ROUND_HALF_UP)
        statement_balance = statement_balance.quantize(CENT, rounding=ROUND_HALF_UP)
        difference = (statement_balance - ledger_balance).quantize(CENT, rounding=ROUND_HALF_UP)
        if difference == 0 and ledger_balance == 0 and statement_balance == 0 and not statement_error:
            continue
        rows.append(
            {
                "partner_id": partner.pk,
                "partner_name": partner.name,
                "account_code": code,
                "statement_balance": _money(statement_balance),
                "gl_balance": _money(ledger_balance),
                "difference": _money(difference),
                "needs_review": bool(difference or statement_error) and unattributed == 0,
                "error": statement_error,
            }
        )
    if unattributed != 0:
        rows.append(
            {
                "partner_id": None,
                "partner_name": "غير منسوب",
                "account_code": code,
                "statement_balance": "0.00",
                "gl_balance": _money(unattributed),
                "difference": _money(unattributed),
                "needs_review": True,
                "error": "",
            }
        )
    return _result(check, rows, warnings=warnings)


def check_supplier_balance(company, branch_id=None) -> dict:
    return _partner_rows(company, "supplier", branch_id)


def check_customer_balance(company, branch_id=None) -> dict:
    return _partner_rows(company, "customer", branch_id)


def check_unbalanced_entries(company, branch_id=None) -> dict:
    """قيود فعّالة مجموع مدينها لا يساوي مجموع دائنها."""
    qs = JournalEntry.objects.filter(company=company, status__in=EFFECTIVE_STATUSES)
    if branch_id:
        qs = qs.filter(branch_id=branch_id)
    rows = []
    for entry in qs.annotate(total_debit=Sum("lines__debit"), total_credit=Sum("lines__credit")).values(
        "id", "number", "entry_date", "status", "total_debit", "total_credit"
    ):
        debit = entry["total_debit"] or Decimal("0")
        credit = entry["total_credit"] or Decimal("0")
        difference = (debit - credit).quantize(CENT, rounding=ROUND_HALF_UP)
        if difference == 0:
            continue
        rows.append(
            {
                "entry_id": entry["id"],
                "number": entry["number"] or f"#{entry['id']}",
                "entry_date": str(entry["entry_date"]),
                "status": entry["status"],
                "total_debit": _money(debit),
                "total_credit": _money(credit),
                "difference": _money(difference),
                "needs_review": True,
            }
        )
    return _result("unbalanced_entries", rows)


def check_documents(company, branch_id=None) -> dict:
    """مستند مرحّل بلا قيد، وقيد فعّال يشير إلى مستند غير موجود."""
    from accounting.journal_sources import DOCUMENT_SOURCES

    rows = []
    for label, model_label in DOCUMENT_REGISTRY:
        model = apps.get_model(model_label)
        if not any(f.name == "journal_entry" for f in model._meta.get_fields()):
            continue
        qs = model.objects.filter(company=company).exclude(status__in=["DRAFT", "CANCELLED", "REJECTED"])
        if branch_id and any(f.name == "branch" for f in model._meta.get_fields()):
            qs = qs.filter(branch_id=branch_id)
        qs = qs.filter(journal_entry__isnull=True)
        # أسماء الحقول هنا نصوص: `f.name` على نص يرفع AttributeError ويسقّط
        # الفحص كله (كان بيطلع «تعذّر الفحص» بدل تقرير).
        date_field = next(
            (
                name
                for name in ("invoice_date", "return_date", "delivery_date", "adjustment_date", "assessment_date")
                if any(field.name == name for field in model._meta.get_fields())
            ),
            None,
        )
        for doc in qs.only("pk", "number", *([date_field] if date_field else [])).iterator():
            rows.append(
                {
                    "issue": "مستند بلا قيد",
                    "document_type": label,
                    "document_id": doc.pk,
                    "number": getattr(doc, "number", "") or f"#{doc.pk}",
                    "date": str(getattr(doc, date_field)) if date_field else "",
                    "journal_entry_id": None,
                    "needs_review": True,
                }
            )

    entries = JournalEntry.objects.filter(company=company, status__in=EFFECTIVE_STATUSES).exclude(source_type="")
    entries = entries.exclude(source_id="")
    if branch_id:
        entries = entries.filter(branch_id=branch_id)
    for entry in entries.values("id", "number", "entry_date", "source_type", "source_id"):
        source = DOCUMENT_SOURCES.get(entry["source_type"])
        if source is None:
            continue
        model = apps.get_model(source.model)
        try:
            document_pk = int(entry["source_id"])
        except (TypeError, ValueError):
            document_pk = None
        exists = document_pk is not None and model.objects.filter(pk=document_pk).exists()
        if exists:
            continue
        rows.append(
            {
                "issue": "قيد بلا مستند",
                "document_type": entry["source_type"],
                "document_id": entry["source_id"],
                "number": entry["number"] or f"#{entry['id']}",
                "date": str(entry["entry_date"]),
                "journal_entry_id": entry["id"],
                "needs_review": True,
            }
        )
    return _result("documents", rows)


def _close_moment_for_year(company, fiscal_year_pk):
    """لحظة إقفال السنة: وقت قيد الإقفال، وإلا وقت حدث التدقيق، وإلا None."""
    from core.models import FiscalYear

    year = FiscalYear.objects.filter(company=company, pk=fiscal_year_pk).values("closing_entry__created_at").first()
    if year and year["closing_entry__created_at"]:
        return year["closing_entry__created_at"]
    from audit.models import AuditLog

    event = (
        AuditLog.objects.filter(company=company, resource_type="fiscal_year", action="close", object_id=fiscal_year_pk)
        .order_by("-created_at")
        .values_list("created_at", flat=True)
        .first()
    )
    return event


def _close_moment_for_period(company, period_pk, fiscal_year_pk):
    """لحظة إقفال فترة: حدث التدقيق، أو لحظة إقفال سنتها لو أُغلقت بإقفال السنة."""
    from audit.models import AuditLog

    event = (
        AuditLog.objects.filter(company=company, resource_type="accounting_period", action="close", object_id=period_pk)
        .order_by("-created_at")
        .values_list("created_at", flat=True)
        .first()
    )
    if event:
        return event
    return _close_moment_for_year(company, fiscal_year_pk)


def check_periods(company, branch_id=None) -> dict:
    """قيد فعّال بتاريخ يقع في فترة/سنة مقفلة، أو بتاريخ مستقبلي.

    القيد العادي في سنة مقفلة **ليس عيبًا**: كل قيود السنة تكون داخل فترة
    مقفلة بعد إقفالها. العيب الحقيقي هو قيد **أُنشئ بعد** لحظة الإقفال بتاريخ
    يقع داخل الفترة المقفلة — ده اللي كان لازم يتوقف عند الترحيل. لذلك
    المقارنة بلحظة الإقفال لا بالتاريخ وحده، والقيود الأقدم تُسجَّل ملاحظة
    (`note`) لا فرقًا: لا ترفع عدّاد الفروق ولا تُسقط حكم الشركة.
    """
    from core.models import FiscalYear, Period

    rows = []
    qs = JournalEntry.objects.filter(company=company, status__in=EFFECTIVE_STATUSES)
    if branch_id:
        qs = qs.filter(branch_id=branch_id)

    closed_periods = list(
        Period.objects.filter(fiscal_year__company=company, is_closed=True).values(
            "pk", "name", "start_date", "end_date", "fiscal_year__name", "fiscal_year_id"
        )
    )
    closed_years = list(
        FiscalYear.objects.filter(company=company, is_closed=True).values("pk", "name", "start_date", "end_date")
    )

    def _add(issue, scope, entry, closed_at):
        """قيد داخل نطاق مقفل: فرق لو أُنشئ بعد الإقفال، وإلا ملاحظة."""
        after_close = closed_at is not None and entry["created_at"] is not None and entry["created_at"] > closed_at
        rows.append(
            {
                "issue": issue,
                "entry_id": entry["id"],
                "number": entry["number"] or f"#{entry['id']}",
                "entry_date": str(entry["entry_date"]),
                "scope": scope,
                "posted_at": str(entry["created_at"]) if entry["created_at"] else "",
                "closed_at": str(closed_at) if closed_at else "",
                "needs_review": after_close,
                "note": "" if after_close else "قيد سابق للإقفال — طبيعي، ليس فرقًا",
            }
        )

    for period in closed_periods:
        closed_at = _close_moment_for_period(company, period["pk"], period["fiscal_year_id"])
        hits = qs.filter(entry_date__gte=period["start_date"], entry_date__lte=period["end_date"])
        for entry in hits.values("id", "number", "entry_date", "created_at"):
            _add("قيد في فترة مقفلة", f"{period['fiscal_year__name']} — {period['name']}", entry, closed_at)
    for year in closed_years:
        # القيود التي تخص سنة مقفلة ولم تلتقطها الفترات (تاريخ خارج فتراتها).
        closed_at = _close_moment_for_year(company, year["pk"])
        hits = qs.filter(entry_date__gte=year["start_date"], entry_date__lte=year["end_date"])
        for entry in hits.values("id", "number", "entry_date", "created_at"):
            _add("قيد في سنة مالية مقفلة", year["name"], entry, closed_at)
    today = clock_today()
    for entry in qs.filter(entry_date__gt=today).values("id", "number", "entry_date"):
        rows.append(
            {
                "issue": "قيد بتاريخ مستقبلي",
                "entry_id": entry["id"],
                "number": entry["number"] or f"#{entry['id']}",
                "entry_date": str(entry["entry_date"]),
                "scope": f"بعد {today}",
                "needs_review": True,
            }
        )
    # منع تكرار القيد نفسه: الفترة والسنة المقفلة قد تتشاركان التاريخ.
    seen = {}
    unique_rows = []
    for row in rows:
        key = (row["entry_id"], row["issue"], row["scope"])
        if key in seen:
            continue
        seen[key] = True
        unique_rows.append(row)
    return _result("periods", unique_rows)


CHECK_FUNCTIONS = {
    "layer_quantity": check_layer_quantity,
    "inventory_value": check_inventory_value,
    "supplier_balance": check_supplier_balance,
    "customer_balance": check_customer_balance,
    "unbalanced_entries": check_unbalanced_entries,
    "documents": check_documents,
    "periods": check_periods,
}


def run_checks(company, *, checks=None, branch_id=None) -> dict:
    """يشغّل الفحوص المطلوبة لشركة واحدة ويرجع نتيجتها كاملة."""
    selected = [name for name in CHECK_ORDER if not checks or name in checks]
    results = []
    warnings = []
    for name in selected:
        try:
            result = CHECK_FUNCTIONS[name](company, branch_id)
            results.append(result)
            # تحذيرات الفحص نفسه (مثل «سطور على حساب المراقبة بلا طرف») كانت
            # تُحفظ في نتيجة الفحص ولا توصل لتقرير الشركة، فتظهر فروق بلا
            # تفسير. تُجمع هنا مع تحذيرات الفحوص المتعثرة.
            warnings.extend(result.get("warnings") or [])
        except Exception as exc:  # noqa: BLE001 — فحص واحد لا يُسقط التقرير كله
            warnings.append(f"تعذّر فحص «{CHECK_TITLES[name]}»: {type(exc).__name__}: {exc}")
            results.append(
                {
                    "check": name,
                    "title": CHECK_TITLES[name],
                    "rows": [],
                    "rows_with_difference": 0,
                    "ok": False,
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )
    return {
        "company_id": company.pk,
        "company": company.name,
        "branch_id": branch_id,
        "checks": results,
        "warnings": warnings,
        "rows_with_difference": sum(row["rows_with_difference"] for row in results),
        "ok": all(row["ok"] for row in results) and not warnings,
        "checked_at": timezone.now().isoformat(),
    }
