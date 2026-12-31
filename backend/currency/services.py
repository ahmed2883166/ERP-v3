"""خدمات العملات الأجنبية: سعر الصرف الفعّال والتحويل وإعادة التقييم.

القاعدة: الدفاتر والتقارير كلها بالعملة الأساسية؛ المبالغ الأجنبية
تُحفظ على القيود والفواتير للعرض والتتبع، وتُحوَّل للأساسي بسعر
الصرف الفعّال في تاريخ المستند (HALF_UP للقرش).
"""

from decimal import Decimal, ROUND_HALF_UP

from django.db.models import Q, Sum

from accounting.services import (
    customer_control_account,
    unrealized_fx_gain_account,
    unrealized_fx_loss_account,
    effective_journal_lines,
    effective_linked_journal_q,
    get_account,
    get_or_create_account,
    linked_account,
    post_journal,
    supplier_control_account,
)
from audit.services import log_action
from core.models import Company, Currency
from core.dates_ar import fmt_date_ar

CENT = Decimal("0.01")

# إعادة التقييم على مستوى الحساب للخزينة/البنك فقط (1000/1010).
# الذمم المدينة/الدائنة (1100/2000) تُعاد تقييمها لكل فاتورة مفتوحة
# عبر FxInvoiceRevaluation أدناه — إبقاؤها هنا كان سيحسب فرق
# الفواتير مرتين (مرة لكل فاتورة ومرة على رصيد الحساب).
REVALUABLE_ACCOUNTS = ("1000", "1010")


def revaluable_account_codes(company) -> list:
    """أكواد الحسابات القابلة لإعادة التقييم: النقدية/البنك + أي حساب
    مربوط بحساب خزينة للشركة (1025 لبنك مخصص مثلًا).

    القائمة الثابتة وحدها كانت تُسقط الخزائن على حسابات مخصصة من
    إعادة التقييم، فيبقى فرق عملتها غير مُقيَّم في الدفاتر.
    """
    from treasury.models import TreasuryAccount

    codes = set(REVALUABLE_ACCOUNTS)
    codes |= set(
        TreasuryAccount.objects.filter(company=company, account__isnull=False).values_list("account__code", flat=True)
    )
    return sorted(codes)


def _to_cents(value: Decimal) -> Decimal:
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def posted_invoice_exchange_rate(invoice):
    """Read the original posting rate, not today's rate or changed metadata."""
    journal = invoice.journal_entry if invoice.journal_entry_id else None
    if journal is not None and journal.currency_id == invoice.currency_id:
        return Decimal(str(journal.exchange_rate or "1"))
    # Historic imports may not have a currency-marked original journal.
    return Decimal(str(invoice.exchange_rate or "1"))


def original_invoice_for_foreign_return(company, header_invoice, line_invoices):
    """An FX return can have only one original invoice and one original rate."""
    invoices = {invoice.pk: invoice for invoice in line_invoices}
    if header_invoice is not None:
        invoices[header_invoice.pk] = header_invoice
    foreign = [invoice for invoice in invoices.values() if invoice.currency_id not in (None, company.currency_id)]
    if not foreign:
        return header_invoice
    if len(invoices) != 1:
        raise ValueError("المرتجع بعملة أجنبية يحتاج فاتورة أصلية واحدة — افصل بنود كل فاتورة في مرتجع مستقل.")
    return foreign[0]


def exchange_rate_usage(rate) -> dict:
    """هل اعتمد شيء مُرحّل على سعر الصرف هذا؟

    - إعادة تقييم عملة مرحّلة بتاريخ ≥ تاريخ السعر: السعر هو أساسها،
      فتعديله يجعل المعاينة التالية تحسب فرقًا تصحيحيًا غير مقصود.
    - مطابقة بنكية مكتملة لحساب بعملة السعر في شهر ≥ شهر السعر: تحويل
      الافتتاحي يُقرأ من جدول الأسعار وقت العرض، فتعديله يغيّر لقطة
      مكتملة بأثر رجعي.
    """
    from reconciliation.models import BankReconciliation

    from .models import FxInvoiceRevaluation

    revaluations = FxInvoiceRevaluation.objects.filter(
        company=rate.company,
        currency=rate.currency,
        status=FxInvoiceRevaluation.Status.POSTED,
        as_of_date__gte=rate.rate_date,
    ).count()
    # إعادة تقييم الحساب (الخزينة/البنك) قيدُ يومية لا صفّ في
    # FxInvoiceRevaluation، فكان تعديل السعر بعدها يمر بلا حارس.
    # قيد العملة موسوم بكودها في source_id، وقيد الخزينة غير المحققة
    # بلا source_id ولا يحمل عملة على القيد — فيُحتسب أي قيد إعادة
    # تقييم لاحق (تحفّظ مقصود: منع تعديل السعر أهم من حرية تعديله).
    from accounting.models import JournalEntry

    account_revaluations = (
        JournalEntry.objects.filter(
            company=rate.company,
            source_type="fx_revaluation",
            status=JournalEntry.Status.POSTED,
            entry_date__gte=rate.rate_date,
        )
        .filter(Q(source_id__startswith=f"{rate.currency.code}:") | Q(source_id=""))
        .count()
    )
    revaluations += account_revaluations
    reconciliations = (
        BankReconciliation.objects.filter(
            company=rate.company,
            status=BankReconciliation.Status.COMPLETED,
            treasury_account__currency=rate.currency,
        )
        .filter(Q(year__gt=rate.rate_date.year) | Q(year=rate.rate_date.year, month__gte=rate.rate_date.month))
        .count()
    )
    return {"revaluations": revaluations, "reconciliations": reconciliations}


def assert_exchange_rate_editable(rate, *, deleting=False):
    """سعر صرف اعتمدت عليه إعادة تقييم أو مطابقة مكتملة لا يُعدّل ولا يُحذف.

    السعر تاريخي: كل ما حُسب به صار لقطة معتمدة. تعديله بأثر رجعي يغيّر
    تحويلات لاحقة ومطابقات مكتملة بلا قيد ولا أثر ظاهر. البديل الصحيح
    إدخال سعر جديد بتاريخ لاحق، لا تعديل القديم.
    """
    usage = exchange_rate_usage(rate)
    if not (usage["revaluations"] or usage["reconciliations"]):
        return
    parts = []
    if usage["revaluations"]:
        parts.append(f"{usage['revaluations']} إعادة تقييم عملة مرحّلة")
    if usage["reconciliations"]:
        parts.append(f"{usage['reconciliations']} مطابقة بنكية مكتملة")
    where = " و".join(parts)
    verb = "لا يُحذف" if deleting else "لا يُعدّل"
    raise ValueError(
        f"سعر صرف {rate.currency.code} بتاريخ {fmt_date_ar(rate.rate_date)} اعتمدت عليه {where} — {verb} بأثر رجعي: "
        "التعديل يغيّر تحويلات ومطابقات معتمدة بلا قيد. أدخل سعرًا جديدًا بتاريخ لاحق بدل تعديل القديم."
    )


def get_rate_for_date(company: Company, currency: Currency, on_date):
    """سعر الصرف الفعّال في تاريخ: أحدث سعر بتاريخ ≤ التاريخ، أو None."""
    if currency.pk == company.currency_id:
        return Decimal("1")
    from .models import ExchangeRate

    row = (
        ExchangeRate.objects.filter(
            company=company,
            currency=currency,
            rate_date__lte=on_date,
        )
        .order_by("-rate_date", "-id")
        .values_list("rate", flat=True)
        .first()
    )
    return row


