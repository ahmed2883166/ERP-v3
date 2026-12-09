"""خدمات الموازنات: مخطط مقابل فعلي من القيود الفعّالة.

الموازنة رقابة قبل الترحيل، لا تقرير بعدها فقط: `accounting.services.post_journal`
يفحص كل قيد يجعل حساب مصروف يتجاوز سطر موازنة شهره، ويرفض ترحيله بـ
`BudgetOverrunConfirmationRequired` حتى يأتي تأكيد صريح (`confirm_budget_overrun=True`
أو الترويسة `X-CONFIRM-BUDGET-OVERRUN`)؛ وبعد التأكيد يُرحَّل القيد ويُسجَّل
التأكيد في سجل التدقيق ويُرسَل إشعار بريد لمديري الشركة، ثم يعرض هذا التقرير
المخطط مقابل الفعلي والانحراف.
"""

import calendar
import datetime
from decimal import Decimal, ROUND_HALF_UP

from django.db.models import Sum

from accounting.services import effective_journal_lines


def _to_cents(value: Decimal) -> Decimal:
    return Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _natural_net(kind: str, debit: Decimal, credit: Decimal) -> Decimal:
    """صافي في الاتجاه الطبيعي للحساب (إيراد/مصروف/أصل/خصم)."""
    net = Decimal(debit or "0") - Decimal(credit or "0")
    if kind in ("liability", "equity", "revenue"):
        net = -net
    return _to_cents(net)


def budget_vs_actual(company, fiscal_year, up_to_month=None) -> dict:
    """تقرير موازنة مقابل فعلي لسنة مالية: لكل حساب له موازنة.

    المخطط = مجموع أشهر السنة (أو حتى الشهر المحدد)؛ الفعلي = صافي
    القيود الفعّالة (مرحّلة + معكوسة يلغيها قيد العكس) في الفترة نفسها
    بالاتجاه الطبيعي للحساب؛ الانحراف = فعلي − مخطط.
    """
    from .models import BudgetLine

    if up_to_month is not None:
        months = [m for m in range(1, 13) if m <= up_to_month]
        # نهاية الشهر المطلوب: بداية السنة + (الشهر − 1) شهرًا.
        start = fiscal_year.start_date
        month_index = (start.month - 1) + (up_to_month - 1)
        month_date = datetime.date(start.year + month_index // 12, month_index % 12 + 1, 1)
        last_day = calendar.monthrange(month_date.year, month_date.month)[1]
        end = datetime.date(month_date.year, month_date.month, last_day)
        if end > fiscal_year.end_date:
            end = fiscal_year.end_date
    else:
        months = list(range(1, 13))
        end = fiscal_year.end_date

    budgeted = (
        BudgetLine.objects.filter(
            company=company,
            fiscal_year=fiscal_year,
            month__in=months,
        )
        .values("account__code", "account__name_ar", "account__kind")
        .annotate(amount=Sum("amount"))
        .order_by("account__code")
    )
    actuals = {
        row["account__code"]: _natural_net(row["account__kind"], row["debit"], row["credit"])
        for row in (
            effective_journal_lines(company)
            .filter(entry__entry_date__gte=fiscal_year.start_date, entry__entry_date__lte=end)
            # قيود الإقفال تصفّر الإيراد/المصروف إلى حقوق الملكية؛
            # إدخالها في الفعلي يلغي أداء السنة، فتُستبعد (وعكسها يرث نوعها).
            .exclude(entry__source_type="closing")
            .values("account__code", "account__kind")
            .annotate(debit=Sum("debit"), credit=Sum("credit"))
        )
    }
    rows = []
    total_budgeted = Decimal("0")
    total_actual = Decimal("0")
    for row in budgeted:
        code = row["account__code"]
        budget = _to_cents(row["amount"] or Decimal("0"))
        actual = _to_cents(actuals.get(code, Decimal("0")))
        variance = _to_cents(actual - budget)
        # التجاوز في الاتجاه السيئ حسب طبيعة الحساب: مصروف/أصل/خصوم
        # يتجاوز المخطط تجاوزٌ (التزامات أكبر من المخطط عبء زائد)،
        # وإيراد/حقوق ملكية دون المخطط تقصيرٌ.
        if row["account__kind"] in ("expense", "asset", "liability"):
            overrun = actual > budget
        else:
            overrun = budget > 0 and actual < budget
        rows.append(
            {
                "account_code": code,
                "account_name": row["account__name_ar"],
                "kind": row["account__kind"],
                "budgeted": str(budget),
                "actual": str(actual),
                "variance": str(variance),
                "variance_pct": (str(_to_cents(variance / budget * Decimal("100"))) if budget != 0 else None),
                "overrun": overrun,
            }
        )
        total_budgeted += budget
        total_actual += actual
    return {
        "fiscal_year": fiscal_year.name,
        "up_to_month": up_to_month,
        "date_from": str(fiscal_year.start_date),
        "date_to": str(end),
        "rows": rows,
        "totals": {
            "budgeted": str(_to_cents(total_budgeted)),
            "actual": str(_to_cents(total_actual)),
            "variance": str(_to_cents(total_actual - total_budgeted)),
        },
    }
