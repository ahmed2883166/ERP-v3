"""خدمات المصروفات المستحقة والمقدمة — كل حركة بقيد مرحّل.

- الاستحقاق: مدين المصروف / دائن 2120. الدفع: مدين 2120 / دائن الخزينة
  (عبر حركة خزينة)، ويرفض ما تجاوز المتبقي؛ جزئي مسموح.
- المقدم: مدين 1300 / دائن الخزينة (عبر حركة خزينة). الاستهلاك الشهري
  قسط ثابت: مدين المصروف / دائن 1300، والشهر الأخير يأخذ باقي القروش.
  يُرفض استهلاك الشهر نفسه مرتين، ويُرفض أي مبلغ فوق المتبقي.
- العكس كله بقيود عكسية: قيد الاستحقاق يُعكس بـ reverse_journal،
  وحركات الخزينة تُعكس بحركة مقابلة (كما في تسويات التزامات المرتبات).
"""

import calendar
import hashlib
from calendar import monthrange
import logging
import traceback
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q

from accounting.models import JournalEntry
from accounting.services import (
    accounting_settings,
    post_journal,
    resolve_tree_account,
    reverse_journal,
    vat_account,
)
from audit.services import log_action
from core.clock import today as clock_today
from core.models import Period
from core.permissions import treasury_branch_mismatch
from treasury.models import TreasuryTransaction
from treasury.services import post_treasury_transaction

from core.dates_ar import fmt_date_ar
from .models import (
    Accrual,
    AccrualInstallment,
    AccrualPayment,
    AccrualPaymentAllocation,
    Amortization,
    Prepayment,
)

ZERO = Decimal("0")
CENT = Decimal("0.01")

logger = logging.getLogger(__name__)


ACCRUED_EXPENSE_ROOT = "2120"
PREPAID_ROOT = "1300"


def _money(value) -> Decimal:
    """مبلغ من الطلب → Decimal: غير الرقمي وNaN/Infinity يُرفضان برسالة عربية.

    `Decimal(str(...))` على نص غير رقمي يرفع InvalidOperation (ليس
    ValueError)، وNaN يفجّر أي مقارنة، وInfinity يمر إلى القاعدة — نسخة
    cheques/services.py هي الحارس، وهذه نفسها مع حد منزلتين عشريتين بدل
    تقريب صامت.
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


def _idempotency_digest(parts) -> str:
    """بصمة sha256 لحقول الطلب — تُقارن في replay فتميّز إعادة الإرسال عن طلب آخر."""
    payload = "|".join(str(part) for part in parts)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _hash_pk(value):
    return getattr(value, "pk", value) or ""


def _hash_date(value):
    """تاريخ للبصمة: كائن أو نص ISO، والفارغ يبقى فارغًا (لا يُفترض اليوم)."""
    if value in (None, ""):
        return ""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value).strip()[:10]


def accrual_idempotency_payload_hash(
    *, branch, expense_account, ledger_account, cost_center, amount, description, due_date, record_date
) -> str:
    """بصمة الحقول المؤثرة في تسجيل الاستحقاق (نمط CustomerReceipt)."""
    return _idempotency_digest(
        [
            "accrual",
            _hash_pk(branch),
            _hash_pk(expense_account),
            _hash_pk(ledger_account),
            _hash_pk(cost_center),
            _money(amount),
            (description or "").strip(),
            _hash_date(due_date),
            _hash_date(record_date),
        ]
    )


def accrual_payment_idempotency_payload_hash(*, accrual, treasury_account, amount, payment_date) -> str:
    """بصمة الحقول المؤثرة في دفعة الاستحقاق."""
    return _idempotency_digest(
        [
            "accrual_payment",
            _hash_pk(accrual),
            _hash_pk(treasury_account),
            _money(amount),
            _hash_date(payment_date),
        ]
    )


def _as_date(value, label):
    """تاريخ كائنًا أو نصًا ISO — غير ذلك خطأ عربي واضح (لا 500)."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str) and value.strip():
        try:
            return date.fromisoformat(value.strip()[:10])
        except ValueError:
            pass
    raise ValidationError(f"{label} غير صحيح.")


def _validate_treasury_account(company, treasury_account):
    if treasury_account is None:
        raise ValidationError("حساب الخزينة مطلوب.")
    if treasury_account.company_id != company.pk:
        raise ValidationError("حساب الخزينة لا يتبع الشركة.")
    if not treasury_account.is_active:
        raise ValidationError("حساب الخزينة غير نشط.")


def _assert_treasury_branch(treasury_account, branch):
    """حساب خزينة فرع آخر خارج نطاق المستخدم — يُرفض قبل أي ترحيل.

    مصدر الحقيقة لمنع الفرع في هذا الموديول: مسارات الاستحقاق
    والمقدم كلها تمرّ من هنا، فلا يبقى إجراء واحد (دفع، عكس دفعة،
    عكس مقدم، استهلاك قسط، عكس قسط) بلا فحص فرع. ``branch=None``
    تعني كل الفروع (مدير/branch:all)، والحساب بلا فرع يبقى داخل
    النطاق كما في قوائم كل الفروع.
    """
    if treasury_branch_mismatch(treasury_account, branch):
        raise ValidationError("حساب الخزينة تابع لفرع آخر خارج نطاقك.")


def _validate_expense_account(company, account):
    if account is None:
        raise ValidationError("حساب المصروف مطلوب.")
    if account.company_id != company.pk:
        raise ValidationError("حساب المصروف لا يتبع الشركة.")
    if account.kind != "expense":
        raise ValidationError(f"الحساب {account.code} ليس حساب مصروف — اختر حساب مصروفات (6xxx).")


def _date_is_in_open_period(company, day) -> bool:
    """هل يغطي التاريخَ فترة مفتوحة فعلًا؟

    بلا أي فترات للشركة لا يوجد قفل فترات أصلًا (نفس اتفاق
    ``_check_period_open`` في المحاسبة). وإن غطّت التاريخ فترة
    مقفلة أو سنة مقفلة فهو غير مفتوح حتى لو تداخلت معه فترة أخرى.
    """
    periods = list(
        Period.objects.filter(
            fiscal_year__company=company,
            start_date__lte=day,
            end_date__gte=day,
        ).select_related("fiscal_year")
    )
    if not periods:
        return not Period.objects.filter(fiscal_year__company=company).exists()
    return all(not period.is_closed and not period.fiscal_year.is_closed for period in periods)


def _first_open_date_after(company, day):
    """أول يوم في أول فترة مفتوحة تبدأ في ``day`` أو بعده — أو None.

    يُستخدم لترحيل تصحيح شهر مقفل (قسط عُكس بعد نهاية شهره) في فترة
    مفتوحة لاحقة بدل تركه معلقًا بلا مخرج.
    """
    candidates = (
        Period.objects.filter(
            fiscal_year__company=company,
            is_closed=False,
            fiscal_year__is_closed=False,
            start_date__gte=day,
        )
        .order_by("start_date", "id")
        .values_list("start_date", flat=True)
    )
    for candidate in candidates:
        if _date_is_in_open_period(company, candidate):
            return candidate
    return None


def _reversal_entry_date(entry, reversal_date=None, entry_date=None):
    """تاريخ قيد عكس استحقاق/استهلاك وفق سياسة الفترات المقفلة.

    - تاريخ صريح: يُستخدم كما هو بعد التحقق أنه لا يسبق القيد
      الأصلي وأنه داخل فترة مفتوحة؛ لا يُزاح صامتًا لفترة أخرى.
    - بلا تاريخ صريح: **يوم العكس الفعلي** (أو تاريخ القيد الأصلي لو كان
      لاحقًا)، ما دام داخل فترة مفتوحة — نفس سياسة ``reverse_journal``
      (L-003). تاريخ القيد الأصلي كان يُعيد كتابة فترة سابقة مفتوحة
      ويجعلها صافية صفرًا كأن الحركة لم تقع.
    - فترة الأصل مقفلة: أول يوم في أول فترة مفتوحة تبدأ بعد
      تاريخ الأصل، حتى يبقى أثر الفترة المقفلة كما أُقفل ويظهر
      التصحيح في الفترة المفتوحة التالية.
    - لا فترة مفتوحة لاحقة: رفض عربي واضح بلا أي ترحيل.
    """
    explicit = reversal_date if reversal_date not in (None, "") else entry_date
    if explicit not in (None, ""):
        parsed = _as_date(explicit, "تاريخ العكس")
        if parsed < entry.entry_date:
            raise ValidationError(
                f"تاريخ العكس ({fmt_date_ar(parsed)}) لا يمكن أن يسبق تاريخ القيد الأصلي ({fmt_date_ar(entry.entry_date)})."
            )
        if not _date_is_in_open_period(entry.company, parsed):
            raise ValidationError(
                f"تاريخ العكس ({parsed}) داخل فترة مقفلة أو لا تغطيه فترة مفتوحة — اختر تاريخًا داخل فترة مفتوحة."
            )
        return parsed

    # بلا تاريخ صريح: **يوم العكس الفعلي**، لا تاريخ القيد الأصلي (L-003) —
    # نفس سياسة reverse_journal في المحاسبة. تأريخ العكس بتاريخ الأصل كان
    # يعيد كتابة فترة سابقة ما زالت مفتوحة ويجعلها صافية صفرًا كأن الحركة لم
    # تقع، بينما تقارير المستندات تعرضها مفتوحة. الأصل يبقى في فترته والعكس
    # يقع في فترة العكس. وإن كانت فترة اليوم مقفلة (أو غير مغطاة) يُرحَّل
    # العكس في أول يوم من أول فترة مفتوحة تبدأ بعده.
    # مصدر «النهاردة» الواحد (core/clock) فيحترم TEST_TODAY.
    today = clock_today()
    preferred = max(today, entry.entry_date)
    if _date_is_in_open_period(entry.company, preferred):
        return preferred

    candidates = (
        Period.objects.filter(
            fiscal_year__company=entry.company,
            is_closed=False,
            fiscal_year__is_closed=False,
            start_date__gte=preferred,
        )
        .order_by("start_date", "id")
        .values_list("start_date", flat=True)
    )
    for candidate in candidates:
        if _date_is_in_open_period(entry.company, candidate):
            return candidate
    raise ValidationError(
        "لا يمكن ترحيل قيد العكس: فترة اليوم مقفلة (أو غير مغطاة بفترة مفتوحة) "
        "ولا توجد فترة مفتوحة لاحقة — أنشئ أو افتح فترة لاحقة أولًا، أو مرّر تاريخ عكس داخل فترة مفتوحة."
    )