def convert_to_base(amount_fc: Decimal, rate: Decimal) -> Decimal:
    """أجنبي → أساسي (HALF_UP للقرش)."""
    return _to_cents(Decimal(amount_fc) * Decimal(rate))


def convert_from_base(amount_base: Decimal, rate: Decimal) -> Decimal:
    """أساسي → أجنبي (HALF_UP للقرش)."""
    return _to_cents(Decimal(amount_base) / Decimal(rate))


def resolve_rate_for_invoice(company: Company, currency, on_date, explicit_rate=None):
    """سعر صرف فاتورة: الصريح أولًا، وإلا السعر الفعّال في تاريخها.

    عملة أجنبية بلا سعر (لا صريح ولا مسجَّل) ترفض — لا يُستخدم سعر
    خاطئ بصمت. يعيد (currency, rate).
    """
    currency = currency or company.currency
    if currency.pk == company.currency_id:
        return currency, Decimal("1")
    if explicit_rate is not None:
        rate = Decimal(str(explicit_rate))
        if rate <= 0:
            raise ValueError("سعر الصرف يجب أن يكون أكبر من صفر.")
        return currency, rate
    rate = get_rate_for_date(company, currency, on_date)
    if rate is None:
        raise ValueError(f"لا يوجد سعر صرف لـ {currency.code} في {on_date} — أدخل سعر الصرف أولًا.")
    rate = Decimal(rate)
    # السعر من الجدول يخضع لنفس شرط السعر الصريح: قيد القاعدة يمنع
    # rate <= 0، وهذا فحص صريح في الخدمة لا يعتمد على القيد وحده.
    if rate <= 0:
        raise ValueError("سعر الصرف المسجَّل يجب أن يكون أكبر من صفر — صحّح السعر أولًا.")
    return currency, rate


def split_invoice_totals(company: Company, currency, rate, subtotal_fc, discount_fc, tax_fc, total_fc) -> dict:
    """تقسيم إجماليات فاتورة (محسوبة بعملتها) إلى أساسي وأجنبي.

    يعيد dict فيه subtotal/tax_total/total بالعملة الأساسية (ما تراه
    الدفاتر والتقارير) وsubtotal_fc/tax_total_fc/total_fc بالعملة
    الأصلية، وdiscount_total بالأساسي وdiscount_total_fc بالأجنبي.
    """
    currency = currency or company.currency
    if currency.pk == company.currency_id:
        rate = Decimal("1")
    elif rate is None or Decimal(str(rate)) <= 0:
        raise ValueError("فاتورة بعملة أجنبية تحتاج سعر صرف أكبر من صفر.")
    else:
        rate = Decimal(str(rate))
    subtotal_fc = _to_cents(subtotal_fc)
    discount_fc = _to_cents(discount_fc)
    tax_fc = _to_cents(tax_fc)
    total_fc = _to_cents(total_fc)
    return {
        "currency": currency,
        "exchange_rate": rate,
        "subtotal": convert_to_base(subtotal_fc, rate),
        "discount_total": convert_to_base(discount_fc, rate),
        "tax_total": convert_to_base(tax_fc, rate),
        "total": convert_to_base(total_fc, rate),
        "subtotal_fc": subtotal_fc,
        "discount_total_fc": discount_fc,
        "tax_total_fc": tax_fc,
        "total_fc": total_fc,
    }


def compute_wht_amounts(net_fc, wht_rate, exchange_rate):
    """مبالغ خصم المنبع من صافي بعملة الفاتورة.

    خصم المنبع نسبة على الصافي قبل الضريبة. يعيد (المبلغ بعملة
    الفاتورة، المبلغ بالعملة الأساسية) — كلاهما HALF_UP لسنتين.
    نسبة صفر تعني بلا خصم منبع (0، 0).
    """
    net_fc = Decimal(str(net_fc or "0"))
    rate = Decimal(str(wht_rate or "0"))
    if rate <= 0 or net_fc <= 0:
        return Decimal("0.00"), Decimal("0.00")
    wht_fc = (net_fc * rate / Decimal("100")).quantize(CENT, rounding=ROUND_HALF_UP)
    wht_base = convert_to_base(wht_fc, Decimal(str(exchange_rate or "1")))
    return wht_fc, wht_base


def foreign_currencies(company: Company):
    """عملات النظام عدا عملة الشركة الأساسية."""
    return Currency.objects.exclude(pk=company.currency_id).order_by("code")


def _natural_net(kind: str, debit: Decimal, credit: Decimal) -> Decimal:
    """صافي سطور في الاتجاه الطبيعي للحساب."""
    net = Decimal(debit or "0") - Decimal(credit or "0")
    if kind in ("liability", "equity", "revenue"):
        net = -net
    return _to_cents(net)


def _branch_scope_q(branch):
    """سطور تابعة لفرع: سطر موسوم به، أو سطر بلا وسم وقيده بفرعه.

    قيد إعادة التقييم على مستوى الشركة يوزّع سطوره على الفروع
    (JournalLine.branch) فيُقرأ نصيب كل فرع منه؛ وسطور الحركات العادية
    تُرث فرع القيد فتُنسب بالشق الثاني. بلا هذا التوزيع كانت معاينة الفرع
    تُسقط قيد الشركة من قيمتها الدفترية فتُرحّل الفرق كاملًا مرة ثانية.
    """
    return Q(branch=branch) | Q(branch__isnull=True, entry__branch=branch)


def _revaluation_line_querysets(company: Company, currency: Currency, as_of_date, branch=None, company_level=False):
    """(سطور العملة الأجنبية، سطور القيمة الدفترية) لنطاق واحد.

    company_level: الجزء الذي لا فرع له (حركات مرحّلة بلا فرع على القيد
    ولا على السطر) — يُعاد تقييمه في قيد الشركة لكن لا يمكن نسبته لفرع.
    """
    # الرصيد الأجنبي والقيمة الدفترية بالأساسي كلاهما من قيود تلك
    # العملة فقط: حساب بنك واحد قد يحمل دولارات ويوروهات وجنيهات،
    # ومقارنة قيمة الدولار بالرصيد الأساسي المجمع (شاملًا اليورو
    # والجنيه) تنتج فرقًا خاطئًا. قيود إعادة التقييم السابقة
    # مرحّلة بعملة الشركة فلا تظهر في قيود العملة، لذلك تُضاف
    # صراحةً — قيود إعادة تقييم هذه العملة وحدها (source_id يبدأ
    # بكودها) حتى لا يُرحَّل الفرق نفسه مرتين عند إعادة التشغيل
    # ولا تختلط فروق عملة أخرى بالقيمة الدفترية. قيد العكس يرث
    # source_type/source_id من أصله فيلغي أثره هنا كما في الأرصدة.
    fc_lines = effective_journal_lines(company).filter(
        entry__currency=currency,
        entry__entry_date__lte=as_of_date,
        account__code__in=revaluable_account_codes(company),
    )
    base_lines = effective_journal_lines(company).filter(
        Q(entry__currency=currency)
        | Q(
            entry__source_type="fx_revaluation",
            entry__source_id__startswith=f"{currency.code}:",
        ),
        entry__entry_date__lte=as_of_date,
        account__code__in=revaluable_account_codes(company),
    )
    if company_level:
        scope = Q(branch__isnull=True, entry__branch__isnull=True)
        return fc_lines.filter(scope), base_lines.filter(scope)
    if branch is not None:
        scope = _branch_scope_q(branch)
        return fc_lines.filter(scope), base_lines.filter(scope)
    return fc_lines, base_lines


