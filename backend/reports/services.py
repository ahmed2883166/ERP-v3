"""التقارير التجارية — تُبنى كلها من القيود المرحّلة والمستندات المرحّلة.

قاعدة: كل رقم مصدره قيد مرحّل (trial_balance) أو مستند POSTED،
فلا يمكن لتقرير أن يختلف عن الدفاتر.
"""
import datetime
from collections import defaultdict
from decimal import Decimal

from django.db.models import Count, Sum

from accounting.models import JournalEntry, JournalLine
from accounting.services import trial_balance
from retail.costing import stock_value
from retail.models import (
    CustomerReceipt, Product, SalesInvoice, SalesInvoiceLine, SalesReturn,
    Stock,
)

CENT = Decimal("0.01")

# مجموعات أكواد الدليل الكامل (34 حسابًا) — تُستخدم في قائمة الدخل والميزانية
# والنسب. (تصحيح المرحلة 7: النسخة السابقة غطّت 15 حسابًا فقط فأسقطت
# إيرادات المقاولات والطبّي ومصروفات المرتبات والإهلاك وتكاليف المشاريع،
# فكانت قائمة الدخل والميزانية ناقصتين لأي شركة تستخدمها.)
REVENUE_CODES = {"4000", "4100", "4200", "4210", "4300", "4310"}
COGS_CODES = {"5000"}
PROJECT_COST_CODES = {"6300"}
STD_VARIANCE_CODES = {"5100"}
STOCK_DIFF_CODES = {"5200"}
OTHER_EXPENSE_CODES = {"6000", "6100", "6200", "6210", "6400", "6401"}
ALL_EXPENSE_CODES = (
    COGS_CODES | PROJECT_COST_CODES | STD_VARIANCE_CODES
    | STOCK_DIFF_CODES | OTHER_EXPENSE_CODES
)
ASSET_CODES = {
    "1000", "1010", "1100", "1120", "1150", "1200", "1300", "1310",
    "1400", "1410",
}
LIABILITY_CODES = {"2000", "2100", "2110", "2200", "2210", "2300"}
EQUITY_CODES = {"3000", "3100"}
# الأصول المتداولة (كل الأصول عدا صافي الأصول الثابتة 1400 + 1410).
CURRENT_ASSET_CODES = {
    "1000", "1010", "1100", "1120", "1150", "1200", "1300", "1310",
}
CASH_CODES = {"1000", "1010"}
# تصنيف التدفقات النقدية حسب الحساب المقابل في القيد.
INVESTING_CODES = {"1400", "1410"}
FINANCING_CODES = {"3000", "3100"}


def _money(value) -> str:
    return str(Decimal(value or "0").quantize(CENT))


def _account_net(rows, codes):
    """صافي حسابات بأكواد معينة: مدين − دائن لحسابات الأصول/المصروفات،
    والعكس لحسابات الخصوم/حقوق الملكية/الإيرادات."""
    total = Decimal("0")
    for row in rows:
        if row["code"] in codes:
            net = Decimal(row["debit"] or "0") - Decimal(row["credit"] or "0")
            if row["kind"] in ("liability", "equity", "revenue"):
                net = -net
            total += net
    return total.quantize(CENT)


def income_statement(company, date_from, date_to) -> dict:
    """قائمة الدخل لفترة: إيرادات − تكلفة بضاعة − مصروفات = صافي الربح."""
    rows = trial_balance(company, date_from=date_from, date_to=date_to)["rows"]
    revenue = _account_net(rows, REVENUE_CODES)
    cogs = _account_net(rows, COGS_CODES)
    project_costs = _account_net(rows, PROJECT_COST_CODES)
    std_variance = _account_net(rows, STD_VARIANCE_CODES)
    stock_diff = _account_net(rows, STOCK_DIFF_CODES)
    other_expenses = _account_net(rows, OTHER_EXPENSE_CODES)
    gross_profit = revenue - cogs
    net_income = (gross_profit - project_costs - std_variance
                  - stock_diff - other_expenses)
    return {
        "company": company.id,
        "date_from": str(date_from),
        "date_to": str(date_to),
        "revenue": _money(revenue),
        "cogs": _money(cogs),
        "gross_profit": _money(gross_profit),
        "project_costs": _money(project_costs),
        "standard_cost_variance": _money(std_variance),
        "stock_difference": _money(stock_diff),
        "other_expenses": _money(other_expenses),
        "net_income": _money(net_income),
    }


