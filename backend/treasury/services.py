"""خدمة الخزينة: كل حركة قبض/صرف ترحّل قيدًا وتحدّث الرصيد ذريًا."""

from decimal import Decimal, InvalidOperation
import datetime

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q

from accounting.models import JournalEntry
from accounting.services import (
    NegativeTreasuryConfirmationRequired,
    control_account_reason,
    entry_active_as_of,
    general_expense_account,
    get_or_create_account,
    journal_reversal_flips,
    opening_equity_account,
    post_journal,
    reverse_journal,
    treasury_journal_is_effective,
    unclassified_receipt_account_for_seeding,
)
from audit.services import log_action
from core.confirmations import coerce_confirm_flag, negative_treasury_confirmed

from .models import TreasuryAccount, TreasuryTransaction, TreasuryTransfer
from core.clock import today as clock_today, local_date
from core.posting_dates import assert_not_future
from django.utils import timezone


def _treasury_balance_prefetch(company, day=None):
    """كل ما يحتاجه «المتاح حتى اليوم» لكل خزائن الشركة — استعلامات مجمّعة.

    `available_balance_as_of` تُنادي لكل خزينة على حِدة (~٦ استعلامات):
    الرصيد المخزّن، الحركات المرشحة، فروق إعادة التقييم، تحويلان
    مستقبليان. شاشة الخزائن تناديها لكل صف، فصارت ٦٧ استعلامًا لعشر
    خزائن وتزيد خطيًا. هنا تُحمَّل نفس البيانات مرة واحدة، والحساب نفسه
    لا يتغيّر (نفس الشروط ونفس قلبات العكس).
    """
    from collections import defaultdict

    from django.db.models import Q

    from accounting.models import JournalEntry

    from .models import TreasuryFxRevaluationAdjustment

    day = day or clock_today()
    balances = dict(TreasuryAccount.objects.filter(company=company).values_list("pk", "current_balance"))

    candidates = defaultdict(list)
    rows = list(
        TreasuryTransaction.objects.filter(treasury_account__company=company)
        .filter(
            Q(transaction_date__gt=day)
            | Q(journal_entry__status=JournalEntry.Status.REVERSED)
            | Q(journal_entry__reversals__isnull=False)
        )
        .select_related("journal_entry")
        .distinct()
    )
    for txn in rows:
        candidates[txn.treasury_account_id].append(txn)
    flips = journal_reversal_flips([t.journal_entry_id for t in rows if t.journal_entry_id])

    adjustments = defaultdict(list)
    for row in (
        TreasuryFxRevaluationAdjustment.objects.filter(treasury_account__company=company)
        .select_related("entry")
        .values("treasury_account_id", "amount", "entry_id", "entry__entry_date", "entry__status")
    ):
        adjustments[row["treasury_account_id"]].append(row)
    adjustment_flips = journal_reversal_flips(
        [row["entry_id"] for group in adjustments.values() for row in group if row["entry_id"]]
    )

    # تحويلات الخزينة: نفس مجموعة `available_balance_as_of` بالحرف —
    # التحويلات المؤرخة بعد اليوم أو المعكوسة (أثرها اليوم يختلف عن
    # أثرها في ذلك اليوم). كان التحميل المسبق يجمع التحويلات المستقبلية
    # غير المعكوسة فقط، فظلّ حساب «المتاح» يستعلم التحويلات لكل خزينة
    # على حِدة رغم التحميل (N+1). المجموعة هنا مطابقة تمامًا لمجموعة
    # المسار المفرد، فلا يختلف الرقم بين القائمة والشاشة المفردة.
    transfers = defaultdict(list)
    for transfer in (
        TreasuryTransfer.objects.filter(
            Q(to_account__company=company) | Q(from_account__company=company),
            status__in=[TreasuryTransfer.Status.POSTED, TreasuryTransfer.Status.REVERSED],
        )
        .filter(Q(transfer_date__gt=day) | Q(reversal_entry__isnull=False))
        .select_related("reversal_entry", "journal_entry")
        .distinct()
    ):
        transfers[transfer.from_account_id].append(transfer)
        if transfer.to_account_id != transfer.from_account_id:
            transfers[transfer.to_account_id].append(transfer)
    transfer_flips = journal_reversal_flips(
        [t.journal_entry_id for group in transfers.values() for t in group if t.journal_entry_id]
    )

    return {
        "balances": balances,
        "candidates": candidates,
        "flips": flips,
        "adjustments": adjustments,
        "adjustment_flips": adjustment_flips,
        "transfers": transfers,
        "transfer_flips": transfer_flips,
    }


def available_balance_as_of(account, day=None, prefetched=None):
    """النقدية المتاحة في حساب خزينة حتى يوم: رصيد الأستاذ في ذلك اليوم.

    مصدر واحد لكل قارئ يحتاج «المتاح»: بوابة الرصيد السالب، التحويل بين
    الخزائن، عرض رصيد الخزينة، تخطيط الالتزامات النقدية، ومؤشر اللوحة.

    الحساب: الرصيد الدفتري المخزَّن (current_balance، مجموع كل ما رُحّل)
    مطروحًا منه أثر الحركات الفعّالة المؤرخة بعد اليوم — فيساوي رصيد
    الأستاذ حتى ذلك اليوم. الحركة المؤرخة بعد اليوم لا تخصم من متاح اليوم،
    والحركة المعكوسة لا أثر لها (قيد العكس فعّال ويلغي أصلها) فلا تُخصم
    ولا تُطرح أصلًا. ويُحسب لكل حساب خزينة على حِدة لا لكل حساب دليل:
    عدة صناديق قد تشترك في حساب دليل واحد (1000 لكل فرع)، وقراءة رصيد
    الدليل كانت تنسب رصيد كل الصناديق لكل صندوق.
    """
    day = day or clock_today()
    if prefetched is None:
        # الرصيد من الصف الحالي لا من الكائن الممرَّر: قد يكون محمَّلًا قبل
        # آخر ترحيل (شاشة تُعيد الحساب بعد حركة على الكائن نفسه).
        balance = Decimal(TreasuryAccount.objects.values_list("current_balance", flat=True).get(pk=account.pk))
        candidates = list(
            TreasuryTransaction.objects.filter(treasury_account=account)
            .filter(
                Q(transaction_date__gt=day)
                | Q(journal_entry__status=JournalEntry.Status.REVERSED)
                | Q(journal_entry__reversals__isnull=False)
            )
            .select_related("journal_entry")
            .distinct()
        )
        flips = journal_reversal_flips([t.journal_entry_id for t in candidates if t.journal_entry_id])
    else:
        # بيانات محمّلة مسبقًا لكل خزائن الشركة — نفس الحساب بلا استعلام.
        balance = prefetched["balances"].get(account.pk, Decimal("0"))
        candidates = prefetched["candidates"].get(account.pk, [])
        flips = prefetched["flips"]
    for txn in candidates:
        effect = txn.amount if txn.kind == TreasuryTransaction.Kind.RECEIPT else -txn.amount
        now_part = effect if treasury_journal_is_effective(txn) else Decimal("0")
        if txn.transaction_date > day:
            then_part = Decimal("0")
        else:
            active = entry_active_as_of(
                txn.journal_entry_id,
                flips,
                day,
                txn.journal_entry.status if txn.journal_entry_id else None,
            )
            then_part = effect if active else Decimal("0")
        balance -= now_part - then_part
    # فروق إعادة التقييم ليست حركة خزينة، فقيدها غيّر current_balance ولم
    # يُدخل في «المتاح حتى يوم». قيد مؤرخ بعد اليوم كان يظهر في رصيد تاريخ
    # أسبق له (قبض 10 يناير والمتاح كما في 15 يناير صار 5,500 بعد إعادة
    # تقييم 31 يناير). الأثر يُطرح بنفس منطق الحركات: ما يفعله اليوم ناقص
    # ما كان يفعله في ذلك اليوم — فقيد عُكس لاحقًا يبقى محسوبًا في تاريخه.
    from .models import TreasuryFxRevaluationAdjustment

    if prefetched is None:
        adjustments = list(
            TreasuryFxRevaluationAdjustment.objects.filter(treasury_account=account)
            .select_related("entry")
            .values("amount", "entry_id", "entry__entry_date", "entry__status")
        )
        adjustment_flips = (
            journal_reversal_flips([row["entry_id"] for row in adjustments if row["entry_id"]]) if adjustments else {}
        )
    else:
        adjustments = prefetched["adjustments"].get(account.pk, [])
        adjustment_flips = prefetched["adjustment_flips"]
    if adjustments:
        for row in adjustments:
            amount = row["amount"] or Decimal("0")
            now_effect = amount if row["entry__status"] == JournalEntry.Status.POSTED else Decimal("0")
            then_effect = (
                amount
                if row["entry_id"]
                and row["entry__entry_date"] <= day
                and entry_active_as_of(row["entry_id"], adjustment_flips, day, row["entry__status"])
                else Decimal("0")
            )
            balance -= now_effect - then_effect
    # تحويلات: الأثر كما هو اليوم ناقص أثره في ذلك اليوم — نفس منطق
    # الحركات. التحويل المعكوس لاحقًا كان فعّالًا في تاريخ أسبق لعكسه،
    # فاستثناؤه كله (reversal_entry__isnull) كان يجعل «المتاح كما في تاريخ»
    # ينسى تحويلًا وقع فعلًا في ذلك التاريخ.
    if prefetched is None:
        transfers = list(
            TreasuryTransfer.objects.filter(
                Q(to_account=account) | Q(from_account=account),
                status__in=[TreasuryTransfer.Status.POSTED, TreasuryTransfer.Status.REVERSED],
            )
            .filter(Q(transfer_date__gt=day) | Q(reversal_entry__isnull=False))
            .select_related("reversal_entry", "journal_entry")
        )
        # الفعّالية تُقرأ من سلسلة عكس قيد التحويل نفسه (journal_entry):
        # عُكس لاحقًا كان فعّالًا قبل تاريخ العكس، وعُكس ثم أُعيد عاد فعّالًا
        # من تاريخ الإعادة — نفس دلالة الحركات.
        transfer_flips = journal_reversal_flips([t.journal_entry_id for t in transfers if t.journal_entry_id])
    else:
        # نفس القائمة محمّلة مسبقًا لكل خزائن الشركة — بلا استعلام هنا.
        transfers = prefetched["transfers"].get(account.pk, [])
        transfer_flips = prefetched["transfer_flips"]
    if transfers:
        today = clock_today()
        for transfer in transfers:
            effect = transfer.amount if transfer.to_account_id == account.pk else -transfer.amount
            entry = transfer.journal_entry
            now_active = entry_active_as_of(
                transfer.journal_entry_id, transfer_flips, today, entry.status if entry else None
            )
            then_active = transfer.transfer_date <= day and entry_active_as_of(
                transfer.journal_entry_id, transfer_flips, day, entry.status if entry else None
            )
            balance -= (effect if now_active else Decimal("0")) - (effect if then_active else Decimal("0"))
    return balance


def treasury_balance_as_of(account, day=None, prefetched=None):
    """اسم قديم محفوظ للتوافق — نفس available_balance_as_of."""
    return available_balance_as_of(account, day, prefetched=prefetched)


def _money(value):
    """مبلغ من إدخال المستخدم — غير الرقمي ValueError (400) لا
    InvalidOperation تتسرب 500."""
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError("المبلغ غير صحيح.") from exc
    if not amount.is_finite():
        raise ValueError("المبلغ غير صحيح.")
    return amount


def _require_date(value, label="التاريخ"):
    if value is None or value == "":
        raise ValueError(f"{label} مطلوب.")
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    try:
        return datetime.date.fromisoformat(str(value))
    except ValueError as exc:
        raise ValueError(f"{label} غير صحيح.") from exc


class TreasuryLinkError(ValueError):
    """ربط غير صالح لحساب خزينة — يحمل اسم الحقل لعرضه في الواجهة."""

    def __init__(self, field, message):
        super().__init__(message)
        self.field = field


def _root_codes(account):
    codes = []
    seen = set()
    current = account
    while current is not None and current.pk not in seen:
        seen.add(current.pk)
        codes.append(current.code)
        current = current.parent
    return codes


# الحسابان الرقابيان الوحيدان اللذان يصح ربط الخزينة بهما: 1000 الصندوق
# و1010 البنك — هما وجه الخزينة التشغيلي نفسه، ومطابقتهما على الحركات لا
# على دفتر مستندات آخر. أي حساب رقابي غيرهما (1100 ذمم، 1020 نثريات،
# 1160 عهد، 2000 موردون…) دفتر فرعي لمستنداته، فربط خزينة به يخلط رصيدًا
# نقديًا مع ذمم وينقسم رصيده بين مسارين.
_TREASURY_CONTROL_ROLES = frozenset({"1000", "1010"})


def _assert_not_foreign_control_account(account):
    """حساب رقابي غير نقدي/بنكي لا يُربط بخزينة (بند ٤٨)."""
    role = (getattr(account, "control_role", "") or "").strip()
    if not role or role in _TREASURY_CONTROL_ROLES:
        return
    reason = control_account_reason(account) or role
    raise TreasuryLinkError(
        "account",
        f"حساب {account.code} ({account.name_ar}) حساب رقابي لدفتر {reason} — لا يُربط كحساب خزينة: "
        "ربطه يخلط رصيدًا نقديًا مع دفتر فرعي لمستنداته فينقسم رصيده بين الاثنين. "
        "اربط الخزينة بحساب نقدية/بنك (1000 أو 1010 أو فرع منهما).",
    )


def assert_manual_counterpart_allowed(account):
    """خ-١١ / fix3-خ11: الحساب المقابل في حركة يدوية لا يكون
    حسابًا رقابيًا لدفتر فرعي.

    قبض يدوي مقابل 1100 بلا مستند عميل يفصل دفتر الذمم الفرعي عن
    الأستاذ. مسارات المستندات (إيصال/دفعة/عهدة/نثريات/شيك) تمرّ من
    خدماتها الخاصة لا من الإدخال اليدوي، فلا يمسّها هذا الحارس.
    الصندوق/البنك (1000/1010) وجه الخزينة نفسه لا دفتر مستندات آخر،
    فيُستثنيان كما في ربط الخزينة.
    """
    if account is None:
        return
    role = (getattr(account, "control_role", "") or "").strip()
    if not role or role in _TREASURY_CONTROL_ROLES:
        return
    reason = control_account_reason(account) or role
    raise ValueError(
        f"الحساب المقابل {account.code} ({account.name_ar}) حساب رقابي لدفتر {reason} — "
        "لا يُستخدم مقابلًا لحركة خزينة يدوية بلا مستند، فحركة يدوية "
        "مقابله تفصل الدفتر الفرعي عن مستنداته؛ سجّل العملية من "
        "مستندها (إيصال عميل/دفعة مورد/عهدة/شيك) أو اختر حسابًا غير رقابي."
    )


def validate_treasury_account_links(*, company, kind, account, branch, instance=None):
    """التحقق من ترابط حساب الخزينة قبل الإنشاء أو التعديل.

    حساب الدليل والفرع يجب أن ينتميا إلى شركة الخزينة نفسها، وحساب
    الدليل يجب أن يكون أصلًا مناسبًا لطبيعة الخزينة: صندوق نقدية لا
    يُربط بحساب البنك (1010 أو فرع منه) وحساب بنكي لا يُربط بحساب
    النقدية (1000 أو فرع منه).
    """
    if account is not None and account.company_id != company.pk:
        raise TreasuryLinkError("account", "حساب الدليل لا ينتمي إلى هذه الشركة.")
    if branch is not None and branch.company_id != company.pk:
        raise TreasuryLinkError("branch", "الفرع لا ينتمي إلى هذه الشركة.")
    if account is None:
        return
    _assert_not_foreign_control_account(account)
    if account.kind != "asset":
        raise TreasuryLinkError("account", "حساب الدليل يجب أن يكون حساب أصول مناسبًا للخزينة.")
    codes = _root_codes(account)
    if kind == TreasuryAccount.Kind.CASH and "1010" in codes:
        raise TreasuryLinkError("account", "صندوق النقدية لا يُربط بحساب البنك في الدليل.")
    if kind == TreasuryAccount.Kind.BANK and "1000" in codes:
        raise TreasuryLinkError("account", "الحساب البنكي لا يُربط بحساب النقدية في الدليل.")
    # حساب دليل واحد لا يُربط بأكثر من خزينة: كل خزينة تُرحّل رصيدها
    # الافتتاحي وحركاتها على الحساب نفسه، فرصيده يتضاعف مرتين.
    duplicate = TreasuryAccount.objects.filter(company=company, account=account)
    if instance is not None:
        duplicate = duplicate.exclude(pk=instance.pk)
    other = duplicate.first()
    if other is not None:
        raise TreasuryLinkError(
            "account",
            f"حساب الدليل {account.code} ({account.name_ar}) مرتبط بخزينة «{other.name}» بالفعل — "
            "حساب دليل واحد لا يُربط بأكثر من خزينة، وإلا تكرر رصيده الافتتاحي وحركاته. "
            "أنشئ حساب دليل فرعيًا لهذه الخزينة أو اربطها بحساب آخر.",
        )


