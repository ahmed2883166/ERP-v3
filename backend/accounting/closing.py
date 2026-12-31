"""قيود إقفال السنة المالية.

قيد الإقفال السنوي: في نهاية السنة المالية يُرحَّل قيد واحد متوازن يصفّر
كل حسابات الإيرادات (4xxx) والمصروفات (5xxx/6xxx) ذات الرصيد غير الصفري
في الأرباح المرحلة (حساب 3200). حسابات الميزانية (الأصول والخصوم وحقوق
الملكية) لا تُقفل — أرصدتها ترحّل تلقائيًا للسنة التالية لأنها أرصدة تراكمية.

اتفاق الأرصدة: تُستخدم effective_journal_lines (مرحّل + معكوس يلغيه قيد
العكس)، فالمحصلة صفر لقيد معكوس — لا يُستخدم أبدًا فلتر POSTED فقط.
"""

from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP

from django.db import transaction
from django.db.models import F, Max, Q, Sum
from django.db.models.functions import Coalesce

from audit.services import log_action
from core.clock import today as clock_today, local_date
from core.confirmations import coerce_confirm_flag

from .models import ChartOfAccount, JournalEntry, JournalLine
from .services import (
    effective_journal_lines,
    get_or_create_account,
    post_journal,
    reverse_journal,
)

CENT = Decimal("0.01")
ZERO = Decimal("0")
RETAINED_EARNINGS_CODE = "3200"


def _pl_balances(company, fiscal_year):
    """أرصدة حسابات الإيراد/المصروف داخل السنة، موقَّعة في اتجاه طبيعة الحساب.

    يعيد list من dicts: {account, code, name, kind, balance, branch_id}
    حيث balance موجب دائمًا في اتجاه طبيعة الحساب (إيراد = دائن − مدين،
    مصروف = مدين − دائن)، و net = مجموع الإيرادات − مجموع المصروفات
    (الربح الصافي). الحسابات الصفرية تُستبعد.
    التجميع بحسب (الحساب، الفرع الفعلي للسطر) — فرع السطر أو فرع
    قيده — حتى تُنسب سطور قيد الإقفال والأرباح المرحلة لكل فرع،
    فيصفَّر P&L الفرع في ميزانه وميزانيته كما في الشركة كلها، لا أن
    يبقى إيراد الفرع ظاهرًا وأرباحه المرحلة صفرًا.
    """
    lines = effective_journal_lines(company).filter(
        entry__entry_date__gte=fiscal_year.start_date,
        entry__entry_date__lte=fiscal_year.end_date,
    )
    grouped = (
        lines.annotate(effective_branch_id=Coalesce(F("branch_id"), F("entry__branch_id")))
        .values("account__id", "account__code", "account__name_ar", "account__kind", "effective_branch_id")
        .annotate(debit=Sum("debit"), credit=Sum("credit"))
        .order_by("account__code", "effective_branch_id")
    )
    rows = []
    net = Decimal("0")
    for row in grouped:
        kind = row["account__kind"]
        if kind not in (ChartOfAccount.Kind.REVENUE, ChartOfAccount.Kind.EXPENSE):
            continue
        debit = row["debit"] or ZERO
        credit = row["credit"] or ZERO
        if kind == ChartOfAccount.Kind.REVENUE:
            balance = credit - debit
        else:
            balance = debit - credit
        if balance == 0:
            continue
        balance = balance.quantize(CENT, rounding=ROUND_HALF_UP)
        rows.append(
            {
                "account_id": row["account__id"],
                "code": row["account__code"],
                "name": row["account__name_ar"],
                "kind": kind,
                "balance": balance,
                "branch_id": row["effective_branch_id"],
            }
        )
        net += balance if kind == ChartOfAccount.Kind.REVENUE else -balance
    return rows, net.quantize(CENT, rounding=ROUND_HALF_UP)


def _closing_sides(row):
    """(مدين الحساب، دائن الحساب) لقيد إقفال صف P&L — بلا مبالغ سالبة.

    رصيد عكسي (إيراد مدين من تسويات، أو مصروف دائن من استردادات
    أكبر من المصروف) يُقفل بقلب الجانب: إيراد عكسي يُقفل دائنًا
    ومصروف عكسي يُقفل مدينًا، والطرف المقابل أرباح مرحلة بالجانب
    المعاكس دائمًا. تمرير المبلغ السالب كما هو كان يجعل post_journal
    يرفض الإقفال كله.
    """
    amount = abs(row["balance"])
    account_debit = (row["kind"] == ChartOfAccount.Kind.REVENUE) == (row["balance"] > 0)
    if account_debit:
        return amount, ZERO
    return ZERO, amount


def _closing_line_specs(rows):
    """سطور قيد الإقفال كما ستُرحَّل بالحرف — مصدر واحد للمعاينة والتنفيذ.

    لكل صف P&L: سطر بعكس رصيده على فرعه الفعلي (`branch_id`)، ثم سطر
    أرباح مرحلة (3200) **لكل فرع** بصافي فرعه في اتجاه واحد (مدين
    للخسارة، دائن للربح). التجميع لكل فرع ضروري لأن صفوف P&L مجموعة
    بحسب (الحساب، الفرع): سطر أرباح مرحلة واحد بلا فرع كان يجعل المعاينة
    تخالف القيد الفعلي في التوزيع على الفروع، والإجمالي يتوازن في
    الحالتين فيمرّ الخلل بلا ملاحظة.

    يعيد list من dicts: code, name, kind, branch_id, debit, credit,
    balancing (True لسطر الأرباح المرحلة فقط).
    """
    specs = []
    retained_by_branch = {}
    for row in rows:
        debit, credit = _closing_sides(row)
        specs.append(
            {
                "code": row["code"],
                "name": row["name"],
                "kind": row["kind"],
                "branch_id": row["branch_id"],
                "debit": debit,
                "credit": credit,
                "balancing": False,
            }
        )
        bucket = retained_by_branch.setdefault(row["branch_id"], [ZERO, ZERO])
        bucket[0] += Decimal(credit)
        bucket[1] += Decimal(debit)
    for branch_id, (debit_total, credit_total) in retained_by_branch.items():
        branch_net = debit_total - credit_total
        if branch_net == 0:
            continue
        specs.append(
            {
                "code": RETAINED_EARNINGS_CODE,
                "name": "الأرباح المرحلة",
                "kind": "equity",
                "branch_id": branch_id,
                "debit": branch_net if branch_net > 0 else ZERO,
                "credit": -branch_net if branch_net < 0 else ZERO,
                "balancing": True,
            }
        )
    return specs


# سمات المبلغ على صفوف الموانع — أول سمة موجودة هي مبلغ الصف.
# المانع قد يكون صف مستند (فاتورة/مسودة/شيك) أو dict (إهلاك، إجازات).
_AMOUNT_ATTRS = ("board_total", "total", "net_total", "total_amount", "amount", "client_price", "net_amount")


def _row_amount(row):
    """مبلغ صف المانع كـDecimal، أو None إن كان الصف بلا مبلغ.

    بعض الموانع بطبيعتها بلا مبلغ (جلسة جرد مفتوحة، شهر بلا مرتبات،
    تعذّر حساب إهلاك) — تُعرض بشرطة في شاشة «قبل ما تقفل السنة» ولا
    تُحسب صفرًا يوهم أنها بمبلغ صفر.
    """
    if isinstance(row, dict):
        for key in ("board_total", "amount", "total", "total_amount"):
            value = row.get(key)
            if value is None:
                continue
            try:
                return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)
            except (ArithmeticError, ValueError):
                return None
        return None
    for attr in _AMOUNT_ATTRS:
        value = getattr(row, attr, None)
        if value is None or callable(value):
            continue
        try:
            return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)
        except (ArithmeticError, TypeError, ValueError):
            continue
    return None


def _rows_amount(rows):
    """(إجمالي مبالغ الصفوف كنص أو None، عدد الصفوف التي لها مبلغ)."""
    amounts = [amount for amount in (_row_amount(row) for row in rows) if amount is not None]
    if not amounts:
        return None, 0
    return str(sum(amounts, ZERO).quantize(CENT, rounding=ROUND_HALF_UP)), len(amounts)


def _as_list(value):
    """قائمة من قيمة قد تكون نصًا واحدًا: نص ⇒ عنصر واحد لا حروفه."""
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    return [str(item) for item in value]