def balance_sheet(company, as_of_date) -> dict:
    """الميزانية في تاريخ: أصول = خصوم + حقوق ملكية + صافي ربح كل الفترات."""
    rows = trial_balance(company, date_to=as_of_date)["rows"]
    assets = _account_net(rows, ASSET_CODES)
    liabilities = _account_net(rows, LIABILITY_CODES)
    equity = _account_net(rows, EQUITY_CODES)
    # صافي ربح كل الفترات = إيرادات − كل المصروفات.
    revenue = _account_net(rows, REVENUE_CODES)
    expenses = _account_net(rows, ALL_EXPENSE_CODES)
    net_income = revenue - expenses
    total_equity = equity + net_income
    balanced = assets == (liabilities + total_equity)
    return {
        "company": company.id,
        "as_of": str(as_of_date),
        "assets": _money(assets),
        "liabilities": _money(liabilities),
        "equity": _money(equity),
        "net_income": _money(net_income),
        "total_equity": _money(total_equity),
        "balanced": balanced,
        "difference": _money(assets - liabilities - total_equity),
    }


def ar_aging(company, as_of_date) -> dict:
    """أعمار الذمم المدينة: تحصيلات ومرتجعات تُوزَّع على أقدم الفواتير أولًا (FIFO).

    الرصيد الافتتاحي للعميل يُدرج في شريحة 90+ يومًا.
    """
    invoices = list(
        SalesInvoice.objects.filter(
            company=company, status=SalesInvoice.Status.POSTED,
            invoice_date__lte=as_of_date,
        ).select_related("customer").order_by("invoice_date", "id")
    )
    balances = {inv.id: Decimal(inv.total) for inv in invoices}

    def _allocate(customer_id, amount, preferred_invoice_id=None):
        remaining = Decimal(amount)
        if preferred_invoice_id and preferred_invoice_id in balances:
            take = min(balances[preferred_invoice_id], remaining)
            balances[preferred_invoice_id] -= take
            remaining -= take
        if remaining > 0:
            for inv in invoices:
                if inv.customer_id != customer_id:
                    continue
                if balances[inv.id] <= 0:
                    continue
                take = min(balances[inv.id], remaining)
                balances[inv.id] -= take
                remaining -= take
                if remaining <= 0:
                    break
        return remaining

    returns = SalesReturn.objects.filter(
        company=company, status=SalesReturn.Status.POSTED,
        return_date__lte=as_of_date,
    ).order_by("return_date", "id")
    for ret in returns:
        _allocate(ret.customer_id, ret.total,
                  preferred_invoice_id=ret.sales_invoice_id)

    receipts = CustomerReceipt.objects.filter(
        company=company, receipt_date__lte=as_of_date,
    ).order_by("receipt_date", "id")
    for rcpt in receipts:
        _allocate(rcpt.customer_id, rcpt.amount)

    buckets = {"current": Decimal("0"), "31_60": Decimal("0"),
               "61_90": Decimal("0"), "over_90": Decimal("0")}
    per_customer = {}
    for inv in invoices:
        bal = balances[inv.id]
        if bal <= 0:
            continue
        age = (as_of_date - inv.invoice_date).days
        if age <= 30:
            bucket = "current"
        elif age <= 60:
            bucket = "31_60"
        elif age <= 90:
            bucket = "61_90"
        else:
            bucket = "over_90"
        buckets[bucket] += bal
        entry = per_customer.setdefault(inv.customer_id, {
            "customer_id": inv.customer_id,
            "customer_name": inv.customer.name,
            "current": Decimal("0"), "31_60": Decimal("0"),
            "61_90": Decimal("0"), "over_90": Decimal("0"),
            "total": Decimal("0"),
        })
        entry[bucket] += bal
        entry["total"] += bal

    # الرصيد الافتتاحي للعملاء — في شريحة 90+ يومًا.
    from partners.models import Customer

    for cust in Customer.objects.filter(company=company, opening_balance__gt=0):
        opening = Decimal(cust.opening_balance)
        buckets["over_90"] += opening
        entry = per_customer.setdefault(cust.id, {
            "customer_id": cust.id,
            "customer_name": cust.name,
            "current": Decimal("0"), "31_60": Decimal("0"),
            "61_90": Decimal("0"), "over_90": Decimal("0"),
            "total": Decimal("0"),
        })
        entry["over_90"] += opening
        entry["total"] += opening

    total = sum(buckets.values(), Decimal("0"))
    customers = [
        {**c, "current": _money(c["current"]), "31_60": _money(c["31_60"]),
         "61_90": _money(c["61_90"]), "over_90": _money(c["over_90"]),
         "total": _money(c["total"])}
        for c in sorted(per_customer.values(), key=lambda x: -x["total"])
    ]
    return {
        "company": company.id,
        "as_of": str(as_of_date),
        "buckets": {k: _money(v) for k, v in buckets.items()},
        "total": _money(total),
        "customers": customers,
    }


