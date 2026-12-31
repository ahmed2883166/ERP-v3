"""الإقفال اليومي للخزينة: عدّ فعلي مقابل الدفاتر، وفرق يُرحَّل، ويوم يُقفل.

قرارات محاسبية اتُّخذت هنا (مرجعها الممارسة القياسية في الأنظمة المحاسبية):

1. **الإقفال يقفل اليوم لا العدّ وحده.** بعد إقفال يوم خزينة، لا تُقبل
   حركة جديدة عليها بتاريخ ذلك اليوم أو أقدم — وإلا صار الإقفال ورقة
   بلا معنى: يُدخل المحاسب مصروفًا أمس بعد إقفاله فيختل الفرق الذي
   وقّع عليه. التعديل المشروع الوحيد: عكس الإقفال نفسه، ثم التعديل،
   ثم إقفال جديد.

2. **المتوقع يُقرأ من الأستاذ لا من العدّ.** الافتتاحي وحركات اليوم
   (قبض/صرف/تحويلات/إعادة تقييم عملة) تُجمع، والنتيجة تُطابَق برصيد
   حساب الدليل في نهاية اليوم. أي أثر مباشر على الحساب من خارج
   الخزينة (قيد يدوي مثلًا) يظهر في سطر «تسويات أخرى» بدل أن يُخفى،
   فيبقى الفرق المعروض فرقَ عدّ حقيقيًا لا فرقَ دفاتر.

3. **الفرق يُرحَّل على 5790 «فروقات جرد النقدية»** — نفس حساب جرد
   صندوق النثريات في البرنامج: عجز مدين 5790 / دائن الخزينة، وزيادة
   مدين الخزينة / دائن 5790. بلا فرق: سجل إقفال بلا قيد (لا قيد صفري
   يشوّش الدفتر).

4. **سبب الفرق إجباري** حين يوجد فرق: عجز بلا سبب مكتوب لا يُقبل —
   العجز مال ضاع، ولازم يبقى مكتوبًا من وقّع عليه ولماذا.

5. **الإقفال بالترتيب**: لا يُقفل يوم قبل يوم مقفول أحدث منه، ولا
   يُقفل اليوم نفسه مرتين.
"""

import datetime
from decimal import Decimal

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from accounting.services import (
    cash_count_variance_account,
    entry_active_as_of,
    journal_reversal_flips,
    post_journal,
    reverse_journal,
)
from audit.services import log_action
from core.clock import today as clock_today
from core.posting_dates import assert_not_future

from .models import (
    TreasuryAccount,
    TreasuryDailyClosing,
    TreasuryFxRevaluationAdjustment,
    TreasuryTransaction,
    TreasuryTransfer,
)
from .services import _money, _require_date, available_balance_as_of

ZERO = Decimal("0")
CENTS = Decimal("0.01")


def _q(value) -> Decimal:
    """قرش واحد: كل مبلغ معروض أو مخزَّن مقرَّب لقرش."""
    return Decimal(value or 0).quantize(CENTS)


def _effective(amount, entry_id, flips, day, entry_status) -> Decimal:
    """أثر السطر «حتى نهاية ذلك اليوم»: القيد المعكوس بعد اليوم كان فعّالًا فيه."""
    if entry_id and entry_active_as_of(entry_id, flips, day, entry_status):
        return Decimal(amount or 0)
    return ZERO


