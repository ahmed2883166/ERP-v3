"""خدمات الالتزامات النقدية المجدولة — إنشاء الالتزام ودفعه وعكسه والتخطيط.

قواعد (موثقة هنا لأنها أحكام، لا مجرد كود):
- إنشاء الالتزام لا يرحّل قيدًا: المبلغ مستحق أصلًا على حساب دائن
  قائم (2100 / 2120 / 2200 / 2000...)، والالتزام جدول تخطيط نقدي
  يحدد متى يُدفع وكم بقي منه.
- الدفعة ترحّل عبر حركة خزينة: الحساب المستحق مدين بقيمته
  الدفترية (المبلغ × سعر صرف تسجيل الالتزام)، والخزينة دائنة
  بالنقد الفعلي (المبلغ × سعر صرف لحظة الدفع)، والفرق بينهما
  فرق عملة محقق مستقل (خسارة مدين 5710 / ربح دائن 4710) —
  لا يُحمَّل على حساب الالتزام نفسه.
- الدفع الجزئي مسموح؛ الدفع الزائد عن المتبقي مرفوض.
- الحالة مشتقة من الدفعات المرحّلة؛ العكس بحركة خزينة مقابلة.
- تقرير التخطيط الشهري: التزامات كل شهر (بالأساسي) مقابل ما دُفع
  منها وما بقي، مع رصيد النقدية المتاح في الخزائن.
"""

import calendar
import datetime
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone

from audit.services import log_action
from core.permissions import treasury_branch_mismatch
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction

from .models import CashCommitment, CashCommitmentPayment, _base

ZERO = Decimal("0")


def _money(value) -> Decimal:
    """مبلغ من الطلب: غير الرقمي وNaN/Infinity يُرفضان، وحد منزلتين عشريتين.

    نسخة cheques/services.py هي الحارس: `Decimal(str(...))` على نص غير
    رقمي يرفع InvalidOperation (ليس ValueError)، وNaN يفجّر المقارنات،
    وInfinity يمر إلى القاعدة.
    """
    try:
        amount = Decimal(str(value).strip())
    except (InvalidOperation, TypeError, ValueError):
        raise ValidationError("المبلغ غير صحيح — أدخل رقمًا.") from None
    if not amount.is_finite():
        raise ValidationError("المبلغ غير صحيح — أدخل رقمًا.")
    if amount.as_tuple().exponent < -2:
        raise ValidationError("المبلغ بمنزلتين عشريتين على الأكثر.")
    return amount


def _validate_payable_account(company, account):
    if account is None:
        raise ValidationError("الحساب المستحق مطلوب.")
    if account.company_id != company.pk:
        raise ValidationError("الحساب المستحق لا يتبع الشركة.")
    if account.kind not in ("liability", "expense"):
        raise ValidationError(f"الحساب {account.code} ليس حسابًا مستحقًا — اختر حسابًا دائنًا (2xxx) أو حساب مصروف.")


def _validate_treasury_account(company, treasury_account):
    if treasury_account is None:
        raise ValidationError("حساب الخزينة مطلوب.")
    if treasury_account.company_id != company.pk:
        raise ValidationError("حساب الخزينة لا يتبع الشركة.")
    if not treasury_account.is_active:
        raise ValidationError("حساب الخزينة غير نشط.")


def _assert_treasury_branch(treasury_account, branch):
    """حساب خزينة فرع آخر خارج نطاق المستخدم — يُرفض قبل أي ترحيل.

    مسارات الدفع والعكس كلها تمرّ من هنا، فلا يبقى إجراء يفحص فرع
    الخزينة في الدفع وحده ثم يعكس من فرع آخر. ``branch=None`` تعني
    كل الفروع (مدير/branch:all)، والحساب بلا فرع يبقى داخل النطاق
    كما في قوائم كل الفروع.
    """
    if treasury_branch_mismatch(treasury_account, branch):
        raise ValidationError("حساب الخزينة تابع لفرع آخر خارج نطاقك.")


