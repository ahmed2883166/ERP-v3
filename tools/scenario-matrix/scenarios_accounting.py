"""سيناريوهات المحاسبة — دورة خمس سنوات متصلة.

الفحص الحاسم في كل مرحلة: ميزان المراجعة متوازن (إجمالي مدين = إجمالي دائن)،
وبعد إقفال السنة: حسابات قائمة الدخل صفرية، والربح انتقل إلى «أرباح مرحلة»
(3200) بنفس المبلغ، وأرصدة الميزانية لا تتغيّر بالإقفال.
"""

from __future__ import annotations

import datetime

from harness import D

# حسابات الدليل الافتراضي المستخدمة هنا.
AR = "1100"  # العملاء
REVENUE = "4000"  # إيرادات المبيعات
EXPENSE = "6100"  # مصروفات النقل والشحن
RETAINED = "3200"  # أرباح مرحلة


def _make_years(ctx, count=3, first_year=None):
    """سنوات مالية متتالية باثني عشر شهرًا لكل سنة، بلا تداخل."""
    from core.models import FiscalYear, Period

    first_year = first_year or (datetime.date.today().year - count + 1)
    years = []
    for offset in range(count):
        year = first_year + offset
        # الشركة الجديدة بتيجي بسنة مالية حالية وفتراتها — نعيد استخدامها
        # بدل ما نصطدم بقيد التفرّد.
        fy = FiscalYear.objects.filter(company=ctx.company, name=str(year)).first()
        if fy is None:
            fy = FiscalYear.objects.create(
                company=ctx.company,
                name=str(year),
                start_date=datetime.date(year, 1, 1),
                end_date=datetime.date(year, 12, 31),
            )
        for month in range(1, 13):
            start = datetime.date(year, month, 1)
            end = datetime.date(year + (month == 12), month % 12 + 1, 1) - datetime.timedelta(days=1)
            Period.objects.get_or_create(
                fiscal_year=fy, name=f"{year}-{month:02d}", defaults={"start_date": start, "end_date": end}
            )
        years.append(fy)
    return years


def _post(ctx, day, amount, debit, credit, description):
    """قيد سطرين: مدين/دائن بنفس المبلغ."""
    from accounting.services import post_journal

    return post_journal(
        company=ctx.company,
        entry_date=day,
        description=description,
        lines=[
            {"account": debit, "debit": D(amount), "credit": D("0")},
            {"account": credit, "debit": D("0"), "credit": D(amount)},
        ],
        created_by=ctx.user,
        branch=ctx.branch,
    )


def _balanced(ck, ctx, label, date_to=None):
    """ميزان المراجعة متوازن: إجمالي المدين = إجمالي الدائن في الختام."""
    from accounting.services import trial_balance

    report = trial_balance(ctx.company, date_to=date_to)
    closing = report["totals"]["closing"]
    ck.eq(f"{label} — مدين الميزان", closing["debit"], closing["credit"])
    return report


def _balance_of(report, code):
    """رصيد الحساب بالعُرف الدفتري: موجب = مدين، سالب = دائن.

    الإيراد والأرباح المرحلة حسابات دائنة، فأرصدتها سالبة هنا.
    """
    for row in report["rows"]:
        if row["code"] == code:
            return row["closing_balance"]
    return D("0")