def validate_treasury_account_relink(*, instance, account):
    """منع تغيير ربط الخزينة بحساب الدليل بعد بدء الاستخدام.

    الحركات القديمة تبقى على الحساب القديم والجديدة تذهب للجديد،
    فينقسم الرصيد (مثال: 100,000 على 1025 ثم الربط بـ1026) ويخرج
    الحساب القديم من نقدية التدفقات التاريخية. البديل الصحيح:
    حساب خزينة جديد على الحساب الجديد وتحويل الرصيد إليه بقيد.
    """
    if instance is None or account is None or account.pk == instance.account_id:
        return
    if instance.has_account_movements():
        raise TreasuryLinkError(
            "account",
            "لا يمكن تغيير حساب الدليل المرتبط بالخزينة بعد وجود حركات أو رصيد عليه؛ "
            "أنشئ حساب خزينة جديدًا وحوّل الرصيد إليه.",
        )


def ensure_ledger_treasury_account(account, *, branch=None, user=None):
    """وجه تشغيلي لحساب دليل نقدي/بنكي — علاقة واحد لواحد.

    البنك في البرنامج حقيقة واحدة: حساب في دليل الحسابات، وسجل خزينة
    هو وجهه التشغيلي (رصيد، حركات، شيكات، مطابقة بنك). إنشاء حساب
    فرعي تحت «البنك» أو «النقدية بالصندوق» ينشئ سجله تلقائيًا، فلا
    يُدخل البنك مرتين ولا يضيع بين الشاشتين.

    يعيد سجل الخزينة (قائمًا أو مُنشأً)، أو None لحساب خارج الشجرتين.
    """
    from accounting.services import ledger_treasury_root

    from .models import TreasuryAccount

    if account is None or account.kind != "asset" or not account.is_active:
        return None
    root = ledger_treasury_root(account)
    if not root:
        return None
    existing = TreasuryAccount.objects.filter(company_id=account.company_id, account=account).first()
    if existing is not None:
        return existing
    kind = TreasuryAccount.Kind.BANK if root == "1010" else TreasuryAccount.Kind.CASH
    if branch is None:
        branch = account.company.branches.filter(is_main=True).first()
    treasury = TreasuryAccount.objects.create(
        company_id=account.company_id,
        name=account.name_ar,
        kind=kind,
        account=account,
        branch=branch,
    )
    from audit.services import log_action

    log_action(
        user=user,
        company=account.company,
        action="create",
        resource_type="treasury_account",
        object_id=treasury.pk,
        label=str(treasury),
        branch=branch,
        details={
            "event": "treasury_account_linked_to_ledger",
            "account": account.code,
            "account_name": account.name_ar,
            "kind": kind,
        },
    )
    return treasury


def unlinked_ledger_accounts(company):
    """حسابات النقدية/البنك في الدليل بلا سجل خزينة — تربطها الشاشة بزر."""
    from accounting.models import ChartOfAccount
    from accounting.services import cash_bank_account_ids

    from .models import TreasuryAccount

    if company is None:
        return ChartOfAccount.objects.none()
    ids = cash_bank_account_ids(company)
    if not ids:
        return ChartOfAccount.objects.none()
    linked = TreasuryAccount.objects.filter(company=company).values_list("account_id", flat=True)
    return (
        ChartOfAccount.objects.filter(company=company, pk__in=ids, is_active=True)
        .exclude(pk__in=linked)
        .select_related("parent")
        .order_by("code")
    )


def default_opening_entry_date(company):
    """تاريخ الرصيد الافتتاحي الافتراضي: بداية أقدم سنة مالية للشركة.

    الرصيد الافتتاحي يصف لحظة بدء الشركة، لا لحظة إدخاله. شركة تبدأ ٢٠٢٥
    وتفتح خزينتها في ٢٠٢٦ كانت تُسجّل رصيدها بتاريخ التشغيل، فتظهر حركة
    افتتاحية داخل ٢٠٢٦ وتختل مطابقة أول المدة لسنة ٢٠٢٥. الافتراضي: بداية
    أقدم سنة مالية موجودة، وإلا بداية السنة المالية التي تغطي اليوم.
    """
    from core.models import FiscalYear
    from core.services import fiscal_year_bounds

    oldest = (
        FiscalYear.objects.filter(company=company).order_by("start_date").values_list("start_date", flat=True).first()
    )
    if oldest is not None:
        return oldest
    return fiscal_year_bounds(company.fiscal_year_start_month, clock_today())[0]


@transaction.atomic
def post_treasury_opening(account, *, user=None, entry_date=None):
    """قيد افتتاحي فعلي لحساب خزينة: مدين حسابه / دائن 3100.

    الحقل opening_balance وحده لا يدخل الدفاتر؛ بهذا القيد يظهر
    في ميزان المراجعة والميزانية. مرة واحدة لكل حساب خزينة.
    """
    from accounting.models import JournalEntry

    # الصف يُقفل قبل فحص القيد السابق: استدعاءان متزامنان كانا
    # يريان «لا قيد» معًا فيرحّلان قيدين افتتاحيين. والقفل يجعل
    # تحديث الرصيد التشغيلي أدناه متسلسلًا مع أي حركة على الحساب.
    locked = (
        TreasuryAccount.objects.select_for_update(of=("self",)).select_related("account", "branch").get(pk=account.pk)
    )
    opening = Decimal(locked.opening_balance or 0)
    foreign = locked.currency_id is not None and locked.currency_id != locked.company.currency_id
    if foreign and (opening != 0 or locked.opening_amount_fc is not None or locked.opening_rate is not None):
        # ب-1: الافتتاحي الأجنبي يُلزم بمبلغه الأجنبي الفعلي وسعره الفعلي.
        # الاشتقاق السابق من سعر جدول الصرف في تاريخ الافتتاح كان يخترع
        # مبلغًا أجنبيًا لم يملكه المستخدم (30,000 جنيه هي 1,000$ بسعر 30
        # لكن الجدول 31 فيُشتق 967.74$ وينقص فرق إعادة التقييم 1,065
        # صامتًا). بلا الرقمين الفعليين لا يُرحَّل شيء.
        if locked.opening_amount_fc is None or locked.opening_rate is None:
            raise ValidationError(
                "الرصيد الافتتاحي لهذه الخزينة بعملة أجنبية: أدخل «الرصيد الافتتاحي بالعملة الأجنبية» "
                "الفعلي و«سعر صرف الرصيد الافتتاحي» الفعلي — لا يُشتق المبلغ الأجنبي من سعر جدول الصرف، "
                "لأنه قد يخالف ما تملكه فعلًا ويشوّه فرق إعادة التقييم."
            )
        if Decimal(locked.opening_amount_fc) == 0 or Decimal(locked.opening_rate) <= 0:
            raise ValidationError("المبلغ الأجنبي الافتتاحي وسعر صرفه يجب أن يكونا أكبر من صفر — صحّحهما قبل الترحيل.")
        computed = (Decimal(locked.opening_amount_fc) * Decimal(locked.opening_rate)).quantize(Decimal("0.01"))
        if opening != 0 and abs(opening - computed) > Decimal("0.01"):
            raise ValidationError(
                f"الرصيد الافتتاحي ({opening}) لا يساوي المبلغ الأجنبي × السعر ({computed}) — صحّح أحدهما قبل الترحيل."
            )
        if opening == 0:
            locked.opening_balance = computed
            locked.save(update_fields=["opening_balance"])
            opening = computed
    if opening == 0:
        return None
    # القيد القائم وحده (POSTED وأصلي) يمنع ترحيل ثانٍ: قيد معكوس لا
    # يغطي الرصيد، وكان الفحص بلا حالة يحجب إعادة الترحيل بعد العكس
    # فيبقى الحساب بلا قيد افتتاحي في الدفاتر أبدًا.
    if JournalEntry.objects.filter(
        company=locked.company,
        source_type="treasury_opening",
        source_id=str(locked.pk),
        status=JournalEntry.Status.POSTED,
        reversal_of__isnull=True,
    ).exists():
        return None
    equity = opening_equity_account(locked.company)
    amount = abs(opening)
    cash_line = {
        "account": locked.account,
        "debit": amount if opening > 0 else Decimal("0"),
        "credit": amount if opening < 0 else Decimal("0"),
    }
    equity_line = {
        "account": equity,
        "debit": amount if opening < 0 else Decimal("0"),
        "credit": amount if opening > 0 else Decimal("0"),
    }
    # تاريخ مستقبلي يفتح رصيدًا تشغيليًا لم يقع بعد (TRE-7)، و
    # timezone.localdate() ممنوعة بقاعدة الساعة الموحّدة.
    entry_date = assert_not_future(
        entry_date or clock_today(), label="تاريخ القيد الافتتاحي للخزينة", today=clock_today()
    )
    # يوم مقفول لا يقبل قيدًا افتتاحيًا: الإقفال حُسب بلا هذا الرصيد،
    # فإضافته بعده تكذّب أرقامه الموقّعة.
    from .daily_closing import assert_treasury_day_open

    assert_treasury_day_open(locked, entry_date)
    entry = post_journal(
        company=locked.company,
        entry_date=entry_date,
        description=f"رصيد افتتاحي — {locked.name}",
        lines=[cash_line, equity_line],
        source_type="treasury_opening",
        source_id=str(locked.pk),
        created_by=user,
        branch=locked.branch,
        confirm_negative_treasury=True,
    )
    # الرصيد التشغيلي يُضبط داخل الخدمة لا في الـview: أي استدعاء
    # تاني كان يرحّل القيد ويسيب الرصيد غلط. لا يُمسّ رصيد حساب
    # بدأت عليه حركات (ترحيل افتتاحي متأخر لا يصفّر رصيده).
    has_movements = locked.transactions.exists() or locked.transfers_in.exists() or locked.transfers_out.exists()
    if not has_movements:
        locked.current_balance = opening
        locked.save(update_fields=["current_balance"])
    else:
        # ترحيل افتتاحي بعد بدء الحركات: القيد يرفع الدليل بمبلغ الافتتاح،
        # فيجب أن يرتفع الرصيد التشغيلي به أيضًا وإلا انفصلا (دليل 6000
        # وتشغيلي 1000). لا يُصفَّر الرصيد ولا يُضاعف: إن كان الرصيد
        # الحالي يحتوي الافتتاح أصلًا (الرصيد − صافي الحركات = الافتتاح)
        # لم يُضَف ثانية.
        net = Decimal("0")
        for txn in locked.transactions.select_related("journal_entry"):
            if treasury_journal_is_effective(txn):
                net += txn.amount if txn.kind == TreasuryTransaction.Kind.RECEIPT else -txn.amount
        posted = TreasuryTransfer.objects.filter(status=TreasuryTransfer.Status.POSTED, reversal_entry__isnull=True)
        net += sum((t.amount for t in posted.filter(to_account=locked)), Decimal("0"))
        net -= sum((t.amount for t in posted.filter(from_account=locked)), Decimal("0"))
        if Decimal(locked.current_balance) - net != opening:
            locked.current_balance = Decimal(locked.current_balance) + opening
            locked.save(update_fields=["current_balance"])
    log_action(
        user=user,
        company=locked.company,
        action="post",
        resource_type="treasury_account",
        object_id=locked.pk,
        label=locked.name,
        details={
            "event": "opening_balance",
            "opening_balance": str(locked.opening_balance or 0),
            "journal_entry": entry.number,
            "branch": locked.branch_id,
        },
    )
    return entry


@transaction.atomic
def post_treasury_transaction(
    *,
    company,
    treasury_account,
    kind,
    amount,
    transaction_date,
    description="",
    counterpart_account=None,
    counterpart_lines=None,
    created_by=None,
    confirm_negative_treasury=None,
    branch=None,
    journal_source_type=None,
    journal_source_id=None,
    cost_center=None,
    manual_counterpart=False,
) -> TreasuryTransaction:
    """إنشاء حركة خزينة + ترحيل قيدها + تحديث الرصيد.

    قبض: مدين حساب الخزينة / دائن الحساب المقابل. الافتراضي عند عدم
    تحديد مقابل هو حساب وسيط (1990 إيداعات وتحويلات خزينة غير مصنفة) لا
    حساب إيراد: القبض المجهول المصدر ليس إيرادًا، وترحيله على 4200 كان
    يضخّم الإيراد والربح في قائمة الدخل. من يريد اعتباره إيرادًا يختار
    حساب الإيراد صراحة (وبتأكيد من الواجهة).
    صرف: مدين الحساب المقابل (افتراضي: مصروفات عمومية 6000) / دائن حساب الخزينة.
    counterpart_lines اختياري: أسطر مقابلة متعددة بدل الحساب الواحد
    (سداد فاتورة أجنبية: ذمة بقيمتها الدفترية + فرق عملة محقق)،
    ومجموعها الصافي يجب أن يساوي مبلغ الحركة (يتحقق post_journal
    من توازن القيد كله).

    journal_source_type/journal_source_id اختياريان: وسم القيد بمصدر
    المستند الذي أنشأ الحركة بدل الوسم العام treasury_transaction —
    تسوية إقرار القيمة المضافة مثلًا مصدر نظامي معفى من حظر الترحيل
    داخل فترة إقرار مقدَّم (FILED_PERIOD_EXEMPT_SOURCES)، فبلا وسمها
    كانت التسوية بتاريخ داخل فترة مقدَّمة تُرفض بعد تمريرها على
    الخزينة بعد أن كانت تمرّ.
    """
    amount = _money(amount)
    transaction_date = _require_date(transaction_date, "تاريخ الحركة")
    # حارس مركزي واحد لكل حركة خزينة مباشرة (قبض/صرف): القبض والصرف نقد
    # حقيقي، فلا يُسجَّل بتاريخ لم يأتِ — الرصيد ينقص/يزيد اليوم وحدث لم يقع
    # بعد. كان الحارس مكررًا في المستدعِين واحدًا واحدًا، فأي مسار جديد يفتح
    # الثغرة. لا يمس هذا post_journal ولا القيود المولّدة في نهاية فترة:
    # تلك لا تمرّ من هنا أصلًا.
    transaction_date = assert_not_future(transaction_date, label="تاريخ حركة الخزينة", today=clock_today())
    if amount <= 0:
        raise ValueError("المبلغ يجب أن يكون أكبر من صفر.")
    # حساب الخزينة يجب أن ينتمي إلى الشركة نفسها: بلا هذا التحقق كان
    # قبض/صرف لشركة A بحساب خزينة مملوك لشركة B يرحّل قيدًا في A على
    # حساب دليل B (أو يحدّث رصيد خزينة B) ويخلط دفاتر الشركتين.
    if treasury_account.company_id != company.pk:
        raise ValueError("حساب الخزينة لا ينتمي إلى هذه الشركة.")
    if kind not in (TreasuryTransaction.Kind.RECEIPT, TreasuryTransaction.Kind.PAYMENT):
        raise ValueError("نوع الحركة غير صحيح.")
    if branch is not None and branch.company_id != company.pk:
        raise ValueError("الفرع لا ينتمي إلى هذه الشركة.")
    # قفل صف حساب الخزينة مرة واحدة في بداية العملية، ويبقى القفل
    # حتى نهاية المعاملة: فحص الرصيد السالب وترحيل القيد وإنشاء
    # الحركة وتحديث الرصيد كلها تحت القفل نفسه. صرفان متزامنان
    # (700 + 700 على رصيد 1,000) يتسلسلان، والثاني يقرأ الرصيد
    # بعد الأول (300) فيُطلب تأكيد الرصيد السالب بدل أن يمرّ
    # إجمالي 1,400 بلا تأكيد. الكائن الممرَّر قد يكون قديمًا،
    # فكل القراءات التالية من الصف المقفل.
    locked = (
        TreasuryAccount.objects.select_for_update(of=("self",))
        .select_related("account", "branch")
        .get(pk=treasury_account.pk)
    )
    # الحساب الموقوف لا يقبل قبضًا ولا صرفًا (كالتحويل تمامًا):
    # يُقرأ النشاط من الصف المقفل لا من الكائن الممرَّر، فقد يكون
    # أُوقف بعد تحميله. الرفض قبل أي قيد أو حركة أو تغيير رصيد.
    if not locked.is_active:
        raise ValueError(f"حساب الخزينة «{locked.name}» غير نشط.")
    # قبض بلا مقابل: «قبض غير مصنّف» 2190 التزامًا. 1990 «إيداعات في
    # الطريق» أصل، وكان القبض غير المصنّف يُقيَّد عليه دائنًا فيظهر
    # أصولًا سالبة بدل التزام (M-015).
    counterpart = counterpart_account or (
        unclassified_receipt_account_for_seeding(company)
        if kind == TreasuryTransaction.Kind.RECEIPT
        else general_expense_account(company)
    )
    # الحساب المقابل لا يكون حساب الخزينة نفسه — الفحص قبل إنشاء
    # الحركة، ويُعاد في _execute_treasury_posting لمسار الحركة القائمة.
    _assert_counterpart_differs_from_treasury_account(
        treasury_gl_account=locked.account, counterpart=counterpart, counterpart_lines=counterpart_lines
    )
    if manual_counterpart:
        # خ-11: حركة يدوية بمقابل رقابي (1100 ذمم مثلًا) تفصل الدفتر
        # الفرعي عن مستنداته — قبض بلا إيصال عميل. مسارات المستندات
        # (إيصال/دفعة/شيك/مرتبات) لا تمرّر هذا العلم فتبقى مستثناة.
        _assert_manual_counterpart_not_control(counterpart, counterpart_lines)
    # تُنشأ الحركة أولًا بلا قيد ثم تُرحَّل بدالة الترحيل نفسها،
    # فبوابة الاعتماد داخل الدالة لا على إشارة pre_save. أي فشل
    # (بوابة/رصيد سالب/قيد) يتراجع بالصف كله داخل المعاملة.
    txn = TreasuryTransaction.objects.create(
        company=company,
        treasury_account=locked,
        kind=kind,
        amount=amount,
        transaction_date=transaction_date,
        description=description,
        counterpart_account=counterpart,
        created_by=created_by,
        cost_center=cost_center,
    )
    posted = _execute_treasury_posting(
        txn,
        locked,
        counterpart_lines=counterpart_lines,
        confirm_negative_treasury=confirm_negative_treasury,
        created_by=created_by,
        branch=branch,
        journal_source_type=journal_source_type,
        journal_source_id=journal_source_id,
    )
    _log_treasury_posting(posted, created_by)
    return posted


