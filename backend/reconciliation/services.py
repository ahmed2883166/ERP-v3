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

from django.db import models, transaction
from django.db.models import Sum
from django.utils import timezone

from accounting.models import JournalEntry
from accounting.services import effective_journal_lines, post_journal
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


def _fx_docs(treasury_account, date_from=None, date_to=None):
    """مستندات حركة العملة الأجنبية المرحّلة على الحساب (غير المعكوسة)."""
    from treasury.models import TreasuryFxTransaction

    qs = TreasuryFxTransaction.objects.filter(
        treasury_account=treasury_account,
        status=TreasuryFxTransaction.Status.POSTED,
    ).select_related("treasury_transaction")
    if date_from is not None:
        qs = qs.filter(transaction_date__gte=date_from)
    if date_to is not None:
        qs = qs.filter(transaction_date__lte=date_to)
    return qs.order_by("transaction_date", "pk")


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
    for doc in _fx_docs(treasury_account, date_to=date_to):
        total += _fx_signed(doc)
    return total.quantize(CENT, rounding=ROUND_HALF_UP)


def fx_book_items(treasury_account, start, end):
    """بنود دفترية بعملة الحساب الأجنبية: مستند حركة لكل قيدها."""
    items = []
    for doc in _fx_docs(treasury_account, date_from=start, date_to=end):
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
    lines = (
        effective_journal_lines(treasury_account.company)
        .filter(
            account=treasury_account.account,
            entry__entry_date__gte=start,
            entry__entry_date__lte=end,
        )
        .exclude(entry_id__in=entry_ids)
        .values("entry__id", "entry__number", "entry__entry_date", "entry__description")
        .annotate(debit=Sum("debit"), credit=Sum("credit"))
        .order_by("entry__entry_date")
    )
    return [
        {
            "entry_id": row["entry__id"],
            "number": row["entry__number"],
            "entry_date": str(row["entry__entry_date"]),
            "amount": _signed_amount(row).quantize(CENT, rounding=ROUND_HALF_UP),
        }
        for row in lines
    ]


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


