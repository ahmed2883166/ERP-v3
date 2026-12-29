"""لوحة الاستحقاقات — كل ما يستحق خلال ٣٠ يومًا في قائمة واحدة.

يفتح المستخدم البرنامج فيرى «اللي جاي» مقسّمًا بالاستحقاق: متأخر · النهاردة ·
الأسبوع · الشهر. تُحسب عند القراءة من المستندات القائمة فقط، بلا جدول جديد
وبلا نسخة ثانية من أي رقم:

  * شيك وارد/صادر لم يُحصَّل بعد (المتبقي = قيمة الورقة − المحصَّل منها).
  * قسط عربية لم يُسدد (من ``cartrade.services.due_installments`` نفسه).
  * قسط مصروف مستحق (المتبقي من توزيعات الدفعات المرحّلة).
  * التزام نقدي مجدول لم يُسدد.
  * عهدة مفتوحة (تُسوَّى خلال ٣٠ يومًا من صرفها — نفس حد التنبيه).
  * إقرار ضريبي لم يُقدَّم (من التقويم الضريبي، المصدر الوحيد للمواعيد).
  * مستند سداد تأمينات لم يُسدد (يستحق في ١٥ من الشهر التالي لفترته).

**لا تدخل فواتير البيع والشراء هنا:** الشيك المسحوب على الفاتورة مستند قائم
مستقل، فجمع الاثنين في إجمالي واحد يعدّ المبلغ نفسه مرتين. الفواتير
المتأخرة لها بطاقاتها في اللوحة (`dashboard_alert_cards`) وتقارير الأعمار.

كل صف يحمل رابطه: المستند نفسه حيث وُجد له مسار مستند (`/documents/<type>/<id>`)،
وإلا شاشة الموديول الذي يفتح منه.
"""

import datetime
from decimal import ROUND_HALF_UP, Decimal

from django.db.models import Q

from core.clock import today as clock_today
from core.dates_ar import fmt_date_ar

# أفق اللوحة: كل ما يستحق خلال ٣٠ يومًا (شهر) من اليوم.
HORIZON_DAYS = 30
# آخر يوم في «الأسبوع» — بعده يدخل الشهر.
WEEK_DAYS = 7
# العهدة تُسوَّى خلال ٣٠ يومًا من صرفها (نفس حد «عهدة متأخرة» في collect_alerts).
CUSTODY_SETTLE_DAYS = 30
# مستند سداد التأمينات يستحق يوم ١٥ من الشهر التالي لفترته.
INSURANCE_DUE_DAY = 15

BUCKETS = (
    ("overdue", "متأخر"),
    ("today", "النهاردة"),
    ("week", "الأسبوع"),
    ("month", "الشهر"),
)
BUCKET_KEYS = tuple(key for key, _ in BUCKETS)

CENT = Decimal("0.01")

# حالات إقرار القيمة المضافة التي تعني «قُدِّم» بلا التباس: لا تُعرض
# كموعد تقديم ناقص، بل بتسميتها الحقيقية (مسدد/مسوّى مقابل رصيد/مسترد).
FILED_VAT_STATUSES = frozenset({"SUBMITTED", "SETTLED", "OFFSET", "REFUND"})


def _money(value) -> Decimal:
    return Decimal(value or 0).quantize(CENT, rounding=ROUND_HALF_UP)


def _sum_amounts(rows) -> Decimal:
    """إجمالي المبالغ المعروفة فقط (صفوف «موعد بلا مبلغ» لا تُحسب صفرًا صامتًا)."""
    return sum((Decimal(row["amount"]) for row in rows if row["amount"] is not None), Decimal("0"))


def _bucket_of(due_date, today):
    """المجموعة التي يقع فيها تاريخ الاستحقاق، أو None خارج الأفق."""
    if due_date < today:
        return "overdue"
    if due_date == today:
        return "today"
    if due_date <= today + datetime.timedelta(days=WEEK_DAYS):
        return "week"
    if due_date <= today + datetime.timedelta(days=HORIZON_DAYS):
        return "month"
    return None


