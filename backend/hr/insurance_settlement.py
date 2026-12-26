"""مستند سداد تأمينات الموظفين للجهة (٢٢١٠).

الالتزام يتكوّن على ٢٢١٠ من سطور ``INS-EMP``/``INS-EMPR`` عند ترحيل دورة
المرتبات، ولا مستند يقفله. هذا الملف يبني المستند: يجمع حصتي الشهر من
دورات المرتبات المرحّلة، ويسدّد من خزينة/بنك، ويعكس عند الإلغاء.

**قاعدة التصميم:** لا مسار سداد جديد على ٢٢١٠. السداد يمرّ على
``settle_entity_liability`` القائم (سقف الالتزام + فحص الفرع + قيد الخزينة
+ العكس في مكان واحد)، والمسارات الستة التي ترحّل على ٢٢١٠ لا تُلمس ولا
يُضاف لها أي حارس — المستند **مستهلك** للرصيد لا **حارس** عليه.
"""

import calendar
from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from accounting.models import ChartOfAccount, JournalLine
from accounting.services import EFFECTIVE_STATUSES, get_or_create_account
from audit.services import log_action
from core.clock import today as clock_today
from hr.models import (
    InsuranceAuthority,
    InsuranceSettlement,
    InsuranceSettlementPayment,
    PayrollCycle,
    PayrollPosting,
    PayrollResultLine,
)
from hr.services import reverse_liability_settlement, settle_entity_liability

LIABILITY = "insurance"
INSURANCE_ACCOUNT_CODE = "2210"
DEFAULT_AUTHORITY_NAME = "مصلحة التأمينات الاجتماعية"
PERIOD_KEY_FORMAT = "%Y-%m"


def money(value) -> Decimal:
    return Decimal(value if value not in (None, "") else "0").quantize(Decimal("0.01"))


def period_key_for(value: date) -> str:
    return value.strftime(PERIOD_KEY_FORMAT)


def month_bounds(period_key: str):
    """حدود الشهر من مفتاح ``YYYY-MM`` — الشهر كاملًا لا ناقصًا."""
    text = str(period_key or "").strip()
    try:
        year_text, month_text = text.split("-")
        year, month = int(year_text), int(month_text)
        start = date(year, month, 1)
    except (TypeError, ValueError):
        raise ValidationError("شهر المستند غير صحيح — الصيغة YYYY-MM.") from None
    if not 1 <= month <= 12:
        raise ValidationError("شهر المستند غير صحيح — الصيغة YYYY-MM.")
    end = date(year, month, calendar.monthrange(year, month)[1])
    return start, end


def default_authority(company):
    """الجهة الافتراضية للشركة (أول جهة نشطة، والمعلَّمة افتراضية أولًا)."""
    return InsuranceAuthority.objects.filter(company=company, is_active=True).order_by("-is_default", "pk").first()


def ensure_default_authority(company):
    """جهة واحدة افتراضية عند أول استخدام — شركة بجهة واحدة لا تحتاج إدخالًا.

    الصف جهة تنظيمية (اسم وكود) لا حساب محاسبي، ولا يمسّ شجرة الحسابات؛
    ويمكن تعديله أو إضافة جهات أخرى من الشاشة.
    """
    authority = default_authority(company)
    if authority is not None:
        return authority
    from countries.services import insurance_authority_name

    return InsuranceAuthority.objects.create(
        company=company,
        name=insurance_authority_name(company.country) or DEFAULT_AUTHORITY_NAME,
        is_default=True,
    )


