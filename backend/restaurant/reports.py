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

from accounting.services import effective_journal_lines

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
    orders = RestaurantOrder.objects.filter(company=company, treasury_transaction__isnull=False).select_related(
        "treasury_transaction", "branch"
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
            },
        )

    order_ids = []
    for order in orders:
        day = _day(order.treasury_transaction.transaction_date)
        if not _in_period(day):
            continue
        order_ids.append(order.pk)
        row = _row(day)
        row["orders"] += 1
        row["subtotal"] += _money(order.subtotal)
        row["tax"] += _money(order.tax_total)
        row["total"] += _money(order.total_amount)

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
        net_subtotal = _money(row["subtotal"] - row["returns_subtotal"])
        net_tax = _money(row["tax"] - row["returns_tax"])
        net_total = _money(row["total"] - row["returns_total"])
        day_rows.append(
            {
                **{key: (str(value) if isinstance(value, Decimal) else value) for key, value in row.items()},
                "net_subtotal": str(net_subtotal),
                "net_tax": str(net_tax),
                "net_total": str(net_total),
                "average_ticket": str(_money(net_total / row["orders"])) if row["orders"] else "0.00",
            }
        )

    # نصيب الأصناف: بنود الطلبات المدفوعة داخل الفترة ناقص المرتجع منها.
    category_rows = {}

    def _category_entry(category):
        return category_rows.setdefault(
            category, {"category": category, "quantity": ZERO, "subtotal": ZERO, "tax": ZERO}
        )

    lines = RestaurantOrderLine.objects.filter(order_id__in=order_ids).select_related("menu_item")
    for line in lines:
        category = (line.menu_item.category if line.menu_item_id else "") or "بدون تصنيف"
        entry = _category_entry(category)
        entry["quantity"] += Decimal(line.quantity or 0)
        entry["subtotal"] += line.line_subtotal
        entry["tax"] += line.line_tax
    returned_lines = RestaurantOrderReturnLine.objects.filter(return_document__order_id__in=order_ids).select_related(
        "order_line__menu_item"
    )
    for returned in returned_lines:
        line = returned.order_line
        category = (line.menu_item.category if line.menu_item_id else "") or "بدون تصنيف"
        entry = _category_entry(category)
        quantity = Decimal(returned.quantity or 0)
        entry["quantity"] -= quantity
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
    totals["average_ticket"] = (
        str(_money(Decimal(totals["net_total"]) / totals["orders"])) if totals["orders"] else "0.00"
    )

    # رقم الدفتر لنفس الفترة: من قيود المستندات نفسها (قبض الطلب، إلغاؤه،
    # المرتجع) لا من نوع مصدر مُخمَّن — فالمطابقة دقيقة.
    entry_ids = set()
    for order in orders:
        if not _in_period(_day(order.treasury_transaction.transaction_date)):
            continue
        if order.treasury_transaction.journal_entry_id:
            entry_ids.add(order.treasury_transaction.journal_entry_id)
        if order.cancellation_transaction_id and order.cancellation_transaction.journal_entry_id:
            entry_ids.add(order.cancellation_transaction.journal_entry_id)
    for document in returns:
        if not _in_period(_day(document.return_date)):
            continue
        if document.treasury_transaction_id and document.treasury_transaction.journal_entry_id:
            entry_ids.add(document.treasury_transaction.journal_entry_id)
    journal_lines = effective_journal_lines(company).filter(entry_id__in=list(entry_ids))
    ledger_revenue = _money(
        journal_lines.filter(account__code="4000").aggregate(total=models.Sum(models.F("credit") - models.F("debit")))[
            "total"
        ]
        or ZERO
    )
    ledger_vat = _money(
        journal_lines.filter(account__code="2100").aggregate(total=models.Sum(models.F("credit") - models.F("debit")))[
            "total"
        ]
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
            "تاريخ كل سطر هو تاريخ حركته في الدفتر (قبض الخزينة للطلب، تاريخ المرتجع)، "
            "فمجموع التقرير يطابق إيراد وضريبة المطعم في الأستاذ لنفس الفترة."
        ),
        "days": day_rows,
        "by_category": [
            {
                "category": row["category"],
                "quantity": str(row["quantity"]),
                "subtotal": str(_money(row["subtotal"])),
                "tax": str(_money(row["tax"])),
            }
            for row in sorted(category_rows.values(), key=lambda r: r["category"])
        ],
        "totals": totals,
        "ledger": ledger,
        "matches_ledger": ledger["revenue_difference"] == "0.00" and ledger["vat_difference"] == "0.00",
    }