def _assert_no_later_revaluation(company: Company, currency: Currency, as_of_date):
    """لا إعادة تقييم بتاريخ يسبق إعادة تقييم مرحّلة لاحقة.

    إعادة التقييم تُقرأ من فرق (الرصيد الأجنبي × السعر) − الرصيد
    الأساسي المسجَّل. قيد لاحق مرحّل جعل الرصيد الأساسي عند تاريخه
    مساويًا لقيمة ذلك التاريخ؛ فقيد رجعي قبله يضيف فرقًا على أساس
    قديم، فيصير رصيد الحساب في تاريخ القيد اللاحق = قيمته + الفرق
    الرجعي (1,000$: 52,000 في 31/12 تصبح 53,000 بعد تقييم رجعي
    بتاريخ 30/11 بسعر 51). والقيد الرجعي يغيّر لقطة مرحّلة بأثر
    رجعي بلا إعادة حسابها، فيُرفض صراحةً ويُطلب عكس اللاحق أولًا.
    """
    later = (
        effective_journal_lines(company)
        .filter(
            entry__source_type="fx_revaluation",
            entry__source_id__startswith=f"{currency.code}:",
            entry__entry_date__gt=as_of_date,
        )
        .values("entry__entry_date")
        .order_by("-entry__entry_date")
        .first()
    )
    if later is not None:
        raise ValueError(
            f"سبق ترحيل إعادة تقييم لـ {currency.code} بتاريخ {fmt_date_ar(later['entry__entry_date'])} "
            f"وهو بعد {fmt_date_ar(as_of_date)} — إعادة تقييم بتاريخ أسبق تُبطل ذلك القيد ولا تُقبل. "
            "اعكس قيد إعادة التقييم اللاحق ثم أعد التقييم من التاريخ الأقدم تصاعديًا."
        )


def _assert_company_revaluation_is_attributable(company: Company, currency: Currency, as_of_date):
    """قيد إعادة تقييم قديم على مستوى الشركة بلا توزيع يمنع نطاق الفرع.

    القيود التي رُحّلت قبل توزيع السطور على الفروع سطورُها بلا فرع (لا
    على السطر ولا على القيد)، فلا يُعرف نصيب كل فرع منها؛ وقراءة الفرع
    بلا نصيبه تُرحّل الفرق كاملًا مرة ثانية. الرفض الصريح أمانة أن تُرحّل
    المبلغ مرتين. الجزء الذي لا فرع له يُستبعد لأنه لا يُنسب لأحد أصلًا.
    """
    from accounting.models import JournalEntry

    # قيد موزَّع على الفروع (فيه سطر موسوم بفرع) ليس قيدًا قديمًا بلا
    # توزيع: جزؤه الذي لا فرع له يخص نطاق الشركة وحده ويُقيَّم معه،
    # فلا يمنع معاينة الفرع. الحارس يخص القيود القديمة التي كل سطورها
    # بلا فرع فقط — وإلا رُفضت إعادة التقييم الثانية دائمًا.
    distributed_ids = set(
        JournalEntry.objects.filter(
            company=company,
            source_type="fx_revaluation",
            source_id__startswith=f"{currency.code}:",
            lines__branch__isnull=False,
        ).values_list("pk", flat=True)
    )
    rows = (
        _revaluation_line_querysets(company, currency, as_of_date, company_level=True)[1]
        .filter(entry__source_type="fx_revaluation")
        .exclude(entry__source_id__endswith=":split")
        .exclude(entry_id__in=distributed_ids)
        .values("account__code")
        .annotate(debit=Sum("debit"), credit=Sum("credit"))
    )
    for row in rows:
        if _to_cents(Decimal(row["debit"] or 0) - Decimal(row["credit"] or 0)) != 0:
            raise ValueError(
                "سبق ترحيل إعادة تقييم لهذه العملة على مستوى الشركة قبل توزيع القيد على الفروع، "
                "فلا يمكن حساب نصيب هذا الفرع منه. أعد التقييم على مستوى الشركة كلها، "
                "أو اعكس ذلك القيد ثم أعد التقييم لكل فرع على حدة."
            )


def _revaluation_details(fc_lines, base_lines, rate):
    """تفاصيل الفرق لكل حساب من سطور نطاق واحد."""
    fc_grouped = {
        row["account__code"]: row
        for row in (
            fc_lines.values("account__code", "account__name_ar", "account__kind")
            .annotate(
                debit_fc=Sum("debit_fc"),
                credit_fc=Sum("credit_fc"),
            )
            .order_by("account__code")
        )
    }
    base_grouped = {
        row["account__code"]: row
        for row in (base_lines.values("account__code").annotate(debit=Sum("debit"), credit=Sum("credit")))
    }
    details = []
    total_diff = Decimal("0")
    for code in sorted(fc_grouped):
        row = fc_grouped[code]
        kind = row["account__kind"]
        fc_net = _natural_net(kind, row["debit_fc"], row["credit_fc"])
        base_row = base_grouped.get(code, {})
        base_net = _natural_net(kind, base_row.get("debit"), base_row.get("credit"))
        if fc_net == 0:
            continue
        target = _to_cents(fc_net * rate)
        diff = _to_cents(target - base_net)
        if diff == 0:
            continue
        details.append(
            {
                "account_code": code,
                "account_name": row["account__name_ar"],
                "kind": kind,
                "balance_fc": str(fc_net),
                "balance_base": str(base_net),
                "target_base": str(target),
                "difference": str(diff),
            }
        )
        total_diff += diff
    return details, total_diff


def revaluation_preview(company: Company, currency: Currency, as_of_date, branch=None):
    """معاينة إعادة التقييم بلا ترحيل: الفرق لكل حساب بعملة أجنبية.

    الفرق = (الرصيد الأجنبي × السعر الحالي) − الرصيد الأساسي المسجَّل
    من قيود تلك العملة — موجبًا يعني قيمة الحساب يجب أن تزيد.

    branch: نطاق الفرع. None تعني الشركة كلها (مدير/branch:all)،
    وفرع محدَّد يقرأ نصيبه من سطور قيود إعادة التقييم (سطر موسوم
    بفرعه، أو سطر بلا وسم وقيده بفرعه) — فلا يُرحّل محاسب فرع فرقًا
    رحّلته الشركة أصلًا ولا يقرأ أرصدة فرع آخر.
    """
    _assert_no_later_revaluation(company, currency, as_of_date)
    rate = get_rate_for_date(company, currency, as_of_date)
    if rate is None:
        raise ValueError(f"لا يوجد سعر صرف لـ {currency.code} في {as_of_date} — أدخل سعر الصرف أولًا.")
    if branch is not None:
        _assert_company_revaluation_is_attributable(company, currency, as_of_date)
    fc_lines, base_lines = _revaluation_line_querysets(company, currency, as_of_date, branch=branch)
    details, total_diff = _revaluation_details(fc_lines, base_lines, rate)
    return {
        "currency": currency.code,
        "currency_name": currency.name_ar,
        "rate": str(rate),
        "as_of_date": str(as_of_date),
        "details": details,
        "total_difference": str(_to_cents(total_diff)),
    }


def _company_level_revaluation_preview(company: Company, currency: Currency, as_of_date, rate=None):
    """الفرق على السطور التي لا فرع لها (حركات مرحّلة بلا فرع).

    قيد الشركة يوزّع سطوره على الفروع؛ هذا هو الجزء الذي لا يمكن نسبته
    لفرع، فيُرحّل في قيد الشركة وحده بلا وسم فرع.
    """
    if rate is None:
        rate = get_rate_for_date(company, currency, as_of_date)
        if rate is None:
            raise ValueError(f"لا يوجد سعر صرف لـ {currency.code} في {as_of_date} — أدخل سعر الصرف أولًا.")
    fc_lines, base_lines = _revaluation_line_querysets(company, currency, as_of_date, company_level=True)
    details, total_diff = _revaluation_details(fc_lines, base_lines, rate)
    return {"details": details, "total_difference": str(_to_cents(total_diff))}