@transaction.atomic
def create_commitment(
    *,
    company,
    type,
    title,
    description="",
    amount,
    currency,
    exchange_rate=None,
    due_date,
    payable_account,
    created_by=None,
) -> CashCommitment:
    """إنشاء التزام نقدي مجدول — بلا قيد (جدول تخطيط فقط)."""
    amount = _money(amount)
    if amount <= 0:
        raise ValidationError("مبلغ الالتزام يجب أن يكون أكبر من صفر.")
    if not (title or "").strip():
        raise ValidationError("بيان الالتزام مطلوب.")
    if currency is None:
        raise ValidationError("عملة الالتزام مطلوبة.")
    if due_date is None:
        raise ValidationError("تاريخ الاستحقاق مطلوب.")
    _validate_payable_account(company, payable_account)
    if currency.pk == company.currency_id:
        rate = Decimal("1")
    else:
        if exchange_rate is None:
            raise ValidationError("سعر الصرف مطلوب للالتزام بعملة أجنبية — أدخله صراحةً.")
        rate = _money(exchange_rate)
        if rate <= 0:
            raise ValidationError("سعر الصرف يجب أن يكون أكبر من صفر.")
    commitment = CashCommitment.objects.create(
        company=company,
        type=type,
        title=str(title).strip(),
        description=str(description or "").strip(),
        amount=amount,
        currency=currency,
        exchange_rate=rate,
        due_date=due_date,
        payable_account=payable_account,
        created_by=created_by,
    )
    log_action(
        user=created_by,
        company=company,
        action="create",
        resource_type="cash_commitment",
        object_id=commitment.pk,
        label=commitment.title,
        details={"amount": str(amount), "currency": currency.code, "due_date": str(due_date)},
    )
    return commitment


@transaction.atomic
def cancel_commitment(commitment, *, reason="", user=None) -> CashCommitment:
    """إلغاء التزام نقدي مجدول لم يعد قائمًا — بلا قيد (لا حركة نقدية بعد).

    شروط: لا دفعات مرحّلة (عكسها أولًا)، وغير مسدد. السبب يُسجَّل في
    سجل التدقيق لأن إلغاء التزام يُخرج مبلغًا من خطة النقد.
    """
    locked = CashCommitment.objects.select_for_update().get(pk=commitment.pk)
    commitment.__dict__.update(locked.__dict__)
    if locked.status == CashCommitment.Status.CANCELLED:
        raise ValidationError("الالتزام ملغي بالفعل.")
    if locked.status == CashCommitment.Status.PAID:
        raise ValidationError("لا يمكن إلغاء التزام مسدد بالكامل.")
    if locked.paid_amount > 0:
        raise ValidationError("على الالتزام دفعات مرحّلة — اعكسها أولًا ثم ألغِ الالتزام.")
    locked.status = CashCommitment.Status.CANCELLED
    locked.save(update_fields=["status"])
    log_action(
        user=user,
        company=locked.company,
        action="cancel",
        resource_type="cash_commitment",
        object_id=locked.pk,
        label=locked.title,
        details={"amount": str(locked.amount), "currency": locked.currency.code, "reason": (reason or "").strip()},
    )
    return locked