def _pre_period_outstanding(company, treasury_account, period_start):
    """بنود ما قبل الفترة لمطابقة أولى: كل قيد على الحساب قبل بدايتها.

    قيد الافتتاحي مستثنى — هو نقطة البداية لا بندًا معلّقًا.
    """
    before = period_start - datetime.timedelta(days=1)
    if is_foreign_account(treasury_account):
        rows = []
        for doc in _fx_docs(treasury_account, date_to=before):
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
    return [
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
    sibling_ids = _sibling_entry_ids(company, treasury_account)
    if sibling_ids:
        lines = lines.exclude(entry_id__in=sibling_ids)
    grouped = (
        lines.values("entry__id", "entry__number", "entry__entry_date", "entry__description")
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

    unmatched_lines = [l for l in lines if _line_unmatched(l) != 0]
    statement_lines_total = sum(
        (l.amount for l in lines),
        ZERO,
    ).quantize(CENT, rounding=ROUND_HALF_UP)
    blockers = draft_blockers(recon.company, account, start, end)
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
        "blockers": blockers,
        "can_complete": (not blockers) and difference == 0,
    }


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
def create_reconciliation(
    *, company, treasury_account, year, month, statement_balance, opening_statement_balance=None, created_by=None
):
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
    opening = None
    if opening_statement_balance not in (None, ""):
        try:
            opening = Decimal(str(opening_statement_balance))
        except (InvalidOperation, TypeError, ValueError):
            raise ValueError("رصيد بداية الفترة غير صحيح — أدخل رقمًا.") from None
    # شهر سابق ناقص: لا تُفتح مطابقة بلا مرجع ولا بلا اعتماد صريح لرصيد
    # بداية الفترة — وإلا صار الفرق صفرًا على رقم بنك غير موثّق.
    previous_month_end = datetime.date(year, month, 1) - datetime.timedelta(days=1)
    prior = (
        BankReconciliation.objects.filter(
            company=company,
            treasury_account=treasury_account,
            status=BankReconciliation.Status.COMPLETED,
        )
        .filter(
            models.Q(year__lt=previous_month_end.year)
            | models.Q(year=previous_month_end.year, month__lte=previous_month_end.month)
        )
        .order_by("-year", "-month")
        .first()
    )
    if (
        opening is None
        and prior is not None
        and (prior.year, prior.month)
        != (
            previous_month_end.year,
            previous_month_end.month,
        )
    ):
        raise ValueError(
            f"لا مطابقة مكتملة لشهر {previous_month_end.year}-{previous_month_end.month:02d} — "
            "أكمل الشهر الناقص أولًا، أو أدخل رصيد بداية الفترة المعتمد صراحةً (opening_statement_balance)."
        )
    recon = BankReconciliation.objects.create(
        company=company,
        treasury_account=treasury_account,
        year=year,
        month=month,
        statement_balance=statement_balance,
        opening_statement_balance=opening,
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
    # بند خارج شهر المطابقة كان يُقبل ويُحسب ضمن الشهر، فتصير نتيجة
    # المطابقة واعتمادها غير معبّرين عن الفترة. الحدود (أول يوم وآخر
    # يوم) مقبولة، وما قبلها أو بعدها مرفوض برسالة تذكر الفترة.
    if not (recon.period_start <= line_date <= recon.period_end):
        raise ValueError(
            f"تاريخ بند الكشف {fmt_date_ar(line_date)} خارج فترة المطابقة "
            f"({recon.period_start} — {recon.period_end}). "
            "أدخل البند بتاريخ داخل الشهر أو أنشئ مطابقة للشهر الذي يخصه."
        )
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
def match_statement_line(*, recon, line, journal_entry, user=None):
    """مطابقة بند كشف بقيد دفتري من بنود هذه المطابقة
    (قيود الفترة أو المعلّق الافتتاحي)."""
    recon, line = _lock_recon_and_line(recon, line)
    try:
        journal_entry = JournalEntry.objects.select_for_update().get(pk=journal_entry.pk)
    except JournalEntry.DoesNotExist as exc:
        raise ValueError("القيد الدفتري غير موجود.") from exc
    if journal_entry.company_id != recon.company_id:
        raise ValueError("القيد الدفتري لا ينتمي إلى هذه الشركة.")
    items = {
        i["entry_id"]: i
        for i in book_items(
            recon.company,
            recon.treasury_account,
            recon.period_start,
            recon.period_end,
        )
    }
    if journal_entry.pk not in items:
        raise ValueError("القيد الدفتري ليس من بنود هذه المطابقة.")
    # مطابقة مفردة: المبلغ يجب أن يطابق القيد تمامًا — الاختلاف
    # يُعالج بتوزيعات المطابقة الجزئية، لا بمطابقة صامتة خاطئة.
    book_amount = items[journal_entry.pk]["amount"]
    if Decimal(line.amount) != book_amount:
        raise ValueError(
            f"مبلغ بند الكشف ({line.amount}) لا يطابق مبلغ القيد الدفتري ({book_amount}) — "
            "استخدم توزيعات المطابقة للمطابقة الجزئية."
        )
    if line.match_allocations.exists():
        raise ValueError("لهذا البند توزيعات مطابقة — فكّها أولًا قبل المطابقة المفردة.")
    if StatementMatchAllocation.objects.filter(
        statement_line__reconciliation=recon, journal_entry=journal_entry
    ).exists():
        raise ValueError("هذا القيد له توزيع مطابقة بالفعل — استخدم تأكيد التوزيعات.")
    if (
        StatementLine.objects.filter(
            reconciliation=recon,
            matched_entry=journal_entry,
        )
        .exclude(pk=line.pk)
        .exists()
    ):
        raise ValueError("هذا القيد مطابَق ببند كشف آخر بالفعل.")
    line.matched_entry = journal_entry
    line.save(update_fields=["matched_entry"])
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
            "amount": str(line.amount),
            "journal_entry": journal_entry.pk,
            "entry_number": journal_entry.number,
        },
    )
    return line


