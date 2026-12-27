"""شيكات برسم التحصيل — الأثر المحاسبي للإيداع في البنك للتحصيل.

قبل هذا المسار كان الإيداع نقل حالة بلا أي قيد: الشيك يخرج من الدرج،
وذمة العميل تبقى دائنة (1100) حتى التحصيل، فالدفاتر لا تعرف أين الورقة
بين الإيداع والتحصيل. والعُرف المحاسبي أن الشيك المودع يقف في حساب أصل
مستقل حتى يُحصَّل:

- **عند الإيداع** (وارد فقط): قيد واحد — مدين «شيكات برسم التحصيل»
  (1130 افتراضيًا، أو الحساب المربوط للشركة) / دائن ذمة الطرف (1100،
  أو 1120 لشيك شركة التأمين). **ولا سطر واحد على البنك**: الشيك لم يدخل
  النقد بعد، وأي حركة بنكية هنا تُدخل قبضًا وصرفًا لم يحدثا في الكشف.
  والشيك المؤجل المستلَم (له قيد استلام: مدين أوراق قبض / دائن 1100)
  يُنقل من أوراق قبض: مدين 1130 / دائن أوراق قبض — فلا تُقيَّد ذمة
  الطرف مرتين.
- **عند التحصيل**: مدين البنك / دائن 1130 — سطر واحد، كتحصيل الشيك المؤجل.
- **عند سحب الإيداع أو الارتداد قبل التحصيل**: يُعكس القيد فيرجع الشيك
  وذمته وأعماره كما كانوا.

التوزيع على الفواتير يبقى خطة الشيك (`ChequeAllocation`) ويُقرأ سدادًا من
مسار الشيك المؤجل نفسه (`retail.services._post_dated_received_settlements`)،
فالأعمار وكشف العميل والمستحق تتفق مع القيد بلا إيصال عميل وهمي على
البنك. وقيد الإيداع موسوم بمصدره (`cheque_under_collection_deposit`)
فلا يدخل مطابقة البنك.
"""

from decimal import Decimal

from django.db import transaction

from accounting.models import JournalEntry
from accounting.services import post_journal, reverse_journal
from core.clock import today as clock_today

from .models import Cheque

# الحساب الافتراضي لأصل «شيكات برسم التحصيل» — يُنشأ تلقائيًا عند أول
# استخدام، ويمكن ربط حساب آخر من إعدادات المحاسبة (ربط الحسابات).
UNDER_COLLECTION_ACCOUNT_CODE = "1130"

# وسم مصدر قيد الإيداع: مطابقة البنك تستبعد كل قيد بهذا المصدر (لا سطر
# بنكي فيه أصلًا)، والعكس ينسخ مصدر أصله فيبقى الاستبعاد ثابتًا.
DEPOSIT_SOURCE = "cheque_under_collection_deposit"

ZERO = Decimal("0")


def under_collection_account(company):
    """حساب «شيكات برسم التحصيل» للشركة: المربوط، وإلا 1130 إن كان في دليلها.

    **لا يُنشأ حساب في شجرة الشركة تلقائيًا** (قاعدة أحمد: البرنامج لا
    يبني حسابات في دليل العميل). غيابه يوقف الإيداع برسالة تسمّي الحساب
    والكود المقترح وطريق الحل — ولو الشركة حديثة فهي تأخذه من الدليل
    الافتراضي أصلًا، فالفرق للشركات القديمة وحدها.
    """
    from accounting.models import ChartOfAccount
    from accounting.services import accounting_settings

    linked = getattr(accounting_settings(company), "cheques_under_collection_account", None)
    if linked is not None:
        if linked.company_id != company.pk:
            raise ValueError("حساب «شيكات برسم التحصيل» المربوط يتبع شركة أخرى — صحّح الربط من إعدادات المحاسبة.")
        if not linked.is_active:
            raise ValueError(f"حساب «شيكات برسم التحصيل» المربوط ({linked.code}) غير نشط — فعّله أو اربط حسابًا آخر.")
        return linked
    account = ChartOfAccount.objects.filter(company=company, code=UNDER_COLLECTION_ACCOUNT_CODE).first()
    if account is None:
        raise ValueError(
            "حساب «شيكات برسم التحصيل» غير موجود في دليل حسابات الشركة — أنشئ حسابًا ضمن الأصول "
            f"المتداولة بالكود {UNDER_COLLECTION_ACCOUNT_CODE}، أو اربط حسابًا موجودًا من إعدادات "
            "المحاسبة ← ربط الحسابات المحاسبية، ثم أعد إيداع الشيك. لم يُرحَّل أي قيد."
        )
    if not account.is_active:
        raise ValueError(
            f"حساب «شيكات برسم التحصيل» ({account.code}) غير نشط — فعّله أو اربط حسابًا آخر من إعدادات المحاسبة."
        )
    return account