def month_insurance_totals(company, period_start: date, period_end: date) -> dict:
    """مستحق التأمينات لشهر من دورات المرتبات المرحّلة.

    الإجمالي من الدفتر (دائن ٢٢١٠ − مدينه على قيود دورات الشهر) لأنه هو
    الالتزام القائم فعلًا، وحصة الموظف من سطر ``INS-EMP`` في نتائج الدورات،
    وحصة صاحب العمل = الإجمالي − حصة الموظف (تشمل ``INS-EMPR`` و``INS-RECV``
    في شهر إجازة بدون أجر، فيبقى التفصيل مطابقًا للدفتر دائمًا).
    """
    cycles = PayrollCycle.objects.filter(
        company=company,
        period_start__gte=period_start,
        period_end__lte=period_end,
        status__in=(PayrollCycle.Status.POSTED, PayrollCycle.Status.PAID),
    )
    account = get_or_create_account(company, INSURANCE_ACCOUNT_CODE)
    entry_ids = set(PayrollPosting.objects.filter(cycle__in=cycles).values_list("journal_entry_id", flat=True))
    entry_ids.update(cycles.exclude(journal_entry__isnull=True).values_list("journal_entry_id", flat=True))
    entry_ids.discard(None)
    lines = JournalLine.objects.filter(
        entry_id__in=entry_ids,
        entry__company=company,
        entry__status__in=EFFECTIVE_STATUSES,
        account=account,
    )
    totals = lines.aggregate(credit=Sum("credit"), debit=Sum("debit"))
    total = money((totals["credit"] or Decimal("0")) - (totals["debit"] or Decimal("0")))
    employee = PayrollResultLine.objects.filter(
        result__cycle__in=cycles,
        code_snapshot="INS-EMP",
    ).aggregate(total=Sum("amount"))["total"] or Decimal("0")
    employee = money(employee)
    if employee > total:
        # شهر فيه عكس جزئي: الحصة المسجلة أكبر من صافي الالتزام — لا نُظهر
        # حصة صاحب عمل سالبة، والفرق يبقى ظاهرًا في الإجمالي.
        employee = total
    return {
        "period_start": period_start,
        "period_end": period_end,
        "cycles": list(cycles.values_list("pk", flat=True)),
        "total_amount": total,
        "total_employee": employee,
        "total_employer": money(total - employee),
    }


def preview_insurance_settlement(company, period_key, authority=None) -> dict:
    """معاينة الشاشة قبل الحفظ: مستحق الشهر وحالته ووجود مستند له."""
    period_start, period_end = month_bounds(period_key)
    totals = month_insurance_totals(company, period_start, period_end)
    authority = authority or default_authority(company)
    existing = None
    if authority is not None:
        existing = InsuranceSettlement.objects.filter(
            company=company, authority=authority, period_key=period_key
        ).first()
    totals.update(
        {
            "period_key": period_key,
            "authority": authority.pk if authority is not None else None,
            "authority_name": authority.name if authority is not None else "",
            "has_document": existing is not None,
            "document_status": existing.status if existing is not None else "",
            "document_remaining": str(existing.remaining_amount) if existing is not None else "",
        }
    )
    return totals


@transaction.atomic
def create_insurance_settlement(
    company,
    *,
    period_key,
    authority=None,
    user=None,
    notes="",
):
    """إنشاء مستند الشهر: لقطة الحصتين، بلا سداد بعد.

    المستند واحد لكل (شركة، جهة، شهر): تكراره كان يسمح بسداد تأمينات الشهر
    نفسه مرتين من خزينتين.
    """
    period_start, period_end = month_bounds(period_key)
    authority = authority or ensure_default_authority(company)
    if authority.company_id != company.pk:
        raise ValidationError("الجهة لا تنتمي إلى الشركة.")
    if InsuranceSettlement.objects.filter(company=company, authority=authority, period_key=period_key).exists():
        raise ValidationError(f"يوجد مستند سداد لتأمينات {period_key} لهذه الجهة بالفعل.")
    totals = month_insurance_totals(company, period_start, period_end)
    if totals["total_amount"] <= 0:
        raise ValidationError(f"لا مستحق تأمينات مرحّل على ٢٢١٠ لشهر {period_key} — رحّل دورة المرتبات أولًا.")
    settlement = InsuranceSettlement.objects.create(
        company=company,
        authority=authority,
        period_key=period_key,
        period_start=period_start,
        period_end=period_end,
        total_employee=totals["total_employee"],
        total_employer=totals["total_employer"],
        total_amount=totals["total_amount"],
        status=InsuranceSettlement.Status.DRAFT,
        notes=str(notes or "")[:300],
        created_by=user,
    )
    log_action(
        user=user,
        company=company,
        action="post",
        resource_type="insurance_settlement",
        object_id=settlement.pk,
        label=f"{authority.name} {period_key}",
        details={
            "event": "insurance_settlement_created",
            "total": str(settlement.total_amount),
            "employee": str(settlement.total_employee),
            "employer": str(settlement.total_employer),
        },
    )
    return settlement