# ------------------------------------------------------------------ مستحق
@transaction.atomic
def _accrual_ledger_account(company, chosen=None):
    """حساب الالتزام الذي يُقيَّد عليه الاستحقاق.

    المختار صراحةً داخل شجرة 2120، وإلا حساب «المصروفات المستحقة» من
    شاشة ربط الحسابات المحاسبية إن كان مضبوطًا (كان الحقل موجودًا
    ومُهمَلًا)، وإلا جذر الشجرة 2120.
    """
    if chosen is not None:
        return resolve_tree_account(company, ACCRUED_EXPENSE_ROOT, chosen, label="المستحق: ")
    settings_row = accounting_settings(company)
    if settings_row is not None and settings_row.accrued_expense_account_id:
        return settings_row.accrued_expense_account
    return resolve_tree_account(company, ACCRUED_EXPENSE_ROOT, None)


def _prepayment_ledger_account(company, chosen=None):
    """حساب الأصل الذي يُقيَّد عليه المصروف المقدم (شجرة 1300)."""
    return resolve_tree_account(company, PREPAID_ROOT, chosen, label="المقدم: ")


def record_accrual(
    *,
    company,
    expense_account,
    amount,
    description,
    due_date,
    record_date,
    created_by=None,
    branch=None,
    ledger_account=None,
    cost_center=None,
    idempotency_key="",
    idempotency_payload_hash="",
) -> Accrual:
    """تسجيل مصروف مستحق: مدين المصروف / دائن 2120.

    تاريخ التسجيل يخضع لقاعدة الفترات نفسها التي يحكم بها العكس:
    لا تسجيل في تاريخ لا تغطيه فترة مفتوحة، فلا ينشأ استحقاق
    يتعذّر عكسه من الموديول لاحقًا (AC-01).
    """
    amount = _money(amount)
    if amount <= 0:
        raise ValidationError("مبلغ الاستحقاق يجب أن يكون أكبر من صفر.")
    if not description or not str(description).strip():
        raise ValidationError("بيان الاستحقاق مطلوب.")
    _validate_expense_account(company, expense_account)
    record_date = _as_date(record_date, "تاريخ تسجيل الاستحقاق")
    # تاريخ تسجيل مستقبلي يُرحّل مصروفًا لم يقع: قيد بتاريخ لم يأتِ بعد،
    # ويظهر في أعمار الديون وتنبيهات التأخر قبل أوانه (نفس قاعدة الفواتير).
    if record_date > clock_today():
        raise ValidationError("تاريخ تسجيل الاستحقاق لا يمكن أن يكون في المستقبل.")
    if not _date_is_in_open_period(company, record_date):
        raise ValidationError(
            f"تاريخ تسجيل الاستحقاق ({fmt_date_ar(record_date)}) خارج فترة محاسبية مفتوحة — سجّل الاستحقاق بتاريخ تغطيه فترة مفتوحة."
        )
    # استحقاق يستحق قبل تاريخ تسجيله خطأ إدخال: يفسد أعمار الديون
    # وتنبيهات التأخر من أول يوم (AC-04).
    due_date = _as_date(due_date, "تاريخ استحقاق المصروف المستحق")
    if due_date < record_date:
        raise ValidationError(
            f"تاريخ الاستحقاق ({fmt_date_ar(due_date)}) لا يمكن أن يسبق تاريخ التسجيل ({fmt_date_ar(record_date)})."
        )
    # عكس استحقاق سابق في الشهر نفسه بقيد مؤرخ في فترة لاحقة ثم إعادة ترحيل
    # البديل في الشهر الأصلي يضاعف أثر السنة الأصلية: الأصل يبقى فيها والعكس
    # يقع في سنة أخرى، فتظهر السنة الأصلية مصروفًا مضاعفًا والعكس معلّقًا في
    # السنة التالية (AST-11). لا يُسمح بالمسار المزدوج صامتًا.
    month_start = record_date.replace(day=1)
    later_reversal = (
        JournalEntry.objects.filter(
            company=company,
            reversal_of__isnull=False,
            # أصول-11: الحارس على عكس مستحق وحده — عكس فاتورة في الشهر
            # نفسه كان يرفض تسجيل مستحق مشروع رفضًا كاذبًا.
            reversal_of__source_type="accrual",
            reversal_of__entry_date__gte=month_start,
            reversal_of__entry_date__lte=record_date,
            entry_date__gt=record_date,
            status=JournalEntry.Status.POSTED,
        )
        .order_by("entry_date")
        .first()
    )
    if later_reversal is not None:
        raise ValidationError(
            "سبق عكس استحقاق في هذا الشهر بقيد مؤرخ في فترة لاحقة "
            f"({fmt_date_ar(later_reversal.entry_date)}) — إعادة الترحيل الآن تضاعف مصروف الشهر في سنته الأصلية. "
            "اعكس الاستحقاق القديم بتاريخه الأصلي، أو سجّل البديل بتاريخ قيد العكس."
        )
    liability_account = _accrual_ledger_account(company, ledger_account)
    journal = post_journal(
        company=company,
        entry_date=record_date,
        description=f"مصروف مستحق: {description}",
        lines=[
            # مركز التكلفة على سطر المصروف وحده — الالتزام ليس بُعدًا تحليليًا.
            {"account": expense_account, "debit": amount, "credit": ZERO, "cost_center": cost_center},
            {"account": liability_account, "debit": ZERO, "credit": amount},
        ],
        source_type="accrual",
        created_by=created_by,
        branch=branch,
    )
    accrual = Accrual.objects.create(
        company=company,
        branch=branch,
        description=str(description).strip(),
        expense_account=expense_account,
        ledger_account=liability_account,
        amount=amount,
        due_date=due_date,
        record_date=record_date,
        record_journal=journal,
        cost_center=cost_center,
        created_by=created_by,
        idempotency_key=(idempotency_key or "").strip(),
        idempotency_payload_hash=idempotency_payload_hash or "",
    )
    log_action(
        user=created_by,
        company=company,
        action="create",
        resource_type="accrual",
        object_id=accrual.pk,
        label=str(description).strip(),
        details={"amount": str(amount)},
    )
    return accrual


@transaction.atomic
def pay_accrual(
    accrual,
    *,
    treasury_account,
    amount,
    payment_date,
    created_by=None,
    branch=None,
    idempotency_key="",
    idempotency_payload_hash="",
) -> AccrualPayment:
    """دفع (جزئي أو كامل) من مصروف مستحق: مدين 2120 / دائن الخزينة."""
    locked = Accrual.objects.select_for_update().get(pk=accrual.pk)
    if locked.status in (Accrual.Status.PAID, Accrual.Status.REVERSED):
        raise ValidationError("لا يمكن الدفع من استحقاق مسدد بالكامل أو معكوس.")
    amount = _money(amount)
    if amount <= 0:
        raise ValidationError("مبلغ الدفع يجب أن يكون أكبر من صفر.")
    # تاريخ دفع في المستقبل يُرحّل حركة خزينة لتاريخ لم يأتِ (نفس قاعدة
    # cheques): الفترة قد تكون مفتوحة، فلا شيء يمنعه غير هذا الفحص.
    # الطلب يصل نصًا أو تاريخًا، فيُطبَّع قبل المقارنة.
    payment_date = _as_date(payment_date, "تاريخ الدفع")
    if payment_date > clock_today():
        raise ValidationError("تاريخ الدفع لا يمكن أن يكون في المستقبل.")
    # دفع قبل تسجيل الاستحقاق يسبق الحركة التي أنشأته: الخزينة تخرج قبل
    # أن يُثبت الالتزام، ويصير رصيد 2120 مدينًا في تاريخ الدفع.
    if payment_date < locked.record_date:
        raise ValidationError(
            f"تاريخ الدفع ({fmt_date_ar(payment_date)}) لا يمكن أن يسبق تاريخ تسجيل الاستحقاق ({fmt_date_ar(locked.record_date)})."
        )
    _validate_treasury_account(locked.company, treasury_account)
    _assert_treasury_branch(treasury_account, branch)
    remaining = locked.remaining_balance
    if amount > remaining:
        raise ValidationError(f"مبلغ الدفع ({amount}) يتجاوز المتبقي من الاستحقاق ({remaining}).")
    txn = post_treasury_transaction(
        company=locked.company,
        treasury_account=treasury_account,
        kind=TreasuryTransaction.Kind.PAYMENT,
        amount=amount,
        transaction_date=payment_date,
        description=f"دفع من مصروف مستحق: {locked.description}",
        counterpart_account=_accrual_ledger_account(locked.company, locked.ledger_account),
        created_by=created_by,
    )
    payment = AccrualPayment.objects.create(
        accrual=locked,
        company=locked.company,
        treasury_account=treasury_account,
        amount=amount,
        payment_date=payment_date,
        transaction=txn,
        created_by=created_by,
        idempotency_key=(idempotency_key or "").strip(),
        idempotency_payload_hash=idempotency_payload_hash or "",
    )
    _allocate_payment_to_installments(payment)
    locked.status = Accrual.Status.PAID if amount == remaining else Accrual.Status.PARTIALLY_PAID
    locked.save(update_fields=["status"])
    log_action(
        user=created_by,
        company=locked.company,
        action="post",
        resource_type="accrual_payment",
        object_id=payment.pk,
        label=locked.description,
        details={"amount": str(amount)},
    )
    return payment


