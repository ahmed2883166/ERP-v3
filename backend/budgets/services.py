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

from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone

from accounting.services import effective_journal_lines, trial_balance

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


def _build_row(code, name, kind, budget, actual, has_budget, closing_balance=None):
    """سطر تقرير واحد: مخطط، فعلي، انحراف، وعلامتا التجاوز والانحراف غير الملائم.

    `overrun` حرفيًا: الفعلي أكبر من المخطط (يتجاوز السقف) — صحيح للمصروف،
    وهو «فوق المستهدف» للإيراد وليس تجاوزًا سيئًا. حساب بلا سطر موازنة ليس
    له سقف أصلًا فلا تجاوز عليه: `has_budget` شرط فيه كما في `unfavorable`،
    وإلا ظهر كل حساب بصرف بلا موازنة «متجاوزًا» موازنة صفرية لم يعتمدها أحد.
    `unfavorable` هو الانحراف في الاتجاه السيئ حسب طبيعة الحساب، وهو ما
    يُبرَز في الواجهة.

    **حسابات الميزانية (أصل/خصم/حقوق ملكية):** المقياس هو **الرصيد الختامي**
    مقابل المخطط — الموازنة عليها سقف رصيد مستهدف، لا حركة. لو قيس التجاوز
    بالحركة لظهر شراء أصل 80,000 مقابل موازنة 50,000 «تجاوزًا» والرصيد 100,000
    تحت السقف. الحركة تبقى في `actual` كعمود مساعد، والانحراف/التجاوز/الانحراف
    السيئ تُحسب من `closing_balance`. أما الإيراد/المصروف فالحركة هي المقياس
    بطبيعتها (`closing_balance = null`).
    """
    is_balance_sheet = kind in ("asset", "liability", "equity")
    # أساس المقارنة: الرصيد الختامي لحسابات الميزانية، والحركة لحسابات الأداء.
    basis = closing_balance if is_balance_sheet and closing_balance is not None else actual
    variance = _to_cents(basis - budget)
    if kind in BAD_WHEN_ABOVE:
        unfavorable = has_budget and basis > budget
    else:
        unfavorable = has_budget and budget > 0 and basis < budget
    return {
        "account_code": code,
        "account_name": name,
        "kind": kind,
        "section": kind if kind in SECTIONS else "expense",
        "has_budget": has_budget,
        "budgeted": str(budget),
        "actual": str(actual),
        # حسابات الميزانية: الفعلي **حركة الفترة** لا رصيدًا، فتُعلَن طبيعته
        # ويُعرض الرصيد الختامي بجانبه. بلا هذا البيان يُقرأ شراء أصل 80,000
        # «فعليًا» مقابل موازنة رصيد 50,000 كتجاوز +30,000.
        "basis_ar": "حركة الفترة (بلا الافتتاحي)" if is_balance_sheet else "حركة الفترة (إيراد/مصروف)",
        "closing_balance": None if closing_balance is None else str(closing_balance),
        # أساس الانحراف معلن: الرصيد الختامي لحسابات الميزانية، والحركة للأداء.
        "variance_basis_ar": "الرصيد الختامي" if is_balance_sheet else "حركة الفترة",
        "variance": str(variance),
        # موازنة سالبة (حساب عكسي، م-13): المقام بالقيمة المطلقة وإلا انقلبت
        # إشارة النسبة فبدا التحسن تدهورًا.
        "variance_pct": (str(_to_cents(variance / abs(budget) * Decimal("100"))) if budget != 0 else None),
        "overrun": has_budget and basis > budget,
        "unfavorable": unfavorable,
    }


def _unbranched_totals(rows):
    """إجمالي «بلا فرع» لكل قسم: مجموع الفروع + هذا = إجمالي الشركة."""
    buckets = {section: Decimal("0.00") for section in SECTIONS}
    for row in rows:
        section = row["section"]
        buckets[section] = buckets.get(section, Decimal("0.00")) + Decimal(row.get("unbranched") or "0.00")
    return {section: {"actual": str(_to_cents(value))} for section, value in buckets.items()}


def _totals():
    return {section: {"budgeted": Decimal("0.00"), "actual": Decimal("0.00")} for section in SECTIONS}


