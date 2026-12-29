"""خدمات مطابقة البنك.

المعادلة (كشف البنك مقابل الدفاتر):
  الرصيد الدفتري = الرصيد الافتتاحي لحساب الخزينة
                  + مجموع سطور القيود الفعّالة على حساب الدليل
                    (مدين − دائن) حتى نهاية الفترة.
  إيداع بالطريق = قيد دفتري إيداع (موجب) لم يظهر في الكشف بعد.
  شيك معلّق    = قيد دفتري سحب (سالب) لم يظهر في الكشف بعد.
  الرصيد المعدّل = الرصيد الدفتري − إيداعات بالطريق + شيكات معلّقة.
  الفرق = رصيد كشف البنك − الرصيد المعدّل؛ الإكمال يتطلب فرقًا صفرًا.

سطور القيود الدفترية تُحسب ديناميكيًا في كل عرض من
effective_journal_lines (مرحّل + معكوس يلغيه قيد العكس) — فأي قيد
يُرحَّل بعد إنشاء المطابقة يظهر فيها دون تحديث يدوي. ما يُحفَظ فقط هو
بنود الكشف المدخلة يدويًا وروابط المطابقة والبنود المعلّقة المرحّلة.
المطابقة لا ترحّل أي قيد أبدًا.
"""

import calendar
import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone

from accounting.models import JournalEntry
from accounting.services import (
    effective_journal_lines,
    first_open_entry_date,
    get_or_create_account,
    journal_reversal_flips,
    linked_account,
)
from audit.services import log_action
from treasury.models import TreasuryAccount

from core.dates_ar import fmt_date_ar
from .models import (
    BankReconciliation,
    CarriedOutstanding,
    StatementLine,
    StatementMatchAllocation,
)

CENT = Decimal("0.01")
ZERO = Decimal("0")


def period_bounds(year, month):
    """أول وآخر يوم في الشهر."""
    first = datetime.date(year, month, 1)
    last = datetime.date(year, month, calendar.monthrange(year, month)[1])
    return first, last


def _signed_amount(row):
    return (row["debit"] or ZERO) - (row["credit"] or ZERO)


def _post_dated_interim_entry_ids(company, treasury_account):
    """قيدا إصدار الشيك المؤجل على هذا الحساب (بند ٤٢).

    الإصدار المؤجل يرحّل حركتين متعاكستين على البنك نفسه: قيد وسيط
    (مدين البنك / دائن 2105) ودفعة مورّد (مدين 2000 / دائن البنك).
    صافيهما صفر، لكن كلًّا منهما بند دفتري على الحساب: يظهران بندين
    معلّقين ±المبلغ فتستحيل المطابقة. حركة البنك الحقيقية هي قيد
    التحصيل (2105/البنك) وحده.

    جديد4: الاستبعاد بمصدر القيد (`cheque_post_dated`) لا بالرابط الحي
    على الشيك — الارتداد/الإلغاء يمسح `post_dated_issue_payment_id`
    فكانت الحركتان وعكساهما يعودون بنودًا معلقة ±المبلغ بلا مقابل كشف.
    قيدا الزوج موسومان بالمصدر نفسه ورقم الشيك، وقيد العكس ينسخ مصدر
    أصله، فيبقى الاستبعاد ثابتًا مهما تغيّرت حالة الشيك. الرابط الحي
    يبقى للبيانات القديمة التي رُحّلت دفعتها قبل الوسم.
    """
    from cheques.models import Cheque
    from purchasing.models import SupplierPayment

    cheque_ids = [
        str(pk)
        for pk in Cheque.objects.filter(company=company, treasury_account=treasury_account).values_list("pk", flat=True)
    ]
    ids = set()
    if cheque_ids:
        ids |= set(
            JournalEntry.objects.filter(
                company=company,
                source_type="cheque_post_dated",
                source_id__in=cheque_ids,
            ).values_list("id", flat=True)
        )
    rows = list(
        Cheque.objects.filter(
            company=company,
            treasury_account=treasury_account,
        ).values_list("post_dated_issue_payment_id", "post_dated_interim_entry_id", "post_dated_issue_entry_ids")
    )
    ids |= {interim_id for _payment_id, interim_id, _history in rows if interim_id}
    # جديد٤: السجل الدائم يشمل أزواج دورات سابقة محاها undo_issue
    # (ارتداد/إلغاء) — الاستبعاد بالرابط الحي وحده كان يعيد الحركتين
    # وعكسيهما بنودًا معلقة ±المبلغ فتستحيل مطابقة ذلك الشهر.
    for _payment_id, _interim_id, history in rows:
        ids |= {entry_id for entry_id in (history or []) if entry_id}
    payment_ids = [payment_id for payment_id, _interim_id, _history in rows if payment_id]
    if payment_ids:
        ids |= set(
            SupplierPayment.objects.filter(
                pk__in=payment_ids,
                treasury_transaction__journal_entry__isnull=False,
            ).values_list("treasury_transaction__journal_entry_id", flat=True)
        )
    # سلسلة العكس: عكس قيد مستبعد يُستبعد مثله ولو لم ينسخ المصدر.
    frontier = set(ids)
    while frontier:
        found = set(JournalEntry.objects.filter(reversal_of_id__in=frontier).values_list("id", flat=True)) - ids
        ids |= found
        frontier = found
    return ids


def _shared_gl_transfer_events(treasury_account):
    """أحداث تحويل بين خزينتين على حساب الدليل نفسه: (تاريخ، قيد، مبلغ موقّع).

    تحويل 30,000 بين بنكين على 1010 قيده مدين/دائن على الحساب نفسه
    فصافيه صفر: كان يُجمَّع صفرًا ويُحذف من البنود والرصيد، فيبقى
    الرصيدان 100,000/صفر بدل 70,000/30,000. الحدث هنا بنصيب هذه
    الخزينة وحدها (+ داخل/− خارج)، والعكس حدث مقابل بتاريخه.
    """
    from treasury.models import TreasuryTransfer

    rows = (
        TreasuryTransfer.objects.filter(
            company=treasury_account.company,
            status__in=(TreasuryTransfer.Status.POSTED, TreasuryTransfer.Status.REVERSED),
        )
        .filter(Q(from_account=treasury_account) | Q(to_account=treasury_account))
        .filter(
            from_account__account_id=treasury_account.account_id, to_account__account_id=treasury_account.account_id
        )
        .exclude(from_account_id=treasury_account.pk, to_account_id=treasury_account.pk)
        .select_related("journal_entry", "reversal_entry")
        .order_by("transfer_date", "id")
    )
    events = []
    for transfer in rows:
        signed = transfer.amount if transfer.to_account_id == treasury_account.pk else -transfer.amount
        if transfer.journal_entry_id:
            events.append((transfer.transfer_date, transfer.journal_entry, signed, transfer.description or ""))
        if transfer.reversal_entry_id:
            events.append(
                (transfer.reversal_entry.entry_date, transfer.reversal_entry, -signed, transfer.description or "")
            )
    return events


def _sibling_entry_ids(company, treasury_account):
    """قيود خزائن أخرى تشترك مع هذا الحساب في حساب الدليل نفسه.

    عدة خزائن قد تشترك في حساب دليل واحد (صندوق لكل فرع على 1000،
    وبنك لكل فرع على 1010). تصفية السطور بحساب الدليل وحده كانت تجعل
    كل خزينة ترى حركات أخواتها، فيظهر رصيد الدفتري مضاعفًا أو منسوبًا
    لخزينة أخرى. نستبعد قيود الخزائن الشقيقة المنسوبة إليها صراحةً:
    قيد حركة خزينة، قيد الافتتاحي، وقيد العكس الذي يلغي أيًّا منهما
    (قيد العكس ينسخ مصدر الأصل ولا يُربط بحركة الخزينة).

    القيود اليدوية على حساب الدليل تبقى مشتركة: لا مرجع ينسِبها إلى
    خزينة بعينها، فإسقاطها من إحدى الخزائن يُخفيها من كلها.
    """
    siblings = list(
        TreasuryAccount.objects.filter(
            company=company,
            account_id=treasury_account.account_id,
        )
        .exclude(pk=treasury_account.pk)
        .values_list("pk", flat=True)
    )
    if not siblings:
        return set()
    from treasury.models import TreasuryTransaction

    ids = set(
        TreasuryTransaction.objects.filter(
            treasury_account_id__in=siblings,
            journal_entry__isnull=False,
        ).values_list("journal_entry_id", flat=True)
    )
    ids |= set(
        JournalEntry.objects.filter(
            company=company,
            source_type="treasury_opening",
            source_id__in=[str(pk) for pk in siblings],
        ).values_list("id", flat=True)
    )
    # سلسلة العكس: قيد عكس قيدٍ مستبعد يُستبعد مثله، وعكس العكس يعيد
    # الأصل فلا يخرج عن الاستبعاد.
    frontier = set(ids)
    while frontier:
        found = set(JournalEntry.objects.filter(reversal_of_id__in=frontier).values_list("id", flat=True)) - ids
        ids |= found
        frontier = found
    return ids


def is_foreign_account(treasury_account):
    """حساب خزينة بعملة غير عملة الشركة (كشفه بعملة، ودفاتره الأساسية بعملة أخرى)."""
    currency_id = getattr(treasury_account, "currency_id", None)
    company_currency_id = getattr(treasury_account.company, "currency_id", None)
    return currency_id is not None and company_currency_id is not None and currency_id != company_currency_id


def _fx_docs(treasury_account, date_from=None, date_to=None, *, as_of=None):
    """مستندات حركة العملة الأجنبية على الحساب.

    بلا ``as_of`` تُستبعد المعكوسة كلها (السلوك القديم). وبـ``as_of``
    يبقى المستند المعكوس *بعد* التاريخ فعّالًا في التاريخ (TRE-9): عكس
    مستند في ٢٠٢٥ كان يمحي أثره من مطابقة ٢٠٢٤ عند إعادة حسابها، فيتغيّر
    رصيد سنة مقفولة بأثر رجعي. التقييم بدالة الخزينة نفسها المستخدمة في
    ``unrealized_fx_summary`` فلا يخالف التقرير التاريخي رصيد الأستاذ.
    """
    from treasury.models import TreasuryFxTransaction
    from treasury.services import _fx_document_active_as_of

    statuses = [TreasuryFxTransaction.Status.POSTED]
    if as_of is not None:
        statuses.append(TreasuryFxTransaction.Status.REVERSED)
    qs = TreasuryFxTransaction.objects.filter(treasury_account=treasury_account, status__in=statuses).select_related(
        "treasury_transaction", "treasury_transaction__journal_entry", "currency"
    )
    if date_from is not None:
        qs = qs.filter(transaction_date__gte=date_from)
    if date_to is not None:
        qs = qs.filter(transaction_date__lte=date_to)
    docs = list(qs.order_by("transaction_date", "pk"))
    # بند ٤٢: زوج الإصدار المؤجل حركة داخلية صافية صفر على البنك، فلا يدخل
    # بنود المطابقة — لا في الفترة ولا فيما قبلها (نفس استبعاد book_items).
    interim_ids = _post_dated_interim_entry_ids(treasury_account.company, treasury_account)
    if interim_ids:
        docs = [
            doc
            for doc in docs
            if not (doc.treasury_transaction_id and doc.treasury_transaction.journal_entry_id in interim_ids)
        ]
    if as_of is not None and docs:
        flips = journal_reversal_flips(
            [doc.treasury_transaction.journal_entry_id for doc in docs if doc.treasury_transaction_id]
        )
        docs = [doc for doc in docs if _fx_document_active_as_of(doc, flips, as_of)]
    return docs


def _fx_signed(doc):
    """موجب للقبض، سالب للصرف — بعملة الحساب الأجنبية."""
    from treasury.models import TreasuryTransaction

    amount = Decimal(doc.amount_fc or 0)
    return amount if doc.kind == TreasuryTransaction.Kind.RECEIPT else -amount


def _fx_opening_fc(treasury_account):
    """الافتتاحي بعملة الحساب: الحقل بالعملة الأساسية ويُحوَّل بسعر تاريخ قيده.

    opening_balance يُرحَّل بالعملة الأساسية (post_treasury_opening)،
    فقراءته كأنها بعملة الحساب تضخّم الرصيد (4050 دولارًا بدل 150).
    """
    opening = Decimal(treasury_account.opening_balance or 0)
    if not opening or not treasury_account.currency_id:
        return ZERO
    from currency.services import get_rate_for_date

    entry = (
        JournalEntry.objects.filter(
            company=treasury_account.company,
            source_type="treasury_opening",
            source_id=str(treasury_account.pk),
        )
        .only("entry_date")
        .first()
    )
    on_date = entry.entry_date if entry is not None else None
    rate = get_rate_for_date(treasury_account.company, treasury_account.currency, on_date) if on_date else None
    if not rate:
        from currency.models import ExchangeRate

        rate = (
            ExchangeRate.objects.filter(
                company=treasury_account.company,
                currency=treasury_account.currency,
            )
            .order_by("rate_date", "id")
            .values_list("rate", flat=True)
            .first()
        )
    if not rate:
        return ZERO
    return (opening / Decimal(rate)).quantize(CENT, rounding=ROUND_HALF_UP)


def fx_book_balance(treasury_account, date_to):
    """الرصيد الدفتري بالعملة الأجنبية حتى تاريخ: افتتاحي + حركات fx المرحّلة."""
    opening = _fx_opening_fc(treasury_account)
    total = opening
    for doc in _fx_docs(treasury_account, date_to=date_to, as_of=date_to):
        total += _fx_signed(doc)
    for transfer in _fx_transfers(treasury_account, date_to=date_to, as_of=date_to):
        total += _fx_transfer_signed(treasury_account, transfer)
    return total.quantize(CENT, rounding=ROUND_HALF_UP)