@transaction.atomic
def post_treasury_movement(movement, *, counterpart_lines=None, confirm_negative_treasury=None, created_by=None):
    """ترحيل حركة خزينة قائمة غير مرحّلة (بلا قيد بعد).

    بوابة الاعتماد المالي داخل دالة الترحيل نفسها
    (assert_approval_gate) قبل أي قيد أو تحديث رصيد — لا اعتماد
    على إشارة pre_save التي تُتخطى بالإنشاء بالحالة النهائية أو
    queryset.update. حركة مرحّلة أصلًا تُرفض.
    """
    txn = (
        TreasuryTransaction.objects.select_for_update()
        .select_related("company", "treasury_account", "counterpart_account")
        .get(pk=movement.pk)
    )
    if txn.journal_entry_id is not None:
        raise ValueError("حركة الخزينة مرحّلة بالفعل.")
    if txn.treasury_account.company_id != txn.company_id:
        raise ValueError("حساب الخزينة لا ينتمي إلى هذه الشركة.")
    from approvals.models import FinancialApprovalRequest
    from approvals.services import assert_approval_gate

    assert_approval_gate(txn, FinancialApprovalRequest.DocType.TREASURY_MOVEMENT)
    locked = (
        TreasuryAccount.objects.select_for_update(of=("self",))
        .select_related("account", "branch")
        .get(pk=txn.treasury_account_id)
    )
    if not locked.is_active:
        raise ValueError(f"حساب الخزينة «{locked.name}» غير نشط.")
    posted = _execute_treasury_posting(
        txn,
        locked,
        counterpart_lines=counterpart_lines,
        confirm_negative_treasury=confirm_negative_treasury,
        created_by=created_by,
        gate_checked=True,
    )
    _log_treasury_posting(posted, created_by)
    return posted


def _assert_counterpart_differs_from_treasury_account(*, treasury_gl_account, counterpart=None, counterpart_lines=None):
    """الحساب المقابل لا يكون حساب دليل الخزينة نفسه.

    القيد حينها يطلع مدينًا ودائنًا على الحساب نفسه (صافي صفر في
    الأستاذ) بينما الرصيد التشغيلي للخزينة يتحرك فعليًا — فيبقى فرق
    دائم في مطابقة الخزينة لا يُصلحه أي قيد لاحق.
    """
    if treasury_gl_account is None:
        return
    target_pk = treasury_gl_account.pk
    target_code = treasury_gl_account.code
    candidates = [counterpart] if counterpart is not None else []
    candidates += [line.get("account") for line in counterpart_lines or []]
    for account in candidates:
        same = getattr(account, "pk", None) == target_pk or (isinstance(account, str) and account == target_code)
        if not same:
            continue
        raise ValueError(
            f"الحساب المقابل لا يكون حساب الخزينة نفسه ({target_code}) — "
            "القيد يطلع مدينًا ودائنًا على الحساب نفسه (صافي صفر في الأستاذ) "
            "بينما رصيد الخزينة التشغيلي يتحرك، فيبقى فرق دائم في المطابقة."
        )


def _assert_manual_counterpart_not_control(counterpart=None, counterpart_lines=None):
    """المقابل اليدوي لا يكون حسابًا رقابيًا لدفتر مستندات (خ-11)."""
    candidates = [counterpart] if counterpart is not None else []
    candidates += [line.get("account") for line in counterpart_lines or []]
    for account in candidates:
        if account is None or isinstance(account, str):
            continue
        reason = control_account_reason(account)
        if reason is None:
            continue
        raise ValueError(
            f"الحساب المقابل {account.code} ({account.name_ar}) حساب رقابي لدفتر {reason} — "
            "الحركة اليدوية عليه تفصل الدفتر الفرعي عن مستنداته. "
            "سجّلها من مستندها (إيصال عميل/دفعة مورّد/شيك) أو اختر حسابًا غير رقابي."
        )


def _execute_treasury_posting(
    txn,
    locked,
    *,
    counterpart_lines=None,
    confirm_negative_treasury=None,
    created_by=None,
    gate_checked=False,
    branch=None,
    journal_source_type=None,
    journal_source_id=None,
):
    """تنفيذ ترحيل حركة: بوابة اعتماد، فحص رصيد سالب، قيد، رصيد.

    يُستدعى داخل معاملة المستدعي وقفل حساب الخزينة محتفظ به.
    """
    company = txn.company
    kind = txn.kind
    amount = txn.amount
    transaction_date = txn.transaction_date
    description = txn.description
    # اليوم المقفول: الحركة المتأخرة على يوم أقفله المحاسب تُرفض من هنا —
    # نقطة واحدة يمرّ منها كل مسار ترحيل (حركة جديدة أو مسودة قائمة).
    from .daily_closing import assert_treasury_day_open

    assert_treasury_day_open(locked, transaction_date)
    if not gate_checked:
        from approvals.models import FinancialApprovalRequest
        from approvals.services import assert_approval_gate

        assert_approval_gate(txn, FinancialApprovalRequest.DocType.TREASURY_MOVEMENT)
    counterpart = txn.counterpart_account or (
        unclassified_receipt_account_for_seeding(company)
        if kind == TreasuryTransaction.Kind.RECEIPT
        else general_expense_account(company)
    )
    _assert_counterpart_differs_from_treasury_account(
        treasury_gl_account=locked.account, counterpart=counterpart, counterpart_lines=counterpart_lines
    )
    if kind == TreasuryTransaction.Kind.RECEIPT:
        lines = [{"account": locked.account, "debit": amount, "credit": Decimal("0")}]
        lines += counterpart_lines or [{"account": counterpart, "debit": Decimal("0"), "credit": amount}]
    else:
        lines = list(counterpart_lines or [{"account": counterpart, "debit": amount, "credit": Decimal("0")}])
        lines.append({"account": locked.account, "debit": Decimal("0"), "credit": amount})
    # مركز تكلفة الحركة يُسند إلى سطر الحساب المقابل وحده، وفقط إن كان
    # حساب مصروفات تحليلية (6xxx) — نطاق التقرير التحليلي نفسه؛ أي سطر
    # آخر يُرفض في post_journal فيسقط القيد كله (بند ٨٧). متحفظ: لو مش
    # متأكد إنه مصروف، ما ياخدش المركز.
    if txn.cost_center_id:
        from accounting.models import ChartOfAccount

        for line in lines:
            account = line.get("account")
            code = getattr(account, "code", None)
            kind_attr = getattr(account, "kind", None)
            if code and str(code).startswith("6") and kind_attr == ChartOfAccount.Kind.EXPENSE:
                line["cost_center"] = txn.cost_center
                break

    confirmed_negative = None
    # الفحص على رصيد الأستاذ حتى تاريخ الحركة نفسها لا حتى اليوم: صرف
    # مؤرخ 1 مارس برصيد يومها 2,000 كان يمرّ لأن رصيد اليوم 10,000،
    # فيبقى الحساب سالبًا 6,000 في ذلك التاريخ بلا تحذير. والعكس كذلك:
    # صرف مؤرخ في الماضي ورصيد يومه يكفيه كان يُرفض لأن رصيد اليوم
    # أقل. والحركة المستقبلية تبقى كما كانت (لا تُفحص هنا) —
    # post_journal يفحصها بتاريخ قيدها برصيدها المتوقع حينها.
    today = clock_today()
    available = available_balance_as_of(locked, transaction_date)
    if kind == TreasuryTransaction.Kind.PAYMENT and transaction_date <= today:
        if available < amount:
            negative_flag = coerce_confirm_flag(confirm_negative_treasury)
            confirmed = negative_treasury_confirmed() if negative_flag is None else negative_flag
            if not confirmed:
                raise NegativeTreasuryConfirmationRequired(
                    [
                        {
                            "account_code": locked.account.code,
                            "account_name": locked.name,
                            "current_balance": available,
                            "resulting_balance": available - amount,
                            "entry_date": transaction_date,
                        }
                    ]
                )
            confirmed_negative = {
                "account_code": locked.account.code,
                "account_name": locked.name,
                "current_balance": str(available),
                "resulting_balance": str(available - amount),
                "entry_date": str(transaction_date),
            }

    entry = post_journal(
        company=company,
        entry_date=transaction_date,
        description=description or ("قبض" if kind == "RECEIPT" else "صرف"),
        lines=lines,
        source_type=journal_source_type or "treasury_transaction",
        source_id=journal_source_id or "",
        created_by=created_by,
        # التأكيد يوصل للترحيل كما أرسله العميل: بوابة الخزينة بقت تحسب
        # على رصيد تاريخ الحركة نفسه، فتحذيرها والتأكيد عليه صحيحان.
        # فرض False هنا كان يضيّع تأكيد الحركة المستقبلية (البوابة لا
        # تفحصها، وpost_journal يفحصها بتاريخها) فترفض برد 409 دائم.
        confirm_negative_treasury=confirm_negative_treasury,
        # فرع المستند صاحب الحركة إن مُرّر (دفعة مقدمة بخزينة عامة
        # بلا فرع: قيدها لفرع الدفعة وإلا ظهر التزامها بلا فرع
        # واعترافها مدينًا في فرعها فيختلف ميزان الفرع)، وإلا فرع
        # حساب الخزينة نفسه.
        branch=branch if branch is not None else locked.branch,
    )
    txn.journal_entry = entry
    txn.save(update_fields=["journal_entry"])
    if kind == TreasuryTransaction.Kind.RECEIPT:
        locked.current_balance += amount
    else:
        locked.current_balance -= amount
    locked.save(update_fields=["current_balance"])
    if confirmed_negative:
        log_action(
            user=created_by,
            company=company,
            action="confirm_negative_treasury",
            resource_type="treasury_transaction",
            object_id=txn.pk,
            label=locked.name,
            details={"warnings": [confirmed_negative]},
        )
    return txn


def treasury_reconciliation(company, branch=None):
    """مطابقة أرصدة الخزينة مع الدليل، مجمّعة بحساب الدليل.

    عدة خزائن قد تشترك في حساب دليل واحد (صندوق لكل فرع على 1000):
    صف لكل خزينة كان يعرض رصيد الدليل كاملًا في كل صف (20,000 +
    30,000 خزينتان مقابل 50,000 دليل تظهر فرقًا وهميًا في الصفين
    وعدًّا مزدوجًا عند الجمع). التجميع: صف واحد لكل حساب دليل،
    الرصيد التشغيلي مجموع خزائنه، والدليل مرة واحدة.
    branch: خزائن الفرع وحده وقيود فرعه وحده (branch_line_q) —
    مستخدم فرع لا يرى خزائن فرع آخر ولا أرصدتها؛ None = الشركة كلها.
    الافتتاحي القديم بلا قيد يُضاف مرة لكل خزينة، والجديد بقيد
    treasury_opening داخل صافي القيود فلا يتضاعف. الفرق يُبلَّغ
    كما هو ولا يُخفى (مصدره المعروف: قيد يدوي على حساب الدليل).
    """
    from django.db.models import Sum

    from accounting.models import JournalEntry
    from accounting.services import branch_line_q, effective_journal_lines

    treasuries = TreasuryAccount.objects.filter(company=company).select_related("account", "branch")
    if branch is not None:
        treasuries = treasuries.filter(branch=branch)
    groups = {}
    for account in treasuries.order_by("account__code", "pk"):
        groups.setdefault(account.account_id, []).append(account)

    rows = []
    for accounts in groups.values():
        gl_account = accounts[0].account
        # بند ٢١٠: قيد مؤرخ في المستقبل على حساب البنك يدخل جانب الدليل ولا
        # يدخل الرصيد التشغيلي (المعروض حتى اليوم)، فيظهر فرق وهمي بقدره.
        # المطابقة تقرأ الدفاتر حتى اليوم لا حتى آخر قيد مرحّل.
        lines = effective_journal_lines(company).filter(account=gl_account, entry__entry_date__lte=clock_today())
        if branch is not None:
            lines = lines.filter(branch_line_q(branch))
        agg = lines.aggregate(debit=Sum("debit"), credit=Sum("credit"))
        journal_net = (agg["debit"] or Decimal("0")) - (agg["credit"] or Decimal("0"))
        opening_total = sum((Decimal(a.opening_balance) for a in accounts), Decimal("0"))
        current_total = sum((Decimal(a.current_balance) for a in accounts), Decimal("0"))
        legacy_opening = Decimal("0")
        for account in accounts:
            has_opening_journal = JournalEntry.objects.filter(
                company=company, source_type="treasury_opening", source_id=str(account.pk)
            ).exists()
            if not has_opening_journal:
                legacy_opening += Decimal(account.opening_balance)
        gl_balance = journal_net + legacy_opening
        difference = current_total - gl_balance
        rows.append(
            {
                "treasury_account": accounts[0].pk,
                "treasury_accounts": [a.pk for a in accounts],
                "name": " + ".join(a.name for a in accounts),
                "branch_id": branch.pk if branch is not None else None,
                "gl_account_code": gl_account.code,
                "opening_balance": str(opening_total),
                "current_balance": str(current_total),
                "gl_balance": str(gl_balance),
                "difference": str(difference),
                "reconciled": difference == 0,
            }
        )
    return rows