def _month_bounds(fiscal_year, month):
    """(أول يوم، آخر يوم) للشهر رقم `month` داخل السنة المالية (1 = أول شهر).

    الشهر بالترتيب داخل السنة المالية لا برقمه الميلادي — نفس معنى
    `BudgetLine.month` — والنهاية تُقصّ عند نهاية السنة.
    """
    start = fiscal_year.start_date
    month_index = (start.month - 1) + (month - 1)
    first = datetime.date(start.year + month_index // 12, month_index % 12 + 1, 1)
    # م-12: سنة تبدأ 15 يوليو شهرها الأول 15–31 يوليو لا 1–31 — فعلي
    # 1–14 يوليو قبل بداية السنة لا يدخل تقريرها ولا حارسها.
    if first < fiscal_year.start_date:
        first = fiscal_year.start_date
    last_day = calendar.monthrange(first.year, first.month)[1]
    last = datetime.date(first.year, first.month, last_day)
    if last > fiscal_year.end_date:
        last = fiscal_year.end_date
    return first, last


CONTRA_BUDGET_WORDS = ("خصم", "خصومات", "حسم", "مسموحات", "مخصص", "مجمع", "عكسي", "مردودات")


def is_contra_budget_account(account) -> bool:
    """حساب عكسي يجوز سطر موازنته سالبًا (م-13): خصومات/مخصصات/مجمعات.

    السالب على حساب عادي خطأ إدخال يقلب معنى التجاوز، أما الخصم المخطط
    ‎-20,000 فهو الرقم الصحيح في اتجاهه الطبيعي. القاعدة بالاسم أو شجرة
    مجمع الإهلاك 1410.
    """
    if account is None:
        return False
    if (getattr(account, "code", "") or "").startswith("141"):
        return True
    name = getattr(account, "name_ar", "") or ""
    return any(word in name for word in CONTRA_BUDGET_WORDS)


def _month_window(fiscal_year, up_to_month=None, month_from=None, month_to=None, quarter=None):
    """نافذة التقرير: (قائمة الأشهر، أول يوم، آخر يوم).

    ثلاث طرق لاختيار الفترة، وكلها بترتيب الشهر داخل السنة المالية:
    - `quarter` (1..4): ربع مستقل = ثلاثة أشهر.
    - `month_from`/`month_to`: أي مدى، ومنه الشهر الواحد (`من = إلى`).
    - `up_to_month`: التراكمي من أول السنة حتى الشهر (السلوك القديم).
    بلا أي منها: السنة كاملة.
    """
    if quarter is not None:
        if not isinstance(quarter, int) or not 1 <= quarter <= 4:
            raise ValueError("الربع يجب أن يكون من 1 إلى 4.")
        month_from, month_to = (quarter - 1) * 3 + 1, quarter * 3
    if month_from is None and month_to is None:
        month_from, month_to = 1, (up_to_month if up_to_month is not None else 12)
    month_from = month_from if month_from is not None else 1
    month_to = month_to if month_to is not None else month_from
    if not 1 <= month_from <= 12 or not 1 <= month_to <= 12:
        raise ValueError("الشهر يجب أن يكون من 1 إلى 12.")
    if month_from > month_to:
        raise ValueError("فترة معكوسة: شهر البداية بعد شهر النهاية.")
    return (
        list(range(month_from, month_to + 1)),
        _month_bounds(fiscal_year, month_from)[0],
        _month_bounds(fiscal_year, month_to)[1],
    )


def _period_label(month_from, month_to):
    """وسم الفترة بالعربية — شهر واحد أو مدى."""
    if month_from == month_to:
        return f"الشهر {month_from} من السنة المالية"
    return f"الشهور {month_from}–{month_to} من السنة المالية"


def _merge_comparison(current, prior):
    """دمج فترة المقارنة في التقرير الحالي (بند ١٧٢).

    لكل سطر: مخطط وفعلي الفترة السابقة، والفرق، ونسبة التغير (فارغة حين
    تكون فترة المقارنة صفرًا — النسبة عليها بلا معنى). وحساب ظهر في فترة
    المقارنة وحدها يبقى في التقرير بأرقامه السابقة وأصفارًا في الحالية،
    فلا يختفي حساب كان له حركة.
    """

    # المفتاح مركّب: كود الحساب + نطاقه (فرع/مركز). بعد ١٥٣ صار للحساب
    # الواحد أكثر من سطر (شركة · فرع أ · فرع ب · مركز)، والمفتاح بالكود
    # وحده كان يجعل الأسطر تتصادم في قاموس الفترة السابقة: واحد يبقى
    # والباقي ياخد مقارنة صفرية أو مقارنة نطاق آخر — ومنها سطر الشركة
    # المعلَّم `cap_only` الذي يقارن بسطر فرع. الترتيب لا يحسم شيئًا هنا:
    # المفتاح وحده هو الذي يقرر أي سطر سابق يقابل أي سطر حالي.
    def _row_key(row):
        return (row["account_code"], row.get("branch"), row.get("cost_center"))

    prior_rows = {_row_key(row): row for row in prior["rows"]}
    for row in current["rows"]:
        match = prior_rows.pop(_row_key(row), None)
        prior_budgeted = Decimal(match["budgeted"]) if match else Decimal("0.00")
        prior_actual = Decimal(match["actual"]) if match else Decimal("0.00")
        row["prior_budgeted"] = str(_to_cents(prior_budgeted))
        row["prior_actual"] = str(_to_cents(prior_actual))
        row["prior_variance"] = str(_to_cents(prior_actual - prior_budgeted))
        delta = Decimal(row["actual"]) - prior_actual
        row["delta_actual"] = str(_to_cents(delta))
        row["delta_pct"] = str(_to_cents(delta / prior_actual * Decimal("100"))) if prior_actual != 0 else None
    for row in prior_rows.values():
        row["prior_budgeted"] = row["budgeted"]
        row["prior_actual"] = row["actual"]
        row["prior_variance"] = row.get("variance")
        row["budgeted"] = "0.00"
        row["actual"] = "0.00"
        row["variance"] = "0.00"
        row["variance_pct"] = None
        row["delta_actual"] = str(_to_cents(-Decimal(row["prior_actual"])))
        row["delta_pct"] = None
        row["overrun"] = False
        row["unfavorable"] = False
        row["unbranched"] = "0.00"
        row["only_in_prior"] = True
        current["rows"].append(row)
    current["rows"].sort(key=lambda r: r["account_code"])
    for section, bucket in current["totals"].items():
        prior_bucket = prior["totals"].get(section) or {"budgeted": "0.00", "actual": "0.00"}
        bucket["prior_budgeted"] = prior_bucket["budgeted"]
        bucket["prior_actual"] = prior_bucket["actual"]
        bucket["delta_actual"] = str(_to_cents(Decimal(bucket["actual"]) - Decimal(prior_bucket["actual"])))
    current["compare_period"] = prior["period"]


APPROVED_LOCK_DETAIL = (
    "الموازنة معتمدة ومقفلة — لا تُعدَّل سطورها مباشرة. افتح مراجعة بسبب مكتوب "
    "(صلاحية اعتماد الموازنة)، وتبقى النسخة المعتمدة حاكمة حتى اعتماد المراجعة."
)


def get_budget_plan(company, fiscal_year):
    """حالة اعتماد موازنة السنة إن وُجدت — غيابها مسودة لم تُعتمد قط."""
    from .models import BudgetPlan

    return BudgetPlan.objects.filter(company=company, fiscal_year=fiscal_year).first()


def budget_plan_payload(company, fiscal_year) -> dict:
    """حالة الاعتماد كما تخرج في التقرير وواجهة الخطة."""
    plan = get_budget_plan(company, fiscal_year)
    if plan is None:
        return {
            "status": "draft",
            "status_ar": "مسودة (لم تُعتمد بعد)",
            "approved_version": 0,
            "approved_by": None,
            "approved_at": None,
            "revision_reason": "",
            "governing": "draft",
            "locked": False,
        }
    return {
        "status": plan.status,
        "status_ar": plan.get_status_display(),
        "approved_version": plan.approved_version,
        "approved_by": getattr(plan.approved_by, "username", None),
        "approved_at": plan.approved_at.isoformat() if plan.approved_at else None,
        "revision_reason": plan.revision_reason,
        "governing": "approved_snapshot" if plan.approved_version else "draft",
        "locked": plan.status == plan.Status.APPROVED,
    }


def assert_budget_editable(company, fiscal_year):
    """قفل المعتمدة (م-1): أي كتابة سطور أثناء الاعتماد تُرفض صراحة."""
    plan = get_budget_plan(company, fiscal_year)
    if plan is not None and plan.status == plan.Status.APPROVED:
        raise ValueError(APPROVED_LOCK_DETAIL)


def governing_budget_lines(company, fiscal_year, months=None):
    """استعلام السطور الحاكمة: آخر نسخة معتمدة إن وُجدت، وإلا المسودة.

    هذا هو قلب م-1: بعد الاعتماد لا يقرأ الحارس ولا التقرير سطور المسودة،
    فرفع سطر أثناء مراجعة مفتوحة (أو بأي مسار آخر) لا يمحو تجاوزًا قائمًا
    حتى تُعتمد المراجعة نسخةً مرقمة جديدة.
    """
    from .models import BudgetApprovedLine, BudgetLine

    plan = get_budget_plan(company, fiscal_year)
    if plan is not None and plan.approved_version:
        qs = BudgetApprovedLine.objects.filter(
            company=company,
            fiscal_year=fiscal_year,
            version=plan.approved_version,
        )
    else:
        qs = BudgetLine.objects.filter(company=company, fiscal_year=fiscal_year)
    if months is not None:
        qs = qs.filter(month__in=months)
    return qs


@transaction.atomic
def approve_budget(company, fiscal_year, user=None):
    """اعتماد الموازنة: لقطة مرقمة من المسودة وقفل التعديل (م-1).

    الاعتماد على مسودة أولى ينتج النسخة ١، واعتماد مراجعة مفتوحة ينتج
    النسخة التالية؛ النسخ السابقة تبقى محفوظة. سنة مقفلة أو موازنة
    معتمدة أصلًا بلا مراجعة مفتوحة تُرفض.
    """
    from core.models import FiscalYear

    from .models import BudgetApprovedLine, BudgetLine, BudgetPlan

    # قفل صف السنة ثم الخطة: اعتمادان متزامنان لا ينتجان نسختين برقم واحد،
    # وحفظ شبكة متزامن يتسلسل مع الاعتماد على قفل السنة نفسه.
    fiscal_year = FiscalYear.objects.select_for_update().get(pk=fiscal_year.pk, company=company)
    if fiscal_year.is_closed:
        raise ValueError("السنة المالية مقفلة — لا تُعتمد موازنتها بعد إقفالها.")
    plan, _ = BudgetPlan.objects.select_for_update().get_or_create(company=company, fiscal_year=fiscal_year)
    if plan.status == plan.Status.APPROVED:
        raise ValueError("الموازنة معتمدة أصلًا ومقفلة — افتح مراجعة بسبب أولًا إن لزم تعديل.")
    lines = list(
        BudgetLine.objects.filter(company=company, fiscal_year=fiscal_year).order_by(
            "account__code", "month", "branch_id", "cost_center_id"
        )
    )
    if not lines:
        raise ValueError("لا سطور موازنة لاعتمادها — أدخل الموازنة أولًا.")
    version = plan.approved_version + 1
    BudgetApprovedLine.objects.bulk_create(
        [
            BudgetApprovedLine(
                plan=plan,
                company=company,
                fiscal_year=fiscal_year,
                version=version,
                account_id=line.account_id,
                month=line.month,
                amount=line.amount,
                branch_id=line.branch_id,
                cost_center_id=line.cost_center_id,
            )
            for line in lines
        ]
    )
    plan.status = plan.Status.APPROVED
    plan.approved_version = version
    plan.approved_by = user if getattr(user, "pk", None) else None
    plan.approved_at = timezone.now()
    plan.revision_reason = ""
    plan.revision_opened_by = None
    plan.revision_opened_at = None
    plan.save()
    from audit.services import log_action

    log_action(
        user=user,
        company=company,
        action="approve",
        resource_type="budget_plan",
        object_id=plan.pk,
        label=f"اعتماد موازنة {fiscal_year.name} — نسخة {plan.approved_version}",
        details={"approved_version": plan.approved_version, "fiscal_year": fiscal_year.pk},
    )
    return plan


@transaction.atomic
def start_budget_revision(company, fiscal_year, user=None, reason=""):
    """فتح مراجعة على موازنة معتمدة: تعديل المسودة بسبب، والمعتمدة حاكمة."""
    from core.models import FiscalYear

    from .models import BudgetPlan

    reason = (reason or "").strip()
    if not reason:
        raise ValueError("فتح مراجعة على موازنة معتمدة يحتاج سببًا مكتوبًا.")
    fiscal_year = FiscalYear.objects.select_for_update().get(pk=fiscal_year.pk, company=company)
    if fiscal_year.is_closed:
        raise ValueError("السنة المالية مقفلة — لا تُراجَع موازنتها بعد إقفالها.")
    plan = BudgetPlan.objects.select_for_update().filter(company=company, fiscal_year=fiscal_year).first()
    if plan is None or plan.status != plan.Status.APPROVED:
        raise ValueError("لا موازنة معتمدة مقفلة لفتح مراجعة عليها — المسودة تُعدَّل مباشرة ثم تُعتمد.")
    plan.status = plan.Status.REVISING
    plan.revision_reason = reason[:255]
    plan.revision_opened_by = user if getattr(user, "pk", None) else None
    plan.revision_opened_at = timezone.now()
    plan.save()
    from audit.services import log_action

    log_action(
        user=user,
        company=company,
        action="update",
        resource_type="budget_plan",
        object_id=plan.pk,
        label=f"فتح مراجعة موازنة {fiscal_year.name} — بعد النسخة {plan.approved_version}",
        details={
            "approved_version": plan.approved_version,
            "fiscal_year": fiscal_year.pk,
            "reason": plan.revision_reason,
        },
    )
    return plan


def budget_vs_actual(
    company,
    fiscal_year,
    up_to_month=None,
    branch=None,
    *,
    month_from=None,
    month_to=None,
    quarter=None,
    compare=None,
    compare_fiscal_year=None,
) -> dict:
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

    **فترات مستقلة (بند ١٧٢):** `quarter=1..4` ربع مستقل، و
    `month_from`/`month_to` أي مدى (ومنه الشهر الواحد)، و`compare` فترة
    مقارنة بنفس الصيغة تُضيف لكل سطر مخطط/فعلي/فرق/نسبة تغير الفترة
    السابقة. التقرير التراكمي القديم (`up_to_month`) باقٍ كما هو.
    """
    from accounting.models import ChartOfAccount
    from accounting.services import branch_line_q

    months, start, end = _month_window(
        fiscal_year,
        up_to_month=up_to_month,
        month_from=month_from,
        month_to=month_to,
        quarter=quarter,
    )
    month_from, month_to = months[0], months[-1]

    # السطور الحاكمة (م-1): آخر نسخة معتمدة إن اعتُمدت الموازنة، وإلا
    # المسودة — تعديل مسودة أثناء مراجعة لا يغيّر أرقام هذا التقرير.
    governing_qs = governing_budget_lines(company, fiscal_year, months=months)
    if branch is not None:
        # تقرير فرع (م-6/ن-1): سطور الفرع المطلوب + سطر الشركة (سقف أعلى
        # يُعرض ولا يُقارَن بفعلي فرع واحد). سطور فروع أخرى لا تظهر أصلًا —
        # كانت تظهر بفعلي صفر وانحراف ملغى وملاحظة تنفي وجود موازنة فرع.
        governing_qs = governing_qs.filter(Q(branch_id=branch.pk) | Q(branch__isnull=True))
    budget_rows = list(
        governing_qs.values(
            "account_id",
            "account__code",
            "account__name_ar",
            "account__kind",
            "branch_id",
            "branch__name",
            "cost_center_id",
            "cost_center__name",
        )
        .annotate(amount=Sum("amount"))
        .order_by("account__code", "branch_id", "cost_center_id")
    )
    # شجرة الحسابات من قراءة واحدة: سطر موازنة على حساب أب يقابل سقفه مجموع
    # شجرته (بند ١٦٣)، لأن القيود تُرحَّل على الحسابات الفرعية لا على الأب.
    # بلا هذا التجميع كان سطر الأب يظهر بمخطط كامل وفعلي صفر، وأبناؤه
    # يظهرون كل واحد على حدة بلا سقف — والرقابة على الأب غير قائمة.
    children = {}
    code_of = {}
    for account_id, code, parent_id in ChartOfAccount.objects.filter(company=company).values_list(
        "id", "code", "parent"
    ):
        code_of[account_id] = code
        if parent_id is not None:
            children.setdefault(parent_id, []).append(account_id)

    def _subtree(account_id):
        """الحساب وأبناؤه وأحفاده — سقف واحد يقابل مجموعهم."""
        found = {account_id}
        stack = list(children.get(account_id, ()))
        while stack:
            node = stack.pop()
            if node in found:
                continue
            found.add(node)
            stack.extend(children.get(node, ()))
        return found

    actual_qs = effective_journal_lines(company)
    if branch is not None:
        # الفعلي بنطاق فرع المستخدم: **فرع السطر** إن وُجد وإلا فرع القيد
        # (نفس `branch_line_q` التي تستخدمها التقارير كلها). الفلتر القديم
        # كان على `entry__branch` وحده، فسطر مصروف فرعه ب داخل قيد فرعه أ
        # كان يسقط من فعلي ب.
        from accounting.services import branch_line_q

        actual_qs = actual_qs.filter(branch_line_q(branch))
    period_qs = actual_qs.filter(entry__entry_date__gte=start, entry__entry_date__lte=end)
    # ما ليس على أي فرع (لا فرع سطر ولا فرع قيد): لا يدخل فعلي فرع معيّن —
    # وإلا تكرر في كل فرع عند الجمع — لكنه يظهر في سطر «بلا فرع» على نطاق
    # الشركة، فتبقى الهوية: مجموع الفروع + بلا فرع = إجمالي الشركة.
    unbranched_qs = None
    if branch is None:
        # نفس أساس `movement_rows` في استبعاد الافتتاحي والإقفال: الافتتاحي
        # رصيد بداية لا حركة، وإدخاله هنا وحده كان يجعل «بلا فرع» يحمل رقمًا
        # ليس في فعلي الشركة أصلًا — فتنكسر هوية: مجموع الفروع + بلا فرع =
        # إجمالي الشركة (بند ١٧٦، سيناريو ١٢٬٠٠٠).
        unbranched_qs = period_qs.filter(branch__isnull=True, entry__branch__isnull=True).exclude(
            entry__source_type__in=("closing", "opening")
        )
    # حساب الأداء (مصروف/إيراد) يقاس بحركة السنة لا برصيده الافتتاحي: قيد
    # افتتاحي على حساب مصروف/إيراد ليس أداءً، وإدخاله يفسد المقارنة (موازنة
    # ٥٠٠٬٠٠٠ وافتتاحي ٢٬٠٠٠٬٠٠٠ يظهر تجاوزًا وهميًا). أما حساب الميزانية
    # (أصل/خصم/حقوق) فسقفه رصيد مستهدف، والافتتاحي جزء من ذلك الرصيد فيبقى.
    movement_rows = {
        row["account_id"]: row
        for row in (
            period_qs.exclude(entry__source_type__in=("closing", "opening"))
            .values("account_id", "account__code", "account__name_ar", "account__kind")
            .annotate(debit=Sum("debit"), credit=Sum("credit"))
        )
    }
    unbranched_rows = {}
    if unbranched_qs is not None:
        unbranched_rows = {
            row["account_id"]: row
            for row in (
                unbranched_qs.exclude(entry__source_type="closing")
                .values("account_id", "account__code", "account__name_ar", "account__kind")
                .annotate(debit=Sum("debit"), credit=Sum("credit"))
            )
        }

    # نطاق السطر (بند ١٥٣): سطر بفرع/مركز يقارن بحركة نطاقه هو، لا بحركة
    # الشركة كلها. كل نطاق يُقرأ مرة واحدة ويُخزَّن — تقرير بلا سطور نطاقية
    # لا يدفع أي استعلام إضافي.
    scope_movement_cache = {}
    scope_closing_cache = {}

    def _scope_movement(branch_id, center_id):
        key = (branch_id, center_id)
        if key in scope_movement_cache:
            return scope_movement_cache[key]
        from core.models import Branch

        qs = period_qs.exclude(entry__source_type__in=("closing", "opening"))
        if branch_id is not None:
            qs = qs.filter(branch_line_q(Branch.objects.get(pk=branch_id)))
        if center_id is not None:
            qs = qs.filter(cost_center_id=center_id)
        scope_movement_cache[key] = {
            row["account_id"]: row
            for row in qs.values("account_id", "account__code", "account__name_ar", "account__kind").annotate(
                debit=Sum("debit"), credit=Sum("credit")
            )
        }
        return scope_movement_cache[key]

    def _scope_closing(branch_id, center_id):
        key = (branch_id, center_id)
        if key in scope_closing_cache:
            return scope_closing_cache[key]
        from core.models import Branch

        qs = effective_journal_lines(company).filter(entry__entry_date__lte=end)
        if branch_id is not None:
            qs = qs.filter(branch_line_q(Branch.objects.get(pk=branch_id)))
        if center_id is not None:
            qs = qs.filter(cost_center_id=center_id)
        balances = {}
        for row in qs.values("account__code", "account__kind").annotate(debit=Sum("debit"), credit=Sum("credit")):
            net = Decimal(row["debit"] or "0") - Decimal(row["credit"] or "0")
            if row["account__kind"] in ("liability", "equity"):
                net = -net
            balances[row["account__code"]] = _to_cents(net)
        scope_closing_cache[key] = balances
        return balances

    def _unbranched_of(account_id):
        """صافي ما ليس على أي فرع للحساب — صفر حين لا يوجد."""
        row = unbranched_rows.get(account_id)
        if not row:
            return Decimal("0.00")
        return _natural_net(row["account__kind"], row["debit"], row["credit"])

    # أرصدة آخر الفترة لحسابات الميزانية: الحركة وحدها لا تقول رصيدًا،
    # وموازنة حساب أصول تُقرأ كهدف رصيد.
    closing_balances = {}
    for balance_row in trial_balance(company, date_to=end, branch=branch)["rows"]:
        net = Decimal(balance_row["debit"] or "0") - Decimal(balance_row["credit"] or "0")
        if balance_row["kind"] in ("liability", "equity"):
            net = -net
        closing_balances[balance_row["code"]] = _to_cents(net)

    rows = []
    totals = _totals()
    # شجرة كل سطر موازنة تُحسب أولًا: السطر الفرعي الذي يغطيه سطر أب له
    # موازنة يظهر في مكانه (بسطره) لكنه لا يدخل الإجماليات، وإلا حُسب
    # مرتين: مرة داخل الأب ومرة في سطره.
    subtrees = {row["account_id"]: _subtree(row["account_id"]) for row in budget_rows}
    covered_ids = set()
    for ids in subtrees.values():
        covered_ids |= ids
    scoped_accounts = {
        row["account_id"] for row in budget_rows if row["branch_id"] is not None or row["cost_center_id"] is not None
    }
    for row in budget_rows:
        code = row["account__code"]
        subtree = subtrees[row["account_id"]]
        budget = _to_cents(row["amount"] or Decimal("0"))
        line_branch_id = row["branch_id"]
        line_center_id = row["cost_center_id"]
        scoped = line_branch_id is not None or line_center_id is not None
        source_rows = _scope_movement(line_branch_id, line_center_id) if scoped else movement_rows
        # الحركة لكل الأنواع: الافتتاحي رصيد بداية لا حركة، ويدخل في
        # `closing_balance` لا في `actual`. حسابات الميزانية تُقاس في
        # الانحراف بالرصيد الختامي، والحركة عمود مساعد.
        actual = Decimal("0.00")
        for pk in subtree:
            actual_row = source_rows.get(pk)
            if actual_row is None:
                continue
            actual += _natural_net(actual_row["account__kind"], actual_row["debit"], actual_row["credit"])
        actual = _to_cents(actual)
        kind = row["account__kind"]
        closing = None
        if kind in ("asset", "liability", "equity"):
            balances = _scope_closing(line_branch_id, line_center_id) if scoped else closing_balances
            closing = _to_cents(
                sum(
                    (balances[code_of[pk]] for pk in subtree if code_of.get(pk) in balances),
                    Decimal("0.00"),
                )
            )
        built = _build_row(
            code,
            row["account__name_ar"],
            kind,
            budget,
            actual,
            True,
            closing_balance=closing,
        )
        built["unbranched"] = str(_to_cents(sum((_unbranched_of(pk) for pk in subtree), Decimal("0.00"))))
        built["_account_id"] = row["account_id"]
        built["_branch_id"] = line_branch_id
        built["_cost_center_id"] = line_center_id
        # قابلية مقارنة السطر (م-6/ن-1): في تقرير فرع لا يُقارَن إلا سطر
        # الفرع نفسه بفعليه؛ سطر الشركة سقف أعلى وسطر المركز وحده نطاقه
        # كل الفروع، فمقارنتهما بفعلي فرع واحد انحراف مضلل يُلغى للسطر
        # وحده لا للتقرير كله.
        built["comparable"] = branch is None or line_branch_id == branch.pk
        built["scope"] = (
            "company"
            if not scoped
            else (
                "branch"
                if line_center_id is None
                else ("cost_center" if line_branch_id is None else "branch_cost_center")
            )
        )
        if line_branch_id is not None:
            built["branch"] = line_branch_id
            built["branch_name"] = row["branch__name"]
        if line_center_id is not None:
            built["cost_center"] = line_center_id
            built["cost_center_name"] = row["cost_center__name"]
        if not scoped and row["account_id"] in scoped_accounts:
            # سطر الشركة على حساب له سطور فروع: سقف أعلى لا توزيع — يُعرض
            # للمقارنة ولا يدخل الإجماليات (وإلا جُمع السقف مع توزيعاته).
            built["cap_only"] = True
        if len(subtree) > 1:
            # سطر على حساب أب: المخطط سقف شجرته والفعلي مجموعها — يُعلَن
            # حتى لا يُقرأ الرقم على أنه حركة الحساب نفسه.
            built["includes_children"] = True
            built["aggregated_accounts"] = len(subtree) - 1
        if any(row["account_id"] in other and other != subtree for other in subtrees.values()):
            # سطر فرعي يغطيه سطر أب له موازنة: يبقى معروضًا بسطره وسقفه،
            # ولا يدخل الإجماليات (الأب يحمله).
            built["nested"] = True
        rows.append(built)

    # حسابات مصروف/إيراد لها حركة فعلية بلا سطر موازنة: تظهر بمخطط صفر
    # (has_budget = False) حتى لا يخفّض إجمالي الفعلي نفقات أو إيرادات
    # حقيقية. حسابات الميزانية (أصل/خصم/حقوق ملكية) لا تُدخَل بلا موازنة:
    # حركتها مركز مالي لا أداء، وحضورها بلا سطر موازنة ضجيج لا تقرير.
    for account_id in sorted(movement_rows, key=lambda pk: movement_rows[pk]["account__code"]):
        if account_id in covered_ids:
            continue
        row = movement_rows[account_id]
        if row["account__kind"] not in ("expense", "revenue"):
            continue
        actual = _natural_net(row["account__kind"], row["debit"], row["credit"])
        if actual == 0:
            continue
        built = _build_row(
            row["account__code"], row["account__name_ar"], row["account__kind"], Decimal("0.00"), actual, False
        )
        built["unbranched"] = str(_unbranched_of(account_id))
        built["_account_id"] = account_id
        built["_branch_id"] = None
        built["_cost_center_id"] = None
        built["comparable"] = branch is None
        rows.append(built)

    # أثر تعديل الموازنة (بند ١٥٩): السطر يبيّن إن كانت موازنة شهره عُدّلت
    # وكم مرة وآخر تعديل. وإن كان الشهر عليه صرف فعلي أصلًا فالتعديل جاء
    # بعد الترحيل — الرقم المخطط الحالي ليس السقف الذي رُحّل عليه القيد.
    from .models import BudgetLineRevision

    revisions = {}
    # إنشاء السطر ليس «تعديلًا»: النسخة التي بلا `old_amount` هي إنشاء،
    # وعدّها هنا كان يجعل كل سطر موازنة يظهر «عُدّل» من أول يوم.
    for revision in (
        BudgetLineRevision.objects.filter(company=company, fiscal_year=fiscal_year, month__in=months)
        .exclude(old_amount__isnull=True)
        .values("account_id", "branch_id", "cost_center_id", "month", "changed_at", "reason")
    ):
        # مفتاح النطاق كاملًا (ن-4): تعديل سطر فرع لا يعلّم سطر الشركة
        # ولا سطر فرع آخر لنفس الحساب «عُدّلت».
        key = (revision["account_id"], revision["branch_id"], revision["cost_center_id"])
        revisions.setdefault(key, []).append(revision)
    for built in rows:
        # `_account_id` يبقى على السطر حتى تُحسب الإجماليات أدناه: بناء
        # `cap_accounts` منه بعد حذفه كان يجعلها {None}، فيُسقط فعلي كل
        # حساب آخر له سطر (بند ١٥٣ — ترتيب الحذف).
        key = (built.get("_account_id"), built.get("_branch_id"), built.get("_cost_center_id"))
        items = revisions.get(key) or []
        if not items:
            continue
        latest = max(items, key=lambda item: item["changed_at"])
        built["revision_count"] = len(items)
        built["last_revised_at"] = latest["changed_at"].isoformat()
        built["revised_after_posting"] = Decimal(built["actual"]) != 0
        built["revision_note_ar"] = (
            "موازنة الشهر عُدّلت بعد وجود صرف فعلي — الرقم المخطط الحالي ليس السقف الذي رُحّل عليه."
            if built["revised_after_posting"]
            else "موازنة الشهر عُدّلت — نسخ التعديل محفوظة."
        )

    rows.sort(key=lambda r: r["account_code"])
    # إجمالي المخطط من التوزيعات (سطور الفروع/المراكز)، وإجمالي الفعلي من
    # سطر الشركة (يغطي صرف كل الفروع). سطر الشركة الذي تحته توزيعات سقف
    # أعلى لا يدخل المخطط، وسطوره لا تُجمع في الفعلي — وإلا حُسب الصرف مرتين.
    # `_account_id` هنا معرّف حقيقي لكل سطر (يُحذف بعد الإجماليات)، والفلتر
    # الصريح على None حزام أمان: مجموعة فيها None كانت تُسقط فعلي كل حساب
    # آخر لأن `None in {None}` صحيح.
    cap_accounts = {row["_account_id"] for row in rows if row.get("cap_only") and row.get("_account_id") is not None}
    for row in rows:
        if row.get("nested"):
            # مبلغه محسوب داخل سطر أب — إضافته هنا عدٌّ مزدوج.
            continue
        bucket = totals[row["section"]]
        if row.get("cap_only"):
            bucket["actual"] += Decimal(row["actual"])
            continue
        # تقرير فرع: مخطط الإجمالي من سطور الفرع القابلة للمقارنة وحدها —
        # سطر شركة بلا سطر فرع وسطر مركز وحده لا يدخلان مخطط الفرع،
        # وإلا قورن فعلي فرع بسقف شركة/مركز في الإجمالي (م-6/ن-1).
        if branch is None or row.get("comparable"):
            bucket["budgeted"] += Decimal(row["budgeted"])
        if row.get("_account_id") in cap_accounts:
            continue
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

    # نطاق المقارنة (م-6/ن-1): في تقرير فرع تُقارَن سطور الفرع نفسه
    # بفعليها (انحراف وتجاوز حقيقيان)، ويُلغى الانحراف للسطر غير القابل
    # وحده (سطر شركة سقف أعلى، سطر مركز وحده، حساب بلا موازنة) بدل إلغاء
    # مقارنة التقرير كله. قسم بلا سطر فرع قابل للمقارنة انحراف إجماليه
    # ملغى — فعلي فرع بلا مخطط فرع لا انحراف له.
    comparable_sections = {
        row["section"] for row in rows if row.get("comparable") and row.get("has_budget") and not row.get("nested")
    }
    if branch is not None:
        for row in rows:
            if not row.get("comparable"):
                row["variance"] = None
                row["variance_pct"] = None
                row["overrun"] = False
                row["unfavorable"] = False
        for section, bucket in totals.items():
            if section == "net":
                if not ({"revenue", "expense"} & comparable_sections):
                    bucket["variance"] = None
            elif section not in comparable_sections:
                bucket["variance"] = None
    comparable = branch is None or bool(comparable_sections)
    has_branch_lines = branch is not None and any(row.get("comparable") and row.get("has_budget") for row in rows)
    # بعد الإجماليات: المفاتيح الداخلية لا تخرج في الرد.
    for row in rows:
        row.pop("_account_id", None)
        row.pop("_branch_id", None)
        row.pop("_cost_center_id", None)
    plan_payload = budget_plan_payload(company, fiscal_year)
    payload = {
        "fiscal_year": fiscal_year.name,
        "up_to_month": up_to_month,
        "month_from": month_from,
        "month_to": month_to,
        "period": {
            "month_from": month_from,
            "month_to": month_to,
            "months": months,
            "label_ar": _period_label(month_from, month_to),
            "date_from": str(start),
            "date_to": str(end),
        },
        "date_from": str(start),
        "date_to": str(end),
        "scope": "branch" if branch is not None else "company",
        "budget_scope": "branch" if has_branch_lines else "company",
        "comparable": comparable,
        "budget_plan": plan_payload,
        "scope_note": (
            "لا سطور موازنة لهذا الفرع — الأرقام هنا فعلية الفرع المطلوب دون مقارنة، "
            "لأن مقارنتها بموازنة الشركة كلها مضللة. سطر الشركة المعروض سقف أعلى لا مخطط فرع."
            if branch is not None and not comparable
            else (
                "المقارنة على سطور موازنة الفرع المطلوب؛ سطر الشركة المعروض سقف أعلى "
                "لا يُقارَن بفعلي فرع واحد (انحرافه ملغى)."
                if has_branch_lines
                else ""
            )
        ),
        # ن-3: الملاحظة تصف الأساسين كما يُحسبان فعلًا — الانحراف على
        # الرصيد الختامي، وعمود الفعلي حركة الفترة.
        "balance_sheet_actual_note_ar": (
            "حسابات الميزانية (أصل/خصم/حقوق ملكية): الانحراف والتجاوز على الرصيد الختامي "
            "مقابل المخطط، وعمود «الفعلي» حركة الفترة (إضافات أو تسديد) عمود مساعد — "
            "الرصيد الختامي في عموده."
        ),
        "net_note_ar": (
            "الصافي = إيرادات − مصروفات فقط (لا يشمل أصولًا أو خصومًا أو حقوق ملكية) — ليس صافي ربح الشركة الكلي."
        ),
        "unbranched_totals": _unbranched_totals(rows),
        "unbranched_note_ar": (
            "سطر «بلا فرع / على مستوى الشركة»: قيود ليست على أي فرع — لا تدخل فعلي فرع معيّن "
            "(وإلا تكررت عند الجمع)، ومجموع الفروع + بلا فرع = إجمالي الشركة."
        ),
        "rows": rows,
        "totals": totals,
    }
    if compare or compare_fiscal_year is not None:
        # م-16: مقارنة بسنة مالية أخرى (نفس الفترة افتراضيًا) لا داخل
        # السنة نفسها فقط.
        compare_kwargs = dict(compare or {})
        if not compare_kwargs:
            compare_kwargs = {"month_from": month_from, "month_to": month_to}
        prior = budget_vs_actual(
            company,
            compare_fiscal_year or fiscal_year,
            branch=branch,
            **compare_kwargs,
        )
        _merge_comparison(payload, prior)
        payload["compare_fiscal_year"] = (compare_fiscal_year or fiscal_year).name
    return payload


def budget_month_actual(company, fiscal_year, month, account, branch=None, cost_center=None) -> Decimal:
    """صافي حركة الشهر لحساب **وأبنائه** (بلا قيود الإقفال).

    أساس سؤال «هل الشهر عليه تجاوز قائم؟» عند تعديل سطر موازنته (بند ١٥٩):
    تعديل السقف بعد صرف فعلي فوقه يحتاج سببًا مكتوبًا، وإلا اختفى التجاوز
    بتعديل رقم. ونفس مدى الحارس: الحساب وشجرته، والشهر كله.
    """
    from django.db.models import Sum

    from accounting.models import ChartOfAccount

    children = {}
    for account_id, parent_id in ChartOfAccount.objects.filter(company=company).values_list("id", "parent"):
        if parent_id is not None:
            children.setdefault(parent_id, []).append(account_id)
    ids = {account.pk}
    stack = list(children.get(account.pk, ()))
    while stack:
        node = stack.pop()
        if node in ids:
            continue
        ids.add(node)
        stack.extend(children.get(node, ()))
    # نفس حدود التقرير والحارس (م-12): الشهر الأول مقصوص عند بداية السنة.
    month_start, month_end = _month_bounds(fiscal_year, month)
    total = Decimal("0.00")
    qs = effective_journal_lines(company).filter(
        account_id__in=list(ids),
        entry__entry_date__gte=month_start,
        entry__entry_date__lte=month_end,
    )
    if branch is not None:
        from accounting.services import branch_line_q

        qs = qs.filter(branch_line_q(branch))
    if cost_center is not None:
        qs = qs.filter(cost_center_id=getattr(cost_center, "pk", cost_center))
    # الافتتاحي رصيد بداية لا صرف شهر (ن-2): إدخاله هنا كان يطلب سبب
    # تعديل لتجاوز وهمي والتقرير يعرض الفعلي ضمن المخطط.
    rows = (
        qs.exclude(entry__source_type__in=("closing", "opening"))
        .values("account_id", "account__kind")
        .annotate(debit=Sum("debit"), credit=Sum("credit"))
    )
    for row in rows:
        total += _natural_net(row["account__kind"], row["debit"], row["credit"])
    return _to_cents(total)


def budget_revision_reason_required(
    company, fiscal_year, month, account, old_amount, branch=None, cost_center=None
) -> bool:
    """تعديل سطر شهر عليه تجاوز قائم يحتاج سببًا مكتوبًا (بند ١٥٩).

    `old_amount = None` إنشاء سطر: لا سقف سابق يُقارَن به، فلا سبب مطلوب.
    """
    if old_amount is None:
        return False
    return budget_month_actual(company, fiscal_year, month, account, branch=branch, cost_center=cost_center) > Decimal(
        old_amount
    )


def record_budget_revision(
    *,
    company,
    fiscal_year,
    account,
    month,
    old_amount,
    new_amount,
    reason="",
    user=None,
    source="api",
    branch=None,
    cost_center=None,
):
    """كتابة نسخة تعديل سطر موازنة — تُنادى من كل مسار يكتب الموازنة."""
    from .models import BudgetLineRevision

    return BudgetLineRevision.objects.create(
        company=company,
        fiscal_year=fiscal_year,
        account=account,
        month=month,
        branch=branch,
        cost_center=cost_center,
        old_amount=old_amount,
        new_amount=new_amount,
        reason=(reason or "")[:255],
        changed_by=user if getattr(user, "pk", None) else None,
        source=source,
    )