def sales_by_product(company, date_from, date_to) -> dict:
    """المبيعات حسب المنتج من بنود الفواتير المرحّلة (مطروحًا منها المرتجعات)."""
    lines = (
        SalesInvoiceLine.objects.filter(
            invoice__company=company,
            invoice__status=SalesInvoice.Status.POSTED,
            invoice__invoice_date__gte=date_from,
            invoice__invoice_date__lte=date_to,
        ).values("product__id", "product__name", "product__sku")
        .annotate(
            quantity=Sum("quantity"),
            revenue=Sum("line_total"),
            cogs=Sum("cogs_amount"),
        )
        .order_by("-revenue")
    )
    # المرتجعات المرحّلة في نفس الفترة تُطرح من مبيعات المنتج.
    from retail.models import SalesReturnLine

    returns = (
        SalesReturnLine.objects.filter(
            sales_return__company=company,
            sales_return__status=SalesReturn.Status.POSTED,
            sales_return__return_date__gte=date_from,
            sales_return__return_date__lte=date_to,
        ).values("product__id")
        .annotate(
            quantity=Sum("quantity"),
            revenue=Sum("line_total"),
            cogs=Sum("cogs_amount"),
        )
    )
    returns_by_product = {r["product__id"]: r for r in returns}
    rows = []
    for row in lines:
        ret = returns_by_product.get(row["product__id"])
        revenue = Decimal(row["revenue"] or "0")
        cogs = Decimal(row["cogs"] or "0")
        quantity = Decimal(row["quantity"] or "0")
        if ret:
            revenue -= Decimal(ret["revenue"] or "0")
            cogs -= Decimal(ret["cogs"] or "0")
            quantity -= Decimal(ret["quantity"] or "0")
        rows.append({
            "product_id": row["product__id"],
            "product_name": row["product__name"],
            "sku": row["product__sku"],
            "quantity": str(quantity),
            "revenue": _money(revenue),
            "cogs": _money(cogs),
            "gross_profit": _money(revenue - cogs),
        })
    rows.sort(key=lambda r: Decimal(r["revenue"]), reverse=True)
    total_revenue = sum((Decimal(r["revenue"]) for r in rows), Decimal("0"))
    return {
        "company": company.id,
        "date_from": str(date_from),
        "date_to": str(date_to),
        "rows": rows,
        "total_revenue": _money(total_revenue),
    }