@transaction.atomic
def post_treasury_transfer(
    *,
    company,
    from_account,
    to_account,
    amount=None,
    transfer_date,
    amount_fc=None,
    exchange_rate=None,
    from_amount=None,
    to_amount=None,
    description="",
    created_by=None,
    confirm_negative_treasury=None,
) -> TreasuryTransfer:
    """تحويل بين حسابي خزينة: قيد واحد + تحريك الرصيدين ذريًا.

    مدين حساب دليل المستقبِل / دائن حساب دليل المرسِل. الحسابان من
    الشركة نفسها. تحويل بعملتين مختلفتين مدعوم (بند ٥٠): سعر الصرف
    إلزامي، والمصدر الأجنبي يُستهلك بسعر دفتره، والفرق بينه وبين سعر
    التحويل فرق عملة محقق على حسابه. نزول المرسِل تحت الصفر يحتاج
    تأكيد رصيد سالب صريحًا كالصرف تمامًا. قفل الحسابين بترتيب المعرّف
    يمنع جمود تحويلين متعاكسين متزامنين.
    """
    transfer = create_treasury_transfer_draft(
        company=company,
        from_account=from_account,
        to_account=to_account,
        amount=amount,
        transfer_date=transfer_date,
        amount_fc=amount_fc,
        exchange_rate=exchange_rate,
        from_amount=from_amount,
        to_amount=to_amount,
        description=description,
        created_by=created_by,
        audit=False,
    )
    posted = _execute_treasury_transfer(
        transfer, confirm_negative_treasury=confirm_negative_treasury, created_by=created_by
    )
    _log_treasury_transfer(posted, created_by, "post")
    return posted


def _transfer_book_rate(account, as_of):
    """سعر دفتر الخزينة الأجنبية حتى تاريخ، و(رصيدها الأجنبي).

    سعر الدفتر = القيمة الدفترية ÷ الرصيد الأجنبي — نفس مكوّنات إعادة
    التقييم (`_fx_book_state`)، فتُستهلك الخزينة بما تحمله في الدفاتر
    لا بسعر اليوم. `None` حين لا يكون للحساب رصيد أجنبي مُسجَّل (حساب
    مُموَّل بالعملة الأساسية وحدها): لا سعر دفتر له فلا فرق يُحسب.
    """
    fc_balance, book_value = _fx_book_state(account, as_of)
    if fc_balance <= 0 or book_value <= 0:
        return None, fc_balance
    return (book_value / fc_balance).quantize(Decimal("0.000001")), fc_balance


def resolve_transfer_legs(
    *,
    company,
    from_account,
    to_account,
    amount=None,
    amount_fc=None,
    exchange_rate=None,
    from_amount=None,
    to_amount=None,
    transfer_date=None,
):
    """أطراف التحويل ومبالغها الأساسية وفرق العملة المحقق (بند ٥٠).

    عملة واحدة: كما كان بالحرف — لا سعر ولا فرق، والطرفان بالمبلغ نفسه.

    عملتان مختلفتان: سعر الصرف إلزامي وأكبر من صفر، ومعناه بعملة الشركة
    لكل وحدة من الطرف الأجنبي (عملة الوجهة إن كانت أجنبية، وإلا عملة
    المصدر):
    • الوجهة بعملة الشركة: المستلم = مبلغ المصدر × السعر.
    • الوجهة أجنبية والمصدر بعملة الشركة: المستلم = مبلغ المصدر ÷ السعر
      (لا فرق: الشركة تشتري عملة بما دفعته بالضبط).
    • عملتان أجنبيتان مختلفتان: المستلم يُدخل بعملته، وقيمته الأساسية
      بسعر الوجهة.
    المصدر الأجنبي يُستهلك بسعر دفتره لا بسعر التحويل، والفرق بين قيمة
    المستلم (سعر التحويل) وقيمة الخارج (سعر الدفتر) فرق عملة محقق على
    حساب فروق العملة. مصدر بلا رصيد أجنبي مُسجَّل لا سعر دفتر له: يُستهلك
    بسعر التحويل نفسه فلا فرق — نفس سلوك ما قبل بند ٥٠.
    """
    base_currency = company.currency_id
    from_currency = from_account.currency_id or base_currency
    to_currency = to_account.currency_id or base_currency
    same_currency = from_currency == to_currency
    amount = _money(amount) if amount not in (None, "") else None
    amount_fc = _money(amount_fc) if amount_fc not in (None, "") else None
    rate = _money(exchange_rate) if exchange_rate not in (None, "") else None
    from_native = _money(from_amount) if from_amount not in (None, "") else None
    to_native = _money(to_amount) if to_amount not in (None, "") else None
    if same_currency:
        # تحويل أحد طرفيه بعملة أجنبية: المبلغ الأجنبي وسعر الصرف إلزاميان.
        # المبلغ الأساسي وحده لا يُقيَّم لاحقًا بسعر الإقفال فيبقى خارج
        # إعادة التقييم ويصير الفرق بين الدفاتر والرصيد الأجنبي صامتًا.
        if from_currency != base_currency:
            # المساران: إنشاء بمسودة تحمل المبلغ الأجنبي (amount_fc)، أو ترحيل
            # مسودة تحمل طرفيها (from_amount/to_amount). كلاهما يعني المبلغ الأجنبي.
            if amount_fc is None:
                amount_fc = from_native if from_native is not None else to_native
            if amount_fc is None or rate is None:
                raise ValueError(
                    "تحويل بعملة أجنبية يحتاج المبلغ الأجنبي وسعر الصرف — المبلغ الأساسي وحده لا يمكن تقييمه."
                )
            if amount_fc <= 0 or rate <= 0:
                raise ValueError("المبلغ الأجنبي وسعر الصرف يجب أن يكونا أكبر من صفر.")
            expected = (amount_fc * rate).quantize(Decimal("0.01"))
            if amount is not None and expected != amount:
                raise ValueError(f"المبلغ الأساسي ({amount}) لا يساوي المبلغ الأجنبي × سعر الصرف ({expected}).")
            return {
                "amount": expected,
                "amount_fc": amount_fc,
                "exchange_rate": rate.quantize(Decimal("0.000001")),
                "from_amount": amount_fc,
                "to_amount": amount_fc,
                "to_base_amount": expected,
                "fx_difference": Decimal("0.00"),
            }
        if amount_fc is not None or rate is not None:
            raise ValueError("المبلغ الأجنبي وسعر الصرف للتحويلات التي أحد طرفيها بعملة أجنبية فقط.")
        if amount is None:
            amount = from_native if from_native is not None else to_native
        if amount is None or amount <= 0:
            raise ValueError("المبلغ يجب أن يكون أكبر من صفر.")
        return {
            "amount": amount,
            "amount_fc": None,
            "exchange_rate": None,
            "from_amount": amount,
            "to_amount": amount,
            "to_base_amount": amount,
            "fx_difference": Decimal("0.00"),
        }
    # ——— عملتان مختلفتان ———
    if rate is None:
        raise ValueError("التحويل بين عملتين مختلفتين يحتاج سعر الصرف.")
    rate = rate.quantize(Decimal("0.000001"))
    if rate <= 0:
        raise ValueError("سعر الصرف يجب أن يكون أكبر من صفر.")
    if from_native is None:
        from_native = amount_fc if (from_currency != base_currency and amount_fc is not None) else amount
    if from_native is None or from_native <= 0:
        raise ValueError("مبلغ الحساب المصدر يجب أن يكون أكبر من صفر.")
    to_foreign = to_currency != base_currency
    if to_foreign:
        if to_native is None:
            if from_currency == base_currency:
                to_native = (from_native / rate).quantize(Decimal("0.01"))
            else:
                raise ValueError("التحويل بين عملتين أجنبيتين مختلفتين يحتاج مبلغ الحساب المستلم بعملته.")
        if to_native <= 0:
            raise ValueError("المبلغ المستلم يجب أن يكون أكبر من صفر.")
        to_base = (to_native * rate).quantize(Decimal("0.01"))
    else:
        expected = (from_native * rate).quantize(Decimal("0.01"))
        if to_native is None:
            to_native = expected
        elif to_native != expected:
            raise ValueError(f"المبلغ المستلم ({to_native}) لا يساوي مبلغ المصدر × سعر الصرف ({expected}).")
        to_base = to_native
    book_rate = None
    if from_currency != base_currency:
        book_rate, fc_balance = _transfer_book_rate(from_account, transfer_date)
        if book_rate is not None and from_native > fc_balance:
            raise ValueError(
                f"الرصيد الأجنبي في خزينة «{from_account.name}» لا يكفي: المتاح {fc_balance} والمطلوب {from_native} — "
                "لا يُسحب أكثر من المتاح."
            )
    # لا سعر دفتر مُسجَّل: التحويل نفسه هو التقييم، فلا فرق يُختلق.
    amount_out = to_base if book_rate is None else (from_native * book_rate).quantize(Decimal("0.01"))
    return {
        "amount": amount_out,
        "amount_fc": from_native if from_currency != base_currency else to_native,
        "exchange_rate": rate,
        "from_amount": from_native,
        "to_amount": to_native,
        "to_base_amount": to_base,
        "fx_difference": (to_base - amount_out).quantize(Decimal("0.01")),
    }


def create_treasury_transfer_draft(
    *,
    company,
    from_account,
    to_account,
    amount=None,
    transfer_date,
    amount_fc=None,
    exchange_rate=None,
    from_amount=None,
    to_amount=None,
    description="",
    created_by=None,
    audit=True,
) -> TreasuryTransfer:
    """مسودة تحويل بلا قيد ولا تحريك رصيد — عليها يُنشأ طلب
    الاعتماد المالي (TREASURY_TRANSFER) قبل الترحيل."""
    transfer_date = _require_date(transfer_date, "تاريخ التحويل")
    if from_account.pk == to_account.pk:
        raise ValueError("لا يمكن التحويل من الحساب إلى نفسه.")
    for account in (from_account, to_account):
        if account.company_id != company.pk:
            raise ValueError("حساب الخزينة لا ينتمي إلى هذه الشركة.")
    legs = resolve_transfer_legs(
        company=company,
        from_account=from_account,
        to_account=to_account,
        amount=amount,
        amount_fc=amount_fc,
        exchange_rate=exchange_rate,
        from_amount=from_amount,
        to_amount=to_amount,
        transfer_date=transfer_date,
    )
    draft = TreasuryTransfer.objects.create(
        company=company,
        from_account=from_account,
        to_account=to_account,
        amount=legs["amount"],
        amount_fc=legs["amount_fc"],
        exchange_rate=legs["exchange_rate"],
        from_amount=legs["from_amount"],
        to_amount=legs["to_amount"],
        to_base_amount=legs["to_base_amount"],
        fx_difference=legs["fx_difference"],
        transfer_date=transfer_date,
        description=description or "",
        status=TreasuryTransfer.Status.DRAFT,
        created_by=created_by,
    )
    if audit:
        # مسودة تُحفظ للاعتماد: حدث إنشاء بذاته. الترحيل الفوري يسجّل post وحده.
        _log_treasury_transfer(draft, created_by, "create")
    return draft


@transaction.atomic
def post_existing_treasury_transfer(transfer, *, created_by=None, confirm_negative_treasury=None) -> TreasuryTransfer:
    """ترحيل مسودة تحويل قائمة — بوابة الاعتماد داخل الترحيل."""
    locked_transfer = TreasuryTransfer.objects.select_for_update().get(pk=transfer.pk)
    if locked_transfer.status != TreasuryTransfer.Status.DRAFT:
        raise ValueError("التحويل مرحّل بالفعل.")
    posted = _execute_treasury_transfer(
        locked_transfer, confirm_negative_treasury=confirm_negative_treasury, created_by=created_by
    )
    _log_treasury_transfer(posted, created_by, "post")
    return posted


def _transfer_entry_lines(sender, receiver, amount, to_base_amount, fx_difference, company):
    """أسطر قيد التحويل بين خزينتين.

    مدين المستقبِل بقيمة ما استلمه بعملة الشركة، ودائن المرسِل بقيمة ما خرج
    من دفتره. عملتان مختلفتان: القيمتان تختلفان بمقدار الفرق بين سعر التحويل
    وسعر الدفتر، وهذا الفرق فرق عملة محقق يُقيَّد على حساب فروق العملة
    (ربحًا 4710 أو خسارة 5710 حسب الربط) — لا إيراد ولا مصروف تشغيلي.
    """
    lines = [
        # كل سطر على فرع حسابه: التحويل بين فرعين لا يُسند كله
        # لفرع المرسِل في تقارير الفروع.
        {"account": receiver.account, "debit": to_base_amount, "credit": Decimal("0"), "branch": receiver.branch},
        {"account": sender.account, "debit": Decimal("0"), "credit": amount, "branch": sender.branch},
    ]
    if fx_difference:
        from accounting.services import linked_account

        if fx_difference > 0:
            lines.append(
                {
                    "account": linked_account(company, "realized_fx_gain_account"),
                    "debit": Decimal("0"),
                    "credit": fx_difference,
                    "branch": sender.branch,
                }
            )
        else:
            lines.append(
                {
                    "account": linked_account(company, "realized_fx_loss_account"),
                    "debit": abs(fx_difference),
                    "credit": Decimal("0"),
                    "branch": sender.branch,
                }
            )
    return lines


def _execute_treasury_transfer(transfer, *, confirm_negative_treasury=None, created_by=None) -> TreasuryTransfer:
    company = transfer.company
    transfer_date = assert_not_future(transfer.transfer_date, label="تاريخ تحويل الخزينة", today=clock_today())
    description = transfer.description
    # الأطراف والمبالغ الأساسية وفرق العملة تُحسب عند الترحيل لا في المسودة:
    # سعر دفتر المصدر الأجنبي يتحرك بإعادة التقييم بين المسودة والترحيل،
    # فحسابه وقت القيد هو الصحيح. نفس مدخلات المسودة محفوظة عليها.
    legs = resolve_transfer_legs(
        company=company,
        from_account=transfer.from_account,
        to_account=transfer.to_account,
        # المسودة المحفوظة مباشرة (بلا الخدمة) قد تحمل المبلغ الأساسي وحده —
        # فيبقى مقبولًا كما كان، والمسودة الجديدة تحمل طرفيها بعملتيهما.
        amount=transfer.amount,
        amount_fc=transfer.amount_fc,
        from_amount=transfer.from_amount,
        to_amount=transfer.to_amount,
        exchange_rate=transfer.exchange_rate,
        transfer_date=transfer_date,
    )
    amount = legs["amount"]
    to_base_amount = legs["to_base_amount"]
    fx_difference = legs["fx_difference"]
    if (
        legs["amount"] != transfer.amount
        or transfer.to_base_amount != to_base_amount
        or transfer.fx_difference != fx_difference
    ):
        transfer.amount = legs["amount"]
        transfer.to_base_amount = to_base_amount
        transfer.fx_difference = fx_difference
        transfer.from_amount = legs["from_amount"]
        transfer.to_amount = legs["to_amount"]
        transfer.save(update_fields=["amount", "to_base_amount", "fx_difference", "from_amount", "to_amount"])
    # بوابة الاعتماد قبل أي قيد أو تحريك رصيد: طلب مفتوح/مرفوض
    # بلا اعتماد يغطي المبلغ يحظر الترحيل (بلا طلب = لا بوابة،
    # كحركة الخزينة تمامًا).
    from approvals.models import FinancialApprovalRequest
    from approvals.services import assert_approval_gate

    assert_approval_gate(transfer, FinancialApprovalRequest.DocType.TREASURY_TRANSFER)
    locked = {
        account.pk: account
        for account in TreasuryAccount.objects.select_for_update()
        .filter(pk__in=(transfer.from_account_id, transfer.to_account_id))
        .order_by("pk")
    }
    sender = locked[transfer.from_account_id]
    receiver = locked[transfer.to_account_id]
    # النشاط من الصف المقفل لا الكائن الممرَّر: حساب عُطِّل بين
    # التحميل والقفل لا يقبل تحويلًا.
    for account in (sender, receiver):
        if not account.is_active:
            raise ValueError(f"حساب الخزينة «{account.name}» غير نشط.")
    # طرفا التحويل كلاهما لا يقبلان حركة في يوم مقفول: التحويل يخرج من
    # صندوق مقفول ويدخل آخر، فكلا الدفترين يتغيّر.
    from .daily_closing import assert_treasury_day_open

    for account in (sender, receiver):
        assert_treasury_day_open(account, transfer_date)

    confirmed_negative = None
    # رصيد الأستاذ حتى تاريخ التحويل لا الحقل المخزَّن (الذي يشمل حركات
    # مستقبلية): نفس بوابة الحركات، فلا تُرفض تحويلة صحيحة لأن صرفًا
    # مستقبليًا خفّض الرصيد المخزَّن، ولا تمرّ تحويلة تجعل تاريخها سالبًا.
    available = available_balance_as_of(sender, transfer_date)
    if available < amount:
        negative_flag = coerce_confirm_flag(confirm_negative_treasury)
        confirmed = negative_treasury_confirmed() if negative_flag is None else negative_flag
        if not confirmed:
            raise NegativeTreasuryConfirmationRequired(
                [
                    {
                        "account_code": sender.account.code,
                        "account_name": sender.name,
                        "current_balance": available,
                        "resulting_balance": available - amount,
                        "entry_date": transfer_date,
                    }
                ]
            )
        confirmed_negative = {
            "account_code": sender.account.code,
            "account_name": sender.name,
            "current_balance": str(available),
            "resulting_balance": str(available - amount),
            "entry_date": str(transfer_date),
        }

    entry = post_journal(
        company=company,
        entry_date=transfer_date,
        description=description or f"تحويل من {sender.name} إلى {receiver.name}",
        lines=_transfer_entry_lines(sender, receiver, amount, to_base_amount, fx_difference, company),
        source_type="treasury_transfer",
        created_by=created_by,
        confirm_negative_treasury=confirm_negative_treasury,
        branch=sender.branch,
    )
    transfer.journal_entry = entry
    transfer.status = TreasuryTransfer.Status.POSTED
    transfer.save(update_fields=["journal_entry", "status"])
    sender.current_balance -= amount
    sender.save(update_fields=["current_balance"])
    receiver.current_balance += to_base_amount
    receiver.save(update_fields=["current_balance"])
    if confirmed_negative:
        log_action(
            user=created_by,
            company=company,
            action="confirm_negative_treasury",
            resource_type="treasury_transfer",
            object_id=transfer.pk,
            label=sender.name,
            details={"warnings": [confirmed_negative]},
        )
    return transfer