@transaction.atomic
def reverse_accrual_payment(payment_id, *, actor=None, branch=None) -> AccrualPayment:
    """عكس دفعة استحقاق: حركة خزينة مقابلة (قبض) تعيد المبلغ للالتزام.

    تاريخ حركة العكس يتبع سياسة عكس الاستحقاق نفسها
    (``_reversal_entry_date``): تاريخ الدفعة الأصلي إن كانت فترته
    مفتوحة، وإلا أول يوم في أول فترة مفتوحة لاحقة.
    """
    payment = (
        AccrualPayment.objects.select_for_update(of=("self",))
        .select_related("accrual", "company", "transaction", "transaction__journal_entry")
        .get(pk=payment_id)
    )
    if payment.status != AccrualPayment.Status.POSTED:
        raise ValidationError("هذه الدفعة معكوسة بالفعل.")
    txn = payment.transaction
    if txn is None or txn.journal_entry is None:
        raise ValidationError("الدفعة بلا حركة خزينة مرحّلة؛ راجع المستندات.")
    if txn.journal_entry.status != JournalEntry.Status.POSTED:
        raise ValidationError("قيد الدفعة ليس مرحّلًا؛ راجع المستندات.")
    # نطاق الفرع هنا لا في الواجهة وحدها: عكس الدفعة يعيد المبلغ
    # إلى خزينة الدفعة نفسها، فمستخدم محدود بفرع لا يعكس دفعة
    # صُرفت من خزينة فرع آخر.
    _assert_treasury_branch(txn.treasury_account, branch)
    accrual = Accrual.objects.select_for_update().get(pk=payment.accrual_id)
    counter = post_treasury_transaction(
        company=payment.company,
        treasury_account=txn.treasury_account,
        kind=TreasuryTransaction.Kind.RECEIPT,
        amount=txn.amount,
        transaction_date=_reversal_entry_date(txn.journal_entry),
        description=f"عكس دفعة من مصروف مستحق: {accrual.description}",
        counterpart_account=_accrual_ledger_account(payment.company, accrual.ledger_account),
        created_by=actor,
    )
    payment.status = AccrualPayment.Status.REVERSED
    payment.reversal_transaction = counter
    payment.save(update_fields=["status", "reversal_transaction"])
    if accrual.status != Accrual.Status.REVERSED:
        paid = accrual.paid_amount
        accrual.status = (
            Accrual.Status.PAID
            if paid == accrual.amount
            else Accrual.Status.PARTIALLY_PAID
            if paid > 0
            else Accrual.Status.OPEN
        )
        accrual.save(update_fields=["status"])
    log_action(
        user=actor,
        company=accrual.company,
        action="reverse",
        resource_type="accrual_payment",
        object_id=payment.pk,
        label=accrual.description,
    )
    return payment


@transaction.atomic
def reverse_accrual(accrual_id, *, actor=None, reversal_date=None, entry_date=None) -> Accrual:
    """عكس تسجيل استحقاق بلا دفعات مرحّلة: عكس قيد التسجيل.

    إن كانت فترة قيد التسجيل مقفلة رُحّل العكس في أول فترة مفتوحة
    لاحقة (أو ``reversal_date`` الصريح داخل فترة مفتوحة).
    """
    accrual = Accrual.objects.select_for_update().get(pk=accrual_id)
    if accrual.status == Accrual.Status.REVERSED:
        raise ValidationError("هذا الاستحقاق معكوس بالفعل.")
    if accrual.payments.filter(status=AccrualPayment.Status.POSTED).exists():
        raise ValidationError("للاستحقاق دفعات مرحّلة — اعكس الدفعات أولًا قبل عكس التسجيل.")
    if accrual.record_journal is None:
        raise ValidationError("الاستحقاق بلا قيد تسجيل؛ راجع المستندات.")
    if accrual.record_journal.status != JournalEntry.Status.POSTED:
        raise ValidationError("قيد تسجيل الاستحقاق ليس مرحّلًا؛ راجع المستندات.")
    reversal_entry_date = _reversal_entry_date(
        accrual.record_journal, reversal_date=reversal_date, entry_date=entry_date
    )
    reverse_journal(accrual.record_journal, created_by=actor, entry_date=reversal_entry_date)
    accrual.status = Accrual.Status.REVERSED
    accrual.save(update_fields=["status"])
    log_action(
        user=actor,
        company=accrual.company,
        action="reverse",
        resource_type="accrual",
        object_id=accrual.pk,
        label=accrual.description,
        details={"reversal_date": str(reversal_entry_date)},
    )
    return accrual


# ------------------------------------------------------------------ مقدم
@transaction.atomic
def record_prepayment(
    *,
    company,
    expense_account,
    total_amount,
    months,
    start_month,
    description,
    treasury_account,
    record_date,
    created_by=None,
    branch=None,
    ledger_account=None,
    supplier=None,
    currency=None,
    proration_start_date=None,
    idempotency_key="",
    cost_center=None,
    tax_amount=0,
    tax_account=None,
) -> Prepayment:
    """تسجيل مصروف مقدم: مدين 1300 / دائن الخزينة (عبر حركة صرف)."""
    total = _money(total_amount)
    if total <= 0:
        raise ValidationError("إجمالي المصروف المقدم يجب أن يكون أكبر من صفر.")
    try:
        months = int(months)
    except (TypeError, ValueError) as exc:
        raise ValidationError("عدد الشهور غير صحيح.") from exc
    if months < 1 or months > 120:
        raise ValidationError("عدد الشهور يجب أن يكون بين 1 و 120.")
    _validate_expense_account(company, expense_account)
    if supplier is not None and getattr(supplier, "company_id", None) != company.pk:
        raise ValidationError("المورّد لا ينتمي إلى هذه الشركة.")
    # عملة غير عملة الشركة تحتاج سعر تحويل يُمرَّر للدفتر؛ ومسار الخزينة لا
    # يحمل عملة ولا سعرًا، فالقيد كان يُرحَّل بالرقم كما هو (12,000 دولار
    # تصبح 12,000 جنيهًا). رفض صريح أفضل من رقم غلط في الأستاذ.
    if currency is not None and currency.pk != company.currency_id:
        raise ValidationError(
            "المصروف المقدم بعملة غير عملة الشركة يحتاج سعر تحويل — غير مدعوم بعد. "
            "سجّله بعملة الشركة، أو انتظر دعم تحويل العملات."
        )
    if proration_start_date is not None:
        proration_start_date = _as_date(proration_start_date, "تاريخ بداية التناسب")
        month_start = _as_date(start_month, "شهر البداية").replace(day=1)
        month_end = month_start.replace(day=monthrange(month_start.year, month_start.month)[1])
        if not (month_start <= proration_start_date <= month_end):
            raise ValidationError("تاريخ بداية التناسب يجب أن يكون داخل شهر البداية.")
    _validate_treasury_account(company, treasury_account)
    _assert_treasury_branch(treasury_account, branch)
    if not description or not str(description).strip():
        raise ValidationError("بيان المصروف المقدم مطلوب.")
    if start_month is None or (isinstance(start_month, str) and not start_month.strip()):
        raise ValidationError("تاريخ بداية المصروف المقدم مطلوب.")
    start = _as_date(start_month, "تاريخ بداية المصروف المقدم").replace(day=1)
    if record_date is None or (isinstance(record_date, str) and not record_date.strip()):
        raise ValidationError("تاريخ تسجيل المصروف المقدم مطلوب.")
    record_date = _as_date(record_date, "تاريخ تسجيل المصروف المقدم")
    # لا استهلاك قبل شهر التسجيل/الدفع: بداية الجدول لا تسبق شهر record_date
    # (نفس الشهر مسموح ولو كان يوم البداية قبل يوم الدفع).
    if start < record_date.replace(day=1):
        raise ValidationError(
            f"شهر بداية المصروف المقدم ({start:%Y-%m}) قبل شهر تاريخ التسجيل "
            f"({record_date:%Y-%m}) — لا يمكن استهلاك مصروف مقدم قبل شهر تسجيله."
        )
    # ضريبة المدخلات (M-007): المدفوع للمورّد = الصافي + الضريبة، والضريبة
    # تُقيَّد على حساب الضريبة (مدين) لا على حساب الأصل المقدم — وإلا رُسمِلت
    # ضريبة قابلة للخصم على 1300 واستُهلكت شهريًا كمصروف.
    tax = _money(tax_amount or 0)
    if tax < 0:
        raise ValidationError("ضريبة المصروف المقدم لا يمكن أن تكون سالبة.")
    if tax > 0:
        if tax_account is None:
            # الربط أولًا: شركة ربطت ضريبتها على حساب آخر لا تُقيَّد
            # ضريبة مقدمها على ٢١٠٠ فتضيع من إقرارها.
            tax_account = vat_account(company)
        elif tax_account.company_id != company.pk:
            raise ValidationError("حساب الضريبة لا يتبع الشركة.")
    paid_total = total + tax
    txn = post_treasury_transaction(
        company=company,
        treasury_account=treasury_account,
        kind=TreasuryTransaction.Kind.PAYMENT,
        amount=paid_total,
        transaction_date=record_date,
        description=f"مصروف مقدم: {description} ({months} شهر)",
        # الصافي على حساب الأصل المقدم، والضريبة على حساب الضريبة (M-007).
        counterpart_lines=(
            [
                {"account": _prepayment_ledger_account(company, ledger_account), "debit": total, "credit": ZERO},
                {"account": tax_account, "debit": tax, "credit": ZERO},
            ]
            if tax > 0
            else None
        ),
        counterpart_account=(None if tax > 0 else _prepayment_ledger_account(company, ledger_account)),
        cost_center=cost_center,
        created_by=created_by,
    )
    # فرع المقدمة: الفرع المُمرَّر، وإلا فرع حساب الخزينة الذي خرجت
    # منه — مقدمة بلا فرع كانت تظهر في كل الفروع (قاعدة الصفوف بلا
    # فرع) فيرى مستخدم فرع مقدمة فرع آخر في القائمة والتفاصيل.
    if branch is None:
        branch = getattr(treasury_account, "branch", None)
    prep = Prepayment.objects.create(
        company=company,
        branch=branch,
        description=str(description).strip(),
        expense_account=expense_account,
        ledger_account=_prepayment_ledger_account(company, ledger_account),
        total_amount=total,
        months=months,
        start_month=start,
        record_date=record_date,
        treasury_account=treasury_account,
        record_transaction=txn,
        created_by=created_by,
        supplier=supplier,
        currency=currency or company.currency,
        proration_start_date=proration_start_date,
        idempotency_key=(idempotency_key or "").strip(),
        cost_center=cost_center,
        tax_amount=tax,
        tax_account=tax_account,
    )
    log_action(
        user=created_by,
        company=company,
        action="create",
        resource_type="prepayment",
        object_id=prep.pk,
        label=str(description).strip(),
        details={"total": str(total), "months": months},
    )
    return prep