def _row(kind, kind_label, title, detail, amount, due_date, today, link, direction=""):
    # amount = None يعني «موعد بلا مبلغ» (إقرار ضريبي لم يُحسب صافيه بعد)
    # — الواجهة تعرضه «—» ولا يدخل في إجمالي أي مجموعة.
    return {
        "kind": kind,
        "kind_label": kind_label,
        "title": title,
        "detail": detail,
        "amount": None if amount is None else str(_money(amount)),
        "due_date": str(due_date),
        "due_date_ar": fmt_date_ar(due_date),
        "days": (due_date - today).days,
        "direction": direction,
        "link": link,
    }


def _insurance_due_date(period_end):
    """استحقاق مستند التأمينات: ١٥ من الشهر التالي لآخر يوم في الفترة."""
    year, month = (period_end.year + 1, 1) if period_end.month == 12 else (period_end.year, period_end.month + 1)
    return datetime.date(year, month, INSURANCE_DUE_DAY)


def _sum_subquery(queryset, *, group_field, sum_expression):
    """تعبير فرعي: مجموع محسوب على صفوف الابن في استعلام الأب نفسه.

    يُستخدم في اللوحة بدل خصائص «المتبقي» التي تضرب استعلامًا لكل صف —
    اللوحة تُفتح مع كل تحميل للرئيسية، فعدد الاستعلامات يجب أن يبقى ثابتًا
    مهما كبر عدد المستندات. القاعدة نفسها (ما يُحسب وما يُستثنى) تبقى في
    الموديول، وهناك اختبار يطابق الناتج مع الخاصية نفسها.
    """
    from django.db.models import DecimalField, OuterRef, Subquery, Sum
    from django.db.models.functions import Coalesce

    money = DecimalField(max_digits=18, decimal_places=2)
    rows = queryset.filter(**{group_field: OuterRef("pk")}).values(group_field).annotate(total=Sum(sum_expression))
    return Coalesce(Subquery(rows.values("total"), output_field=money), 0, output_field=money)


def _branch_scope(branch):
    """نطاق الفرع للمستندات: فرع الطلب أو المستندات القديمة بلا فرع."""
    if branch is None:
        return Q()
    return Q(branch=branch) | Q(branch__isnull=True)


# ---------------------------------------------------------------------------
# مصادر الصفوف — كل مصدر يستعلم مرة واحدة في نطاق الأفق فقط
# ---------------------------------------------------------------------------
def _cheque_rows(company, branch, today, horizon):
    from cheques.models import Cheque

    cheques = (
        Cheque.objects.filter(
            _branch_scope(branch),
            company=company,
            status__in=(
                Cheque.Status.PENDING,
                Cheque.Status.UNDER_COLLECTION,
                Cheque.Status.DUE,
                Cheque.Status.PARTIAL,
            ),
            due_date__lte=horizon,
        )
        .select_related("customer", "supplier")
        .order_by("due_date", "id")
    )
    rows = []
    for cheque in cheques:
        remaining = _money(Decimal(cheque.amount) - Decimal(cheque.collected_amount or 0))
        if remaining <= 0:
            continue
        issued = cheque.kind == Cheque.Kind.ISSUED
        if issued and cheque.supplier_id:
            party = cheque.supplier.name
        elif cheque.customer_id:
            party = cheque.customer.name
        else:
            party = "بدون طرف"
        detail = f"{cheque.get_status_display()} · {cheque.bank_name}"
        if cheque.collected_amount:
            detail += f" · محصَّل {fmt_date_ar(cheque.due_date)} من {cheque.amount}"
        rows.append(
            _row(
                "cheque_issued" if issued else "cheque_received",
                "شيك صادر" if issued else "شيك وارد",
                f"شيك {cheque.cheque_number} — {party}",
                detail,
                remaining,
                cheque.due_date,
                today,
                f"/documents/cheque/{cheque.pk}",
                "out" if issued else "in",
            )
        )
    return rows