@transaction.atomic
def reverse_treasury_transfer(transfer, *, created_by=None, confirm_negative_treasury=None) -> TreasuryTransfer:
    """عكس تحويل مرحّل: قيد عكسي وردّ الرصيدين (عبر خطاف reverse_journal)."""
    locked = TreasuryTransfer.objects.select_for_update().get(pk=transfer.pk)
    if locked.status != TreasuryTransfer.Status.POSTED:
        raise ValueError("التحويل معكوس أصلًا.")
    if locked.journal_entry_id is None:
        raise ValueError("التحويل بلا قيد مرحّل.")
    reversal = reverse_journal(
        locked.journal_entry,
        created_by=created_by,
        confirm_negative_treasury=confirm_negative_treasury,
    )
    locked.refresh_from_db()
    if locked.reversal_entry_id is None:
        locked.reversal_entry = reversal
        locked.save(update_fields=["reversal_entry"])
    _log_treasury_transfer(locked, created_by, "reverse")
    return locked


DOCUMENT_TREASURY_SCREENS = (
    # (اسم علاقة الحركة بالمستند، شاشة المستند التي تُعكس منها)
    ("custody_issue", "شاشة العهد"),
    ("custody_issue_reversal", "شاشة العهد"),
    ("custody_settlement_return", "شاشة تسويات العهد"),
    ("custody_settlement_reversal", "شاشة تسويات العهد"),
    ("petty_cash_settlement", "شاشة النثريات"),
    ("petty_cash_settlement_reversal", "شاشة النثريات"),
    ("petty_cash_funding", "شاشة النثريات"),
    ("fx_source", "شاشة مستندات العملة"),
    ("fx_reversal", "شاشة مستندات العملة"),
)


def treasury_transaction_document_screen(txn):
    """شاشة المستند الذي أنشأ حركة الخزينة، أو None لحركة يدوية.

    حركة الخزينة الناتجة عن مستند تشغيلي (صرف عهدة، مرتجع تسوية عهدة،
    تسوية/تمويل صندوق نثريات، مستند عملة أجنبية) لا تُعكس من شاشة
    الخزينة ولا من دفتر اليومية: عكسها هناك يعكس القيد ويردّ الرصيد
    ويترك المستند قائمًا، فيُعكس المستند بعدها من شاشته فيُنشئ حركة
    مقابلة ثانية — فيردّ النقد مرتين ويبقى المستند والدفتر متناقضين.
    عكس المستند من شاشته يحرّك الحركة والقيد والمستند معًا.
    """
    if txn is None:
        return None
    for accessor, screen in DOCUMENT_TREASURY_SCREENS:
        if getattr(txn, accessor, None) is not None:
            return screen
    return None


# شاشة المستند لكل تطبيق يربط مستنداته بحركة خزينة (علاقة عكسية على
# TreasuryTransaction). الحارس العام يكتشف العلاقات من نموذج البيانات
# نفسه فلا يفوته مستند يُضاف لاحقًا؛ هذا الجدول للرسالة فقط.
_DOCUMENT_APP_SCREENS = {
    "hr": "شاشات الموارد البشرية (الرواتب والسلف والمكافآت والرحلات)",
    "assets": "شاشة الأصول الثابتة",
    "accruals": "شاشة المستحقات والمدفوعات مقدمًا",
    "cash_commitments": "شاشة الالتزامات النقدية",
    "procurement": "شاشة المرتجعات النقدية في المشتريات والمبيعات",
    "retail": "شاشة المبيعات (إيصالات العملاء والدفعات المقدمة)",
    "purchasing": "شاشة المشتريات (دفعات الموردين والدفعات المقدمة)",
    "logistics": "شاشات اللوجستيات",
    "medical": "شاشة الزيارات الطبية",
    "contracting": "شاشات المقاولات",
    "restaurant": "شاشة طلبات المطعم",
    "treasury": "شاشة مستندات العملة",
    "custody": "شاشة العهد",
    "petty_cash": "شاشة النثريات",
}

_document_relations_cache = None

# مستند بلا حقل عكس لكنه لا يُعاد بعد عكس حركته (لا مسار بديل لإلغاء
# الدفع): طلب المطعم المدفوع يبقى PAID مربوطًا بحركة معكوسة.
_DOCUMENTS_BLOCKED_WITHOUT_REVERSAL_PATH = frozenset({"restaurant.restaurantorder"})

# مستندات لها مسار عكس/إلغاء من شاشتها لكنه لا يُسمّى reversal* في الحقول،
# فيفوته الاكتشاف الآلي (الذي يقرأ أسماء الحقول). بلا إعلانها هنا تُعكس
# حركتها من شاشة الخزينة أو اليومية فيرجع النقد ويبقى المستند قائمًا
# بمستحق، ثم يرفض مسار المستند لأنه يجد الحركة معكوسة — فلا مطابقة بين
# المستند والدفاتر ولا سبيل للإصلاح. القيمة اسم الشاشة في رسالة الرفض.
_DOCUMENTS_WITH_OWN_CANCEL_PATH = {
    "accruals.prepayment": "شاشة المقدمات والمستحقات",
    "hr.employeeloan": "شاشات الموارد البشرية (السلف)",
    "logistics.drivercustody": "شاشة العهد",
    "logistics.insurancerelease": "شاشة صرف التأمين/الادخار",
    "logistics.owneradvance": "شاشة الدفعات المقدمة",
    "logistics.ownersettlement": "شاشة تسويات أصحاب العربيات",
    "logistics.tripexpense": "شاشة مصروفات الرحلات",
    "petty_cash.pettycashfund": "شاشة النثريات (تمويل الصندوق)",
    "procurement.customerrefund": "شاشة مرتجعات المشتريات",
    "procurement.supplierrefund": "شاشة مرتجعات المشتريات",
    "purchasing.supplieradvance": "شاشة دفعات الموردين المقدمة",
    "retail.customeradvance": "شاشة الدفعات المقدمة للعملاء",
}


def _document_has_own_reversal_path(model):
    """هل للمستند مسار عكس خاص به؟ (حقل reversal* في نموذجه).

    المنع من شاشة الخزينة لا معنى له إلا حين يوجد مسار بديل يُوجَّه إليه
    المستخدم؛ مستند بلا مسار عكس تُترك حركته تُعكس من الخزينة كما كانت.
    """
    if model._meta.label_lower in _DOCUMENTS_BLOCKED_WITHOUT_REVERSAL_PATH:
        return True
    if model._meta.label_lower in _DOCUMENTS_WITH_OWN_CANCEL_PATH:
        return True
    return any("reversal" in f.name for f in model._meta.get_fields())


def _document_relations():
    """علاقات المستندات بحركة الخزينة: كل علاقة عكسية من تطبيق آخر.

    الحراسة تشمل كل مستند بلا استثناء، لا المستندات التي في نموذجها حقل
    `reversal*` فقط: سلفة موظف أو مصروف رحلة أو دفعة مقدمة بلا حقل عكس
    كانت حركتها تُعكس من شاشة الخزينة فيرد النقد ويبقى المستند قائمًا
    ومربوطًا بحركة معكوسة، ولا مسار لإصلاحه من شاشته. القاعدة: حركة
    المستند تُعكس بعكس/إلغاء المستند نفسه، فالمستند والحركة والقيد
    يُعكسون معًا أو لا شيء.
    """
    global _document_relations_cache
    if _document_relations_cache is None:
        _document_relations_cache = list(TreasuryTransaction._meta.related_objects)
    return _document_relations_cache


def treasury_transaction_owner_screen(txn):
    """شاشة أي مستند تشغيلي يملك حركة الخزينة هذه، أو None لحركة يدوية.

    أوسع من treasury_transaction_document_screen (عهدة/نثريات/عملة): يشمل
    كل مستند يحمل مفتاحًا إلى الحركة (طلب مطعم، تحصيل مقاولات، دفعة
    مقاول باطن، مرتبات، سلف، دفعات طبية، مرتجعات نقدية، لوجستيات…).
    عكس الحركة من شاشة الخزينة أو اليومية كان يرد النقد ويترك المستند
    مدفوعًا ومربوطًا بحركة معكوسة. يُستخدم في بوابتي الخزينة واليومية
    فقط؛ المستندات نفسها تعكس حركتها داخليًا.
    """
    if txn is None:
        return None
    screen = treasury_transaction_document_screen(txn)
    if screen is not None:
        return screen
    # مستند مربوط بقيد الحركة لا بحركة الخزينة (تسوية إقرار القيمة
    # المضافة تحمل settlement_entry لا مفتاحًا للحركة): بلا هذا الفحص
    # تُحسب حركتها «حركة يدوية» فتُعكس من شاشة الخزينة فيرجع النقد ويرجع
    # 2100 دائنًا والإقرار يبقى حاملًا قيد تسوية معكوس فيرفض أي تسوية تانية.
    if txn.journal_entry_id is not None:
        from accounting.services import document_owned_journal_screen

        journal_screen = document_owned_journal_screen(txn.journal_entry)
        if journal_screen is not None:
            return journal_screen
    for rel in _document_relations():
        if rel.related_model._default_manager.filter(**{rel.field.name: txn.pk}).exists():
            label = rel.related_model._meta.label_lower
            return _DOCUMENTS_WITH_OWN_CANCEL_PATH.get(label) or _DOCUMENT_APP_SCREENS.get(
                rel.related_model._meta.app_label, "شاشة المستند"
            )
    return None


def _assert_document_owned_transaction_reversed_from_document(txn):
    screen = treasury_transaction_owner_screen(txn)
    if screen is not None:
        raise ValueError(
            f"هذه حركة ناتجة عن مستند — اعكس أو ألغِ المستند من {screen} ليُعكس المستند وحركته وقيده معًا، "
            "لا من حركة الخزينة."
        )


@transaction.atomic
def reverse_treasury_transaction(
    txn, *, created_by=None, confirm_negative_treasury=None, from_document=False
) -> TreasuryTransaction:
    """عكس حركة خزينة مرحّلة: قيد عكسي يعيد رصيد الحساب كما كان.

    الحركة اليدوية كانت بلا أي مسار عكس (التحويل فقط له عكس)، فخطأ في
    قبض/صرف لا يُصحَّح إلا بقيد يدوي خارج الخزينة. القيد العكسي يمرّ على
    reverse_journal فيعكس الرصيد ويحفظ الأثر. الحركة لا تُعكس مرتين.

    القيد والرصيد والسجل في معاملة واحدة: reverse_journal تثبّت
    معاملتها الفرعية، فبلا هذا الالتفاف كان فشلُ السجل بعدها (أو أي
    خطوة تالية) يترك العكس مطبَّقًا بلا أثر تدقيقي.
    """
    locked = TreasuryTransaction.objects.select_for_update(of=("self",)).select_related("journal_entry").get(pk=txn.pk)
    # from_document: المسار الوحيد المشروع لعكس حركة مستند — يمرّ من خدمة
    # إلغاء المستند نفسها، فالمستند وحركته وقيده يُعكسون معًا في معاملة
    # واحدة. أي مستدعٍ آخر يُمنع ويُوجَّه لشاشة المستند.
    if not from_document:
        _assert_document_owned_transaction_reversed_from_document(locked)
    if locked.journal_entry_id is None:
        raise ValueError("الحركة بلا قيد مرحّل — لا شيء يُعكس.")
    if locked.journal_entry.status != "POSTED":
        raise ValueError("الحركة معكوسة بالفعل.")
    if JournalEntry.objects.filter(
        company=locked.company, source_type="treasury_reversal", source_id=str(locked.pk)
    ).exists():
        raise ValueError("الحركة معكوسة بالفعل.")
    reversal = reverse_journal(
        locked.journal_entry,
        created_by=created_by,
        confirm_negative_treasury=confirm_negative_treasury,
        _document_reversal=from_document,
    )
    if reversal is not None:
        reversal.source_type = "treasury_reversal"
        reversal.source_id = str(locked.pk)
        reversal.save(update_fields=["source_type", "source_id"])
    locked.refresh_from_db()
    log_action(
        user=created_by,
        company=locked.company,
        action="reverse",
        resource_type="treasury_transaction",
        object_id=locked.pk,
        label=locked.treasury_account.name,
        details={"amount": str(locked.amount), "kind": locked.kind},
    )
    return locked


def _log_treasury_posting(txn, user):
    """ترحيل حركة خزينة: من رحّلها وبأي مبلغ ونوع وعلى أي حساب."""
    log_action(
        user=user,
        company=txn.company,
        action="post",
        resource_type="treasury_transaction",
        object_id=txn.pk,
        label=f"{txn.treasury_account.name} — {txn.get_kind_display()}",
        details={
            "amount": str(txn.amount),
            "kind": txn.kind,
            "transaction_date": str(txn.transaction_date),
        },
    )


def _log_treasury_transfer(transfer, user, action):
    """تحويل خزينة: إنشاء مسودة أو ترحيل أو عكس — بالحسابين والمبلغ."""
    log_action(
        user=user,
        company=transfer.company,
        action=action,
        resource_type="treasury_transfer",
        object_id=transfer.pk,
        label=f"{transfer.from_account.name} ← {transfer.to_account.name}",
        details={
            "amount": str(transfer.amount),
            "from_account": transfer.from_account_id,
            "to_account": transfer.to_account_id,
            "transfer_date": str(transfer.transfer_date),
            "from_amount": str(transfer.from_amount) if transfer.from_amount is not None else None,
            "to_amount": str(transfer.to_amount) if transfer.to_amount is not None else None,
            "exchange_rate": str(transfer.exchange_rate) if transfer.exchange_rate is not None else None,
            "to_base_amount": str(transfer.to_base_amount) if transfer.to_base_amount is not None else None,
            "fx_difference": str(transfer.fx_difference),
        },
    )


