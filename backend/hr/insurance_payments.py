"""سداد تأمينات الموظفين للجهة — الحراسة على حركة الدفع نفسها.

القرار (٢٠/١٢/٢٠٢٦، صاحب البرنامج): لا مستند سداد منفصل ولا شاشة جديدة.
السداد يخرج من مسار الدفع القائم (نقدية · تحويل بنكي · شيك صادر)، والحماية
التي كان المستند يوفّرها تتحوّل إلى حقول وحراسة على الحركة:

- **الجهة** و**الشهر** على الحركة (``TreasuryTransaction`` وعلى الشيك قبل
  صرفه)، فالقيد نفسه يحمل أي مستحق يُقفل.
- **السقف**: مجموع ما دُفع للجهة عن الشهر لا يتجاوز ما رُحّل على ٢٢١٠
  من اشتراكات ذلك الشهر — فيمنع الدفع المزدوج بلا أن يمنع التقسيط.
- **الفرق غير الموزّع** يُخزَّن على الحركة ويُعرض؛ لا يُوزَّع على الموظفين
  ولا يُخفى داخل الإجماليات.
- **صلاحية** ``hr:insurance_settle`` منفصلة عن ``hr:edit`` و``treasury:post``:
  هذا صرف نقدي، لا تعديل بيانات موظف.

تُستدعى الحراسة من ``treasury.services._execute_treasury_posting`` وحدها —
كل صرف في البرنامج (نقدية، بنك، تصفية شيك، تسوية التزام) يمر من هناك، فلا
يبقى باب خلفي يتخطاها.
"""

import re
from datetime import date
from decimal import Decimal

from django.db.models import Sum

INSURANCE_PAYABLE_CODE = "2210"
EMPLOYEE_CODE = "INS-EMP"
EMPLOYER_CODE = "INS-EMPR"
PERIOD_PATTERN = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
PERMISSION = ("hr", "insurance_settle")


def _money(value) -> Decimal:
    return Decimal(value or 0).quantize(Decimal("0.01"))


def clean_authority(value) -> str:
    """اسم الجهة كما يُخزَّن: بلا مسافات زائدة، والمسافات الداخلية واحدة.

    الجهة نص حر (لا موديل جهات تأمينات في البرنامج) فالتوحيد هو ما يمنع
    «الهيئة» و« الهيئة » من أن يصيرا شهرين مختلفين في نظر حارس السقف.
    """
    return " ".join(str(value or "").split())


def normalize_authority(value) -> str:
    """مفتاح المقارنة: نفس التوحيد + تجاهل حالة الأحرف."""
    return clean_authority(value).casefold()


def is_insurance_payable(account) -> bool:
    return account is not None and str(getattr(account, "code", "")) == INSURANCE_PAYABLE_CODE


def month_bounds(period_key: str) -> tuple[date, date]:
    year, month = (int(part) for part in period_key.split("-"))
    start = date(year, month, 1)
    end = date(year + (month == 12), month % 12 + 1, 1) - date.resolution
    return start, end


def insurance_period_accrued(company, period_key: str) -> dict:
    """حصتا الموظف وصاحب العمل المرحّلتان في الشهر — **على مستوى الشركة**.

    الجهة واحدة والشركة تسددها مرة في الشهر عن كل العاملين، فالسقف «إجمالي
    مستحق الشركة للشهر» مقابل «إجمالي مدفوعها للشهر» (قرار ٢٠/١٢/٢٠٢٦).
    التصفية بالفرع على جانب واحد كانت تمنع شركة بفرعين من سداد إلا نصيب
    فرع واحد. الفرع على الحركة بيان للتقارير لا حاكم على السقف.

    المصدر سطور نتائج دورات المرتبات **المرحّلة أو المصروفة** فقط: الدورة
    غير المرحّلة لا التزام لها على ٢٢١٠ بعد، فاحتسابها هنا كان يسمح بسداد
    اشتراكات لم تُرحّل.
    """
    from hr.models import PayrollCycle, PayrollResultLine

    start, end = month_bounds(period_key)
    rows = (
        PayrollResultLine.objects.filter(
            result__cycle__company=company,
            result__cycle__status__in=(PayrollCycle.Status.POSTED, PayrollCycle.Status.PAID),
            result__cycle__period_start__gte=start,
            result__cycle__period_end__lte=end,
            code_snapshot__in=(EMPLOYEE_CODE, EMPLOYER_CODE),
        )
        .values("code_snapshot")
        .annotate(total=Sum("amount"))
    )
    totals = {EMPLOYEE_CODE: Decimal("0"), EMPLOYER_CODE: Decimal("0")}
    for row in rows:
        totals[row["code_snapshot"]] = _money(row["total"])
    return {
        "employee": totals[EMPLOYEE_CODE],
        "employer": totals[EMPLOYER_CODE],
        "total": _money(totals[EMPLOYEE_CODE] + totals[EMPLOYER_CODE]),
    }


def insurance_period_paid(company, authority, period_key: str, *, exclude_transaction=None) -> Decimal:
    """المدفوع فعلًا للجهة عن الشهر من حركات الخزينة الفعّالة.

    القيد المعكوس (حالته REVERSED) لا يُحسب: العكس يفتح الشهر للسداد من
    جديد، وهو المسار الوحيد لتصحيح سداد خرج بالخطأ.
    """
    from accounting.models import JournalEntry
    from treasury.models import TreasuryTransaction

    qs = TreasuryTransaction.objects.filter(
        company=company,
        kind=TreasuryTransaction.Kind.PAYMENT,
        insurance_period=period_key,
        insurance_authority__iexact=clean_authority(authority),
        journal_entry__status=JournalEntry.Status.POSTED,
    )
    if exclude_transaction is not None and exclude_transaction.pk is not None:
        qs = qs.exclude(pk=exclude_transaction.pk)
    return _money(qs.aggregate(total=Sum("amount"))["total"])