def pre_close_check(
    company,
    fiscal_year,
    confirmed_no_payroll_months=None,
    confirmed_leave_provision_unposted=False,
    confirmed_logistics_waybills_open=False,
    confirmed_logistics_insurance_draft=False,
    confirmed_bank_reconciliation_unreconciled=False,
):
    """قائمة موانع الإقفال: كل مستند غير مرحّل/غير معتمد داخل السنة.

    الإقفال ليس تلقائيًا — لا يُغلق عام وفيه عمل معلّق قد يرحّل قيد
    إيراد/مصروف في السنة بعد إقفالها. كل مانع: نوعه، وعنوانه بالعربية،
    ومسار شاشته في الواجهة، وعناصره (رقم المستند + تاريخه + مبلغه).
    فاتورة مرفوضة ليست مانعًا: لا تُرحَّل إلا بعد إعادة إرسالها،
    وعندها تعود بانتظار الاعتماد فتمنع الإقفال من جديد؛ وحارس الفترة
    المقفلة يمنع أصلًا أي ترحيل بتاريخ داخل سنة مقفلة.
    والإهلاك المستحق حتى نهاية السنة ولم يُرحَّل مانع أيضًا: إقفال
    السنة قبله يجعل ترحيله بعدها مرفوضًا في الفترة المقفلة فيقلّ
    المصروف ويزيد الربح عن حقيقته — يُشغَّل الإهلاك الشهري أولًا.
    وكذلك أقساط استهلاك المصروفات المقدمة المستحقة حتى نهاية السنة
    ولم تُرحَّل: إقفال السنة قبلها يبقي المصروف أقل والأصل المقدم
    أعلى من حقيقتهما ويضخّم الربح — تُرحَّل الأقساط أولًا.
    """
    start, end = fiscal_year.start_date, fiscal_year.end_date
    blockers = []

    def _block(kind, title, path, rows, label_fn, hint=""):
        if not rows:
            return
        amount, amount_rows = _rows_amount(rows)
        blockers.append(
            {
                "kind": kind,
                "title": title,
                "path": path,
                "count": len(rows),
                # مبلغ المانع: مجموع مبالغ صفوفه، وNone إن كانت صفوفه بلا
                # مبالغ (جلسة جرد، شهر بلا مرتبات). تعرضه شاشة «قبل ما
                # تقفل السنة» بجانب العدد، ولا يُحسب هنا أي رقم جديد.
                "amount": amount,
                "amount_rows": amount_rows,
                "items": [label_fn(r) for r in rows[:10]],
                # hint: ما يفعله العميل بالضبط لهذا المانع — المانع بلا حل
                # مكتوب يترك المستخدم أمام «لا يمكن الإقفال» بلا مخرج.
                "hint": hint,
            }
        )

    drafts = list(
        JournalEntry.objects.filter(
            company=company,
            status=JournalEntry.Status.DRAFT,
            entry_date__gte=start,
            entry_date__lte=end,
        )
        # مبلغ القيد المسودة = مجموع مدين سطوره (يساوي الدائن للقيد المتوازن).
        # يُحسب في الاستعلام الواحد بدل استعلام لكل قيد في الشاشة.
        .annotate(board_total=Coalesce(Sum("lines__debit"), ZERO))
        .order_by("entry_date", "id")
    )
    _block(
        "draft_journals",
        "قيود مسودة غير مرحّلة",
        "/accounting/journals",
        drafts,
        lambda e: {
            "label": e.display_number,
            "date": str(e.entry_date),
            "detail": e.description or "",
        },
    )

    from retail.models import SalesInvoice, SalesReturn
    from purchasing.models import PurchaseInvoice, PurchaseReturn
    from hr.models import PayrollCycle
    from medical.models import LabOrder, Visit, VisitInvoice
    from contracting.models import ProgressBilling
    from accruals.services import due_prepayment_amortization
    from assets.services import due_depreciation

    pending = list(
        SalesInvoice.objects.filter(
            company=company,
            status__in=[
                SalesInvoice.Status.DRAFT,
                SalesInvoice.Status.PENDING_APPROVAL,
                SalesInvoice.Status.APPROVED,
            ],
            invoice_date__gte=start,
            invoice_date__lte=end,
        ).order_by("invoice_date", "id")
    )
    _block(
        "sales_invoices",
        "فواتير مبيعات غير مرحّلة (مسودة أو بانتظار الاعتماد أو معتمدة)",
        "/retail/invoices",
        pending,
        lambda i: {
            "label": i.number,
            "date": str(i.invoice_date),
            "detail": f"{i.customer.name if i.customer else ''} — {i.total}",
        },
    )

    pinv = list(
        PurchaseInvoice.objects.filter(
            company=company,
            status=PurchaseInvoice.Status.DRAFT,
            invoice_date__gte=start,
            invoice_date__lte=end,
        ).order_by("invoice_date", "id")
    )
    _block(
        "purchase_invoices",
        "فواتير شراء مسودة غير مرحّلة",
        "/purchasing/invoices",
        pinv,
        lambda i: {
            "label": i.number,
            "date": str(i.invoice_date),
            "detail": f"{i.supplier.name if i.supplier else ''} — {i.total}",
        },
        hint=(
            "افتح الفاتورة من «المشتريات ← فواتير الشراء» واعمل لها ترحيل، أو احذفها من صفحة الفاتورة "
            "لو مش هتترحّل — المسودة المتروكة تمنع إقفال السنة."
        ),
    )

    sret = list(
        SalesReturn.objects.filter(
            company=company,
            status=SalesReturn.Status.DRAFT,
            return_date__gte=start,
            return_date__lte=end,
        ).order_by("return_date", "id")
    )
    _block(
        "sales_returns",
        "مرتجعات مبيعات مسودة غير مرحّلة",
        "/retail/returns",
        sret,
        lambda r: {
            "label": r.number,
            "date": str(r.return_date),
            "detail": f"{r.customer.name if r.customer else ''} — {r.total}",
        },
    )

    pret = list(
        PurchaseReturn.objects.filter(
            company=company,
            status=PurchaseReturn.Status.DRAFT,
            return_date__gte=start,
            return_date__lte=end,
        ).order_by("return_date", "id")
    )
    _block(
        "purchase_returns",
        "مرتجعات مشتريات مسودة غير مرحّلة",
        "/purchasing/returns",
        pret,
        lambda r: {
            "label": r.number,
            "date": str(r.return_date),
            "detail": f"{r.supplier.name if r.supplier else ''} — {r.total}",
        },
    )

    cycles = list(
        PayrollCycle.objects.filter(
            company=company,
            status__in=[
                PayrollCycle.Status.DRAFT,
                PayrollCycle.Status.CALCULATED,
                PayrollCycle.Status.REVIEW,
                PayrollCycle.Status.APPROVED,
            ],
            # تداخل لا احتواء: دورة 15 ديسمبر–15 يناير تمس السنة
            # المنتهية 31 ديسمبر وإن انتهت في السنة التالية.
            period_start__lte=end,
            period_end__gte=start,
        ).order_by("period_start", "id")
    )
    _block(
        "payroll_cycles",
        "دورات مرتبات غير مرحّلة",
        "/hr/payroll",
        cycles,
        lambda c: {
            "label": f"دورة {c.period_start} — {c.period_end}",
            "date": str(c.period_end),
            "detail": c.get_status_display(),
        },
    )

    # HR-18: شهر داخل السنة وعليه موظفون بلا دورة مرتبات أصلًا. المانع
    # السابق يمسك الدورات القائمة غير المرحّلة؛ أما الشهر الذي لم تُنشأ
    # له دورة فليس له صف، فتُقفل السنة ومرتب شهر كامل بلا مصروف ولا
    # التزام — ثم يُكتشف بعد الإقفال فيُسجَّل في سنة غلط أو يُنسى.
    from hr.models import Employee

    covered_cycles = list(
        PayrollCycle.objects.filter(company=company, period_start__lte=end, period_end__gte=start).values_list(
            "period_start", "period_end"
        )
    )
    confirmed_months = set(_as_list(confirmed_no_payroll_months))
    # إجازات-٦: التغطية بأيام الخدمة المغطاة فعلًا لا بأي تداخل —
    # دورة يوم واحد كانت «تغطي» شهرين. الشهر مغطى إن غطّى اتحاد
    # فترات الدورات كل يوم فيه موظف واحد على الأقل في الخدمة.
    service_spans = [
        (hire, min(day for day in (termination, pension) if day) if (termination or pension) else None)
        for hire, termination, pension in Employee.objects.filter(company=company, hire_date__lte=end)
        .filter(Q(termination_date__isnull=True) | Q(termination_date__gte=start))
        .values_list("hire_date", "termination_date", "pension_date")
    ]

    def _uncovered_service_days(window_start, window_end):
        """(أيام خدمة بلا دورة، عدد الموظفين في الخدمة) داخل النافذة."""
        service_days = set()
        employees = 0
        for hire, exit_day in service_spans:
            span_start = max(hire, window_start)
            span_end = min(exit_day or window_end, window_end)
            if span_start > span_end:
                continue
            employees += 1
            day = span_start
            while day <= span_end:
                service_days.add(day)
                day += timedelta(days=1)
        if not service_days:
            return 0, 0
        covered = set()
        for period_start, period_end in covered_cycles:
            day = max(period_start, window_start)
            last = min(period_end, window_end)
            while day <= last:
                covered.add(day)
                day += timedelta(days=1)
        return len(service_days - covered), employees

    missing_months = []
    month_cursor = date(start.year, start.month, 1)
    while month_cursor <= end:
        if month_cursor.month == 12:
            month_end = date(month_cursor.year + 1, 1, 1) - timedelta(days=1)
        else:
            month_end = date(month_cursor.year, month_cursor.month + 1, 1) - timedelta(days=1)
        window_start = max(month_cursor, start)
        window_end = min(month_end, end)
        uncovered_days, employees = _uncovered_service_days(window_start, window_end)
        if uncovered_days:
            label = f"{window_start.year}-{window_start.month:02d}"
            # تجاوز صريح مسجَّل: الشهر مؤكَّد ألّا مرتبات له على النظام.
            # (لا `continue`: تقدُّم المؤشر في آخر الحلقة كان بيتخطّاه.)
            if label not in confirmed_months:
                missing_months.append(
                    {
                        "month": label,
                        "date": window_start,
                        "employees": employees,
                        "uncovered_days": uncovered_days,
                    }
                )
        month_cursor = date(month_cursor.year + (month_cursor.month == 12), month_cursor.month % 12 + 1, 1)
    _block(
        "payroll_months_missing",
        "أشهر بلا دورة مرتبات",
        "/hr/payroll",
        missing_months,
        lambda row: {
            "label": row["month"],
            "date": str(row["date"]),
            "detail": (
                f"عليه {row['employees']} موظف و{row['uncovered_days']} يوم خدمة بلا دورة مرتبات تغطيه "
                "— لو مرتباته مش على النظام، أكّد التجاوز"
            ),
        },
        hint=(
            "أنشئ دورة الشهر واحتسبها واعتمدها ورحّلها قبل إقفال السنة، أو صحّح تواريخ "
            "التعيين/انتهاء الخدمة إن كان الشهر بلا موظفين فعلًا."
        ),
    )

    # M3 (دفعة ٣): مسودة فاتورة زيارة ديسمبر مؤرخة يناير التالي كانت
    # تهرب من المانعين معًا (المسودات بتاريخ الفاتورة، والزيارات تستبعد
    # من لها مسودة) فتُقفل السنة بإيراد ناقص صامتًا. المانع الآن بتاريخ
    # الزيارة أو تاريخ الفاتورة أيهما داخل السنة.
    visits = list(
        VisitInvoice.objects.filter(
            company=company,
            status=VisitInvoice.Status.DRAFT,
        )
        .filter(
            Q(invoice_date__gte=start, invoice_date__lte=end)
            | Q(visit__visit_date__gte=start, visit__visit_date__lte=end)
        )
        .select_related("visit")
        .distinct()
        .order_by("invoice_date", "id")
    )
    _block(
        "visit_invoices",
        "فواتير زيارات طبية مسودة غير مرحّلة",
        "/medical/visit-invoices",
        visits,
        lambda v: {
            "label": v.number or str(v.pk),
            "date": str(v.invoice_date),
            "detail": str(v.total_amount),
        },
    )

    # زيارات منفذة غير مفوترة: زيارة مفتوحة داخل السنة بلا فاتورة
    # فعّالة (أو فاتورتها معكوسة) — إيرادها وخدماتها المنفذة
    # (فحوصات صدرت نتيجتها وأدوية صُرفت) لم تُسجَّل بعد، وإقفال
    # السنة قبل فوترتها يُسقط إيرادها من السنة. والزيارة الملغاة
    # (بيانات قديمة قبل منع إلغاء المنفذة) تمنع أيضًا إن عليها خدمة
    # منفذة بلا فاتورة فعّالة — الإلغاء لا يُسقط الإيراد المستحق.
    executed = Q(lab_orders__status=LabOrder.Status.RESULT_READY) | Q(prescription__lines__dispensed=True)
    uninvoiced = list(
        Visit.objects.filter(
            company=company,
            visit_date__gte=start,
            visit_date__lte=end,
        )
        .filter(Q(status=Visit.Status.OPEN) | (Q(status=Visit.Status.CANCELLED) & executed))
        .exclude(invoice__status__in=[VisitInvoice.Status.DRAFT, VisitInvoice.Status.POSTED])
        .select_related("branch", "patient")
        .prefetch_related("lab_orders", "prescription__lines__product")
        .distinct()
        .order_by("visit_date", "id")
    )

    def _uninvoiced_label(v):
        services = []
        total = ZERO
        for order in v.lab_orders.all():
            if order.status == LabOrder.Status.RESULT_READY:
                services.append(f"{order.test_name}: {order.price}")
                total += Decimal(order.price)
        rx = getattr(v, "prescription", None)
        if rx is not None:
            for line in rx.lines.all():
                if line.dispensed:
                    unit = line.unit_sale_price
                    if unit is None and line.product_id:
                        unit = line.product.sale_price
                    amount = (Decimal(line.quantity) * Decimal(unit or 0)).quantize(CENT)
                    services.append(f"{line.medicine_name}: {amount}")
                    total += amount
        detail = f"الفرع: {v.branch.name if v.branch else ''} — {v.patient.name} — {v.get_status_display()}"
        detail += f" — خدمات منفذة: {('، '.join(services)) if services else 'كشف'} — الإجمالي: {total}"
        return {
            "label": v.number or str(v.pk),
            "date": str(v.visit_date),
            "detail": detail,
        }

    _block(
        "uninvoiced_visits",
        "زيارات طبية منفذة غير مفوترة",
        "/medical/visits",
        uninvoiced,
        _uninvoiced_label,
    )

    # المعتمَد قيده مرحّل أصلًا (APPROVED = إيراد معترف به وذمة
    # قائمة) — عدم تحصيله بالكامل أو بقاء محجوزه لا يمنع الإقفال،
    # فالأرصدة ترحّل. المانع: مسودة/مقدَّم، أو معتمَد بلا قيد مرحّل
    # فعّال (بيانات قديمة/قيد عُكس مباشرة).
    billings = list(
        ProgressBilling.objects.filter(
            company=company,
            billing_date__gte=start,
            billing_date__lte=end,
        )
        .filter(
            Q(status__in=[ProgressBilling.Status.DRAFT, ProgressBilling.Status.SUBMITTED])
            | Q(status=ProgressBilling.Status.APPROVED) & ~Q(journal_entry__status=JournalEntry.Status.POSTED)
        )
        .order_by("billing_date", "id")
    )
    _block(
        "progress_billings",
        "مستخلصات مقاولات غير مرحّلة",
        "/contracting/billings",
        billings,
        lambda b: {
            "label": getattr(b, "display_number", str(b.pk)),
            "date": str(b.billing_date),
            "detail": f"{b.project.name if b.project else ''} — {b.net_amount}",
        },
    )

    # شهادات مقاولي الباطن المسودة: اعتمادها بعد الإقفال يرحّل تكلفة
    # مشروع (6300) في سنة مقفلة، فيقلّ ربح السنة الماضية ويزيد ربح
    # التالية. وإقفال السنة وهي مفتوحة يترك مستندًا بلا قيد (M-027).
    from contracting.models import (
        MaterialIssue,
        MaterialIssueReturn,
        MaterialLoss,
        ProjectResourceCost,
        SubcontractorCertificate,
    )

    certificates = list(
        SubcontractorCertificate.objects.filter(
            company=company,
            certificate_date__gte=start,
            certificate_date__lte=end,
        )
        .filter(
            # M-027: مسودة، أو معتمدة بلا قيد مرحّل فعّال (بيانات قديمة/قيد
            # عُكس مباشرة) — نفس حارس المستخلصات فوق: الشهادة المعتمدة
            # بلا قيد تكلفة مشروع حقيقية، فالإقفال يمرّ وتكلفتها لا تصل
            # للسنة أبدًا.
            Q(status=SubcontractorCertificate.Status.DRAFT)
            | Q(status=SubcontractorCertificate.Status.APPROVED) & ~Q(journal_entry__status=JournalEntry.Status.POSTED)
        )
        .select_related("contract__subcontractor")
        .order_by("certificate_date", "id")
    )
    _block(
        "subcontractor_certificates",
        "شهادات مقاولي باطن مسودة أو معتمدة بلا قيد مرحّل",
        "/contracting/sub-certificates",
        certificates,
        lambda c: {
            "label": getattr(c, "display_number", str(c.pk)),
            "date": str(c.certificate_date),
            "detail": f"{c.contract.subcontractor.name if c.contract_id else ''} — {c.amount}",
        },
        hint=(
            "اعتمد الشهادة أو احذفها قبل الإقفال — الاعتماد بعد الإقفال يرحّل تكلفة في سنة مقفلة. "
            "والشهادة المعتمدة بلا قيد مرحّل: أعد ترحيل قيدها أو اعكسها قبل الإقفال."
        ),
    )

    # صرفيات المواد المسودة: ترحيلها بعد الإقفال يخرج مخزونًا ويحمّل
    # تكلفة (6300) في سنة مقفلة (M-027).
    material_issues = list(
        MaterialIssue.objects.filter(
            company=company,
            status=MaterialIssue.Status.DRAFT,
            issue_date__gte=start,
            issue_date__lte=end,
        )
        .select_related("project", "product")
        .order_by("issue_date", "id")
    )
    _block(
        "material_issues",
        "صرفيات مواد مسودة غير مرحّلة",
        "/contracting/material-issues",
        material_issues,
        lambda i: {
            "label": getattr(i, "display_number", str(i.pk)),
            "date": str(i.issue_date),
            "detail": f"{i.project.name if i.project_id else ''} — {i.product.name if i.product_id else ''} × {i.quantity}",
        },
        hint="رحّل الصرفية أو احذفها قبل الإقفال.",
    )

    # مرتجعات المواد المسودة: ترحيلها بعد الإقفال يعيد شرائح للمخزن ويقيّد
    # 6300 في سنة مقفلة — نفس عيب الصرفيات المسودة أعلاه.
    material_returns = list(
        MaterialIssueReturn.objects.filter(
            company=company,
            status=MaterialIssueReturn.Status.DRAFT,
            return_date__gte=start,
            return_date__lte=end,
        )
        .select_related("material_issue__project", "product")
        .order_by("return_date", "id")
    )
    _block(
        "material_issue_returns",
        "مرتجعات مواد مسودة غير مرحّلة",
        "/contracting/material-issue-returns",
        material_returns,
        lambda r: {
            "label": getattr(r, "display_number", str(r.pk)),
            "date": str(r.return_date),
            "detail": f"{r.material_issue.project.name if r.material_issue.project_id else ''} — "
            f"{r.product.name if r.product_id else ''} × {r.quantity}",
        },
        hint="رحّل المرتجع أو احذفه قبل الإقفال — الترحيل بعد الإقفال يقيّد تكلفة في سنة مقفلة.",
    )

    # إتلافات المواد المسودة: نفس الأثر (6300 في سنة مقفلة).
    material_losses = list(
        MaterialLoss.objects.filter(
            company=company,
            status=MaterialLoss.Status.DRAFT,
            loss_date__gte=start,
            loss_date__lte=end,
        )
        .select_related("project", "product")
        .order_by("loss_date", "id")
    )
    _block(
        "material_losses",
        "إتلاف مواد مسودة غير مرحّلة",
        "/contracting/material-losses",
        material_losses,
        lambda loss: {
            "label": getattr(loss, "display_number", str(loss.pk)),
            "date": str(loss.loss_date),
            "detail": f"{loss.project.name if loss.project_id else ''} — {loss.product.name if loss.product_id else ''}",
        },
        hint="رحّل الإتلاف أو احذفه قبل الإقفال — الترحيل بعد الإقفال يقيّد تكلفة في سنة مقفلة.",
    )

    # تكاليف موارد المشروع المسودة (عمالة/معدات): ترحيلها بعد الإقفال
    # يحمّل المشروع والخزينة في سنة مقفلة.
    resource_costs = list(
        ProjectResourceCost.objects.filter(
            company=company,
            status=ProjectResourceCost.Status.DRAFT,
            cost_date__gte=start,
            cost_date__lte=end,
        )
        .select_related("project")
        .order_by("cost_date", "id")
    )
    _block(
        "project_resource_costs",
        "تكاليف موارد مشروع مسودة غير مرحّلة",
        "/contracting/project-resource-costs",
        resource_costs,
        lambda c: {
            "label": getattr(c, "display_number", str(c.pk)),
            "date": str(c.cost_date),
            "detail": f"{c.project.name if c.project_id else ''} — {c.description} ({c.amount})",
        },
        hint="رحّل التكلفة أو احذفها قبل الإقفال — الترحيل بعد الإقفال يقيّدها في سنة مقفلة.",
    )

    # إهلاك مستحق حتى نهاية السنة لم يُرحَّل (كإهلاك ديسمبر المتخطّى):
    # كل وحدة نشطة مقتناة بدأت خدمتها ومستحقها موجب — أو تعذّر حسابه
    # لإعداد مكسور فلا يُفترض أنه صفر. المُهلَك بالكامل والمستبعد
    # والذي لم يدخل الخدمة بعد لا يمنع (انظر assets.due_depreciation).
    # الشهر بالاسم: «إهلاك مستحق» بلا شهر تترك المستخدم يجرّب شهورًا حتى
    # يقفل. آخر شهر مُرحَّل لكل أصل يُقرأ مرة واحدة (استعلام واحد لكل
    # الأصول المستحقة، لا استعلام لكل صف)، والشهور الناقصة على مستوى
    # الشركة تُشتق من آخر شهر مُرحَّل فيها إلى نهاية السنة.
    from assets.models import AssetDepreciation

    due_depreciation_rows = due_depreciation(company, end)
    last_posted_by_asset = {}
    last_posted_company = None
    if due_depreciation_rows:
        posted = (
            AssetDepreciation.objects.filter(asset__company=company, period_date__lte=end)
            .values("asset__code")
            .annotate(last=Max("period_date"))
        )
        last_posted_by_asset = {row["asset__code"]: row["last"] for row in posted}
        last_posted_company = max(last_posted_by_asset.values(), default=None)

    def _missing_months(from_month, to_day):
        """الشهور من الشهر التالي لآخر شهر مُرحَّل حتى شهر الإقفال."""
        if from_month is None:
            first = date(to_day.year, 1, 1)
        else:
            first = date(from_month.year + (from_month.month == 12), from_month.month % 12 + 1, 1)
        months = []
        cursor = first
        while cursor <= to_day:
            months.append(f"{cursor.year}-{cursor.month:02d}")
            cursor = date(cursor.year + (cursor.month == 12), cursor.month % 12 + 1, 1)
        return months

    missing_months = _missing_months(last_posted_company, end)

    def _depreciation_label(r):
        label = r["asset_code"]
        if r["component_code"]:
            label = f"{label}/{r['component_code']}"
        name = r["asset_name"]
        if r["component_name"]:
            name = f"{name} — {r['component_name']}"
        last = last_posted_by_asset.get(r["asset_code"])
        since = f"آخر شهر مُرحَّل: {last.year}-{last.month:02d}" if last else "لم يُرحَّل له إهلاك بعد"
        if r["error"]:
            detail = f"{name} — تعذّر حساب الإهلاك المستحق: {r['error']} ({since})"
        else:
            detail = f"{name} — إهلاك مستحق غير مرحّل: {r['amount']} ({since})"
        return {"label": label, "date": str(end), "detail": detail}

    _block(
        "depreciation_due",
        (
            "إهلاك مستحق لم يُرحَّل حتى نهاية السنة — الشهور الناقصة: " + "، ".join(missing_months)
            if missing_months
            else "إهلاك مستحق لم يُرحَّل حتى نهاية السنة"
        ),
        "/assets/depreciation",
        due_depreciation_rows,
        _depreciation_label,
        hint=(
            f"شغّل الإهلاك الشهري لشهور {'، '.join(missing_months)} ثم اقفل السنة — "
            "الإهلاك المرحَّل بعد الإقفال يقيّد في سنة مقفلة."
            if missing_months
            else "شغّل الإهلاك الشهري حتى آخر شهر في السنة ثم اقفل — الإهلاك المرحَّل بعد الإقفال يقيّد في سنة مقفلة."
        ),
    )

    # مخصص الإجازات: سنة تُقفل والمخصص غير مرحَّل تظهر بربح أعلى من
    # حقيقته (الالتزام قائم ولم يُسجَّل). نفس نمط الإهلاك: حركة صريحة،
    # ومانع عند الإقفال، وتجاوز صريح مسجَّل عند الحاجة.
    from hr.services import due_leave_provision

    if not confirmed_leave_provision_unposted:
        _block(
            "leave_provision_due",
            "مخصص إجازات غير مرحَّل حتى نهاية السنة — رحّل المخصص أولًا",
            "/hr/employees",
            due_leave_provision(company, end),
            lambda r: {
                "label": r["employee_code"],
                "date": str(end),
                "detail": (f"{r['employee_name']} — الهدف {r['target']} والمرحَّل {r['posted']} (الفرق {r['delta']})"),
            },
            hint=(
                "ارحّل مخصص الإجازات بتاريخ نهاية السنة من شاشة الموظفين "
                "(POST /api/hr/employees/leave-provision/) — الإقفال قبله يجعل الربح أعلى من حقيقته."
            ),
        )

    # بوالص نقل لم تُسلَّم بعد وتاريخها داخل السنة (T-03): تسليمها بعد
    # الإقفال يرفضه حارس الفترة المقفلة، فتبقى شحنة منفذة بلا إيراد في
    # سنتها. البوليصة بلا تاريخ استلام تُنسب لسنة إنشائها.
    from logistics.models import InsuranceRelease, Waybill

    # بند ٦٤: الفلتر بالشركة أولًا — بلا `company=company` يقرأ مانع إقفال شركةٍ
    # بوالص شركة أخرى، فتُمنع شركة من الإقفال بسبب عمل لا يخصها.
    open_waybills = list(
        Waybill.objects.filter(company=company)
        .filter(
            Q(pickup_date__gte=start, pickup_date__lte=end)
            | Q(pickup_date__isnull=True, created_at__date__gte=start, created_at__date__lte=end)
        )
        .exclude(
            status__in=(
                Waybill.Status.DELIVERED,
                Waybill.Status.INVOICED,
                Waybill.Status.SETTLED,
                Waybill.Status.CANCELLED,
            )
        )
        .order_by("pickup_date", "id")
    )
    if not confirmed_logistics_waybills_open:
        _block(
            "logistics_waybills_open",
            "بوالص نقل لم تُسلَّم بعد داخل السنة — سلّمها أو ألغِها قبل الإقفال",
            "/logistics/waybills",
            open_waybills,
            lambda w: {
                "label": w.number or str(w.pk),
                "date": str(w.pickup_date or local_date(w.created_at)),
                "detail": f"{w.get_status_display()} — {w.client_price}",
            },
            hint="التسليم بعد الإقفال مرفوض في فترة مقفلة، فتُفقد إيرادات السنة. "
            "لو الشحنة مش هتتسلّم على النظام، أكّد التجاوز صراحةً.",
        )
    # مسودات صرف تأمين داخل السنة: ترحيلها بعد الإقفال مرفوض.
    draft_releases = list(
        InsuranceRelease.objects.filter(
            company=company,
            status=InsuranceRelease.Status.DRAFT,
            release_date__gte=start,
            release_date__lte=end,
        ).order_by("release_date", "id")
    )
    if not confirmed_logistics_insurance_draft:
        _block(
            "logistics_insurance_draft",
            "مسودات صرف تأمين داخل السنة — رحّلها أو احذفها قبل الإقفال",
            "/logistics/insurance-releases",
            draft_releases,
            lambda r: {
                "label": f"صرف تأمين #{r.pk} — {r.owner.name}",
                "date": str(r.release_date),
                "detail": f"مسودة — {r.amount}",
            },
            hint="مسودة صرف التأمين تُرحَّل بعد الإقفال فيرفضها حارس الفترة المقفلة؛ "
            "لو مش هتُرحَّل على النظام، أكّد التجاوز صراحةً.",
        )
    # بند ٦١: مسودات دفعات أصحاب العربيات ومطالباتهم داخل السنة. كانت
    # المستندات دي تتعلق بلا مانع ولا قائمة تحذير: تُرحَّل بعد الإقفال
    # فيرفضها حارس الفترة المقفلة، فتضيع الحركة أو يُعاد الإقفال. ما فيش
    # تجاوز هنا لأن المسودة تُرحَّل أو تُحذف — مفيش مستند حقيقي يعلق.
    from logistics.models import OwnerAdvance, OwnerClaim

    draft_advances = list(
        OwnerAdvance.objects.filter(
            company=company,
            status=OwnerAdvance.Status.DRAFT,
            advance_date__gte=start,
            advance_date__lte=end,
        ).order_by("advance_date", "id")
    )
    _block(
        "logistics_owner_advance_draft",
        "مسودات دفعات مقدمة لأصحاب عربيات داخل السنة — رحّلها أو احذفها قبل الإقفال",
        "/logistics/owner-advances",
        draft_advances,
        lambda a: {
            "label": f"دفعة مقدمة #{a.pk} — {a.owner.name}",
            "date": str(a.advance_date),
            "detail": f"مسودة — {a.amount}",
        },
        hint="الدفعة المقدمة المسودة ترحّلها بعد الإقفال فيرفضها حارس الفترة المقفلة؛ رحّلها أو احذفها.",
    )
    draft_claims = list(
        OwnerClaim.objects.filter(
            company=company,
            status=OwnerClaim.Status.DRAFT,
            claim_date__gte=start,
            claim_date__lte=end,
        ).order_by("claim_date", "id")
    )
    _block(
        "logistics_owner_claim_draft",
        "مسودات مطالبات على أصحاب عربيات داخل السنة — اعتمدها أو احذفها قبل الإقفال",
        "/logistics/owner-claims",
        draft_claims,
        lambda c: {
            "label": f"مطالبة #{c.pk} — {c.owner.name}",
            "date": str(c.claim_date),
            "detail": f"مسودة — {c.amount}",
        },
        hint="المطالبة المسودة تُعتمد بعد الإقفال فيرحّل اعتمادها قيدًا في فترة مقفلة؛ اعتمدها أو احذفها.",
    )

    # أقساط استهلاك مصروفات مقدمة مستحقة حتى نهاية السنة لم تُرحَّل
    # (كتأمين أو إيجار سنة لم تُستهلك أقساطه): إقفال السنة قبلها
    # يرفض ترحيلها بعدها في الفترة المقفلة فيقلّ المصروف ويزيد
    # الأصل المقدم والربح عن حقيقتهم — تُرحَّل الأقساط أولًا.
    _block(
        "prepayment_amortization_due",
        "استهلاك مصروفات مقدمة مستحق لم يُرحَّل حتى نهاية السنة — رحّل الأقساط أولًا",
        "/prepaid",
        due_prepayment_amortization(company, end),
        lambda r: {
            "label": r["description"],
            "date": str(r["last_due_date"]),
            "detail": (
                f"{r['months']} قسطًا مستحقًا غير مرحّل من {r['first_due_date']} "
                f"حتى {r['last_due_date']} — المجموع: {r['amount']}"
            ),
        },
    )

    # سطور إطفاء إيراد مقدم (دفعات مقدمة بمدة خدمة) انتهى شهرها ولم
    # تُرحَّل (بند ٢٦): إقفال السنة قبلها يترك الالتزام 2140 أعلى والإيراد
    # أقل من حقيقتهما، وترحيلها بعد الإقفال يرفضه حارس الفترة المقفلة.
    from retail.services import due_advance_schedule_lines

    _block(
        "advance_schedule_due",
        "إطفاء إيراد مقدم مستحق لم يُرحَّل حتى نهاية السنة — رحّل سطور الإطفاء أولًا",
        "/customer-advances",
        list(due_advance_schedule_lines(company, end)),
        lambda r: {
            "label": f"{r.advance.number} — {r.advance.customer.name}",
            "date": str(r.period_end),
            "detail": f"سطر {r.sequence} — {r.amount}",
        },
        hint="كل سطر يعترف بإيراد شهره (مدين 2140 / دائن الإيراد). "
        "ترحيله بعد الإقفال يرفضه حارس الفترة المقفلة، فيبقى الالتزام والإيراد مخالفين للواقع.",
    )

    # مستندات مخزون/أصول مسودة أو مفتوحة داخل السنة: ترحيلها بعد
    # الإقفال مرفوض في الفترة المقفلة، فتضيع فروقها من السنة.
    from assets.models import AssetImpairmentReversal
    from purchasing.models import GoodsReceiptNote
    from retail.models import (
        InventoryValuationAssessment,
        StockAdjustment,
        StockCountSession,
    )

    adjustments = list(
        StockAdjustment.objects.filter(
            company=company,
            status=StockAdjustment.Status.DRAFT,
            adjustment_date__gte=start,
            adjustment_date__lte=end,
        )
        .select_related("branch")
        .order_by("adjustment_date", "id")
    )
    _block(
        "stock_adjustments",
        "تسويات مخزون مسودة غير مرحّلة",
        "/retail/adjustments",
        adjustments,
        lambda a: {
            "label": a.number,
            "date": str(a.adjustment_date),
            "detail": a.branch.name if a.branch else "",
        },
    )

    counts = list(
        StockCountSession.objects.filter(
            company=company,
            status__in=[StockCountSession.Status.COUNTING, StockCountSession.Status.REVIEW],
            count_date__gte=start,
            count_date__lte=end,
        )
        .select_related("branch")
        .order_by("count_date", "id")
    )
    _block(
        "stock_count_sessions",
        "جلسات جرد لم تُستكمل (جارٍ العدّ أو بانتظار المراجعة)",
        "/retail/stock-counts",
        counts,
        lambda s: {
            "label": s.number,
            "date": str(s.count_date),
            "detail": f"{s.branch.name if s.branch else ''} — {s.get_status_display()}",
        },
    )

    def _nrv_label(a):
        write_down = a.adjustment_amount or (a.book_value_before - a.book_value_after)
        detail = f"{a.product.name if a.product else ''} — {a.branch.name if a.branch else ''}"
        if write_down:
            detail += f" — تخفيض متوقع: {write_down}"
        else:
            detail += f" — صافي قيمة بيعية للوحدة: {a.nrv_per_unit}"
        return {"label": a.number, "date": str(a.assessment_date), "detail": detail}

    nrvs = list(
        InventoryValuationAssessment.objects.filter(
            company=company,
            status=InventoryValuationAssessment.Status.DRAFT,
            assessment_date__gte=start,
            assessment_date__lte=end,
        )
        .select_related("branch", "product")
        .order_by("assessment_date", "id")
    )
    _block(
        "nrv_assessments",
        "تقييمات مخزون (NRV) مسودة غير مرحّلة",
        "/retail/nrv-assessments",
        nrvs,
        _nrv_label,
    )

    receipts = list(
        GoodsReceiptNote.objects.filter(
            company=company,
            status=GoodsReceiptNote.Status.DRAFT,
            receipt_date__gte=start,
            receipt_date__lte=end,
        )
        .select_related("branch", "supplier")
        .order_by("receipt_date", "id")
    )
    _block(
        "goods_receipts",
        "أذون استلام بضاعة مسودة غير مرحّلة",
        "/purchasing/goods-receipts",
        receipts,
        lambda g: {
            "label": g.number,
            "date": str(g.receipt_date),
            "detail": f"{g.supplier.name if g.supplier else ''} — {g.branch.name if g.branch else ''}",
        },
    )

    # سيارات ٧: مسودة تكلفة إضافية/مصروف تجهيز سيارة داخل السنة مانع —
    # ترحيلها بعد الإقفال مرفوض بفترة مقفلة أو يقع في سنة تالية فيشوّه
    # تكلفة السيارة والسنتين.
    from cartrade.models import VehicleExpense
    from procurement.models import LandedCostDocument

    landed_drafts = list(
        LandedCostDocument.objects.filter(
            company=company,
            status=LandedCostDocument.Status.DRAFT,
            document_date__gte=start,
            document_date__lte=end,
        )
        .select_related("branch", "supplier")
        .order_by("document_date", "id")
    )
    _block(
        "landed_cost_drafts",
        "مستندات تكلفة إضافية مسودة غير مرحّلة",
        "/procurement/landed-costs",
        landed_drafts,
        lambda d: {
            "label": d.display_number,
            "date": str(d.document_date),
            "detail": f"{d.supplier.name if d.supplier else ''} — {d.total_amount}",
        },
        hint="رحّل مستند التكلفة الإضافية أو احذفه قبل الإقفال.",
    )
    vehicle_expense_drafts = list(
        VehicleExpense.objects.filter(
            company=company,
            status=VehicleExpense.Status.DRAFT,
            expense_date__gte=start,
            expense_date__lte=end,
        )
        .select_related("branch", "vehicle")
        .order_by("expense_date", "id")
    )
    _block(
        "vehicle_expense_drafts",
        "مصاريف تجهيز سيارات مسودة غير مرحّلة",
        "/cartrade/expenses",
        vehicle_expense_drafts,
        lambda e: {
            "label": e.display_number,
            "date": str(e.expense_date),
            "detail": f"{e.vehicle.chassis_number if e.vehicle else ''} — {e.amount}",
        },
        hint="رحّل مصروف تجهيز السيارة أو احذفه قبل الإقفال.",
    )

    # مطاعم ٢: طلبات مقدَّمة غير مدفوعة داخل السنة مانع — الإيراد يُرحَّل
    # عند الدفع فقط، فإقفال السنة فوقها يدخل إيرادها في سنة الدفع صامتًا.
    from restaurant.models import RestaurantOrder

    unpaid_orders = list(
        RestaurantOrder.objects.filter(
            company=company,
            status__in=[
                RestaurantOrder.Status.PENDING,
                RestaurantOrder.Status.PREPARING,
                RestaurantOrder.Status.SERVED,
            ],
            created_at__date__gte=start,
            created_at__date__lte=end,
        )
        .select_related("branch")
        .order_by("created_at", "id")
    )
    _block(
        "restaurant_unpaid_orders",
        "طلبات مطعم غير مدفوعة",
        "/restaurant/orders",
        unpaid_orders,
        lambda o: {
            "label": f"طاولة {o.table_number}",
            "date": str(local_date(o.created_at)),
            "detail": f"{o.get_status_display()} — {o.total_amount}",
        },
        hint="حصّل الطلب أو ألغه قبل الإقفال — إيراده لا يُرحَّل إلا عند الدفع.",
    )

    reversals = list(
        AssetImpairmentReversal.objects.filter(
            asset__company=company,
            status=AssetImpairmentReversal.Status.DRAFT,
            event_date__gte=start,
            event_date__lte=end,
        )
        .select_related("asset", "asset__branch")
        .order_by("event_date", "id")
    )
    _block(
        "asset_impairment_reversals",
        "مسودات عكس اضمحلال أصول غير مرحّلة",
        "/assets/register",
        reversals,
        lambda r: {
            "label": r.asset.code if r.asset else str(r.pk),
            "date": str(r.event_date),
            "detail": (
                f"{r.asset.name_ar if r.asset else ''} — "
                f"{r.asset.branch.name if r.asset and r.asset.branch else ''} — {r.reversal_amount}"
            ),
        },
    )

    # مطابقة البنك: الإقفال كان يمرّ وحساب بنك لم يُطابَق كشفه لشهر نهاية
    # السنة، فيبقى الفرق مفتوحًا داخل سنة مقفلة بلا مسار لتسويته — الفرق
    # يصبح دائمًا لأن قيود التسوية بعد الإقفال مرفوضة.
    from reconciliation.models import BankReconciliation
    from treasury.models import TreasuryAccount, TreasuryFxRevaluationAdjustment

    reconciled = set(
        BankReconciliation.objects.filter(
            company=company,
            year=end.year,
            month=end.month,
            status=BankReconciliation.Status.COMPLETED,
        ).values_list("treasury_account_id", flat=True)
    )
    # ب-١١: بنك غير نشط برصيد قائم لا يخرج من المانع — رصيده داخل
    # السنة المقفلة وفرقه بلا مسار تسوية بعد الإقفال كالنشط تمامًا.
    unreconciled_banks = [
        account
        for account in TreasuryAccount.objects.filter(company=company, kind=TreasuryAccount.Kind.BANK)
        .filter(Q(is_active=True) | ~Q(current_balance=0))
        .order_by("name")
        if account.pk not in reconciled
    ]
    # تأكيد صريح مُسجَّل في الأثر (نظير مخصص الإجازات): عميل بلا مطابقة
    # متاحة (حساب جديد، أو كشف بنك متأخر) يقدر يقفل بتأكيد مكتوب بدل ما
    # يتقفل عليه الباب. بلا التأكيد يبقى المانع قائمًا كما هو.
    if not confirmed_bank_reconciliation_unreconciled:
        _block(
            "bank_reconciliation",
            "حسابات بنك بلا مطابقة كشف مكتملة لشهر نهاية السنة",
            "/reconciliation",
            unreconciled_banks,
            lambda a: {
                "label": a.name,
                "date": str(end),
                "detail": f"{end.year}-{end.month:02d}",
            },
            hint="أكمل مطابقة كشف البنك لهذا الشهر قبل الإقفال؛ بعد الإقفال لا تُرحَّل قيود تسوية الفرق.",
        )

    # فروق العملة غير المحققة: إقفال سنة بلا إعادة تقييم لأرصدة العملات
    # الأجنبية يثبّت سعر صرف قديم على أصل/التزام قائم، فيظهر الربح أو
    # الخسارة في سنة تالية لا تخصها.
    foreign_accounts = list(
        TreasuryAccount.objects.filter(company=company, currency__isnull=False)
        .filter(Q(is_active=True) | ~Q(current_balance=0))
        .exclude(currency=company.currency)
        .order_by("name")
    )
    # حساب بعملة أجنبية رصيده صفر ولم يتحرك خلال السنة المالية الجاري
    # إقفالها ليس رصيدًا قائمًا يحتاج إعادة تقييم: حسابات العملات
    # المهيأة بلا استخدام (أو التي تصفّرت) كانت تحجب إقفال السنة كلها.
    # الفحص على حركة السنة نفسها لا على كل التاريخ، فحساب اتحرك سنة
    # سابقة وتصفّر يخرج من المانع، وحساب تحرك هذه السنة يبقى فيه.
    if foreign_accounts:
        moved_this_year = JournalLine.objects.filter(
            entry__company=company,
            entry__status=JournalEntry.Status.POSTED,
            entry__entry_date__gte=start,
            entry__entry_date__lte=end,
        ).values("account_id")
        idle_zero = set(
            TreasuryAccount.objects.filter(company=company, currency__isnull=False, current_balance=0)
            .exclude(currency=company.currency)
            .exclude(account_id__in=moved_this_year)
            .values_list("pk", flat=True)
        )
        foreign_accounts = [account for account in foreign_accounts if account.pk not in idle_zero]
    if foreign_accounts:
        # ب-١١: إعادة تقييم يناير لا تكفي لإقفال ديسمبر — المطلوب تقييم
        # بتاريخ نهاية السنة نفسه، وإلا ثُبّت سعر
        # قديم على رصيد قائم وظهر الفرق في سنة تالية.
        revalued = set(
            TreasuryFxRevaluationAdjustment.objects.filter(
                entry__company=company,
                entry__status=JournalEntry.Status.POSTED,
                entry__source_type="fx_revaluation",
                # fix3-ب11: إعادة تقييم يناير لا تكفي لإقفال ديسمبر —
                # التقييم المطلوب بتاريخ نهاية السنة نفسه.
                entry__entry_date=end,
            ).values_list("treasury_account_id", flat=True)
        )
        stale = [account for account in foreign_accounts if account.pk not in revalued]
        _block(
            "fx_revaluation",
            "حسابات بعملة أجنبية بلا إعادة تقييم بتاريخ نهاية السنة",
            "/treasury",
            stale,
            lambda a: {
                "label": a.name,
                "date": str(end),
                "detail": f"{a.currency.code if a.currency else ''} — {a.current_balance}",
            },
            hint="شغّل إعادة تقييم فروق العملة لتاريخ نهاية السنة قبل الإقفال.",
        )

    # خدمي ٦ (دفعة ٣): أمر شغل منفذ (DONE) غير مفوتر داخل السنة —
    # إيراده لم يُسجَّل، وإقفال السنة قبله يدخله في السنة التالية.
    from services.models import ServiceOrder

    done_orders = list(
        ServiceOrder.objects.filter(
            company=company,
            status=ServiceOrder.Status.DONE,
            sales_invoice__isnull=True,
            billing_cycle__isnull=True,
        )
        .filter(
            Q(completed_date__gte=start, completed_date__lte=end)
            | Q(completed_date__isnull=True, completed_at__date__gte=start, completed_at__date__lte=end)
            | Q(
                completed_date__isnull=True,
                completed_at__isnull=True,
                order_date__gte=start,
                order_date__lte=end,
            )
        )
        .select_related("customer", "contract")
        .order_by("completed_date", "id")
    )
    _block(
        "service_orders_done_uninvoiced",
        "أوامر شغل خدمية منفذة غير مفوترة داخل السنة — فوترها قبل الإقفال",
        "/services/orders",
        done_orders,
        lambda o: {
            "label": o.title,
            "date": str(o.completed_date or (local_date(o.completed_at) if o.completed_at else o.order_date or end)),
            "detail": f"{o.customer.name if o.customer_id else ''} — {o.amount}",
        },
        hint="أمر منفذ بلا فاتورة إيراده خارج السنة؛ فوتره أو ألغِه قبل الإقفال.",
    )

    # FT-8 (دفعة ٣): بيان جمركي مسودة داخل السنة — ترحيله بعد الإقفال
    # يقع في فترة مقفلة أو سنة تالية فيشوّه تكلفة الشحنة والسنتين.
    from foreigntrade.models import CustomsDeclaration

    customs_drafts = list(
        CustomsDeclaration.objects.filter(
            shipment__company=company,
            status=CustomsDeclaration.Status.DRAFT,
        )
        .filter(
            Q(declaration_date__gte=start, declaration_date__lte=end)
            | Q(
                declaration_date__isnull=True,
                shipment__created_at__date__gte=start,
                shipment__created_at__date__lte=end,
            )
        )
        .select_related("shipment")
        .distinct()
        .order_by("declaration_date", "id")
    )
    _block(
        "customs_declaration_drafts",
        "بيانات جمركية مسودة داخل السنة — رحّلها أو احذفها قبل الإقفال",
        "/foreigntrade/shipments",
        customs_drafts,
        lambda c: {
            "label": c.declaration_no or f"شحنة {c.shipment.number or c.shipment.pk}",
            "date": str(c.declaration_date or local_date(c.shipment.created_at)),
            "detail": f"رسم {c.duty_amount} — ضريبة {c.vat_amount}",
        },
        hint="البيان الجمركي المسودة ترحيله بعد الإقفال يرفضه حارس الفترة المقفلة.",
    )

    return blockers