@transaction.atomic
def pay_commitment(
    commitment, *, amount, treasury_account, payment_date=None, exchange_rate=None, created_by=None, branch=None
) -> CashCommitmentPayment:
    """دفعة (جزئية أو كاملة) من التزام — مدين المستحق / دائن الخزينة."""
    locked = CashCommitment.objects.select_for_update().get(pk=commitment.pk)
    if locked.status == CashCommitment.Status.PAID:
        raise ValidationError("هذا الالتزام مسدد بالكامل.")
    # التزام ملغي لم يعد قائمًا: دفعه كان يرحّل نقدية وقيدًا ويبقى «ملغيًا»،
    # فينفصل الدفتر عن حالة المستند. يُعاد فتحه أولًا إن كان الإلغاء خطأً.
    if locked.status == CashCommitment.Status.CANCELLED:
        raise ValidationError("هذا الالتزام ملغي — أعد فتحه قبل الدفع.")
    amount = _money(amount)
    if amount <= 0:
        raise ValidationError("مبلغ الدفعة يجب أن يكون أكبر من صفر.")
    # تاريخ دفع في المستقبل يُرحّل حركة خزينة لتاريخ لم يأتِ — نفس قاعدة
    # cheques وaccruals.
    if payment_date is not None:
        # الطلب يصل نصًا: يُطبَّع قبل المقارنة.
        if isinstance(payment_date, str):
            try:
                payment_date = datetime.date.fromisoformat(payment_date.strip()[:10])
            except ValueError:
                raise ValidationError("تاريخ الدفع غير صحيح.") from None
        elif not isinstance(payment_date, datetime.date):
            raise ValidationError("تاريخ الدفع غير صحيح.")
        if payment_date > timezone.localdate():
            raise ValidationError("تاريخ الدفع لا يمكن أن يكون في المستقبل.")
    remaining = locked.remaining_amount
    if amount > remaining:
        raise ValidationError(f"الدفعة ({amount}) تتجاوز المتبقي من الالتزام ({remaining}).")
    _validate_treasury_account(locked.company, treasury_account)
    _assert_treasury_branch(treasury_account, branch)
    if locked.currency_id == locked.company.currency_id:
        rate = Decimal("1")
    else:
        if exchange_rate is None:
            raise ValidationError("سعر الصرف لحظة الدفع مطلوب للالتزام بعملة أجنبية.")
        rate = _money(exchange_rate)
        if rate <= 0:
            raise ValidationError("سعر الصرف يجب أن يكون أكبر من صفر.")
    amount_base = _base(amount, rate)
    # القيمة الدفترية للجزء المسدد بسعر تسجيل الالتزام؛ عند إقفال
    # المتبقي كله تُسوّى فروق تقريب الدفعات الجزئية السابقة حتى
    # مجموع مدين المستحق = قيمة الالتزام الدفترية بالضبط.
    if amount == remaining:
        prior_carrying = sum(
            (_base(p.amount, locked.exchange_rate) for p in locked.payments.filter(status="POSTED")),
            ZERO,
        )
        carrying = locked.amount_base - prior_carrying
    else:
        carrying = _base(amount, locked.exchange_rate)
    fx_diff = amount_base - carrying
    counterpart_lines = [{"account": locked.payable_account, "debit": carrying, "credit": ZERO}]
    if fx_diff > 0:
        from accounting.services import get_or_create_account

        counterpart_lines.append(
            {"account": get_or_create_account(locked.company, "5710"), "debit": fx_diff, "credit": ZERO}
        )
    elif fx_diff < 0:
        from accounting.services import get_or_create_account

        counterpart_lines.append(
            {"account": get_or_create_account(locked.company, "4710"), "debit": ZERO, "credit": -fx_diff}
        )
    payment_date = payment_date or timezone.localdate()
    txn = post_treasury_transaction(
        company=locked.company,
        treasury_account=treasury_account,
        kind=TreasuryTransaction.Kind.PAYMENT,
        amount=amount_base,
        transaction_date=payment_date,
        description=f"دفعة التزام {locked.title} — {locked.get_type_display()}",
        counterpart_account=locked.payable_account,
        counterpart_lines=counterpart_lines,
        created_by=created_by,
    )
    payment = CashCommitmentPayment.objects.create(
        commitment=locked,
        company=locked.company,
        treasury_account=treasury_account,
        amount=amount,
        exchange_rate=rate,
        amount_base=amount_base,
        payment_date=payment_date,
        transaction=txn,
        created_by=created_by,
    )
    locked.refresh_status()
    locked.save(update_fields=["status"])
    log_action(
        user=created_by,
        company=locked.company,
        action="post",
        resource_type="cash_commitment_payment",
        object_id=payment.pk,
        label=f"دفعة {locked.title}",
        details={"amount": str(amount), "amount_base": str(amount_base)},
    )
    return payment


@transaction.atomic
def reverse_payment(payment_id, *, actor=None, branch=None) -> CashCommitmentPayment:
    """عكس دفعة التزام: حركة خزينة مقابلة (قبض) تعيد المبلغ للخزينة."""
    payment = (
        CashCommitmentPayment.objects.select_for_update(of=("self",))
        .select_related("commitment", "company", "transaction", "transaction__journal_entry")
        .get(pk=payment_id)
    )
    if payment.status != CashCommitmentPayment.Status.POSTED:
        raise ValidationError("هذه الدفعة معكوسة بالفعل.")
    txn = payment.transaction
    if txn is None or txn.journal_entry is None:
        raise ValidationError("الدفعة بلا حركة خزينة مرحّلة؛ راجع المستندات.")
    from accounting.models import JournalEntry

    if txn.journal_entry.status != JournalEntry.Status.POSTED:
        raise ValidationError("قيد الدفعة ليس مرحّلًا؛ راجع المستندات.")
    # نطاق الفرع: الدفع يفحص فرع حساب الخزينة، والعكس يعيد المبلغ
    # إلى الخزينة نفسها — فيخضع لنفس الفحص.
    _assert_treasury_branch(txn.treasury_account, branch)
    # عكس مرآة لأسطر القيد الأصلي غير الخزينة (المستحق بقيمته
    # الدفترية وفرق العملة المحقق) لا تحميل كامل النقد على المستحق.
    counterpart_lines = [
        {"account": line.account, "debit": line.credit, "credit": line.debit}
        for line in txn.journal_entry.lines.select_related("account")
        if line.account_id != txn.treasury_account.account_id
    ]
    reversal_txn = post_treasury_transaction(
        company=payment.company,
        treasury_account=txn.treasury_account,
        kind=TreasuryTransaction.Kind.RECEIPT,
        amount=txn.amount,
        transaction_date=timezone.localdate(),
        description=f"عكس دفعة التزام {payment.commitment.title}",
        counterpart_account=payment.commitment.payable_account,
        counterpart_lines=counterpart_lines or None,
        created_by=actor,
    )
    payment.status = CashCommitmentPayment.Status.REVERSED
    payment.reversal_transaction = reversal_txn
    payment.save(update_fields=["status", "reversal_transaction"])
    commitment = CashCommitment.objects.select_for_update().get(pk=payment.commitment_id)
    commitment.refresh_status()
    commitment.save(update_fields=["status"])
    log_action(
        user=actor,
        company=payment.company,
        action="reverse",
        resource_type="cash_commitment_payment",
        object_id=payment.pk,
        label=f"دفعة {payment.commitment.title}",
    )
    return payment