def _month_end(year: int, month: int) -> date:
    return date(year, month, calendar.monthrange(year, month)[1])


def _assert_not_future_month(year: int, month: int, *, label: str = "") -> None:
    """يرفض شهرًا لم يأتِ بعد (أبعد من شهر اليوم) في العمليات المؤرخة بالشهر.

    التاريخ الفعلي للمستند آخر يوم في شهره؛ ترحيله قبل بداية الشهر يعني
    قيدًا بتاريخ مستقبلي يؤثر في أرصدة لم تحدث. شهر اليوم الحالي مسموح:
    قسطه واقع في هذا الشهر وإن كان تاريخ القيد آخر يومه.
    """
    today = clock_today()
    if (year, month) > (today.year, today.month):
        raise ValidationError(
            f"شهر {year}-{month:02d} لم يأتِ بعد — {label or 'العملية'} تتم في شهرها، "
            "ولا تُرحَّل بتاريخ مستقبلي. اختر الشهر الجاري أو شهرًا سابقًا."
        )


def _validate_year_month(year, month) -> tuple[int, int]:
    """تحقق صريح من السنة والشهر قبل أي استهلاك.

    القيم المفقودة أو غير العددية أو الكسرية خطأ تحقق واضح، لا
    TypeError/ValueError يخرج كخطأ خادم. النصوص الرقمية مقبولة لأن
    واجهات النماذج قد ترسل السنة والشهر كنصين.
    """
    if isinstance(year, bool) or isinstance(month, bool):
        raise ValidationError("السنة والشهر يجب أن يكونا عددين صحيحين.")
    if isinstance(year, float) and not year.is_integer():
        raise ValidationError("السنة يجب أن تكون عددًا صحيحًا.")
    if isinstance(month, float) and not month.is_integer():
        raise ValidationError("الشهر يجب أن يكون عددًا صحيحًا.")
    try:
        year = int(year)
        month = int(month)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValidationError("السنة والشهر مطلوبان ويجب أن يكونا عددين صحيحين.") from exc
    if not 1 <= year <= 9999:
        raise ValidationError("السنة يجب أن تكون بين 1 و 9999.")
    if not 1 <= month <= 12:
        raise ValidationError("الشهر يجب أن يكون بين 1 و 12.")
    return year, month


@transaction.atomic
def amortize_prepayment(prepayment, year, month, *, created_by=None, branch=None) -> Amortization:
    """استهلاك شهر واحد من مصروف مقدم: مدين المصروف / دائن 1300.

    يُرفض استهلاك الشهر نفسه مرتين، ويُرفض الشهر خارج مدة المقدم،
    ويُرفض أي قسط فوق المتبقي.
    """
    locked = Prepayment.objects.select_for_update().get(pk=prepayment.pk)
    _assert_treasury_branch(locked.treasury_account, branch)
    if locked.status == Prepayment.Status.REVERSED:
        raise ValidationError("لا يمكن استهلاك مصروف مقدم معكوس.")
    if locked.status == Prepayment.Status.COMPLETED:
        raise ValidationError("المصروف المقدم مكتمل الاستهلاك بالفعل.")
    year, month = _validate_year_month(year, month)
    # شهر مستقبلي مرفوض: الاستهلاك واقع في شهره، وترحيله قبل بدايته يرحّل
    # قيدًا بتاريخ لم يأتِ بعد ويخفض المتبقي عن غير حقه. شهر التشغيل
    # الحالي مسموح (تاريخ قيده آخر الشهر — استحقاق شهره لا المستقبل).
    _assert_not_future_month(year, month, label="استهلاك المصروف المقدم")
    # حتى لو سُجّل المقدم قديمًا ببداية سابقة لتاريخ التسجيل: لا قسط
    # لشهر قبل شهر record_date (القيد يسبق حركة الدفع).
    if (year, month) < (locked.record_date.year, locked.record_date.month):
        raise ValidationError(
            f"لا يمكن استهلاك شهر {year}-{month:02d} قبل شهر تسجيل المصروف المقدم ({locked.record_date:%Y-%m})."
        )
    index = locked.index_for_month(year, month)
    if index is None:
        raise ValidationError(f"هذا الشهر خارج مدة المصروف المقدم ({locked.start_month} + {locked.months} شهر).")
    if Amortization.objects.filter(
        prepayment=locked, year=year, month=month, status=Amortization.Status.POSTED
    ).exists():
        raise ValidationError(f"شهر {year}-{month:02d} مستهلك بالفعل.")
    amount = locked.amount_for_index(index)
    remaining = locked.remaining_balance
    if amount > remaining:
        raise ValidationError(f"قسط الشهر ({amount}) يتجاوز المتبقي من المصروف المقدم ({remaining}).")
    period_end = _month_end(year, month)
    # أصول-11: قسط الشهر عُكس بقيد مؤرخ بعد نهاية شهره ثم إعادة إطفائه
    # بتاريخ شهره الأصلي (وهو مفتوح) تضاعف مصروف الشهر الأصلي — الأصل
    # يبقى فيه والعكس في فترة لاحقة. إعادة الترحيل تُؤرَّخ بتاريخ قيد
    # العكس (أو أول فترة مفتوحة بعده) فتقع في فترة التصحيح لا الأصل.
    later_reversal_date = (
        JournalEntry.objects.filter(
            reversal_of__amortizations__prepayment=locked,
            reversal_of__amortizations__year=year,
            reversal_of__amortizations__month=month,
            reversal_of__amortizations__status=Amortization.Status.REVERSED,
            entry_date__gt=period_end,
            status=JournalEntry.Status.POSTED,
        )
        .order_by("entry_date")
        .values_list("entry_date", flat=True)
        .first()
    )
    if later_reversal_date is not None:
        recovery_date = (
            later_reversal_date
            if _date_is_in_open_period(locked.company, later_reversal_date)
            else _first_open_date_after(locked.company, later_reversal_date)
        )
        if recovery_date is None:
            raise ValidationError(
                f"قسط شهر {year}-{month:02d} عُكس بتاريخ {later_reversal_date} ولا فترة مفتوحة "
                "لإعادة ترحيله — افتح فترة لاحقة ثم أعد الاستهلاك."
            )
        period_end = recovery_date
    # قيد الاستهلاك مؤرخ بآخر يوم في الشهر: لو الفترة مقفلة (أو سنتها
    # مقفلة) فترحيله يغيّر رصيد فترة أُقفلت وأُبلغ عنها. كان الشهر يُستهلك
    # بصمت داخل فترة مقفلة (M-004)؛ الآن يُرفض برسالة واضحة، ويُتخطّى في
    # التشغيل الجماعي بدل إسقاط الدفعة.
    elif not _date_is_in_open_period(locked.company, period_end):
        # استثناء واحد: قسط الشهر نفسه عُكس بعد نهاية شهره (تصحيح وقع في
        # فترة لاحقة مفتوحة). إعادة ترحيله في شهره المقفل مستحيلة، وتركه
        # بلا مسار كان يُبقي مبلغه معلقًا على حساب المصروف المقدم (1300)
        # بلا مخرج ويُبقي المقدم نشطًا للأبد (بند ٢٥) — يُرحَّل في أول
        # فترة مفتوحة لاحقة بتأريخها.
        reversed_after_month_end = Amortization.objects.filter(
            prepayment=locked, year=year, month=month, status=Amortization.Status.REVERSED
        ).exists()
        recovery_date = _first_open_date_after(locked.company, period_end) if reversed_after_month_end else None
        if recovery_date is None:
            raise ValidationError(
                f"شهر {year}-{month:02d} يقع في فترة محاسبية مقفلة (أو سنة مقفلة) — "
                "لا يُرحَّل استهلاك مصروف مقدم داخل فترة مقفلة. افتح الفترة أو استهلكه في فترة مفتوحة."
            )
        period_end = recovery_date
    journal = post_journal(
        company=locked.company,
        entry_date=period_end,
        description=f"استهلاك مصروف مقدم {year}-{month:02d}: {locked.description}",
        lines=[
            # مركز التكلفة على سطر المصروف وحده (M-007) — الأصل ليس بعدًا تحليليًا.
            {"account": locked.expense_account, "debit": amount, "credit": ZERO, "cost_center": locked.cost_center},
            {
                "account": _prepayment_ledger_account(locked.company, locked.ledger_account),
                "debit": ZERO,
                "credit": amount,
            },
        ],
        source_type="prepayment_amortization",
        source_id=str(locked.pk),
        created_by=created_by,
        branch=locked.branch,
    )
    row = Amortization.objects.create(
        prepayment=locked,
        company=locked.company,
        year=year,
        month=month,
        amount=amount,
        period_date=period_end,
        journal_entry=journal,
        created_by=created_by,
    )
    if locked.remaining_balance == 0:
        locked.status = Prepayment.Status.COMPLETED
        locked.save(update_fields=["status"])
    log_action(
        user=created_by,
        company=locked.company,
        action="post",
        resource_type="amortization",
        object_id=row.pk,
        label=locked.description,
        details={"amount": str(amount), "month": f"{year}-{month:02d}"},
    )
    return row