def sales_by_customer(company, date_from, date_to) -> dict:
    """المبيعات حسب العميل: فواتير مرحّلة − مرتجعات مرحّلة."""
    invoices = (
        SalesInvoice.objects.filter(
            company=company, status=SalesInvoice.Status.POSTED,
            invoice_date__gte=date_from, invoice_date__lte=date_to,
        ).values("customer__id", "customer__name")
        .annotate(total=Sum("total"), count=Count("id"))
        .order_by("-total")
    )
    returns = (
        SalesReturn.objects.filter(
            company=company, status=SalesReturn.Status.POSTED,
            return_date__gte=date_from, return_date__lte=date_to,
        ).values("customer__id").annotate(total=Sum("total"))
    )
    returns_by_customer = {r["customer__id"]: Decimal(r["total"] or "0")
                           for r in returns}
    rows = []
    for row in invoices:
        inv_total = Decimal(row["total"] or "0")
        ret_total = returns_by_customer.get(row["customer__id"], Decimal("0"))
        rows.append({
            "customer_id": row["customer__id"],
            "customer_name": row["customer__name"],
            "invoices_count": row["count"],
            "sales": _money(inv_total),
            "returns": _money(ret_total),
            "net_sales": _money(inv_total - ret_total),
        })
    total_net = sum((Decimal(r["net_sales"]) for r in rows), Decimal("0"))
    return {
        "company": company.id,
        "date_from": str(date_from),
        "date_to": str(date_to),
        "rows": rows,
        "total_net_sales": _money(total_net),
    }


def sales_by_period(company, date_from, date_to, group="month") -> dict:
    """المبيعات حسب الفترة (يوم/شهر) من الفواتير المرحّلة."""
    invoices = SalesInvoice.objects.filter(
        company=company, status=SalesInvoice.Status.POSTED,
        invoice_date__gte=date_from, invoice_date__lte=date_to,
    ).order_by("invoice_date")
    buckets = {}
    for inv in invoices:
        if group == "day":
            key = inv.invoice_date.isoformat()
        else:
            key = inv.invoice_date.strftime("%Y-%m")
        entry = buckets.setdefault(key, {"period": key, "count": 0,
                                         "total": Decimal("0")})
        entry["count"] += 1
        entry["total"] += Decimal(inv.total)
    rows = [
        {"period": k, "count": v["count"], "total": _money(v["total"])}
        for k, v in sorted(buckets.items())
    ]
    total = sum((Decimal(r["total"]) for r in rows), Decimal("0"))
    return {
        "company": company.id,
        "date_from": str(date_from),
        "date_to": str(date_to),
        "group": group,
        "rows": rows,
        "total": _money(total),
    }


def stock_report(company, branch_id=None) -> dict:
    """تقرير المخزون: الكمية + قيمة التكلفة (بطريقة التكلفة المختارة لكل منتج)."""
    stocks = Stock.objects.filter(company=company).select_related(
        "product", "branch")
    if branch_id:
        stocks = stocks.filter(branch_id=branch_id)
    rows = []
    total_value = Decimal("0")
    for stock in stocks:
        value = stock_value(company, stock.branch, stock.product)
        total_value += value
        unit_cost = (value / stock.quantity).quantize(Decimal("0.0001")) \
            if stock.quantity else Decimal("0")
        rows.append({
            "product_id": stock.product_id,
            "product_name": stock.product.name,
            "sku": stock.product.sku,
            "branch_id": stock.branch_id,
            "branch_name": stock.branch.name,
            "quantity": str(stock.quantity),
            "unit_cost": str(unit_cost),
            "value": _money(value),
            "reorder_level": str(stock.product.reorder_level),
            "low_stock": bool(
                stock.product.reorder_level > 0
                and stock.quantity <= stock.product.reorder_level
            ),
        })
    return {
        "company": company.id,
        "branch_id": branch_id,
        "rows": rows,
        "total_value": _money(total_value),
        "generated_at": datetime.datetime.now().isoformat(),
    }