def _lock_revaluation(company: Company, currency: Currency):
    """قفل استشاري (شركة، عملة) داخل المعاملة الحالية.

    قفل واحد لنطاق الفرع ونطاق الشركة لأنهما يتداخلان. الثاني
    ينتظر التزام الأول ثم يعيد المعاينة رائيًا قيده، فلا يُرحَّل
    الفرق نفسه مرتين. بلا القفل كان الطرفان يقرآن القيمة الدفترية
    قبل قيد الآخر فيرحّلان الفرق كاملًا مرتين.
    """
    from django.db import connection

    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pg_advisory_xact_lock(hashtext(%s))",
            [f"fx_revaluation:{company.pk}:{currency.pk}"],
        )


def revalue_currency(company: Company, currency: Currency, as_of_date, user=None, branch=None):
    """إعادة تقييم أرصدة عملة أجنبية: قيد واحد متوازن بفروق الصرف.

    الفرق الموجب: الأصل يزيد (مدين الحساب / دائن 4710 أرباح فروق عملة)،
    والخصم يزيد (مدين 5710 خسائر فروق عملة / دائن الحساب) — والعكس
    للفرق السالب. القيد قابل للعكس كأي قيد (اتفاق REVERSED يُحتسب).
    إعادة التشغيل بلا تغيّر في السعر لا ترحّل شيئًا (الفرق صفر).
    """
    from django.db import transaction

    with transaction.atomic():
        _lock_revaluation(company, currency)
        return _revalue_currency_locked(company, currency, as_of_date, user=user, branch=branch)


def _revaluation_entry_lines(company: Company, preview, *, branch=None):
    """سطور قيد إعادة التقييم لمعاينة نطاق واحد، موسومة بفرعها."""
    entry_lines = []
    for d in preview["details"]:
        diff = Decimal(d["difference"])
        account = get_account(company, d["account_code"])
        if d["kind"] in ("liability", "equity", "revenue"):
            # خصم: زيادة قيمته خسارة، ونقصها ربح.
            if diff > 0:
                entry_lines.append(
                    {
                        "account": unrealized_fx_loss_account(company),
                        "debit": diff,
                        "credit": Decimal("0"),
                        "branch": branch,
                    }
                )
                entry_lines.append({"account": account, "debit": Decimal("0"), "credit": diff, "branch": branch})
            else:
                entry_lines.append({"account": account, "debit": -diff, "credit": Decimal("0"), "branch": branch})
                entry_lines.append(
                    {
                        "account": unrealized_fx_gain_account(company),
                        "debit": Decimal("0"),
                        "credit": -diff,
                        "branch": branch,
                    }
                )
        else:
            # أصل: زيادة قيمته ربح، ونقصها خسارة.
            if diff > 0:
                entry_lines.append({"account": account, "debit": diff, "credit": Decimal("0"), "branch": branch})
                entry_lines.append(
                    {
                        "account": unrealized_fx_gain_account(company),
                        "debit": Decimal("0"),
                        "credit": diff,
                        "branch": branch,
                    }
                )
            else:
                entry_lines.append(
                    {
                        "account": unrealized_fx_loss_account(company),
                        "debit": -diff,
                        "credit": Decimal("0"),
                        "branch": branch,
                    }
                )
                entry_lines.append({"account": account, "debit": Decimal("0"), "credit": -diff, "branch": branch})
    return entry_lines


def _post_revaluation_entry(company, currency, as_of_date, preview, entry_lines, *, user, branch):
    """قيد إعادة تقييم واحد بسطور موزَّعة على الفروع (أو بفرع واحد)."""
    entry = post_journal(
        company=company,
        entry_date=as_of_date,
        description=f"إعادة تقييم {currency.code} بسعر {preview['rate']} في {fmt_date_ar(as_of_date)}",
        lines=entry_lines,
        source_type="fx_revaluation",
        # الوسم :split يميّز قيدًا يعرف توزيع السطور على الفروع عن قيد
        # قديم بلا توزيع (حارس النطاق في _assert_company_revaluation_is_attributable).
        source_id=f"{currency.code}:{as_of_date}:split",
        created_by=user,
        branch=branch,
        # قيد تقييم نظامي: الرصيد السالب قائم أصلًا، وإعادة التقييم تصحّح
        # قيمته ولا تُنشئ السحب على المكشوف. حارس «تحت الصفر» كان يمنع
        # ترحيل فرق العملة على بنك مكشوف فيبقى رصيده بقيمته القديمة
        # (خسارة 1,000 غير مسجلة) — فلا معنى لسؤال المستخدم هنا.
        confirm_negative_treasury=True,
    )
    log_action(
        user=user,
        company=company,
        action="post",
        resource_type="fx_revaluation",
        object_id=entry.pk,
        label=entry.number,
        details={
            "currency": currency.code,
            "rate": preview["rate"],
            "as_of_date": str(as_of_date),
            "total_difference": preview["total_difference"],
            "branch": branch.pk if branch is not None else None,
        },
    )
    return entry


def _revalue_currency_locked(company: Company, currency: Currency, as_of_date, user=None, branch=None):
    """يرحّل فرق إعادة التقييم: قيد واحد، وسطوره موسومة بفرع كل نصيب.

    نطاق الشركة لا يعني قيدًا بلا فرع: قيد الشركة كان يُرحَّل بلا فرع
    فتُقرأ معاينة الفرع بلا نصيبه منه وتُعيد ترحيل الفرق كاملًا (شركة ثم
    فرع = ضعف الفرق في 4720/5720). فيُبنى القيد من معاينة كل فرع على حدة
    زائد الجزء الذي لا فرع له، وكل سطر يحمل فرع صاحبه — فيقرأ الفرع نصيبه
    من القيد نفسه بلا حساب نسب ولا نموذج إضافي.
    """
    if branch is not None:
        preview = revaluation_preview(company, currency, as_of_date, branch=branch)
        if not preview["details"]:
            return None, preview
        entry_lines = _revaluation_entry_lines(company, preview, branch=branch)
        entry = _post_revaluation_entry(company, currency, as_of_date, preview, entry_lines, user=user, branch=branch)
        return entry, preview

    preview = revaluation_preview(company, currency, as_of_date)
    if not preview["details"]:
        return None, preview
    rate = Decimal(preview["rate"])
    parts = []
    for part_branch in company.branches.all().order_by("id"):
        part = revaluation_preview(company, currency, as_of_date, branch=part_branch)
        if part["details"]:
            parts.append((part_branch, part))
    company_level = _company_level_revaluation_preview(company, currency, as_of_date, rate=rate)
    if company_level["details"]:
        parts.append((None, company_level))
    if not parts:
        return None, preview
    entry_lines = []
    for part_branch, part in parts:
        entry_lines.extend(_revaluation_entry_lines(company, part, branch=part_branch))
    entry = _post_revaluation_entry(company, currency, as_of_date, preview, entry_lines, user=user, branch=None)
    return entry, preview


# ------------------------------------------------- إعادة تقييم لكل فاتورة مفتوحة
# التفاعل مع إعادة التقييم على مستوى الحساب (أعلاه): تلك للخزينة/
# البنك فقط (1000/1010)، وهذه تحل محل جزء الذمم (1100/2000) فلا
# يُحسب فرق فاتورة مرتين. المتبقي بالأساسي من خرائط سداد الفواتير
# القائمة (تخصيص FIFO/مخزَّن + مرتجعات + خصم منبع)، والمتبقي
# بالأجنبي بنسبة غير المسدد من مستحق الفاتورة الأصلي — لأن
# التحصيلات/الدفعات مسجلة بالأساسي بلا مبلغ أجنبي لكل دفعة.


