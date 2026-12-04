"""خدمات المحاسبة — نقطة الترحيل الوحيدة في النظام.

كل مستند تجاري (فاتورة، قبض، صرف...) يرحّل قيده من هنا عبر post_journal،
فلا يوجد أي إنشاء مباشر لقيود مرحّلة خارج هذه الخدمة.
"""
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from core.models import Company, Period

from audit.services import log_action
from cost_centers.models import CostCenter

from .models import ChartOfAccount, JournalEntry, JournalLine

ZERO = Decimal("0")

# الحالات الداخلة في الأرصدة: المرحّل والمعكوس معًا.
# القيد المعكوس يبقى في التاريخ، وقيد العكس يلغيه (المحصلة صفر)؛
# المسودة وحدها تُستبعد. هذا هو الاتفاق الوحيد لحساب كل الأرصدة
# (ميزان المراجعة، القوائم المالية، التدفقات النقدية، أرصدة الالتزامات):
# الحالة REVERSED علامة حالة وعرض فقط، وليست استبعادًا من المجاميع —
# استبعاد الأصل مع احتساب قيد العكس كان يقلب أثره سالبًا مضاعفًا (−2×).
EFFECTIVE_STATUSES = (JournalEntry.Status.POSTED, JournalEntry.Status.REVERSED)


def effective_journal_lines(company=None):
    """سطور القيود الداخلة في الأرصدة (مرحّلة + معكوسة)."""
    qs = JournalLine.objects.filter(entry__status__in=EFFECTIVE_STATUSES)
    if company is not None:
        qs = qs.filter(entry__company=company)
    return qs


# دليل الحسابات الافتراضي لكل شركة جديدة: (الكود، الاسم، النوع)
DEFAULT_CHART = [
    ("1000", "النقدية بالصندوق", ChartOfAccount.Kind.ASSET),
    ("1010", "البنك", ChartOfAccount.Kind.ASSET),
    ("1100", "العملاء — ذمم مدينة", ChartOfAccount.Kind.ASSET),
    ("1200", "المخزون", ChartOfAccount.Kind.ASSET),
    ("1300", "مصروفات مدفوعة مقدمًا", ChartOfAccount.Kind.ASSET),
    ("2000", "الموردون — ذمم دائنة", ChartOfAccount.Kind.LIABILITY),
    ("2100", "ضريبة مستحقة", ChartOfAccount.Kind.LIABILITY),
    ("3000", "رأس المال", ChartOfAccount.Kind.EQUITY),
    ("3100", "رصيد افتتاحي", ChartOfAccount.Kind.EQUITY),
    ("3200", "أرباح مرحلة", ChartOfAccount.Kind.EQUITY),
    ("3210", "احتياطي إعادة تقييم", ChartOfAccount.Kind.EQUITY),
    ("4000", "إيرادات المبيعات", ChartOfAccount.Kind.REVENUE),
    ("4100", "إيرادات الخدمات", ChartOfAccount.Kind.REVENUE),
    ("4200", "إيرادات أخرى", ChartOfAccount.Kind.REVENUE),
    ("5000", "تكلفة البضاعة المباعة", ChartOfAccount.Kind.EXPENSE),
    ("5100", "فروقات التكلفة المعيارية", ChartOfAccount.Kind.EXPENSE),
    ("5200", "فروقات جرد المخزون", ChartOfAccount.Kind.EXPENSE),
    ("6000", "مصروفات عمومية وإدارية", ChartOfAccount.Kind.EXPENSE),
    ("6100", "مصروفات النقل والشحن", ChartOfAccount.Kind.EXPENSE),
    # حسابات الموارد البشرية والمرتبات (النواة).
    ("1150", "سلف الموظفين", ChartOfAccount.Kind.ASSET),
    ("1160", "عهد الموظفين", ChartOfAccount.Kind.ASSET),
    ("2110", "ضريبة كسب العمل المستحقة", ChartOfAccount.Kind.LIABILITY),
    ("2200", "مستحقات المرتبات", ChartOfAccount.Kind.LIABILITY),
    ("2210", "اشتراكات تأمينات اجتماعية مستحقة", ChartOfAccount.Kind.LIABILITY),
    ("2120", "مصروفات مستحقة", ChartOfAccount.Kind.LIABILITY),
    ("6200", "مصروفات المرتبات والأجور", ChartOfAccount.Kind.EXPENSE),
    ("6210", "حصة صاحب العمل في التأمينات الاجتماعية", ChartOfAccount.Kind.EXPENSE),
    # حسابات المقاولات.
    ("1310", "محجوز ضمان مستخلصات — مدين", ChartOfAccount.Kind.ASSET),
    ("2300", "محجوز ضمان مقاولي الباطن", ChartOfAccount.Kind.LIABILITY),
    ("4300", "إيرادات عقود المقاولات", ChartOfAccount.Kind.REVENUE),
    ("6300", "تكاليف المشاريع", ChartOfAccount.Kind.EXPENSE),
    # حسابات الأصول الثابتة (المرحلة 5).
    ("1400", "الأصول الثابتة", ChartOfAccount.Kind.ASSET),
    ("1410", "مجمع إهلاك الأصول الثابتة", ChartOfAccount.Kind.ASSET),
    ("6400", "مصروف إهلاك الأصول الثابتة", ChartOfAccount.Kind.EXPENSE),
    ("4210", "أرباح استبعاد الأصول الثابتة", ChartOfAccount.Kind.REVENUE),
    ("6401", "خسائر استبعاد الأصول الثابتة", ChartOfAccount.Kind.EXPENSE),
    # حسابات القطاع الطبي (المرحلة 6).
    ("1120", "ذمم شركات التأمين", ChartOfAccount.Kind.ASSET),
    ("4310", "إيرادات الخدمات الطبية", ChartOfAccount.Kind.REVENUE),
]