def fx_book_items(treasury_account, start, end):
    """بنود دفترية بعملة الحساب الأجنبية: مستند حركة لكل قيدها."""
    items = []
    for doc in _fx_docs(treasury_account, date_from=start, date_to=end, as_of=end):
        entry = doc.treasury_transaction.journal_entry if doc.treasury_transaction_id else None
        if entry is None:
            continue
        amount = _fx_signed(doc).quantize(CENT, rounding=ROUND_HALF_UP)
        if amount == 0:
            continue
        items.append(
            {
                "entry_id": entry.pk,
                "number": entry.number,
                "entry_date": str(doc.transaction_date),
                "description": doc.description or entry.description or "",
                "debit": amount if amount > 0 else ZERO,
                "credit": -amount if amount < 0 else ZERO,
                "amount": amount,
                "carried": False,
                "carried_from": None,
                "currency_code": doc.currency.code,
            }
        )
    for transfer in _fx_transfers(treasury_account, date_from=start, date_to=end, as_of=end):
        entry = transfer.journal_entry
        if entry is None:
            continue
        amount = _fx_transfer_signed(treasury_account, transfer).quantize(CENT, rounding=ROUND_HALF_UP)
        if amount == 0:
            continue
        items.append(
            {
                "entry_id": entry.pk,
                "number": entry.number,
                "entry_date": str(transfer.transfer_date),
                "description": transfer.description or entry.description or "",
                "debit": amount if amount > 0 else ZERO,
                "credit": -amount if amount < 0 else ZERO,
                "amount": amount,
                "carried": False,
                "carried_from": None,
                "currency_code": treasury_account.currency.code,
            }
        )
    # عكس مستند/تحويل داخل الفترة: بند سالب بتاريخ قيد العكس، وإلا
    # شهر العكس بلا بند يقابل حركة الكشف ورصيده ينقص بلا تفسير.
    from treasury.models import TreasuryFxTransaction, TreasuryTransfer

    reversed_docs = TreasuryFxTransaction.objects.filter(
        treasury_account=treasury_account,
        status=TreasuryFxTransaction.Status.REVERSED,
        treasury_transaction__journal_entry__reversals__entry_date__gte=start,
        treasury_transaction__journal_entry__reversals__entry_date__lte=end,
    ).select_related("treasury_transaction__journal_entry", "currency")
    for doc in reversed_docs.distinct():
        entry = doc.treasury_transaction.journal_entry if doc.treasury_transaction_id else None
        reversal = entry.reversals.order_by("entry_date").first() if entry is not None else None
        if reversal is None:
            continue
        amount = (-_fx_signed(doc)).quantize(CENT, rounding=ROUND_HALF_UP)
        items.append(
            {
                "entry_id": reversal.pk,
                "number": reversal.number,
                "entry_date": str(reversal.entry_date),
                "description": doc.description or reversal.description or "",
                "debit": amount if amount > 0 else ZERO,
                "credit": -amount if amount < 0 else ZERO,
                "amount": amount,
                "carried": False,
                "carried_from": None,
                "currency_code": doc.currency.code,
            }
        )
    reversed_transfers = (
        TreasuryTransfer.objects.filter(
            company=treasury_account.company,
            status=TreasuryTransfer.Status.REVERSED,
            reversal_entry__entry_date__gte=start,
            reversal_entry__entry_date__lte=end,
            from_account__currency_id=treasury_account.currency_id,
            to_account__currency_id=treasury_account.currency_id,
        )
        .filter(Q(from_account=treasury_account) | Q(to_account=treasury_account))
        .select_related("reversal_entry")
    )
    for transfer in reversed_transfers:
        amount = (-_fx_transfer_signed(treasury_account, transfer)).quantize(CENT, rounding=ROUND_HALF_UP)
        items.append(
            {
                "entry_id": transfer.reversal_entry.pk,
                "number": transfer.reversal_entry.number,
                "entry_date": str(transfer.reversal_entry.entry_date),
                "description": transfer.description or transfer.reversal_entry.description or "",
                "debit": amount if amount > 0 else ZERO,
                "credit": -amount if amount < 0 else ZERO,
                "amount": amount,
                "carried": False,
                "carried_from": None,
                "currency_code": treasury_account.currency.code,
            }
        )
    items.sort(key=lambda i: (i["entry_date"], i["entry_id"]))
    return items


def fx_unpriced_entries(treasury_account, start, end):
    """قيود على حساب الدليل بعملة الشركة لا أصل أجنبي لها (قيود يدوية).

    لا يمكن التعبير عنها بعملة الحساب، فتُعرض مانعًا صريحًا بدل أن
    تُسقَط بصمت أو تُقارن بعملة مختلفة.
    """
    from treasury.models import TreasuryFxTransaction

    entry_ids = set(
        TreasuryFxTransaction.objects.filter(treasury_account=treasury_account)
        .exclude(treasury_transaction__journal_entry__isnull=True)
        .values_list("treasury_transaction__journal_entry_id", flat=True)
    )
    # تحويل بنفس عملة الحساب له مبلغ أجنبي محفوظ، فهو ليس «قيدًا بعملة
    # الشركة»: يُطابَق ببنده في الكشف بدل أن يمنع الإكمال (بند ٢٠٩).
    transfer_entry_ids = {
        transfer.journal_entry_id
        for transfer in _fx_transfers(treasury_account, date_from=start, date_to=end, as_of=end)
        if transfer.journal_entry_id
    }
    lines = (
        effective_journal_lines(treasury_account.company)
        .filter(
            account=treasury_account.account,
            entry__entry_date__gte=start,
            entry__entry_date__lte=end,
        )
        .exclude(entry_id__in=entry_ids)
        .exclude(entry_id__in=transfer_entry_ids)
        # TRE-4: قيود معروفة المصدر ليست «قيودًا يدوية»: الافتتاحي نقطة
        # البداية، وإعادة التقييم فرق عملة محسوب، وقيود الخزائن الشقيقة
        # تخص حسابًا آخر. كانت تُعرض موانع فتُقفل مطابقة البنك الأجنبي
        # بعد أول إعادة تقييم أو افتتاحي بلا أي مدخل يدوي حقيقي.
        .exclude(entry__source_type__in=("fx_revaluation", "treasury_opening"))
        .values("entry__id", "entry__number", "entry__entry_date", "entry__description")
        .annotate(debit=Sum("debit"), credit=Sum("credit"))
        .order_by("entry__entry_date")
    )
    sibling_ids = _sibling_entry_ids(treasury_account.company, treasury_account)
    if sibling_ids:
        lines = lines.exclude(entry_id__in=sibling_ids)
    return [
        {
            "entry_id": row["entry__id"],
            "number": row["entry__number"],
            "entry_date": str(row["entry__entry_date"]),
            "amount": _signed_amount(row).quantize(CENT, rounding=ROUND_HALF_UP),
        }
        for row in lines
    ]


def _fx_transfers(treasury_account, date_from=None, date_to=None, *, as_of=None):
    """تحويلات الخزينة بعملة الحساب الأجنبية نفسها (بند ٢٠٩).

    التحويل بين حسابين بعملة أجنبية واحدة يحمل مبلغه الأجنبي وسعر صرفه على
    المستند (`amount_fc`). إسقاطه من رصيد المطابقة كان يجعل رصيد الحساب
    صفرًا بعد أن استقبل 100 دولار، ويُعرض «قيدًا بعملة الشركة» في مانع
    يدوي وهو مستند معروف المبلغ بعملة الحساب — فتُستحيل مطابقة البنك
    الأجنبي مع أي تحويل. الحكم بنفس عملة الطرفين حتى يكون المبلغ الأجنبي
    بعملة الحساب لا بعملة أخرى.
    """
    from treasury.models import TreasuryTransfer

    currency_id = getattr(treasury_account, "currency_id", None)
    if currency_id is None:
        return []
    statuses = [TreasuryTransfer.Status.POSTED]
    if as_of is not None:
        statuses.append(TreasuryTransfer.Status.REVERSED)
    qs = (
        TreasuryTransfer.objects.filter(company=treasury_account.company, status__in=statuses)
        .filter(Q(from_account=treasury_account) | Q(to_account=treasury_account))
        # بند ٥٠: التحويل بين عملتين مختلفتين يحمل مبلغًا أجنبيًا لكل طرف،
        # فالحكم أن **طرف الحساب** بعملته — لا أن الطرفين بعملة واحدة.
        .filter(
            Q(from_account=treasury_account, from_account__currency_id=currency_id)
            | Q(to_account=treasury_account, to_account__currency_id=currency_id)
        )
        .select_related("from_account", "to_account", "journal_entry", "reversal_entry")
    )
    if date_from is not None:
        qs = qs.filter(transfer_date__gte=date_from)
    if date_to is not None:
        qs = qs.filter(transfer_date__lte=date_to)
    rows = list(qs.order_by("transfer_date", "pk"))
    if as_of is not None:
        # التحويل المعكوس كان فعّالًا حتى تاريخ العكس: قراءة الحالة الحالية
        # تمحو أثره من كشوف سابقة بأثر رجعي.
        rows = [row for row in rows if row.reversal_entry is None or row.reversal_entry.entry_date > as_of]
    return rows


def _fx_transfer_signed(treasury_account, transfer):
    """موجب للتحويل الداخل، سالب للخارج — بعملة الحساب.

    بند ٥٠: في التحويل بين عملتين لكل طرف مبلغه هو — المستلم يدخل بمبلغه
    (to_amount) والمرسل يخرج بمبلغه (from_amount). `amount_fc` كان يحمل
    مبلغ الطرفين حين كانا بعملة واحدة، ويبقى احتياطًا للمستندات القديمة.
    """
    if transfer.to_account_id == treasury_account.pk:
        amount = transfer.to_amount if transfer.to_amount is not None else transfer.amount_fc
        return Decimal(amount or 0)
    amount = transfer.from_amount if transfer.from_amount is not None else transfer.amount_fc
    return -Decimal(amount or 0)


def documents_without_entries(company, treasury_account, start, end):
    """مستندات على الحساب بلا قيد محاسبي — استثناءات لا فروق مطابقة (بند ٥٥).

    الشيك الوارد المودع للتحصيل ولم يُحصَّل بعد: الدفاتر لا تحمل له قيدًا حتى
    التحصيل، والكشف لا يعرفه بعد. عرضه «إيداعًا بالطريق» كان يظبّط الكشف على
    دفاتر ناقصة — الإيداع بالطريق فرق توقيت بين قيد قائم وكشف لم يلحقه. هنا
    يُعرض صريحًا لقائمة استثناءات، ولا يدخل الفرق المحسوب ولا الموانع.
    """
    from cheques.models import Cheque

    # ب-٨ / fix3-ب8: المودع قبل فترة المطابقة وما زال تحت التحصيل
    # عند نهايتها يبقى استثناءً ظاهرًا في الشهر التالي (كان يختفي
    # بفلتر بداية الفترة).
    cheques = Cheque.objects.filter(
        company=company,
        treasury_account=treasury_account,
        kind=Cheque.Kind.RECEIVED,
        status=Cheque.Status.UNDER_COLLECTION,
        deposit_date__lte=end,
    ).order_by("deposit_date", "pk")
    rows = []
    for cheque in cheques:
        if cheque.clearance_receipt_id is not None or cheque.journal_entry_id is not None:
            continue
        # صار للإيداع قيد «شيكات برسم التحصيل» (مدين 1130 / دائن ذمة الطرف)،
        # فلم يبقَ مستندًا بلا قيد. وهو ليس بندًا بنكيًا أصلًا (لا سطر على
        # البنك)، فلا يدخل الاستثناءات ولا الإيداعات بالطريق.
        if cheque.under_collection_entry_id:
            continue
        # وارد مؤجل له قيد استلام (أوراق قبض) — ليس بلا قيد.
        if cheque.post_dated_receipt_entry_id is not None:
            continue
        rows.append(
            {
                "kind": "cheque_without_entry",
                "document": f"شيك وارد {cheque.cheque_number}",
                "date": str(cheque.deposit_date),
                "amount": str(cheque.amount),
                "detail": "مودع للتحصيل بلا قيد محاسبي — لا يُحسب كإيداع بالطريق",
                "cheque": cheque.pk,
            }
        )
    # ب-٨ / fix3-ب8: الصادر القائم/المستحق بلا قيد إصدار/صرف
    # استثناء صريح أيضًا — التزام ورقي على البنك لا يراه الكشف ولا
    # الدفتر حتى الصرف. يُقرأ بتاريخ الإصدار أو الاستحقاق أيهما
    # وقع قبل نهاية الفترة، فلا يختفي بورقة ينقصها أحد التاريخين.
    issued = (
        Cheque.objects.filter(
            company=company,
            treasury_account=treasury_account,
            kind=Cheque.Kind.ISSUED,
            status__in=(Cheque.Status.PENDING, Cheque.Status.DUE),
        )
        .filter(Q(issue_date__lte=end) | Q(due_date__lte=end))
        .order_by("issue_date", "due_date", "pk")
    )
    for cheque in issued:
        if (
            cheque.clearance_payment_id is not None
            or cheque.journal_entry_id is not None
            or cheque.post_dated_issue_payment_id is not None
            or cheque.post_dated_interim_entry_id is not None
        ):
            continue
        rows.append(
            {
                "kind": "cheque_without_entry",
                "document": f"شيك صادر {cheque.cheque_number}",
                "date": str(cheque.issue_date or cheque.due_date),
                "amount": str(-cheque.amount),
                "detail": "صادر قائم/مستحق بلا قيد محاسبي — لا يُحسب كشيك معلّق/بالطريق حتى يُرحَّل إصداره أو يُصرف",
                "cheque": cheque.pk,
            }
        )
    return rows