def _cumulative_invoice_difference(kind, invoice_id, as_of_date=None):
    """مجموع فروق إعادة تقييم مرحّلة غير معكوسة لفاتورة واحدة.

    يُستبعد الصف إن عُكس قيده من شاشة القيود مباشرة (حالة القيد
    REVERSED) حتى لو بقيت حالة الصف POSTED — الأرصدة الفعّالة هي
    الحكم (اتفاق effective lines). as_of_date اختياري: فرق إعادة
    التقييم حتى ذلك التاريخ فقط (لتقارير الأعمار حتى تاريخ).
    """
    from accounting.models import JournalEntry

    from .models import FxInvoiceRevaluation

    from accounting.services import EFFECTIVE_STATUSES, entry_active_as_of, journal_reversal_flips

    field = {"SALES": "sales_invoice_id", "SHIPMENT": "shipment_id"}.get(kind, "purchase_invoice_id")
    # بند ١٨١: إعادة تقييم عُكست لاحقًا كانت تسقط من كل التواريخ، فيُمحى
    # أثر شهرها من تقرير تاريخي يسبق العكس. القاعدة التاريخية: فعّالة حتى
    # تاريخ عكسها ثم تسقط — نفس قاعدة المرتجعات والإيصالات.
    if as_of_date is not None:
        candidates = list(
            FxInvoiceRevaluation.objects.filter(
                **{field: invoice_id},
                status=FxInvoiceRevaluation.Status.POSTED,
                as_of_date__lte=as_of_date,
            )
            .filter(Q(journal_entry__isnull=True) | Q(journal_entry__status__in=EFFECTIVE_STATUSES))
            .select_related("journal_entry")
        )
        flips = journal_reversal_flips([row.journal_entry_id for row in candidates])
        rows = [
            row
            for row in candidates
            if entry_active_as_of(
                row.journal_entry_id,
                flips,
                as_of_date,
                entry_status=row.journal_entry.status if row.journal_entry_id else None,
            )
        ]
    else:
        rows = FxInvoiceRevaluation.objects.filter(
            **{field: invoice_id},
            status=FxInvoiceRevaluation.Status.POSTED,
            journal_entry__status=JournalEntry.Status.POSTED,
        )
    return _to_cents(sum((r.difference for r in rows), Decimal("0")))


def reclassify_settled_unrealized_fx(
    *, company, unrealized, entry_date, settlement_entry, user=None, branch=None, label=""
):
    """نقل فروق إعادة التقييم غير المحققة التي خرجت بالسداد إلى المحققة.

    إعادة التقييم ترحّل الفرق على 4720/5720 (غير محقق). عند سداد الفاتورة
    يخرج هذا الجزء من الميزانية، فيبقى في حساب غير محقق إلى الأبد لو لم
    يُنقل — والحساب غير المحقق لا بد أن يُصفَّر عند تحققه.
    ``unrealized`` موجب = ربح غير محقق: مدين 4720 / دائن 4710، وسالب:
    مدين 5710 / دائن 5720. القيد لا يمسّ الميزانية ولا الضرائب.
    """
    amount = _to_cents(Decimal(unrealized or 0))
    if amount == 0:
        return None
    from accounting.services import post_journal

    unrealized_gain = unrealized_fx_gain_account(company)
    unrealized_loss = unrealized_fx_loss_account(company)
    realized_gain = linked_account(company, "realized_fx_gain_account")
    realized_loss = linked_account(company, "realized_fx_loss_account")
    if amount > 0:
        lines = [
            {"account": unrealized_gain, "debit": amount, "credit": Decimal("0")},
            {"account": realized_gain, "debit": Decimal("0"), "credit": amount},
        ]
    else:
        lines = [
            {"account": realized_loss, "debit": -amount, "credit": Decimal("0")},
            {"account": unrealized_loss, "debit": Decimal("0"), "credit": -amount},
        ]
    return post_journal(
        company=company,
        entry_date=entry_date,
        description=f"تحقق فروق عملة غير محققة {label}".strip(),
        lines=lines,
        source_type="fx_unrealized_reclass",
        source_id=str(settlement_entry.pk),
        created_by=user,
        branch=branch,
    )


def reverse_settled_unrealized_fx(settlement_entry, reversal, *, user=None):
    """Undo only the reclassification explicitly associated with this settlement."""
    from accounting.models import JournalEntry
    from accounting.services import reverse_journal

    entries = JournalEntry.objects.filter(
        company_id=settlement_entry.company_id,
        source_type="fx_unrealized_reclass",
        source_id=str(settlement_entry.pk),
        status=JournalEntry.Status.POSTED,
        reversal_of__isnull=True,
    ).order_by("pk")
    for entry in entries:
        reversal_entry = reverse_journal(entry, created_by=user, entry_date=reversal.entry_date)
        log_action(
            user=user,
            company=entry.company,
            action="reverse",
            resource_type="fx_unrealized_reclass",
            object_id=entry.pk,
            label=entry.number,
            details={
                "settlement_entry": settlement_entry.pk,
                "reversal_entry": reversal_entry.number,
                "settlement_reversal": reversal.pk,
            },
        )


def _settled_revaluation_portion(kind, invoice_id, as_of_date=None):
    """جزء فروق إعادة التقييم الذي خرج مع تحصيلات/دفعات سابقة على الفاتورة.

    كل تخصيص مخزَّن يحفظ القيمة الدفترية المسددة (carrying_settled)
    وجزء المستحق الأصلي المسدد (settled_base)؛ الفرق بينهما هو نصيب
    التخصيص من فروق إعادة التقييم. يُطرح من الفرق التراكمي عند حساب
    القيمة الدفترية للمتبقي — وإلا عُدَّ الفرق المسدَّد مرتين: مرة في
    التحصيل ومرة في إعادة التقييم التالية (أو في التحصيل التالي).
    الصفوف القديمة بلا carrying_settled تُستبعد (سلوك ما قبل الإصلاح).
    as_of_date اختياري: تخصيصات إيصال/دفعة حتى ذلك التاريخ فقط.
    تخصيصات إيصال/دفعة قيدها غير فعّال (عُكس من دفتر اليومية)
    مستثناة بنفس معيار احتساب الرصيد — أثرها المحاسبي ملغًى،
    فلا يخرج نصيبها من الفرق مع تسوية لم تعد قائمة.
    """
    if kind == "SALES":
        from retail.models import ReceiptAllocation

        rows = ReceiptAllocation.objects.filter(invoice_id=invoice_id).filter(
            effective_linked_journal_q("receipt__treasury_transaction__journal_entry")
        )
        if as_of_date is not None:
            rows = rows.filter(receipt__receipt_date__lte=as_of_date)
    else:
        from purchasing.models import PaymentAllocation

        rows = PaymentAllocation.objects.filter(invoice_id=invoice_id, payment__status="POSTED").filter(
            effective_linked_journal_q("payment__treasury_transaction__journal_entry")
        )
        if as_of_date is not None:
            rows = rows.filter(payment__payment_date__lte=as_of_date)
    total = Decimal("0")
    for row in rows:
        if row.carrying_settled is not None and row.settled_base is not None:
            total += row.carrying_settled - row.settled_base
    if kind == "SALES":
        # تخصيصات الدفعات المقدمة على الفاتورة سداد كتحصيل الإيصال: نصيبها
        # من فروق إعادة التقييم يخرج معها فلا يعود إلى المتبقي.
        from retail.models import CustomerAdvanceAllocation

        advance_rows = CustomerAdvanceAllocation.objects.filter(invoice_id=invoice_id).filter(
            effective_linked_journal_q("journal_entry")
        )
        if as_of_date is not None:
            advance_rows = advance_rows.filter(allocation_date__lte=as_of_date)
        for row in advance_rows:
            if row.carrying_settled is not None and row.settled_base is not None:
                total += row.carrying_settled - row.settled_base
    else:
        # استهلاك دفعات الموردين المقدمة على فاتورة الشراء: نفس القاعدة.
        from purchasing.models import SupplierAdvanceConsumption

        consumption_rows = SupplierAdvanceConsumption.objects.filter(invoice_id=invoice_id, reversed=False).filter(
            effective_linked_journal_q("journal_entry")
        )
        if as_of_date is not None:
            consumption_rows = consumption_rows.filter(consumption_date__lte=as_of_date)
        for row in consumption_rows:
            if row.carrying_settled is not None and row.settled_base is not None:
                total += row.carrying_settled - row.settled_base
    return _to_cents(total)