def run_amortization(company, year, month, user=None, *, branch=None):
    """تشغيل استهلاك شهر لكل مصروفات الشركة المقدمة النشطة.

    إعادة التشغيل للشهر نفسه آمنة: المُستهلك يُتخطّى، والجديد يُرحَّل فقط.

    branch: نطاق الفرع للطلب — مستخدم محدود بفرع لا يستهلك مصروفات
    مقدمة صُرفت من خزينة فرع آخر. ``None`` تعني كل الفروع (مدير أو
    حامل branch:all)، والمقدمات المسجّلة على حساب خزينة بلا فرع تبقى
    داخل النطاق كما في القوائم.
    """
    year, month = _validate_year_month(year, month)
    # تشغيل شهر مستقبلي مرفوض من أصله: كل أقساطه ستُرحّل بتاريخ لم يأتِ بعد.
    _assert_not_future_month(year, month, label="تشغيل استهلاك المصروفات المقدمة")
    prepayments = Prepayment.objects.filter(company=company, status=Prepayment.Status.ACTIVE)
    if branch is not None:
        prepayments = prepayments.filter(Q(treasury_account__branch=branch) | Q(treasury_account__branch__isnull=True))
    prepayments = prepayments.order_by("id")
    posted, skipped, errors = [], [], []
    total_amount = ZERO
    for prep in prepayments:
        try:
            with transaction.atomic():
                locked = Prepayment.objects.select_for_update().get(pk=prep.pk)
                if (year, month) < (locked.record_date.year, locked.record_date.month):
                    skipped.append({"prepayment": locked.id, "reason": "الشهر قبل شهر تسجيل المقدم"})
                    continue
                if locked.index_for_month(year, month) is None:
                    skipped.append({"prepayment": locked.id, "reason": "الشهر خارج مدة المقدم"})
                    continue
                if Amortization.objects.filter(
                    prepayment=locked, year=year, month=month, status=Amortization.Status.POSTED
                ).exists():
                    skipped.append({"prepayment": locked.id, "reason": "مستهلك بالفعل"})
                    continue
                index = locked.index_for_month(year, month)
                if locked.amount_for_index(index) <= 0:
                    # قسط صفري بعد التقريب (مقدم صغير جدًا على شهور كثيرة):
                    # لا قيد له. كان يُرحَّل بمبلغ صفر فيرفضه قيد التحقق
                    # في القاعدة (500) ويظهر في الدفعة كخطأ دائم (M-010).
                    skipped.append({"prepayment": locked.id, "reason": "قسط الشهر صفر بعد التقريب"})
                    continue
                if not _date_is_in_open_period(locked.company, _month_end(year, month)):
                    # قسط الشهر نفسه عُكس بعد نهاية شهره: `amortize_prepayment`
                    # تعرف إعادة ترحيله في أول فترة مفتوحة (بند ٢٥)، لكن الفحص
                    # هنا كان يتخطّى المقدم قبل استدعائها فيبقى المبلغ معلقًا
                    # على 1300 بلا مخرج من التشغيل الجماعي. يُمرَّر للدالة
                    # وحدها الحالة المعكوسة؛ المقفول بلا عكس يبقى متخطّى.
                    reversed_here = Amortization.objects.filter(
                        prepayment=locked, year=year, month=month, status=Amortization.Status.REVERSED
                    ).exists()
                    if not reversed_here:
                        skipped.append({"prepayment": locked.id, "reason": "فترة الشهر مقفلة"})
                        continue
                row = amortize_prepayment(locked, year, month, created_by=user, branch=branch)
                posted.append({"prepayment": locked.id, "amount": str(row.amount), "journal": row.journal_entry.number})
                total_amount += row.amount
        except ValidationError as exc:
            errors.append({"prepayment": prep.id, "error": str(exc)})
        except Exception as exc:  # noqa: BLE001 — تشغيل جماعي: الخطأ يُسجَّل ولا يُسقط الباقي
            # كان الاستثناء غير المتوقع (تصادم قيد فريد، خطأ خزينة، أي خلل)
            # يخرج من الحلقة بعد أن رُحّل ما قبلَه: ترحيل جزئي بلا تقرير
            # وبلا أثر في الرد. الكتلة الذرية للعنصر تُرجع قيده، والخطأ
            # يُعاد في errors ليُعالج ويُعاد التشغيل.
            # الخلل البرمجي لا يُدفن كسطر «error» في دفعة ناجحة: يُسجَّل
            # كاملًا (traceback) في الرد وفي السجل، ويُعاد التشغيل بعده.
            logger.exception("فشل استهلاك مصروف مقدم %s لشهر %s-%02d", prep.id, year, month)
            errors.append(
                {
                    "prepayment": prep.id,
                    "error": str(exc) or exc.__class__.__name__,
                    "traceback": traceback.format_exc(),
                }
            )
    return {
        "year": year,
        "month": month,
        "prepayments_posted": len(posted),
        "prepayments_skipped": len(skipped),
        "total_amount": str(total_amount),
        "posted": posted,
        "skipped": skipped,
        "errors": errors,
    }