def live_entry(cheque):
    """قيد الإيداع القائم (غير المعكوس) للشيك، أو None."""
    if not cheque.under_collection_entry_id:
        return None
    entry = cheque.under_collection_entry
    if entry is None:
        entry = JournalEntry.objects.filter(pk=cheque.under_collection_entry_id).first()
    if entry is None or entry.status == JournalEntry.Status.REVERSED:
        return None
    return entry


@transaction.atomic
def post_deposit(cheque, *, user=None, branch=None, entry_date=None):
    """قيد الإيداع للتحصيل: مدين 1130 / دائن ذمة الطرف (أو أوراق قبض).

    لا يُنشئ أي حركة بنكية. يُعيد القيد أو None لو الشيك ليس واردًا أو
    سبق إيداعه بقيد قائم.
    """
    if cheque.kind != Cheque.Kind.RECEIVED:
        return None
    if live_entry(cheque) is not None:
        return None
    from . import post_dated

    entry_date = entry_date or cheque.deposit_date or clock_today()
    debit = {"account": under_collection_account(cheque.company), "debit": cheque.amount, "credit": ZERO}
    if cheque.post_dated_receipt_entry_id:
        # المؤجل المستلَم سُدّدت ذمته عند الاستلام — النقل من أوراق القبض.
        notes = post_dated.notes_receivable_account(cheque.company, cheque)
        lines = [debit, {"account": notes, "debit": ZERO, "credit": cheque.amount}]
        unrealized = ZERO
    else:
        # نفس سطور الطرف الدائنة في إيصال التحصيل: 1100 (أو 1120) بالقيمة
        # الدفترية للفواتير الموزَّعة وفرق العملة المحقق في 4710/5710.
        counterpart_lines, unrealized = post_dated._receipt_counterpart_lines(cheque, entry_date)
        lines = [debit] + counterpart_lines
    entry = post_journal(
        company=cheque.company,
        entry_date=entry_date,
        description=f"إيداع شيك وارد رقم {cheque.cheque_number} — {cheque.bank_name} للتحصيل",
        lines=lines,
        created_by=user,
        branch=branch if branch is not None else cheque.branch,
        source_type=DEPOSIT_SOURCE,
        source_id=cheque.pk,
    )
    if unrealized != 0:
        from currency.services import reclassify_settled_unrealized_fx

        reclassify_settled_unrealized_fx(
            company=cheque.company,
            unrealized=unrealized,
            entry_date=entry_date,
            settlement_entry=entry,
            user=user,
            branch=branch if branch is not None else cheque.branch,
            label="إيداع شيك للتحصيل",
        )
    cheque.under_collection_entry = entry
    cheque.save(update_fields=["under_collection_entry"])
    return entry


@transaction.atomic
def reverse_deposit(cheque, *, user=None, entry_date=None):
    """عكس قيد الإيداع (سحب الإيداع أو ارتداد قبل التحصيل).

    يعيد ذمة الطرف كما كانت ويرفع الشيك من حساب شيكات برسم التحصيل.
    """
    entry = live_entry(cheque)
    if entry is None:
        return None
    return reverse_journal(entry, created_by=user, entry_date=entry_date or clock_today())


@transaction.atomic
def post_clearance(
    cheque,
    *,
    user=None,
    treasury_account,
    clear_date,
    confirm_negative_treasury=None,
    branch=None,
    amount=None,
):
    """تحصيل الشيك المودع: مدين البنك / دائن 1130 — سطر واحد بلا إيصال."""
    if live_entry(cheque) is None:
        return None
    from treasury.models import TreasuryTransaction
    from treasury.services import post_treasury_transaction

    cleared_amount = Decimal(amount) if amount is not None else cheque.amount
    return post_treasury_transaction(
        company=cheque.company,
        treasury_account=treasury_account,
        kind=TreasuryTransaction.Kind.RECEIPT,
        amount=cleared_amount,
        transaction_date=clear_date,
        description=f"تحصيل شيك مودع رقم {cheque.cheque_number} — {cheque.bank_name}",
        counterpart_account=under_collection_account(cheque.company),
        created_by=user,
        branch=branch if branch is not None else cheque.branch,
        confirm_negative_treasury=confirm_negative_treasury,
        journal_source_type="cheque_under_collection_clearance",
        journal_source_id=cheque.pk,
    )