def _installment_rows(company, branch, today):
    """أقساط العربيات — القاعدة كلها في خدمة الموديول، لا نسخة ثانية هنا."""
    from cartrade.services import due_installments

    data = due_installments(company, today, days=HORIZON_DAYS, branch=branch)
    rows = []
    for item in data["rows"]:
        due = datetime.date.fromisoformat(item["due_date"])
        link = f"/documents/sales_invoice/{item['invoice_id']}" if item["invoice_id"] else "/cartrade/installments"
        rows.append(
            _row(
                "vehicle_installment",
                "قسط عربية",
                f"قسط {item['sequence']} — {item['customer_name']}",
                f"جدول {item['plan_number']} · فاتورة {item['invoice_number']}",
                item["remaining"],
                due,
                today,
                link,
                "in",
            )
        )
    return rows


def _accrual_installment_rows(company, branch, today, horizon):
    from accruals.models import Accrual, AccrualInstallment

    from accruals.models import AccrualPayment, AccrualPaymentAllocation

    scope = Q(accrual__branch=branch) | Q(accrual__branch__isnull=True) if branch is not None else Q()
    paid = _sum_subquery(
        AccrualPaymentAllocation.objects.filter(payment__status=AccrualPayment.Status.POSTED),
        group_field="installment_id",
        sum_expression="amount",
    )
    installments = (
        AccrualInstallment.objects.filter(
            scope,
            company=company,
            accrual__status__in=(Accrual.Status.OPEN, Accrual.Status.PARTIALLY_PAID),
            due_date__lte=horizon,
        )
        .select_related("accrual")
        .annotate(paid=paid)
        .order_by("due_date", "id")
    )
    rows = []
    for installment in installments:
        remaining = _money(Decimal(installment.amount) - Decimal(installment.paid))
        if remaining <= 0:
            continue
        rows.append(
            _row(
                "accrual_installment",
                "قسط مستحق",
                f"{installment.accrual.description} — قسط {installment.sequence}",
                f"من {installment.amount} · مصروف مستحق",
                remaining,
                installment.due_date,
                today,
                "/accruals",
                "out",
            )
        )
    return rows


def _commitment_rows(company, branch, today, horizon):
    from cash_commitments.models import CashCommitment

    from cash_commitments.models import CashCommitmentPayment

    paid = _sum_subquery(
        CashCommitmentPayment.objects.filter(status=CashCommitmentPayment.Status.POSTED),
        group_field="commitment_id",
        sum_expression="amount",
    )
    commitments = (
        CashCommitment.objects.filter(
            company=company,
            status__in=(CashCommitment.Status.OPEN, CashCommitment.Status.PARTIALLY_PAID),
            due_date__lte=horizon,
        )
        .select_related("currency")
        .annotate(paid=paid)
        .order_by("due_date", "id")
    )
    rows = []
    for commitment in commitments:
        remaining = _money((Decimal(commitment.amount) - Decimal(commitment.paid)) * commitment.exchange_rate)
        if remaining <= 0:
            continue
        detail = commitment.get_type_display()
        if commitment.currency_id and commitment.currency.code != company.currency.code:
            detail += f" · {Decimal(commitment.amount) - Decimal(commitment.paid)} {commitment.currency.code}"
        rows.append(
            _row(
                "cash_commitment",
                "التزام نقدي",
                commitment.title,
                detail,
                remaining,
                commitment.due_date,
                today,
                "/cash_commitments",
                "out",
            )
        )
    return rows