def acc01_five_year_cycle(ctx, ck):
    """ثلاث سنوات متصلة: افتتاحي ← سنة كاملة ← إقفال ← سنة تانية ← إقفال ← سنة تالتة."""
    from accounting.closing import close_fiscal_year

    years = _make_years(ctx, count=3)
    fy1, fy2, fy3 = years
    ck.eq("عدد السنوات المالية", len(years), 3)

    # ————— السنة الأولى: حركة كاملة ثم إقفال —————
    year1 = fy1.start_date.year
    _post(ctx, datetime.date(year1, 2, 10), "10000", AR, REVENUE, "مبيعات السنة الأولى")
    _post(ctx, datetime.date(year1, 3, 15), "4000", EXPENSE, AR, "مصروف السنة الأولى")
    report = _balanced(ck, ctx, "السنة الأولى قبل الإقفال", date_to=fy1.end_date)
    ck.eq("ربح السنة الأولى قبل الإقفال", _balance_of(report, RETAINED), D("0"))

    close_fiscal_year(ctx.company, fy1, user=ctx.user, allow_early_close=True)
    fy1.refresh_from_db()
    ck.true("السنة الأولى مقفلة", fy1.is_closed)

    report = _balanced(ck, ctx, "السنة الأولى بعد الإقفال", date_to=fy1.end_date)
    ck.eq("الإيراد صفر بعد الإقفال", _balance_of(report, REVENUE), D("0"))
    ck.eq("المصروف صفر بعد الإقفال", _balance_of(report, EXPENSE), D("0"))
    ck.eq("ربح السنة الأولى في الأرباح المرحلة", _balance_of(report, RETAINED), D("-6000"))
    ck.eq("ذمم السنة الأولى", _balance_of(report, AR), D("6000"))

    # ————— السنة الثانية: حركة جديدة ثم إقفال —————
    year2 = fy2.start_date.year
    _post(ctx, datetime.date(year2, 5, 20), "8000", AR, REVENUE, "مبيعات السنة الثانية")
    _post(ctx, datetime.date(year2, 6, 25), "3000", EXPENSE, AR, "مصروف السنة الثانية")
    report = _balanced(ck, ctx, "السنة الثانية قبل الإقفال", date_to=fy2.end_date)
    ck.eq("الأرباح المرحلة ثابتة قبل إقفال السنة الثانية", _balance_of(report, RETAINED), D("-6000"))
    ck.eq("الإيراد التراكمي قبل الإقفال", _balance_of(report, REVENUE), D("-8000"))

    close_fiscal_year(ctx.company, fy2, user=ctx.user, allow_early_close=True)
    report = _balanced(ck, ctx, "السنة الثانية بعد الإقفال", date_to=fy2.end_date)
    ck.eq("الإيراد صفر بعد إقفال السنة الثانية", _balance_of(report, REVENUE), D("0"))
    ck.eq("الأرباح المرحلة تراكمت", _balance_of(report, RETAINED), D("-11000"))
    ck.eq("ذمم السنة الثانية تراكمت", _balance_of(report, AR), D("11000"))

    # ————— السنة الثالثة: مفتوحة، والتراكم سليم —————
    year3 = fy3.start_date.year
    _post(ctx, datetime.date(year3, 1, 15), "5000", AR, REVENUE, "مبيعات السنة الثالثة")
    report = _balanced(ck, ctx, "السنة الثالثة", date_to=fy3.end_date)
    ck.eq("الأرباح المرحلة لم تتغيّر في سنة مفتوحة", _balance_of(report, RETAINED), D("-11000"))
    ck.eq("إيراد السنة الثالثة وحده", _balance_of(report, REVENUE), D("-5000"))
    ck.eq("ذمم السنة الثالثة", _balance_of(report, AR), D("16000"))
    fy3.refresh_from_db()
    ck.true("السنة الثالثة مفتوحة", not fy3.is_closed)


def acc02_closed_year_refuses_backdated_entry(ctx, ck):
    """قيد بتاريخ داخل سنة مقفلة يُرفض — الإقفال حقيقي لا علامة."""
    from accounting.closing import close_fiscal_year
    from accounting.services import post_journal

    fy = _make_years(ctx, count=1, first_year=datetime.date.today().year - 1)[0]
    year = fy.start_date.year
    _post(ctx, datetime.date(year, 4, 1), "1000", AR, REVENUE, "مبيعات قبل الإقفال")
    close_fiscal_year(ctx.company, fy, user=ctx.user, allow_early_close=True)

    def _late():
        post_journal(
            company=ctx.company,
            entry_date=datetime.date(year, 4, 2),
            description="قيد متأخر بعد الإقفال",
            lines=[
                {"account": AR, "debit": D("10"), "credit": D("0")},
                {"account": REVENUE, "debit": D("0"), "credit": D("10")},
            ],
            created_by=ctx.user,
            branch=ctx.branch,
        )

    ck.raises("قيد في سنة مقفلة يُرفض", _late, "مقفلة — لا يمكن الترحيل بتاريخ")
    report = _balanced(ck, ctx, "بعد محاولة القيد المتأخر", date_to=fy.end_date)
    ck.eq("الرصيد لم يتغيّر بالقيد المرفوض", _balance_of(report, AR), D("1000"))


SCENARIOS_ACCOUNTING = [
    ("ACC-01", "خمس سنوات: افتتاحي ← سنة ← إقفال ← سنة ← إقفال ← سنة", acc01_five_year_cycle),
    ("ACC-02", "قيد بتاريخ سنة مقفلة يُرفض", acc02_closed_year_refuses_backdated_entry),
]