def monthly_planning(company, year=None, branch=None):
    """تقرير التخطيط النقدي الشهري لسنة: التزامات كل شهر مقابل ما دُفع.

    كل شهر: مستحق (بالأساسي) + مدفوع (بالأساسي، مقابل التزامات
    مستحقة في ذلك الشهر) + متبقٍ. مع إجمالي السنة والمتأخر
    (مستحق قبل السنة ولم يُسدَّد) ورصيد النقدية المتاح في الخزائن.
    """
    today = timezone.localdate()
    try:
        year = int(year or today.year)
    except (TypeError, ValueError):
        raise ValidationError("السنة غير صحيحة.") from None
    if year < 1900 or year > 2999:
        raise ValidationError("السنة خارج النطاق المسموح.")
    months = []
    for month in range(1, 13):
        start = datetime.date(year, month, 1)
        end = datetime.date(year, month, calendar.monthrange(year, month)[1])
        # الملغي خارج الخطة: التزام أُلغي لا يُخطَّط لدفعه.
        due_qs = CashCommitment.objects.filter(company=company, due_date__gte=start, due_date__lte=end).exclude(
            status=CashCommitment.Status.CANCELLED
        )
        due_base = ZERO
        paid_base = ZERO
        remaining_base = ZERO
        for c in due_qs:
            due_base += c.amount_base
            paid_base += c.paid_base
            remaining_base += c.remaining_base
        months.append(
            {
                "month": month,
                "label_ar": f"{month:02d}/{year}",
                "due_base": due_base,
                "paid_base": paid_base,
                "remaining_base": remaining_base,
                "commitments_count": due_qs.count(),
            }
        )
    # المتأخر: التزامات مستحقة قبل بداية السنة ولم تُسدَّد بالكامل.
    overdue_qs = CashCommitment.objects.filter(
        company=company,
        due_date__lt=datetime.date(year, 1, 1),
        status__in=(CashCommitment.Status.OPEN, CashCommitment.Status.PARTIALLY_PAID),
    )
    overdue_base = sum((c.remaining_base for c in overdue_qs), ZERO)
    # رصيد النقدية المتاح: مجموع أرصدة الصناديق والبنوك النشطة معًا،
    # مقيّدًا بفرع المستخدم — التقرير كان يعرض سيولة الشركة كلها لمستخدم
    # فرع، بينما شاشات الخزينة نفسها مفلترة بالفرع. صاحب «كل الفروع»
    # (branch=None) يرى الشركة كلها.
    cash_qs = TreasuryAccount.objects.filter(
        company=company, is_active=True, kind__in=(TreasuryAccount.Kind.CASH, TreasuryAccount.Kind.BANK)
    )
    if branch is not None:
        cash_qs = cash_qs.filter(Q(branch=branch) | Q(branch__isnull=True))
    cash_available = cash_qs.aggregate(total=Sum("current_balance"))["total"] or ZERO
    total_due = sum((m["due_base"] for m in months), ZERO)
    total_paid = sum((m["paid_base"] for m in months), ZERO)
    total_remaining = sum((m["remaining_base"] for m in months), ZERO)
    return {
        "year": year,
        "as_of": str(today),
        "currency": company.currency.code,
        "cash_available": cash_available,
        "overdue_before_year_base": overdue_base,
        "overdue_count": overdue_qs.count(),
        "totals": {
            "due_base": total_due,
            "paid_base": total_paid,
            "remaining_base": total_remaining,
        },
        "months": months,
    }