def day_movements(account, day) -> dict:
    """مكوّنات حركة اليوم لخزينة واحدة، كل مكوّن على حدة.

    الحركة المعكوسة بعد ذلك اليوم تُحسب فعّالة فيه (وقعت فعلًا)،
    والمعكوسة قبله لا تُحسب — نفس منطق `available_balance_as_of`.
    """
    txns = list(
        TreasuryTransaction.objects.filter(treasury_account=account, transaction_date=day).select_related(
            "journal_entry"
        )
    )
    flips = journal_reversal_flips([t.journal_entry_id for t in txns if t.journal_entry_id])
    receipts = payments = ZERO
    for txn in txns:
        effect = _effective(
            txn.amount,
            txn.journal_entry_id,
            flips,
            day,
            txn.journal_entry.status if txn.journal_entry_id else None,
        )
        if txn.kind == TreasuryTransaction.Kind.RECEIPT:
            receipts += effect
        else:
            payments += effect

    transfers = list(
        TreasuryTransfer.objects.filter(Q(from_account=account) | Q(to_account=account), transfer_date=day)
        .select_related("journal_entry")
        .distinct()
    )
    transfer_flips = journal_reversal_flips([t.journal_entry_id for t in transfers if t.journal_entry_id])
    transfers_in = transfers_out = ZERO
    for transfer in transfers:
        effect = _effective(
            transfer.amount,
            transfer.journal_entry_id,
            transfer_flips,
            day,
            transfer.journal_entry.status if transfer.journal_entry_id else None,
        )
        if transfer.to_account_id == account.pk:
            transfers_in += effect
        else:
            transfers_out += effect

    adjustments = list(
        TreasuryFxRevaluationAdjustment.objects.filter(treasury_account=account, entry__entry_date=day).select_related(
            "entry"
        )
    )
    adjustment_flips = journal_reversal_flips([row.entry_id for row in adjustments if row.entry_id])
    fx_adjustments = ZERO
    for row in adjustments:
        fx_adjustments += _effective(
            row.amount,
            row.entry_id,
            adjustment_flips,
            day,
            row.entry.status if row.entry_id else None,
        )

    return {
        "receipts_total": _q(receipts),
        "payments_total": _q(payments),
        "transfers_in_total": _q(transfers_in),
        "transfers_out_total": _q(transfers_out),
        "fx_adjustments_total": _q(fx_adjustments),
    }


def preview_treasury_day(company, account, day) -> dict:
    """معاينة إقفال يوم: الافتتاحي، حركات اليوم، المتوقع، والمطابقة مع الأستاذ.

    تُستخدم قبل الإقفال (الشاشة تعرضها) وداخله (المتوقع يُحسب بها لا
    من رقم يرسله العميل).
    """
    if account.company_id != company.pk:
        raise ValueError("حساب الخزينة لا ينتمي إلى هذه الشركة.")
    day = _require_date(day, "تاريخ الإقفال")
    movements = day_movements(account, day)
    opening = _q(available_balance_as_of(account, day - datetime.timedelta(days=1)))
    expected = _q(available_balance_as_of(account, day))
    net_movements = (
        movements["receipts_total"]
        - movements["payments_total"]
        + movements["transfers_in_total"]
        - movements["transfers_out_total"]
        + movements["fx_adjustments_total"]
    )
    # التسويات الأخرى: أثر مباشر على حساب الدليل لم يأتِ من مستند خزينة
    # (قيد يدوي، تسوية بنك، قيد افتتاحي متأخر…). تُعرض صراحةً بدل أن
    # تجعل المتوقع يخالف الأستاذ بلا تفسير.
    other = _q(expected - opening - net_movements)
    closing = (
        TreasuryDailyClosing.objects.filter(
            treasury_account=account, closing_date=day, status=TreasuryDailyClosing.Status.POSTED
        )
        .select_related("journal_entry")
        .first()
    )
    last = (
        TreasuryDailyClosing.objects.filter(treasury_account=account, status=TreasuryDailyClosing.Status.POSTED)
        .order_by("-closing_date")
        .values_list("closing_date", flat=True)
        .first()
    )
    return {
        "treasury_account": account.pk,
        "treasury_account_name": account.name,
        "closing_date": day.isoformat(),
        "opening_balance": str(opening),
        **{key: str(value) for key, value in movements.items()},
        "other_adjustments": str(other),
        "expected_balance": str(expected),
        "is_closed": closing is not None,
        "closing_id": closing.pk if closing else None,
        "counted_balance": str(closing.counted_balance) if closing else None,
        "difference": str(closing.difference) if closing else None,
        "last_closed_date": last.isoformat() if last else None,
        "is_locked": bool(last and last >= day),
    }