def _early_close_blocker(fiscal_year, today=None):
    """مانع «سنة لم تنتهِ بعد» — أو None إن كانت السنة منتهية.

    إقفال سنة جارية يصفّر إيراداتها ومصروفاتها حتى تاريخ الإقفال فقط،
    فأي حركة تُرحَّل بعدها في السنة نفسها تقع في سنة مقفلة: إما تُرفض
    فيضيع عمل الشهر الباقي، أو تُفتح السنة من جديد فيتلخبط رصيد الأرباح
    المرحلة. الافتراضي رفض واضح، والاستثناء بمعامل صريح للمشرف العام
    (allow_early_close) لحالة نقل نشاط/تصفية.
    """
    today = today or clock_today()
    # الإقفال مسموح في يوم نهاية السنة نفسه: السنة تنتهي بنهاية ٣١ ديسمبر،
    # ورفض الإقفال في ذلك اليوم كان يجعل الإقفال في موعده مستحيلًا ويؤجله
    # ليوم بعده. المانع يخص الأيام التي تسبق نهاية السنة فقط.
    if fiscal_year.end_date <= today:
        return None
    return {
        "kind": "early_close",
        "title": "السنة المالية لم تنتهِ بعد",
        "path": "/accounting/fiscal-years",
        "count": 1,
        "items": [f"{fiscal_year.name}: تنتهي {fiscal_year.end_date} — اليوم {today}"],
        "hint": (
            "لا تُقفل سنة جارية: قيد الإقفال يصفّر إيراداتها ومصروفاتها حتى تاريخ الإقفال، "
            "فتُقيَّد أي حركة بعدها على سنة مقفلة. إن كان الإقفال المبكر مطلوبًا فعلًا "
            "(نقل نشاط/تصفية)، ينفّذه المشرف العام بالمعامل الصريح allow_early_close."
        ),
    }