# ---------------------------------------------------------------------------
# المرحلة 7 — القوائم المالية بسنة المقارنة + النسب المالية (من النواة).
#
# القاعدة نفسها: كل رقم مصدره قيد مرحّل فقط (POSTED)؛ قيد المسودة لا يؤثر
# في أي رقم هنا. المقارنة = نفس الفترة/التاريخ في سنة المقارنة.
# ---------------------------------------------------------------------------

ZERO = Decimal("0")
FOUR_PLACES = Decimal("0.0001")


def _replace_year(d, year):
    """التاريخ نفسه في سنة أخرى (29 فبراير ← 28 فبراير في سنة غير كبيسة)."""
    try:
        return d.replace(year=year)
    except ValueError:
        return d.replace(year=year, day=28)


def _cmp(current, prior):
    """مقارنة سطر: الحالي + السابق + الفرق + نسبة التغير (None إن كان السابق صفرًا)."""
    current = Decimal(current)
    prior = Decimal(prior)
    variance = (current - prior).quantize(CENT)
    if prior == 0:
        change_pct = None
    else:
        change_pct = str(((variance / prior) * Decimal("100")).quantize(CENT))
    return {
        "current": _money(current),
        "prior": _money(prior),
        "variance": _money(variance),
        "change_pct": change_pct,
    }


def _balance_map(company, date_from=None, date_to=None):
    """رصيد موقَّع لكل حساب (موجب دائمًا في اتجاه طبيعة الحساب):
    الأصول/المصروفات = مدين − دائن، الخصوم/حقوق الملكية/الإيرادات = دائن − مدين."""
    rows = trial_balance(company, date_from=date_from, date_to=date_to)["rows"]
    out = {}
    for row in rows:
        signed = Decimal(row["balance"])
        if row["kind"] in ("liability", "equity", "revenue"):
            signed = -signed
        out[row["code"]] = signed.quantize(CENT)
    return out


def _sum_codes(balances, codes):
    return sum((balances.get(code, ZERO) for code in codes), ZERO).quantize(CENT)


def income_statement_comparison(company, date_from, date_to, compare_year):
    """قائمة الدخل مع سنة المقارنة: نفس الفترة في سنة المقارنة."""
    prior_from = _replace_year(date_from, compare_year)
    prior_to = _replace_year(date_to, compare_year)
    current = income_statement(company, date_from, date_to)
    prior = income_statement(company, prior_from, prior_to)
    keys = ("revenue", "cogs", "gross_profit", "project_costs",
            "standard_cost_variance", "stock_difference", "other_expenses",
            "net_income")
    return {
        "company": company.id,
        "date_from": str(date_from),
        "date_to": str(date_to),
        "compare_year": compare_year,
        "prior_date_from": str(prior_from),
        "prior_date_to": str(prior_to),
        "current": current,
        "prior": prior,
        "comparison": {k: _cmp(current[k], prior[k]) for k in keys},
    }


def balance_sheet_comparison(company, as_of_date, compare_year):
    """الميزانية مع سنة المقارنة: نفس التاريخ في سنة المقارنة."""
    prior_as_of = _replace_year(as_of_date, compare_year)
    current = balance_sheet(company, as_of_date)
    prior = balance_sheet(company, prior_as_of)
    keys = ("assets", "liabilities", "equity", "net_income", "total_equity",
            "difference")
    return {
        "company": company.id,
        "as_of": str(as_of_date),
        "compare_year": compare_year,
        "prior_as_of": str(prior_as_of),
        "current": current,
        "prior": prior,
        "comparison": {k: _cmp(current[k], prior[k]) for k in keys},
    }


