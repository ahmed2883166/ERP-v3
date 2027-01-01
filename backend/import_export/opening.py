"""استيراد الأرصدة الافتتاحية من Excel — معاينة إلزامية وحفظ «الكل أو لا شيء».

شاشة واحدة لأربعة أنواع:
- أرصدة افتتاحية للعملاء (مدين 1100 / دائن 3100 أو العكس لدفعة مقدمة).
- أرصدة افتتاحية للموردين (دائن 2000 / مدين 3100).
- أرصدة افتتاحية للحسابات (قيد افتتاحي عام واحد متوازن عبر 3100).
- أصناف بمخزون افتتاحي (رصيد + حركة OPENING + قيد 1200/3100).

القواعد:
- معاينة إلزامية: كل سطر بحالته (صحيح / تحذير / خطأ) ورسالة عربية برقم
  السطر والعمود، وملف أخطاء يُنزَّل ويُعاد رفعه بعد التصحيح.
- الحفظ «الكل أو لا شيء»: لا تُحفظ سطور صحيحة بجانب سطور فاسدة. وجود خطأ
  واحد يمنع الحفظ كله، وأي فشل أثناء الإنشاء يتراجع عن الملف كله.
- الحفظ عبر خدمات النظام وحدها (قيد افتتاحي حقيقي): لا كتابة مباشرة في
  الجداول — نفس مسار الشاشات اليدوية بالحرف.
- منع التكرار: إعادة رفع الملف نفسه لا تضاعف الأرصدة؛ كل سطر يصطدم برصيد
  افتتاحي قائم يُرفض برسالته بدل أن يُضاف فوقه.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction

from accounting.models import ChartOfAccount
from partners.models import Customer, Supplier
from retail.models import OpeningStock, Product
from warehouses.models import Warehouse

from .services import _parse_date, _parse_decimal, _parse_str, build_workbook

ZERO = Decimal("0")

# ---------------------------------------------------------------------------
# تعريف الكيانات الأربعة
# ---------------------------------------------------------------------------
OPENING_ENTITY_DEFS = {
    "customer_opening_balances": {
        "label_ar": "أرصدة افتتاحية — العملاء",
        "permission": ("partners", "view"),
        # قيد افتتاحي حقيقي على 1100/3100 — لا يكفي إنشاء الشركاء.
        "import_permissions": (("partners", "create"), ("accounting", "create")),
        "kind": "customer",
        "fields": [
            {"key": "name", "label_ar": "اسم العميل", "required": True, "kind": "str"},
            {"key": "debit", "label_ar": "مدين", "required": False, "kind": "decimal"},
            {"key": "credit", "label_ar": "دائن", "required": False, "kind": "decimal"},
            {"key": "date", "label_ar": "تاريخ الافتتاح", "required": True, "kind": "date"},
            {"key": "notes", "label_ar": "ملاحظات", "required": False, "kind": "str"},
        ],
    },
    "supplier_opening_balances": {
        "label_ar": "أرصدة افتتاحية — الموردون",
        "permission": ("partners", "view"),
        "import_permissions": (("partners", "create"), ("accounting", "create")),
        "kind": "supplier",
        "fields": [
            {"key": "name", "label_ar": "اسم المورد", "required": True, "kind": "str"},
            {"key": "debit", "label_ar": "مدين", "required": False, "kind": "decimal"},
            {"key": "credit", "label_ar": "دائن", "required": False, "kind": "decimal"},
            {"key": "date", "label_ar": "تاريخ الافتتاح", "required": True, "kind": "date"},
            {"key": "notes", "label_ar": "ملاحظات", "required": False, "kind": "str"},
        ],
    },
    "account_opening_balances": {
        "label_ar": "أرصدة افتتاحية — الحسابات",
        "permission": ("accounting", "view"),
        "import_permissions": (("accounting", "create"),),
        "kind": "account",
        "fields": [
            {"key": "code", "label_ar": "كود الحساب", "required": True, "kind": "str"},
            {"key": "debit", "label_ar": "مدين", "required": False, "kind": "decimal"},
            {"key": "credit", "label_ar": "دائن", "required": False, "kind": "decimal"},
            {"key": "date", "label_ar": "تاريخ الافتتاح", "required": True, "kind": "date"},
            {"key": "notes", "label_ar": "ملاحظات", "required": False, "kind": "str"},
        ],
    },
    "product_opening_stock": {
        "label_ar": "أصناف بمخزون افتتاحي",
        "permission": ("retail", "view"),
        "import_permissions": (("retail", "create"), ("accounting", "create")),
        "kind": "stock",
        "fields": [
            {"key": "sku", "label_ar": "كود الصنف", "required": True, "kind": "str"},
            {"key": "warehouse", "label_ar": "المخزن (كود أو اسم)", "required": False, "kind": "str"},
            {"key": "quantity", "label_ar": "الكمية", "required": True, "kind": "decimal"},
            {"key": "unit_cost", "label_ar": "تكلفة الوحدة", "required": True, "kind": "decimal"},
            {"key": "batch_number", "label_ar": "رقم التشغيلة", "required": False, "kind": "str"},
            {"key": "date", "label_ar": "تاريخ الافتتاح", "required": True, "kind": "date"},
        ],
    },
}

OPENING_ENTITY_KEYS = tuple(OPENING_ENTITY_DEFS)


def opening_entity_def(entity_key):
    try:
        return OPENING_ENTITY_DEFS[entity_key]
    except KeyError as exc:
        raise ValidationError(f"كيان الأرصدة الافتتاحية «{entity_key}» غير معروف.") from exc


def opening_entities_list():
    """للكيان: القائمة التي تعرضها الشاشة في القائمة المنسدلة."""
    return [
        {
            "key": key,
            "label_ar": defn["label_ar"],
            "fields": defn["fields"],
            "import_permissions": [list(p) for p in defn["import_permissions"]],
        }
        for key, defn in OPENING_ENTITY_DEFS.items()
    ]


def opening_import_permissions(entity_key):
    return opening_entity_def(entity_key)["import_permissions"]


def opening_permission(entity_key):
    return opening_entity_def(entity_key)["permission"]


# ---------------------------------------------------------------------------
# قراءة القيم
# ---------------------------------------------------------------------------
def _mapping_fields(entity_key, mapping):
    """يتحقق من المطابقة ويعيد {حقل: رقم عمود} نظيفًا.

    الحقول المطلوبة بلا عمود = خطأ واضح قبل أي عمل («عمود ناقص»).
    """
    defn = opening_entity_def(entity_key)
    if not isinstance(mapping, dict):
        raise ValidationError("المطابقة غير صالحة.")
    missing = [f["label_ar"] for f in defn["fields"] if f["required"] and mapping.get(f["key"]) is None]
    if missing:
        raise ValidationError("الأعمدة المطلوبة التالية غير مطابَقة: " + "، ".join(missing) + ".")
    known = {f["key"] for f in defn["fields"]}
    clean = {}
    for key, col in mapping.items():
        if key not in known or col is None:
            continue
        if not isinstance(col, int) or col < 0:
            raise ValidationError(f"المطابقة غير صالحة للحقل «{key}».")
        clean[key] = col
    return clean


def _column_label(columns, index):
    if index is None or index >= len(columns):
        return ""
    return columns[index].get("header") or f"عمود {index + 1}"


def _msg(field, column, message):
    return {"field": field, "column": column, "message": message}


# ---------------------------------------------------------------------------
# التحقق من السطور
# ---------------------------------------------------------------------------
def _resolve_warehouse(company, value):
    text = (value or "").strip()
    if not text:
        return None
    return (
        Warehouse.objects.filter(company=company, code__iexact=text).first()
        or Warehouse.objects.filter(company=company, name__iexact=text).first()
    )


def _period_error(company, day):
    """تاريخ خارج فترة مالية مفتوحة = خطأ سطر (لا يُرحَّل قيد في فترة مقفولة)."""
    from accounting.services import period_open_for

    if day is None:
        return "تاريخ الافتتاح مطلوب."
    if not period_open_for(company, day):
        return f"التاريخ {day.isoformat()} خارج فترة مالية مفتوحة — راجع السنوات المالية المفتوحة."
    return None


def _validate_partner_row(entity_key, company, parsed, mapping, columns, seen_names):
    """سطر رصيد افتتاحي لعميل/مورّد: الشريك موجود، مبلغ واحد، بلا رصيد سابق."""
    messages = []
    is_customer = entity_key == "customer_opening_balances"
    model = Customer if is_customer else Supplier
    label = "العميل" if is_customer else "المورد"
    name = (parsed.get("name") or "").strip()
    name_col = _column_label(columns, mapping.get("name"))

    if not name:
        return [_msg("name", name_col, f"اسم {label} مطلوب.")], None
    key = name.casefold()
    if key in seen_names:
        return [_msg("name", name_col, f"{label} «{name}» مكرر داخل الملف — اجمع مبلغه في سطر واحد.")], None
    seen_names.add(key)

    partner = model.objects.filter(company=company, name__iexact=name).first()
    if partner is None:
        return [_msg("name", name_col, f"لا يوجد {label} بهذا الاسم في الشركة — أنشئه أولًا أو صحّح الاسم.")], None

    debit = parsed.get("debit") or ZERO
    credit = parsed.get("credit") or ZERO
    if debit < 0 or credit < 0:
        return [_msg("debit", _column_label(columns, mapping.get("debit")), "المبالغ لا تكون سالبة.")], None
    if debit > 0 and credit > 0:
        return (
            [
                _msg(
                    "credit",
                    _column_label(columns, mapping.get("credit")),
                    "السطر فيه مدين ودائن معًا — املأ عمودًا واحدًا فقط.",
                )
            ],
            None,
        )
    amount = debit - credit if is_customer else credit - debit
    if amount == ZERO:
        messages.append(_msg("debit", _column_label(columns, mapping.get("debit")), "مبلغ صفر — لن يُنشأ قيد."))
        return messages, {"partner": partner, "amount": ZERO, "skip": True}

    existing = Decimal(str(partner.opening_balance or "0"))
    if existing != ZERO:
        return (
            [
                _msg(
                    "name",
                    name_col,
                    f"{label} «{partner.name}» له رصيد افتتاحي بالفعل ({existing}) — "
                    "عدّله من شاشة الشركاء بدل استيراد رصيد ثانٍ.",
                )
            ],
            None,
        )

    day = parsed.get("date")
    period_error = _period_error(company, day)
    if period_error:
        return [_msg("date", _column_label(columns, mapping.get("date")), period_error)], None

    return messages, {"partner": partner, "amount": amount, "date": day}


def _excluded_account_reason(company, account, treasury_links):
    """سبب منع الحساب من القيد الافتتاحي العام — نفس قواعد شاشة القيد."""
    from accounting.opening import CONTROL_SUBLEDGER_CODES

    if account.pk in treasury_links:
        return (
            f"الحساب {account.code} ({account.name_ar}) هو حساب خزينة «{treasury_links[account.pk]}» — "
            "رصيده الافتتاحي يُدخل من شاشة الخزينة لا من هنا."
        )
    if account.code in CONTROL_SUBLEDGER_CODES:
        return (
            f"الحساب {account.code} ({account.name_ar}) حساب رقابي له دفتر فرعي — "
            "رصيده الافتتاحي يُدخل من مستنده (صندوق النثرية/العهدة)."
        )
    from accounting.opening import excluded_opening_codes

    if account.code in excluded_opening_codes(company):
        return (
            f"الحساب {account.code} ({account.name_ar}) مغطى بتدفق افتتاحي آخر "
            "(عميل/مورّد/خزينة/ذمم تأمين) — لا يُدخل هنا حتى لا يُرحَّل مرتين."
        )
    if account.kind in (ChartOfAccount.Kind.REVENUE, ChartOfAccount.Kind.EXPENSE):
        return f"الحساب {account.code} ({account.name_ar}) حساب إيراد/مصروف — الأرصدة الافتتاحية للميزانية فقط."
    return ""


def _validate_account_row(company, parsed, mapping, columns, seen_codes, treasury_links, entry_date):
    messages = []
    code = (parsed.get("code") or "").strip()
    code_col = _column_label(columns, mapping.get("code"))
    if not code:
        return [_msg("code", code_col, "كود الحساب مطلوب.")], None
    if code in seen_codes:
        return [_msg("code", code_col, f"الحساب «{code}» مكرر في الملف — اجمع مبلغه في سطر واحد.")], None
    seen_codes.add(code)
    account = ChartOfAccount.objects.filter(company=company, code=code).first()
    if account is None:
        return [_msg("code", code_col, f"كود الحساب «{code}» غير موجود في دليل الحسابات.")], None
    reason = _excluded_account_reason(company, account, treasury_links)
    if reason:
        return [_msg("code", code_col, reason)], None

    debit = parsed.get("debit") or ZERO
    credit = parsed.get("credit") or ZERO
    if debit < 0 or credit < 0:
        return [_msg("debit", _column_label(columns, mapping.get("debit")), "المبالغ لا تكون سالبة.")], None
    if debit > 0 and credit > 0:
        return (
            [
                _msg(
                    "credit",
                    _column_label(columns, mapping.get("credit")),
                    "السطر فيه مدين ودائن معًا — املأ عمودًا واحدًا فقط.",
                )
            ],
            None,
        )
    if debit == ZERO and credit == ZERO:
        messages.append(_msg("debit", _column_label(columns, mapping.get("debit")), "مبلغ صفر — لن يُرحَّل سطر."))
        return messages, {"account": account, "debit": ZERO, "credit": ZERO, "skip": True}

    day = parsed.get("date")
    period_error = _period_error(company, day)
    if period_error:
        return [_msg("date", _column_label(columns, mapping.get("date")), period_error)], None
    if entry_date is not None and day != entry_date:
        return (
            [
                _msg(
                    "date",
                    _column_label(columns, mapping.get("date")),
                    f"القيد الافتتاحي قيد واحد — كل السطور بنفس تاريخ الافتتاح ({entry_date.isoformat()}).",
                )
            ],
            None,
        )
    return messages, {"account": account, "debit": debit, "credit": credit, "date": day}


def _validate_stock_row(company, parsed, mapping, columns, seen_skus):
    messages = []
    sku = (parsed.get("sku") or "").strip()
    sku_col = _column_label(columns, mapping.get("sku"))
    if not sku:
        return [_msg("sku", sku_col, "كود الصنف مطلوب.")], None
    if sku.casefold() in seen_skus:
        return [_msg("sku", sku_col, f"الصنف «{sku}» مكرر في الملف — اجمع كميته في سطر واحد.")], None
    seen_skus.add(sku.casefold())
    product = Product.objects.filter(company=company, sku=sku).first()
    if product is None:
        return [_msg("sku", sku_col, f"كود الصنف «{sku}» غير موجود — أنشئ الصنف أولًا أو صحّح الكود.")], None
    if product.is_service:
        return [_msg("sku", sku_col, f"الصنف «{product.name}» خدمي — لا رصيد افتتاحي لمنتج خدمي.")], None

    quantity = parsed.get("quantity")
    unit_cost = parsed.get("unit_cost")
    if quantity is None or quantity <= 0:
        return [
            _msg("quantity", _column_label(columns, mapping.get("quantity")), "الكمية يجب أن تكون أكبر من صفر.")
        ], None
    if unit_cost is None or unit_cost < 0:
        return [
            _msg("unit_cost", _column_label(columns, mapping.get("unit_cost")), "تكلفة الوحدة لا تكون سالبة.")
        ], None
    if unit_cost == ZERO:
        messages.append(
            _msg(
                "unit_cost",
                _column_label(columns, mapping.get("unit_cost")),
                "تكلفة صفر — سيُسجَّل رصيد مخزون بلا قيمة ولا قيد محاسبي.",
            )
        )

    warehouse = _resolve_warehouse(company, parsed.get("warehouse"))
    if (parsed.get("warehouse") or "").strip() and warehouse is None:
        return [
            _msg("warehouse", _column_label(columns, mapping.get("warehouse")), "المخزن غير موجود بهذا الكود أو الاسم.")
        ], None

    batch_number = (parsed.get("batch_number") or "").strip()
    if product.tracking_mode == Product.TrackingMode.BATCH and not batch_number:
        return (
            [
                _msg(
                    "batch_number",
                    _column_label(columns, mapping.get("batch_number")),
                    f"الصنف «{product.name}» متتبع بالتشغيلة — أدخل رقم التشغيلة الافتتاحية.",
                )
            ],
            None,
        )

    existing = OpeningStock.objects.filter(company=company, product=product, status=OpeningStock.Status.POSTED).first()
    if existing is not None:
        return (
            [
                _msg(
                    "sku",
                    sku_col,
                    f"الصنف «{product.name}» له رصيد افتتاحي مسجل بالفعل "
                    f"({existing.quantity} بتاريخ {existing.opening_date}) — اعكسه أو عدّله بدل استيراد ثانٍ.",
                )
            ],
            None,
        )

    day = parsed.get("date")
    period_error = _period_error(company, day)
    if period_error:
        return [_msg("date", _column_label(columns, mapping.get("date")), period_error)], None

    return messages, {
        "product": product,
        "warehouse": warehouse,
        "quantity": quantity,
        "unit_cost": unit_cost,
        "batch_number": batch_number,
        "date": day,
    }


def validate_opening_rows(entity_key, company, mapping, rows, columns, branch=None):
    """حالة كل سطر: صحيح / تحذير / خطأ — بلا أي كتابة.

    يعيد {rows: [{row_no, status, messages, values}], totals, balancing, blocking}.
    """
    from accounting.opening import _active_opening_entry, treasury_linked_accounts

    defn = opening_entity_def(entity_key)
    clean_mapping = _mapping_fields(entity_key, mapping)
    kind = defn["kind"]
    fields = {f["key"]: f for f in defn["fields"]}

    blocking = ""
    if kind == "account":
        entry = _active_opening_entry(company, branch)
        if entry is not None:
            blocking = (
                f"يوجد قيد افتتاحي مرحّل بالفعل لهذا النطاق (قيد رقم {entry.number}) — "
                "اعكسه من شاشة القيد الافتتاحي أولًا، ثم أعد الاستيراد."
            )

    treasury_links = treasury_linked_accounts(company) if kind == "account" else {}
    entry_date = None
    if kind == "account":
        # تاريخ القيد = تاريخ أول سطر؛ اختلاف تواريخ السطور يُرفض في التحقق.
        for row in rows:
            col = clean_mapping.get("date")
            if col is None:
                continue
            try:
                entry_date = _parse_date(row["values"][col] if col < len(row["values"]) else None, "التاريخ")
            except ValidationError:
                entry_date = None
            if entry_date is not None:
                break

    seen = set()
    out = []
    totals = {"debit": ZERO, "credit": ZERO}
    for row in rows:
        parsed = {}
        messages = []
        for key, col in clean_mapping.items():
            field = fields[key]
            raw = row["values"][col] if col < len(row["values"]) else None
            try:
                if field["kind"] == "decimal":
                    parsed[key] = _parse_decimal(raw, field["label_ar"])
                elif field["kind"] == "date":
                    parsed[key] = _parse_date(raw, field["label_ar"])
                else:
                    parsed[key] = _parse_str(raw)
            except ValidationError as exc:
                messages.append(_msg(key, _column_label(columns, col), str(exc.messages[0])))
        values = None
        if not messages:
            for key, field in fields.items():
                if not field["required"] or key not in clean_mapping:
                    continue
                if parsed.get(key) in (None, ""):
                    messages.append(
                        _msg(key, _column_label(columns, clean_mapping.get(key)), f"الحقل «{field['label_ar']}» مطلوب.")
                    )
        if not messages:
            if blocking:
                messages.append(_msg("row", "", blocking))
            elif kind in ("customer", "supplier"):
                messages, values = _validate_partner_row(entity_key, company, parsed, clean_mapping, columns, seen)
            elif kind == "account":
                messages, values = _validate_account_row(
                    company, parsed, clean_mapping, columns, seen, treasury_links, entry_date
                )
            else:
                messages, values = _validate_stock_row(company, parsed, clean_mapping, columns, seen)

        # القاعدة: values=None تعني سطرًا مرفوضًا (messages أخطاء)، وvalues
        # بلا رسائل سطر نظيف، وvalues مع رسائل تحذير (يُحفظ مع تنبيه).
        if blocking or values is None:
            status = "error"
            values = None
        elif messages:
            status = "warning"
        else:
            status = "ok"
        if values and kind == "account":
            totals["debit"] += values["debit"]
            totals["credit"] += values["credit"]
        out.append({"row_no": row["row_no"], "status": status, "messages": messages, "values": values})

    balancing = None
    if kind == "account":
        diff = (totals["debit"] - totals["credit"]).quantize(Decimal("0.01"))
        if diff != ZERO:
            from accounting.services import linked_account_code

            equity_code = linked_account_code(company, "opening_equity_account", "3100")
            balancing = {
                "code": equity_code,
                "amount": str(abs(diff)),
                "side": "credit" if diff > 0 else "debit",
                "note_ar": f"سطر موازنة تلقائي على حساب {equity_code} «رصيد افتتاحي».",
            }
    return {
        "rows": out,
        "totals": {"debit": str(totals["debit"]), "credit": str(totals["credit"])},
        "balancing": balancing,
        "blocking": blocking,
        # عدد السطور التي ستُحفظ فعليًا: السطر السليم أو التحذيري بمبلغ
        # (السطر الصفري تحذير ولا يُنشئ قيدًا).
        "saveable": sum(1 for r in out if r["values"] and not r["values"].get("skip")),
    }


def _summarize(rows):
    return {
        "total": len(rows),
        "ok": sum(1 for r in rows if r["status"] == "ok"),
        "warning": sum(1 for r in rows if r["status"] == "warning"),
        "error": sum(1 for r in rows if r["status"] == "error"),
    }


def preview_opening_import(entity_key, company, mapping, rows, columns, branch=None):
    """معاينة كاملة قبل الحفظ: حالة كل سطر + الأخطاء برقم السطر والعمود."""
    result = validate_opening_rows(entity_key, company, mapping, rows, columns, branch=branch)
    summary = _summarize(result["rows"])
    return {
        "entity": entity_key,
        "label_ar": opening_entity_def(entity_key)["label_ar"],
        "branch": branch.name if branch is not None else "",
        "summary": summary,
        # القيم المحلَّلة (كائنات موديل) لا تخرج في الرد: الواجهة تحتاج
        # الحالة والرسالة فقط، وتسريب كائنات Django يكسر تسلسل JSON.
        "rows": [{"row_no": r["row_no"], "status": r["status"], "messages": r["messages"]} for r in result["rows"]],
        "totals": result["totals"],
        "balancing": result["balancing"],
        "blocking": result["blocking"],
        "can_import": summary["error"] == 0 and result["saveable"] > 0,
    }


# ---------------------------------------------------------------------------
# الحفظ — «الكل أو لا شيء» بعد تأكيد صريح
# ---------------------------------------------------------------------------
def _create_partner_row(entity_key, company, values, actor):
    from partners.services import set_opening_balance

    return set_opening_balance(
        partner=values["partner"],
        kind="customer" if entity_key == "customer_opening_balances" else "supplier",
        new_opening_balance=values["amount"],
        reason="استيراد أرصدة افتتاحية من Excel",
        entry_date=values["date"],
        actor=actor,
    )


def _create_account_rows(company, rows, branch, actor):
    """قيد افتتاحي عام واحد من كل السطور الصالحة — عبر خدمة القيد نفسها."""
    from accounting.opening import post_opening_entry
    from accounting.services import OPENING_EQUITY_CODE, linked_account_code

    lines = [
        {"account": r["values"]["account"], "debit": r["values"]["debit"], "credit": r["values"]["credit"]}
        for r in rows
        if r["values"] and not r["values"].get("skip")
    ]
    total_debit = sum((line["debit"] for line in lines), ZERO)
    total_credit = sum((line["credit"] for line in lines), ZERO)
    diff = (total_debit - total_credit).quantize(Decimal("0.01"))
    if diff != ZERO:
        lines.append(
            {
                # حساب حقوق الملكية من ربط الشركة، لا الكود 3100 المحفور:
                # شركة بدليل مخصص قد لا تعرف 3100 أصلًا.
                "account": linked_account_code(company, "opening_equity_account", OPENING_EQUITY_CODE),
                "debit": ZERO if diff > 0 else abs(diff),
                "credit": diff if diff > 0 else ZERO,
            }
        )
    entry_date = next(r["values"]["date"] for r in rows if r["values"] and r["values"].get("date"))
    return post_opening_entry(company, lines, entry_date, user=actor, branch=branch)


def _create_stock_row(company, branch, values, actor):
    from retail.services import create_opening_stock

    return create_opening_stock(
        company=company,
        branch=branch,
        product=values["product"],
        quantity=values["quantity"],
        unit_cost=values["unit_cost"],
        opening_date=values["date"],
        warehouse=values["warehouse"],
        notes="استيراد أرصدة افتتاحية من Excel",
        created_by=actor,
        batch_number=values.get("batch_number") or "",
    )


def run_opening_import(
    entity_key, company, mapping, rows, columns, branch=None, actor=None, file_name="", confirm=False
):
    """يحفظ السطور الصالحة كلها في معاملة واحدة بعد تأكيد صريح.

    - بلا confirm: يُرفض الطلب (لا حفظ صامت).
    - وجود سطر فاسد: يُرفض الملف كله قبل أي كتابة.
    - فشل أثناء الإنشاء: يتراجع كل شيء ويُعاد سبب الفشل.
    """
    if not confirm:
        raise ValidationError("الحفظ يحتاج تأكيدًا صريحًا بعد المعاينة — لم يُحفظ شيء.")
    defn = opening_entity_def(entity_key)
    if defn["kind"] == "stock" and branch is None:
        raise ValidationError("اختر الفرع الذي ستُسجَّل فيه الأرصدة الافتتاحية للمخزون.")

    result = validate_opening_rows(entity_key, company, mapping, rows, columns, branch=branch)
    failed = [r for r in result["rows"] if r["status"] == "error"]
    if result["blocking"]:
        raise ValidationError(result["blocking"])
    if failed:
        first = failed[0]["messages"][0]["message"] if failed[0]["messages"] else ""
        raise ValidationError(
            f"فيه {len(failed)} سطر فيه خطأ (أول سطر رقم {failed[0]['row_no']}: {first}) — "
            "صلّح الملف أو نزّل ملف الأخطاء وأعد الرفع. لم يُحفظ شيء."
        )
    payload = [r for r in result["rows"] if r["status"] in ("ok", "warning") and r["values"]]
    payload = [r for r in payload if not r["values"].get("skip")]
    if not payload:
        raise ValidationError("لا يوجد سطر صالح للحفظ — كل السطور إما فاسدة أو بمبلغ صفر.")

    created = []
    try:
        with transaction.atomic():
            if defn["kind"] in ("customer", "supplier"):
                for row in payload:
                    _create_partner_row(entity_key, company, row["values"], actor)
                    created.append(row["row_no"])
            elif defn["kind"] == "account":
                _create_account_rows(company, payload, branch, actor)
                created = [row["row_no"] for row in payload]
            else:
                for row in payload:
                    _create_stock_row(company, branch, row["values"], actor)
                    created.append(row["row_no"])
    except (ValidationError, ValueError) as exc:
        message = exc.messages[0] if getattr(exc, "messages", None) else str(exc)
        return {
            "created": 0,
            "rows": [],
            "rolled_back": True,
            "errors": [{"row": None, "field": "row", "message": message}],
        }

    from audit.services import log_action

    log_action(
        user=actor,
        company=company,
        action="import",
        resource_type=f"import_{entity_key}",
        label=f"استيراد أرصدة افتتاحية ({defn['label_ar']}) من {file_name or 'ملف'}",
        details={
            "entity": entity_key,
            "file": file_name,
            "created": len(created),
            "rows": created[:10],
            "warnings": sum(1 for r in result["rows"] if r["status"] == "warning"),
        },
    )
    return {
        "created": len(created),
        "rows": created,
        "rolled_back": False,
        "errors": [],
    }


# ---------------------------------------------------------------------------
# ملف الأخطاء — يُعاد رفعه بعد التصحيح
# ---------------------------------------------------------------------------
def errors_workbook(entity_key, company, mapping, rows, columns, branch=None):
    """ملف Excel بكل السطور التي فيها خطأ أو تحذير مع سببه — جاهز للتصحيح."""
    result = validate_opening_rows(entity_key, company, mapping, rows, columns, branch=branch)
    by_row = {r["row_no"]: r for r in result["rows"]}
    headers = [c["header"] for c in columns] + ["الحالة", "سبب الخطأ"]
    out_rows = []
    for row in rows:
        info = by_row.get(row["row_no"])
        if info is None or info["status"] == "ok":
            continue
        values = list(row["values"]) + ["خطأ" if info["status"] == "error" else "تحذير"]
        reasons = " | ".join((f"{m['column']}: " if m.get("column") else "") + m["message"] for m in info["messages"])
        values.append(reasons)
        out_rows.append(values)
    if not out_rows:
        out_rows = [[""] * (len(headers) - 2) + ["—", "لا أخطاء"]]
    return build_workbook(headers, out_rows)


def template_workbook(entity_key):
    """قالب فارغ بعناوين عربية + سطر مثال واحد يوضح المطلوب."""
    defn = opening_entity_def(entity_key)
    headers = [f["label_ar"] for f in defn["fields"]]
    example = {
        "customer_opening_balances": ["اسم العميل كما هو في النظام", 1000, "", "2026-01-01", ""],
        "supplier_opening_balances": ["اسم المورد كما هو في النظام", "", 1000, "2026-01-01", ""],
        "account_opening_balances": ["1100", 5000, "", "2026-01-01", "مثال — احذف هذا السطر"],
        "product_opening_stock": ["SKU-001", "المخزن الرئيسي", 10, 25.5, "", "2026-01-01"],
    }[entity_key]
    return build_workbook(headers, [example])