def _prior_open_year_blocker(company, fiscal_year):
    """مانع «سنة أقدم ما زالت مفتوحة» — أو None.

    الإقفال بالترتيب: قيد إقفال 2025 يحوّل صافيها إلى الأرباح المرحلة
    3200 ويصفّر حساباتها، فإن بقيت 2024 مفتوحة بقي صافيها في حسابات
    الإيراد والمصروف وظهر في ميزانية 2025 المقفلة كصافي دخل، ثم يُقفل
    2024 لاحقًا فيتكرر أثره. تُقفل الأقدم أولًا.
    """
    prior = list(
        type(fiscal_year)
        .objects.filter(company=company, is_closed=False, end_date__lt=fiscal_year.start_date)
        .order_by("start_date")
    )
    if not prior:
        return None
    return {
        "kind": "prior_year_open",
        "title": "توجد سنة مالية أقدم لم تُقفل بعد",
        "path": "/accounting/fiscal-years",
        "count": len(prior),
        "items": [f"{y.name}: {y.start_date} → {y.end_date}" for y in prior],
        "hint": "أقفل السنوات المالية بالترتيب من الأقدم: قيد إقفال السنة الأحدث لا يشمل صافي سنة أقدم مفتوحة.",
    }


def preview_close(
    company,
    fiscal_year,
    confirmed_no_payroll_months=None,
    confirmed_leave_provision_unposted=False,
    confirmed_logistics_waybills_open=False,
    confirmed_logistics_insurance_draft=False,
    confirmed_bank_reconciliation_unreconciled=False,
):
    """معاينة قيد الإقفال قبل تنفيذه: صفوف الإقفال وصافي الربح/الخسارة
    + قائمة موانع الإقفال (إن وُجدت) — بلا ترحيل.

    لا يرفض المعاينةَ وجودُ موانع — بل يعرضها (can_close=False) حتى
    تُزال أولًا. يُرفض فقط إقفال سنة مقفلة بالفعل. ومانع «السنة لم تنتهِ»
    يُعرض هنا أيضًا فلا يبدأ المستخدم الإقفال على سنة جارية ثم يُفاجأ.
    """
    if fiscal_year.company_id != company.pk:
        raise ValueError("السنة المالية لا تنتمي إلى هذه الشركة.")
    if fiscal_year.is_closed:
        raise ValueError("السنة المالية مقفلة بالفعل.")
    blockers = pre_close_check(
        company,
        fiscal_year,
        confirmed_no_payroll_months=confirmed_no_payroll_months,
        confirmed_leave_provision_unposted=confirmed_leave_provision_unposted,
        confirmed_logistics_waybills_open=confirmed_logistics_waybills_open,
        confirmed_logistics_insurance_draft=confirmed_logistics_insurance_draft,
        confirmed_bank_reconciliation_unreconciled=confirmed_bank_reconciliation_unreconciled,
    )
    prior_open = _prior_open_year_blocker(company, fiscal_year)
    if prior_open is not None:
        blockers = [prior_open, *blockers]
    early = _early_close_blocker(fiscal_year)
    if early is not None:
        blockers = [early, *blockers]
    rows, net = _pl_balances(company, fiscal_year)
    # سطور المعاينة من نفس الدالة التي تبني قيد الإقفال الفعلي — سطر لكل
    # (حساب، فرع) عكسًا للرصيد، وسطر أرباح مرحلة (3200) لكل فرع بصافي
    # فرعه، فيرى المستخدم الترحيل الحقيقي لا نسخة ثانية من المنطق.
    closing_lines = _closing_line_specs(rows)
    total_debit = sum((l["debit"] for l in closing_lines), ZERO).quantize(CENT, rounding=ROUND_HALF_UP)
    total_credit = sum((l["credit"] for l in closing_lines), ZERO).quantize(CENT, rounding=ROUND_HALF_UP)
    return {
        "fiscal_year": fiscal_year.pk,
        "fiscal_year_name": fiscal_year.name,
        "start_date": str(fiscal_year.start_date),
        "end_date": str(fiscal_year.end_date),
        "rows": [{**r, "balance": str(r["balance"])} for r in rows],
        "closing_lines": [
            {**l, "debit": str(l["debit"]), "credit": str(l["credit"]), "balancing": l.get("balancing", False)}
            for l in closing_lines
        ],
        "net_profit": str(net),
        "total_debit": str(total_debit),
        "total_credit": str(total_credit),
        "has_activity": bool(rows),
        "blockers": blockers,
        "notices": pre_close_notices(company, fiscal_year),
        "can_close": not blockers,
    }