def insurance_settlement_paid_total(settlement) -> Decimal:
    total = InsuranceSettlementPayment.objects.filter(settlement=settlement, cancelled_at__isnull=True).aggregate(
        total=Sum("amount")
    )["total"]
    return money(total or Decimal("0"))


def refresh_insurance_settlement_state(settlement) -> InsuranceSettlement:
    """إعادة اشتقاق المسدَّد والحالة من الدفعات الحيّة (لا من عدّاد يدوي)."""
    paid = insurance_settlement_paid_total(settlement)
    fields = ["amount_paid", "status", "settled_at"]
    settlement.amount_paid = paid
    if settlement.cancelled_at is not None:
        settlement.status = InsuranceSettlement.Status.CANCELLED
    elif paid <= 0:
        settlement.status = InsuranceSettlement.Status.DRAFT
        settlement.settled_at = None
    elif paid < money(settlement.total_amount):
        settlement.status = InsuranceSettlement.Status.PARTIAL
        settlement.settled_at = None
    else:
        settlement.status = InsuranceSettlement.Status.PAID
        settlement.settled_at = settlement.settled_at or timezone.now()
    settlement.save(update_fields=fields)
    return settlement


@transaction.atomic
def pay_insurance_settlement(
    settlement,
    *,
    amount,
    treasury_account,
    payment_date,
    user=None,
    note="",
):
    """سداد (جزئي أو كامل) من خزينة/بنك: مدين ٢٢١٠ / دائن الخزينة.

    السقفان معًا: متبقي المستند (لا يُسدَّد شهر أكثر من مستحقه) ورصيد ٢٢١٠
    في الدفتر حتى تاريخ السداد (يفرضه مسار سداد مستحق الجهة).
    """
    settlement = InsuranceSettlement.objects.select_for_update().get(pk=settlement.pk)
    if settlement.cancelled_at is not None or settlement.status == InsuranceSettlement.Status.CANCELLED:
        raise ValidationError("هذا المستند ملغي — لا يُسدَّد.")
    if settlement.status == InsuranceSettlement.Status.PAID:
        raise ValidationError("هذا المستند مسدد بالكامل.")
    amount = money(amount)
    if amount <= 0:
        raise ValidationError("مبلغ السداد يجب أن يكون أكبر من صفر.")
    remaining = settlement.remaining_amount
    if remaining <= 0:
        raise ValidationError("لا متبقي على هذا المستند.")
    if amount > remaining:
        raise ValidationError(f"المبلغ {amount} يتجاوز المتبقي على المستند {remaining}.")
    if treasury_account.company_id != settlement.company_id:
        raise ValidationError("حساب الخزينة لا ينتمي إلى الشركة.")
    if isinstance(payment_date, str):
        try:
            payment_date = date.fromisoformat(payment_date)
        except ValueError:
            raise ValidationError("تاريخ السداد غير صحيح (YYYY-MM-DD).") from None
    if payment_date is None:
        raise ValidationError("تاريخ السداد مطلوب.")
    if payment_date > clock_today():
        raise ValidationError(f"تاريخ السداد ({payment_date}) مستقبلي — لا يُسدَّد مبلغ لم يُدفع بعد.")
    # مسار السداد القائم: هو الذي يقفل ٢٢١٠ ويقيّد الخزينة ويعرف كيف يُعكس.
    liability = settle_entity_liability(
        company=settlement.company,
        treasury_account=treasury_account,
        liability=LIABILITY,
        amount=amount,
        settlement_date=payment_date,
        description=f"تأمينات {settlement.period_key} — {settlement.authority.name}",
        created_by=user,
        branch=treasury_account.branch,
    )
    txn = liability.treasury_transaction
    payment = InsuranceSettlementPayment.objects.create(
        settlement=settlement,
        amount=amount,
        payment_date=payment_date,
        treasury_account=treasury_account,
        treasury_transaction=txn,
        liability_settlement=liability,
        note=str(note or "")[:300],
        created_by=user,
    )
    settlement.treasury_account = treasury_account
    settlement.treasury_transaction = txn
    settlement.journal_entry = txn.journal_entry if txn is not None else None
    settlement.save(update_fields=["treasury_account", "treasury_transaction", "journal_entry"])
    refresh_insurance_settlement_state(settlement)
    log_action(
        user=user,
        company=settlement.company,
        action="post",
        resource_type="insurance_settlement",
        object_id=settlement.pk,
        label=f"{settlement.authority.name} {settlement.period_key}",
        details={
            "event": "insurance_settlement_payment",
            "payment": payment.pk,
            "amount": str(amount),
            "paid_total": str(settlement.amount_paid),
            "remaining": str(settlement.remaining_amount),
            "treasury_account": treasury_account.pk,
            "treasury_transaction": txn.pk if txn is not None else None,
            "entry": settlement.journal_entry.number if settlement.journal_entry_id else "",
        },
    )
    return settlement