@transaction.atomic
def create_entry_from_statement_line(
    *, recon, line, counterpart_account, user=None, description="", exchange_rate=None
):
    """إنشاء القيد الدفتري من بند الكشف نفسه (رسوم/فوائد بنكية) ومطابقته.

    بلا هذا المسار كان المستخدم مضطرًا لإنشاء القيد يدويًا من اليومية
    ثم الرجوع لمطابقته؛ والرسوم البنكية تُنسى فيبقى الفرق معلّقًا (L-033).
    القيد: بند سالب (رسوم) ⇒ مدين الحساب المقابل / دائن البنك، وبند موجب
    (فوائد) ⇒ مدين البنك / دائن الحساب المقابل. التاريخ تاريخ بند الكشف.
    """
    recon, line = _lock_recon_and_line(recon, line)
    if line.matched_entry_id:
        raise ValueError("هذا البند مطابَق بالفعل — فكّ المطابقة أولًا.")
    if counterpart_account.company_id != recon.company_id:
        raise ValueError("الحساب المقابل لا ينتمي إلى هذه الشركة.")
    bank_account = recon.treasury_account.account
    if counterpart_account.pk == bank_account.pk:
        raise ValueError("الحساب المقابل لا يكون حساب البنك نفسه.")
    # بند بتاريخ خارج الفترة كان يُنشئ قيدًا خارج بنود المطابقة فيظهر
    # «مطابَق» ورصيد المطابقة لا يشمله.
    if not (recon.period_start <= line.line_date <= recon.period_end):
        raise ValueError(
            f"تاريخ بند الكشف ({line.line_date}) خارج فترة المطابقة ({recon.period_start} — {recon.period_end})."
        )
    amount = abs(Decimal(line.amount))
    if amount <= 0:
        raise ValueError("بند الكشف بمبلغ صفر — لا قيد له.")
    # حساب بنك بعملة أجنبية: مبلغ البند بعملة البنك، والقيد بالعملة
    # الأساسية، فيحتاج سعر الصرف — يُمرَّر صراحةً من المستدعي لا يُخمَّن.
    currency = None
    rate = None
    account_currency = getattr(recon.treasury_account, "currency", None)
    if account_currency is not None and account_currency.pk != recon.company.currency_id:
        currency = account_currency
        if exchange_rate in (None, ""):
            raise ValueError("حساب البنك بعملة أجنبية — أدخل سعر الصرف لإنشاء القيد من بند الكشف.")
        try:
            rate = Decimal(str(exchange_rate))
        except (InvalidOperation, TypeError, ValueError):
            raise ValueError("سعر الصرف غير صحيح — أدخل رقمًا.") from None
        if rate <= 0:
            raise ValueError("سعر الصرف يجب أن يكون أكبر من صفر.")
    # العملة الأجنبية: المبلغ الأساسي = مبلغ البند × السعر، ويُمرَّر
    # المبلغان (أساسي + أجنبي) فيتحقق post_journal من اتساقهما بدل أن
    # يقرأ مبلغ البند الأساسي بالعملة الأجنبية (50 دولارًا = 2,500 جنيه).
    base_amount = amount if rate is None else (amount * rate).quantize(CENT, rounding=ROUND_HALF_UP)

    def _side(account, debit, credit):
        """سطر بالعملة الأساسية، ومعه المبلغ الأجنبي إن كان الحساب أجنبيًا."""
        line_dict = {"account": account, "debit": debit, "credit": credit}
        if rate is not None:
            line_dict["debit_fc"] = debit / rate if debit else ZERO
            line_dict["credit_fc"] = credit / rate if credit else ZERO
        return line_dict

    if line.amount < 0:
        lines = [
            _side(counterpart_account, base_amount, ZERO),
            _side(bank_account, ZERO, base_amount),
        ]
    else:
        lines = [
            _side(bank_account, base_amount, ZERO),
            _side(counterpart_account, ZERO, base_amount),
        ]
    entry = post_journal(
        company=recon.company,
        entry_date=line.line_date,
        description=description or f"{line.description} — من كشف البنك",
        lines=lines,
        created_by=user,
        source_type="bank_statement_line",
        branch=recon.treasury_account.branch,
        currency=currency,
        exchange_rate=rate,
    )
    line.matched_entry = entry
    line.save(update_fields=["matched_entry"])
    log_action(
        user=user,
        company=recon.company,
        action="create",
        resource_type="bank_reconciliation",
        object_id=recon.pk,
        label=f"بند كشف {line.pk}",
        details={
            "event": "statement_line_entry_created",
            "line": line.pk,
            "amount": str(line.amount),
            "journal_entry": entry.pk,
            "counterpart_account": counterpart_account.code,
        },
    )
    return entry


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
def statement_continuity(recon):
    """استمرارية رصيد الكشف: رصيد المطابقة السابقة + بنود هذا الشهر = رصيده.

    رصيد الكشف ليس رقمًا حرًّا: هو رصيد الشهر السابق بعد حركة بنود الشهر.
    إدخال رصيد لا يطابق ذلك يجعل «الفرق صفرًا» في المطابقة صحيحًا شكليًا
    ورقم البنك خاطئًا (LM-004). تُرجع None لو لا مطابقة سابقة مكتملة
    (أول مطابقة للحساب: لا مرجع).
    """
    previous = (
        BankReconciliation.objects.filter(
            company=recon.company,
            treasury_account=recon.treasury_account,
            status=BankReconciliation.Status.COMPLETED,
            year__lte=recon.year,
        )
        .exclude(pk=recon.pk)
        .filter(
            # الفترة السابقة زمنيًا فقط
            models.Q(year__lt=recon.year) | models.Q(year=recon.year, month__lt=recon.month)
        )
        .order_by("-year", "-month")
        .first()
    )
    if recon.opening_statement_balance is not None:
        lines_total = sum((line.amount for line in recon.statement_lines.all()), ZERO).quantize(
            CENT, rounding=ROUND_HALF_UP
        )
        expected = (recon.opening_statement_balance + lines_total).quantize(CENT, rounding=ROUND_HALF_UP)
        actual = (recon.statement_balance or ZERO).quantize(CENT, rounding=ROUND_HALF_UP)
        return {
            "previous_year": None,
            "previous_month": None,
            "previous_balance": str(recon.opening_statement_balance),
            "lines_total": str(lines_total),
            "expected_balance": str(expected),
            "statement_balance": str(actual),
            "gap": False,
            "expected_month": None,
            "accepted_opening": True,
            "ok": expected == actual,
        }
    if previous is None:
        return None
    lines_total = sum((line.amount for line in recon.statement_lines.all()), ZERO).quantize(
        CENT, rounding=ROUND_HALF_UP
    )
    # هل السابقة هي الشهر السابق مباشرة؟ شهر مفقود يجعل المقارنة برصيد
    # شهر أقدم مضلِّلة، فيُميَّز في الرسالة بدل رفض مبهم.
    expected_month = recon.period_start - datetime.timedelta(days=1)
    gap = (previous.year, previous.month) != (expected_month.year, expected_month.month)
    expected = (previous.statement_balance + lines_total).quantize(CENT, rounding=ROUND_HALF_UP)
    actual = (recon.statement_balance or ZERO).quantize(CENT, rounding=ROUND_HALF_UP)
    return {
        "previous_year": previous.year,
        "previous_month": previous.month,
        "previous_balance": str(previous.statement_balance),
        "lines_total": str(lines_total),
        "expected_balance": str(expected),
        "statement_balance": str(actual),
        "gap": gap,
        "expected_month": f"{expected_month.year}-{expected_month.month:02d}",
        "ok": expected == actual,
    }