def _negative_log_branch_ids(log, warning):
    """فروع حركة سالبة مؤكدة من مستندها الأصلي (التدقيق بلا فرع).

    حركة خزينة: فرع خزينتها. تحويل: فرع المرسِل (هو السالب).
    قيد: فرع القيد أو فروع سطور حساب النقدية فيه.
    """
    if warning.get("branch_id"):
        return {warning["branch_id"]}
    if log.object_id is None:
        return set()
    if log.resource_type == "treasury_transaction":
        txn = TreasuryTransaction.objects.filter(pk=log.object_id).select_related("treasury_account").first()
        return {txn.treasury_account.branch_id} if txn and txn.treasury_account.branch_id else set()
    if log.resource_type == "treasury_transfer":
        transfer = TreasuryTransfer.objects.filter(pk=log.object_id).select_related("from_account").first()
        return {transfer.from_account.branch_id} if transfer and transfer.from_account.branch_id else set()
    if log.resource_type == "journal_entry":
        from accounting.models import JournalEntry

        entry = JournalEntry.objects.filter(pk=log.object_id).first()
        if entry is None:
            return set()
        if entry.branch_id:
            return {entry.branch_id}
        return set(
            entry.lines.filter(account__code=warning.get("account_code"), branch__isnull=False).values_list(
                "branch_id", flat=True
            )
        )
    return set()


def weekly_negative_treasury_report(company, *, days=7, end=None, branch=None) -> dict:
    """تقرير أسبوعي: الحركات المؤكَّدة التي أنزلت الخزينة تحت الصفر.

    المصدر سجل التدقيق (confirm_negative_treasury) — كل تأكيد مسجل
    بمن أكّده ومتى والحساب والرصيد قبل/بعد، فلا حركة سالبة مؤكدة
    خارج التقرير. ``days`` نافذة التقرير (افتراضيًا أسبوع).
    branch: حركات فرع واحد وحده — مستخدم فرع لا يرى سالب فرع آخر؛
    حركة بلا فرع معروف لا تظهر إلا في تقرير الشركة كلها (None).
    """

    from audit.models import AuditLog

    end = end or timezone.now()
    start = end - datetime.timedelta(days=days)
    # بند ٢١٣: التقرير عن الحركات التي وقعت في الأسبوع، لا عن التأكيدات التي
    # سُجّلت فيه. نافذة السجل تُوسَّع (تأكيد متأخر لحركة داخل الأسبوع) ثم
    # يُرشَّح كل سطر بتاريخ الحركة نفسه.
    scan_start = start - datetime.timedelta(days=30)
    # حدود النافذة بالتاريخ المحلي لا UTC: بين منتصف الليل المحلي وتوقيت
    # UTC يعطي end.date() يوم الأمس، فتُستبعد حركات «اليوم» من التقرير.
    window_from = timezone.localtime(start).date().isoformat()
    window_to = timezone.localtime(end).date().isoformat()
    logs = (
        AuditLog.objects.filter(
            company=company,
            action="confirm_negative_treasury",
            created_at__gte=scan_start,
            created_at__lte=end,
        )
        .select_related("user")
        .order_by("-created_at")
    )
    rows = []
    for log in logs:
        # قيد حركة/تحويل خزينة يسجّل تأكيده بنفسه (treasury_transaction/
        # treasury_transfer) وpost_journal يسجّل القيد نفسه ثانية —
        # عدّ الاثنين يضاعف الحركة الواحدة في التقرير.
        if log.resource_type == "journal_entry" and log.object_id is not None:
            from accounting.models import JournalEntry

            entry = JournalEntry.objects.filter(pk=log.object_id).first()
            if entry is not None and (
                getattr(entry, "treasury_transaction", None) is not None
                or getattr(entry, "treasury_transfer", None) is not None
            ):
                continue
        for warning in (log.details or {}).get("warnings", []):
            branch_ids = _negative_log_branch_ids(log, warning)
            if branch is not None and branch.pk not in branch_ids:
                continue
            entry_date = warning.get("entry_date")
            if entry_date:
                if not (window_from <= str(entry_date) <= window_to):
                    continue
            elif not (window_from <= local_date(log.created_at).isoformat() <= window_to):
                # سجل قديم بلا تاريخ حركة محفوظ: يُحكم بوقت التأكيد كما كان.
                continue
            rows.append(
                {
                    "confirmed_at": log.created_at.isoformat(),
                    "confirmed_by": log.user.username if log.user else None,
                    "journal_label": log.label,
                    "account_code": warning.get("account_code"),
                    "account_name": warning.get("account_name"),
                    "branch_id": next(iter(branch_ids)) if len(branch_ids) == 1 else None,
                    "current_balance": warning.get("current_balance"),
                    "resulting_balance": warning.get("resulting_balance"),
                    "entry_date": warning.get("entry_date"),
                }
            )
    return {
        "days": days,
        "branch_id": branch.pk if branch is not None else None,
        "date_from": start.date().isoformat(),
        "date_to": end.date().isoformat(),
        "count": len(rows),
        "rows": rows,
    }


# ---------------------------------------------------------------------------
# حركات الخزينة بالعملات الأجنبية: مسودة بمعاينة ← ترحيل صريح ← عكس،
# وفروق عملة غير محققة في حساب منفصل (4720/5720).
# ---------------------------------------------------------------------------

FX_GAIN_UNREALIZED = "4720"
FX_LOSS_UNREALIZED = "5720"


def compute_fx_base(amount_fc, exchange_rate):
    """المبلغ الأساسي = الأجنبي × سعر الصرف، مقرّبًا للقرش."""
    amount_fc = _money(amount_fc)
    rate = _money(exchange_rate)
    if amount_fc <= 0:
        raise ValueError("المبلغ بالعملة الأجنبية يجب أن يكون أكبر من صفر.")
    if rate <= 0:
        raise ValueError("سعر الصرف يجب أن يكون أكبر من صفر.")
    base = (amount_fc * rate).quantize(Decimal("0.01"))
    if base <= 0:
        raise ValueError("المبلغ الأساسي المحسوب صفر — راجع المبلغ وسعر الصرف.")
    return amount_fc, rate, base


def preview_treasury_fx(
    *,
    company,
    treasury_account,
    kind,
    currency,
    amount_fc,
    exchange_rate,
    transaction_date=None,
):
    """معاينة بلا كتابة: المبلغ الأساسي وأثر الرصيد قبل الترحيل."""
    amount_fc, rate, base = compute_fx_base(amount_fc, exchange_rate)
    if treasury_account.company_id != company.pk:
        raise ValueError("حساب الخزينة لا ينتمي إلى هذه الشركة.")
    balance_before = treasury_account.current_balance
    balance_after = balance_before + base if kind == TreasuryTransaction.Kind.RECEIPT else balance_before - base
    return {
        "base_amount": str(base),
        "amount_fc": str(amount_fc),
        "exchange_rate": str(rate),
        "currency_code": currency.code,
        "kind": kind,
        "transaction_date": str(transaction_date or clock_today()),
        "balance_before": str(balance_before),
        "balance_after": str(balance_after),
        "negative_warning": balance_after < 0,
    }


def _log_treasury_fx(doc, user, action):
    """حركة خزينة بعملة أجنبية: المبلغ الأجنبي وسعره والمبلغ الأساسي."""
    log_action(
        user=user,
        company=doc.company,
        action=action,
        resource_type="treasury_fx",
        object_id=doc.pk,
        label=f"{doc.treasury_account.name} — {doc.amount_fc} {doc.currency.code}",
        details={
            "amount_fc": str(doc.amount_fc),
            "exchange_rate": str(doc.exchange_rate),
            "base_amount": str(doc.base_amount),
            "kind": doc.kind,
            "status": doc.status,
        },
    )


@transaction.atomic
def create_treasury_fx(
    *,
    company,
    treasury_account,
    kind,
    currency,
    amount_fc,
    exchange_rate,
    transaction_date,
    description="",
    counterpart_account,
    created_by=None,
    counterpart_book_amount=None,
):
    """ينشئ مسودة حركة بعملة أجنبية — لا حركة خزينة ولا قيد قبل الترحيل."""
    from .models import TreasuryFxTransaction

    amount_fc, rate, base = compute_fx_base(amount_fc, exchange_rate)
    if treasury_account.company_id != company.pk:
        raise ValueError("حساب الخزينة لا ينتمي إلى هذه الشركة.")
    # حركة بعملة أجنبية على حساب بعملة أخرى: رصيد الحساب (بعملته) كان
    # يُنقص بالمبلغ الأساسي للعملة الأجنبية، فيختلط رصيدان بعملتين
    # ويصير الرصيد والمطابقة والفرق غير المحقق أرقامًا بلا معنى.
    if treasury_account.currency_id != currency.pk:
        raise ValueError(
            f"عملة المستند ({currency.code}) لا تطابق عملة حساب الخزينة "
            f"({treasury_account.currency.code if treasury_account.currency_id else 'بلا عملة'}) — "
            "اختر حسابًا بعملة المستند نفسها."
        )
    if counterpart_account.company_id != company.pk:
        raise ValueError("الحساب المقابل لا ينتمي إلى هذه الشركة.")
    if kind not in (TreasuryTransaction.Kind.RECEIPT, TreasuryTransaction.Kind.PAYMENT):
        raise ValueError("نوع الحركة غير صحيح.")
    # ب-2: القيمة الدفترية للمقابل لقبض يُقفل ذمة أجنبية فقط — على
    # الصرف الفرق المحقق يُقاس من سعر دفتر الخزينة (بند ٥٠) فلا معنى لها.
    if counterpart_book_amount not in (None, ""):
        if kind != TreasuryTransaction.Kind.RECEIPT:
            raise ValueError("القيمة الدفترية للطرف المقابل تُدخل على القبض فقط — فرق الصرف يُقاس من سعر دفتر الخزينة.")
        counterpart_book_amount = _money(counterpart_book_amount)
        if counterpart_book_amount <= 0:
            raise ValueError("القيمة الدفترية للطرف المقابل يجب أن تكون أكبر من صفر.")
    else:
        counterpart_book_amount = None
    transaction_date = _require_date(transaction_date, "تاريخ الحركة")
    doc = TreasuryFxTransaction.objects.create(
        company=company,
        treasury_account=treasury_account,
        kind=kind,
        currency=currency,
        amount_fc=amount_fc,
        exchange_rate=rate,
        base_amount=base,
        transaction_date=transaction_date,
        description=description,
        counterpart_account=counterpart_account,
        counterpart_book_amount=counterpart_book_amount,
        created_by=created_by,
    )
    _log_treasury_fx(doc, created_by, "create")
    return doc


@transaction.atomic
def post_treasury_fx(doc, *, created_by=None, confirm_negative_treasury=None):
    """ترحيل مسودة بعملة أجنبية: حركة خزينة بالمبلغ الأساسي وقيدها.

    فرق العملة المحقق يُقيَّد عند الصرف لأن الخزينة تُستهلك بسعر دفترها
    لا بسعر اليوم (بند ٥٠)، وعند القبض الذي يُقفل ذمة أجنبية (ب-2) إذا
    أُدخلت قيمة الذمة الدفترية على المستند: المقابل يُقفل بها والفرق
    عن المبلغ الأساسي ربح/خسارة محققة. قبض بلا قيمة دفترية (لا ذمة
    مقفلة) يبقى مدين الخزينة = دائن الطرف = المبلغ الأساسي. فروق الذمم
    المتتبَّعة بفاتورة تُعالَج أيضًا في مسار الفاتورة والسداد
    (`currency.services`).
    """
    from .models import TreasuryFxTransaction

    doc = (
        TreasuryFxTransaction.objects.select_for_update().select_related("treasury_account", "currency").get(pk=doc.pk)
    )
    if doc.status != TreasuryFxTransaction.Status.DRAFT:
        raise ValueError("لا يُرحَّل إلا مستند مسودة.")
    amount = doc.base_amount
    counterpart_lines = None
    if doc.kind == TreasuryTransaction.Kind.PAYMENT:
        # بند ٥٠: الصرف من خزينة أجنبية يستهلك القيمة الدفترية بسعر الدفتر
        # لا بسعر الصرف، والفرق بينهما فرق عملة محقق يُقيَّد الآن على ربط
        # «أرباح/خسائر فروق عملة محققة» — وإلا بقي الربح المحقق ممحوًا في
        # القيمة الدفترية وضخّم الفرق غير المحقق.
        fc_balance, book_value = _fx_book_state(doc.treasury_account, doc.transaction_date)
        if fc_balance <= 0:
            raise ValueError("لا رصيد أجنبي في الخزينة قبل هذا الصرف — لا يمكن تحديد سعر الدفتر.")
        book_rate = (book_value / fc_balance).quantize(Decimal("0.000001"))
        book_amount = (doc.amount_fc * book_rate).quantize(Decimal("0.01"))
        difference = _money(doc.base_amount - book_amount)
        if difference != 0:
            from accounting.services import linked_account

            field = "realized_fx_gain_account" if difference > 0 else "realized_fx_loss_account"
            fx_account = linked_account(doc.company, field)
            counterpart_lines = [
                {"account": doc.counterpart_account, "debit": doc.base_amount, "credit": Decimal("0")},
                {
                    "account": fx_account,
                    "debit": Decimal("0") if difference > 0 else abs(difference),
                    "credit": abs(difference) if difference > 0 else Decimal("0"),
                },
            ]
            amount = book_amount
    if doc.kind == TreasuryTransaction.Kind.RECEIPT and doc.counterpart_book_amount is not None:
        # ب-2: قبض 1,000$ بسعر 46 يُقفل ذمة دفتريتها 45,000: مدين
        # الخزينة 46,000 / دائن الذمة 45,000 / دائن ربح محقق 1,000.
        # بلا هذا كان الفرق يُدفن في الذمة فتبقى دائنة 1,000 للأبد.
        book_amount = _money(doc.counterpart_book_amount)
        difference = _money(doc.base_amount - book_amount)
        if difference != 0:
            from accounting.services import linked_account

            field = "realized_fx_gain_account" if difference > 0 else "realized_fx_loss_account"
            fx_account = linked_account(doc.company, field)
            counterpart_lines = [
                {"account": doc.counterpart_account, "debit": Decimal("0"), "credit": book_amount},
                {
                    "account": fx_account,
                    "debit": Decimal("0") if difference > 0 else abs(difference),
                    "credit": abs(difference) if difference > 0 else Decimal("0"),
                },
            ]
    # TRE-2: لا سحب أجنبي يفوق المتاح — رصيد سالب خطأ مستخدم لا فرق تقييم.
    fc_available, _book = _fx_book_state(doc.treasury_account, doc.transaction_date)
    if doc.kind == TreasuryTransaction.Kind.PAYMENT and doc.amount_fc > fc_available:
        raise ValueError(
            f"الرصيد الأجنبي في خزينة «{doc.treasury_account.name}» بعملة {doc.currency.code} لا يكفي: "
            f"المتاح {fc_available} والمطلوب {doc.amount_fc} — لا يُسحب أكثر من المتاح."
        )
    txn = post_treasury_transaction(
        company=doc.company,
        treasury_account=doc.treasury_account,
        kind=doc.kind,
        amount=amount,
        transaction_date=doc.transaction_date,
        description=doc.description
        or f"{doc.get_kind_display()} {doc.amount_fc} {doc.currency.code} بسعر {doc.exchange_rate}",
        counterpart_account=doc.counterpart_account,
        counterpart_lines=counterpart_lines,
        created_by=created_by or doc.created_by,
        confirm_negative_treasury=confirm_negative_treasury,
        branch=doc.treasury_account.branch,
        journal_source_type="treasury_fx",
        journal_source_id=str(doc.pk),
    )
    doc.treasury_transaction = txn
    doc.status = TreasuryFxTransaction.Status.POSTED
    doc.save(update_fields=["treasury_transaction", "status"])
    _log_treasury_fx(doc, created_by or doc.created_by, "post")
    return doc


