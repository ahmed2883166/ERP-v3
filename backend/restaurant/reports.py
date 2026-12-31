"""تقارير المطعم — نشاط يومي وشهري مطابق للدفتر (بند ٢٣٤).

المطعم كان بلا تقرير نشاط خالص؛ تقرير الضريبة الشهري ليس بديلًا عنه (لا
يعطي عدد الطلبات ولا الإجمالي اليومي ولا نصيب الأصناف).

أساس التاريخ هو **تاريخ الحركة في الدفتر**: تاريخ حركة الخزينة للطلب
المدفوع، وتاريخ المرتجع للمرتجع. أي أساس آخر (تاريخ إنشاء الطلب) يجعل
مجموع التقرير يختلف عن إجمالي الأستاذ حين يُنشأ طلب في يوم ويُدفع في يوم
آخر — وهو سبب اختلاف «شهري الضريبة» عن الإجمالي.

التقرير يعرض رقم المستند ورقم الدفتر معًا وفرقهما، فلا يبقى اختلاف صامت.
"""

from decimal import ROUND_HALF_UP, Decimal

from django.db import models

from accounting.services import default_revenue_account, effective_journal_lines, vat_account

from .models import RestaurantOrder, RestaurantOrderLine, RestaurantOrderReturn, RestaurantOrderReturnLine

ZERO = Decimal("0")
CENT = Decimal("0.01")

# أنواع القيود التي يرحّلها المطعم: القبض، المرتجع، وإلغاء طلب مدفوع.
RESTAURANT_SOURCES = ("restaurant_order", "restaurant_order_return", "restaurant_order_cancellation")


def _money(value) -> Decimal:
    return Decimal(str(value or "0")).quantize(CENT, rounding=ROUND_HALF_UP)


def _day(value):
    return value.date() if hasattr(value, "date") else value


