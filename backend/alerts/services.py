"""مركز التنبيهات — يُحسب عند القراءة من البيانات الموجودة فقط.

لا مهام خلفية ولا بريد: كل تنبيه يُشتق من حالة مستند موجود (مستحق
متأخر، عهدة مفتوحة، شيك مستحق، التزام مرتبات، إقرار ضريبي، تأمين
منتهٍ، عميل تجاوز حد الائتمان). كل تنبيه يحمل رابط صفحة المصدر.
"""

import calendar
import datetime
from decimal import Decimal

from django.db.models import Q
from django.utils import timezone
from core.dates_ar import fmt_date_ar
from core.clock import today as clock_today

DUE_SOON_DAYS = 7
INSURANCE_SOON_DAYS = 30
CREDIT_NEAR_RATIO = Decimal("0.90")


def _alert(kind, severity, title, detail, link, amount=None):
    return {
        "kind": kind,
        "severity": severity,  # danger / warning / info
        "title": title,
        "detail": detail,
        "link": link,
        "amount": str(amount) if amount is not None else None,
    }


# ---------------------------------------------------------------- التقويم الضريبي
def _periods_for_setting(setting, today):
    """فترات التقويم الضريبي المنتهية (غير الحالية) في آخر 6 أشهر.

    يعيد قائمة {period_key, period_start, period_end, due_date}.
    """
    periods = []
    # توافق مع الإعدادات القديمة المحفوظة قبل فرض نطاق 1..28.
    due_day = min(max(setting.due_day, 1), 28)
    if setting.frequency == "monthly":
        # آخر 6 أشهر مكتملة (الشهر الحالي لم ينتهِ بعد).
        year, month = today.year, today.month
        for _ in range(6):
            month -= 1
            if month == 0:
                month, year = 12, year - 1
            start = datetime.date(year, month, 1)
            end = datetime.date(year, month, calendar.monthrange(year, month)[1])
            due_year, due_month = (year + 1, 1) if month == 12 else (year, month + 1)
            due = datetime.date(due_year, due_month, due_day)
            periods.append(
                {
                    "period_key": f"{year}-{month:02d}",
                    "period_start": start,
                    "period_end": end,
                    "due_date": due,
                }
            )
    elif setting.frequency == "quarterly":
        # آخر ربعين مكتملين.
        quarter = (today.month - 1) // 3  # الربع الحالي (0..3)
        year = today.year
        for _ in range(2):
            quarter -= 1
            if quarter < 0:
                quarter, year = 3, year - 1
            start_month = quarter * 3 + 1
            start = datetime.date(year, start_month, 1)
            end_month = start_month + 2
            end = datetime.date(year, end_month, calendar.monthrange(year, end_month)[1])
            due_year, due_month = (year + 1, 1) if end_month == 12 else (year, end_month + 1)
            due = datetime.date(due_year, due_month, due_day)
            periods.append(
                {
                    "period_key": f"{year}-Q{quarter + 1}",
                    "period_start": start,
                    "period_end": end,
                    "due_date": due,
                }
            )
    else:  # annual — السنة السابقة، مستحق في يناير من السنة الحالية.
        year = today.year - 1
        periods.append(
            {
                "period_key": f"{year}",
                "period_start": datetime.date(year, 1, 1),
                "period_end": datetime.date(year, 12, 31),
                "due_date": datetime.date(today.year, 1, due_day),
            }
        )
    return periods