def _custody_rows(company, branch, today, horizon):
    from custody.models import Custody

    from django.db.models import F

    from custody.models import CustodySettlement

    covered = _sum_subquery(
        CustodySettlement.objects.filter(status=CustodySettlement.Status.POSTED),
        group_field="custody_id",
        sum_expression=F("covered_expense") + F("returned_amount") + F("shortage_amount"),
    )
    custodies = (
        Custody.objects.filter(
            company=company,
            status__in=(Custody.Status.OPEN, Custody.Status.PARTIALLY_SETTLED),
        )
        .select_related("employee")
        .annotate(covered=covered)
    )
    if branch is not None:
        custodies = custodies.filter(employee__branch=branch)
    rows = []
    for custody in custodies:
        remaining = _money(Decimal(custody.amount) - Decimal(custody.covered))
        if remaining <= 0:
            continue
        due = custody.issue_date + datetime.timedelta(days=CUSTODY_SETTLE_DAYS)
        if due > horizon:
            continue
        age = (today - custody.issue_date).days
        rows.append(
            _row(
                "custody",
                "عهدة",
                f"عهدة — {custody.employee.full_name_ar}",
                f"مصروفة {fmt_date_ar(custody.issue_date)} (منذ {age} يومًا) — تُسوَّى خلال "
                f"{CUSTODY_SETTLE_DAYS} يومًا من الصرف · {custody.purpose}",
                remaining,
                due,
                today,
                "/custody",
                "in",
            )
        )
    return rows


def _tax_rows(company, branch, today, horizon):
    """الإقرارات غير المقدَّمة — المواعيد من التقويم الضريبي وحده.

    المبلغ يظهر حين يكون لإقرار القيمة المضافة عن الفترة مستند قائم
    (الصافي ناقص المسدَّد منه)؛ وإلا فالصف موعد تقديم بلا مبلغ.
    """
    from alerts.services import tax_due_periods
    from tax.models import VatReturn
    from tax.services import vat_settled_totals

    periods = tax_due_periods(company, today)["periods"]
    due_periods = [p for p in periods if datetime.date.fromisoformat(p["due_date"]) <= horizon]
    if not due_periods:
        return []
    # كل الإقرارات — بما فيها المسترد (REFUND): استثناؤه كان يجعل فترة
    # لها إقرار استرداد تظهر «لم يُقدَّم بعد»، وهي مقدَّمة فعلًا.
    returns = {
        vat_return.period_key: vat_return
        for vat_return in VatReturn.objects.filter(
            company=company,
            period_key__in=[p["period_key"] for p in due_periods],
        )
    }
    # المسدد لكل إقرار في استعلام واحد (لا استعلام لكل فترة).
    settled = vat_settled_totals([r for r in returns.values() if Decimal(r.net_payable) > 0])
    rows = []
    for period in due_periods:
        due = datetime.date.fromisoformat(period["due_date"])
        vat_return = returns.get(period["period_key"])
        amount = None
        link = "/alerts"
        detail = "لم يُقدَّم بعد — الموعد من التقويم الضريبي"
        if vat_return is not None:
            link = f"/documents/vat_return/{vat_return.pk}"
            outstanding = Decimal("0")
            if Decimal(vat_return.net_payable) > 0:
                outstanding = _money(Decimal(vat_return.net_payable) - settled.get(vat_return.pk, Decimal("0")))
            if outstanding > 0:
                # متبقٍّ عليه سداد (مقدَّم أو مسودة): المبلغ هو الخبر، وتسميته
                # تبقى اسم حالته الحقيقية.
                amount = outstanding
                detail = f"صافي الإقرار {vat_return.net_payable} · {vat_return.get_status_display()}"
            elif vat_return.status == VatReturn.Status.SUBMITTED:
                # «مقدَّم» وحدها: اسم الحالة نفسها، فتسميتها بعدها تكرار.
                detail = "مُقدَّم"
            elif vat_return.status in FILED_VAT_STATUSES:
                # قُدِّم فعلًا ولا متبقٍّ عليه (مسدد/مسوّى/مسترد): لا موعد
                # تقديم عليه — يظهر باسم حالته لا «لم يُقدَّم بعد».
                detail = f"مُقدَّم — {vat_return.get_status_display()}"
        rows.append(
            _row(
                "tax_filing",
                "إقرار ضريبي",
                f"إقرار ضريبي — {period['label_ar']}",
                detail,
                amount,
                due,
                today,
                link,
                "out",
            )
        )
    return rows