def pre_close_notices(company, fiscal_year):
    """تنبيهات غير مانعة تُعرض مع معاينة الإقفال (TRE-9).

    شيكات مستحقة أو تحت التحصيل داخل السنة: لا تمنع الإقفال (ورقة لم
    تُحصَّل بعد ليست مستندًا ناقصًا)، لكنها تختفي من تقارير السنة بعد
    إقفالها بلا أثر إن حُصّلت في السنة التالية — فيراها المحاسب قبل
    الإقفال ويقرر.
    """
    from cheques.models import Cheque

    start, end = fiscal_year.start_date, fiscal_year.end_date
    open_statuses = (
        Cheque.Status.PENDING,
        Cheque.Status.DUE,
        Cheque.Status.UNDER_COLLECTION,
    )
    # التوسيع (شيكات 9): المرتد داخل السنة دينٌ قائم لم يُحصَّل، والمودع
    # قبل نهاية السنة والمستحق في السنة التالية خرج من الدرج فعلًا —
    # استبعادهما كان يُخفي ورقتين حقيقيتين عن معاينة الإقفال.
    rows = list(
        Cheque.objects.filter(company=company)
        .filter(
            Q(status__in=open_statuses, due_date__gte=start, due_date__lte=end)
            | Q(
                status=Cheque.Status.UNDER_COLLECTION,
                deposit_date__isnull=False,
                deposit_date__lte=end,
                due_date__gt=end,
            )
            | Q(status=Cheque.Status.BOUNCED, bounced_date__gte=start, bounced_date__lte=end)
            | Q(status=Cheque.Status.BOUNCED, bounced_date__isnull=True, due_date__gte=start, due_date__lte=end)
        )
        .order_by("due_date", "id")
        .distinct()
    )
    notices = []
    amount, amount_rows = _rows_amount(rows)
    if rows:
        notices.append(
            {
                "kind": "cheques_open",
                "title": "شيكات مستحقة أو تحت التحصيل داخل السنة — لن تظهر في تقارير السنة بعد إقفالها",
                "path": "/cheques",
                "count": len(rows),
                "amount": amount,
                "amount_rows": amount_rows,
                "items": [
                    {
                        "label": f"{c.cheque_number} — {c.partner_name}",
                        "date": str(c.due_date),
                        "detail": f"{c.get_status_display()} — {c.amount}",
                    }
                    for c in rows[:10]
                ],
                "hint": "حصّل الشيك أو أجّل ترحيل أثره، أو أكمل الإقفال عالمًا أنه سيتحرك في سنة لاحقة.",
            }
        )

    # T-03 (دفعة ٣): قائمة تحذير غير مانعة — بوالص مسلَّمة داخل السنة
    # لم تُفوتر/تُسوَّ بعد، وعهد سائقين مفتوحة. الإقفال لا يمنعها
    # (أرصدتها ترحّل)، لكن إيرادها/خصمها يقع في السنة التالية صامتًا
    # إن لم يرها المحاسب قبل الإقفال.
    from logistics.models import DriverCustody, Waybill

    delivered = list(
        Waybill.objects.filter(
            company=company,
            status=Waybill.Status.DELIVERED,
            delivery_date__gte=start,
            delivery_date__lte=end,
        )
        .select_related("shipper", "owner")
        .order_by("delivery_date", "id")
    )
    if delivered:
        notices.append(
            {
                "kind": "logistics_delivered_uninvoiced",
                "title": "بوالص نقل مسلَّمة داخل السنة غير مفوترة/غير مسوّاة — إيرادها يدخل السنة التالية",
                "path": "/logistics/waybills",
                "count": len(delivered),
                "amount": _rows_amount(delivered)[0],
                "amount_rows": _rows_amount(delivered)[1],
                "items": [
                    {
                        "label": w.number or str(w.pk),
                        "date": str(w.delivery_date),
                        "detail": f"{w.shipper.name} — {w.client_price}",
                    }
                    for w in delivered[:10]
                ],
                "hint": "فوتر البوليصة وسوِّ صاحب العربية قبل الإقفال، أو أكمل عالمًا أن إيرادها في السنة التالية.",
            }
        )
    custodies = list(
        DriverCustody.objects.filter(
            company=company,
            status__in=(DriverCustody.Status.OPEN, DriverCustody.Status.PARTIAL),
            custody_date__lte=end,
        )
        .select_related("driver", "owner")
        .order_by("custody_date", "id")
    )
    custodies = [c for c in custodies if c.remaining > 0]
    if custodies:
        notices.append(
            {
                "kind": "logistics_driver_custodies_open",
                "title": "عهد سائقين مفتوحة حتى نهاية السنة — خصمها يقع في سنة لاحقة",
                "path": "/logistics/driver-custodies",
                "count": len(custodies),
                # المتبقي من العهدة لا أصلها: هو ما سيبقى معلّقًا بعد الإقفال.
                "amount": str(sum((c.remaining for c in custodies), ZERO).quantize(CENT, rounding=ROUND_HALF_UP)),
                "amount_rows": len(custodies),
                "items": [
                    {
                        "label": f"عهدة #{c.pk} — {c.driver.name}",
                        "date": str(c.custody_date),
                        "detail": f"المتبقي {c.remaining} من {c.amount}",
                    }
                    for c in custodies[:10]
                ],
                "hint": "اخصم العهدة أو ردّها قبل الإقفال، أو أكمل عالمًا أنها مفتوحة في السنة التالية.",
            }
        )

    # FT-8 (دفعة ٣): شحنات في الطريق نهاية السنة — تحذير غير مانع:
    # لا قيد بضاعة طريق بعد، فاستلامها وتكلفتها يقعان في السنة التالية.
    from foreigntrade.models import Shipment

    in_transit = list(
        Shipment.objects.filter(
            company=company,
            status=Shipment.Status.IN_TRANSIT,
        )
        .filter(Q(shipping_date__lte=end) | Q(shipping_date__isnull=True, created_at__date__lte=end))
        .order_by("shipping_date", "id")
    )
    if in_transit:
        notices.append(
            {
                "kind": "foreigntrade_shipments_in_transit",
                "title": "شحنات تجارة خارجية في الطريق نهاية السنة — استلامها وتكلفتها في السنة التالية",
                "path": "/foreigntrade/shipments",
                "count": len(in_transit),
                "amount": None,
                "amount_rows": 0,
                "items": [
                    {
                        "label": sh.number or str(sh.pk),
                        "date": str(sh.shipping_date or local_date(sh.created_at)),
                        "detail": sh.reference or sh.get_status_display(),
                    }
                    for sh in in_transit[:10]
                ],
                "hint": "لا أصل بضاعة في الطريق مسجل لها؛ أكمل الإقفال عالمًا أن أثرها في السنة التالية.",
            }
        )
    return notices