def tax_due_periods(company, today=None):
    """فترات الإقرار غير المقدَّمة مع حالة كل منها (overdue/due_soon/ok)."""
    from .models import TaxFilingRecord, TaxFilingSetting

    today = today or clock_today()
    setting, _ = TaxFilingSetting.objects.get_or_create(company=company)
    if not setting.enabled:
        return {"setting": setting, "periods": []}
    filed_keys = set(TaxFilingRecord.objects.filter(company=company).values_list("period_key", flat=True))
    out = []
    # لا تنبيه عن فترات سابقة لإنشاء الشركة (لا إقرارات مستحقة قبلها).
    created_month_start = None
    if company.created_at is not None:
        created = company.created_at
        if hasattr(created, "date"):
            created = created.date()
        created_month_start = created.replace(day=1)
    for p in _periods_for_setting(setting, today):
        if created_month_start is not None and p["period_start"] < created_month_start:
            continue
        if p["period_key"] in filed_keys:
            continue
        due = p["due_date"]
        if due < today:
            status = "overdue"
        elif due <= today + datetime.timedelta(days=DUE_SOON_DAYS):
            status = "due_soon"
        else:
            status = "ok"
        out.append(
            {
                **p,
                "status": status,
                "label_ar": period_label(p["period_key"], setting.frequency),
                "filed": False,
                "period_start": str(p["period_start"]),
                "period_end": str(p["period_end"]),
                "due_date": str(due),
            }
        )
    return {"setting": setting, "periods": out}


def period_label(period_key: str, frequency: str = "monthly") -> str:
    """اسم عربي للفترة: «نوفمبر 2026» / «الربع 4 من 2026» / «2026»."""
    months = [
        "يناير",
        "فبراير",
        "مارس",
        "أبريل",
        "مايو",
        "يونيو",
        "يوليو",
        "أغسطس",
        "سبتمبر",
        "أكتوبر",
        "نوفمبر",
        "ديسمبر",
    ]
    if frequency == "quarterly" and "-Q" in period_key:
        year, quarter = period_key.split("-Q")
        return f"الربع {quarter} من {year}"
    if frequency == "annual" or "-" not in period_key:
        return period_key
    year, month = period_key.split("-")
    return f"{months[int(month) - 1]} {year}"


