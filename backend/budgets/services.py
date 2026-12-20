"""خدمات الموازنات: مخطط مقابل فعلي من القيود الفعّالة.

الموازنة رقابة قبل الترحيل، لا تقرير بعدها فقط: `accounting.services.post_journal`
يفحص كل قيد يجعل حساب مصروف يتجاوز سطر موازنة شهره، ويرفض ترحيله بـ
`BudgetOverrunConfirmationRequired` حتى يأتي تأكيد صريح (`confirm_budget_overrun=True`
أو الترويسة `X-CONFIRM-BUDGET-OVERRUN`)؛ وبعد التأكيد يُرحَّل القيد ويُسجَّل
التأكيد في سجل التدقيق ويُرسَل إشعار بريد لمديري الشركة. هذا التقرير يعرض
بعد ذلك المخطط مقابل الفعلي والانحراف، ويفصل المصروفات عن الإيرادات لأن
جمعهما في رقم واحد لا معنى محاسبي له.
"""

import calendar
import datetime
from decimal import Decimal, ROUND_HALF_UP

from django.db.models import Sum

from accounting.services import effective_journal_lines

# أقسام التقرير: كل سطر يُنسب إلى قسم بطبيعة حسابه.
SECTIONS = ("expense", "revenue", "asset", "liability", "equity")
# الاتجاه السيئ للانحراف حسب طبيعة الحساب: مصروف/أصل/خصم يتجاوز المخطط
# تجاوزٌ (التزامات أكبر من المخطط عبء زائد)، وإيراد/حقوق ملكية دون
# المخطط تقصيرٌ.
BAD_WHEN_ABOVE = ("expense", "asset", "liability")


def _to_cents(value: Decimal) -> Decimal:
    return Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _natural_net(kind: str, debit: Decimal, credit: Decimal) -> Decimal:
    """صافي في الاتجاه الطبيعي للحساب (إيراد/مصروف/أصل/خصم)."""
    net = Decimal(debit or "0") - Decimal(credit or "0")
    if kind in ("liability", "equity", "revenue"):
        net = -net
    return _to_cents(net)


def _build_row(code, name, kind, budget, actual, has_budget):
    """سطر تقرير واحد: مخطط، فعلي، انحراف، وعلامتا التجاوز والانحراف غير الملائم.

    `overrun` حرفيًا: الفعلي أكبر من المخطط (يتجاوز السقف) — صحيح للمصروف،
    وهو «فوق المستهدف» للإيراد وليس تجاوزًا سيئًا. حساب بلا سطر موازنة ليس
    له سقف أصلًا فلا تجاوز عليه: `has_budget` شرط فيه كما في `unfavorable`،
    وإلا ظهر كل حساب بصرف بلا موازنة «متجاوزًا» موازنة صفرية لم يعتمدها أحد.
    `unfavorable` هو الانحراف في الاتجاه السيئ حسب طبيعة الحساب، وهو ما
    يُبرَز في الواجهة.
    """
    variance = _to_cents(actual - budget)
    if kind in BAD_WHEN_ABOVE:
        unfavorable = has_budget and actual > budget
    else:
        unfavorable = has_budget and budget > 0 and actual < budget
    return {
        "account_code": code,
        "account_name": name,
        "kind": kind,
        "section": kind if kind in SECTIONS else "expense",
        "has_budget": has_budget,
        "budgeted": str(budget),
        "actual": str(actual),
        "variance": str(variance),
        "variance_pct": (str(_to_cents(variance / budget * Decimal("100"))) if budget != 0 else None),
        "overrun": has_budget and actual > budget,
        "unfavorable": unfavorable,
    }


def _totals():
    return {section: {"budgeted": Decimal("0.00"), "actual": Decimal("0.00")} for section in SECTIONS}