def complete_reconciliation(recon, *, user=None, confirm_gap=False):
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
    # استمرارية رصيد الكشف: الفرق صفر لا يعني أن رقم البنك صحيح.
    chain = statement_continuity(recon)
    gap_confirmed = False
    if chain is not None and chain["gap"] and not confirm_gap:
        raise ValueError(
            f"لا يمكن الإكمال — لا مطابقة مكتملة لشهر {chain['expected_month']} (آخر مكتمل "
            f"{chain['previous_year']}-{chain['previous_month']:02d}). أكمل الشهر الناقص، أو اعتمد رصيد بداية "
            "الفترة صراحةً ثم أعد المحاولة."
        )
    if chain is not None and chain["gap"] and confirm_gap:
        # تجاوز صريح للفجوة التاريخية: شركة بدأت المطابقة في نص السنة لا
        # تُقفل إلى الأبد. الاعتماد يعني قبول رصيد الكشف لهذا الشهر بلا
        # مرجع سابق — ويُسجَّل في التدقيق بالأرصدة التي قُبلت.
        gap_confirmed = True
        log_action(
            user=user,
            company=recon.company,
            action="update",
            resource_type="bank_reconciliation",
            object_id=recon.pk,
            label=f"{recon.treasury_account.name} {recon.year}/{recon.month:02d}",
            details={
                "event": "statement_gap_confirmed",
                "expected_month": chain.get("expected_month"),
                "previous_year": chain.get("previous_year"),
                "previous_month": chain.get("previous_month"),
                "previous_balance": chain.get("previous_balance"),
                "lines_total": chain.get("lines_total"),
                "expected_balance": chain.get("expected_balance"),
                "statement_balance": chain.get("statement_balance"),
                "arithmetic_ok": chain.get("ok"),
            },
        )
    # فحص الرصيد يبقى شغّالًا: مع رصيد بداية معتمد هو تحقق حسابي كامل
    # (بداية + بنود = رصيد الكشف). يُتخطى فقط للمقارنة عبر فجوة معتمدة،
    # لأن مرجعها شهر أقدم ورصيده لا يخص هذا الشهر.
    if chain is not None and not gap_confirmed and not chain["ok"]:
        raise ValueError(
            f"لا يمكن الإكمال — رصيد الكشف ({chain['statement_balance']}) لا يساوي رصيد المطابقة السابقة "
            f"({chain['previous_balance']}) + بنود هذا الشهر ({chain['lines_total']}) = "
            f"{chain['expected_balance']}. صحّح رصيد الكشف أو البنود، أو تحقق من بنود أُضيفت لشهر مكتمل "
            "فظهر أثرها في هذا الشهر."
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
    newer = (
        BankReconciliation.objects.filter(
            company=recon.company,
            treasury_account=recon.treasury_account,
        )
        .exclude(pk=recon.pk)
        .filter(
            models_Q_year_month_after(recon.year, recon.month),
        )
        .exists()
    )
    if newer:
        raise ValueError("لا يمكن إعادة الفتح — توجد مطابقة أحدث لنفس الحساب.")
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
    parsed = parse_statement_csv(
        csv_text,
        period_start=recon.period_start,
        period_end=recon.period_end,
        **parse_kwargs,
    )
    existing = _duplicate_keys(recon)
    seen = set()
    out_rows = []
    for row in parsed["rows"]:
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

    parsed = parse_statement_csv(
        csv_text,
        period_start=recon.period_start,
        period_end=recon.period_end,
        **parse_kwargs,
    )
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