def assert_treasury_day_open(account, day):
    """حارس اليوم المقفول — يُنادى من كل مسار يكتب حركة على الخزينة.

    أي حركة بتاريخ يوم مقفول (أو أقدم) تُرفض: الإقفال وقع على أرقام
    محسوبة، والحركة المتأخرة تجعلها غلطًا بلا أن يعرف أحد.
    """
    if day is None:
        return
    closed = (
        TreasuryDailyClosing.objects.filter(
            treasury_account_id=account.pk,
            status=TreasuryDailyClosing.Status.POSTED,
            closing_date__gte=day,
        )
        .order_by("closing_date")
        .values_list("closing_date", flat=True)
        .first()
    )
    if closed:
        raise ValueError(
            f"يوم {day} داخل يوم مقفول (إقفال {closed}) لخزينة «{account.name}» — "
            "اعكس الإقفال قبل أي حركة بتاريخه أو أقدم."
        )


@transaction.atomic
def close_treasury_day(
    *,
    company,
    treasury_account,
    closing_date,
    counted_balance,
    difference_reason="",
    notes="",
    created_by=None,
) -> TreasuryDailyClosing:
    """إقفال يوم خزينة: يثبّت المتوقع من الأستاذ، يقارنه بالمعدود، ويرحّل الفرق."""
    account = (
        TreasuryAccount.objects.select_for_update(of=("self",))
        .select_related("account", "branch")
        .get(pk=treasury_account.pk)
    )
    if account.company_id != company.pk:
        raise ValueError("حساب الخزينة لا ينتمي إلى هذه الشركة.")
    if not account.is_active:
        raise ValueError(f"حساب الخزينة «{account.name}» غير نشط.")
    day = _require_date(closing_date, "تاريخ الإقفال")
    day = assert_not_future(day, label="تاريخ إقفال الخزينة", today=clock_today())
    counted = _q(_money(counted_balance))
    if counted < ZERO:
        raise ValueError("المبلغ المعدود لا يمكن أن يكون سالبًا.")
    if TreasuryDailyClosing.objects.filter(
        treasury_account=account, closing_date=day, status=TreasuryDailyClosing.Status.POSTED
    ).exists():
        raise ValueError(f"يوم {day} مقفول بالفعل لهذه الخزينة — اعكس الإقفال قبل إعادة إقفاله.")
    later = (
        TreasuryDailyClosing.objects.filter(
            treasury_account=account, status=TreasuryDailyClosing.Status.POSTED, closing_date__gt=day
        )
        .order_by("closing_date")
        .values_list("closing_date", flat=True)
        .first()
    )
    if later:
        raise ValueError(f"يوجد إقفال أحدث لهذه الخزينة بتاريخ {later} — الإقفال يتم بالترتيب من الأقدم إلى الأحدث.")

    preview = preview_treasury_day(company, account, day)
    expected = Decimal(preview["expected_balance"])
    difference = _q(counted - expected)
    reason = (difference_reason or "").strip()
    if difference != ZERO and not reason:
        raise ValueError(
            "الفرق بين المعدود والمتوقع يحتاج سببًا مكتوبًا قبل الإقفال — "
            "اكتب سبب العجز/الزيادة حتى يبقى موثّقًا لمن راجع الإقفال."
        )

    closing = TreasuryDailyClosing.objects.create(
        company=company,
        treasury_account=account,
        branch=account.branch,
        closing_date=day,
        status=TreasuryDailyClosing.Status.POSTED,
        opening_balance=Decimal(preview["opening_balance"]),
        receipts_total=Decimal(preview["receipts_total"]),
        payments_total=Decimal(preview["payments_total"]),
        transfers_in_total=Decimal(preview["transfers_in_total"]),
        transfers_out_total=Decimal(preview["transfers_out_total"]),
        fx_adjustments_total=Decimal(preview["fx_adjustments_total"]),
        other_adjustments=Decimal(preview["other_adjustments"]),
        expected_balance=expected,
        counted_balance=counted,
        difference=difference,
        difference_reason=reason,
        notes=(notes or "").strip(),
        created_by=created_by,
    )

    if difference != ZERO:
        shortage = -difference  # موجب = عجز
        # عجز أكبر من رصيد الحساب يجعله سالبًا: نقد عُدّ ناقصًا لا
        # يقابله رصيد في الدفاتر، فلا يُقبل بلا نقد حقيقي.
        if shortage > ZERO and account.current_balance + difference < ZERO:
            raise ValueError(
                f"عجز الإقفال ({shortage}) أكبر من رصيد الخزينة الحالي ({account.current_balance}) — "
                "صحّح حركات ما بعد تاريخ الإقفال أو اردد النقد ثم أعد الإقفال."
            )
        variance_account = cash_count_variance_account(company)
        if difference < ZERO:
            lines = [
                {"account": variance_account, "debit": shortage, "credit": ZERO},
                {"account": account.account, "debit": ZERO, "credit": shortage},
            ]
        else:
            lines = [
                {"account": account.account, "debit": difference, "credit": ZERO},
                {"account": variance_account, "debit": ZERO, "credit": difference},
            ]
        entry = post_journal(
            company=company,
            entry_date=day,
            description=f"إقفال يوم خزينة {account.name} — فرق {difference}",
            lines=lines,
            source_type="treasury_daily_closing",
            source_id=str(closing.pk),
            created_by=created_by,
            branch=account.branch,
        )
        closing.journal_entry = entry
        closing.save(update_fields=["journal_entry"])
        # الرصيد التشغيلي يتحرك مع القيد، وإلا ظهر فرق دائم في مطابقة
        # الخزينة مع الدليل (نفس منطق فروق إعادة التقييم).
        account.current_balance += difference
        account.save(update_fields=["current_balance"])

    log_action(
        user=created_by,
        company=company,
        action="close",
        resource_type="treasury_daily_closing",
        object_id=closing.pk,
        label=f"إقفال يوم {account.name} — {day}",
        details={
            "expected": str(expected),
            "counted": str(counted),
            "difference": str(difference),
            "reason": reason,
            "journal_entry": closing.journal_entry.number if closing.journal_entry_id else None,
        },
    )
    return closing