@transaction.atomic
def cancel_insurance_settlement_payment(payment, *, reason, user=None):
    """إلغاء دفعة: عكس قيدها وإرجاع المتبقي على المستند — بلا حذف."""
    reason = str(reason or "").strip()
    if not reason:
        raise ValidationError("إلغاء الدفعة يحتاج سببًا مكتوبًا يُسجَّل في سجل التدقيق.")
    payment = InsuranceSettlementPayment.objects.select_for_update().get(pk=payment.pk)
    if payment.cancelled_at is not None:
        raise ValidationError("هذه الدفعة ملغاة بالفعل.")
    settlement = InsuranceSettlement.objects.select_for_update().get(pk=payment.settlement_id)
    if settlement.cancelled_at is not None:
        raise ValidationError("المستند ملغي — لا تُلغى دفعاته منفردة.")
    reversal = None
    if payment.liability_settlement_id is not None:
        reversed_row = reverse_liability_settlement(payment.liability_settlement_id, actor=user)
        reversal = reversed_row.reversal_transaction
    payment.cancelled_at = timezone.now()
    payment.cancelled_by = user
    payment.cancel_reason = reason[:300]
    payment.reversal_transaction = reversal
    payment.save(update_fields=["cancelled_at", "cancelled_by", "cancel_reason", "reversal_transaction"])
    refresh_insurance_settlement_state(settlement)
    log_action(
        user=user,
        company=settlement.company,
        action="reverse",
        resource_type="insurance_settlement",
        object_id=settlement.pk,
        label=f"{settlement.authority.name} {settlement.period_key}",
        details={
            "event": "insurance_settlement_payment_cancelled",
            "payment": payment.pk,
            "amount": str(payment.amount),
            "reason": reason,
            "paid_total": str(settlement.amount_paid),
            "remaining": str(settlement.remaining_amount),
        },
    )
    return payment