def seed_default_chart(company: Company):
    """إنشاء دليل الحسابات الافتراضي للشركة (إن لم يكن موجودًا)."""
    existing = set(
        ChartOfAccount.objects.filter(company=company).values_list("code", flat=True)
    )
    to_create = [
        ChartOfAccount(company=company, code=code, name_ar=name, kind=kind)
        for code, name, kind in DEFAULT_CHART
        if code not in existing
    ]
    ChartOfAccount.objects.bulk_create(to_create)
    return ChartOfAccount.objects.filter(company=company)


def get_account(company: Company, code: str) -> ChartOfAccount:
    """حساب بالكود — يرفع خطأ واضحًا إن لم يوجد."""
    try:
        return ChartOfAccount.objects.get(company=company, code=code)
    except ChartOfAccount.DoesNotExist as exc:
        raise ValueError(f"الحساب {code} غير موجود في دليل حسابات الشركة.") from exc


# أسماء الحسابات التي قد تُنشأ عند الحاجة (لشركات أُنشئت قبل إضافتها للدليل).
_KNOWN_ACCOUNTS = {
    "5100": ("فروقات التكلفة المعيارية", ChartOfAccount.Kind.EXPENSE),
    "5200": ("فروقات جرد المخزون", ChartOfAccount.Kind.EXPENSE),
    "1150": ("سلف الموظفين", ChartOfAccount.Kind.ASSET),
    "1160": ("عهد الموظفين", ChartOfAccount.Kind.ASSET),
    "2110": ("ضريبة كسب العمل المستحقة", ChartOfAccount.Kind.LIABILITY),
    "2120": ("مصروفات مستحقة", ChartOfAccount.Kind.LIABILITY),
    "2200": ("مستحقات المرتبات", ChartOfAccount.Kind.LIABILITY),
    "2210": ("اشتراكات تأمينات اجتماعية مستحقة", ChartOfAccount.Kind.LIABILITY),
    "6200": ("مصروفات المرتبات والأجور", ChartOfAccount.Kind.EXPENSE),
    "6210": ("حصة صاحب العمل في التأمينات الاجتماعية", ChartOfAccount.Kind.EXPENSE),
    "1310": ("محجوز ضمان مستخلصات — مدين", ChartOfAccount.Kind.ASSET),
    "2300": ("محجوز ضمان مقاولي الباطن", ChartOfAccount.Kind.LIABILITY),
    "4300": ("إيرادات عقود المقاولات", ChartOfAccount.Kind.REVENUE),
    "6300": ("تكاليف المشاريع", ChartOfAccount.Kind.EXPENSE),
    "1400": ("الأصول الثابتة", ChartOfAccount.Kind.ASSET),
    "1410": ("مجمع إهلاك الأصول الثابتة", ChartOfAccount.Kind.ASSET),
    "6400": ("مصروف إهلاك الأصول الثابتة", ChartOfAccount.Kind.EXPENSE),
    "4210": ("أرباح استبعاد الأصول الثابتة", ChartOfAccount.Kind.REVENUE),
    "6401": ("خسائر استبعاد الأصول الثابتة", ChartOfAccount.Kind.EXPENSE),
    "1120": ("ذمم شركات التأمين", ChartOfAccount.Kind.ASSET),
    "4310": ("إيرادات الخدمات الطبية", ChartOfAccount.Kind.REVENUE),
    "3200": ("أرباح مرحلة", ChartOfAccount.Kind.EQUITY),
    "3210": ("احتياطي إعادة تقييم", ChartOfAccount.Kind.EQUITY),
}