@transaction.atomic
def reverse_treasury_fx(doc, *, created_by=None, confirm_negative_treasury=None):
    """عكس مستند مرحّل: حركة معاكسة بالمبلغ الأساسي نفسه."""
    from .models import TreasuryFxTransaction

    doc = TreasuryFxTransaction.objects.select_for_update().select_related("treasury_account").get(pk=doc.pk)
    if doc.status != TreasuryFxTransaction.Status.POSTED:
        raise ValueError("لا يُعكس إلا مستند مرحّل.")
    opposite = (
        TreasuryTransaction.Kind.PAYMENT
        if doc.kind == TreasuryTransaction.Kind.RECEIPT
        else TreasuryTransaction.Kind.RECEIPT
    )
    # العكس مرآة القيد الأصلي كاملًا: سطور المقابل (بما فيها فرق العملة
    # المحقق قبضًا ب-2 أو صرفًا بند ٥٠) تنعكس مدينًا/دائنًا، لا سطر
    # مقابل واحد بالمبلغ — وإلا بقي الربح/الخسارة المحققة بعد العكس.
    counterpart_lines = None
    original_entry = doc.treasury_transaction.journal_entry if doc.treasury_transaction_id else None
    if original_entry is not None:
        mirror = [
            {"account": line.account, "debit": line.credit, "credit": line.debit}
            for line in original_entry.lines.select_related("account")
            if line.account_id != doc.treasury_account.account_id
        ]
        if len(mirror) > 1:
            counterpart_lines = mirror
    txn = post_treasury_transaction(
        company=doc.company,
        treasury_account=doc.treasury_account,
        kind=opposite,
        amount=_fx_book_amount(doc),
        transaction_date=clock_today(),
        description=f"عكس {doc.get_kind_display()} بعملة أجنبية — {doc.description}"[:500],
        counterpart_account=doc.counterpart_account,
        counterpart_lines=counterpart_lines,
        created_by=created_by or doc.created_by,
        confirm_negative_treasury=confirm_negative_treasury,
        branch=doc.treasury_account.branch,
        # بند ١٣ (مسح الموديولات): قيد العكس كان يحمل نفس نوع مصدر الأصل
        # (`treasury_fx`)، فلا يمكن التمييز بين قيد القبض/الصرف وقيد عكسه.
        journal_source_type="treasury_fx_reversal",
        journal_source_id=str(doc.pk),
    )
    doc.reversal_transaction = txn
    doc.status = TreasuryFxTransaction.Status.REVERSED
    doc.save(update_fields=["reversal_transaction", "status"])
    _log_treasury_fx(doc, created_by or doc.created_by, "reverse")
    return doc


def _fx_document_active_as_of(doc, flips, as_of):
    """هل حركة الخزينة الأجنبية فعّالة في تاريخ معيّن؟

    المستند المعكوس بعد as_of كان فعّالًا في as_of، والمعكوس قبله أو فيه
    ليس فعّالًا. المنطق نفسه المستخدم في available_balance_as_of، فلا
    يخالف التقرير التاريخي رصيد الأستاذ المقروء في التاريخ نفسه.
    """
    from .models import TreasuryFxTransaction

    entry_active = True
    if doc.treasury_transaction_id is not None:
        entry = doc.treasury_transaction.journal_entry
        entry_active = entry_active_as_of(
            doc.treasury_transaction.journal_entry_id,
            flips,
            as_of,
            entry.status if entry is not None else None,
        )
    if doc.status == TreasuryFxTransaction.Status.REVERSED:
        # تاريخ العكس هو الفيصل: عكس بعد as_of يعني أن المستند كان فعّالًا
        # في as_of. وبلا حركة عكس مسجَّلة (بيانات قديمة) يُعامل كملغًى من
        # تاريخه — نفس سلوك الفلتر القديم، فلا يظهر بأثر رجعي.
        reversal = doc.reversal_transaction
        if reversal is None:
            return False
        return reversal.transaction_date > as_of and entry_active
    return doc.status == TreasuryFxTransaction.Status.POSTED and entry_active


def _fx_adjustment_active_as_of(row, flips, as_of):
    """هل قيد إعادة التقييم فعّال في تاريخ معيّن؟ عكس لاحق لا يُسقطه من ماضيه."""
    if row.entry_id is None:
        return True
    return entry_active_as_of(row.entry_id, flips, as_of, row.entry.status)


def _fx_cross_transfers(account, as_of):
    """تحويلات بعملتين مختلفتين مسّت الخزينة وفعّالة في التاريخ (بند ٥٠).

    التحويل بين عملتين كان ممنوعًا، فلا مستندات قديمة تُغيّر حسابها. تحويل
    العملة الواحدة يبقى خارج مكوّنات التقييم كما كان (يُعرض في الجزء غير
    المُعاد تقييمه)، فلا يتغيّر سلوك مستندات موجودة.
    """
    base_currency_id = account.company.currency_id
    if not account.currency_id or account.currency_id == base_currency_id:
        return []
    qs = (
        TreasuryTransfer.objects.filter(company_id=account.company_id, transfer_date__lte=as_of)
        .filter(Q(from_account=account) | Q(to_account=account))
        .exclude(status=TreasuryTransfer.Status.DRAFT)
        .select_related("from_account", "to_account", "journal_entry", "reversal_entry")
    )
    rows = []
    for transfer in qs:
        if transfer.from_account.currency_id == transfer.to_account.currency_id:
            continue
        if transfer.journal_entry_id is None:
            continue
        # عكس بعد التاريخ لا يُسقط المستند من ماضيه: كان فعّالًا في as_of.
        if transfer.status == TreasuryTransfer.Status.REVERSED:
            reversal = transfer.reversal_entry
            if reversal is None or reversal.entry_date <= as_of:
                continue
        rows.append(transfer)
    return rows


def _fx_transfer_position(account, transfer):
    """(حركة الرصيد الأجنبي، حركة القيمة الدفترية) للخزانة من تحويل بعملتين.

    المستلم: يدخل بعملته ومبلغه الأساسي (سعر التحويل). المرسل: يخرج بعملته
    وبقيمته الدفترية (سعر الدفتر) — والفرق بينهما هو فرق العملة المحقق الذي
    رُحّل على حسابه، فمجموع القيمتين لا يساوي صفرًا وهذا هو المقصود.
    """
    if transfer.to_account_id == account.pk:
        return Decimal(transfer.to_amount or 0), Decimal(transfer.to_base_amount or transfer.amount)
    return -Decimal(transfer.from_amount or 0), -Decimal(transfer.amount)


def _fx_book_state(account, as_of):
    """(الرصيد الأجنبي، القيمة الدفترية) لخزينة حتى تاريخ — مكوّنات التقييم نفسها.

    القيمة الدفترية تُبنى من المستندات الأجنبية الفعّالة (بمبلغ الخزينة
    المرحّل، وهو ما استُهلك من الدفتر فعلًا) زائد تسويات إعادة التقييم
    الفعّالة. تُستخدم لمعرفة سعر الدفتر لحظة الصرف (بند ٥٠).
    """
    from .models import TreasuryFxRevaluationAdjustment, TreasuryFxTransaction

    docs = list(
        TreasuryFxTransaction.objects.filter(
            company=account.company_id, treasury_account=account, transaction_date__lte=as_of
        )
        .exclude(status=TreasuryFxTransaction.Status.DRAFT)
        .select_related("treasury_transaction__journal_entry", "reversal_transaction")
    )
    prior_adjustments = list(
        TreasuryFxRevaluationAdjustment.objects.filter(
            treasury_account=account, entry__company=account.company_id, entry__entry_date__lte=as_of
        )
        .exclude(entry__status=JournalEntry.Status.DRAFT)
        .select_related("entry")
    )
    flips = journal_reversal_flips(
        [doc.treasury_transaction.journal_entry_id for doc in docs if doc.treasury_transaction_id]
        + [row.entry_id for row in prior_adjustments]
    )
    fc_balance = Decimal("0")
    book_value = Decimal("0")
    for doc in docs:
        if not _fx_document_active_as_of(doc, flips, as_of):
            continue
        sign = Decimal("1") if doc.kind == TreasuryTransaction.Kind.RECEIPT else Decimal("-1")
        fc_balance += sign * doc.amount_fc
        book_value += sign * _fx_book_amount(doc)
    for transfer in _fx_cross_transfers(account, as_of):
        fc_delta, book_delta = _fx_transfer_position(account, transfer)
        fc_balance += fc_delta
        book_value += book_delta
    book_value += sum(
        (row.amount for row in prior_adjustments if _fx_adjustment_active_as_of(row, flips, as_of)),
        Decimal("0"),
    )
    if account.opening_amount_fc is not None and account.opening_rate is not None:
        opening_fc = Decimal(account.opening_amount_fc)
        if opening_fc != 0:
            fc_balance += opening_fc
            book_value += (opening_fc * Decimal(account.opening_rate)).quantize(Decimal("0.01"))
    return fc_balance, book_value


def _fx_book_amount(doc):
    """القيمة الدفترية التي استهلكها/أضافها المستند الأجنبي.

    للقبض: المبلغ الأساسي وقت الشراء. للصرف: المبلغ المرحّل على الخزينة،
    وهو سعر الدفتر × المبلغ الأجنبي بعد إصلاح بند ٥٠ (بند الفرق المحقق).
    """
    if doc.treasury_transaction_id is not None:
        return _money(doc.treasury_transaction.amount)
    return _money(doc.base_amount)


def unrealized_fx_summary(company, as_of, rate_by_currency=None, branch=None):
    """فروق العملة غير المحققة لأرصدة الخزائن بالعملات الأجنبية.

    لكل حساب خزينة بعملة غير عملة الشركة: الرصيد الأجنبي من المستندات
    المرحّلة غير المعكوسة، والقيمة الدفترية الأساسية (المستندات الأصلية
    زائد ما رُحّل عليه من فروق إعادة تقييم سابقة حتى التاريخ)، والقيمة
    بسعر الإقفال — والفرق بينهما هو غير المحقق.

    فروق إعادة التقييم السابقة تُخصم من القيمة الدفترية: بلا خصمها كانت
    كل إعادة تقييم تقارن القيمة الأصلية بسعر الإقفال من جديد فتُرحّل
    الفرق نفسه كل شهر (500 في يناير و500 أخرى في فبراير بنفس السعر).
    الأثر محفوظ لكل خزينة على حدة في TreasuryFxRevaluationAdjustment،
    فيُخصم من الخزينة نفسها، ويُستبعد أثر قيد عُكس (حالته ليست POSTED).

    القيمة الدفترية تُبنى من مستندات العملة الأجنبية وحدها: الحركات
    بالعملة الأساسية على حساب أجنبي (رصيد افتتاحي أو حركة عادية أو
    تحويل) لا تحمل مبلغًا أجنبيًا محفوظًا، فتُستبعد من طرفي المقارنة
    معًا — وإلا نُسبت قيمة بلا رصيد أجنبي يقابلها.

    ما استُبعد من طرفي المقارنة (رصيد افتتاحي، حركة بالعملة الأساسية،
    تحويل) يُعرض لكل خزانة في ``unrevalued_base`` = رصيد الأستاذ في
    التاريخ − القيمة الدفترية، فيتساوى الأستاذ مع المُعاد تقييمه زائد
    غير المُعاد تقييمه، ويظهر أي انحراف بدل أن يُفقد بصمت.

    branch: نطاق الفرع. قيد إعادة التقييم يُرحّل بفرع المستخدم، فالمبالغ
    تُحسب لخزائن ذلك الفرع وحده؛ None تعني الشركة كلها.
    """
    from currency.models import ExchangeRate
    from .models import TreasuryFxRevaluationAdjustment, TreasuryFxTransaction

    as_of = _require_date(as_of, "تاريخ التقييم")
    base_currency_id = company.currency_id
    rows = []
    total = Decimal("0")
    total_unrevalued = Decimal("0")
    accounts = TreasuryAccount.objects.filter(company=company)
    if branch is not None:
        accounts = accounts.filter(branch=branch)
    for account in accounts.select_related("currency"):
        if not account.currency_id or account.currency_id == base_currency_id:
            continue
        # الحالة الحالية للمستند ليست حكمًا على ماضيه: مستند عُكس في مارس
        # كان فعّالًا في كشف يناير. الفلترة بـ status=POSTED كانت تُسقطه من
        # كل تقرير تاريخي بأثر رجعي، فتُقرأ فروق عملة لم تكن قائمة، ويخالف
        # التقرير رصيد الأستاذ المقروء في التاريخ نفسه.
        docs = list(
            TreasuryFxTransaction.objects.filter(
                company=company,
                treasury_account=account,
                transaction_date__lte=as_of,
            )
            .exclude(status=TreasuryFxTransaction.Status.DRAFT)
            .select_related("treasury_transaction__journal_entry", "reversal_transaction")
        )
        prior_adjustments = list(
            TreasuryFxRevaluationAdjustment.objects.filter(
                treasury_account=account,
                entry__company=company,
                entry__entry_date__lte=as_of,
            )
            .exclude(entry__status=JournalEntry.Status.DRAFT)
            .select_related("entry")
        )
        # قلبات سلسلة العكس لكل قيد معني، فتُحسب الفعّالية حتى as_of وحدها.
        flips = journal_reversal_flips(
            [doc.treasury_transaction.journal_entry_id for doc in docs if doc.treasury_transaction_id]
            + [row.entry_id for row in prior_adjustments]
        )
        # TRE-2 (٢): مركز سُوّي بقيد صريح لا يُعلَّم مرة أخرى — صفّ التسوية
        # يغيّر book_value فيبقى unrevalued_base ظاهرًا بعدها، والعلم كان
        # سيطلب تسوية ثانية أبدًا.
        # خامسًا-٣ / fix3-new3: تسوية سابقة لا تصمّت العلم للأبد —
        # العلم يصمت بمقدار ما سُوّي فقط، فبقية جديدة بعد إعادة فتح
        # المركز وإغلاقه (بحركات أجنبية أو بالأساسي) تُعلَّم من جديد،
        # وبتاريخ التقرير وحده لا بتسويات لاحقة له.
        settled_residual = -sum(
            (
                row.amount
                for row in TreasuryFxRevaluationAdjustment.objects.filter(
                    treasury_account=account,
                    entry__source_type="fx_settlement",
                    entry__status=JournalEntry.Status.POSTED,
                    entry__reversal_of__isnull=True,
                    entry__entry_date__lte=as_of,
                )
            ),
            Decimal("0"),
        )
        fc_balance = Decimal("0")
        book_value = Decimal("0")
        for doc in docs:
            if not _fx_document_active_as_of(doc, flips, as_of):
                continue
            sign = Decimal("1") if doc.kind == TreasuryTransaction.Kind.RECEIPT else Decimal("-1")
            fc_balance += sign * doc.amount_fc
            book_value += sign * _fx_book_amount(doc)
        # بند ٥٠: تحويل بعملتين يحرّك رصيد الخزينة الأجنبي وقيمته الدفترية،
        # فبلا إدخاله في طرفي المقارنة تُقرأ قيمة بلا رصيد أو رصيد بلا قيمة.
        for transfer in _fx_cross_transfers(account, as_of):
            fc_delta, book_delta = _fx_transfer_position(account, transfer)
            fc_balance += fc_delta
            book_value += book_delta
        book_value += sum(
            (row.amount for row in prior_adjustments if _fx_adjustment_active_as_of(row, flips, as_of)),
            Decimal("0"),
        )
        # بند ٤٩: الرصيد الافتتاحي بالعملة الأجنبية يدخل طرفي المقارنة
        # (مبلغًا أجنبيًا وقيمة دفترية بسعر افتتاحه)، فيُعاد تقييمه ويخرج
        # من الجزء غير المُعاد تقييمه بدل أن يبقى خارجه للأبد.
        if account.opening_amount_fc is not None and account.opening_rate is not None:
            opening_fc = Decimal(account.opening_amount_fc)
            if opening_fc != 0:
                fc_balance += opening_fc
                book_value += (opening_fc * Decimal(account.opening_rate)).quantize(Decimal("0.01"))
        ledger_balance = available_balance_as_of(account, as_of)
        unrevalued_base = (ledger_balance - book_value).quantize(Decimal("0.01"))
        # التخطي لا يكون إلا لخزينة فارغة تمامًا. إسقاط الصف بمجرد أن
        # الرصيد الأجنبي والقيمة الدفترية صفرًا كان يُخفي خزينة رصيدها
        # كله افتتاحي (أو بالعملة الأساسية): رصيد الأستاذ موجود، وجزؤه
        # غير المُعاد تقييمه لا يدخل الإجمالي، فتنكسر معادلة
        # الأستاذ = المُعاد تقييمه + غير المُعاد تقييمه.
        if fc_balance == 0 and book_value == 0 and unrevalued_base == 0:
            continue
        # الجزء الذي لا يحمل مبلغًا أجنبيًا محفوظًا (رصيد افتتاحي أو حركة
        # بالعملة الأساسية أو تحويل على الحساب الأجنبي) مُستبعد من طرفي
        # المقارنة — وهذا صحيح، فلا يُعاد تقييم قيمة بلا مبلغ أجنبي.
        # لكن استبعاده بصمت كان يترك فرقًا بين رصيد الأستاذ والقيمة
        # الدفترية بلا تفسير في أي تقرير. يُعرض هنا صريحًا ليتساوى
        # الأستاذ مع: القيمة المُعاد تقييمها + الجزء غير المُعاد تقييمه.
        rate = None
        if rate_by_currency and account.currency_id in rate_by_currency:
            rate = _money(rate_by_currency[account.currency_id])
        else:
            latest = (
                ExchangeRate.objects.filter(company=company, currency=account.currency, rate_date__lte=as_of)
                .order_by("-rate_date")
                .first()
            )
            rate = latest.rate if latest else None
        if rate is None:
            raise ValueError(f"لا سعر صرف للعملة {account.currency.code} بتاريخ {as_of}.")
        revalued = (fc_balance * rate).quantize(Decimal("0.01"))
        # مركز أُغلق (رصيد أجنبي صفر) وقيمته الدفترية متبقية: الفرق يُعرض
        # ويُرحَّل — إسقاط الصف كان يترك القيمة المتبقية في الحساب أبدًا.
        difference = (revalued - book_value).quantize(Decimal("0.01"))
        rows.append(
            {
                "treasury_account_id": account.pk,
                "treasury_account": account.name,
                "currency": account.currency.code,
                "fc_balance": str(fc_balance),
                "book_value": str(book_value),
                "rate": str(rate),
                "revalued": str(revalued),
                "difference": str(difference),
                "ledger_balance": str(ledger_balance),
                "unrevalued_base": str(unrevalued_base),
                # TRE-2 (٢): مركز أُغلق (صفر أجنبي) وبقيت قيمة في الأستاذ
                # لا تدخل طرفي المقارنة. إعادة التقييم تقفل book_value
                # وحدها؛ هذا العلم يقول للمستخدم إن هناك ما يُسوّى صريحًا.
                "needs_settlement": fc_balance == 0 and (unrevalued_base - settled_residual) != 0,
            }
        )
        total += difference
        total_unrevalued += unrevalued_base
    return {
        "as_of": str(as_of),
        "rows": rows,
        "total_difference": str(total.quantize(Decimal("0.01"))),
        "total_unrevalued_base": str(total_unrevalued.quantize(Decimal("0.01"))),
    }