def due_prepayment_amortization(company, up_to):
    """أقساط استهلاك مصروفات مقدمة مستحقة حتى ``up_to`` ولم تُرحَّل.

    القسط مستحق إذا انتهى شهره في ``up_to`` أو قبله (تاريخ قيد
    الاستهلاك آخر يوم في الشهر)، ولم يوجد له قسط مرحّل — المعكوس
    لا يُحسب مرحّلًا فيعود الشهر مستحقًا — إلا إذا وقع قيد عكسه بعد
    ``up_to`` (تصحيح في فترة لاحقة مفتوحة) فلا يُطالب به إقفال هذه
    السنة. المصروف المكتمل أو المعكوس
    لا مستحق عليه، ولا قسط لشهر قبل شهر تسجيل المقدم. تُجمَّع
    الأقساط لكل مصروف مقدم: عدد الشهور ومجموعها وأقدم شهر مستحق.
    يستخدمه فحص ما قبل إقفال السنة كمانع كالإهلاك المستحق.
    """
    rows = []
    # قسط عُكس بقيد عكس مؤرَّخ بعد نهاية شهره: التصحيح وقع في فترة لاحقة
    # مفتوحة، فلا يُطالب إقفال سنةٍ لاحقة بترحيله من جديد (كان يعود
    # مستحقًا فتتوقف السنة بلا مخرج لأن شهره مقفل). أما العكس المؤرَّخ
    # داخل شهره نفسه فيُبقي الشهر مستحقًا — القسط لم يُستهلك فعلًا.
    original_entries = Amortization.objects.filter(prepayment__company=company).values("journal_entry_id")
    reversal_entries = JournalEntry.objects.filter(reversal_of__in=original_entries).values_list(
        "reversal_of_id", "entry_date"
    )
    reversed_entry_dates = {}
    for original_id, entry_date in reversal_entries:
        reversed_entry_dates[original_id] = entry_date
    prepayments = (
        Prepayment.objects.filter(company=company, status=Prepayment.Status.ACTIVE)
        .prefetch_related("amortizations")
        .order_by("id")
    )
    for prep in prepayments:
        posted = set()
        posted_only = set()
        recovery = {}
        for a in prep.amortizations.all():
            if a.status == Amortization.Status.POSTED:
                posted.add((a.year, a.month))
                posted_only.add((a.year, a.month))
            elif a.status == Amortization.Status.REVERSED and a.journal_entry_id is not None:
                reversed_on = reversed_entry_dates.get(a.journal_entry_id)
                month_end = _month_end(a.year, a.month)
                # عكس آخر يوم في الشهر نفسه وقع داخل الشهر (المفتوح وقتها)
                # لا بعده — عدّه «بعد الشهر» كان يُظهر استردادًا وهميًا.
                if reversed_on is not None and reversed_on > month_end:
                    # عُكس بعد نهاية شهره: التصحيح وقع في فترة لاحقة، فلا
                    # يُطالب إقفال سنةٍ لاحقة بترحيل قسط شهر مقفل بلا مخرج.
                    # لكنه يبقى **مبلغًا مستحق الاستهلاك** يُرحَّل في أول فترة
                    # مفتوحة (بند ٢٥): بلا إظهاره يبقى رصيده معلقًا على 1300.
                    posted.add((a.year, a.month))
                    recovery[(a.year, a.month)] = a.amount
        for key in posted_only:
            recovery.pop(key, None)
        due = []
        for index in range(prep.months):
            first = prep.month_at_index(index)
            if (first.year, first.month) < (prep.record_date.year, prep.record_date.month):
                continue
            month_end = _month_end(first.year, first.month)
            if month_end > up_to:
                break
            if (first.year, first.month) not in posted:
                amount = prep.amount_for_index(index)
                # قسط صفري بعد التقريب لا قيد له ولا استهلاك ناقص: عدّه
                # مستحقًا كان يحبس إقفال السنة على قسط لا يمكن ترحيله (M-010).
                if amount <= 0:
                    continue
                due.append((month_end, amount))
        if due or recovery:
            rows.append(
                {
                    "prepayment_id": prep.pk,
                    "description": prep.description,
                    "months": len(due),
                    "amount": sum((amount for _day, amount in due), ZERO),
                    "first_due_date": due[0][0] if due else None,
                    "last_due_date": due[-1][0] if due else None,
                    # أقساط شهرها مقفل لكنها عُكست بعد نهايته: تُرحَّل في أول
                    # فترة مفتوحة — تُعرض هنا حتى لا يبقى مبلغها معلقًا بلا مسار.
                    "recovery_months": len(recovery),
                    "recovery_amount": sum(recovery.values(), ZERO),
                }
            )
    return rows


@transaction.atomic
def reverse_amortization(
    amortization_id, *, actor=None, reversal_date=None, entry_date=None, branch=None
) -> Amortization:
    """عكس قسط استهلاك: عكس قيد القسط، فيُعاد الشهر قابلًا للاستهلاك.

    إن كانت فترة قيد القسط مقفلة رُحّل العكس في أول فترة مفتوحة
    لاحقة (أو ``reversal_date`` الصريح داخل فترة مفتوحة).
    """
    row = (
        Amortization.objects.select_for_update(of=("self",))
        .select_related("prepayment__treasury_account", "journal_entry")
        .get(pk=amortization_id)
    )
    if row.status != Amortization.Status.POSTED:
        raise ValidationError("هذا القسط معكوس بالفعل.")
    if row.journal_entry.status != JournalEntry.Status.POSTED:
        raise ValidationError("قيد القسط ليس مرحّلًا؛ راجع المستندات.")
    # نطاق الفرع: قسط مصروف مقدم من خزينة فرع آخر لا يُعكس لمستخدم
    # محدود بفرع.
    _assert_treasury_branch(row.prepayment.treasury_account, branch)
    reversal_entry_date = _reversal_entry_date(row.journal_entry, reversal_date=reversal_date, entry_date=entry_date)
    reverse_journal(row.journal_entry, created_by=actor, entry_date=reversal_entry_date)
    row.status = Amortization.Status.REVERSED
    row.save(update_fields=["status"])
    prep = Prepayment.objects.select_for_update().get(pk=row.prepayment_id)
    if prep.status == Prepayment.Status.COMPLETED:
        prep.status = Prepayment.Status.ACTIVE
        prep.save(update_fields=["status"])
    log_action(
        user=actor,
        company=row.company,
        action="reverse",
        resource_type="amortization",
        object_id=row.pk,
        label=prep.description,
        details={"reversal_date": str(reversal_entry_date)},
    )
    return row


@transaction.atomic
def reverse_prepayment(prepayment_id, *, actor=None, branch=None) -> Prepayment:
    """عكس تسجيل مصروف مقدم بلا أقساط مرحّلة: حركة خزينة مقابلة (قبض).

    تاريخ حركة العكس يتبع سياسة عكس الاستحقاق نفسها
    (``_reversal_entry_date``): تاريخ الدفع الأصلي إن كانت فترته
    مفتوحة، وإلا أول يوم في أول فترة مفتوحة لاحقة.
    """
    prep = Prepayment.objects.select_for_update().get(pk=prepayment_id)
    if prep.status == Prepayment.Status.REVERSED:
        raise ValidationError("هذا المصروف المقدم معكوس بالفعل.")
    if prep.amortizations.filter(status=Amortization.Status.POSTED).exists():
        raise ValidationError("للمصروف المقدم أقساط مرحّلة — اعكس الأقساط أولًا قبل عكس التسجيل.")
    # نطاق الفرع: العكس يعيد المبلغ إلى خزينة المقدم نفسها، فلا يعكسه
    # مستخدم محدود بفرع إذا كانت تلك الخزينة في فرع آخر.
    _assert_treasury_branch(prep.treasury_account, branch)
    txn = prep.record_transaction
    if txn is None or txn.journal_entry is None:
        raise ValidationError("المصروف المقدم بلا حركة دفع مرحّلة؛ راجع المستندات.")
    if txn.journal_entry.status != JournalEntry.Status.POSTED:
        raise ValidationError("قيد دفع المصروف المقدم ليس مرحّلًا؛ راجع المستندات.")
    # AST-9: العكس يعكس القيد كما رُحّل: الصافي على حساب الأصل المقدم
    # والضريبة على حسابها. ردّ الإجمالي على 1300 وحده كان يترك 1300 مدينًا
    # بالضريبة و2100 محمّلًا بضريبة بلا مقابل — كسر دائم في الحسابين.
    ledger = _prepayment_ledger_account(prep.company, prep.ledger_account)
    tax = _money(prep.tax_amount or 0)
    post_treasury_transaction(
        company=prep.company,
        treasury_account=txn.treasury_account,
        kind=TreasuryTransaction.Kind.RECEIPT,
        amount=txn.amount,
        transaction_date=_reversal_entry_date(txn.journal_entry),
        description=f"عكس مصروف مقدم: {prep.description}",
        counterpart_lines=(
            [
                {"account": ledger, "debit": ZERO, "credit": prep.total_amount},
                {"account": prep.tax_account, "debit": ZERO, "credit": tax},
            ]
            if tax > 0 and prep.tax_account_id
            else None
        ),
        counterpart_account=(None if tax > 0 and prep.tax_account_id else ledger),
        created_by=actor,
    )
    prep.status = Prepayment.Status.REVERSED
    prep.save(update_fields=["status"])
    log_action(
        user=actor,
        company=prep.company,
        action="reverse",
        resource_type="prepayment",
        object_id=prep.pk,
        label=prep.description,
    )
    return prep