@transaction.atomic
def close_fiscal_year(
    company,
    fiscal_year,
    *,
    user=None,
    allow_early_close=False,
    confirm_no_payroll_months=None,
    confirm_leave_provision_unposted=False,
    confirm_logistics_waybills_open=False,
    confirm_logistics_insurance_draft=False,
    confirm_bank_reconciliation_unreconciled=False,
):
    """إقفال سنة مالية: قيد إقفال واحد + غلق السنة وفتراتها.

    القواعد:
    - سنة لم تنتهِ بعد (نهايتها اليوم أو لاحقًا): مرفوضة افتراضيًا
      برسالة واضحة، والاستثناء بمعامل صريح allow_early_close
      (allow_early_close=True) ولا يمرّ إلا من مشرف عام.
    - سنة مقفلة بالفعل أو لها قيد إقفال: مرفوض.
    - أي مانع من فحص ما قبل الإقفال (قيود مسودة، فواتير/مرتجعات/
      دورات مرتبات/مستخلصات غير مرحّلة داخل السنة، إهلاك أو استهلاك
      مصروفات مقدمة مستحق حتى نهاية السنة لم يُرحَّل): مرفوض مع
      قائمة الموانع كاملة — يجب
      معالجتها أولًا ثم إعادة المحاولة.
    - بلا نشاط في الإيرادات/المصروفات: تُغلق السنة بلا قيد إقفال
      (لا شيء لإقفاله)، ويُسجَّل ذلك في سجل التدقيق.
    - يُرحَّل قيد الإقفال أولًا بتاريخ نهاية السنة، ثم تُغلق السنة
      وفتراتها — فإن فشل الترحيل لا تُغلق السنة.
    """
    # قفل صف السنة وإعادة قراءته قبل الفحص: إقفالان متزامنان
    # يتسلسلان، والثاني يرى is_closed محدَّثة فيُرفض بدل قيد ثانٍ.
    type(fiscal_year).objects.select_for_update().get(pk=fiscal_year.pk)
    # N-07: قفل فترات السنة قبل فحص الموانع وحساب الأرصدة، بنفس
    # ترتيب قفل الترحيل (سنة ثم فترات): ترحيل متزامن إما سبقنا
    # فيدخل في أرصدة الإقفال، أو ينتظر القفل فيرى السنة مقفلة.
    locked_periods = list(fiscal_year.periods.select_for_update().order_by("pk"))
    fiscal_year.refresh_from_db()
    if fiscal_year.company_id != company.pk:
        raise ValueError("السنة المالية لا تنتمي إلى هذه الشركة.")
    if fiscal_year.is_closed:
        raise ValueError("السنة المالية مقفلة بالفعل.")
    if fiscal_year.closing_entry_id is not None:
        raise ValueError("السنة لها قيد إقفال بالفعل.")
    # الإقفال المبكر: رفض افتراضي واضح، والاستثناء بمعامل صريح من مشرف عام.
    early = _early_close_blocker(fiscal_year)
    if early is not None:
        if not allow_early_close:
            raise ValueError(
                f"السنة المالية {fiscal_year.name} لم تنتهِ بعد (نهايتها {fiscal_year.end_date}) — "
                "لا تُقفل سنة جارية: قيد الإقفال يصفّر إيراداتها ومصروفاتها حتى تاريخ الإقفال، "
                "فتُقيَّد أي حركة بعدها على سنة مقفلة. إن كان الإقفال المبكر مطلوبًا فعلًا "
                "(نقل نشاط/تصفية)، نفّذه المشرف العام بالمعامل الصريح allow_early_close."
            )
        if user is None or not getattr(user, "is_superuser", False):
            raise ValueError(
                f"الإقفال المبكر للسنة {fiscal_year.name} قبل نهايتها ({fiscal_year.end_date}) "
                "متاح للمشرف العام فقط — راجع مدير النظام."
            )
    prior_open = _prior_open_year_blocker(company, fiscal_year)
    if prior_open is not None:
        raise ValueError(
            f"لا يمكن إقفال {fiscal_year.name} قبل إقفال السنة الأقدم: "
            + "، ".join(prior_open["items"])
            + " — أقفلها أولًا."
        )
    confirmed_months = _as_list(confirm_no_payroll_months)
    blockers = pre_close_check(
        company,
        fiscal_year,
        confirmed_no_payroll_months=confirmed_months,
        confirmed_leave_provision_unposted=coerce_confirm_flag(confirm_leave_provision_unposted) is True,
        confirmed_logistics_waybills_open=coerce_confirm_flag(confirm_logistics_waybills_open) is True,
        confirmed_logistics_insurance_draft=coerce_confirm_flag(confirm_logistics_insurance_draft) is True,
        confirmed_bank_reconciliation_unreconciled=(
            coerce_confirm_flag(confirm_bank_reconciliation_unreconciled) is True
        ),
    )
    if blockers:
        summary = "؛ ".join(f"{b['title']}: {b['count']}" for b in blockers)
        raise ValueError(f"لا يمكن الإقفال — توجد موانع يجب معالجتها أولًا: {summary}.")
    for action, confirmed in (
        ("confirm_logistics_waybills_open", confirm_logistics_waybills_open),
        ("confirm_logistics_insurance_draft", confirm_logistics_insurance_draft),
        ("confirm_bank_reconciliation_unreconciled", confirm_bank_reconciliation_unreconciled),
    ):
        if confirmed:
            log_action(
                user=user,
                company=company,
                action=action,
                resource_type="fiscal_year",
                object_id=fiscal_year.pk,
                label=fiscal_year.name,
                details={"fiscal_year": fiscal_year.name},
            )
    if confirm_leave_provision_unposted:
        log_action(
            user=user,
            company=company,
            action="confirm_leave_provision_unposted",
            resource_type="fiscal_year",
            object_id=fiscal_year.pk,
            label=fiscal_year.name,
            details={"fiscal_year": fiscal_year.name},
        )
    if confirmed_months:
        # التجاوز الصريح أثر يجب أن يُقرأ لاحقًا: من أكّد، وأي شهر، وأي سنة.
        log_action(
            user=user,
            company=company,
            action="confirm_no_payroll_months",
            resource_type="fiscal_year",
            object_id=fiscal_year.pk,
            label=fiscal_year.name,
            details={"fiscal_year": fiscal_year.name, "months": sorted(confirmed_months)},
        )
    rows, net = _pl_balances(company, fiscal_year)
    entry = None
    # إعادة إقفال بعد إعادة فتح فترة واحدة (يونيو مثلًا): فترة نهاية
    # السنة (ديسمبر) ما زالت مغلقة، وقيد الإقفال مؤرخ بنهاية السنة
    # فيرفضه فحص الفترة. تُفتح مؤقتًا لترحيل القيد فقط — داخل نفس
    # المعاملة وبقفلها — ثم تُغلق مع باقي الفترات أدناه، مع حفظ
    # علامتها الأصلية حتى لا تتحول فترة مغلقة يدويًا إلى مفتوحة
    # عند إعادة الفتح التالية.
    end_period = next(
        (p for p in locked_periods if p.start_date <= fiscal_year.end_date <= p.end_date),
        None,
    )
    temporarily_open_end = bool(rows and end_period is not None and end_period.is_closed)
    if temporarily_open_end:
        fiscal_year.periods.filter(pk=end_period.pk).update(is_closed=False)
    if rows:
        lines = []
        accounts_by_code = {}
        # نفس مصدر المعاينة بالحرف: سطر لكل (حساب، فرع) وسطر أرباح مرحلة
        # (3200) لكل فرع بصافي فرعه — فلا تختلف المعاينة عن الترحيل.
        # التجميع لكل فرع مرة واحدة (L-001) يمنع تكرار 3200 لكل حساب نتيجة.
        for spec in _closing_line_specs(rows):
            account = accounts_by_code.get(spec["code"])
            if account is None:
                account = get_or_create_account(company, spec["code"])
                accounts_by_code[spec["code"]] = account
            lines.append(
                {
                    "account": account,
                    "debit": spec["debit"],
                    "credit": spec["credit"],
                    "branch": spec["branch_id"],
                }
            )
        entry = post_journal(
            company=company,
            entry_date=fiscal_year.end_date,
            description=f"قيد إقفال السنة المالية {fiscal_year.name}",
            lines=lines,
            source_type="closing",
            source_id=fiscal_year.pk,
            created_by=user,
            # قيد الإقفال يصفر حسابات الإيراد والمصروف كما كانت في
            # السنة: حساب أُوقف بعد آخر حركة فيه يبقى قابلًا للإقفال،
            # وإلا حُجبت سنة كاملة عن الإقفال بتعطيل حساب واحد.
            allow_inactive=True,
        )
    fiscal_year.closing_entry = entry
    fiscal_year.is_closed = True
    fiscal_year.save(update_fields=["closing_entry", "is_closed"])
    # A4: تذكُّر حالة كل فترة قبل إقفال السنة — المفتوحة تُغلق الآن
    # وتُعلَّم، والمغلقة قبلها تحتفظ بعلامتها كما هي: اليدوية بلا
    # علامة فلا تفتحها إعادة الفتح، والمغلقة بإقفال سنة سابق (إعادة
    # فتح فترة واحدة ثم إعادة إقفال) تبقى معلَّمة فتستعيدها إعادة
    # الفتح الكاملة.
    periods = list(fiscal_year.periods.all())
    fiscal_year.periods.filter(pk__in=[p.pk for p in periods if not p.is_closed]).update(
        is_closed=True, closed_by_year_close=True
    )
    if temporarily_open_end:
        # فُتحت مؤقتًا لقيد الإقفال فقط — علامتها الأصلية كما كانت.
        fiscal_year.periods.filter(pk=end_period.pk).update(closed_by_year_close=end_period.closed_by_year_close)
    log_action(
        user=user,
        company=company,
        action="close",
        resource_type="fiscal_year",
        object_id=fiscal_year.pk,
        label=fiscal_year.name,
        details={
            "net_profit": str(net),
            "closing_entry": entry.number if entry else None,
            "has_activity": bool(rows),
            # إقفال مبكر بمعامل صريح: يُسجَّل بالتاريخ المطلوب وبمن نفّذه،
            # فلا يبدو في السجل إقفالًا عاديًا لسنة منتهية.
            "early_close": bool(early),
            "fiscal_year_end": str(fiscal_year.end_date),
        },
    )
    return fiscal_year, entry