def book_balance(company, treasury_account, date_to):
    """الرصيد الدفتري لحساب البنك حتى تاريخ معيّن.

    الحساب المنشأ عبر الواجهة له قيد treasury_opening داخل صافي
    القيود أصلًا، فلا يُضاف opening_balance مرة ثانية. الحساب القديم
    بلا قيد افتتاحي يُضاف افتتاحيه صراحةً (المسار القديم). وقيود
    الخزائن الشقيقة على حساب الدليل نفسه لا تدخل رصيد هذا الحساب.
    """
    if is_foreign_account(treasury_account):
        # كشف البنك بعملة الحساب: يُقارن برصيدها الأجنبي لا بالرصيد الأساسي.
        return fx_book_balance(treasury_account, date_to)
    lines = effective_journal_lines(company).filter(
        account=treasury_account.account,
        entry__entry_date__lte=date_to,
    )
    sibling_ids = _sibling_entry_ids(company, treasury_account)
    if sibling_ids:
        lines = lines.exclude(entry_id__in=sibling_ids)
    total = lines.aggregate(
        debit=Sum("debit"),
        credit=Sum("credit"),
    )
    journal_net = (total["debit"] or ZERO) - (total["credit"] or ZERO)
    # تحويل على دليل مشترك صافيه في القيود صفر؛ نصيب هذه الخزينة يُضاف.
    journal_net += sum(
        (amount for when, _entry, amount, _desc in _shared_gl_transfer_events(treasury_account) if when <= date_to),
        ZERO,
    )
    has_opening_journal = JournalEntry.objects.filter(
        company=company, source_type="treasury_opening", source_id=str(treasury_account.pk)
    ).exists()
    legacy_opening = ZERO if has_opening_journal else (treasury_account.opening_balance or ZERO)
    return (legacy_opening + journal_net).quantize(CENT, rounding=ROUND_HALF_UP)


def draft_blockers(company, treasury_account, start, end):
    """قيود مسودة على حساب البنك داخل الفترة — تمنع الإكمال.

    تُعرض كاملة (رقم القيد + تاريخه + بيانه) حتى تُرحَّل أو تُحذف أولًا.
    """
    drafts = list(
        JournalEntry.objects.filter(
            company=company,
            status=JournalEntry.Status.DRAFT,
            entry_date__gte=start,
            entry_date__lte=end,
            lines__account=treasury_account.account,
        )
        .distinct()
        .order_by("entry_date", "id")
    )
    if not drafts:
        return []
    return [
        {
            "kind": "draft_journals",
            "title": "قيود مسودة غير مرحّلة على حساب البنك",
            "path": "/accounting/journals",
            "count": len(drafts),
            "items": [
                {
                    "label": e.number,
                    "date": str(e.entry_date),
                    "detail": e.description or "",
                }
                for e in drafts[:10]
            ],
        }
    ]


def _pre_period_outstanding(company, treasury_account, period_start, gap_end=None):
    """بنود ما قبل الفترة لمطابقة أولى: كل قيد على الحساب قبل بدايتها.

    قيد الافتتاحي مستثنى — هو نقطة البداية لا بندًا معلّقًا.

    TRE-6: تُستخدم أيضًا لقيود الأشهر التي فاتت بلا مطابقة بين آخر مطابقة
    مكتملة وبداية الفترة (``gap_end`` = آخر يوم فيها): بلا ضمّها تبقى
    قيود تلك الأشهر خارج بنود آخر مطابقة وخارج قيود الفترة، فلا يراها أحد
    ويستحيل إقفال الفرق.
    """
    before = gap_end if gap_end is not None else period_start - datetime.timedelta(days=1)
    if is_foreign_account(treasury_account):
        rows = []
        for doc in _fx_docs(treasury_account, date_to=before, as_of=before):
            entry = doc.treasury_transaction.journal_entry if doc.treasury_transaction_id else None
            if entry is None:
                continue
            amount = _fx_signed(doc).quantize(CENT, rounding=ROUND_HALF_UP)
            if amount == 0:
                continue
            rows.append(
                {
                    "entry_id": entry.pk,
                    "number": entry.number,
                    "entry_date": str(entry.entry_date),
                    "description": entry.description or "",
                    "amount": amount,
                    "kind": "fx",
                    "from_reconciliation": None,
                    "from_period": "قبل الفترة",
                }
            )
        return rows
    lines = (
        effective_journal_lines(company)
        .filter(
            account=treasury_account.account,
            entry__entry_date__lte=before,
        )
        .exclude(entry__source_type="treasury_opening")
    )
    # بند ٤٢: نفس استبعاد book_items — أول مطابقة للحساب (أو شهر بعد فجوة)
    # تمرّ من هنا، فبلا الاستبعاد يرجع الزوج بندين معلّقين ±المبلغ.
    interim_ids = _post_dated_interim_entry_ids(company, treasury_account)
    if interim_ids:
        lines = lines.exclude(entry_id__in=interim_ids)
    sibling_ids = _sibling_entry_ids(company, treasury_account)
    if sibling_ids:
        lines = lines.exclude(entry_id__in=sibling_ids)
    grouped = (
        lines.values("entry__id", "entry__number", "entry__entry_date", "entry__description")
        .annotate(debit=Sum("debit"), credit=Sum("credit"))
        .order_by("entry__entry_date", "entry__id")
    )
    rows = []
    for row in grouped:
        amount = _signed_amount(row).quantize(CENT, rounding=ROUND_HALF_UP)
        if amount == 0:
            continue
        rows.append(
            {
                "entry_id": row["entry__id"],
                "number": row["entry__number"],
                "entry_date": str(row["entry__entry_date"]),
                "description": row["entry__description"] or "",
                "amount": amount,
                "kind": "book",
                "from_reconciliation": None,
                "from_period": "قبل الفترة",
            }
        )
    for when, entry, amount, desc in _shared_gl_transfer_events(treasury_account):
        if when <= before:
            rows.append(
                {
                    "entry_id": entry.pk,
                    "number": entry.number,
                    "entry_date": str(when),
                    "description": desc or entry.description or "",
                    "amount": amount.quantize(CENT, rounding=ROUND_HALF_UP),
                    "kind": "book",
                    "from_reconciliation": None,
                    "from_period": "قبل الفترة",
                }
            )
    rows.sort(key=lambda r: (r["entry_date"], r["entry_id"]))
    return rows


def opening_outstanding(company, treasury_account, period_start):
    """البنود المعلّقة الافتتاحية: من آخر مطابقة مكتملة للحساب نفسه
    انتهت قبل بداية هذه الفترة (حتى لو فاتت فترة بلا مطابقة)."""
    # period_end خاصية محسوبة وليست حقلًا — نفلتر بالتاريخ في بايثون.
    latest = None
    for cand in BankReconciliation.objects.filter(
        company=company,
        treasury_account=treasury_account,
        status=BankReconciliation.Status.COMPLETED,
    ).order_by("-year", "-month"):
        if cand.period_end < period_start:
            latest = cand
            break
    if latest is None:
        # مطابقة أولى للحساب: لا مطابقة سابقة تحمل المعلّق، فكل قيد قبل
        # الفترة بلا مقابل في الكشف بعد. بلا إظهاره يبقى أثره في الرصيد
        # الدفتري وحده، فلا يصل الفرق صفرًا والمطابقة مستحيلة.
        return _pre_period_outstanding(company, treasury_account, period_start)
    carried = list(latest.carried_items.select_related("journal_entry").all())
    rows = [
        {
            "entry_id": c.journal_entry_id,
            "number": c.journal_entry.number,
            "entry_date": str(c.journal_entry.entry_date),
            "description": c.journal_entry.description or "",
            "amount": c.amount,
            "kind": c.kind,
            "from_reconciliation": latest.pk,
            "from_period": f"{latest.year}/{latest.month:02d}",
        }
        for c in carried
    ]
    # TRE-6: أشهر بين آخر مطابقة مكتملة وبداية هذه الفترة بلا مطابقة:
    # قيودها لم تكن في بنود تلك المطابقة (وقعت بعد نهايتها) ولا في قيود
    # هذه الفترة (وقعت قبل بدايتها) — تُضم الآن بندًا معلّقًا ظاهرًا.
    gap_start = latest.period_end + datetime.timedelta(days=1)
    gap_end = period_start - datetime.timedelta(days=1)
    if gap_start <= gap_end:
        seen = {row["entry_id"] for row in rows}
        for row in _pre_period_outstanding(company, treasury_account, period_start, gap_end=gap_end):
            if row["entry_id"] in seen or row["entry_date"] < str(gap_start):
                continue
            row["from_period"] = row["entry_date"][:7]
            rows.append(row)
    return rows


def book_items(company, treasury_account, start, end):
    """سطور القيود الدفترية على حساب البنك: قيود الفترة (مجمّعة
    بالقيد: مدين − دائن) + البنود المعلّقة الافتتاحية من مطابقة سابقة."""
    if is_foreign_account(treasury_account):
        items = fx_book_items(treasury_account, start, end)
        seen_fx = {i["entry_id"] for i in items}
        for carried in opening_outstanding(company, treasury_account, start):
            if carried["entry_id"] in seen_fx:
                continue
            items.append(
                {
                    "entry_id": carried["entry_id"],
                    "number": carried["number"],
                    "entry_date": carried["entry_date"],
                    "description": carried["description"],
                    "debit": carried["amount"] if carried["amount"] > 0 else ZERO,
                    "credit": -carried["amount"] if carried["amount"] < 0 else ZERO,
                    "amount": carried["amount"],
                    "carried": True,
                    "carried_from": carried["from_period"],
                }
            )
        items.sort(key=lambda i: (i["entry_date"], i["entry_id"]))
        return items
    lines = effective_journal_lines(company).filter(
        account=treasury_account.account, entry__entry_date__gte=start, entry__entry_date__lte=end
    )
    # قيد افتتاح الحساب ليس بندًا قابلًا للمطابقة: هو رصيد بداية الكشف
    # نفسه، ويدخل الرصيد الدفتري عبر book_balance. حين يقع تاريخه داخل شهر
    # أول مطابقة كان يظهر «إيداعًا بالطريق» لا يقابله سطر كشف أبدًا فيستحيل
    # إكمال المطابقة.
    lines = lines.exclude(entry__source_type="treasury_opening")
    # بند ٤٢: زوج الإصدار المؤجل حركة داخلية صافية صفر على البنك —
    # يُستبعد من بنود المطابقة، ويبقى قيد التحصيل هو حركة البنك.
    interim_ids = _post_dated_interim_entry_ids(company, treasury_account)
    if interim_ids:
        lines = lines.exclude(entry_id__in=interim_ids)
    sibling_ids = _sibling_entry_ids(company, treasury_account)
    if sibling_ids:
        lines = lines.exclude(entry_id__in=sibling_ids)
    grouped = (
        lines.values("entry__id", "entry__number", "entry__entry_date", "entry__description", "entry__reversal_of_id")
        .annotate(debit=Sum("debit"), credit=Sum("credit"))
        .order_by("entry__entry_date", "entry__id")
    )
    items = []
    for row in grouped:
        amount = _signed_amount(row).quantize(CENT, rounding=ROUND_HALF_UP)
        if amount == 0:
            continue
        items.append(
            {
                "entry_id": row["entry__id"],
                "number": row["entry__number"],
                "entry_date": str(row["entry__entry_date"]),
                "description": row["entry__description"] or "",
                "debit": row["debit"] or ZERO,
                "credit": row["credit"] or ZERO,
                "amount": amount,
                "carried": False,
                "carried_from": None,
                "reversal_of_id": row["entry__reversal_of_id"],
            }
        )
    for when, entry, amount, desc in _shared_gl_transfer_events(treasury_account):
        if start <= when <= end:
            items.append(
                {
                    "entry_id": entry.pk,
                    "number": entry.number,
                    "entry_date": str(when),
                    "description": desc or entry.description or "",
                    "debit": amount if amount > 0 else ZERO,
                    "credit": -amount if amount < 0 else ZERO,
                    "amount": amount.quantize(CENT, rounding=ROUND_HALF_UP),
                    "carried": False,
                    "carried_from": None,
                }
            )
    seen = {i["entry_id"] for i in items}
    for carried in opening_outstanding(company, treasury_account, start):
        if carried["entry_id"] in seen:
            continue
        items.append(
            {
                "entry_id": carried["entry_id"],
                "number": carried["number"],
                "entry_date": carried["entry_date"],
                "description": carried["description"],
                "debit": carried["amount"] if carried["amount"] > 0 else ZERO,
                "credit": -carried["amount"] if carried["amount"] < 0 else ZERO,
                "amount": carried["amount"],
                "carried": True,
                "carried_from": carried["from_period"],
            }
        )
    items.sort(key=lambda i: (i["entry_date"], i["entry_id"]))
    return items