# ---------------------------------------------------------------- تجميع التنبيهات
def collect_alerts(company, branch=None, today=None):
    """كل التنبيهات المفتوحة للشركة، مرتبة: خطر ثم تحذير ثم معلومة.

    branch: الفرع النشط للطلب — None تعني كل فروع الشركة، ولا تُمرَّر
    إلا لمن يملك «كل الفروع» (branch_from_request يرفض غيره). تنبيهات
    المستندات التابعة لفرع (شيك، عهدة، تشغيلة، أصل) تُصفّى بالفرع،
    فلا يرى مستخدم محدود بفرع تنبيهات فروع أخرى. تنبيهات على مستوى
    الشركة (إقرار ضريبي، التزام مرتبات، نسخ احتياطي، عميل) لا فرع لها.
    """
    from accruals.models import Accrual
    from assets.models import Asset
    from cheques.models import Cheque
    from custody.models import Custody
    from hr.services import available_liability_balance
    from partners.models import Customer
    from retail.services import customer_outstanding

    today = today or clock_today()
    soon = today + datetime.timedelta(days=DUE_SOON_DAYS)
    alerts = []

    # 1) مصروفات مستحقة متأخرة أو قريبة الاستحقاق. ذات جدول الأقساط
    # تُنبَّه على مستوى القسط (1ب) لا على مستوى الاستحقاق كله.
    accrual_scope = Q(branch=branch) | Q(branch__isnull=True) if branch is not None else Q()
    overdue_accruals = Accrual.objects.filter(
        accrual_scope,
        company=company,
        status__in=(Accrual.Status.OPEN, Accrual.Status.PARTIALLY_PAID),
        due_date__lt=today,
    ).filter(installments__isnull=True)
    for acc in overdue_accruals:
        alerts.append(
            _alert(
                "accrual_overdue",
                "danger",
                f"مصروف مستحق متأخر: {acc.description}",
                f"مستحق منذ {fmt_date_ar(acc.due_date)} — المتبقي {acc.remaining_balance}",
                "/accruals",
                acc.remaining_balance,
            )
        )
    due_accruals = Accrual.objects.filter(
        accrual_scope,
        company=company,
        status__in=(Accrual.Status.OPEN, Accrual.Status.PARTIALLY_PAID),
        due_date__gte=today,
        due_date__lte=soon,
    ).filter(installments__isnull=True)
    for acc in due_accruals:
        alerts.append(
            _alert(
                "accrual_due_soon",
                "warning",
                f"مصروف مستحق قريب: {acc.description}",
                f"يستحق في {fmt_date_ar(acc.due_date)} — المتبقي {acc.remaining_balance}",
                "/accruals",
                acc.remaining_balance,
            )
        )

    # 1ب) أقساط استحقاق متأخرة أو قريبة (المتبقي من القسط فقط).
    #     الفرع فرع الاستحقاق الأب، لا فرع القسط (القسط لا فرع له)، فتُصفّى
    #     بنفس نطاق الاستحقاقات فوق: فرع الطلب أو ما لا فرع له.
    from accruals.models import AccrualInstallment

    installment_scope = Q(accrual__branch=branch) | Q(accrual__branch__isnull=True) if branch is not None else Q()
    for inst in (
        AccrualInstallment.objects.filter(
            installment_scope,
            company=company,
            accrual__status__in=(Accrual.Status.OPEN, Accrual.Status.PARTIALLY_PAID),
            due_date__lte=soon,
        )
        .select_related("accrual")
        .order_by("due_date", "id")
    ):
        remaining = inst.remaining_balance
        if remaining <= 0:
            continue
        if inst.due_date < today:
            alerts.append(
                _alert(
                    "accrual_installment_overdue",
                    "danger",
                    f"قسط استحقاق متأخر: {inst.accrual.description} (قسط {inst.sequence})",
                    f"مستحق منذ {fmt_date_ar(inst.due_date)} — المتبقي من القسط {remaining}",
                    "/accruals",
                    remaining,
                )
            )
        else:
            alerts.append(
                _alert(
                    "accrual_installment_due_soon",
                    "warning",
                    f"قسط استحقاق قريب: {inst.accrual.description} (قسط {inst.sequence})",
                    f"يستحق في {fmt_date_ar(inst.due_date)} — المتبقي من القسط {remaining}",
                    "/accruals",
                    remaining,
                )
            )

    # 2) عهد مفتوحة (تحذير إن تجاوزت 30 يومًا). العهدة بلا فرع خاص بها،
    #    ففرعها فرع الموظف صاحبها.
    custodies = Custody.objects.filter(
        company=company, status__in=(Custody.Status.OPEN, Custody.Status.PARTIALLY_SETTLED)
    )
    if branch is not None:
        custodies = custodies.filter(employee__branch=branch)
    for cust in custodies:
        remaining = cust.remaining_balance
        if remaining <= 0:
            continue
        age = (today - cust.issue_date).days
        alerts.append(
            _alert(
                "custody_open",
                "warning" if age > 30 else "info",
                f"عهدة مفتوحة: {cust.employee.full_name_ar}",
                f"المتبقي {remaining} — منذ {fmt_date_ar(cust.issue_date)} ({age} يومًا)",
                "/custody",
                remaining,
            )
        )

    # 3) شيكات مستحقة خلال 7 أيام أو متأخرة — في نطاق الفرع النشط.
    #    الشيكات القديمة بلا فرع تبقى ظاهرة في كل الفروع كبقية المستندات.
    # المودع للتحصيل داخل أيضًا: خرج من الدرج ولم يدخل النقد، فتأخره
    # يستحق تنبيهًا لا أن يختفي من التنبيهات بمجرد إيداعه.
    cheques = Cheque.objects.filter(
        company=company,
        status__in=(Cheque.Status.PENDING, Cheque.Status.UNDER_COLLECTION, Cheque.Status.DUE),
    )
    if branch is not None:
        cheques = cheques.filter(Q(branch=branch) | Q(branch__isnull=True))
    for ch in cheques:
        if ch.due_date < today:
            alerts.append(
                _alert(
                    "cheque_overdue",
                    "danger",
                    f"شيك متأخر: {ch.cheque_number}",
                    f"مستحق منذ {fmt_date_ar(ch.due_date)} — {ch.amount}",
                    "/cheques",
                    ch.amount,
                )
            )
        elif ch.due_date <= soon:
            alerts.append(
                _alert(
                    "cheque_due_soon",
                    "warning",
                    f"شيك يستحق قريبًا: {ch.cheque_number}",
                    f"يستحق في {fmt_date_ar(ch.due_date)} — {ch.amount}",
                    "/cheques",
                    ch.amount,
                )
            )

    # 4) التزام مرتبات غير مسدد.
    liability = available_liability_balance(company)
    if liability > 0:
        alerts.append(
            _alert(
                "payroll_liability",
                "warning",
                "التزام مرتبات غير مسدد",
                f"رصيد مستحقات المرتبات (2200): {liability}",
                "/hr/settlements",
                liability,
            )
        )

    # 5) إقرارات ضريبية متأخرة أو قريبة.
    tax = tax_due_periods(company, today)
    for p in tax["periods"]:
        if p["status"] == "overdue":
            alerts.append(
                _alert(
                    "tax_filing_overdue",
                    "danger",
                    f"إقرار ضريبي متأخر: {p['period_key']}",
                    f"كان مستحقًا في {p['due_date']} — قدّمه من صفحة التنبيهات",
                    "/alerts",
                )
            )
        elif p["status"] == "due_soon":
            alerts.append(
                _alert(
                    "tax_filing_due_soon",
                    "warning",
                    f"إقرار ضريبي قريب: {p['period_key']}",
                    f"يستحق في {p['due_date']}",
                    "/alerts",
                )
            )

    # 6) تأمين أصول ينتهي خلال 30 يومًا أو منتهٍ.
    insurance_soon = today + datetime.timedelta(days=INSURANCE_SOON_DAYS)
    assets = Asset.objects.filter(
        company=company,
        status=Asset.Status.ACTIVE,
        insurance_expiry__isnull=False,
        insurance_expiry__lte=insurance_soon,
    )
    if branch is not None:
        assets = assets.filter(branch=branch)
    for asset in assets:
        expired = asset.insurance_expiry < today
        alerts.append(
            _alert(
                "insurance_expiry",
                "danger" if expired else "warning",
                f"تأمين أصل {'منتهٍ' if expired else 'ينتهي قريبًا'}: {asset.name_ar}",
                f"بوليصة {asset.insurance_policy_no or '—'} — تنتهي {asset.insurance_expiry}",
                "/assets/register",
            )
        )

    # 6ب) عربيات النقل: رخصة أو تأمين ينتهي، وصيانة دورية مستحقة بالعداد.
    #     تُحسب في خدمات النقل (مصدر واحد للقواعد) وتُعرض هنا بالرابط نفسه.
    from logistics.services import vehicle_alerts

    for item in vehicle_alerts(company, branch=branch, today=today):
        alerts.append(
            _alert(
                item["kind"],
                item["severity"],
                item["title"],
                item["detail"],
                "/logistics/trips",
            )
        )

    # 7) عملاء تجاوزوا حد الائتمان أو اقتربوا منه.
    for customer in Customer.objects.filter(company=company, is_active=True, credit_limit__gt=0):
        outstanding = customer_outstanding(company, customer)
        if outstanding >= customer.credit_limit:
            alerts.append(
                _alert(
                    "credit_limit_over",
                    "danger",
                    f"عميل تجاوز حد الائتمان: {customer.name}",
                    f"المستحق {outstanding} — الحد {customer.credit_limit}",
                    "/partners",
                    outstanding,
                )
            )
        elif outstanding >= customer.credit_limit * CREDIT_NEAR_RATIO:
            alerts.append(
                _alert(
                    "credit_limit_near",
                    "warning",
                    f"عميل اقترب من حد الائتمان: {customer.name}",
                    f"المستحق {outstanding} — الحد {customer.credit_limit}",
                    "/partners",
                    outstanding,
                )
            )

    # 8) تشغيلات تقترب صلاحيتها من الانتهاء (30 يومًا) أو منتهية
    #    ولا يزال بها رصيد. (الحزمة ب: تتبع التشغيلة.)
    expiry_soon = today + datetime.timedelta(days=INSURANCE_SOON_DAYS)
    from retail.models import ProductBatch

    batches = ProductBatch.objects.filter(
        company=company, quantity__gt=0, expiry_date__isnull=False, expiry_date__lte=expiry_soon
    )
    if branch is not None:
        batches = batches.filter(branch=branch)
    for batch in batches.select_related("product", "branch"):
        expired = batch.expiry_date < today
        alerts.append(
            _alert(
                "batch_expiry",
                "danger" if expired else "warning",
                f"تشغيلة {'منتهية الصلاحية' if expired else 'قريبة الانتهاء'}: "
                f"{batch.product.name} — {batch.batch_number}",
                f"تنتهي {fmt_date_ar(batch.expiry_date)} — الكمية {batch.quantity} ({batch.branch.name if batch.branch else '—'})",
                "/retail/batches",
            )
        )

    # 9) التزامات نقدية مجدولة متأخرة أو قريبة الاستحقاق
    #    (حزمة النواقص العشرة: cash_commitments).
    from cash_commitments.models import CashCommitment

    for com in CashCommitment.objects.filter(
        company=company, status__in=(CashCommitment.Status.OPEN, CashCommitment.Status.PARTIALLY_PAID)
    ):
        if com.due_date < today:
            alerts.append(
                _alert(
                    "cash_commitment_overdue",
                    "danger",
                    f"التزام نقدي متأخر: {com.title}",
                    f"مستحق منذ {fmt_date_ar(com.due_date)} — المتبقي {com.remaining_amount} "
                    f"{com.currency.code} ({com.get_type_display()})",
                    "/cash_commitments",
                    com.remaining_base,
                )
            )
        elif com.due_date <= soon:
            alerts.append(
                _alert(
                    "cash_commitment_due_soon",
                    "warning",
                    f"التزام نقدي يستحق قريبًا: {com.title}",
                    f"يستحق في {fmt_date_ar(com.due_date)} — المتبقي {com.remaining_amount} "
                    f"{com.currency.code} ({com.get_type_display()})",
                    "/cash_commitments",
                    com.remaining_base,
                )
            )

    # 10) صناديق نثريات منخفضة الرصيد (أقل من 10% من المبلغ المعتمد)
    #     (حزمة النواقص العشرة: petty_cash).
    from petty_cash.models import PettyCashFund

    fund_scope = Q(branch=branch) | Q(branch__isnull=True) if branch is not None else Q()
    for fund in PettyCashFund.objects.filter(fund_scope, company=company, status=PettyCashFund.Status.ACTIVE):
        balance = fund.current_balance
        threshold = fund.approved_amount * Decimal("0.10")
        if balance < threshold:
            alerts.append(
                _alert(
                    "petty_cash_low",
                    "warning",
                    f"صندوق نثريات منخفض الرصيد: {fund.name}",
                    f"الرصيد {balance} من المعتمد {fund.approved_amount} — أعد التعبئة من صفحة صندوق النثريات",
                    "/petty_cash",
                    balance,
                )
            )

    # 11) النسخ الاحتياطي المجدول: فشل أو مجدول خارجي لا يعمل.
    #     تنبيه واضح للمدير — وجود الجدول وحده لا يعني أن النسخ تعمل.
    from backup.models import BackupSchedule
    from backup.models import BackupSettings as BackupSettingsModel

    backup_settings = BackupSettingsModel.objects.filter(company=company).first()
    if backup_settings is not None and backup_settings.last_remote_status == "FAILED":
        # الوجهة الخارجية (Drive/S3/WebDAV/SFTP): النسخة المحلية سليمة،
        # لكن النسخة التي تنقذ الشركة لو مات الجهاز مفقودة.
        alerts.append(
            _alert(
                "backup_remote_failed",
                "warning",
                "رفع النسخة إلى الوجهة الخارجية فشل",
                (backup_settings.last_remote_error or "لم يُرفع آخر نسخة إلى الوجهة الخارجية.")
                + (
                    f" — آخر محاولة {timezone.localtime(backup_settings.last_remote_at):%Y-%m-%d %H:%M}"
                    if backup_settings.last_remote_at
                    else ""
                ),
                "/backup",
            )
        )

    for schedule in BackupSchedule.objects.filter(company=company, is_active=True):
        if schedule.consecutive_failures > 0:
            alerts.append(
                _alert(
                    "backup_failed",
                    "danger",
                    "فشلت النسخة الاحتياطية المجدولة",
                    f"فشل متتالٍ {schedule.consecutive_failures} — آخر خطأ: {schedule.last_error or '—'}"
                    + (
                        f" — إعادة المحاولة {timezone.localtime(schedule.next_retry_at):%Y-%m-%d %H:%M}"
                        if schedule.next_retry_at
                        else ""
                    ),
                    "/backup",
                )
            )
        elif schedule.last_status == "PARTIAL":
            # نسخة واحدة على نفس الجهاز ليست نسخة: فشل الوجهة الثانية
            # يظهر تنبيهًا ظاهرًا ولو نجحت الأساسية.
            alerts.append(
                _alert(
                    "backup_secondary_failed",
                    "warning",
                    "النسخة الاحتياطية الثانية (الخارجية) فشلت",
                    (schedule.last_error or "النسخة الأساسية ناجحة، والنسخة الخارجية مفقودة.")
                    + (
                        f" — إعادة محاولة الثانية {timezone.localtime(schedule.next_retry_at):%Y-%m-%d %H:%M}"
                        if schedule.next_retry_at
                        else " — توقفت المحاولات، راجع الوجهة الثانية"
                    ),
                    "/backup",
                )
            )
        elif schedule.is_overdue():
            due = schedule.next_due_at()
            alerts.append(
                _alert(
                    "backup_scheduler_overdue",
                    "danger",
                    "النسخ الاحتياطي المجدول متأخر — المجدول لا يعمل غالبًا",
                    f"كان مستحقًا {due:%Y-%m-%d %H:%M} ولم يُنفَّذ — تأكد أن Task Scheduler/cron "
                    "يشغّل run_scheduled_backups كل ساعة",
                    "/backup",
                )
            )

    # 11ب) حالتان على مستوى السيرفر مش الشركة، وكانتا صامتتين: مجلد
    #     النسخ جوه مجلد البرنامج (بيتنقل تلقائيًا، والملاك لازم يعرف
    #     عشان يظبط BACKUP_DIR)، وتجربة الاستعادة لما تقف أو تفشل —
    #     نسخ «بتنجح» سنين بلا تجربة استعادة لا تثبت أن الاستعادة تعمل.
    from backup.services import backup_dir_alert, restore_trial_alert

    for extra in (backup_dir_alert(), restore_trial_alert()):
        if extra:
            alerts.append(extra)

    order = {"danger": 0, "warning": 1, "info": 2}
    alerts.sort(key=lambda a: order[a["severity"]])
    return {
        "as_of": str(today),
        "total": len(alerts),
        "counts": {
            "danger": sum(1 for a in alerts if a["severity"] == "danger"),
            "warning": sum(1 for a in alerts if a["severity"] == "warning"),
            "info": sum(1 for a in alerts if a["severity"] == "info"),
        },
        "alerts": alerts,
    }