def _insurance_rows(company, today, horizon):
    """مستندات سداد التأمينات المفتوحة (الشركة كلها — المستند بلا فرع)."""
    from alerts.services import period_label
    from hr.models import InsuranceSettlement

    settlements = (
        InsuranceSettlement.objects.filter(company=company)
        .exclude(status__in=(InsuranceSettlement.Status.PAID, InsuranceSettlement.Status.CANCELLED))
        .select_related("authority")
        .order_by("period_end", "id")
    )
    rows = []
    for settlement in settlements:
        remaining = _money(settlement.remaining_amount)
        if remaining <= 0:
            continue
        due = _insurance_due_date(settlement.period_end)
        if due > horizon:
            continue
        detail = f"{settlement.authority.name} · {settlement.get_status_display()}"
        if settlement.amount_paid:
            detail += f" · مسدَّد {settlement.amount_paid} من {settlement.total_amount}"
        rows.append(
            _row(
                "insurance_settlement",
                "تأمينات",
                f"تأمينات {period_label(settlement.period_key)}",
                detail,
                remaining,
                due,
                today,
                "/hr/insurance-settlements",
                "out",
            )
        )
    return rows


# ---------------------------------------------------------------------------
# التجميع
# ---------------------------------------------------------------------------
def due_board(company, branch=None, today=None, allowed=None):
    """لوحة الاستحقاقات للشركة في نطاق الفرع النشط.

    allowed: دالة (module, action) -> bool — مصدر بلا صلاحية شاشته لا يظهر
    أصلًا، ولو كان عليه مبالغ. None يعني بلا تصفية (اختبارات/استخدام داخلي).

    branch: الفرع النشط؛ None تعني كل فروع الشركة، ولا تُمرَّر إلا لمن يملك
    «كل الفروع» (branch_from_request يرفض غيره).
    """
    from modules.services import is_module_active

    today = today or clock_today()
    horizon = today + datetime.timedelta(days=HORIZON_DAYS)

    def permitted(module, action="view"):
        return allowed is None or allowed(module, action)

    rows = []
    if permitted("cheques"):
        rows += _cheque_rows(company, branch, today, horizon)
    if permitted("cartrade") and is_module_active(company, "cartrade"):
        rows += _installment_rows(company, branch, today)
    if permitted("accruals"):
        rows += _accrual_installment_rows(company, branch, today, horizon)
    if permitted("cash_commitments"):
        rows += _commitment_rows(company, branch, today, horizon)
    if permitted("custody"):
        rows += _custody_rows(company, branch, today, horizon)
    if permitted("tax"):
        rows += _tax_rows(company, branch, today, horizon)
    if permitted("hr"):
        rows += _insurance_rows(company, today, horizon)

    buckets = {key: [] for key in BUCKET_KEYS}
    for row in rows:
        bucket = _bucket_of(datetime.date.fromisoformat(row["due_date"]), today)
        if bucket is not None:
            buckets[bucket].append(row)

    out = []
    for key, label in BUCKETS:
        items = sorted(buckets[key], key=lambda r: (r["due_date"], r["kind"], r["title"]))
        out.append(
            {
                "key": key,
                "label": label,
                "count": len(items),
                "amount": str(_money(_sum_amounts(items))),
                "rows": items,
            }
        )
    total_amount = _money(_sum_amounts(rows))
    return {
        "as_of": str(today),
        "horizon_days": HORIZON_DAYS,
        "total": {"count": len(rows), "amount": str(total_amount)},
        "buckets": out,
    }
