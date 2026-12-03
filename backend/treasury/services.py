"""خدمة الخزينة: كل حركة قبض/صرف ترحّل قيدًا وتحدّث الرصيد ذريًا."""
from decimal import Decimal

from django.db import transaction

from accounting.services import get_account, post_journal

from .models import TreasuryAccount, TreasuryTransaction


@transaction.atomic
def post_treasury_transaction(*, company, treasury_account, kind, amount,
                              transaction_date, description="", counterpart_account=None,
                              created_by=None) -> TreasuryTransaction:
    """إنشاء حركة خزينة + ترحيل قيدها + تحديث الرصيد.

    قبض: مدين حساب الخزينة / دائن الحساب المقابل (افتراضي: إيرادات أخرى 4200).
    صرف: مدين الحساب المقابل (افتراضي: مصروفات عمومية 6000) / دائن حساب الخزينة.
    """
    amount = Decimal(str(amount))
    if amount <= 0:
        raise ValueError("المبلغ يجب أن يكون أكبر من صفر.")
    if kind == TreasuryTransaction.Kind.RECEIPT:
        counterpart = counterpart_account or get_account(company, "4200")
        lines = [
            {"account": treasury_account.account, "debit": amount, "credit": Decimal("0")},
            {"account": counterpart, "debit": Decimal("0"), "credit": amount},
        ]
    elif kind == TreasuryTransaction.Kind.PAYMENT:
        counterpart = counterpart_account or get_account(company, "6000")
        lines = [
            {"account": counterpart, "debit": amount, "credit": Decimal("0")},
            {"account": treasury_account.account, "debit": Decimal("0"), "credit": amount},
        ]
    else:
        raise ValueError("نوع الحركة غير صحيح.")

    if kind == TreasuryTransaction.Kind.PAYMENT:
        locked = TreasuryAccount.objects.select_for_update().get(pk=treasury_account.pk)
        if locked.current_balance < amount:
            raise ValueError("الرصيد الحالي لحساب الخزينة لا يكفي لهذا الصرف.")

    entry = post_journal(
        company=company,
        entry_date=transaction_date,
        description=description or ("قبض" if kind == "RECEIPT" else "صرف"),
        lines=lines,
        source_type="treasury_transaction",
        created_by=created_by,
    )
    txn = TreasuryTransaction.objects.create(
        company=company,
        treasury_account=treasury_account,
        kind=kind,
        amount=amount,
        transaction_date=transaction_date,
        description=description,
        counterpart_account=counterpart,
        journal_entry=entry,
        created_by=created_by,
    )
    locked = TreasuryAccount.objects.select_for_update().get(pk=treasury_account.pk)
    if kind == TreasuryTransaction.Kind.RECEIPT:
        locked.current_balance += amount
    else:
        locked.current_balance -= amount
    locked.save(update_fields=["current_balance"])
    return txn