@transaction.atomic
def _has_finance_manager_role(user, company) -> bool:
    """مدير مالي أو أعلى (admin/superuser) — لإعادة فتح سنة بعدها نشاط."""
    if user is None:
        return False
    if getattr(user, "is_superuser", False):
        return True
    from permissions.models import UserRole

    return UserRole.objects.filter(
        company=company,
        user=user,
        role__code__in=("admin", "finance_manager"),
    ).exists()


@transaction.atomic
def reopen_fiscal_year(
    company,
    fiscal_year,
    *,
    user=None,
    period=None,
    reason="",
    confirm_budget_overrun=False,
):
    """إعادة فتح سنة مقفلة: عكس قيد الإقفال + استعادة فتراتها.

    A1: تُرفض إعادة الفتح إن كانت سنة لاحقة مقفلة — تُفتح السنوات
    بالترتيب العكسي (الأحدث أولًا) وإلا اختلطت أرصدة الإقفال.
    A4: تُفتح فقط الفترات التي أغلقها إقفال السنة نفسه؛ الفترة
    المغلقة قبلها يدويًا تبقى مغلقة. وإن حُدِّدت فترة مطلوبة
    (period) تُفتح هي وحدها بشرط أن يكون إقفال السنة هو من أغلقها
    (closed_by_year_close) — الفترة المغلقة يدويًا لا تُفتح من هنا
    وتحتاج إجراءً صريحًا مستقلًا لفتحها. سنة قديمة بلا علامات:
    تُفتح فترة نهاية السنة المطلوبة لعكس قيد الإقفال فقط، لا كل
    الفترات.
    يُعكس قيد الإقفال بتاريخ نهاية السنة نفسها حتى تلغي أرصدة
    الإيرادات والمصروفات داخل السنة نفسها.

    المعاملة: الدالة تفتح معاملتها بنفسها (`transaction.atomic`) —
    `select_for_update` كان يرفع `TransactionManagementError` عند أي
    استدعاء برمجي أو من أمر إداري بلا معاملة محيطة (من الواجهة كان يمر
    لأن `ATOMIC_REQUESTS=True` فقط). وبذلك أيضًا عكس قيد الإقفال وفتح
    السنة والفترات وسجل التدقيق إما تثبت كلها أو تتراجع كلها.

    الموازنة: عكس قيد الإقفال يردّ أرصدة المصروفات إلى داخل السنة، فقد
    يمرّ على سطر موازنة معتمد فيرفع حاجز التأكيد
    (`BudgetOverrunConfirmationRequired`) — وهذا سلوك مقصود: إعادة
    الفتح ترفض برسالة تسمّي الحساب والموازنة والمبلغ بدل أن تنهار.
    و`confirm_budget_overrun=True` هو المسار الإداري الصريح الذي يمرّر
    التأكيد لعكس قيد الإقفال (يُسجَّل في التدقيق)، فلا يبقى المسار
    مسدودًا أمام مدير الشركة الذي لا يحمل `budgets:override`.
    """
    # نفس قفل الإقفال: إعادة فتح متزامنة تتسلسل والثانية تُرفض.
    type(fiscal_year).objects.select_for_update().get(pk=fiscal_year.pk)
    periods = list(fiscal_year.periods.select_for_update().order_by("pk"))
    fiscal_year.refresh_from_db()
    if fiscal_year.company_id != company.pk:
        raise ValueError("السنة المالية لا تنتمي إلى هذه الشركة.")
    if not fiscal_year.is_closed:
        raise ValueError("السنة المالية ليست مقفلة.")
    # A1: قفل السنوات اللاحقة وفحصها — تحذير صريح بسلسلة الفتح.
    later_closed = list(
        type(fiscal_year)
        .objects.select_for_update()
        .filter(company=company, start_date__gt=fiscal_year.end_date, is_closed=True)
        .order_by("start_date")
    )
    if later_closed:
        names = "، ".join(y.name for y in later_closed)
        raise ValueError(
            f"تحذير: لا يمكن إعادة فتح {fiscal_year.name} وسنة لاحقة مقفلة ({names}) — "
            "أعد فتح السنوات بالترتيب العكسي، الأحدث أولًا، ثم هذه السنة."
        )
    # إعادة فتح سنة بعدها نشاط مرحّل تغيّر المرحلة بأثر رجعي: أرصدة سنة
    # لاحقة (وأرصدة افتتاحها) كانت مبنية على إقفال هذه السنة. الحُرّاس
    # الحالية تمنع الفتح فوق سنة مقفلة، لكنها لا تمنع فتح سنة قديمة بعد
    # سنة عمل مفتوحة. لذلك: سبب مكتوب + صلاحية مدير مالي أو أعلى +
    # تسجيل السبب في التدقيق.
    later_activity = JournalEntry.objects.filter(
        company=company,
        entry_date__gt=fiscal_year.end_date,
        status__in=(JournalEntry.Status.POSTED, JournalEntry.Status.REVERSED),
    ).exists()
    reason = str(reason or "").strip()
    if later_activity:
        if not reason:
            raise ValueError(
                f"إعادة فتح {fiscal_year.name} بعدها قيود مرحّلة تحتاج سببًا مكتوبًا يُسجَّل في سجل التدقيق (reason)."
            )
        if not _has_finance_manager_role(user, company):
            raise ValueError(
                f"إعادة فتح {fiscal_year.name} بعدها قيود مرحّلة تحتاج صلاحية مدير مالي أو أعلى — "
                "الأثر رجعي على أرصدة السنوات اللاحقة ليس إجراءً محاسبيًا عاديًا."
            )
    if period is not None and period.fiscal_year_id != fiscal_year.pk:
        raise ValueError("الفترة المطلوبة لا تنتمي إلى هذه السنة المالية.")
    if period is not None:
        # النسخة المقفلة هي المرجع لا كائن المتصل قديم الحالة: فترة
        # محددة لا تُفتح إلا إن أغلقها إقفال السنة نفسه؛ الإغلاق
        # اليدوي قرار مستقل لا يلغيه إعادة فتح السنة ضمنيًا.
        period = next((p for p in periods if p.pk == period.pk), period)
        if not period.closed_by_year_close:
            raise ValueError(
                f"الفترة {period.name} لم يغلقها إقفال السنة (أُغلقت يدويًا) — "
                "لا تُفتح بإعادة فتح السنة، ويلزم إجراء صريح مستقل لفتحها."
            )
    entry = fiscal_year.closing_entry
    end_period = next(
        (p for p in periods if p.start_date <= fiscal_year.end_date <= p.end_date),
        periods[-1] if periods else None,
    )
    if period is not None:
        to_open = [period]
    else:
        to_open = [p for p in periods if p.closed_by_year_close]
        if not to_open and end_period is not None:
            # سنة أُغلقت قبل علامات A4: الفترة المطلوبة فقط.
            to_open = [end_period]
    fiscal_year.is_closed = False
    fiscal_year.closing_entry = None
    fiscal_year.save(update_fields=["is_closed", "closing_entry"])
    # فترة نهاية السنة تُفتح مؤقتًا لعكس قيد الإقفال بتاريخها إن لم
    # تكن ضمن المطلوب فتحها، ثم تعود مغلقة كما كانت.
    reopen_end_after = end_period is not None and end_period not in to_open and end_period.is_closed
    open_ids = [p.pk for p in to_open]
    if reopen_end_after:
        open_ids.append(end_period.pk)
    fiscal_year.periods.filter(pk__in=open_ids).update(is_closed=False, closed_by_year_close=False)
    if entry is not None:
        # تاريخ نهاية السنة قد يكون مستقبلًا (إقفال مبكر): عكس قيد الإقفال
        # لازم يقع في التاريخ نفسه داخل السنة، فيُسمح به صراحةً هنا فقط.
        reverse_journal(
            entry,
            created_by=user,
            entry_date=fiscal_year.end_date,
            _allow_future_date=True,
            # تأكيد تجاوز الموازنة يُمرَّر صراحةً من المسار الإداري؛
            # بلا تأكيد يبقى الحاجز قائمًا فيرفض إعادة الفتح برسالة
            # تسمّي سطر الموازنة (لا انهيار ولا مرور صامت).
            confirm_budget_overrun=coerce_confirm_flag(confirm_budget_overrun),
        )
    if reopen_end_after:
        # تعود مغلقة بعلامتها الأصلية — مسحها كان يجعلها تبدو مغلقة
        # يدويًا فلا تستعيدها إعادة فتح كاملة ولا إعادة إقفال لاحقة.
        fiscal_year.periods.filter(pk=end_period.pk).update(
            is_closed=True, closed_by_year_close=end_period.closed_by_year_close
        )
    log_action(
        user=user,
        company=company,
        action="reopen",
        resource_type="fiscal_year",
        object_id=fiscal_year.pk,
        label=fiscal_year.name,
        details={
            "closing_entry": entry.number if entry else None,
            "reopened_periods": [p.name for p in to_open],
            # السبب يُسجَّل دائمًا إن أُرسل، وإلزامي حين يوجد نشاط لاحق.
            "reason": reason or None,
            "retroactive": later_activity,
        },
    )
    return fiscal_year