def invoice_revaluation_preview(company: Company, currency: Currency, as_of_date, branch=None):
    """معاينة إعادة تقييم كل ذمة مفتوحة بعملة أجنبية — بلا ترحيل.

    فواتير بيع/شراء مفتوحة + ذمم موردي شحنات استيراد مستلمة (FT-2):
    الشحنة ليست فاتورة شراء، فكانت ذمتها على 2000 خارج إعادة
    التقييم ويظهر فرقها كله عند السداد في سنة تالية.
    """
    if currency.pk == company.currency_id:
        raise ValueError("عملة الشركة الأساسية لا تُعاد تقييمها.")
    rate = get_rate_for_date(company, currency, as_of_date)
    if rate is None:
        raise ValueError(f"لا يوجد سعر صرف لـ {currency.code} في {as_of_date} — أدخل سعر الصرف أولًا.")
    from purchasing.models import PurchaseInvoice
    from purchasing.services import purchase_invoice_payment_map
    from retail.models import SalesInvoice
    from retail.services import sales_invoice_payment_map

    from .models import FxInvoiceRevaluation

    later = FxInvoiceRevaluation.objects.filter(
        company=company,
        currency=currency,
        status=FxInvoiceRevaluation.Status.POSTED,
        as_of_date__gt=as_of_date,
    )
    if branch is not None:
        later = later.filter(
            Q(sales_invoice__branch=branch) | Q(purchase_invoice__branch=branch) | Q(shipment__branch=branch)
        )
    if later.exists():
        raise ValueError("توجد إعادة تقييم فواتير مرحّلة بتاريخ أحدث — لا يمكن التشغيل بتاريخ أقدم منها.")

    sales_qs = SalesInvoice.objects.filter(
        company=company,
        currency=currency,
        status=SalesInvoice.Status.POSTED,
        invoice_date__lte=as_of_date,
    )
    purchases_qs = PurchaseInvoice.objects.filter(
        company=company,
        currency=currency,
        status=PurchaseInvoice.Status.POSTED,
        invoice_date__lte=as_of_date,
    )
    if branch is not None:
        sales_qs = sales_qs.filter(branch=branch)
        purchases_qs = purchases_qs.filter(branch=branch)
    sales = list(sales_qs.select_related("customer").order_by("invoice_date", "id"))
    purchases = list(purchases_qs.select_related("supplier").order_by("invoice_date", "id"))
    sales_map = sales_invoice_payment_map(company, sales, as_of_date=as_of_date) if sales else {}
    purchase_map = purchase_invoice_payment_map(company, purchases, as_of_date=as_of_date) if purchases else {}
    # متبقي الفاتورة الأصلي (قبل فروق إعادة التقييم) من مساعد القيمة
    # الدفترية — خريطة السداد نفسها تعرض المتبقي بالقيمة الدفترية.
    from purchasing.services import _invoice_carrying_remaining

    purchase_original = {}
    for _supplier_id in {inv.supplier_id for inv in purchases}:
        from partners.models import Supplier as _Supplier

        _supplier = _Supplier.objects.get(pk=_supplier_id)
        _carrying = _invoice_carrying_remaining(company, _supplier, as_of_date=as_of_date)
        _carrying.pop("_opening_consumed", None)
        purchase_original.update(_carrying)

    details = []
    for kind, invoices, pay_map, partner_attr in (
        ("SALES", sales, sales_map, "customer"),
        ("PURCHASE", purchases, purchase_map, "supplier"),
    ):
        for inv in invoices:
            if kind == "PURCHASE":
                remaining_base = purchase_original.get(inv.pk, (Decimal("0"), Decimal("0"), Decimal("0")))[2]
            else:
                remaining_base = pay_map.get(inv.pk, {}).get("remaining_amount", Decimal("0"))
            if remaining_base <= 0:
                continue
            owed_base_original = _to_cents(inv.total - (inv.wht_amount or Decimal("0")))
            owed_fc = _to_cents(inv.total_fc - (inv.wht_amount_fc or Decimal("0")))
            if owed_base_original <= 0 or owed_fc <= 0:
                continue
            remaining_fc = _to_cents(owed_fc * remaining_base / owed_base_original)
            if remaining_fc <= 0:
                continue
            cumulative = _cumulative_invoice_difference(kind, inv.pk, as_of_date=as_of_date)
            # القيمة الدفترية للمتبقي = الأصلي المتبقي + الفرق التراكمي
            # مطروحًا منه نصيب التسويات السابقة من الفرق — ونصيب
            # المرتجعات السابقة منه (شراء أجنبي): مرتجع خفّض الذمة
            # بقيمته الدفترية فخرج نصيبه من الفرق معه، وإلا عُدّ مرتين.
            from purchasing.services import _returned_revaluation_portion
            from retail.services import _sales_returned_revaluation_portion

            returned_portion = (
                _returned_revaluation_portion(inv, as_of_date=as_of_date)
                if kind == "PURCHASE"
                else _sales_returned_revaluation_portion(inv, as_of_date=as_of_date)
            )
            carrying = _to_cents(
                remaining_base
                + cumulative
                - _settled_revaluation_portion(kind, inv.pk, as_of_date=as_of_date)
                - returned_portion
            )
            target = _to_cents(remaining_fc * rate)
            diff = _to_cents(target - carrying)
            partner = getattr(inv, partner_attr, None)
            details.append(
                {
                    "invoice_kind": kind,
                    "invoice_id": inv.pk,
                    "invoice_number": inv.number,
                    "partner_name": partner.name if partner else "",
                    "invoice_date": str(inv.invoice_date),
                    "account_code": (
                        customer_control_account(company).code
                        if kind == "SALES"
                        else supplier_control_account(company).code
                    ),
                    "original_rate": str(inv.exchange_rate),
                    "remaining_fc": str(remaining_fc),
                    "remaining_base_original": str(_to_cents(remaining_base)),
                    "cumulative_difference": str(cumulative),
                    "carrying_base": str(carrying),
                    "target_base": str(target),
                    "difference": str(diff),
                }
            )
    # FT-2: ذمم موردي شحنات الاستيراد المستلمة بعملة أجنبية — التزام
    # على 2000 كفاتورة الشراء. المستلم حتى تاريخ الإقفال فقط (قيد
    # الاستلام بتاريخه)، والسدادات حتى التاريخ نفسه تخرج من المتبقي.
    from foreigntrade.models import Shipment
    from foreigntrade.services import shipment_supplier_carrying

    shipments_qs = Shipment.objects.filter(
        company=company,
        currency=currency,
        direction=Shipment.Direction.IMPORT,
        received_at__isnull=False,
        journal_entry__isnull=False,
        journal_entry__entry_date__lte=as_of_date,
        journal_entry__status="POSTED",
    ).exclude(status=Shipment.Status.CANCELLED)
    if branch is not None:
        shipments_qs = shipments_qs.filter(branch=branch)
    for shipment in shipments_qs.select_related("supplier", "journal_entry").order_by("id"):
        carrying_state = shipment_supplier_carrying(shipment, as_of_date=as_of_date)
        remaining_fc = carrying_state["remaining_fc"]
        if remaining_fc <= 0:
            continue
        carrying = carrying_state["carrying_base"]
        target = _to_cents(remaining_fc * rate)
        details.append(
            {
                "invoice_kind": "SHIPMENT",
                "invoice_id": shipment.pk,
                "invoice_number": shipment.display_number,
                "partner_name": shipment.supplier.name if shipment.supplier_id else "",
                "invoice_date": str(shipment.journal_entry.entry_date),
                "account_code": supplier_control_account(company).code,
                "original_rate": str(shipment.exchange_rate),
                "remaining_fc": str(remaining_fc),
                "remaining_base_original": str(carrying_state["remaining_original_base"]),
                "cumulative_difference": str(carrying_state["cumulative_difference"]),
                "carrying_base": str(carrying),
                "target_base": str(target),
                "difference": str(_to_cents(target - carrying)),
            }
        )
    return {
        "currency": currency.code,
        "currency_name": currency.name_ar,
        "rate": str(rate),
        "as_of_date": str(as_of_date),
        "scope": "open_fc_invoices",
        "account_level_scope": list(REVALUABLE_ACCOUNTS),
        "details": details,
        "total_difference": str(_to_cents(sum((Decimal(d["difference"]) for d in details), Decimal("0")))),
        "invoices_with_difference": sum(1 for d in details if Decimal(d["difference"]) != 0),
    }