# ------------------------------------------------- إنهاء مبكر للمقدم (M-005)
@transaction.atomic
def terminate_prepayment(
    prepayment_id,
    *,
    termination_date,
    refund_amount=0,
    treasury_account=None,
    write_off=True,
    reason="",
    actor=None,
    branch=None,
) -> Prepayment:
    """إنهاء مبكر لمصروف مقدم: رد جزئي/كلي من المورّد + شطب المتبقي.

    كان الطريق الوحيد أمام مقدم لا يُستهلك كاملًا هو عكسه بالكامل
    (ويُشترط ألا يكون قد استُهلك منه شيء)، أو تركه على 1300 للأبد. المعتاد
    محاسبيًا عند الإلغاء المبكر: المبلغ الذي يعيده المورّد يدخل الخزينة
    (مدين الخزينة / دائن 1300)، والباقي غير القابل للاسترداد يُستهلك فورًا
    (مدين المصروف / دائن 1300) — لا يبقى أصل وهمي في الميزانية.

    - ``refund_amount``: ما ردّه المورّد فعلًا (0 = لا رد، شطب الكل).
    - ``write_off``: شطب المتبقي بعد الرد على حساب المصروف. False مع رد
      أقل من المتبقي مرفوض — لا يبقى رصيد معلّق على مقدم منتهٍ.
    - المقدم يُعلَّم COMPLETED (لا حالة جديدة بهجرة) ولا يظهر في الأعمار
      ولا في المطابقة كأصل قائم.
    """
    prep = Prepayment.objects.select_for_update().get(pk=prepayment_id)
    if prep.status == Prepayment.Status.REVERSED:
        raise ValidationError("هذا المصروف المقدم معكوس بالفعل — لا إنهاء مبكر عليه.")
    if prep.status == Prepayment.Status.COMPLETED:
        raise ValidationError("هذا المصروف المقدم مكتمل/منتهٍ بالفعل.")
    _assert_treasury_branch(prep.treasury_account, branch)
    day = _as_date(termination_date, "تاريخ الإنهاء المبكر")
    if day > clock_today():
        raise ValidationError("تاريخ الإنهاء المبكر لا يمكن أن يكون في المستقبل.")
    if day < prep.record_date:
        raise ValidationError(
            f"تاريخ الإنهاء المبكر ({fmt_date_ar(day)}) لا يمكن أن يسبق تاريخ تسجيل المصروف المقدم ({fmt_date_ar(prep.record_date)})."
        )
    if not _date_is_in_open_period(prep.company, day):
        raise ValidationError(
            f"تاريخ الإنهاء المبكر ({fmt_date_ar(day)}) خارج فترة محاسبية مفتوحة — اختر تاريخًا داخل فترة مفتوحة."
        )
    remaining = prep.remaining_balance
    if remaining <= 0:
        raise ValidationError("لا يوجد متبقٍ على هذا المصروف المقدم — لا شيء لإنهائه.")
    refund = _money(refund_amount or 0)
    if refund < 0:
        raise ValidationError("مبلغ الرد لا يمكن أن يكون سالبًا.")
    if refund > remaining:
        raise ValidationError(f"مبلغ الرد ({refund}) يتجاوز المتبقي من المصروف المقدم ({remaining}).")
    written_off = remaining - refund
    if written_off > 0 and not write_off:
        raise ValidationError(
            f"المتبقي بعد الرد ({written_off}) لا يبقى معلّقًا على مقدم منتهٍ — "
            "فعّل شطب المتبقي على حساب المصروف أو اردد المبلغ كاملًا."
        )
    if refund > 0:
        if treasury_account is None:
            raise ValidationError("حساب الخزينة مطلوب لرد المبلغ.")
        _validate_treasury_account(prep.company, treasury_account)
        _assert_treasury_branch(treasury_account, branch)
        post_treasury_transaction(
            company=prep.company,
            treasury_account=treasury_account,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=refund,
            transaction_date=day,
            description=f"رد من إنهاء مبكر لمصروف مقدم: {prep.description}",
            counterpart_account=_prepayment_ledger_account(prep.company, prep.ledger_account),
            created_by=actor,
        )
    if written_off > 0:
        post_journal(
            company=prep.company,
            entry_date=day,
            description=f"شطب متبقٍ لإنهاء مبكر لمصروف مقدم: {prep.description}",
            lines=[
                {
                    "account": prep.expense_account,
                    "debit": written_off,
                    "credit": ZERO,
                    "cost_center": prep.cost_center,
                },
                {
                    "account": _prepayment_ledger_account(prep.company, prep.ledger_account),
                    "debit": ZERO,
                    "credit": written_off,
                },
            ],
            source_type="prepayment_termination",
            source_id=str(prep.pk),
            created_by=actor,
            branch=prep.branch,
        )
    prep.status = Prepayment.Status.COMPLETED
    prep.save(update_fields=["status"])
    log_action(
        user=actor,
        company=prep.company,
        action="post",
        resource_type="prepayment_termination",
        object_id=prep.pk,
        label=prep.description,
        details={
            "termination_date": str(day),
            "remaining": str(remaining),
            "refund": str(refund),
            "written_off": str(written_off),
            "reason": (reason or "").strip(),
        },
    )
    return prep


# ------------------------------------------------- جدولة الاستحقاق على أقساط
def _allocate_payment_to_installments(payment):
    """توزيع دفعة مرحّلة على الأقساط: الأقدم استحقاقًا أولًا.

    بلا جدول أقساط لا شيء. المتبقي لكل قسط يُحسب من توزيعات
    الدفعات المرحّلة فقط، فعكس دفعة يعيد فتح أقساطها تلقائيًا."""
    remaining = payment.amount
    installments = list(
        AccrualInstallment.objects.filter(accrual_id=payment.accrual_id).order_by("due_date", "sequence", "id")
    )
    for installment in installments:
        if remaining <= 0:
            break
        due = installment.remaining_balance
        if due <= 0:
            continue
        take = min(due, remaining)
        AccrualPaymentAllocation.objects.create(payment=payment, installment=installment, amount=take)
        remaining -= take
    return payment


@transaction.atomic
def set_accrual_installments(accrual, installments, *, actor=None):
    """ضبط جدول أقساط استحقاق: [{due_date, amount}] مجموعها = الإجمالي.

    - يُرفض إن كان الاستحقاق معكوسًا أو المجموع ≠ مبلغ الاستحقاق
      أو أي قسط ≤ صفر (لا شطب/تقريب صامت).
    - استبدال جدول قائم مسموح فقط بلا دفعات مرحّلة؛ إن وُجدت دفعات
      مرحّلة ولا جدول بعد، يُنشأ الجدول وتُوزَّع الدفعات القائمة
      عليه الأقدم أولًا (بترتيب تاريخ الدفع).
    """
    locked = Accrual.objects.select_for_update().get(pk=accrual.pk)
    if locked.status == Accrual.Status.REVERSED:
        raise ValidationError("لا يمكن جدولة أقساط لاستحقاق معكوس.")
    rows = list(installments or [])
    if not rows:
        raise ValidationError("أدخل قسطًا واحدًا على الأقل.")
    parsed = []
    total = ZERO
    for row in rows:
        # عنصر غير كائن في الحمولة (نص أو رقم) كان يرمي AttributeError
        # فيخرج 500 بدل رسالة تحقق عربية (AC-03).
        if not isinstance(row, dict):
            raise ValidationError("كل قسط يجب أن يكون كائنًا فيه due_date و amount.")
        amount = _money(row.get("amount"))
        if amount <= 0:
            raise ValidationError("مبلغ كل قسط يجب أن يكون أكبر من صفر.")
        due = row.get("due_date")
        if isinstance(due, str):
            try:
                due = date.fromisoformat(due[:10])
            except ValueError as exc:
                raise ValidationError("تاريخ استحقاق قسط غير صحيح.") from exc
        if due is None:
            raise ValidationError("تاريخ استحقاق كل قسط مطلوب.")
        if isinstance(due, datetime):
            due = due.date()
        if not isinstance(due, date):
            raise ValidationError("تاريخ استحقاق قسط غير صحيح.")
        # قسط يستحق قبل تاريخ تسجيل الاستحقاق خطأ إدخال (AC-04).
        if due < locked.record_date:
            raise ValidationError(
                f"تاريخ استحقاق القسط ({fmt_date_ar(due)}) لا يمكن أن يسبق تاريخ تسجيل الاستحقاق ({fmt_date_ar(locked.record_date)})."
            )
        parsed.append((due, amount))
        total += amount
    if total != locked.amount:
        raise ValidationError(f"مجموع الأقساط ({total}) يجب أن يساوي مبلغ الاستحقاق ({locked.amount}) تمامًا.")
    parsed.sort(key=lambda r: r[0])
    has_schedule = locked.installments.exists()
    posted_payments = list(locked.payments.filter(status=AccrualPayment.Status.POSTED).order_by("payment_date", "id"))
    if has_schedule and posted_payments:
        raise ValidationError(
            "للاستحقاق جدول أقساط ودفعات مرحّلة — لا يمكن استبدال الجدول؛ اعكس الدفعات أولًا إن لزم التعديل."
        )
    if has_schedule:
        locked.installments.all().delete()
    created = [
        AccrualInstallment.objects.create(
            accrual=locked,
            company=locked.company,
            sequence=index + 1,
            due_date=due,
            amount=amount,
        )
        for index, (due, amount) in enumerate(parsed)
    ]
    # دفعات قائمة قبل الجدول: توزيعها الأقدم أولًا الآن.
    for payment in posted_payments:
        _allocate_payment_to_installments(payment)
    log_action(
        user=actor,
        company=locked.company,
        action="create",
        resource_type="accrual_installments",
        object_id=locked.pk,
        label=locked.description,
        details={"installments": len(created), "total": str(total)},
    )
    return created