def statement_line_invoices(lines):
    """فواتير كل بند كشف: بند ← قيد ← حركة خزينة ← إيصال/دفعة ← تخصيصات ← فاتورة.

    المسار كله موجود في الموديل (لا حقل جديد ولا هجرة): قيد بند الكشف هو
    قيد حركة خزينة، والإيصال/الدفعة مربوطان بتلك الحركة OneToOne. هنا
    تُجمَّع الخريطة باستعلامات ثابتة (٥) لكل صفحة مهما كان عدد البنود،
    لا استعلام لكل بند.

    القيد اليدوي (بلا حركة خزينة) ليس له مستند سداد، فبندُه يخرج بقائمة
    فاضية — والعمود يظهر فارغًا لا مخفيًا.
    """
    entry_ids = [line.matched_entry_id for line in lines if line.matched_entry_id]
    if not entry_ids:
        return {}
    from purchasing.models import PaymentAllocation, SupplierPayment
    from retail.models import CustomerReceipt, ReceiptAllocation
    from treasury.models import TreasuryTransaction

    txn_by_entry = dict(
        TreasuryTransaction.objects.filter(journal_entry_id__in=entry_ids).values_list("journal_entry_id", "id")
    )
    if not txn_by_entry:
        return {}
    entry_by_txn = {txn_id: entry_id for entry_id, txn_id in txn_by_entry.items()}
    txn_ids = list(entry_by_txn)
    rows = {}

    def add(entry_id, source, document_id, document_number, amount, invoice):
        rows.setdefault(entry_id, []).append(
            {
                "source": source,
                "document_id": document_id,
                "document_number": document_number,
                "amount": str(amount),
                "invoice_id": invoice.pk,
                "invoice_number": invoice.number,
                "invoice_status": invoice.status,
                "invoice_side": "sales" if source == "receipt" else "purchase",
            }
        )

    receipts = dict(
        CustomerReceipt.objects.filter(treasury_transaction_id__in=txn_ids).values_list("treasury_transaction_id", "id")
    )
    receipt_numbers = dict(CustomerReceipt.objects.filter(pk__in=receipts.values()).values_list("pk", "number"))
    receipt_txn_by_id = {receipt_id: txn_id for txn_id, receipt_id in receipts.items()}
    if receipts:
        for alloc in ReceiptAllocation.objects.filter(receipt_id__in=receipts.values()).select_related("invoice"):
            entry_id = entry_by_txn.get(receipt_txn_by_id.get(alloc.receipt_id))
            if entry_id is None:
                continue
            add(
                entry_id,
                "receipt",
                alloc.receipt_id,
                receipt_numbers.get(alloc.receipt_id, ""),
                alloc.amount,
                alloc.invoice,
            )

    payments = dict(
        SupplierPayment.objects.filter(treasury_transaction_id__in=txn_ids).values_list("treasury_transaction_id", "id")
    )
    payment_numbers = dict(SupplierPayment.objects.filter(pk__in=payments.values()).values_list("pk", "number"))
    payment_txn_by_id = {payment_id: txn_id for txn_id, payment_id in payments.items()}
    if payments:
        for alloc in PaymentAllocation.objects.filter(payment_id__in=payments.values()).select_related("invoice"):
            entry_id = entry_by_txn.get(payment_txn_by_id.get(alloc.payment_id))
            if entry_id is None:
                continue
            add(
                entry_id,
                "payment",
                alloc.payment_id,
                payment_numbers.get(alloc.payment_id, ""),
                alloc.amount,
                alloc.invoice,
            )

    for entry_id, items in rows.items():
        items.sort(key=lambda row: (row["invoice_side"], row["invoice_number"] or ""))
    return rows


def compute_summary(recon):
    """ملخص المطابقة كاملًا: أرصدة + بنود دفترية (بعلامة مطابَق/غير
    مطابَق) + بنود كشف + موانع + قابلية الإكمال. لا يغيّر شيئًا."""
    account = recon.treasury_account
    start, end = recon.period_start, recon.period_end
    book = book_balance(recon.company, account, end)
    items = book_items(recon.company, account, start, end)
    lines = list(
        recon.statement_lines.select_related("matched_entry").prefetch_related("match_allocations__journal_entry")
    )
    line_invoices = statement_line_invoices(lines)
    matched_entry_ids = {l.matched_entry_id for l in lines if l.matched_entry_id}
    # توزيعات المطابقة: مجموع موقَّع لكل قيد دفتري ولكل بند كشف.
    allocated_by_entry = {}
    allocated_by_line = {}
    for line in lines:
        total = ZERO
        for alloc in line.match_allocations.all():
            allocated_by_entry[alloc.journal_entry_id] = (
                allocated_by_entry.get(alloc.journal_entry_id, ZERO) + alloc.amount
            )
            total += alloc.amount
        allocated_by_line[line.pk] = total
    for item in items:
        legacy = item["entry_id"] in matched_entry_ids
        allocated = item["amount"] if legacy else allocated_by_entry.get(item["entry_id"], ZERO)
        item["allocated_amount"] = allocated.quantize(CENT, rounding=ROUND_HALF_UP)
        item["unmatched_amount"] = (item["amount"] - allocated).quantize(CENT, rounding=ROUND_HALF_UP)
        item["matched"] = item["unmatched_amount"] == 0
    # fix3-ب9: أصل وعكسه داخل فترة المطابقة نفسها وكلاهما غير مطابَق
    # بكشف: صافيهما صفر على البنك، لكن بقاءهما بندين معلّقين ±المبلغ
    # كان يجعل الإكمال مستحيلًا بلا بند كشف يقابلهما. يُقاصّان معًا
    # بشرط ألا يكون لأيٍّ منهما تخصيص كشف، فلا يُبتلع بند ظهر فعلًا
    # في الكشف.
    by_entry = {i["entry_id"]: i for i in items}
    for item in items:
        original = by_entry.get(item.get("reversal_of_id") or -1)
        if original is None or original is item:
            continue
        if item["matched"] or original["matched"]:
            continue
        if item["allocated_amount"] != 0 or original["allocated_amount"] != 0:
            continue
        if item["unmatched_amount"] + original["unmatched_amount"] != 0:
            continue
        for netted in (item, original):
            netted["allocated_amount"] = netted["amount"]
            netted["unmatched_amount"] = ZERO
            netted["matched"] = True
            netted["netted_reversal"] = True
    # المعلّق هو الجزء غير المطابَق فقط (مطابقة جزئية تُحتسب بقدرها).
    deposits_in_transit = sum(
        (i["unmatched_amount"] for i in items if i["unmatched_amount"] > 0),
        ZERO,
    ).quantize(CENT, rounding=ROUND_HALF_UP)
    outstanding_cheques = sum(
        (-i["unmatched_amount"] for i in items if i["unmatched_amount"] < 0),
        ZERO,
    ).quantize(CENT, rounding=ROUND_HALF_UP)
    adjusted = (book - deposits_in_transit + outstanding_cheques).quantize(CENT, rounding=ROUND_HALF_UP)
    statement = (recon.statement_balance or ZERO).quantize(CENT, rounding=ROUND_HALF_UP)
    difference = (statement - adjusted).quantize(CENT, rounding=ROUND_HALF_UP)

    def _line_unmatched(line):
        if line.matched_entry_id:
            return ZERO
        return (line.amount - allocated_by_line.get(line.pk, ZERO)).quantize(CENT, rounding=ROUND_HALF_UP)

    def _line_status(line, allocated):
        if line.matched_entry_id or abs(allocated) >= abs(line.amount):
            return "MATCHED"
        return "PARTIALLY_MATCHED" if allocated != 0 else "UNMATCHED"

    unmatched_lines = [l for l in lines if _line_unmatched(l) != 0]
    statement_lines_total = sum(
        (l.amount for l in lines),
        ZERO,
    ).quantize(CENT, rounding=ROUND_HALF_UP)
    # ب-٦: مسودات شهور الفجوة الداخلة في هذه المطابقة مانع كمسودات
    # شهرها — ترحيلها يغيّر بنود المدى كله.
    _earliest, _latest = statement_line_window(recon)
    blockers = draft_blockers(recon.company, account, _earliest or start, end)
    # LM-004: تسلسل كشف الحساب — رصيد الشهر السابق (المطابقة المكتملة الأخيرة)
    # + حركة بنود هذا الشهر = رصيد الكشف الحالي. بلا هذا الفحص كان خطأ إدخال
    # بند (أو رقم رصيد) يمرّ ما دامت الدفاتر تطابقت مع رقم خاطئ.
    previous = (
        BankReconciliation.objects.filter(
            company=recon.company,
            treasury_account=account,
            status=BankReconciliation.Status.COMPLETED,
        )
        .exclude(pk=recon.pk)
        .filter(Q(year__lt=recon.year) | Q(year=recon.year, month__lt=recon.month))
        .order_by("-year", "-month")
        .first()
    )
    statement_chain = None
    if previous is not None and previous.statement_balance is not None:
        previous_balance = Decimal(previous.statement_balance).quantize(CENT, rounding=ROUND_HALF_UP)
        # بند 53: حركة الشهر الحالي وحدها تتجاهل شهورًا فاتت بلا مطابقة،
        # فمطابقة صحيحة لشهر بعد فجوة كانت تُرفض برصيد متوقع ناقص (فبراير
        # 165,000 مقابل متوقع 155,000 لأن حركة يناير لم تُحسب). حركة المدى
        # كله تُجمع: كل بنود كشف الحساب بعد آخر مطابقة مكتملة وحتى نهاية
        # هذا الشهر، أيًّا كان الشهر الذي سُجّلت فيه.
        chain_lines_total = (
            StatementLine.objects.filter(
                reconciliation__company=recon.company,
                reconciliation__treasury_account=account,
                line_date__gt=previous.period_end,
                line_date__lte=end,
            ).aggregate(total=Sum("amount"))["total"]
            or ZERO
        ).quantize(CENT, rounding=ROUND_HALF_UP)
        expected_statement = (previous_balance + chain_lines_total).quantize(CENT, rounding=ROUND_HALF_UP)
        # الشهور بين آخر مطابقة مكتملة وهذا الشهر التي لا مطابقة لها أصلًا:
        # بلا مطابقة لا تُسجَّل حركتها، فلا يصح الحكم على التسلسل.
        gap_months = []
        cursor_year, cursor_month = previous.year, previous.month
        while True:
            cursor_month += 1
            if cursor_month > 12:
                cursor_year, cursor_month = cursor_year + 1, 1
            if (cursor_year, cursor_month) >= (recon.year, recon.month):
                break
            if not BankReconciliation.objects.filter(
                company=recon.company,
                treasury_account=account,
                year=cursor_year,
                month=cursor_month,
            ).exists():
                gap_months.append(f"{cursor_year}-{cursor_month:02d}")
        statement_chain = {
            "previous_id": previous.pk,
            "previous_month": f"{previous.year}-{previous.month:02d}",
            "previous_balance": str(previous_balance),
            "lines_total": str(chain_lines_total),
            "gap_months": gap_months,
            "expected_balance": str(expected_statement),
            "statement_balance": str(statement),
            "ok": expected_statement == statement,
        }
        if expected_statement != statement:
            if gap_months:
                # الرسالة الصحيحة هنا «طابق الشهور بالترتيب»: الرصيد المتوقع
                # ناقص لأن حركة شهر كامل غير مسجَّلة، لا لأن رصيدًا أُدخل خطأ.
                blockers.append(
                    {
                        "kind": "statement_chain_gap",
                        "title": "شهور بلا مطابقة بين آخر مطابقة مكتملة وهذا الشهر",
                        "path": "/reconciliation",
                        "count": len(gap_months),
                        "items": [
                            {
                                "label": month,
                                "date": str(start),
                                "detail": (
                                    f"لا مطابقة لهذا الشهر، فحركته غير محسوبة في التسلسل — "
                                    f"طابق الشهور بالترتيب: {', '.join(gap_months)}. "
                                    f"المتوقع من آخر رصيد مكتمل ({statement_chain['previous_month']}): "
                                    f"{expected_statement}، والمسجَّل {statement}"
                                ),
                            }
                            for month in gap_months[:10]
                        ],
                    }
                )
            else:
                blockers.append(
                    {
                        "kind": "statement_chain",
                        "title": "رصيد الكشف لا يساوي رصيد الشهر السابق + حركة الشهر",
                        "path": "/reconciliation",
                        "count": 1,
                        "items": [
                            {
                                "label": statement_chain["previous_month"],
                                "date": str(start),
                                "detail": (
                                    f"رصيد {statement_chain['previous_month']}: {previous_balance} + حركة الشهر: "
                                    f"{chain_lines_total} = {expected_statement}، والمسجَّل {statement}"
                                ),
                            }
                        ],
                    }
                )
    if is_foreign_account(account):
        unpriced = fx_unpriced_entries(account, start, end)
        if unpriced:
            blockers.append(
                {
                    "kind": "foreign_manual_entries",
                    "title": "قيود بعملة الشركة على حساب بعملة أجنبية",
                    "path": "/reconciliation",
                    "count": len(unpriced),
                    "items": [
                        {
                            "label": row["number"],
                            "date": row["entry_date"],
                            "detail": f"مبلغ بعملة الشركة {row['amount']} — لا يُقابَل بكشف بعملة الحساب",
                        }
                        for row in unpriced[:10]
                    ],
                }
            )
    # بند كشف غير مطابَق (كليًا أو جزئيًا) يمنع الإكمال حتى لو كان صافي
    # الفرق صفرًا (إيداع 1000 وسحب −1000 غير مطابقين يُلغيان بعضهما).
    if unmatched_lines:
        blockers.append(
            {
                "kind": "unmatched_statement_lines",
                "title": "بنود في كشف البنك لم تُطابَق بالدفاتر",
                "path": "/reconciliation",
                "count": len(unmatched_lines),
                "items": [
                    {
                        "label": l.reference or str(l.pk),
                        "date": str(l.line_date),
                        "detail": f"{l.description or ''} ({_line_unmatched(l)})".strip(),
                    }
                    for l in unmatched_lines[:10]
                ],
            }
        )
    return {
        "currency_code": (account.currency.code if is_foreign_account(account) else None),
        # استثناءات: مستندات بلا قيد — تُعرض ولا تدخل الفرق (بند ٥٥).
        "exceptions": documents_without_entries(recon.company, account, start, end),
        "book_balance": book,
        "statement_balance": statement,
        "statement_lines_total": statement_lines_total,
        "deposits_in_transit": deposits_in_transit,
        "outstanding_cheques": outstanding_cheques,
        "adjusted_balance": adjusted,
        "difference": difference,
        "book_items": items,
        "statement_lines": [
            {
                "id": l.pk,
                "line_date": str(l.line_date),
                "description": l.description,
                "amount": l.amount,
                "reference": l.reference,
                "source": l.source,
                "matched_entry": l.matched_entry_id,
                "matched_entry_number": (l.matched_entry.number if l.matched_entry else None),
                "allocated_amount": (l.amount if l.matched_entry_id else allocated_by_line.get(l.pk, ZERO)),
                "unmatched_amount": _line_unmatched(l),
                # حالة مشتقة بلا عمود جديد: غير مطابَق / جزئي / كامل.
                "matched_total": (l.amount if l.matched_entry_id else allocated_by_line.get(l.pk, ZERO)),
                "match_status": _line_status(l, allocated_by_line.get(l.pk, ZERO)),
                # فواتير البند: كل مستند سداد مطابَق بكل فواتيره (إيصال
                # ودفعة معًا لو الاثنان على القيد نفسه)، مع حالة الفاتورة
                # حتى تُعرض وإن كانت مدفوعة أو ملغاة.
                "invoices": line_invoices.get(l.matched_entry_id, []),
                "allocations": [
                    {
                        "id": a.pk,
                        "journal_entry": a.journal_entry_id,
                        "entry_number": a.journal_entry.number,
                        "amount": a.amount,
                    }
                    for a in l.match_allocations.all()
                ],
            }
            for l in lines
        ],
        "unmatched_statement_lines": [
            {
                "id": l.pk,
                "line_date": str(l.line_date),
                "description": l.description,
                "amount": l.amount,
                "reference": l.reference,
                "unmatched_amount": _line_unmatched(l),
            }
            for l in unmatched_lines
        ],
        "statement_chain": statement_chain,
        "blockers": blockers,
        "can_complete": (not blockers) and difference == 0,
    }