def budget_vs_actual(company, fiscal_year, up_to_month=None, branch=None) -> dict:
    """تقرير موازنة مقابل فعلي لسنة مالية.

    السطور: كل حساب له سطر موازنة (أي طبيعة)، زائد كل حساب مصروف أو إيراد
    له حركة فعلية بلا سطر موازنة — وإلا خفّض إجمالي الفعلي نفقات حقيقية
    بصمت. المخطط = مجموع أشهر السنة (أو حتى الشهر المحدد)؛ الفعلي = صافي
    القيود الفعّالة (مرحّلة + معكوسة يلغيها قيد العكس) في الفترة نفسها
    بالاتجاه الطبيعي للحساب؛ الانحراف = فعلي − مخطط.

    الإجماليات منفصلة: مصروفات، إيرادات، وصافي = إيرادات − مصروفات، مع
    إجمالي لكل طبيعة حساب أخرى لها سطور موازنة. لا يوجد «إجمالي مخطط»
    واحد يجمع المصروفات والإيرادات معًا.

    `up_to_month` ترتيب الشهر داخل السنة المالية (1 = أول شهر فيها)، وهو
    نفس معنى `BudgetLine.month` — لا رقم الشهر الميلادي. سنة مالية تبدأ
    يوليو: الشهر 1 = يوليو والشهر 4 = أكتوبر، ونهاية الفترة تُحسب من
    `start_date` بنفس الترتيب، فيتطابق فلتر السطور مع مدى القيود الفعلية.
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

    budget_rows = list(
        BudgetLine.objects.filter(
            company=company,
            fiscal_year=fiscal_year,
            month__in=months,
        )
        .values("account__code", "account__name_ar", "account__kind")
        .annotate(amount=Sum("amount"))
        .order_by("account__code")
    )
    actual_qs = effective_journal_lines(company)
    if branch is not None:
        # الفعلي بنطاق فرع المستخدم: الموازنة نفسها على مستوى الشركة (بلا
        # فرع)، لكن نفقات/إيرادات الفروع الأخرى ليست من حقه في التقرير.
        from django.db.models import Q

        actual_qs = actual_qs.filter(Q(entry__branch=branch) | Q(entry__branch__isnull=True))
    period_qs = actual_qs.filter(entry__entry_date__gte=fiscal_year.start_date, entry__entry_date__lte=end)
    actual_rows = {
        row["account__code"]: row
        for row in (
            period_qs
            # قيود الإقفال تصفّر الإيراد/المصروف إلى حقوق الملكية؛
            # إدخالها في الفعلي يلغي أداء السنة، فتُستبعد (وعكسها يرث نوعها).
            .exclude(entry__source_type="closing")
            .values("account__code", "account__name_ar", "account__kind")
            .annotate(debit=Sum("debit"), credit=Sum("credit"))
        )
    }
    # حساب الأداء (مصروف/إيراد) يقاس بحركة السنة لا برصيده الافتتاحي: قيد
    # افتتاحي على حساب مصروف/إيراد ليس أداءً، وإدخاله يفسد المقارنة (موازنة
    # ٥٠٠٬٠٠٠ وافتتاحي ٢٬٠٠٠٬٠٠٠ يظهر تجاوزًا وهميًا). أما حساب الميزانية
    # (أصل/خصم/حقوق) فسقفه رصيد مستهدف، والافتتاحي جزء من ذلك الرصيد فيبقى.
    movement_rows = {
        row["account__code"]: row
        for row in (
            period_qs.exclude(entry__source_type__in=("closing", "opening"))
            .values("account__code", "account__name_ar", "account__kind")
            .annotate(debit=Sum("debit"), credit=Sum("credit"))
        )
    }

    rows = []
    totals = _totals()
    budgeted_codes = set()
    for row in budget_rows:
        code = row["account__code"]
        budgeted_codes.add(code)
        budget = _to_cents(row["amount"] or Decimal("0"))
        actual_row = (movement_rows if row["account__kind"] in ("expense", "revenue") else actual_rows).get(code)
        actual = (
            _natural_net(actual_row["account__kind"], actual_row["debit"], actual_row["credit"])
            if actual_row
            else Decimal("0.00")
        )
        rows.append(_build_row(code, row["account__name_ar"], row["account__kind"], budget, actual, True))

    # حسابات مصروف/إيراد لها حركة فعلية بلا سطر موازنة: تظهر بمخطط صفر
    # (has_budget = False) حتى لا يخفّض إجمالي الفعلي نفقات أو إيرادات
    # حقيقية. حسابات الميزانية (أصل/خصم/حقوق ملكية) لا تُدخَل بلا موازنة:
    # حركتها مركز مالي لا أداء، وحضورها بلا سطر موازنة ضجيج لا تقرير.
    for code in sorted(movement_rows):
        if code in budgeted_codes:
            continue
        row = movement_rows[code]
        if row["account__kind"] not in ("expense", "revenue"):
            continue
        actual = _natural_net(row["account__kind"], row["debit"], row["credit"])
        if actual == 0:
            continue
        rows.append(_build_row(code, row["account__name_ar"], row["account__kind"], Decimal("0.00"), actual, False))

    rows.sort(key=lambda r: r["account_code"])
    for row in rows:
        bucket = totals[row["section"]]
        bucket["budgeted"] += Decimal(row["budgeted"])
        bucket["actual"] += Decimal(row["actual"])

    totals["net"] = {
        "budgeted": _to_cents(totals["revenue"]["budgeted"] - totals["expense"]["budgeted"]),
        "actual": _to_cents(totals["revenue"]["actual"] - totals["expense"]["actual"]),
    }
    for section in list(totals):
        totals[section]["budgeted"] = str(_to_cents(totals[section]["budgeted"]))
        totals[section]["actual"] = str(_to_cents(totals[section]["actual"]))
        totals[section]["variance"] = str(
            _to_cents(Decimal(totals[section]["actual"]) - Decimal(totals[section]["budgeted"]))
        )

    # نطاق المقارنة: الموازنة على مستوى الشركة (لا فرع لسطورها)، فلا يجوز
    # مقارنتها بفعلي فرع واحد — انحراف مضلل يوهم بفرق لا وجود له. عند طلب
    # فرع: الفعلي يبقى مفلترًا للفرع، والمقارنة (انحراف/تجاوز) تُلغى وتُعلَن
    # `comparable=false` مع تعليق صريح، بدل رقم لا معنى له.
    comparable = branch is None
    if not comparable:
        for row in rows:
            row["variance"] = None
            row["variance_pct"] = None
            row["overrun"] = False
            row["unfavorable"] = False
        for section, bucket in totals.items():
            bucket["variance"] = None
    return {
        "fiscal_year": fiscal_year.name,
        "up_to_month": up_to_month,
        "date_from": str(fiscal_year.start_date),
        "date_to": str(end),
        "scope": "branch" if branch is not None else "company",
        "budget_scope": "company",
        "comparable": comparable,
        "scope_note": (
            "الموازنة مسجّلة على مستوى الشركة (بلا فرع) — الأرقام هنا فعلية الفرع المطلوب "
            "دون مقارنة موازنة، لأن مقارنتها بموازنة الشركة كلها مضللة."
            if not comparable
            else ""
        ),
        "rows": rows,
        "totals": totals,
    }