def restaurant_activity_report(company, *, branch=None, date_from=None, date_to=None) -> dict:
    """تقرير نشاط المطعم: يومًا بيوم، من تاريخ الحركة في الدفتر."""
    if date_from and date_to and date_from > date_to:
        from django.core.exceptions import ValidationError

        raise ValidationError(f"الفترة معكوسة: تاريخ البداية {date_from} بعد تاريخ النهاية {date_to}.")
    orders = RestaurantOrder.objects.filter(company=company, treasury_transaction__isnull=False).select_related(
        "treasury_transaction", "cancellation_transaction", "branch"
    )
    returns = RestaurantOrderReturn.objects.filter(order__company=company).select_related("order")
    if branch is not None:
        orders = orders.filter(branch=branch)
        returns = returns.filter(order__branch=branch)

    def _in_period(day):
        if date_from and day < date_from:
            return False
        if date_to and day > date_to:
            return False
        return True

    rows = {}

    def _row(day):
        return rows.setdefault(
            day,
            {
                "date": str(day),
                "orders": 0,
                "subtotal": ZERO,
                "tax": ZERO,
                "total": ZERO,
                "returns": 0,
                "returns_subtotal": ZERO,
                "returns_tax": ZERO,
                "returns_total": ZERO,
                # بند ٢١٥: الملغى بند مستقل لا يُسقط من التقرير. الطلب المدفوع
                # يبقى في يوم قبضه، والإلغاء (عكس القبض 4000/2100) يقع في يوم
                # الإلغاء — نفس ما في الأستاذ بالحرف.
                "cancelled": 0,
                "cancelled_subtotal": ZERO,
                "cancelled_tax": ZERO,
                "cancelled_total": ZERO,
            },
        )

    order_ids = []
    cancelled_ids = []
    for order in orders:
        day = _day(order.treasury_transaction.transaction_date)
        if _in_period(day):
            order_ids.append(order.pk)
            row = _row(day)
            row["orders"] += 1
            row["subtotal"] += _money(order.subtotal)
            row["tax"] += _money(order.tax_total)
            row["total"] += _money(order.total_amount)
        # إلغاء الطلب المدفوع يعكس الإيراد والضريبة في الدفتر، وكان التقرير
        # يعرض الإيراد كاملًا ويضيف قيد الإلغاء في المقارنة فقط — فيخالف
        # الأستاذ في كل طلب ملغى. الإلغاء يُخصم من يوم **الإلغاء** لا يوم
        # القبض، فالتقرير يتبع حركة الدفتر يومًا بيوم.
        cancel_txn = order.cancellation_transaction
        if cancel_txn is None:
            continue
        cancel_day = _day(cancel_txn.transaction_date)
        if not _in_period(cancel_day):
            continue
        cancelled_ids.append(order.pk)
        cancel_row = _row(cancel_day)
        cancel_row["cancelled"] += 1
        cancel_row["cancelled_subtotal"] += _money(order.subtotal)
        cancel_row["cancelled_tax"] += _money(order.tax_total)
        cancel_row["cancelled_total"] += _money(order.total_amount)

    for document in returns:
        day = _day(document.return_date)
        if not _in_period(day):
            continue
        row = _row(day)
        row["returns"] += 1
        row["returns_subtotal"] += _money(document.subtotal)
        row["returns_tax"] += _money(document.tax_total)
        row["returns_total"] += _money(document.total)

    day_rows = []
    for day in sorted(rows):
        row = rows[day]
        net_subtotal = _money(row["subtotal"] - row["returns_subtotal"] - row["cancelled_subtotal"])
        net_tax = _money(row["tax"] - row["returns_tax"] - row["cancelled_tax"])
        net_total = _money(row["total"] - row["returns_total"] - row["cancelled_total"])
        net_orders = max(row["orders"] - row["cancelled"], 0)
        day_rows.append(
            {
                **{key: (str(value) if isinstance(value, Decimal) else value) for key, value in row.items()},
                "net_subtotal": str(net_subtotal),
                "net_tax": str(net_tax),
                "net_total": str(net_total),
                # عدد الأوردرات الصافي لا ينزل تحت الصفر: فترة فيها إلغاء بيع
                # سابق (بلا بيع فيها) كان عددها -1، ولو اتجمعت على أيام
                # بتأكل من عدد أيام تانية. المبلغ يفضل بإشارته (حركة الدفتر)
                # والملغى ظاهر في عموده — الفرق بين العدد والمبلغ مقصود.
                "net_orders": net_orders,
                # متوسط الفاتورة على الصافي: يوم فيه بيع وإلغاء بنفس اليوم
                # كان يقسم الصافي على عدد البيع وحده فيُقلّل المتوسط.
                "average_ticket": str(_money(net_total / net_orders)) if net_orders > 0 else "0.00",
            }
        )

    # نصيب الأصناف: بنود الطلبات المدفوعة داخل الفترة ناقص المرتجع منها.
    category_rows = {}

    def _category_entry(category):
        return category_rows.setdefault(
            category,
            # `reduced_by` يوضّح للمحاسب أن الصف صافي مرتجع/إلغاء لا بيعًا خالصًا.
            {"category": category, "quantity": ZERO, "subtotal": ZERO, "tax": ZERO, "reduced_by": ""},
        )

    lines = RestaurantOrderLine.objects.filter(order_id__in=order_ids).select_related("menu_item")
    cancelled_lines = list(RestaurantOrderLine.objects.filter(order_id__in=cancelled_ids).select_related("menu_item"))
    for line in lines:
        category = (line.menu_item.category if line.menu_item_id else "") or "بدون تصنيف"
        entry = _category_entry(category)
        entry["quantity"] += Decimal(line.quantity or 0)
        entry["subtotal"] += line.line_subtotal
        entry["tax"] += line.line_tax
    returned_lines = RestaurantOrderReturnLine.objects.filter(return_document__order_id__in=order_ids).select_related(
        "order_line__menu_item"
    )
    # بنود الطلب الملغى تُخصم من نصيب التصنيف: بند ٢١٥ — وإلا اختلف مجموع
    # نصيب الأصناف عن صافي التقرير في كل طلب ملغى.
    for line in cancelled_lines:
        category = (line.menu_item.category if line.menu_item_id else "") or "بدون تصنيف"
        entry = _category_entry(category)
        entry["quantity"] -= Decimal(line.quantity or 0)
        entry["subtotal"] -= line.line_subtotal
        entry["tax"] -= line.line_tax
        entry["reduced_by"] = "إلغاء"
    for returned in returned_lines:
        line = returned.order_line
        category = (line.menu_item.category if line.menu_item_id else "") or "بدون تصنيف"
        entry = _category_entry(category)
        quantity = Decimal(returned.quantity or 0)
        entry["quantity"] -= quantity
        entry["reduced_by"] = "إلغاء ومرتجع" if entry["reduced_by"] else "مرتجع"
        entry["subtotal"] -= quantity * (line.unit_price or ZERO)
        entry["tax"] -= _money(quantity * (line.unit_price or ZERO) * (line.tax_rate or ZERO) / Decimal("100"))

    money_keys = (
        "subtotal",
        "tax",
        "total",
        "returns_subtotal",
        "returns_tax",
        "returns_total",
        "net_subtotal",
        "net_tax",
        "net_total",
    )
    totals = {key: str(_money(sum((Decimal(row[key]) for row in day_rows), ZERO))) for key in money_keys}
    totals["orders"] = sum(row["orders"] for row in day_rows)
    totals["returns"] = sum(row["returns"] for row in day_rows)
    totals["cancelled"] = sum(row["cancelled"] for row in day_rows)
    totals["net_orders"] = max(totals["orders"] - totals["cancelled"], 0)
    totals["average_ticket"] = (
        str(_money(Decimal(totals["net_total"]) / totals["net_orders"])) if totals["net_orders"] > 0 else "0.00"
    )

    # رقم الدفتر لنفس الفترة: من قيود المستندات نفسها (قبض الطلب، إلغاؤه،
    # المرتجع) لا من نوع مصدر مُخمَّن — فالمطابقة دقيقة.
    entry_ids = set()
    for order in orders:
        if (
            _in_period(_day(order.treasury_transaction.transaction_date))
            and order.treasury_transaction.journal_entry_id
        ):
            entry_ids.add(order.treasury_transaction.journal_entry_id)
        # قيد الإلغاء يدخل بترحيله هو لا بتاريخ القبض: إلغاء في شهر لاحق
        # كان يدخل ضمن فترة القبض فيقرأ التقرير رقمًا لا يخص الفترة.
        cancel_txn = order.cancellation_transaction
        if cancel_txn is not None and _in_period(_day(cancel_txn.transaction_date)) and cancel_txn.journal_entry_id:
            entry_ids.add(cancel_txn.journal_entry_id)
    for document in returns:
        if not _in_period(_day(document.return_date)):
            continue
        if document.treasury_transaction_id and document.treasury_transaction.journal_entry_id:
            entry_ids.add(document.treasury_transaction.journal_entry_id)
    journal_lines = effective_journal_lines(company).filter(entry_id__in=list(entry_ids))
    ledger_revenue = _money(
        journal_lines.filter(account=default_revenue_account(company)).aggregate(
            total=models.Sum(models.F("credit") - models.F("debit"))
        )["total"]
        or ZERO
    )
    # حساب الضريبة من ربط الشركة (الربط ثم ٢١٠٠): تقرير يقرأ ٢١٠٠ وحده
    # يعرض ضريبة صفرًا لشركة ربطت ضريبتها على حساب آخر.
    try:
        vat_account_row = vat_account(company)
    except ValueError:
        vat_account_row = None
    if vat_account_row is None:
        ledger_vat = ZERO
    else:
        ledger_vat = _money(
            journal_lines.filter(account=vat_account_row).aggregate(
                total=models.Sum(models.F("credit") - models.F("debit"))
            )["total"]
            or ZERO
        )
    ledger = {
        "revenue": str(ledger_revenue),
        "vat": str(ledger_vat),
        "revenue_difference": str(_money(Decimal(totals["net_subtotal"]) - ledger_revenue)),
        "vat_difference": str(_money(Decimal(totals["net_tax"]) - ledger_vat)),
    }

    return {
        "date_from": str(date_from) if date_from else "",
        "date_to": str(date_to) if date_to else "",
        "branch": branch.pk if branch is not None else None,
        "basis": "ledger_dates",
        "basis_note": (
            "تاريخ كل سطر هو تاريخ حركته في الدفتر (قبض الخزينة للطلب، تاريخ المرتجع، تاريخ إلغاء "
            "الطلب المدفوع)، فمجموع التقرير يطابق إيراد وضريبة المطعم في الأستاذ لنفس الفترة."
        ),
        # RES-1 (٢٠/١٢): المطعم بلا مخزون ولا وصفات، فلا تكلفة بضاعة ولا هامش.
        # التقرير يقولها صراحةً لأي قارئ (شاشة أو تصدير): الإيراد هنا وحده لا
        # يُبنى عليه هامش، لأن التكلفة غير محتسبة أصلًا — والادعاء الكاذب أسوأ
        # من الغياب. `cogs_computed` علم للقارئ الآلي، و`cost_note` نصه المفهوم.
        "cogs_computed": False,
        "cost_note": (
            "تكلفة البضاعة غير محتسبة: موديول المطعم لا يحتفظ بمخزون ولا وصفات، "
            "فلا يُرحَّل قيد تكلفة ولا يُعرض هامش. الأرقام هنا بيع وضريبة وتحصيل فقط."
        ),
        "days": day_rows,
        "by_category": [
            {
                "category": row["category"],
                "quantity": str(row["quantity"]),
                "subtotal": str(_money(row["subtotal"])),
                "tax": str(_money(row["tax"])),
                "reduced_by": row["reduced_by"],
            }
            for row in sorted(category_rows.values(), key=lambda r: r["category"])
        ],
        "totals": totals,
        "ledger": ledger,
        "matches_ledger": ledger["revenue_difference"] == "0.00" and ledger["vat_difference"] == "0.00",
    }