@transaction.atomic
def create_bank_fee_from_line(*, recon, line, expense_account=None, amount=None, user=None):
    """رسوم بنكية من بند الكشف مباشرة (L-033): قيد مصروف + مطابقة البند.

    كان بند «رسوم بنكية» في الكشف لا سبيل لترحيله من شاشة المطابقة: المستخدم
    يسجّل قيدًا يدويًا ثم يطابقه، أو يترك البند غير مطابَق فتتعطّل المطابقة.
    هنا يُرحَّل القيد الصحيح (مدين حساب الرسوم / دائن حساب البنك) بتاريخ بند
    الكشف، ثم يُطابَق البند بالقيد نفسه في خطوة واحدة.
    """
    _require_draft(recon)
    account = recon.treasury_account
    if line.matched_entry_id:
        raise ValueError("بند الكشف مطابَق بالفعل — اعكس المطابقة أولًا.")
    if line.reconciliation_id != recon.pk:
        raise ValueError("بند الكشف لا يتبع هذه المطابقة.")
    fee = Decimal(str(amount if amount not in (None, "") else abs(line.amount)))
    if fee <= 0:
        raise ValueError("مبلغ الرسوم يجب أن يكون أكبر من صفر.")
    if line.amount >= 0:
        raise ValueError("بند الكشف ليس سحبًا — رسوم البنك تُسجَّل من بند سالب (سحب).")
    if fee > abs(line.amount):
        raise ValueError("مبلغ الرسوم أكبر من مبلغ بند الكشف.")
    # رسالة صريحة بدل خطأ المتبقي العام: المستخدم يعرف فورًا إن الرسوم
    # أكبر من المتبقي في البند، لا إن المطابقة فشلت لسبب غامض.
    summary_now = compute_summary(recon)
    row_now = next((row for row in summary_now["statement_lines"] if row["id"] == line.pk), None)
    remaining_amount = abs(row_now["unmatched_amount"]) if row_now else abs(line.amount)
    if fee > remaining_amount:
        raise ValueError(f"الرسوم أكبر من المتبقي في البند ({remaining_amount}) — البند مطابَق جزئيًا بالفعل.")
    bank_account = account.account
    if bank_account is None:
        raise ValueError("حساب البنك غير مربوط بحساب دليل — اربطه أولًا.")
    if expense_account is None:
        # الافتراضي حساب البنوك والعمولات المستقل (6010)، ويبقى قابلًا
        # للتغيير بباراميتر لكل عملية.
        expense_account = get_or_create_account(recon.company, "6010")
    if expense_account.company_id != recon.company_id:
        raise ValueError("حساب الرسوم لا يتبع الشركة.")
    if expense_account.kind != "expense":
        raise ValueError(f"الحساب {expense_account.code} ليس حساب مصروف.")
    # بند ٥٢: بند رسوم بتاريخ داخل فترة مقفلة كان يُرفض ترحيله، فيبقى البند
    # غير مطابَق بلا أي مسار يصفّيه والمطابقة لا تكتمل. يُرحَّل القيد في أول
    # يوم مفتوح بعد تاريخ البند، ويبقى تاريخ البند في الوصف والتدقيق.
    entry_date = first_open_entry_date(recon.company, line.line_date)
    description = f"رسوم بنكية — {line.description or 'كشف البنك'}"
    if entry_date != line.line_date:
        description = f"{description} (تاريخ البند {line.line_date})"
    # بند ٦: القيد كان يُرحَّل مباشرة على حساب البنك بلا حركة خزينة، فينقص
    # الرصيد الدفتري 1010 ولا يتحرك الرصيد التشغيلي، فينفصل التشغيلي عن
    # الدليل نهائيًا (456,950 مقابل 457,175) وتكسر مطابقة الخزينة بكل رسوم.
    # الترحيل الآن عبر خدمة الخزينة: حركة صرف + قيدها + خصم الرصيد التشغيلي
    # في عملية واحدة، والقيد نفسه يُطابَق بالبند كما كان.
    # confirm_negative_treasury: بند الكشف نفسه هو إثبات أن البنك خصم الرسوم
    # فعلًا؛ رفضها لرصيد تشغيلي سالب يترك البند بلا مطابقة — وهو العطل نفسه.
    from treasury.models import TreasuryTransaction
    from treasury.services import post_treasury_transaction

    txn = post_treasury_transaction(
        company=recon.company,
        treasury_account=account,
        kind=TreasuryTransaction.Kind.PAYMENT,
        amount=fee,
        transaction_date=entry_date,
        description=description,
        counterpart_account=expense_account,
        created_by=user,
        branch=account.branch,
        journal_source_type="bank_fee",
        journal_source_id=str(line.pk),
        confirm_negative_treasury=True,
    )
    entry = txn.journal_entry
    _match_line_to_entry(recon=recon, line=line, entry=entry, entry_date=entry_date, user=user, amount=fee)
    # رسوم من بند الكشف = مصروف جديد + مطابقة بند: قرار مالي يُسجَّل بمن اتخذه
    # وبأي بند وبأي مبلغ. كان الدالة بلا حدث تدقيق (حارس التغطية يلقطها).
    log_action(
        user=user,
        company=recon.company,
        action="create",
        resource_type="bank_fee",
        object_id=line.pk,
        label=f"رسوم بنكية — {line.description or 'كشف البنك'}",
        details={
            "reconciliation": recon.pk,
            "statement_line": line.pk,
            "amount": str(fee),
            "expense_account": expense_account.code,
            "journal_entry": entry.pk,
            "line_date": str(line.line_date),
            "entry_date": str(entry_date),
            # تأكيد الرصيد السالب مأخوذ تلقائيًا من بند الكشف نفسه، لا من
            # المستخدم — يُسجّل صريحًا ليراه من يراجع الحركة.
            "negative_treasury_auto_confirmed": True,
            "negative_treasury_confirmation_source": "statement_line",
            "treasury_transaction": txn.pk,
        },
    )
    return entry


def create_bank_income_from_line(*, recon, line, income_account=None, amount=None, user=None):
    """إيراد/فرق بنكي من بند كشف موجب (بند ٥٢): قيد + مطابقة البند.

    البند الموجب (إيداع/فرق لصالح البنك) لم يكن له أي مسار: مسار الرسوم
    يرفض الموجب، فيبقى البند غير مطابَق بلا طريق والمطابقة لا تكتمل.
    القيد: مدين حساب البنك / دائن حساب الإيراد المربوط في إعدادات
    المحاسبة — بلا كود محفور، وغياب الربط يوقف العملية برسالة تسمّيه.
    """
    _require_draft(recon)
    account = recon.treasury_account
    if line.matched_entry_id:
        raise ValueError("بند الكشف مطابَق بالفعل — اعكس المطابقة أولًا.")
    if line.reconciliation_id != recon.pk:
        raise ValueError("بند الكشف لا يتبع هذه المطابقة.")
    value = Decimal(str(amount if amount not in (None, "") else abs(line.amount)))
    if value <= 0:
        raise ValueError("مبلغ الإيراد يجب أن يكون أكبر من صفر.")
    if line.amount <= 0:
        raise ValueError("بند الكشف ليس إيداعًا — الإيراد البنكي يُسجَّل من بند موجب.")
    if value > abs(line.amount):
        raise ValueError("مبلغ الإيراد أكبر من مبلغ بند الكشف.")
    summary_now = compute_summary(recon)
    row_now = next((row for row in summary_now["statement_lines"] if row["id"] == line.pk), None)
    remaining_amount = abs(row_now["unmatched_amount"]) if row_now else abs(line.amount)
    if value > remaining_amount:
        raise ValueError(f"الإيراد أكبر من المتبقي في البند ({remaining_amount}) — البند مطابَق جزئيًا بالفعل.")
    bank_account = account.account
    if bank_account is None:
        raise ValueError("حساب البنك غير مربوط بحساب دليل — اربطه أولًا.")
    if income_account is None:
        income_account = linked_account(recon.company, "bank_income_account")
    if income_account.company_id != recon.company_id:
        raise ValueError("حساب الإيراد لا يتبع الشركة.")
    if income_account.kind != "revenue":
        raise ValueError(f"الحساب {income_account.code} ليس حساب إيراد.")
    entry_date = first_open_entry_date(recon.company, line.line_date)
    description = f"إيراد بنكي — {line.description or 'كشف البنك'}"
    if entry_date != line.line_date:
        description = f"{description} (تاريخ البند {line.line_date})"
    # بند ٦: نفس عطل مسار الرسوم — قيد على حساب البنك بلا حركة خزينة يترك
    # الرصيد التشغيلي متأخرًا عن الدليل. حركة قبض مرتبطة بالقيد تُبقي
    # الاثنين متساويين.
    from treasury.models import TreasuryTransaction
    from treasury.services import post_treasury_transaction

    txn = post_treasury_transaction(
        company=recon.company,
        treasury_account=account,
        kind=TreasuryTransaction.Kind.RECEIPT,
        amount=value,
        transaction_date=entry_date,
        description=description,
        counterpart_account=income_account,
        created_by=user,
        branch=account.branch,
        journal_source_type="bank_income",
        journal_source_id=str(line.pk),
    )
    entry = txn.journal_entry
    _match_line_to_entry(recon=recon, line=line, entry=entry, entry_date=entry_date, user=user, amount=value)
    log_action(
        user=user,
        company=recon.company,
        action="create",
        resource_type="bank_income",
        object_id=line.pk,
        label=f"إيراد بنكي — {line.description or 'كشف البنك'}",
        details={
            "reconciliation": recon.pk,
            "statement_line": line.pk,
            "amount": str(value),
            "income_account": income_account.code,
            "journal_entry": entry.pk,
            "line_date": str(line.line_date),
            "entry_date": str(entry_date),
        },
    )
    return entry


def _match_line_to_entry(*, recon, line, entry, entry_date, user, amount=None):
    """يطابق بند الكشف بالقيد؛ ولو القيد رُحّل في فترة لاحقة يُطابَق مباشرة.

    بند ٥٢: القيد المرحّل في أول فترة مفتوحة بعد تاريخ البند لا يظهر في
    بنود مطابقة الشهر الأصلي (بنود المطابقة قيود فترتها)، فتمريره على
    ``match_statement_line`` كان يرفضه ويترك البند معلّقًا من جديد.

    المبلغ الجزئي يُسجَّل **توزيعًا** لا ``matched_entry``: علم المطابقة
    يعني «البند مقفول بالكامل» (‏``_line_unmatched`` تُصفّر أي بند له
    matched_entry)، فتعليم بند ١٠٠ مطابَق بعد إيراد ٥٠ كان يُخفي الـ٥٠
    الباقية من فرق المطابقة وتطلع المطابقة متوازنة وهي ليست كذلك.
    """
    # المسار العادي أولًا: match_statement_line بيعرف يعمل المطابقة الكاملة
    # أو التوزيع الجزئي بنفسه. ويُستدعى كذلك لو القيد مرحّل في فترة لاحقة
    # وقيدُه داخل بنود المطابقة (حالة التاريخ المنقول داخل نفس الفترة).
    # المبلغ بإشارة بند الكشف: مبلغ المطابقة يجب أن يطابق إشارة البند
    # (رسوم −٥٠٠ تُطابَق بـ−٥٠٠ لا بـ+٥٠٠).
    raw = Decimal(str(amount if amount not in (None, "") else line.amount)).quantize(CENT, rounding=ROUND_HALF_UP)
    requested = abs(raw) if line.amount > 0 else -abs(raw)
    try:
        return match_statement_line(recon=recon, line=line, journal_entry=entry, user=user, amount=requested)
    except ValueError as exc:
        if "ليس من بنود هذه المطابقة" not in str(exc):
            raise
    line_remaining = (line.amount - _line_allocated_total(line)).quantize(CENT, rounding=ROUND_HALF_UP)
    if abs(requested) >= abs(line_remaining):
        line.matched_entry = entry
        line.save(update_fields=["matched_entry"])
    else:
        StatementMatchAllocation.objects.create(
            statement_line=line,
            journal_entry=entry,
            amount=requested,
            created_by=user,
        )
    log_action(
        user=user,
        company=recon.company,
        action="update",
        resource_type="bank_reconciliation",
        object_id=recon.pk,
        label=f"مطابقة {recon.treasury_account.name} — {recon.year}-{recon.month:02d}",
        details={
            "event": "statement_line_matched",
            "statement_line": line.pk,
            "journal_entry": entry.pk,
            "amount": str(requested),
            "line_date": str(line.line_date),
            "entry_date": str(entry_date),
        },
    )
    return None