def sales_invoice_carrying(company: Company, invoice, as_of_date):
    """حالة القيمة الدفترية لفاتورة بيع أجنبية في تاريخ: (المتبقي بالأجنبي، القيمة الدفترية).

    نفس معادلة سطر فاتورة البيع في معاينة إعادة التقييم: المتبقي الأصلي
    بالأساسي (من خريطة السداد) + الفرق التراكمي − نصيب التسويات السابقة −
    نصيب المرتجعات السابقة. يستخدمها ترحيل المرتجع ليأخذ نصيبه من الفرق
    من نفس الأرقام التي ستُحسب بها إعادة التقييم التالية.
    """
    from retail.services import _sales_returned_revaluation_portion, sales_invoice_payment_map

    pay_map = sales_invoice_payment_map(company, [invoice], as_of_date=as_of_date)
    remaining_base = pay_map.get(invoice.pk, {}).get("remaining_amount", Decimal("0"))
    owed_base_original = _to_cents(invoice.total - (invoice.wht_amount or Decimal("0")))
    owed_fc = _to_cents(invoice.total_fc - (invoice.wht_amount_fc or Decimal("0")))
    if owed_base_original <= 0 or owed_fc <= 0:
        return Decimal("0"), Decimal("0")
    remaining_fc = _to_cents(owed_fc * remaining_base / owed_base_original)
    if remaining_fc <= 0:
        return Decimal("0"), Decimal("0")
    carrying = _to_cents(
        remaining_base
        + _cumulative_invoice_difference("SALES", invoice.pk, as_of_date=as_of_date)
        - _settled_revaluation_portion("SALES", invoice.pk, as_of_date=as_of_date)
        - _sales_returned_revaluation_portion(invoice, as_of_date=as_of_date)
    )
    return remaining_fc, carrying


def revalue_open_invoices(company: Company, currency: Currency, as_of_date, user=None, branch=None):
    """ترحيل فروق إعادة تقييم الفواتير المفتوحة: قيد لكل فاتورة.

    بيع (ذمة مدينة): فرق موجب مدين 1100/دائن 4710، وسالب مدين
    5710/دائن 1100. شراء (التزام): فرق موجب (الالتزام زاد) مدين
    5710/دائن 2000، وسالب مدين 2000/دائن 4710. فرق صفر (نفس السعر)
    لا قيد ولا صف. يعيد (rows, preview)."""
    from django.db import transaction

    from .models import FxInvoiceRevaluation

    rows = []
    with transaction.atomic():
        # قفل (شركة، عملة) ثم إعادة المعاينة: تشغيل متزامن ينتظر
        # التزام الأول ويرى فروقه، فلا تُرحَّل فروق الفواتير مرتين.
        _lock_revaluation(company, currency)
        preview = invoice_revaluation_preview(company, currency, as_of_date, branch=branch)
        for d in preview["details"]:
            diff = Decimal(d["difference"])
            if diff == 0:
                continue
            # إعادة تحقق بعد القفل: فاتورة أُعيد تقييمها في التاريخ
            # نفسه بصف مرحّل لا تُرحَّل ثانيةً (يقابل قيد التفرد).
            already = FxInvoiceRevaluation.objects.filter(
                company=company,
                as_of_date=as_of_date,
                status=FxInvoiceRevaluation.Status.POSTED,
                **(
                    {"sales_invoice_id": d["invoice_id"]}
                    if d["invoice_kind"] == "SALES"
                    else {"shipment_id": d["invoice_id"]}
                    if d["invoice_kind"] == "SHIPMENT"
                    else {"purchase_invoice_id": d["invoice_id"]}
                ),
            ).exists()
            if already:
                continue
            kind = d["invoice_kind"]
            account = get_or_create_account(company, d["account_code"])
            # غير محقق: رصيد قائم لم يُسدد بعد. يُنقل إلى 4710/5710
            # عند السداد (reclassify_settled_unrealized_fx).
            gain = unrealized_fx_gain_account(company)
            loss = unrealized_fx_loss_account(company)
            amount = abs(diff)
            if kind == "SALES":
                lines = (
                    [
                        {"account": account, "debit": amount, "credit": Decimal("0")},
                        {"account": gain, "debit": Decimal("0"), "credit": amount},
                    ]
                    if diff > 0
                    else [
                        {"account": loss, "debit": amount, "credit": Decimal("0")},
                        {"account": account, "debit": Decimal("0"), "credit": amount},
                    ]
                )
            else:
                lines = (
                    [
                        {"account": loss, "debit": amount, "credit": Decimal("0")},
                        {"account": account, "debit": Decimal("0"), "credit": amount},
                    ]
                    if diff > 0
                    else [
                        {"account": account, "debit": amount, "credit": Decimal("0")},
                        {"account": gain, "debit": Decimal("0"), "credit": amount},
                    ]
                )
            # فرع الفاتورة المعاد تقييمها — حتى يبقى ميزان الفرع
            # متفقًا مع كشف الفرع بعد إعادة التقييم (الفاتورة نفسها
            # بفرعها، والفرق بلا فرع كان سيُسقط من ميزان الفرع).
            if kind == "SALES":
                from retail.models import SalesInvoice as _SI

                inv_branch = _SI.objects.filter(pk=d["invoice_id"]).values_list("branch_id", flat=True).first()
            elif kind == "SHIPMENT":
                from foreigntrade.models import Shipment as _Shipment

                inv_branch = _Shipment.objects.filter(pk=d["invoice_id"]).values_list("branch_id", flat=True).first()
            else:
                from purchasing.models import PurchaseInvoice as _PI

                inv_branch = _PI.objects.filter(pk=d["invoice_id"]).values_list("branch_id", flat=True).first()
            entry = post_journal(
                company=company,
                entry_date=as_of_date,
                description=(
                    f"إعادة تقييم {'شحنة استيراد' if kind == 'SHIPMENT' else 'فاتورة بيع' if kind == 'SALES' else 'فاتورة شراء'} "
                    f"{d['invoice_number']} ({currency.code} بسعر {preview['rate']})"
                ),
                lines=lines,
                source_type="fx_invoice_revaluation",
                source_id=f"{kind}:{d['invoice_id']}:{as_of_date}",
                created_by=user,
                branch=inv_branch,
            )
            row = FxInvoiceRevaluation.objects.create(
                company=company,
                currency=currency,
                invoice_kind=kind,
                sales_invoice_id=d["invoice_id"] if kind == "SALES" else None,
                purchase_invoice_id=d["invoice_id"] if kind == "PURCHASE" else None,
                shipment_id=d["invoice_id"] if kind == "SHIPMENT" else None,
                as_of_date=as_of_date,
                rate=Decimal(preview["rate"]),
                remaining_fc=Decimal(d["remaining_fc"]),
                carrying_base_before=Decimal(d["carrying_base"]),
                target_base=Decimal(d["target_base"]),
                difference=diff,
                cumulative_difference=_to_cents(Decimal(d["cumulative_difference"]) + diff),
                journal_entry=entry,
                created_by=user,
            )
            rows.append(row)
        if rows:
            log_action(
                user=user,
                company=company,
                action="post",
                resource_type="fx_invoice_revaluation",
                object_id=rows[0].pk,
                label=f"{currency.code} {as_of_date}",
                details={
                    "currency": currency.code,
                    "rate": preview["rate"],
                    "as_of_date": str(as_of_date),
                    "invoices": len(rows),
                    "total_difference": preview["total_difference"],
                },
            )
    return rows, preview