def trial_balance_comparison(company, date_from, date_to, compare_year):
    """ميزان المراجعة مع سنة المقارنة: كل حساب بسطريه الحالي والسابق + الفرق."""
    prior_from = _replace_year(date_from, compare_year) if date_from else None
    prior_to = _replace_year(date_to, compare_year) if date_to else None
    cur = trial_balance(company, date_from=date_from, date_to=date_to)
    pri = trial_balance(company, date_from=prior_from, date_to=prior_to)
    pri_by_code = {r["code"]: r for r in pri["rows"]}
    seen = set()
    rows = []
    for r in cur["rows"]:
        seen.add(r["code"])
        p = pri_by_code.get(r["code"])
        pd = Decimal(p["debit"]) if p else ZERO
        pc = Decimal(p["credit"]) if p else ZERO
        pb = Decimal(p["balance"]) if p else ZERO
        rows.append({
            "account": r["account"],
            "code": r["code"],
            "kind": r["kind"],
            "debit": _money(r["debit"]),
            "credit": _money(r["credit"]),
            "balance": _money(r["balance"]),
            "prior_debit": _money(pd),
            "prior_credit": _money(pc),
            "prior_balance": _money(pb),
            "variance": _money(Decimal(r["balance"]) - pb),
        })
    for code, p in pri_by_code.items():
        if code in seen:
            continue
        rows.append({
            "account": p["account"],
            "code": code,
            "kind": p["kind"],
            "debit": _money(0),
            "credit": _money(0),
            "balance": _money(0),
            "prior_debit": _money(p["debit"]),
            "prior_credit": _money(p["credit"]),
            "prior_balance": _money(p["balance"]),
            "variance": _money(-Decimal(p["balance"])),
        })
    rows.sort(key=lambda r: r["code"])
    return {
        "company": company.id,
        "date_from": str(date_from) if date_from else None,
        "date_to": str(date_to) if date_to else None,
        "compare_year": compare_year,
        "prior_date_from": str(prior_from) if prior_from else None,
        "prior_date_to": str(prior_to) if prior_to else None,
        "rows": rows,
        "totals": {
            "debit": _money(cur["totals"]["debit"]),
            "credit": _money(cur["totals"]["credit"]),
            "prior_debit": _money(pri["totals"]["debit"]),
            "prior_credit": _money(pri["totals"]["credit"]),
        },
    }


def _cash_balance(company, as_of_date):
    """رصيد النقدية (1000 + 1010) التراكمي حتى تاريخ — من القيود المرحّلة."""
    return _sum_codes(_balance_map(company, date_to=as_of_date), CASH_CODES)


def cash_flow(company, date_from, date_to):
    """قائمة التدفقات النقدية — الطريقة المباشرة من القيود المرحّلة:
    كل سطر على حساب نقدي (1000/1010) يُصنَّف حسب الحساب المقابل في القيد نفسه:
    - مقابل أصول ثابتة (1400/1410) → استثمارية.
    - مقابل رأس مال/رصيد افتتاحي (3000/3100) → تمويلية.
    - ما عداهما → تشغيلية (تحصيل عملاء، سداد موردين، رواتب...).
    قيد تحويل بين حسابي نقدية بلا مقابل آخر يُستبعد (لا تدفق صافي).
    التحقق: رصيد أول الفترة + صافي التدفق = رصيد آخر الفترة دائمًا."""
    cash_lines = JournalLine.objects.filter(
        entry__company=company,
        entry__status=JournalEntry.Status.POSTED,
        entry__entry_date__gte=date_from,
        entry__entry_date__lte=date_to,
        account__code__in=CASH_CODES,
    ).select_related("entry")
    by_entry = defaultdict(list)
    for line in cash_lines:
        by_entry[line.entry_id].append(line)
    counterparts = (
        JournalLine.objects.filter(entry_id__in=list(by_entry))
        .exclude(account__code__in=CASH_CODES)
        .values("entry_id", "account__code")
    )
    cp_by_entry = defaultdict(set)
    for cp in counterparts:
        cp_by_entry[cp["entry_id"]].add(cp["account__code"])

    sections = {
        key: {"inflows": ZERO, "outflows": ZERO}
        for key in ("operating", "investing", "financing")
    }
    for entry_id, lines in by_entry.items():
        cps = cp_by_entry.get(entry_id, set())
        if not cps:
            continue  # تحويل نقدية ↔ نقدية
        if cps & INVESTING_CODES:
            section = "investing"
        elif cps & FINANCING_CODES:
            section = "financing"
        else:
            section = "operating"
        for line in lines:
            net = Decimal(line.debit) - Decimal(line.credit)
            if net > 0:
                sections[section]["inflows"] += net
            elif net < 0:
                sections[section]["outflows"] += -net

    out = {}
    total_net = ZERO
    for key, vals in sections.items():
        net = (vals["inflows"] - vals["outflows"]).quantize(CENT)
        total_net += net
        out[key] = {
            "inflows": _money(vals["inflows"]),
            "outflows": _money(vals["outflows"]),
            "net": _money(net),
        }
    opening = _cash_balance(company, date_from - datetime.timedelta(days=1))
    closing = _cash_balance(company, date_to)
    return {
        "company": company.id,
        "date_from": str(date_from),
        "date_to": str(date_to),
        "method": "المباشرة — من القيود المرحّلة على حسابات النقدية (1000، 1010)",
        "operating": out["operating"],
        "investing": out["investing"],
        "financing": out["financing"],
        "net_cash_flow": _money(total_net),
        "opening_cash": _money(opening),
        "closing_cash": _money(closing),
        "check_difference": _money(opening + total_net - closing),
    }