@transaction.atomic
def cancel_insurance_settlement(settlement, *, reason, user=None):
    """إلغاء المستند: عكس كل دفعاته الحيّة ثم وسمه ملغيًا — لا حذف."""
    reason = str(reason or "").strip()
    if not reason:
        raise ValidationError("إلغاء المستند يحتاج سببًا مكتوبًا يُسجَّل في سجل التدقيق.")
    settlement = InsuranceSettlement.objects.select_for_update().get(pk=settlement.pk)
    if settlement.cancelled_at is not None:
        raise ValidationError("هذا المستند ملغي بالفعل.")
    for payment in settlement.payments.filter(cancelled_at__isnull=True):
        cancel_insurance_settlement_payment(payment, reason=reason, user=user)
    settlement.refresh_from_db()
    settlement.cancelled_at = timezone.now()
    settlement.cancelled_by = user
    settlement.cancel_reason = reason[:300]
    settlement.save(update_fields=["cancelled_at", "cancelled_by", "cancel_reason"])
    refresh_insurance_settlement_state(settlement)
    log_action(
        user=user,
        company=settlement.company,
        action="reverse",
        resource_type="insurance_settlement",
        object_id=settlement.pk,
        label=f"{settlement.authority.name} {settlement.period_key}",
        details={
            "event": "insurance_settlement_cancelled",
            "reason": reason,
            "paid_total": str(settlement.amount_paid),
        },
    )
    return settlement


def insurance_settlement_dues(company, branch=None) -> dict:
    """المتبقي للجهة: ما على ٢٢١٠ في الدفتر، وما يقابله مستندات مفتوحة.

    ``undocumented`` = رصيد ٢٢١٠ الذي لا يقابله مستند شهر (سداد قديم من شاشة
    التسويات أو قيد يدوي) — يبقى ظاهرًا لا مخفيًا.
    """
    from hr.services import payroll_entity_dues

    ledger = money(Decimal(payroll_entity_dues(company, branch)["insurance"]["due"]))
    open_documents = (
        InsuranceSettlement.objects.filter(company=company)
        .exclude(status__in=(InsuranceSettlement.Status.PAID, InsuranceSettlement.Status.CANCELLED))
        .select_related("authority")
        .order_by("period_start")
    )
    by_authority = {}
    documented = Decimal("0")
    for document in open_documents:
        remaining = document.remaining_amount
        documented += remaining
        row = by_authority.setdefault(
            document.authority_id,
            {
                "authority_id": document.authority_id,
                "authority_name": document.authority.name,
                "remaining": Decimal("0"),
                "periods": [],
            },
        )
        row["remaining"] += remaining
        row["periods"].append(
            {"period_key": document.period_key, "remaining": str(remaining), "status": document.status}
        )
    return {
        "account_code": INSURANCE_ACCOUNT_CODE,
        "ledger_due": str(ledger),
        "documented_due": str(money(documented)),
        "undocumented_due": str(money(ledger - documented)),
        "by_authority": [
            {
                "authority_id": row["authority_id"],
                "authority_name": row["authority_name"],
                "remaining": str(money(row["remaining"])),
                "periods": row["periods"],
            }
            for row in by_authority.values()
        ],
    }


def insurance_account_balance(company) -> Decimal:
    """رصيد ٢٢١٠ القائم (دائن − مدين) — لسقف العرض في الشاشة."""
    account = get_or_create_account(company, INSURANCE_ACCOUNT_CODE)
    totals = JournalLine.objects.filter(
        entry__company=company,
        entry__status__in=EFFECTIVE_STATUSES,
        account=account,
    ).aggregate(credit=Sum("credit"), debit=Sum("debit"))
    return money((totals["credit"] or Decimal("0")) - (totals["debit"] or Decimal("0")))


def lock_insurance_account(company) -> ChartOfAccount:
    """قفل صف ٢٢١٠ قبل حساب السقف: سدادان متزامنان يتسلسلان."""
    account = get_or_create_account(company, INSURANCE_ACCOUNT_CODE)
    return ChartOfAccount.objects.select_for_update().get(pk=account.pk)