# ---------------------------------------------------------------------------
# بطاقات تنبيهات لوحة التحكم — أعداد مجمَّعة فقط
# ---------------------------------------------------------------------------
CHEQUES_DUE_SOON_DAYS = 7
SLOW_MOVEMENT_DAYS = 90
BACKUP_STALE_DAYS = 7


def _card(key, title, count, severity, link, permission, detail=""):
    return {
        "key": key,
        "title": title,
        "count": int(count),
        "severity": severity,
        "link": link,
        "permission": list(permission),
        "detail": detail,
    }


def _stock_quantity(company, branch):
    """تعبير فرعي: كمية الصنف في نطاق الفرع (أو كل الفروع)."""
    from django.db.models import OuterRef, Sum

    from retail.models import Stock

    rows = Stock.objects.filter(company=company, product=OuterRef("pk"))
    if branch is not None:
        rows = rows.filter(branch=branch)
    return rows.values("product").annotate(total=Sum("quantity")).values("total")


def _overdue_invoice_count(model, allocation_model, company, branch, today, *, payment_status):
    """عدد الفواتير المرحّلة المستحقة قبل اليوم ولم تُسدد بالكامل.

    السداد يُقرأ من التخصيصات المخزَّنة (ReceiptAllocation/
    PaymentAllocation) في تعبير فرعي واحد — لا حلقة على الفواتير.
    """
    from django.db.models import DecimalField, F, OuterRef, Subquery, Sum
    from django.db.models.functions import Coalesce

    money = DecimalField(max_digits=18, decimal_places=2)
    paid = (
        allocation_model.objects.filter(**{"invoice": OuterRef("pk")}, **payment_status)
        .values("invoice")
        .annotate(total=Sum("amount"))
        .values("total")
    )
    rows = model.objects.filter(
        company=company,
        status="POSTED",
        due_date__lt=today,
    )
    if branch is not None:
        rows = rows.filter(branch=branch)
    rows = rows.annotate(paid=Coalesce(Subquery(paid, output_field=money), 0, output_field=money))
    return rows.filter(total__gt=F("paid")).count()