def _line_allocated_total(line):
    """إجمالي ما طوبق على البند من توزيعات (بلا علم المطابقة الكامل)."""
    return StatementMatchAllocation.objects.filter(statement_line=line).aggregate(total=Sum("amount"))["total"] or ZERO


def _require_draft(recon):
    # الحالة من قاعدة البيانات لا من النسخة المحمّلة: نسخة قديمة
    # (قبل الإكمال) يجب ألا تفتح مطابقة مقفلة.
    status = (
        BankReconciliation.objects.filter(pk=recon.pk).values_list("status", flat=True).first()
        if recon.pk
        else recon.status
    )
    if status != BankReconciliation.Status.DRAFT:
        raise ValueError("المطابقة مكتملة ومقفلة — أعد فتحها أولًا للتعديل.")


def _require_bank_account(account):
    if account.kind != TreasuryAccount.Kind.BANK:
        raise ValueError("المطابقة للبنك فقط — اختر حساب خزينة من نوع بنك.")


def _lock_recon(recon):
    """قفل سجل المطابقة وإعادة فحص حالته داخل المعاملة.

    يسلّسل الإضافة اليدوية والاستيراد مع الإكمال: من يمسك القفل
    أولًا يُكمل عمله، والآخر يرى الحالة الجديدة فيُرفض إن اكتملت
    المطابقة بدل حفظ بنود داخل مطابقة مقفلة. يجب استدعاؤها داخل
    معاملة.
    """
    try:
        locked_recon = BankReconciliation.objects.select_for_update().get(pk=recon.pk)
    except BankReconciliation.DoesNotExist as exc:
        raise ValueError("المطابقة غير موجودة.") from exc
    _require_draft(locked_recon)
    return locked_recon


def _lock_recon_and_line(recon, line):
    """قفل المطابقة ثم بند الكشف بترتيب ثابت وإعادة قراءتهما.

    قفل المطابقة يسلّسل التخصيص مع الإكمال/إعادة الفتح وبقية
    تعديلات المطابقة، وقفل البند يمنع طلبين متزامنين من قراءة
    المتبقي نفسه قبل حفظ أيٍّ منهما. يجب استدعاؤها داخل معاملة.
    """
    try:
        locked_recon = BankReconciliation.objects.select_for_update().get(pk=recon.pk)
    except BankReconciliation.DoesNotExist as exc:
        raise ValueError("المطابقة غير موجودة.") from exc
    _require_draft(locked_recon)
    try:
        locked_line = StatementLine.objects.select_for_update().get(pk=line.pk)
    except StatementLine.DoesNotExist as exc:
        raise ValueError("بند الكشف غير موجود.") from exc
    if locked_line.reconciliation_id != locked_recon.pk:
        raise ValueError("بند الكشف لا ينتمي إلى هذه المطابقة.")
    return locked_recon, locked_line


@transaction.atomic
@transaction.atomic
def create_reconciliation(*, company, treasury_account, year, month, statement_balance, created_by=None):
    """إنشاء مطابقة شهرية جديدة لحساب بنكي.

    رصيد الكشف يُقرأ رقمًا صريحًا: نص غير رقمي كان يرفع InvalidOperation
    فيصل خطأ 500 بدل 400 برسالة. والحساب يُقفل قبل فحص التكرار حتى
    يتسلسل إنشاءان متزامنان لنفس الشهر فيرى الثاني صف الأول فيُرفض.
    """
    _require_bank_account(treasury_account)
    if treasury_account.company_id != company.pk:
        raise ValueError("حساب الخزينة لا ينتمي إلى هذه الشركة.")
    try:
        year = int(year)
        month = int(month)
    except (TypeError, ValueError):
        raise ValueError("السنة والشهر يجب أن يكونا رقمين.") from None
    if not (1 <= month <= 12):
        raise ValueError("الشهر يجب أن يكون بين 1 و 12.")
    if not (2000 <= year <= 2100):
        raise ValueError("السنة غير صحيحة.")
    try:
        statement_balance = Decimal(str(statement_balance))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError("رصيد كشف البنك غير صحيح — أدخل رقمًا.") from None
    TreasuryAccount.objects.select_for_update().filter(pk=treasury_account.pk).first()
    if BankReconciliation.objects.filter(
        company=company,
        treasury_account=treasury_account,
        year=year,
        month=month,
    ).exists():
        raise ValueError("توجد مطابقة بالفعل لهذا الحساب وهذا الشهر.")
    recon = BankReconciliation.objects.create(
        company=company,
        treasury_account=treasury_account,
        year=year,
        month=month,
        statement_balance=statement_balance,
        created_by=created_by,
    )
    log_action(
        user=created_by,
        company=company,
        action="create",
        resource_type="bank_reconciliation",
        object_id=recon.pk,
        label=f"{treasury_account.name} {year}/{month:02d}",
        details={"statement_balance": str(recon.statement_balance)},
    )
    return recon


def statement_line_window(recon):
    """مدى تواريخ بنود الكشف المسموح لهذه المطابقة (ب-٦).

    مطابقة مدى متعدد الشهور: بنود شهور الفجوة (بعد آخر مطابقة مكتملة
    وقبل شهر هذه المطابقة، بلا مطابقة لها) تُدخل هنا فتُطابَق السنة
    دفعة واحدة بدل حبسها بترتيب الشهور. شهر له مطابقة أخرى (مسودة أو
    مكتملة) بنوده تخصها وحدها. بلا مطابقة سابقة مكتملة: لا حد أدنى
    (أول مطابقة قد تغطي السنة كلها)، والحد الأعلى نهاية الشهر دائمًا.
    يعيد (أول تاريخ مسموح أو None، آخر تاريخ مسموح).
    """
    previous = None
    for cand in (
        BankReconciliation.objects.filter(
            company=recon.company,
            treasury_account=recon.treasury_account,
            status=BankReconciliation.Status.COMPLETED,
        )
        .exclude(pk=recon.pk)
        .order_by("-year", "-month")
    ):
        if cand.period_end < recon.period_start:
            previous = cand
            break
    earliest = previous.period_end + datetime.timedelta(days=1) if previous else None
    return earliest, recon.period_end


def _assert_statement_line_date(recon, line_date):
    earliest, latest = statement_line_window(recon)
    if line_date > latest or (earliest is not None and line_date < earliest):
        raise ValueError(
            f"تاريخ بند الكشف {fmt_date_ar(line_date)} خارج مدى المطابقة "
            f"({earliest or 'منذ بداية الحساب'} — {latest}). "
            "بنود شهور بلا مطابقة بعد آخر مطابقة مكتملة تُدخل هنا، "
            "وما قبل آخر مطابقة مكتملة أو بعد نهاية الشهر لا يدخل."
        )
    if (line_date.year, line_date.month) != (recon.year, recon.month) and BankReconciliation.objects.filter(
        company=recon.company,
        treasury_account=recon.treasury_account,
        year=line_date.year,
        month=line_date.month,
    ).exclude(pk=recon.pk).exists():
        raise ValueError(
            f"شهر {line_date.year}-{line_date.month:02d} له مطابقة خاصة به — "
            "أدخل البند فيها لا في مطابقة شهر لاحق، وإلا حُسبت حركته مرتين."
        )


@transaction.atomic
def add_statement_line(*, recon, line_date, description, amount, user=None, reference=""):
    """إضافة بند كشف بنك يدويًا (مطابقة مسودة فقط)."""
    recon = _lock_recon(recon)
    amount = Decimal(str(amount))
    if amount == 0:
        raise ValueError("مبلغ بند الكشف لا يمكن أن يكون صفرًا.")
    # تاريخ الواجهة يصل نصًا — نحوّله إلى date قبل الحفظ.
    from django.utils.dateparse import parse_date

    if isinstance(line_date, str):
        line_date = parse_date(line_date)
    if line_date is None:
        raise ValueError("تاريخ بند الكشف مطلوب بصيغة صحيحة.")
    # ب-٦: المدى يشمل شهور الفجوة بلا مطابقة (مطابقة سنوية دفعة
    # واحدة)، وما خارج المدى أو في شهر له مطابقته مرفوض.
    _assert_statement_line_date(recon, line_date)
    line = StatementLine.objects.create(
        reconciliation=recon,
        line_date=line_date,
        description=description or "",
        amount=amount,
        reference=(reference or "").strip(),
    )
    # بند كشف يدوي: من أضافه وبأي مبلغ وتاريخ.
    log_action(
        user=user,
        company=recon.company,
        action="update",
        resource_type="bank_reconciliation",
        object_id=recon.pk,
        label=f"مطابقة {recon.treasury_account.name} — {recon.year}-{recon.month:02d}",
        details={
            "event": "statement_line_added",
            "line": line.pk,
            "line_date": str(line.line_date),
            "amount": str(line.amount),
            "reference": line.reference,
        },
    )
    return line


@transaction.atomic
def delete_statement_line(*, recon, line, user=None):
    """حذف بند كشف (مطابقة مسودة فقط)."""
    _recon, line = _lock_recon_and_line(recon, line)
    snapshot = {"line": line.pk, "line_date": str(line.line_date), "amount": str(line.amount)}
    line.delete()
    # حذف بند كشف يغيّر ما يُطابَق: يُسجَّل بالمبلغ والتاريخ قبل الحذف.
    log_action(
        user=user,
        company=_recon.company,
        action="update",
        resource_type="bank_reconciliation",
        object_id=_recon.pk,
        label=f"مطابقة {_recon.treasury_account.name} — {_recon.year}-{_recon.month:02d}",
        details={"event": "statement_line_deleted", **snapshot},
    )


@transaction.atomic
def match_statement_line(*, recon, line, journal_entry, user=None, amount=None):
    """مطابقة بند كشف بقيد دفتري من بنود هذه المطابقة
    (قيود الفترة أو المعلّق الافتتاحي)."""
    recon, line = _lock_recon_and_line(recon, line)
    try:
        journal_entry = JournalEntry.objects.select_for_update().get(pk=journal_entry.pk)
    except JournalEntry.DoesNotExist as exc:
        raise ValueError("القيد الدفتري غير موجود.") from exc
    if journal_entry.company_id != recon.company_id:
        raise ValueError("القيد الدفتري لا ينتمي إلى هذه الشركة.")
    summary = compute_summary(recon)
    book = {i["entry_id"]: i for i in summary["book_items"]}
    if journal_entry.pk not in book:
        raise ValueError("القيد الدفتري ليس من بنود هذه المطابقة.")
    item = book[journal_entry.pk]
    line_row = next((row for row in summary["statement_lines"] if row["id"] == line.pk), None)
    line_remaining = line_row["unmatched_amount"] if line_row else line.amount
    # مطابقة جزئية: يُقبل أي مبلغ لا يتجاوز المتبقي من البند ومن القيد،
    # وتجاوز المتبقي يُرفض صراحةً. المبلغ الافتراضي هو كامل المتبقي من
    # القيد، فيبقى السلوك القديم كما هو حين يتساوى القيد والبند.
    if line_remaining == 0:
        raise ValueError("بند الكشف مطابَق بالكامل بالفعل.")
    requested = (
        item["unmatched_amount"]
        if amount in (None, "")
        else Decimal(str(amount)).quantize(CENT, rounding=ROUND_HALF_UP)
    )
    if requested == 0:
        raise ValueError("مبلغ المطابقة يجب أن يكون غير صفر.")
    if (requested > 0) != (Decimal(line.amount) > 0):
        raise ValueError("مبلغ المطابقة يجب أن يكون بنفس إشارة بند الكشف.")
    if (requested > 0) != (item["unmatched_amount"] > 0):
        raise ValueError(f"القيد {journal_entry.number} بإشارة مخالفة لبند الكشف.")
    if abs(requested) > abs(item["unmatched_amount"]):
        raise ValueError(
            f"مبلغ المطابقة ({requested}) يتجاوز المتبقي غير المطابَق من القيد "
            f"{journal_entry.number} ({item['unmatched_amount']})."
        )
    if abs(requested) > abs(line_remaining):
        raise ValueError(f"مبلغ المطابقة ({requested}) يتجاوز المتبقي من بند الكشف ({line_remaining}).")
    if abs(requested) == abs(line_remaining) == abs(item["unmatched_amount"]) and not line.match_allocations.exists():
        # مطابقة كاملة للبند والقيد معًا: نفس الشكل القديم (matched_entry)،
        # فلا تتغيّر قراءة البنود القديمة ولا تحتاج البيانات هجرة. أما تغطية
        # البند كاملًا بجزء من القيد فتُسجَّل توزيعًا كي يظهر متبقي القيد.
        line.matched_entry = journal_entry
        line.save(update_fields=["matched_entry"])
    else:
        existing = (
            StatementMatchAllocation.objects.select_for_update()
            .filter(statement_line=line, journal_entry=journal_entry)
            .first()
        )
        if existing is None:
            StatementMatchAllocation.objects.create(
                statement_line=line,
                journal_entry=journal_entry,
                amount=requested,
                created_by=user,
            )
        else:
            existing.amount = (existing.amount + requested).quantize(CENT, rounding=ROUND_HALF_UP)
            existing.save(update_fields=["amount"])
    # قرار المطابقة: أي بند كشف قُوبل بأي قيد دفتري.
    log_action(
        user=user,
        company=recon.company,
        action="update",
        resource_type="bank_reconciliation",
        object_id=recon.pk,
        label=f"مطابقة {recon.treasury_account.name} — {recon.year}-{recon.month:02d}",
        details={
            "event": "statement_line_matched",
            "line": line.pk,
            "amount": str(requested),
            "journal_entry": journal_entry.pk,
            "entry_number": journal_entry.number,
        },
    )
    return line