def get_or_create_account(company: Company, code: str) -> ChartOfAccount:
    """حساب بالكود — يُنشأ بالاسم الافتراضي إن كان من الحسابات المعروفة
    ولم يوجد بعد (لشركات أُنشئت قبل إضافته للدليل الافتراضي)."""
    try:
        return ChartOfAccount.objects.get(company=company, code=code)
    except ChartOfAccount.DoesNotExist:
        pass
    known = _KNOWN_ACCOUNTS.get(code)
    if known is None:
        raise ValueError(f"الحساب {code} غير موجود في دليل حسابات الشركة.")
    name_ar, kind = known
    account, _ = ChartOfAccount.objects.get_or_create(
        company=company, code=code,
        defaults={"name_ar": name_ar, "kind": kind},
    )
    return account


def _check_period_open(company: Company, entry_date):
    """التأكد أن تاريخ القيد داخل فترة مفتوحة (إن وُجدت فترات أصلًا)."""
    periods = Period.objects.filter(
        fiscal_year__company=company,
        start_date__lte=entry_date,
        end_date__gte=entry_date,
    )
    if not periods.exists():
        # لا توجد فترة تغطي التاريخ: إن كانت هناك فترات أصلًا فالتاريخ خارجها.
        if Period.objects.filter(fiscal_year__company=company).exists():
            raise ValueError("لا توجد فترة محاسبية مفتوحة تغطي هذا التاريخ.")
        return
    period = periods.first()
    if period.is_closed or period.fiscal_year.is_closed:
        closed_what = (
            f"السنة المالية «{period.fiscal_year.name}» مقفلة"
            if period.fiscal_year.is_closed
            else f"الفترة «{period.name}» مقفلة")
        raise ValueError(
            f"{closed_what} — لا يمكن الترحيل بتاريخ {entry_date}. "
            "أعد فتح الفترة من صفحة السنوات المالية (صلاحية الإدارة) "
            "إن كان الإقفال غير مقصود.")


@transaction.atomic
def post_journal(*, company, entry_date, description, lines, source_type="",
                 source_id="", created_by=None) -> JournalEntry:
    """ترحيل قيد متوازن. lines: قائمة dicts فيها account (كائن أو كود) وdebit وcredit
    وcost_center اختياري (كائن أو معرّف أو غائب).

    يتحقق من: التوازن بالمليم (Decimal)، وأن مجموع المدين > صفر، وأن الفترة مفتوحة.
    """
    if not lines:
        raise ValueError("القيد يحتاج سطرًا واحدًا على الأقل.")
    _check_period_open(company, entry_date)

    total_debit = Decimal("0")
    total_credit = Decimal("0")
    prepared = []
    for raw in lines:
        account = raw["account"]
        if isinstance(account, str):
            account = get_account(company, account)
        debit = Decimal(str(raw.get("debit") or "0"))
        credit = Decimal(str(raw.get("credit") or "0"))
        if debit < 0 or credit < 0:
            raise ValueError("المبالغ لا يمكن أن تكون سالبة.")
        if debit > 0 and credit > 0:
            raise ValueError("السطر الواحد لا يكون مدينًا ودائنًا معًا.")
        if debit == 0 and credit == 0:
            continue
        # مركز التكلفة اختياري: كائن أو معرّف أو غائب — ويجب أن ينتمي
        # إلى الشركة نفسها.
        cost_center = raw.get("cost_center")
        if cost_center is not None and not isinstance(cost_center, CostCenter):
            try:
                cost_center = CostCenter.objects.get(pk=cost_center, company=company)
            except CostCenter.DoesNotExist:
                raise ValueError("مركز التكلفة غير موجود.") from None
        elif isinstance(cost_center, CostCenter) and cost_center.company_id != company.pk:
            raise ValueError("مركز التكلفة لا ينتمي إلى هذه الشركة.")
        total_debit += debit
        total_credit += credit
        prepared.append((account, debit, credit, raw.get("description") or "", cost_center))
    if total_debit <= 0 or total_debit != total_credit:
        raise ValueError(
            f"القيد غير متوازن: مدين {total_debit} ≠ دائن {total_credit}."
        )

    locked_company = Company.objects.select_for_update().get(pk=company.pk)
    locked_company.journal_counter += 1
    locked_company.save(update_fields=["journal_counter"])
    number = f"JE-{locked_company.journal_counter:05d}"

    entry = JournalEntry.objects.create(
        company=company,
        number=number,
        entry_date=entry_date,
        status=JournalEntry.Status.POSTED,
        description=description,
        source_type=source_type,
        source_id=str(source_id),
        created_by=created_by,
    )
    JournalLine.objects.bulk_create([
        JournalLine(entry=entry, account=acc, debit=d, credit=c, description=desc,
                    cost_center=cc)
        for acc, d, c, desc, cc in prepared
    ])
    log_action(user=created_by, company=company, action="post",
               resource_type="journal_entry", object_id=entry.pk,
               label=entry.number, details={"description": description})
    return entry


