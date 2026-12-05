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
from decimal import Decimal

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from accounting.models import JournalEntry
from accounting.services import effective_journal_lines
from audit.services import log_action
from treasury.models import TreasuryAccount

from .models import BankReconciliation, CarriedOutstanding, StatementLine

CENT = Decimal("0.01")
ZERO = Decimal("0")


def period_bounds(year, month):
    """أول وآخر يوم في الشهر."""
    first = datetime.date(year, month, 1)
    last = datetime.date(year, month, calendar.monthrange(year, month)[1])
    return first, last


def _signed_amount(row):
    return (row["debit"] or ZERO) - (row["credit"] or ZERO)


def book_balance(company, treasury_account, date_to):
    """الرصيد الدفتري لحساب البنك حتى تاريخ معيّن.

    الرصيد الافتتاحي حقل على حساب الخزينة بلا قيد افتتاحي مقابل
    (يُنسَخ إلى الرصيد الحالي عند الإنشاء)، لذلك يُجمع صراحةً مع
    سطور القيود الفعّالة على حساب الدليل.
    """
    lines = effective_journal_lines(company).filter(
        account=treasury_account.account,
        entry__entry_date__lte=date_to,
    )
    total = lines.aggregate(
        debit=Sum("debit"),
        credit=Sum("credit"),
    )
    journal_net = (total["debit"] or ZERO) - (total["credit"] or ZERO)
    return ((treasury_account.opening_balance or ZERO) + journal_net).quantize(CENT)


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
        return []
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
    grouped = (
        effective_journal_lines(company)
        .filter(account=treasury_account.account, entry__entry_date__gte=start, entry__entry_date__lte=end)
        .values("entry__id", "entry__number", "entry__entry_date", "entry__description")
        .annotate(debit=Sum("debit"), credit=Sum("credit"))
        .order_by("entry__entry_date", "entry__id")
    )
    items = []
    for row in grouped:
        amount = _signed_amount(row).quantize(CENT)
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
    lines = list(recon.statement_lines.select_related("matched_entry").all())
    matched_entry_ids = {l.matched_entry_id for l in lines if l.matched_entry_id}
    for item in items:
        item["matched"] = item["entry_id"] in matched_entry_ids
        item["matched"] = bool(item["matched"])
    deposits_in_transit = sum(
        (i["amount"] for i in items if not i["matched"] and i["amount"] > 0),
        ZERO,
    ).quantize(CENT)
    outstanding_cheques = sum(
        (-i["amount"] for i in items if not i["matched"] and i["amount"] < 0),
        ZERO,
    ).quantize(CENT)
    adjusted = (book - deposits_in_transit + outstanding_cheques).quantize(CENT)
    statement = (recon.statement_balance or ZERO).quantize(CENT)
    difference = (statement - adjusted).quantize(CENT)
    unmatched_lines = [l for l in lines if not l.matched_entry_id]
    statement_lines_total = sum(
        (l.amount for l in lines),
        ZERO,
    ).quantize(CENT)
    blockers = draft_blockers(recon.company, account, start, end)
    return {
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
                "matched_entry": l.matched_entry_id,
                "matched_entry_number": (l.matched_entry.number if l.matched_entry else None),
            }
            for l in lines
        ],
        "unmatched_statement_lines": [
            {
                "id": l.pk,
                "line_date": str(l.line_date),
                "description": l.description,
                "amount": l.amount,
            }
            for l in unmatched_lines
        ],
        "blockers": blockers,
        "can_complete": (not blockers) and difference == 0,
    }


def _require_draft(recon):
    if recon.status != BankReconciliation.Status.DRAFT:
        raise ValueError("المطابقة مكتملة ومقفلة — أعد فتحها أولًا للتعديل.")


def _require_bank_account(account):
    if account.kind != TreasuryAccount.Kind.BANK:
        raise ValueError("المطابقة للبنك فقط — اختر حساب خزينة من نوع بنك.")