@transaction.atomic
def unmatch_statement_line(*, recon, line, user=None):
    """فك مطابقة بند كشف (مطابقة مسودة فقط)."""
    _recon, line = _lock_recon_and_line(recon, line)
    list(line.match_allocations.select_for_update().order_by("pk"))
    previous_entry = line.matched_entry_id
    line.match_allocations.all().delete()
    line.matched_entry = None
    line.save(update_fields=["matched_entry"])
    log_action(
        user=user,
        company=_recon.company,
        action="update",
        resource_type="bank_reconciliation",
        object_id=_recon.pk,
        label=f"مطابقة {_recon.treasury_account.name} — {_recon.year}-{_recon.month:02d}",
        details={
            "event": "statement_line_unmatched",
            "line": line.pk,
            "amount": str(line.amount),
            "journal_entry": previous_entry,
        },
    )
    return line


@transaction.atomic
def complete_reconciliation(recon, *, user=None):
    """إكمال المطابقة وقفلها.

    الشروط: مسودة + بلا قيود مسودة معلّقة على الحساب داخل الفترة
    + بلا أي بند كشف غير مطابَق (حتى لو صافي الفرق صفر)
    + الفرق صفر تمامًا. عند الإكمال تُحفظ لقطة الأرصدة، وتُرحَّل
    البنود الدفترية غير المطابَقة كمعلّقة إلى المطابقة التالية.
    لا يُرحَّل أي قيد محاسبي.
    """
    # قفل الصف وإعادة القراءة: طلبا إكمال متزامنان لا يرحّلان
    # المعلّقة مرتين — الثاني يرى الحالة مكتملة فيُرفض.
    recon = BankReconciliation.objects.select_for_update().get(pk=recon.pk)
    _require_draft(recon)
    summary = compute_summary(recon)
    if summary["blockers"]:
        titles = "؛ ".join(f"{b['title']}: {b['count']}" for b in summary["blockers"])
        raise ValueError(f"لا يمكن الإكمال — توجد موانع يجب معالجتها أولًا: {titles}.")
    if summary["difference"] != 0:
        raise ValueError(
            f"لا يمكن الإكمال — الفرق ليس صفرًا ({summary['difference']})؛ سجّل البنود الناقصة في الدفاتر أولًا."
        )
    recon.book_balance = summary["book_balance"]
    recon.adjusted_balance = summary["adjusted_balance"]
    recon.difference = summary["difference"]
    recon.status = BankReconciliation.Status.COMPLETED
    recon.completed_at = timezone.now()
    recon.completed_by = user
    recon.save(
        update_fields=[
            "book_balance",
            "adjusted_balance",
            "difference",
            "status",
            "completed_at",
            "completed_by",
        ]
    )
    carried = []
    for item in summary["book_items"]:
        if item["matched"]:
            continue
        # المطابَق جزئيًا يُرحَّل بجزئه غير المطابَق فقط — لا يُسقَط
        # ولا يُرحَّل بكامله فيُحسب مرتين في الفترة التالية.
        outstanding = item.get("unmatched_amount", item["amount"])
        kind = (
            CarriedOutstanding.Kind.DEPOSIT_IN_TRANSIT
            if outstanding > 0
            else CarriedOutstanding.Kind.OUTSTANDING_CHEQUE
        )
        carried.append(
            CarriedOutstanding(
                reconciliation=recon,
                journal_entry_id=item["entry_id"],
                amount=outstanding,
                kind=kind,
            )
        )
    CarriedOutstanding.objects.bulk_create(carried)
    log_action(
        user=user,
        company=recon.company,
        action="match",
        resource_type="bank_reconciliation",
        object_id=recon.pk,
        label=f"{recon.treasury_account.name} {recon.year}/{recon.month:02d}",
        details={
            "statement_balance": str(summary["statement_balance"]),
            "book_balance": str(summary["book_balance"]),
            "adjusted_balance": str(summary["adjusted_balance"]),
            "carried_items": len(carried),
        },
    )
    return recon


@transaction.atomic
def reopen_reconciliation(recon, *, user=None):
    """إعادة فتح مطابقة مكتملة.

    تُحذف البنود المعلّقة التي رحّلتها هذه المطابقة (لأنها لم تعد
    مكتملة)، ويُرفض إعادة الفتح إن وُجدت مطابقة أحدث للحساب نفسه —
    حتى لا تتضارب بنود معلّقة مرحّلة مرتين.
    """
    recon = BankReconciliation.objects.select_for_update().get(pk=recon.pk)
    if recon.status != BankReconciliation.Status.COMPLETED:
        raise ValueError("المطابقة ليست مكتملة.")
    # بند ٥٧: الرفض يسمّي المطابقات الأحدث بالترتيب الذي تُفتح به (الأحدث
    # أولًا). رسالة «توجد مطابقة أحدث» وحدها كانت تسيب المستخدم يدوّر على
    # الشهور بنفسه، وفتح القديمة تلقائيًا مع الأحدث كان يسيب فترتين مفتوحتين
    # على نفس الحساب بلا رصيد واحد يُعتمد عليه.
    newer = list(
        BankReconciliation.objects.filter(
            company=recon.company,
            treasury_account=recon.treasury_account,
        )
        .exclude(pk=recon.pk)
        .filter(
            models_Q_year_month_after(recon.year, recon.month),
        )
        .order_by("-year", "-month")
        .values_list("year", "month")
    )
    if newer:
        labels = "، ".join(f"{year}/{month:02d}" for year, month in newer)
        raise ValueError(
            f"لا يمكن إعادة فتح مطابقة {recon.year}/{recon.month:02d} — فيه مطابقات أحدث لنفس الحساب لازم تتفتح الأول، "
            f"من الأحدث للأقدم: {labels}."
        )
    recon.carried_items.all().delete()
    recon.status = BankReconciliation.Status.DRAFT
    recon.book_balance = None
    recon.adjusted_balance = None
    recon.difference = None
    recon.completed_at = None
    recon.completed_by = None
    recon.save(
        update_fields=[
            "status",
            "book_balance",
            "adjusted_balance",
            "difference",
            "completed_at",
            "completed_by",
        ]
    )
    log_action(
        user=user,
        company=recon.company,
        action="reopen",
        resource_type="bank_reconciliation",
        object_id=recon.pk,
        label=f"{recon.treasury_account.name} {recon.year}/{recon.month:02d}",
        details={},
    )
    return recon


def models_Q_year_month_after(year, month):
    """مطابقات أحدث من (سنة، شهر) — مقارنة سنة ثم شهر."""
    from django.db.models import Q

    return Q(year__gt=year) | Q(year=year, month__gt=month)


def summary_for_api(summary):
    """تحويل Decimal في الملخص إلى نصوص قابلة لـ JSON."""
    out = dict(summary)
    for key in (
        "book_balance",
        "statement_balance",
        "statement_lines_total",
        "deposits_in_transit",
        "outstanding_cheques",
        "adjusted_balance",
        "difference",
    ):
        out[key] = str(summary[key])
    out["book_items"] = [
        {
            **i,
            "amount": str(i["amount"]),
            "debit": str(i["debit"]),
            "credit": str(i["credit"]),
            "allocated_amount": str(i.get("allocated_amount", ZERO)),
            "unmatched_amount": str(i.get("unmatched_amount", i["amount"])),
        }
        for i in summary["book_items"]
    ]
    out["statement_lines"] = [
        {
            **l,
            "amount": str(l["amount"]),
            "allocated_amount": str(l.get("allocated_amount", ZERO)),
            "unmatched_amount": str(l.get("unmatched_amount", l["amount"])),
            "allocations": [{**a, "amount": str(a["amount"])} for a in l.get("allocations", [])],
        }
        for l in summary["statement_lines"]
    ]
    out["unmatched_statement_lines"] = [
        {**l, "amount": str(l["amount"]), "unmatched_amount": str(l.get("unmatched_amount", l["amount"]))}
        for l in summary["unmatched_statement_lines"]
    ]
    return out


# اسم قديم مختصر يُستخدم في الواجهات.
_summary_for_api = summary_for_api


# ------------------------------------------------- استيراد كشف CSV ومطابقة تلقائية
# المعاينة لا تحفظ شيئًا. الاستيراد يحفظ بنود كشف فقط (لا قيود).
# التكرار = نفس (التاريخ + المبلغ + المرجع) داخل المطابقة أو داخل
# الملف نفسه؛ يُعلَّم في المعاينة ويُتخطّى عند الاستيراد افتراضيًا.


def _parse_csv_amount(raw):
    """مبلغ من CSV: يزيل فواصل الآلاف والعملة والأقواس السالبة."""
    if raw is None:
        return None
    text = str(raw).strip().replace("\u00a0", " ")
    if not text or text in ("-", "--"):
        return None
    negative = False
    if text.startswith("(") and text.endswith(")"):
        negative, text = True, text[1:-1]
    text = text.replace(",", "").replace(" ", "")
    # إزالة أي رمز عملة/حروف متبقية مع إبقاء الأرقام والإشارة والنقطة.
    cleaned = "".join(ch for ch in text if ch.isdigit() or ch in "+-.")
    if cleaned in ("", "+", "-", "."):
        raise ValueError(f"مبلغ غير صحيح: {raw!r}")
    value = Decimal(cleaned).quantize(CENT, rounding=ROUND_HALF_UP)
    return -abs(value) if negative else value


def _parse_csv_date(raw, date_format=""):
    text = str(raw or "").strip()
    if not text:
        raise ValueError("التاريخ فارغ.")
    if date_format:
        return datetime.datetime.strptime(text, date_format).date()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%m/%d/%Y", "%Y/%m/%d", "%d.%m.%Y"):
        try:
            return datetime.datetime.strptime(text[:10], fmt).date()
        except ValueError:
            continue
    raise ValueError(f"تاريخ غير مفهوم: {raw!r} — حدّد صيغة التاريخ في التعيين.")


def parse_statement_csv(
    csv_text,
    *,
    mapping,
    delimiter=",",
    date_format="",
    has_header=True,
    debit_is_negative=True,
    period_start=None,
    period_end=None,
):
    """تحليل CSV كشف بنكي حسب تعيين أعمدة قابل للضبط. بلا حفظ.

    mapping: {date, description, amount|debit+credit, reference} وكل
    قيمة اسم عمود (مع ترويسة) أو رقم عمود 0-based. يعيد
    {headers, rows:[{row_number,line_date,description,amount,reference}],
     errors:[{row_number,error}]} — الصف الخاطئ لا يوقف الباقي.
    """
    import csv
    import io

    if csv_text is None:
        raise ValueError("ملف CSV فارغ.")
    if isinstance(csv_text, bytes):
        csv_text = csv_text.decode("utf-8-sig", errors="strict")
    text = str(csv_text).lstrip("\ufeff")
    if not text.strip():
        raise ValueError("ملف CSV فارغ.")
    mapping = dict(mapping or {})
    if "date" not in mapping:
        raise ValueError("تعيين الأعمدة يحتاج عمود التاريخ (date).")
    if "amount" not in mapping and not ("debit" in mapping or "credit" in mapping):
        raise ValueError("تعيين الأعمدة يحتاج عمود مبلغ (amount) أو مدين/دائن (debit/credit).")
    delim = delimiter or ","
    if delim == r"\t":
        delim = "\t"
    reader = list(csv.reader(io.StringIO(text), delimiter=delim))
    headers = []
    start = 0
    if has_header:
        if not reader:
            raise ValueError("ملف CSV فارغ.")
        headers = [h.strip() for h in reader[0]]
        start = 1

    def col_index(key):
        if key not in mapping or mapping[key] in (None, ""):
            return None
        spec = mapping[key]
        if isinstance(spec, int) or (isinstance(spec, str) and spec.strip().isdigit() and not has_header):
            return int(spec)
        if isinstance(spec, str) and spec.strip().isdigit() and spec.strip() not in headers:
            return int(spec)
        if spec not in headers:
            raise ValueError(f"العمود «{spec}» غير موجود في ترويسة الملف: {headers}")
        return headers.index(spec)

    idx = {k: col_index(k) for k in ("date", "description", "amount", "debit", "credit", "reference")}
    rows, errors = [], []
    for pos in range(start, len(reader)):
        cells = reader[pos]
        row_number = pos + 1
        if not any(str(c).strip() for c in cells):
            continue

        def cell(key):
            i = idx.get(key)
            return cells[i].strip() if i is not None and i < len(cells) else ""

        try:
            line_date = _parse_csv_date(cell("date"), date_format)
            # كشف الشهر يُستورد في مطابقة الشهر نفسه: بند يناير أو أبريل في
            # مطابقة مارس يشوّه الأرصدة والمطابقة معًا.
            if period_start is not None and period_end is not None:
                if not (period_start <= line_date <= period_end):
                    raise ValueError(f"التاريخ {line_date} خارج فترة المطابقة ({period_start} — {period_end}).")
            if idx.get("amount") is not None:
                amount = _parse_csv_amount(cell("amount"))
            else:
                debit = _parse_csv_amount(cell("debit")) if idx.get("debit") is not None else None
                credit = _parse_csv_amount(cell("credit")) if idx.get("credit") is not None else None
                debit = abs(debit) if debit is not None else ZERO
                credit = abs(credit) if credit is not None else ZERO
                # في كشف البنك: الدائن إيداع (+) والمدين سحب (−) افتراضيًا.
                amount = (credit - debit) if debit_is_negative else (debit - credit)
                amount = amount.quantize(CENT, rounding=ROUND_HALF_UP)
            if amount is None or amount == 0:
                raise ValueError("المبلغ صفر أو فارغ.")
            rows.append(
                {
                    "row_number": row_number,
                    "line_date": line_date,
                    "description": cell("description")[:500],
                    "amount": amount,
                    "reference": cell("reference")[:128],
                }
            )
        except (ValueError, ArithmeticError) as exc:
            errors.append({"row_number": row_number, "error": str(exc)})
    return {"headers": headers, "rows": rows, "errors": errors}