def _payable_balance_in_scope(company, as_of: date, branch) -> Decimal:
    from accounting.models import JournalLine
    from accounting.services import EFFECTIVE_STATUSES, branch_line_q, get_or_create_account

    lines = JournalLine.objects.filter(
        entry__company=company,
        entry__status__in=EFFECTIVE_STATUSES,
        entry__entry_date__lte=as_of,
        account=get_or_create_account(company, INSURANCE_PAYABLE_CODE),
    )
    if branch is not None:
        lines = lines.filter(branch_line_q(branch))
    totals = lines.aggregate(credit=Sum("credit"), debit=Sum("debit"))
    return _money((totals["credit"] or Decimal("0")) - (totals["debit"] or Decimal("0")))


def insurance_payable_balance(company, as_of: date) -> Decimal:
    """رصيد ٢٢١٠ للشركة حتى تاريخ الحركة — بنفس نطاق السقف الشهري.

    الالتزام على ٢٢١٠ التزام شركة واحد تجاه جهة واحدة، فالرصيد يُقرأ على
    مستوى الشركة لا الفرع (قرار ٢٠/١٢/٢٠٢٦): سداد الفرع B يقفل من رصيد
    الشركة كما يقفل سداد الفرع A. الفرع على الحركة للعرض والتقارير.
    """
    return _payable_balance_in_scope(company, as_of, None)


def assert_insurance_payment_terms(
    *,
    company,
    amount,
    authority,
    period_key,
    entry_date,
    user=None,
    exclude_transaction=None,
) -> Decimal:
    """يرفض سدادًا مخالفًا ويعيد المتبقي غير الموزّع على الشهر بعد الحركة.

    الترتيب مقصود: الصلاحية أولًا (لا يكشف أرقام الرواتب لمن لا يملكها)،
    ثم اكتمال الحقول، ثم السقف الشهري، ثم رصيد ٢٢١٠.
    """
    from django.core.exceptions import PermissionDenied

    from core.clock import today as clock_today
    from permissions.services import user_has_permission

    if user is None or not user_has_permission(user, company, *PERMISSION):
        raise PermissionDenied(
            "سداد تأمينات الموظفين للجهة يحتاج صلاحية hr:insurance_settle — "
            "صرف نقدي لا تعديل بيانات موظف، تُمنح من مدير النظام."
        )

    authority_name = clean_authority(authority)
    if not authority_name:
        raise ValueError("سداد التأمينات يحتاج تحديد الجهة (اسم الهيئة) — بدونها لا يُعرف أي مستحق على ٢٢١٠ يُقفل.")
    period_key = str(period_key or "").strip()
    if not PERIOD_PATTERN.match(period_key):
        raise ValueError("شهر التأمينات مطلوب بصيغة YYYY-MM (مثال 2026-11).")
    start, end = month_bounds(period_key)
    if start > clock_today():
        raise ValueError(f"شهر {period_key} لم يبدأ بعد — لا يُسدَّد مستحق لم يستحق.")

    amount = _money(amount)
    if amount <= 0:
        raise ValueError("مبلغ سداد التأمينات يجب أن يكون أكبر من صفر.")

    accrued = insurance_period_accrued(company, period_key)
    if accrued["total"] <= 0:
        raise ValueError(
            f"لا توجد اشتراكات تأمينات مرحّلة لشهر {period_key} لهذا الفرع — رحّل مرتبات الشهر أولًا ثم سدّد للجهة."
        )
    paid = insurance_period_paid(company, authority_name, period_key, exclude_transaction=exclude_transaction)
    remaining = _money(accrued["total"] - paid)
    if remaining <= 0:
        raise ValueError(
            f"شهر {period_key} للجهة «{authority_name}» اتسدد بالكامل — المدفوع {paid} من أصل {accrued['total']}."
        )
    if amount > remaining:
        raise ValueError(
            f"المبلغ {amount} أكبر من المتبقي على شهر {period_key} للجهة «{authority_name}» "
            f"({remaining} من أصل {accrued['total']})."
        )

    # سقف ثانٍ من الدفتر نفسه: لو رُحّل للموظفين أكثر مما على ٢٢١٠ (بيانات
    # ناقصة أو قيد يدوي)، لا يخرج من الخزينة أكثر من الالتزام القائم.
    balance = insurance_payable_balance(company, entry_date)
    if amount > balance:
        raise ValueError(
            f"المبلغ {amount} أكبر من المرحّل على ٢٢١٠ حتى {entry_date} ({balance}). "
            "الرصيد يُقاس بتاريخ الحركة: قيد العكس مؤرَّخ يوم العكس لا يوم الأصل، "
            "فلو رجّعت سدادًا سابقًا فأرّخ السداد الجديد بتاريخ العكس أو بعده."
        )
    # «غير الموزّع» = ما بقي على الشهر بعد هذه الحركة. لا يصير سالبًا لأن
    # السقف يمنع تجاوز المستحق، ويُخزَّن على الحركة ليُقرأ بعد شهور كما وقع.
    return _money(accrued["total"] - (paid + amount))