@transaction.atomic
def create_reconciliation(*, company, treasury_account, year, month, statement_balance, created_by=None):
    """إنشاء مطابقة شهرية جديدة لحساب بنكي."""
    _require_bank_account(treasury_account)
    if treasury_account.company_id != company.pk:
        raise ValueError("حساب الخزينة لا ينتمي إلى هذه الشركة.")
    if not (1 <= int(month) <= 12):
        raise ValueError("الشهر يجب أن يكون بين 1 و 12.")
    if not (2000 <= int(year) <= 2100):
        raise ValueError("السنة غير صحيحة.")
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
        statement_balance=Decimal(str(statement_balance)),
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
def add_statement_line(*, recon, line_date, description, amount, user=None):
    """إضافة بند كشف بنك يدويًا (مطابقة مسودة فقط)."""
    _require_draft(recon)
    amount = Decimal(str(amount))
    if amount == 0:
        raise ValueError("مبلغ بند الكشف لا يمكن أن يكون صفرًا.")
    # تاريخ الواجهة يصل نصًا — نحوّله إلى date قبل الحفظ.
    from django.utils.dateparse import parse_date

    if isinstance(line_date, str):
        line_date = parse_date(line_date)
    if line_date is None:
        raise ValueError("تاريخ بند الكشف مطلوب بصيغة صحيحة.")
    line = StatementLine.objects.create(
        reconciliation=recon,
        line_date=line_date,
        description=description or "",
        amount=amount,
    )
    return line


@transaction.atomic
def delete_statement_line(*, recon, line):
    """حذف بند كشف (مطابقة مسودة فقط)."""
    _require_draft(recon)
    if line.reconciliation_id != recon.pk:
        raise ValueError("بند الكشف لا ينتمي إلى هذه المطابقة.")
    line.delete()


@transaction.atomic
def match_statement_line(*, recon, line, journal_entry, user=None):
    """مطابقة بند كشف بقيد دفتري من بنود هذه المطابقة
    (قيود الفترة أو المعلّق الافتتاحي)."""
    _require_draft(recon)
    if line.reconciliation_id != recon.pk:
        raise ValueError("بند الكشف لا ينتمي إلى هذه المطابقة.")
    if journal_entry.company_id != recon.company_id:
        raise ValueError("القيد الدفتري لا ينتمي إلى هذه الشركة.")
    valid_ids = {
        i["entry_id"]
        for i in book_items(
            recon.company,
            recon.treasury_account,
            recon.period_start,
            recon.period_end,
        )
    }
    if journal_entry.pk not in valid_ids:
        raise ValueError("القيد الدفتري ليس من بنود هذه المطابقة.")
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
    return line


@transaction.atomic
def unmatch_statement_line(*, recon, line):
    """فك مطابقة بند كشف (مطابقة مسودة فقط)."""
    _require_draft(recon)
    if line.reconciliation_id != recon.pk:
        raise ValueError("بند الكشف لا ينتمي إلى هذه المطابقة.")
    line.matched_entry = None
    line.save(update_fields=["matched_entry"])
    return line


@transaction.atomic
def complete_reconciliation(recon, *, user=None):
    """إكمال المطابقة وقفلها.

    الشروط: مسودة + بلا قيود مسودة معلّقة على الحساب داخل الفترة
    + الفرق صفر تمامًا. عند الإكمال تُحفظ لقطة الأرصدة، وتُرحَّل
    البنود الدفترية غير المطابَقة كمعلّقة إلى المطابقة التالية.
    لا يُرحَّل أي قيد محاسبي.
    """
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
        kind = (
            CarriedOutstanding.Kind.DEPOSIT_IN_TRANSIT
            if item["amount"] > 0
            else CarriedOutstanding.Kind.OUTSTANDING_CHEQUE
        )
        carried.append(
            CarriedOutstanding(
                reconciliation=recon,
                journal_entry_id=item["entry_id"],
                amount=item["amount"],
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
        {**i, "amount": str(i["amount"]), "debit": str(i["debit"]), "credit": str(i["credit"])}
        for i in summary["book_items"]
    ]
    out["statement_lines"] = [{**l, "amount": str(l["amount"])} for l in summary["statement_lines"]]
    out["unmatched_statement_lines"] = [{**l, "amount": str(l["amount"])} for l in summary["unmatched_statement_lines"]]
    return out


# اسم قديم مختصر يُستخدم في الواجهات.
_summary_for_api = summary_for_api