def _duplicate_keys(recon):
    return {
        (line.line_date, line.amount.quantize(CENT, rounding=ROUND_HALF_UP), (line.reference or "").strip())
        for line in recon.statement_lines.all()
    }


def preview_statement_import(recon, csv_text, **parse_kwargs):
    """معاينة استيراد بلا أي حفظ: صفوف + أخطاء + علامات تكرار."""
    _require_draft(recon)
    earliest, latest = statement_line_window(recon)
    parsed = parse_statement_csv(
        csv_text,
        period_start=earliest or datetime.date.min,
        period_end=latest,
        **parse_kwargs,
    )
    existing = _duplicate_keys(recon)
    seen = set()
    out_rows = []
    for row in parsed["rows"]:
        try:
            _assert_statement_line_date(recon, row["line_date"])
        except ValueError as exc:
            parsed["errors"].append({"row_number": row["row_number"], "error": str(exc)})
            continue
        key = (row["line_date"], row["amount"], row["reference"].strip())
        # بلا مرجع بنكي: صفّان متطابقان داخل الملف (رسوم متكررة في
        # اليوم نفسه) حركتان حقيقيتان لا تكرار — التكرار داخل الملف
        # يُحسب بالمرجع فقط. مقابل المحفوظ يبقى الكشف كما هو.
        duplicate = key in existing or (bool(key[2]) and key in seen)
        seen.add(key)
        out_rows.append(
            {
                "row_number": row["row_number"],
                "line_date": str(row["line_date"]),
                "description": row["description"],
                "amount": str(row["amount"]),
                "reference": row["reference"],
                "duplicate": duplicate,
            }
        )
    return {
        "headers": parsed["headers"],
        "rows": out_rows,
        "errors": parsed["errors"],
        "total_rows": len(out_rows),
        "duplicate_rows": sum(1 for r in out_rows if r["duplicate"]),
        "error_rows": len(parsed["errors"]),
        "persisted": False,
    }


@transaction.atomic
def import_statement_csv(recon, csv_text, *, skip_duplicates=True, user=None, **parse_kwargs):
    """استيراد فعلي: حفظ بنود كشف (source=CSV) — لا قيود أبدًا."""
    recon = _lock_recon(recon)
    import uuid

    earliest, latest = statement_line_window(recon)
    parsed = parse_statement_csv(
        csv_text,
        period_start=earliest or datetime.date.min,
        period_end=latest,
        **parse_kwargs,
    )
    for row in parsed["rows"]:
        _assert_statement_line_date(recon, row["line_date"])
    if parsed["errors"]:
        first = parsed["errors"][0]
        raise ValueError(
            f"الملف فيه {len(parsed['errors'])} صف خاطئ (أولها صف {first['row_number']}: "
            f"{first['error']}) — صحّح الملف أو التعيين ثم أعد الاستيراد؛ لم يُحفظ شيء."
        )
    existing = _duplicate_keys(recon)
    seen = set()
    batch = uuid.uuid4().hex[:16]
    created, skipped = [], 0
    for row in parsed["rows"]:
        key = (row["line_date"], row["amount"], row["reference"].strip())
        if skip_duplicates and (key in existing or (bool(key[2]) and key in seen)):
            skipped += 1
            continue
        seen.add(key)
        created.append(
            StatementLine(
                reconciliation=recon,
                line_date=row["line_date"],
                description=row["description"],
                amount=row["amount"],
                reference=row["reference"].strip(),
                source="CSV",
                import_batch=batch,
            )
        )
    StatementLine.objects.bulk_create(created)
    log_action(
        user=user,
        company=recon.company,
        action="create",
        resource_type="bank_statement_import",
        object_id=recon.pk,
        label=f"{recon.treasury_account.name} {recon.year}/{recon.month:02d}",
        details={"imported": len(created), "skipped_duplicates": skipped, "batch": batch},
    )
    return {
        "imported": len(created),
        "skipped_duplicates": skipped,
        "import_batch": batch,
        "statement_line_ids": [line.pk for line in created],
    }


def match_proposals(recon, *, window_days=10, limit_per_line=5):
    """اقتراحات مطابقة تلقائية (بلا حفظ): لكل بند كشف غير مكتمل
    المطابقة، بنود دفترية غير مطابَقة بنفس الإشارة مرتّبة بالمبلغ
    ثم قرب التاريخ، واقتراح مجمّع إن وُجدت مجموعة (2–4 بنود) مجموع
    متبقيها يساوي متبقي بند الكشف تمامًا داخل النافذة الزمنية.
    التأكيد دائمًا بيد المستخدم (confirm_match_allocations)."""
    from itertools import combinations

    window_days = max(0, min(int(window_days or 10), 92))
    summary = compute_summary(recon)
    book = [i for i in summary["book_items"] if i["unmatched_amount"] != 0]
    proposals = []
    for line in summary["statement_lines"]:
        remaining = line["unmatched_amount"]
        if remaining == 0:
            continue
        line_date = datetime.date.fromisoformat(line["line_date"])
        candidates = []
        for item in book:
            unmatched = item["unmatched_amount"]
            if (unmatched > 0) != (remaining > 0):
                continue
            item_date = datetime.date.fromisoformat(item["entry_date"])
            days = abs((item_date - line_date).days)
            if days > window_days:
                continue
            exact = abs(unmatched) == abs(remaining)
            ref_hit = bool(
                line.get("reference")
                and line["reference"].strip()
                and line["reference"].strip() in f"{item['number']} {item['description']}"
            )
            score = (0 if exact else 1, 0 if ref_hit else 1, days, abs(abs(unmatched) - abs(remaining)))
            candidates.append((score, item, days, exact, ref_hit))
        candidates.sort(key=lambda c: c[0])
        singles = [
            {
                "journal_entry": item["entry_id"],
                "entry_number": item["number"],
                "entry_date": item["entry_date"],
                "description": item["description"],
                "book_amount": str(item["amount"]),
                "unmatched_amount": str(item["unmatched_amount"]),
                # المخصَّص المقترح: الأصغر قدرًا من متبقي الطرفين.
                "proposed_amount": str(
                    remaining if abs(remaining) <= abs(item["unmatched_amount"]) else item["unmatched_amount"]
                ),
                "date_distance_days": days,
                "exact_amount": exact,
                "reference_match": ref_hit,
            }
            for _score, item, days, exact, ref_hit in candidates[:limit_per_line]
        ]
        group = None
        pool = [c[1] for c in candidates[:12]]
        for size in (2, 3, 4):
            for combo in combinations(pool, size):
                if (
                    sum((i["unmatched_amount"] for i in combo), ZERO).quantize(CENT, rounding=ROUND_HALF_UP)
                    == remaining
                ):
                    group = [
                        {
                            "journal_entry": i["entry_id"],
                            "entry_number": i["number"],
                            "entry_date": i["entry_date"],
                            "amount": str(i["unmatched_amount"]),
                        }
                        for i in combo
                    ]
                    break
            if group:
                break
        proposals.append(
            {
                "statement_line": line["id"],
                "line_date": line["line_date"],
                "description": line["description"],
                "reference": line.get("reference", ""),
                "amount": str(line["amount"]),
                "unmatched_amount": str(remaining),
                "candidates": singles,
                "group_proposal": group,
            }
        )
    return {"window_days": window_days, "proposals": proposals, "persisted": False}


@transaction.atomic
def confirm_match_allocations(*, recon, line, allocations, user=None):
    """تأكيد المستخدم لتوزيعات مطابقة بند كشف على قيد/عدة قيود دفترية.

    allocations: [{journal_entry, amount}] بمبالغ موقَّعة بنفس إشارة
    البند. يُرفض تجاوز متبقي بند الكشف أو متبقي أي قيد دفتري،
    ويُرفض خلطها بالمطابقة المفردة القديمة على نفس البند/القيد.
    لا يُرحَّل أي قيد.
    """
    allocations = list(allocations or [])
    if not allocations:
        raise ValueError("أدخل توزيعًا واحدًا على الأقل.")
    # نفكّ التوزيعات أولًا لمعرفة القيود المطلوب قفلها، لكن لا نقرأ
    # أي متبقٍّ قبل القفل: طلبان متزامنان على البند نفسه (متبقٍّ
    # 1,000 وتخصيصان 700 + 700) يجب أن يتسلسلا، فيرى الثاني
    # تخصيص الأول ويُرفض بدل تجاوز المتبقي.
    parsed = []
    seen = set()
    for alloc in allocations:
        if not isinstance(alloc, dict):
            raise ValueError("توزيع غير صحيح (قيد/مبلغ).")
        entry_id = alloc.get("journal_entry") or alloc.get("entry_id")
        try:
            entry_id = int(entry_id)
            amount = Decimal(str(alloc.get("amount"))).quantize(CENT, rounding=ROUND_HALF_UP)
        except (TypeError, ValueError, ArithmeticError) as exc:
            raise ValueError("توزيع غير صحيح (قيد/مبلغ).") from exc
        if entry_id in seen:
            raise ValueError("قيد دفتري مكرر في التوزيعات.")
        seen.add(entry_id)
        parsed.append((entry_id, amount))

    # ترتيب قفل ثابت: المطابقة ← بند الكشف ← القيود الدفترية
    # (مرتّبة) ← التوزيعات القائمة على البند. بعدها فقط يُحسب
    # المتبقي ويُتحقق منه ويُحفظ التخصيص داخل المعاملة نفسها.
    recon, line = _lock_recon_and_line(recon, line)
    if line.matched_entry_id:
        raise ValueError("هذا البند مطابَق مفردًا بالفعل — فكّ المطابقة أولًا.")
    list(JournalEntry.objects.select_for_update().filter(pk__in=seen).order_by("pk"))
    existing_by_entry = {
        alloc.journal_entry_id: alloc
        for alloc in StatementMatchAllocation.objects.select_for_update().filter(statement_line=line).order_by("pk")
    }
    summary = compute_summary(recon)
    book = {i["entry_id"]: i for i in summary["book_items"]}
    line_row = next((l for l in summary["statement_lines"] if l["id"] == line.pk), None)
    line_remaining = line_row["unmatched_amount"] if line_row else line.amount
    checked = []
    total = ZERO
    for entry_id, amount in parsed:
        if amount == 0 or (amount > 0) != (line.amount > 0):
            raise ValueError("مبلغ التوزيع يجب أن يكون بنفس إشارة بند الكشف وغير صفر.")
        item = book.get(entry_id)
        if item is None:
            raise ValueError("القيد الدفتري ليس من بنود هذه المطابقة.")
        if (item["amount"] > 0) != (line.amount > 0):
            raise ValueError(f"القيد {item['number']} بإشارة مخالفة لبند الكشف.")
        if abs(amount) > abs(item["unmatched_amount"]):
            raise ValueError(
                f"التوزيع {amount} يتجاوز المتبقي غير المطابَق من القيد {item['number']} ({item['unmatched_amount']})."
            )
        if StatementLine.objects.filter(reconciliation=recon, matched_entry_id=entry_id).exists():
            raise ValueError(f"القيد {item['number']} مطابَق مفردًا ببند آخر بالفعل.")
        total += amount
        checked.append((entry_id, amount))
    if abs(total) > abs(line_remaining):
        raise ValueError(f"مجموع التوزيعات ({total}) يتجاوز المتبقي من بند الكشف ({line_remaining}).")
    created = []
    for entry_id, amount in checked:
        existing = existing_by_entry.get(entry_id)
        if existing is not None:
            existing.amount = (existing.amount + amount).quantize(CENT, rounding=ROUND_HALF_UP)
            existing.save(update_fields=["amount"])
            created.append(existing)
        else:
            created.append(
                StatementMatchAllocation.objects.create(
                    statement_line=line,
                    journal_entry_id=entry_id,
                    amount=amount,
                    created_by=user,
                )
            )
    log_action(
        user=user,
        company=recon.company,
        action="match",
        resource_type="bank_statement_match",
        object_id=line.pk,
        label=f"{line.line_date} {line.amount}",
        details={"allocations": len(created), "total": str(total)},
    )
    return created