def cash_flow_comparison(company, date_from, date_to, compare_year):
    """التدفقات النقدية مع سنة المقارنة."""
    prior_from = _replace_year(date_from, compare_year)
    prior_to = _replace_year(date_to, compare_year)
    current = cash_flow(company, date_from, date_to)
    prior = cash_flow(company, prior_from, prior_to)
    keys = ("operating", "investing", "financing")
    comparison = {
        key: _cmp(current[key]["net"], prior[key]["net"]) for key in keys
    }
    comparison["net_cash_flow"] = _cmp(
        current["net_cash_flow"], prior["net_cash_flow"])
    comparison["closing_cash"] = _cmp(
        current["closing_cash"], prior["closing_cash"])
    return {
        "company": company.id,
        "date_from": str(date_from),
        "date_to": str(date_to),
        "compare_year": compare_year,
        "prior_date_from": str(prior_from),
        "prior_date_to": str(prior_to),
        "current": current,
        "prior": prior,
        "comparison": comparison,
    }


def _div(numerator, denominator):
    """قسمة آمنة: المقام صفر ← None (لا قسمة على صفر ولا ما لا نهاية أبدًا)."""
    if denominator == 0:
        return None
    return numerator / denominator


def _ratio_str(value):
    return None if value is None else str(value.quantize(FOUR_PLACES))


def _ratio_components(company, date_from, date_to):
    """مكوّنات النسب لفترة وتاريخ: قائمة دخل الفترة + ميزانية آخر الفترة."""
    isd = income_statement(company, date_from, date_to)
    bsd = balance_sheet(company, date_to)
    bal = _balance_map(company, date_to=date_to)
    current_assets = _sum_codes(bal, CURRENT_ASSET_CODES)
    inventory = bal.get("1200", ZERO)
    current_liabilities = _sum_codes(bal, LIABILITY_CODES)
    fixed_net = bal.get("1400", ZERO) + bal.get("1410", ZERO)
    total_assets = (current_assets + fixed_net).quantize(CENT)
    total_liabilities = current_liabilities
    total_equity = Decimal(bsd["total_equity"])
    return {
        "current_assets": current_assets,
        "inventory": inventory,
        "current_liabilities": current_liabilities,
        "total_assets": total_assets,
        "total_liabilities": total_liabilities,
        "total_equity": total_equity,
        "revenue": Decimal(isd["revenue"]),
        "gross_profit": Decimal(isd["gross_profit"]),
        "net_income": Decimal(isd["net_income"]),
        "cogs": Decimal(isd["cogs"]),
        "receivables": bal.get("1100", ZERO) + bal.get("1120", ZERO),
        "payables": bal.get("2000", ZERO),
    }


