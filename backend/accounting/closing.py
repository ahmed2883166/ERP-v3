"""قيود إقفال السنة المالية.

قيد الإقفال السنوي: في نهاية السنة المالية يُرحَّل قيد واحد متوازن يصفّر
كل حسابات الإيرادات (4xxx) والمصروفات (5xxx/6xxx) ذات الرصيد غير الصفري
في الأرباح المرحلة (حساب 3200). حسابات الميزانية (الأصول والخصوم وحقوق
الملكية) لا تُقفل — أرصدتها ترحّل تلقائيًا للسنة التالية لأنها أرصدة تراكمية.

اتفاق الأرصدة: تُستخدم effective_journal_lines (مرحّل + معكوس يلغيه قيد
العكس)، فالمحصلة صفر لقيد معكوس — لا يُستخدم أبدًا فلتر POSTED فقط.
"""

from decimal import Decimal

from django.db import transaction
from django.db.models import Sum

from audit.services import log_action

from .models import ChartOfAccount, JournalEntry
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

    يعيد list من dicts: {account, code, name, kind, balance} حيث balance
    موجب دائمًا في اتجاه طبيعة الحساب (إيراد = دائن − مدين، مصروف =
    مدين − دائن)، و net = مجموع الإيرادات − مجموع المصروفات (الربح الصافي).
    الحسابات الصفرية تُستبعد.
    """
    lines = effective_journal_lines(company).filter(
        entry__entry_date__gte=fiscal_year.start_date,
        entry__entry_date__lte=fiscal_year.end_date,
    )
    grouped = (
        lines.values("account__id", "account__code", "account__name_ar", "account__kind")
        .annotate(debit=Sum("debit"), credit=Sum("credit"))
        .order_by("account__code")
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
        balance = balance.quantize(CENT)
        rows.append(
            {
                "account_id": row["account__id"],
                "code": row["account__code"],
                "name": row["account__name_ar"],
                "kind": kind,
                "balance": balance,
            }
        )
        net += balance if kind == ChartOfAccount.Kind.REVENUE else -balance
    return rows, net.quantize(CENT)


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


def pre_close_check(company, fiscal_year):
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
    """
    start, end = fiscal_year.start_date, fiscal_year.end_date
    blockers = []

    def _block(kind, title, path, rows, label_fn):
        if not rows:
            return
        blockers.append(
            {
                "kind": kind,
                "title": title,
                "path": path,
                "count": len(rows),
                "items": [label_fn(r) for r in rows[:10]],
            }
        )

    drafts = list(
        JournalEntry.objects.filter(
            company=company,
            status=JournalEntry.Status.DRAFT,
            entry_date__gte=start,
            entry_date__lte=end,
        ).order_by("entry_date", "id")
    )
    _block(
        "draft_journals",
        "قيود مسودة غير مرحّلة",
        "/accounting/journals",
        drafts,
        lambda e: {
            "label": e.number,
            "date": str(e.entry_date),
            "detail": e.description or "",
        },
    )

    from retail.models import SalesInvoice, SalesReturn
    from purchasing.models import PurchaseInvoice, PurchaseReturn
    from hr.models import PayrollCycle
    from medical.models import VisitInvoice
    from contracting.models import ProgressBilling
    from assets.services import due_depreciation

    pending = list(
        SalesInvoice.objects.filter(
            company=company,
            status__in=[SalesInvoice.Status.DRAFT, SalesInvoice.Status.PENDING_APPROVAL],
            invoice_date__gte=start,
            invoice_date__lte=end,
        ).order_by("invoice_date", "id")
    )
    _block(
        "sales_invoices",
        "فواتير مبيعات غير مرحّلة (مسودة أو بانتظار الاعتماد)",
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
            period_end__gte=start,
            period_end__lte=end,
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

    visits = list(
        VisitInvoice.objects.filter(
            company=company,
            status=VisitInvoice.Status.DRAFT,
            invoice_date__gte=start,
            invoice_date__lte=end,
        ).order_by("invoice_date", "id")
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

    billings = list(
        ProgressBilling.objects.filter(
            company=company,
            status__in=[
                ProgressBilling.Status.DRAFT,
                ProgressBilling.Status.SUBMITTED,
                ProgressBilling.Status.APPROVED,
            ],
            billing_date__gte=start,
            billing_date__lte=end,
        ).order_by("billing_date", "id")
    )
    _block(
        "progress_billings",
        "مستخلصات مقاولات غير مرحّلة",
        "/contracting/billings",
        billings,
        lambda b: {
            "label": b.number if hasattr(b, "number") else str(b.pk),
            "date": str(b.billing_date),
            "detail": f"{b.project.name if b.project else ''} — {b.net_amount}",
        },
    )

    # إهلاك مستحق حتى نهاية السنة لم يُرحَّل (كإهلاك ديسمبر المتخطّى):
    # كل وحدة نشطة مقتناة بدأت خدمتها ومستحقها موجب — أو تعذّر حسابه
    # لإعداد مكسور فلا يُفترض أنه صفر. المُهلَك بالكامل والمستبعد
    # والذي لم يدخل الخدمة بعد لا يمنع (انظر assets.due_depreciation).
    def _depreciation_label(r):
        label = r["asset_code"]
        if r["component_code"]:
            label = f"{label}/{r['component_code']}"
        name = r["asset_name"]
        if r["component_name"]:
            name = f"{name} — {r['component_name']}"
        if r["error"]:
            detail = f"{name} — تعذّر حساب الإهلاك المستحق: {r['error']}"
        else:
            detail = f"{name} — إهلاك مستحق غير مرحّل: {r['amount']}"
        return {"label": label, "date": str(end), "detail": detail}

    _block(
        "depreciation_due",
        "إهلاك مستحق لم يُرحَّل حتى نهاية السنة — شغّل الإهلاك الشهري أولًا",
        "/assets/depreciation",
        due_depreciation(company, end),
        _depreciation_label,
    )

    return blockers


def preview_close(company, fiscal_year):
    """معاينة قيد الإقفال قبل تنفيذه: صفوف الإقفال وصافي الربح/الخسارة
    + قائمة موانع الإقفال (إن وُجدت) — بلا ترحيل.

    لا يرفض المعاينةَ وجودُ موانع — بل يعرضها (can_close=False) حتى
    تُزال أولًا. يُرفض فقط إقفال سنة مقفلة بالفعل.
    """
    if fiscal_year.company_id != company.pk:
        raise ValueError("السنة المالية لا تنتمي إلى هذه الشركة.")
    if fiscal_year.is_closed:
        raise ValueError("السنة المالية مقفلة بالفعل.")
    blockers = pre_close_check(company, fiscal_year)
    rows, net = _pl_balances(company, fiscal_year)
    closing_lines = []
    for row in rows:
        # إقفال الحساب بعكس رصيده الفعلي — الرصيد العكسي يقلب الجانب.
        debit, credit = _closing_sides(row)
        closing_lines.append(
            {
                "code": row["code"],
                "name": row["name"],
                "kind": row["kind"],
                "debit": debit,
                "credit": credit,
            }
        )
    total_debit = sum((l["debit"] for l in closing_lines), ZERO).quantize(CENT)
    total_credit = sum((l["credit"] for l in closing_lines), ZERO).quantize(CENT)
    return {
        "fiscal_year": fiscal_year.pk,
        "fiscal_year_name": fiscal_year.name,
        "start_date": str(fiscal_year.start_date),
        "end_date": str(fiscal_year.end_date),
        "rows": [{**r, "balance": str(r["balance"])} for r in rows],
        "closing_lines": [{**l, "debit": str(l["debit"]), "credit": str(l["credit"])} for l in closing_lines],
        "net_profit": str(net),
        "total_debit": str(total_debit),
        "total_credit": str(total_credit),
        "has_activity": bool(rows),
        "blockers": blockers,
        "can_close": not blockers,
    }


@transaction.atomic
def close_fiscal_year(company, fiscal_year, *, user=None):
    """إقفال سنة مالية: قيد إقفال واحد + غلق السنة وفتراتها.

    القواعد:
    - سنة مقفلة بالفعل أو لها قيد إقفال: مرفوض.
    - أي مانع من فحص ما قبل الإقفال (قيود مسودة، فواتير/مرتجعات/
      دورات مرتبات/مستخلصات غير مرحّلة داخل السنة، إهلاك مستحق حتى
      نهاية السنة لم يُرحَّل): مرفوض مع قائمة الموانع كاملة — يجب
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
    list(fiscal_year.periods.select_for_update().order_by("pk"))
    fiscal_year.refresh_from_db()
    if fiscal_year.company_id != company.pk:
        raise ValueError("السنة المالية لا تنتمي إلى هذه الشركة.")
    if fiscal_year.is_closed:
        raise ValueError("السنة المالية مقفلة بالفعل.")
    if fiscal_year.closing_entry_id is not None:
        raise ValueError("السنة لها قيد إقفال بالفعل.")
    blockers = pre_close_check(company, fiscal_year)
    if blockers:
        summary = "؛ ".join(f"{b['title']}: {b['count']}" for b in blockers)
        raise ValueError(f"لا يمكن الإقفال — توجد موانع يجب معالجتها أولًا: {summary}.")
    rows, net = _pl_balances(company, fiscal_year)
    entry = None
    if rows:
        retained = get_or_create_account(company, RETAINED_EARNINGS_CODE)
        lines = []
        for row in rows:
            account = row["code"]
            debit, credit = _closing_sides(row)
            lines.append({"account": account, "debit": debit, "credit": credit})
            lines.append({"account": retained, "debit": credit, "credit": debit})
        entry = post_journal(
            company=company,
            entry_date=fiscal_year.end_date,
            description=f"قيد إقفال السنة المالية {fiscal_year.name}",
            lines=lines,
            source_type="closing",
            source_id=fiscal_year.pk,
            created_by=user,
        )
    fiscal_year.closing_entry = entry
    fiscal_year.is_closed = True
    fiscal_year.save(update_fields=["closing_entry", "is_closed"])
    fiscal_year.periods.update(is_closed=True)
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
        },
    )
    return fiscal_year, entry


@transaction.atomic
def reopen_fiscal_year(company, fiscal_year, *, user=None):
    """إعادة فتح سنة مقفلة: عكس قيد الإقفال + فتح السنة وفتراتها.

    يُعكس قيد الإقفال بتاريخ نهاية السنة نفسها (لا بتاريخ اليوم) حتى
    تلغي أرصدة الإيرادات والمصروفات داخل السنة نفسها فتعود ظاهرة فيها.
    تُفتح السنة وفتراتها أولًا داخل المعاملة نفسها حتى يقبل حارس الفترة
    المفتوحة ترحيل قيد العكس بتاريخ نهاية السنة؛ فإن فشل العكس تتراجع
    المعاملة كلها وتبقى السنة مقفلة.
    سنة أُغلقت بلا نشاط (بلا قيد إقفال) تُفتح بلا عكس — بقلب العلم فقط.
    """
    # نفس قفل الإقفال: إعادة فتح متزامنة تتسلسل والثانية تُرفض.
    type(fiscal_year).objects.select_for_update().get(pk=fiscal_year.pk)
    list(fiscal_year.periods.select_for_update().order_by("pk"))
    fiscal_year.refresh_from_db()
    if fiscal_year.company_id != company.pk:
        raise ValueError("السنة المالية لا تنتمي إلى هذه الشركة.")
    if not fiscal_year.is_closed:
        raise ValueError("السنة المالية ليست مقفلة.")
    entry = fiscal_year.closing_entry
    fiscal_year.is_closed = False
    fiscal_year.closing_entry = None
    fiscal_year.save(update_fields=["is_closed", "closing_entry"])
    fiscal_year.periods.update(is_closed=False)
    if entry is not None:
        reverse_journal(entry, created_by=user, entry_date=fiscal_year.end_date)
    log_action(
        user=user,
        company=company,
        action="reopen",
        resource_type="fiscal_year",
        object_id=fiscal_year.pk,
        label=fiscal_year.name,
        details={"closing_entry": entry.number if entry else None},
    )
    return fiscal_year