def dashboard_alert_cards(company, branch=None, today=None, allowed=None):
    """بطاقات تنبيهات اللوحة: عدد + لينك الشاشة المفلترة، وبلا تنبيه صفره.

    كل عدد استعلام تجميعي واحد (count/aggregate على تعبيرات فرعية) — لا
    حلقة على السجلات، فاللوحة تفتح في زمن ثابت مهما كبر عدد الأصناف
    والفواتير (٥٠٠٠ صنف و٢٠٠٠ فاتورة مقيسة في الاختبارات).

    allowed: دالة (module, action) -> bool — بطاقة بلا صلاحية شاشتها لا
    تظهر أصلًا، ولو كان عددها كبيرًا. None يعني بلا تصفية (للاختبارات
    والاستخدام الداخلي).
    """
    from django.db.models import Count, Q

    from backup.models import CompanyBackup
    from cheques.models import Cheque
    from purchasing.models import PaymentAllocation, PurchaseInvoice
    from retail.models import Product, ReceiptAllocation, SalesInvoice, StockMovement

    today = today or clock_today()
    soon = today + datetime.timedelta(days=CHEQUES_DUE_SOON_DAYS)
    cards = []

    def permitted(permission):
        return allowed is None or allowed(*permission)

    # 1) الشيكات: متأخرة وقريبة الاستحقاق — استعلام واحد بعدّين مشروطين.
    if permitted(("cheques", "view")):
        cheques = Cheque.objects.filter(
            company=company,
            status__in=(Cheque.Status.PENDING, Cheque.Status.UNDER_COLLECTION, Cheque.Status.DUE),
        )
        if branch is not None:
            cheques = cheques.filter(Q(branch=branch) | Q(branch__isnull=True))
        counts = cheques.aggregate(
            overdue=Count("id", filter=Q(due_date__lt=today)),
            soon=Count("id", filter=Q(due_date__gte=today, due_date__lte=soon)),
        )
        cards.append(
            _card(
                "cheques_overdue",
                "شيكات متأخرة",
                counts["overdue"],
                "danger",
                "/cheques?due=overdue",
                ("cheques", "view"),
                "تجاوزت تاريخ الاستحقاق ولم تُحصَّل بعد.",
            )
        )
        cards.append(
            _card(
                "cheques_due_soon",
                "شيكات تستحق خلال ٧ أيام",
                counts["soon"],
                "warning",
                "/cheques?due=soon",
                ("cheques", "view"),
                "جهّز التحصيل أو السداد قبل تاريخ الاستحقاق.",
            )
        )

    # 2) فواتير بيع متأخرة (لم تُسدد بالكامل).
    if permitted(("retail", "view")):
        overdue_sales = _overdue_invoice_count(
            SalesInvoice,
            ReceiptAllocation,
            company,
            branch,
            today,
            payment_status={"receipt__status": "POSTED"},
        )
        cards.append(
            _card(
                "sales_invoices_overdue",
                "فواتير عملاء متأخرة",
                overdue_sales,
                "danger",
                "/retail/invoices?due=overdue",
                ("retail", "view"),
                "فواتير مرحّلة تجاوزت الاستحقاق وما زال عليها متبقٍّ.",
            )
        )

    # 3) فواتير شراء متأخرة (لم تُسدد بالكامل).
    if permitted(("purchasing", "view")):
        overdue_purchases = _overdue_invoice_count(
            PurchaseInvoice,
            PaymentAllocation,
            company,
            branch,
            today,
            payment_status={"payment__status": "POSTED"},
        )
        cards.append(
            _card(
                "purchase_invoices_overdue",
                "فواتير موردين متأخرة",
                overdue_purchases,
                "danger",
                "/purchasing/invoices?due=overdue",
                ("purchasing", "view"),
                "فواتير شراء مرحّلة تجاوزت الاستحقاق وما زال عليها متبقٍّ.",
            )
        )

    # 4) المخزون: تحت حد الطلب، وأصناف بلا حركة ٩٠ يومًا (استعلام لكل بطاقة).
    if permitted(("retail", "view")):
        from django.db.models import DecimalField, Exists, F, OuterRef
        from django.db.models.functions import Coalesce

        money = DecimalField(max_digits=18, decimal_places=3)
        products = Product.objects.filter(company=company, is_service=False)
        low_stock = (
            products.filter(reorder_level__gt=0)
            .annotate(qty=Coalesce(_stock_quantity(company, branch), 0, output_field=money))
            .filter(qty__lt=F("reorder_level"))
            .count()
        )
        cutoff = today - datetime.timedelta(days=SLOW_MOVEMENT_DAYS)
        movements = StockMovement.objects.filter(company=company, product=OuterRef("pk"), movement_date__gte=cutoff)
        if branch is not None:
            movements = movements.filter(branch=branch)
        slow = (
            products.annotate(qty=Coalesce(_stock_quantity(company, branch), 0, output_field=money))
            .filter(qty__gt=0)
            .annotate(has_recent=Exists(movements))
            .filter(has_recent=False)
            .count()
        )
        cards.append(
            _card(
                "low_stock",
                "أصناف تحت حد الطلب",
                low_stock,
                "warning",
                "/retail/stock?low_stock=1",
                ("retail", "view"),
                "الكمية الحالية أقل من حد إعادة الطلب.",
            )
        )
        cards.append(
            _card(
                "slow_moving_stock",
                f"أصناف بلا حركة {SLOW_MOVEMENT_DAYS} يومًا",
                slow,
                "warning",
                "/retail/stock?slow=90",
                ("retail", "view"),
                "لها رصيد ولم تتحرك منذ ٩٠ يومًا — راجع الشراء والتسعير.",
            )
        )

    # 5) النسخ الاحتياطي: مفيش نسخة خالص، أو آخر نسخة أقدم من ٧ أيام.
    if permitted(("backup", "view")):
        from django.db.models import Max

        last = CompanyBackup.objects.filter(company=company, status=CompanyBackup.STATUS_OK).aggregate(
            last=Max("created_at")
        )["last"]
        if last is None:
            cards.append(
                _card(
                    "backup_missing",
                    "مفيش نسخة احتياطية",
                    1,
                    "danger",
                    "/backup",
                    ("backup", "view"),
                    "لم تُنشأ نسخة احتياطية لهذه الشركة بعد.",
                )
            )
        else:
            age_days = (timezone.now() - last).days
            if age_days > BACKUP_STALE_DAYS:
                cards.append(
                    _card(
                        "backup_stale",
                        "نسخة احتياطية قديمة",
                        1,
                        "warning",
                        "/backup",
                        ("backup", "view"),
                        f"آخر نسخة ناجحة منذ {age_days} يومًا (الحد {BACKUP_STALE_DAYS} أيام).",
                    )
                )

    # بلا تنبيه صفري، وخطر قبل تحذير، ثم الأكبر عددًا أولًا.
    cards = [c for c in cards if c["count"] > 0]
    order = {"danger": 0, "warning": 1, "info": 2}
    cards.sort(key=lambda c: (order[c["severity"]], -c["count"], c["key"]))
    return {
        "as_of": str(today),
        "total": len(cards),
        "counts": {
            "danger": sum(1 for c in cards if c["severity"] == "danger"),
            "warning": sum(1 for c in cards if c["severity"] == "warning"),
        },
        "cards": cards,
    }