@transaction.atomic
def reverse_journal(entry: JournalEntry, *, created_by=None, entry_date=None) -> JournalEntry:
    """عكس قيد مرحّل: قيد جديد معكوس + القيد الأصلي يصبح REVERSED.

    اتفاق الأرصدة (انظر EFFECTIVE_STATUSES): القيد الأصلي يبقى داخلًا
    في الأرصدة وقيد العكس يلغيه (المحصلة صفر)؛ فالعكس لا يحذف الأثر
    من التاريخ ولا يقلبه سالبًا مضاعفًا. سجل التدقيق محفوظ: القيدان
    ظاهران ومربوطان عبر reversal_of، والعكس الثاني مرفوض لأن الحالة
    لم تعد POSTED.

    entry_date: تاريخ قيد العكس (اليوم افتراضيًا). إعادة فتح سنة مالية
    تمرّر تاريخ نهاية السنة حتى يلغي قيد العكس قيد الإقفال داخل السنة
    نفسها فتعود أرصدة الإيرادات والمصروفات ظاهرة فيها.
    """
    if entry.status != JournalEntry.Status.POSTED:
        raise ValueError("لا يمكن عكس قيد غير مرحّل.")
    _check_period_open(entry.company, timezone.now().date())

    reversed_lines = [
        {
            "account": line.account,
            "debit": line.credit,
            "credit": line.debit,
            "description": line.description,
            # مركز التكلفة يُنسخ مع السطر حتى يلغي قيد العكس أثره
            # تحليليًا أيضًا (المحصلة صفر في مركز التكلفة نفسه).
            "cost_center": line.cost_center,
        }
        for line in entry.lines.all()
    ]
    new_entry = post_journal(
        company=entry.company,
        entry_date=entry_date or timezone.now().date(),
        description=f"عكس قيد {entry.number}: {entry.description}",
        lines=reversed_lines,
        source_type=entry.source_type,
        source_id=entry.source_id,
        created_by=created_by,
    )
    new_entry.reversal_of = entry
    new_entry.save(update_fields=["reversal_of"])
    entry.status = JournalEntry.Status.REVERSED
    entry.save(update_fields=["status"])
    log_action(user=created_by, company=entry.company, action="reverse",
               resource_type="journal_entry", object_id=entry.pk,
               label=entry.number,
               details={"reversed_by": new_entry.number})
    return new_entry


def trial_balance(company: Company, date_from=None, date_to=None):
    """ميزان المراجعة: مجاميع المدين/الدائن لكل حساب من القيود الفعّالة
    (مرحّلة + معكوسة يلغيها قيد العكس؛ المسودة مستبعدة)."""
    from django.db.models import Sum

    lines = effective_journal_lines(company)
    if date_from:
        lines = lines.filter(entry__entry_date__gte=date_from)
    if date_to:
        lines = lines.filter(entry__entry_date__lte=date_to)
    grouped = (
        lines.values("account__id", "account__code", "account__name_ar", "account__kind")
        .annotate(debit=Sum("debit"), credit=Sum("credit"))
        .order_by("account__code")
    )
    rows = []
    total_debit = Decimal("0")
    total_credit = Decimal("0")
    for row in grouped:
        debit = row["debit"] or Decimal("0")
        credit = row["credit"] or Decimal("0")
        if debit == 0 and credit == 0:
            continue
        total_debit += debit
        total_credit += credit
        rows.append({
            "account": row["account__name_ar"],
            "code": row["account__code"],
            "kind": row["account__kind"],
            "debit": debit,
            "credit": credit,
            "balance": debit - credit,
        })
    return {
        "rows": rows,
        "totals": {"debit": total_debit, "credit": total_credit},
    }