@transaction.atomic
def reverse_treasury_daily_closing(closing, *, reason="", created_by=None) -> TreasuryDailyClosing:
    """عكس إقفال يوم: يلغي قيد الفرق ويردّ الرصيد ويفتح اليوم من جديد."""
    locked = TreasuryDailyClosing.objects.select_for_update().select_related("treasury_account").get(pk=closing.pk)
    if locked.status != TreasuryDailyClosing.Status.POSTED:
        raise ValueError("الإقفال معكوس بالفعل.")
    # بند ١٤ (مسح الموديولات): عكس إقفال أقدم فوق إقفال أحدث مرحّل لنفس
    # الخزينة يفتح اليوم الأقدم والأحدث مقفول — فيُقبل حركة على يوم مسدود
    # ويختل رصيد الخزينة. العكس بترتيب عكسي: الأحدث أولًا.
    newer = (
        TreasuryDailyClosing.objects.filter(
            company=locked.company,
            treasury_account_id=locked.treasury_account_id,
            status=TreasuryDailyClosing.Status.POSTED,
            closing_date__gte=locked.closing_date,
        )
        .exclude(pk=locked.pk)
        .exists()
    )
    if newer:
        raise ValueError(f"يوجد إقفال أحدث مرحّل لنفس الخزينة بعد {locked.closing_date} — اعكس الإقفالات الأحدث أولًا.")
    reversal = None
    if locked.journal_entry_id:
        reversal = reverse_journal(locked.journal_entry, created_by=created_by)
        if reversal is not None:
            reversal.source_type = "treasury_daily_closing_reverse"
            reversal.source_id = str(locked.pk)
            reversal.save(update_fields=["source_type", "source_id"])
        # reverse_journal يردّ رصيد الخزينة للحركات المربوطة بحركة خزينة
        # فقط؛ قيد الإقفال ليس حركة، فيُردّ أثره هنا صراحةً.
        account = TreasuryAccount.objects.select_for_update().get(pk=locked.treasury_account_id)
        account.current_balance -= locked.difference
        account.save(update_fields=["current_balance"])
    locked.status = TreasuryDailyClosing.Status.REVERSED
    locked.reversal_entry = reversal
    locked.reversed_at = timezone.now()
    locked.reversal_reason = (reason or "").strip()
    locked.save(update_fields=["status", "reversal_entry", "reversed_at", "reversal_reason"])
    log_action(
        user=created_by,
        company=locked.company,
        action="reverse",
        resource_type="treasury_daily_closing",
        object_id=locked.pk,
        label=f"عكس إقفال {locked.treasury_account.name} — {locked.closing_date}",
        details={"reason": locked.reversal_reason, "difference": str(locked.difference)},
    )
    return locked