def prepayments_aging(company, *, today=None) -> dict:
    """أعمار المصروفات المقدمة وفصل المتداول/غير المتداول (M-009).

    المتبقي على كل مقدم نشط يُوزَّع على الشهور **غير المستهلكة** فقط: الجزء
    الذي سيُستهلك خلال ١٢ شهرًا من اليوم أصل متداول، وما بعده غير متداول،
    والشرائح تقيس بُعد الشهر عن اليوم (٠-٣ / ٣-٦ / ٦-١٢ / أكثر من ١٢).
    المعكوس والمكتمل خارج الحساب لأنهما ليسا أصلًا قائمًا.
    """
    today = today or clock_today()
    # حد الـ١٢ شهرًا: أول الشهر الذي يبعد ١٢ شهرًا عن شهر اليوم (شهر البداية
    # يُقارن بأول يوم، فلا يدخل شهر الحد نفسه في المتداول).
    horizon = date(today.year + (today.month - 1 + 12) // 12, (today.month - 1 + 12) % 12 + 1, 1)
    buckets = {"0_3": ZERO, "3_6": ZERO, "6_12": ZERO, "over_12": ZERO}
    rows = []
    total = current_total = non_current_total = ZERO
    for prep in Prepayment.objects.filter(company=company, status=Prepayment.Status.ACTIVE).order_by(
        "start_month", "id"
    ):
        posted = {(a.year, a.month) for a in prep.amortizations.filter(status=Amortization.Status.POSTED)}
        current = non_current = ZERO
        months_left = 0
        for index in range(prep.months):
            first = prep.month_at_index(index)
            if (first.year, first.month) in posted:
                continue
            amount = prep.amount_for_index(index)
            months_left += 1
            if first < horizon:
                current += amount
            else:
                non_current += amount
            # الشريحة ببُعد الشهر عن اليوم: متأخر (بدأ) يدخل أول شريحة.
            distance = (first.year - today.year) * 12 + (first.month - today.month)
            if distance <= 3:
                buckets["0_3"] += amount
            elif distance <= 6:
                buckets["3_6"] += amount
            elif distance < 12:
                # البُعد ١٢ بالظبط غير متداول (شهر الحد)، فلا يدخل شريحة
                # 6-12 وإلا اختلف مجموع الشرائح عن المتداول في نفس التقرير.
                buckets["6_12"] += amount
            else:
                buckets["over_12"] += amount
        remaining = current + non_current
        rows.append(
            {
                "id": prep.pk,
                "description": prep.description,
                "start_month": str(prep.start_month),
                "months": prep.months,
                "months_left": months_left,
                "remaining_balance": str(remaining.quantize(CENT)),
                "current_amount": str(current.quantize(CENT)),
                "non_current_amount": str(non_current.quantize(CENT)),
            }
        )
        total += remaining
        current_total += current
        non_current_total += non_current
    return {
        "company": company.id,
        "as_of": str(today),
        "rows": rows,
        "totals": {
            "remaining_balance": str(total.quantize(CENT)),
            "current_amount": str(current_total.quantize(CENT)),
            "non_current_amount": str(non_current_total.quantize(CENT)),
        },
        "buckets": {key: str(value.quantize(CENT)) for key, value in buckets.items()},
        "note_ar": (
            "المتداول = ما سيُستهلك خلال ١٢ شهرًا من تاريخ التقرير، وغير المتداول ما بعده. "
            "المقدمات المعكوسة والمكتملة خارج الحساب لأنها ليست أصلًا قائمًا."
        ),
    }


def _prepayment_tree_codes(company, root):
    """أكواد شجرة حساب الأصل: الجذر وكل أبنائه مهما تعمّقوا — من ``parent``
    لا من بادئة الكود. حساب فرعي تحت 1300 بكود لا يبدأ بـ"1300" (مثل 1390)
    كان يسقط من المطابقة، فيقول التقرير «مطابق» وفيه فرق حقيقي.
    """
    from accounting.models import ChartOfAccount

    rows = list(ChartOfAccount.objects.filter(company=company).values("id", "code", "parent_id"))
    by_parent = {}
    for row in rows:
        by_parent.setdefault(row["parent_id"], []).append(row)
    codes = {root.code}
    seen = set()
    stack = [root.pk]
    while stack:
        pk = stack.pop()
        if pk in seen:
            continue
        seen.add(pk)
        for child in by_parent.get(pk, []):
            codes.add(child["code"])
            stack.append(child["id"])
    return codes


def prepayments_reconciliation(company) -> dict:
    """مطابقة المصروفات المقدمة: المدفوع / المستهلك / المتبقي مقابل دفتر الأصل.

    الغرض: إثبات أن رصيد حساب المقدم في الدفاتر (شجرة 1300 أو حساب الدليل
    المختار) يساوي مجموع «المتبقي» على المقدمات المفتوحة — وهو ما لا كان
    له تقرير. المعكوس يُفصل في عمود وحده ولا يدخل في «المتبقي»، لأن قيد
    العكس أعاد المبلغ للخزينة وألغى الأصل.
    """
    from accounting.services import trial_balance

    # التقرير على مستوى الشركة: سطور الأصل قد تُرحَّل بلا فرع (حركة الخزينة)
    # بينما قسط الاستهلاك يحمل فرعًا، فتصفية فرعية تُنتج فرقًا وهميًا بين
    # الدفتر والمتبقي. المطابقة الصحيحة على مستوى الشركة.
    qs = Prepayment.objects.filter(company=company).select_related("expense_account", "ledger_account")
    rows = []
    total = amortized_total = remaining_total = reversed_total = closed_total = ZERO
    open_count = reversed_count = closed_count = 0
    ledger_ids = set()
    for prep in qs.order_by("record_date", "id"):
        amortized = prep.amortized_amount.quantize(CENT)
        remaining = prep.remaining_balance
        is_reversed = prep.status == Prepayment.Status.REVERSED
        # المنتهي مبكرًا: المتبقي شُطب أو رُدّ بقيد مرحّل، فهو ليس أصلًا
        # قائمًا ولا يدخل في فرق المطابقة (نفس معاملة المعكوس).
        is_closed = prep.status in (Prepayment.Status.REVERSED, Prepayment.Status.COMPLETED)
        rows.append(
            {
                "id": prep.pk,
                "description": prep.description,
                "record_date": str(prep.record_date),
                "start_month": str(prep.start_month),
                "months": prep.months,
                "months_amortized": prep.months_amortized,
                "total_amount": str(prep.total_amount),
                "amortized_amount": str(amortized),
                "remaining_balance": str(remaining),
                "status": prep.status,
                # كل صف مفتوح يجب أن يطابق: الإجمالي = المستهلك + المتبقي.
                # المعكوس مطابق بحكم العكس نفسه (المبلغ رجع للخزينة)، فلا
                # يُحسب عليه فرق.
                "tied_out": (
                    True if is_closed else (amortized + remaining).quantize(CENT) == prep.total_amount.quantize(CENT)
                ),
            }
        )
        total += prep.total_amount
        amortized_total += amortized
        if is_reversed:
            reversed_count += 1
            reversed_total += prep.total_amount
        elif prep.status == Prepayment.Status.COMPLETED and remaining == 0 and amortized != prep.total_amount:
            # منتهٍ مبكرًا: مبلغه لم يُستهلك كله لكنه لم يعد أصلًا.
            closed_count += 1
            closed_total += prep.total_amount
        else:
            open_count += 1
            remaining_total += remaining
        ledger_ids.add(prep.ledger_account_id)
    # رصيد دفتر الأصل من ميزان المراجعة نفسه (نفس مصدر التقارير المالية)،
    # ويشمل جذر الشجرة للحالات القديمة بلا حساب دليل.
    root = _prepayment_ledger_account(company)
    chosen_codes = set(
        Prepayment.objects.filter(company=company, ledger_account_id__in=[pk for pk in ledger_ids if pk])
        .values_list("ledger_account__code", flat=True)
        .distinct()
    )
    tree_codes = _prepayment_tree_codes(company, root)
    ledger_balance = ZERO
    for row in trial_balance(company)["rows"]:
        # شجرة الأصل (الجذر + كل الأبناء من parent) + أي حساب دليل اختارته
        # الشركة خارج الشجرة — فالتقرير يطابق ما رُحّل فعلًا.
        if row["code"] in tree_codes or row["code"] in chosen_codes:
            ledger_balance += Decimal(row["balance"])
    difference = (ledger_balance - remaining_total).quantize(CENT)
    return {
        "company": company.id,
        "rows": rows,
        "totals": {
            "total_amount": str(total.quantize(CENT)),
            "amortized_amount": str(amortized_total.quantize(CENT)),
            "remaining_balance": str(remaining_total.quantize(CENT)),
            "reversed_amount": str(reversed_total.quantize(CENT)),
            "terminated_amount": str(closed_total.quantize(CENT)),
            "open_count": open_count,
            "reversed_count": reversed_count,
            "terminated_count": closed_count,
        },
        "ledger_balance": str(ledger_balance.quantize(CENT)),
        "difference": str(difference),
        "balanced": difference == ZERO,
        "tie_scope": "company",
        "note_ar": (
            "رصيد دفتر الأصل يساوي مجموع المتبقي على المقدمات المفتوحة."
            if difference == ZERO
            else "فرق بين دفتر الأصل والمتبقي على المقدمات — راجع القيود اليدوية على حساب المقدم."
        ),
    }


def accrual_installment_rows(accrual, *, today=None):
    """صفوف الجدول للعرض: مبلغ/مدفوع/متبقٍ/حالة/متأخر لكل قسط."""
    today = today or clock_today()
    # الاستحقاق المعكوس ألغى قيده: كل قسط متبقيه صفر ولا واحد «متأخر».
    # العكس ممنوع مع دفعات مرحّلة، لكنه مسموح مع جدول أقساط بلا دفعات،
    # وكان الجدول يعرض المبلغ كاملًا متبقيًا ومتأخرًا مع أن الدفاتر صفر.
    reversed_ = accrual.status == Accrual.Status.REVERSED
    rows = []
    for inst in accrual.installments.all().order_by("due_date", "sequence", "id"):
        paid = inst.paid_amount
        remaining = Decimal("0.00") if reversed_ else inst.amount - paid
        rows.append(
            {
                "id": inst.pk,
                "sequence": inst.sequence,
                "due_date": str(inst.due_date),
                "amount": str(inst.amount),
                "paid_amount": str(paid),
                "remaining_balance": str(remaining),
                # الحالة هنا قراءة من الأب لا حالة مخزّنة للقسط: تحت
                # استحقاق معكوس القسط ملغى، لا «مفتوح» بمتبقٍ صفر.
                "status": "REVERSED" if reversed_ else inst.status,
                "overdue": bool(remaining > 0 and inst.due_date < today),
            }
        )
    return rows