def financial_ratios(company, date_from, date_to, compare_year):
    """النسب المالية — الحالية + سنة المقارنة، كلها من القيود المرحّلة.
    أيام التحصيل/المخزون/السداد تُحسب على أيام الفترة المطلوبة نفسها."""
    prior_from = _replace_year(date_from, compare_year)
    prior_to = _replace_year(date_to, compare_year)
    days = Decimal((date_to - date_from).days + 1)
    cur = _ratio_components(company, date_from, date_to)
    pri = _ratio_components(company, prior_from, prior_to)

    def _days_ratio(balance, base):
        value = _div(balance, base)
        return None if value is None else value * days

    specs = [
        ("current_ratio", "النسبة الجارية", "سيولة",
         "الأصول المتداولة ÷ الخصوم المتداولة",
         lambda c: _div(c["current_assets"], c["current_liabilities"])),
        ("quick_ratio", "النسبة السريعة", "سيولة",
         "(الأصول المتداولة − المخزون) ÷ الخصوم المتداولة",
         lambda c: _div(c["current_assets"] - c["inventory"],
                        c["current_liabilities"])),
        ("gross_margin", "هامش مجمل الربح", "ربحية",
         "مجمل الربح ÷ الإيرادات",
         lambda c: _div(c["gross_profit"], c["revenue"])),
        ("net_margin", "هامش صافي الربح", "ربحية",
         "صافي الربح ÷ الإيرادات",
         lambda c: _div(c["net_income"], c["revenue"])),
        ("roa", "العائد على الأصول", "ربحية",
         "صافي الربح ÷ إجمالي الأصول (آخر الفترة)",
         lambda c: _div(c["net_income"], c["total_assets"])),
        ("roe", "العائد على حقوق الملكية", "ربحية",
         "صافي الربح ÷ إجمالي حقوق الملكية (آخر الفترة)",
         lambda c: _div(c["net_income"], c["total_equity"])),
        ("debt_to_equity", "المديونية إلى حقوق الملكية", "مديونية",
         "إجمالي الخصوم ÷ إجمالي حقوق الملكية",
         lambda c: _div(c["total_liabilities"], c["total_equity"])),
        ("debt_to_assets", "المديونية إلى الأصول", "مديونية",
         "إجمالي الخصوم ÷ إجمالي الأصول",
         lambda c: _div(c["total_liabilities"], c["total_assets"])),
        ("receivables_days", "أيام التحصيل", "كفاءة",
         "(العملاء ÷ الإيرادات) × أيام الفترة",
         lambda c: _days_ratio(c["receivables"], c["revenue"])),
        ("inventory_days", "أيام المخزون", "كفاءة",
         "(المخزون ÷ تكلفة البضاعة) × أيام الفترة",
         lambda c: _days_ratio(c["inventory"], c["cogs"])),
        ("payables_days", "أيام السداد للموردين", "كفاءة",
         "(الموردون ÷ تكلفة البضاعة) × أيام الفترة",
         lambda c: _days_ratio(c["payables"], c["cogs"])),
    ]
    ratios = []
    for key, label, category, formula, fn in specs:
        value = fn(cur)
        prior_value = fn(pri)
        change = None
        if value is not None and prior_value is not None:
            change = str((value - prior_value).quantize(FOUR_PLACES))
        ratios.append({
            "key": key,
            "label_ar": label,
            "category_ar": category,
            "formula_ar": formula,
            "value": _ratio_str(value),
            "prior_value": _ratio_str(prior_value),
            "change": change,
        })
    money = {k: _money(v) for k, v in cur.items()}
    prior_money = {k: _money(v) for k, v in pri.items()}
    return {
        "company": company.id,
        "date_from": str(date_from),
        "date_to": str(date_to),
        "compare_year": compare_year,
        "prior_date_from": str(prior_from),
        "prior_date_to": str(prior_to),
        "days": int(days),
        "components": money,
        "prior_components": prior_money,
        "ratios": ratios,
    }