@transaction.atomic
def post_unrealized_fx(company, as_of, *, user=None, branch=None):
    """يرحّل فرق العملة غير المحقق: تعديل قيمة حساب الخزينة مقابل 4720/5720.

    الفرق يُرحّل لكل خزينة على حدة. الإجمالي الصفري لا يمنع الترحيل:
    حساب فرقه +500 وحساب فرقه −500 كان يوقف الترحيل كليًا فيبقى الحسابان
    على قيمتهما القديمة؛ الصفر يعني فقط ألا سطر ربح ولا خسارة، والأثر
    على الحسابين يُرحّل كما هو. ونطاق الفرع يمرَّر للملخص نفسه حتى تتطابق
    مبالغ القيد مع خزائن الفرع الذي يُرحَّل بفرعه.
    """
    summary = unrealized_fx_summary(company, as_of, branch=branch)
    rows = [row for row in summary["rows"] if Decimal(row["difference"]) != 0]
    # إعادة الضغط على «ترحيل الفرق» كانت تُرحّل الفرق نفسه مرة أخرى:
    # الحساب يقارن القيمة الدفترية الأصلية بسعر الإقفال ولا يرى القيد
    # السابق، فيتضاعف الفرق في 4720/5720. قيد واحد لكل (تاريخ إقفال،
    # نطاق): ترحيل فرع لا يصطدم بقيد الشركة لأن ملخصه يخصم أثره أصلًا.
    # التعديل يكون بعكس القيد ثم ترحيله من جديد.
    # قيد العكس يحمل المصدر نفسه، فلا يُحسب قيدًا قائمًا: وإلا تعذّر
    # إعادة الترحيل بعد العكس وهو المسار الوحيد لتعديل الفرق.
    already = JournalEntry.objects.filter(
        company=company,
        source_type="fx_revaluation",
        entry_date=as_of,
        status=JournalEntry.Status.POSTED,
        reversal_of__isnull=True,
        branch=branch,
    ).first()
    if already is not None:
        raise ValueError(
            f"فرق العملة غير المحقق حتى {as_of} مُرحَّل بالفعل في القيد {already.number} — "
            "اعكس القيد ثم أعد الترحيل، وإلا تكرر الفرق مرتين."
        )
    # لا فرق متبقٍّ بعد خصم ما رُحّل: لا قيد ولا خطأ — الضغط مرة ثانية على
    # «ترحيل الفرق» في تاريخ سبق ترحيله ينتهي بلا أثر.
    if not rows:
        return summary
    # بند ٥١: المكسب والخسارة لا يُقاصّان في سطر واحد. كان الإجمالي الصافي
    # وحده هو ما يُرحَّل على 4720 أو 5720، فخسارة 500 داخل مكسب صافٍ 500
    # كانت تختفي تمامًا من حساب الخسائر ويظهر الربح 500 بدل 1,000. الآن
    # يُرحَّل مجمّع المكاسب على 4720 ومجمّع الخسائر على 5720 — والقيد يظل
    # متوازنًا لأن أسطر الخزائن تحمل الفروق نفسها بالاتجاه المعاكس.
    gain_total = sum((Decimal(row["difference"]) for row in rows if Decimal(row["difference"]) > 0), Decimal("0"))
    loss_total = sum((-Decimal(row["difference"]) for row in rows if Decimal(row["difference"]) < 0), Decimal("0"))
    lines = []
    for row in rows:
        difference = Decimal(row["difference"])
        account = TreasuryAccount.objects.select_related("account").get(pk=row["treasury_account_id"])
        if difference > 0:
            lines.append({"account": account.account, "debit": difference, "credit": Decimal("0")})
        else:
            lines.append({"account": account.account, "debit": Decimal("0"), "credit": -difference})
    if gain_total > 0:
        lines.append(
            {
                "account": get_or_create_account(company, FX_GAIN_UNREALIZED),
                "debit": Decimal("0"),
                "credit": gain_total,
            }
        )
    if loss_total > 0:
        lines.append(
            {
                "account": get_or_create_account(company, FX_LOSS_UNREALIZED),
                "debit": loss_total,
                "credit": Decimal("0"),
            }
        )
    entry = post_journal(
        company=company,
        entry_date=as_of,
        description="فروق عملة غير محققة على أرصدة الخزينة",
        lines=lines,
        source_type="fx_revaluation",
        created_by=user,
        branch=branch,
    )
    # الرصيد التشغيلي يتحرك مع الدليل: القيد وحده على حساب الخزينة في
    # الدليل كان يترك current_balance على حاله فتظهر شاشة المطابقة
    # فرقًا دائمًا لا يُغلق. الأثر يُحفظ لكل خزينة على حدة (عدة
    # خزائن قد تتشارك حساب دليل واحدًا) ليردّه عكس القيد بالمبلغ نفسه،
    # ويُخصم من القيمة الدفترية في إعادة التقييم التالية.
    from .models import TreasuryFxRevaluationAdjustment

    for row in rows:
        difference = Decimal(row["difference"])
        locked_account = TreasuryAccount.objects.select_for_update(of=("self",)).get(pk=row["treasury_account_id"])
        locked_account.current_balance += difference
        locked_account.save(update_fields=["current_balance"])
        TreasuryFxRevaluationAdjustment.objects.create(entry=entry, treasury_account=locked_account, amount=difference)
    summary["journal_entry_id"] = entry.pk
    log_action(
        user=user,
        company=company,
        action="post",
        resource_type="treasury_fx_revaluation",
        object_id=entry.pk,
        label=f"فروق عملة غير محققة حتى {as_of}",
        details={"total_difference": summary["total_difference"], "as_of": str(as_of)},
    )
    return summary


@transaction.atomic
def settle_closed_fx_position(company, treasury_account, *, reason, as_of=None, user=None, dry_run=False):
    """TRE-2 (٢): تسوية مستقلة لبقية مركز أجنبي أُغلق.

    خزينة أجنبية رصيدها الأجنبي صفر (مركز أُغلق) وبين رصيد الأستاذ
    وقيمتها الدفترية فرق: هذا الجزء لا يحمل مبلغًا أجنبيًا محفوظًا، فلا
    تدخله إعادة التقييم في طرفي المقارنة ويبقى في الأستاذ أبدًا
    (`unrevalued_base`). إعادة التقييم تقفل `book_value` وحدها؛ هذه
    الدالة تقفل الجزء الآخر على فروق العملة المحققة بسبب مكتوب.

    لا تُنادى تلقائيًا من إعادة التقييم: الترحيل التلقائي يغطي خطأ بيانات
    بدل أن يظهره. إعادة التقييم تعلّم الحساب (`needs_settlement`)
    والمستخدم يقرر.
    """
    reason = (reason or "").strip()
    if not reason:
        raise ValueError("سبب التسوية مطلوب — قيد بلا سبب لا يُراجع لاحقًا.")
    as_of = _require_date(as_of, "تاريخ التسوية") if as_of else clock_today()
    if as_of > clock_today():
        raise ValueError(
            f"تاريخ التسوية {as_of} في المستقبل — سجّلها بتاريخ إغلاق المركز الفعلي، فالتسوية تقع بتاريخ حدوثها."
        )
    account = (
        TreasuryAccount.objects.select_for_update(of=("self",))
        .select_related("account", "currency")
        .filter(pk=treasury_account.pk, company=company)
        .first()
    )
    if account is None:
        raise ValueError("حساب الخزينة لا يتبع الشركة.")
    if account.currency_id is None or account.currency_id == company.currency_id:
        raise ValueError(f"خزينة «{account.name}» بعملة الشركة الأساسية — لا مركز أجنبي يُسوّى.")
    fc_balance, book_value = _fx_book_state(account, as_of)
    if fc_balance != 0:
        raise ValueError(
            f"خزينة «{account.name}» ({account.currency.code}) مركزها لم يُغلق بعد: الرصيد الأجنبي "
            f"{fc_balance} بتاريخ {as_of} — التسوية للمركز المقفول (صفر) وحده."
        )
    residual = _money(available_balance_as_of(account, as_of) - book_value)
    # صفّ التعديل يغيّر book_value بالمقدار نفسه، فيبقى `unrevalued_base`
    # ظاهرًا بعد التسوية — ولهذا تُحرس التسوية بالقيود السابقة لا
    # بالبقية وحدها: تُخصم التسويات السابقة من البقية الكلية أدناه،
    # وإلا رحّل تشغيل ثانٍ قيدًا ثانيًا للبقية نفسها.
    from .models import TreasuryFxRevaluationAdjustment

    # خامسًا-٣: الحارس لكل إغلاق لا مرة واحدة للأبد. صف التسوية يبقي
    # البقية ظاهرة في unrevalued_base (يغيّر book_value بمقدارها)،
    # فالبقية الجديدة وحدها = البقية الكلية ناقص ما سُوّي قبلًا
    # (مجموع بواقي التسويات السابقة = سالب مجموع صفوف تعديلها).
    # مركز أُعيد فتحه وأُغلق ببقية 700 بعد تسوية سابقة يُسوّى بـ700
    # فقط، وتشغيل ثانٍ بلا بقية جديدة يُرفض.
    prior_settlements = list(
        TreasuryFxRevaluationAdjustment.objects.filter(
            treasury_account=account,
            entry__company=company,
            entry__source_type="fx_settlement",
            entry__status=JournalEntry.Status.POSTED,
            entry__reversal_of__isnull=True,
            entry__entry_date__lte=as_of,
        ).select_related("entry")
    )
    # fix3-new3 بالمقدار لا بوجود حركة أجنبية لاحقة: مركز أُعيد فتحه
    # وأُغلق ببقية جديدة يُسوّى بالبقية الجديدة وحدها (ولو نشأت من
    # حركة بالأساسي أو في يوم التسوية نفسه)، وتشغيل ثانٍ بلا بقية
    # جديدة يُرفض فلا تتكرر البقية مرتين.
    settled_residual = -sum((row.amount for row in prior_settlements), Decimal("0"))
    residual = _money(residual - settled_residual)
    if residual == 0 and not dry_run:
        previous = prior_settlements[-1] if prior_settlements else None
        raise ValueError(
            f"مركز خزينة «{account.name}» ({account.currency.code}) سُوّي بالفعل"
            + (f" في القيد {previous.entry.number}" if previous else "")
            + " ولا بقية جديدة بعد آخر إغلاق — اعكس قيد التسوية أولًا إن أردت إعادة التسوية، وإلا تكررت البقية مرتين."
        )
    amount = abs(residual)
    # المركز أُغلق فالفرق محقق: يُقيَّد على أرباح/خسائر فروق العملة المحققة.
    # رصيد أستاذ أقل من الدفتري (بقية سالبة) يعني قيمة ناقصة تُضاف: مدين
    # الخزينة / دائن الأرباح. وأكثر منه يعني قيمة زائدة تُشطب: مدين الخسائر.
    field = "realized_fx_gain_account" if residual < 0 else "realized_fx_loss_account"
    from accounting.services import linked_account

    fx_account = linked_account(company, field)
    lines = [
        {
            "account": account.account,
            "debit": amount if residual < 0 else Decimal("0"),
            "credit": Decimal("0") if residual < 0 else amount,
        },
        {
            "account": fx_account,
            "debit": Decimal("0") if residual < 0 else amount,
            "credit": amount if residual < 0 else Decimal("0"),
        },
    ]
    result = {
        "treasury_account_id": account.pk,
        "treasury_account": account.name,
        "currency": account.currency.code,
        "as_of": str(as_of),
        "unrevalued_base": str(residual),
        "amount": str(amount),
        "realized_fx_account": fx_account.code,
        "reason": reason,
    }
    if dry_run:
        return {**result, "posted": False}
    entry = post_journal(
        company=company,
        entry_date=as_of,
        description=(f"تسوية مركز أجنبي مقفول — {account.name} ({account.currency.code}) {amount}: {reason}"),
        lines=lines,
        source_type="fx_settlement",
        created_by=user,
        branch=account.branch,
    )
    # الرصيد التشغيلي يتحرك مع الدليل مثل إعادة التقييم: قيد على حساب
    # الخزينة وحده كان يترك شاشة المطابقة على فرق دائم لا يُغلق.
    account.current_balance -= residual
    account.save(update_fields=["current_balance"])
    # صفّ التعديل هو مصدر `available_balance_as_of` التاريخي: بلا كتابته
    # يتحرك الرصيد التشغيلي وحده ويبقى «المتاح حتى تاريخ» قبل التسوية
    # غلطًا بمقدار البقية. نفس ما يفعله post_unrealized_fx.
    TreasuryFxRevaluationAdjustment.objects.create(entry=entry, treasury_account=account, amount=-residual)
    log_action(
        user=user,
        company=company,
        action="post",
        resource_type="treasury_fx_settlement",
        object_id=entry.pk,
        label=f"تسوية مركز أجنبي مقفول — {account.name}",
        details={
            "treasury_account_id": account.pk,
            "currency": account.currency.code,
            "unrevalued_base": str(residual),
            "reason": reason,
            "as_of": str(as_of),
        },
    )
    return {**result, "posted": True, "journal_entry_id": entry.pk, "journal_entry": entry.number}