def reverse_invoice_revaluation(row_id, *, user=None):
    """عكس إعادة تقييم فاتورة واحدة بعكس قيدها (اتفاق effective lines).

    بعد العكس يخرج فرقها من التراكمي، فإعادة التشغيل بالسعر نفسه
    ترحّل الفرق من جديد — بلا شطب صامت."""
    from django.db import transaction

    from accounting.models import JournalEntry
    from accounting.services import reverse_journal

    from .models import FxInvoiceRevaluation

    with transaction.atomic():
        row = (
            FxInvoiceRevaluation.objects.select_for_update(of=("self",))
            .select_related("journal_entry", "company")
            .get(pk=row_id)
        )
        if row.status != FxInvoiceRevaluation.Status.POSTED:
            raise ValueError("إعادة التقييم هذه معكوسة بالفعل.")
        if row.journal_entry is None or row.journal_entry.status != JournalEntry.Status.POSTED:
            raise ValueError("قيد إعادة التقييم ليس مرحّلًا (ربما عُكس من القيود) — راجع المستندات.")
        reversal = reverse_journal(row.journal_entry, created_by=user)
        row.status = FxInvoiceRevaluation.Status.REVERSED
        row.reversal_journal = reversal
        row.save(update_fields=["status", "reversal_journal"])
        log_action(
            user=user,
            company=row.company,
            action="reverse",
            resource_type="fx_invoice_revaluation",
            object_id=row.pk,
            label=str(row),
            details={"difference": str(row.difference)},
        )
        return row


def settled_invoice_fx(
    company,
    *,
    kind,
    invoice,
    cash_amount,
    settlement_date,
    remaining_base_original,
    amount_fc=None,
):
    """فرق عملة محقق عند سداد جزء من فاتورة أجنبية مخصصة صراحةً.

    القيمة الدفترية للجزء المسدد = (المتبقي بالأساسي الأصلي + فروق
    إعادة التقييم التراكمية غير المعكوسة − نصيب السداد السابق من الفرق
    − نصيب المرتجعات السابقة من الفرق) بنسبة المبلغ الأجنبي
    المسدد إلى المتبقي الأجنبي. المبلغ الأجنبي المسدد من amount_fc
    الصريح إن وُجد، وإلا النقد المدفوع ÷ سعر الصرف الفعّال في تاريخ
    السداد. بلا سعر ولا مبلغ أجنبي صريح لا يمكن تحديد القيمة
    الدفترية فيُعاد None ويبقى السداد كما كان (موثق في مسار الدفع).

    يعيد dict: fc_settled, carrying_settled, settled_original_base
    (جزء المستحق الأصلي بالأساسي الذي أُقفل)، realized_signed =
    النقد − القيمة الدفترية (للمورد: موجب = خسارة محققة؛ للعميل:
    موجب = ربح محقق).
    """
    if not invoice.currency_id or invoice.currency_id == company.currency_id:
        return None
    cash_amount = _to_cents(cash_amount)
    remaining_base_original = _to_cents(remaining_base_original)
    owed_base_original = _to_cents(invoice.total - (invoice.wht_amount or Decimal("0")))
    owed_fc = _to_cents(invoice.total_fc - (invoice.wht_amount_fc or Decimal("0")))
    if owed_base_original <= 0 or owed_fc <= 0 or remaining_base_original <= 0:
        return None
    remaining_fc = _to_cents(owed_fc * remaining_base_original / owed_base_original)
    if remaining_fc <= 0:
        return None
    if amount_fc is not None and Decimal(str(amount_fc)) > 0:
        fc_settled = _to_cents(amount_fc)
        rate = cash_amount / fc_settled if fc_settled else None
    else:
        rate = get_rate_for_date(company, invoice.currency, settlement_date)
        if rate is None or rate <= 0:
            return None
        fc_settled = _to_cents(cash_amount / rate)
    if fc_settled <= 0:
        return None
    if fc_settled > remaining_fc + CENT:
        raise ValueError(
            f"المبلغ الأجنبي المسدد ({fc_settled} {invoice.currency.code}) "
            f"يتجاوز المتبقي على الفاتورة {invoice.number} ({remaining_fc})."
        )
    fc_settled = min(fc_settled, remaining_fc)
    cumulative = _cumulative_invoice_difference(kind, invoice.pk)
    # نصيب المرتجعات السابقة من فروق إعادة التقييم خرج معها: المرتجع
    # خفّض الذمة بقيمته الدفترية لا بصافي المرتجع الأصلي. بلا طرحه هنا
    # تُحسب القيمة الدفترية للمتبقي أعلى من الواقع، فيسجّل السداد فرقًا
    # وهميًا ويبقى على 1100/2000 رصيد لا يقابله كشف ولا أعمار (البند ١٣).
    if kind == "SALES":
        from retail.services import _sales_returned_revaluation_portion

        returned_portion = _sales_returned_revaluation_portion(invoice)
    else:
        from purchasing.services import _returned_revaluation_portion

        returned_portion = _returned_revaluation_portion(invoice)
    carrying_before = _to_cents(
        remaining_base_original + cumulative - _settled_revaluation_portion(kind, invoice.pk) - returned_portion
    )
    if fc_settled == remaining_fc:
        carrying_settled = carrying_before
        settled_original_base = remaining_base_original
    else:
        ratio = fc_settled / remaining_fc
        carrying_settled = _to_cents(carrying_before * ratio)
        settled_original_base = _to_cents(remaining_base_original * ratio)
    return {
        "fc_settled": fc_settled,
        "rate": rate,
        "carrying_settled": carrying_settled,
        "settled_original_base": settled_original_base,
        "realized_signed": _to_cents(cash_amount - carrying_settled),
    }
