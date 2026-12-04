"""خدمات العملات الأجنبية: سعر الصرف الفعّال والتحويل وإعادة التقييم.

القاعدة: الدفاتر والتقارير كلها بالعملة الأساسية؛ المبالغ الأجنبية
تُحفظ على القيود والفواتير للعرض والتتبع، وتُحوَّل للأساسي بسعر
الصرف الفعّال في تاريخ المستند (HALF_UP للقرش).
"""
from decimal import Decimal, ROUND_HALF_UP

from django.db import models as dj_models
from django.db.models import Sum

from accounting.services import (
    effective_journal_lines, get_account, get_or_create_account, post_journal,
)
from audit.services import log_action
from core.models import Company, Currency

CENT = Decimal("0.01")

# الحسابات التي تُعاد تقييم أرصدتها الأجنبية: بنك وعملاء ومورّدون.
REVALUABLE_ACCOUNTS = ("1010", "1100", "2000")


def _to_cents(value: Decimal) -> Decimal:
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def get_rate_for_date(company: Company, currency: Currency, on_date):
    """سعر الصرف الفعّال في تاريخ: أحدث سعر بتاريخ ≤ التاريخ، أو None."""
    if currency.pk == company.currency_id:
        return Decimal("1")
    from .models import ExchangeRate

    row = (
        ExchangeRate.objects.filter(
            company=company, currency=currency, rate_date__lte=on_date,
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
        raise ValueError(
            f"لا يوجد سعر صرف لـ {currency.code} في {on_date} — "
            "أدخل سعر الصرف أولًا.")
    return currency, Decimal(rate)


def split_invoice_totals(company: Company, currency, rate,
                         subtotal_fc, discount_fc, tax_fc, total_fc) -> dict:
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


def revaluation_preview(company: Company, currency: Currency, as_of_date):
    """معاينة إعادة التقييم بلا ترحيل: الفرق لكل حساب بعملة أجنبية.

    الفرق = (الرصيد الأجنبي × السعر الحالي) − الرصيد الأساسي المسجَّل
    من قيود تلك العملة — موجبًا يعني قيمة الحساب يجب أن تزيد.
    """
    rate = get_rate_for_date(company, currency, as_of_date)
    if rate is None:
        raise ValueError(
            f"لا يوجد سعر صرف لـ {currency.code} في {as_of_date} — "
            "أدخل سعر الصرف أولًا.")
    # الرصيد الأجنبي من قيود تلك العملة فقط؛ أما الرصيد الأساسي
    # فيُحسب من كل القيود الفعّالة على الحساب (بما فيها قيود إعادة
    # التقييم السابقة — وهي بعملة الشركة — حتى لا يُرحَّل الفرق
    # نفسه مرتين عند إعادة التشغيل).
    fc_lines = effective_journal_lines(company).filter(
        entry__currency=currency,
        entry__entry_date__lte=as_of_date,
        account__code__in=REVALUABLE_ACCOUNTS,
    )
    base_lines = effective_journal_lines(company).filter(
        entry__entry_date__lte=as_of_date,
        account__code__in=REVALUABLE_ACCOUNTS,
    )
    fc_grouped = {
        row["account__code"]: row
        for row in (
            fc_lines.values("account__code", "account__name_ar", "account__kind")
            .annotate(
                debit_fc=Sum("debit_fc"), credit_fc=Sum("credit_fc"),
            )
            .order_by("account__code")
        )
    }
    base_grouped = {
        row["account__code"]: row
        for row in (
            base_lines.values("account__code")
            .annotate(debit=Sum("debit"), credit=Sum("credit"))
        )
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
        details.append({
            "account_code": code,
            "account_name": row["account__name_ar"],
            "kind": kind,
            "balance_fc": str(fc_net),
            "balance_base": str(base_net),
            "target_base": str(target),
            "difference": str(diff),
        })
        total_diff += diff
    return {
        "currency": currency.code,
        "currency_name": currency.name_ar,
        "rate": str(rate),
        "as_of_date": str(as_of_date),
        "details": details,
        "total_difference": str(_to_cents(total_diff)),
    }


def revalue_currency(company: Company, currency: Currency, as_of_date, user=None):
    """إعادة تقييم أرصدة عملة أجنبية: قيد واحد متوازن بفروق الصرف.

    الفرق الموجب: الأصل يزيد (مدين الحساب / دائن 4710 أرباح فروق عملة)،
    والخصم يزيد (مدين 5710 خسائر فروق عملة / دائن الحساب) — والعكس
    للفرق السالب. القيد قابل للعكس كأي قيد (اتفاق REVERSED يُحتسب).
    إعادة التشغيل بلا تغيّر في السعر لا ترحّل شيئًا (الفرق صفر).
    """
    preview = revaluation_preview(company, currency, as_of_date)
    if not preview["details"]:
        return None, preview
    entry_lines = []
    for d in preview["details"]:
        diff = Decimal(d["difference"])
        account = get_account(company, d["account_code"])
        if d["kind"] in ("liability", "equity", "revenue"):
            # خصم: زيادة قيمته خسارة، ونقصها ربح.
            if diff > 0:
                entry_lines.append({"account": get_or_create_account(company, "5710"),
                                    "debit": diff, "credit": Decimal("0")})
                entry_lines.append({"account": account,
                                    "debit": Decimal("0"), "credit": diff})
            else:
                entry_lines.append({"account": account,
                                    "debit": -diff, "credit": Decimal("0")})
                entry_lines.append({"account": get_or_create_account(company, "4710"),
                                    "debit": Decimal("0"), "credit": -diff})
        else:
            # أصل: زيادة قيمته ربح، ونقصها خسارة.
            if diff > 0:
                entry_lines.append({"account": account,
                                    "debit": diff, "credit": Decimal("0")})
                entry_lines.append({"account": get_or_create_account(company, "4710"),
                                    "debit": Decimal("0"), "credit": diff})
            else:
                entry_lines.append({"account": get_or_create_account(company, "5710"),
                                    "debit": -diff, "credit": Decimal("0")})
                entry_lines.append({"account": account,
                                    "debit": Decimal("0"), "credit": -diff})
    entry = post_journal(
        company=company,
        entry_date=as_of_date,
        description=f"إعادة تقييم {currency.code} بسعر {preview['rate']} في {as_of_date}",
        lines=entry_lines,
        source_type="fx_revaluation",
        source_id=f"{currency.code}:{as_of_date}",
        created_by=user,
    )
    log_action(user=user, company=company, action="post",
               resource_type="fx_revaluation", object_id=entry.pk,
               label=entry.number,
               details={"currency": currency.code, "rate": preview["rate"],
                        "as_of_date": str(as_of_date),
                        "total_difference": preview["total_difference"]})
    return entry, preview
