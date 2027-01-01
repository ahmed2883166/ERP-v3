"""خدمات الضرائب: خصم المنبع وإقرار القيمة المضافة.

- خصم المنبع: على صافي فاتورة الشراء قبل الضريبة (المعتاد المصري)؛
  وعلى فاتورة البيع الآجل بالطريقة نفسها (يخصمها العميل منا).
- إقرار القيمة المضافة: يُملأ من الفواتير المرحّلة فقط (من ملخص
  ضريبة المبيعات نفسه)؛ التقديم ينشئ سجل تقديم في التقويم الضريبي
  (فيوقف تنبيه الفترة)، والتسوية قيد منفصل صريح.
"""

import calendar
import datetime
import math
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django.core.exceptions import ValidationError
from django.db import models as dj_models
from django.db import transaction
from django.utils import timezone

from accounting.services import post_journal, tax_settlement_difference_account, vat_account, withholding_tax_account
from audit.services import log_action
from core.country_features import is_feature_available
from core.dates_ar import fmt_date_ar
from core.models import Company
from .models import (
    TaxCode,
    VatFilingPenaltyPolicy,
    VatReturn,
    VatReturnAmendment,
    VatReturnPayment,
    WithholdingTaxRate,
)
from core.clock import today as clock_today, local_date

CENT = Decimal("0.01")
VAT_FILED_STATUSES = (
    VatReturn.Status.SUBMITTED,
    VatReturn.Status.SETTLED,
    VatReturn.Status.OFFSET,
    VatReturn.Status.REFUND,
)


def assert_period_not_filed(company, entry_date, *, allow_vat_return=None):
    """منع الترحيل بتاريخ داخل فترة إقرار قيمة مضافة مقدَّم.

    بعد تقديم الإقرار تصبح أرقام فترته نهائية؛ قيد جديد بتاريخ
    داخلها كان يغيّر الدفاتر دون أن ينعكس في الإقرار المقدَّم.
    التصحيح يُرحَّل في فترة لاحقة غير مقدَّمة. ``allow_vat_return``
    استثناء صريح لقيد يخص هذا الإقرار نفسه (كالتسوية) فلا يحجبه
    إقراره، لكنه لا يفتح الباب أمام إقرار آخر مقدَّم متداخل.
    """
    filed = VatReturn.objects.filter(
        company=company,
        status__in=VAT_FILED_STATUSES,
        period_start__lte=entry_date,
        period_end__gte=entry_date,
    )
    if allow_vat_return is not None:
        filed = filed.exclude(pk=getattr(allow_vat_return, "pk", allow_vat_return))
    vat_return = filed.order_by("period_start", "pk").first()
    if vat_return is not None:
        label = vat_return.period_key or f"{vat_return.period_start:%Y-%m}"
        raise ValidationError(
            f"لا يمكن الترحيل بتاريخ {fmt_date_ar(entry_date)} داخل فترة إقرار القيمة المضافة "
            f"المقدَّم {label} ({fmt_date_ar(vat_return.period_start)} إلى {fmt_date_ar(vat_return.period_end)}) — "
            "رحّل التصحيح بتاريخ في فترة لاحقة لم يُقدَّم إقرارها."
        )


def _to_cents(value: Decimal) -> Decimal:
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def _pack_tax_codes(country):
    """أكواد الضريبة القياسية من حزمة البلد.

    المصدر الوحيد صفوف الحزمة: بلد حزمته تعرّف أكوادًا يُبذر له أكواده
    (مصر: القيمة المضافة 14%، السعودية: 15%)، وبلد بلا حزمة أو بلا أكواد
    لا يُبذر له شيء.
    """
    from countries.services import active_pack, tax_codes

    if active_pack(country) is None:
        return []
    return [(row.code, row.name_ar, row.rate, row.category, row.is_recoverable) for row in tax_codes(country)]


def _pack_wht_rates(country):
    """نسب خصم المنبع القياسية من حزمة البلد."""
    from countries.services import active_pack, wht_rates

    if active_pack(country) is None:
        return []
    return [(row.name, row.rate) for row in wht_rates(country)]


def seed_tax_codes(company: Company):
    """بذر الأكواد الضريبية القياسية للشركة من حزمة بلدها (مرة واحدة).

    كل شركة تُبذر بأكواد بلدها من حزمته: مصر 14%، السعودية 15%. شركة بلد
    بلا حزمة أو حزمته بلا أكواد لا يُبذر لها شيء (تُرجع الموجود). لا شرط
    على كود البلد هنا: إضافة بلد = إضافة أكواده في حزمته.
    """
    if not _pack_tax_codes(company.country):
        return TaxCode.objects.filter(company=company, is_active=True)
    existing = set(TaxCode.objects.filter(company=company).values_list("code", flat=True))
    to_create = [
        TaxCode(company=company, code=code, name=name, rate=rate, category=category, is_recoverable=recoverable)
        for code, name, rate, category, recoverable in _pack_tax_codes(company.country)
        if code not in existing
    ]
    TaxCode.objects.bulk_create(to_create)
    return TaxCode.objects.filter(company=company, is_active=True)


def _allocate(total: Decimal, weights: list[Decimal]) -> list[Decimal]:
    """توزيع مبلغ مخزَّن على أوزان بنسبة كل وزن — المجموع يساوي المبلغ
    تمامًا (الباقي من التقريب يذهب لأكبر وزن)."""
    total = _to_cents(total)
    if not weights or sum(weights) <= 0 or total == 0:
        return [Decimal("0.00")] * len(weights)
    raw = [total * w / sum(weights) for w in weights]
    out = [r.quantize(CENT, rounding=ROUND_HALF_UP) for r in raw]
    diff = total - sum(out)
    if diff != 0:
        idx = max(range(len(weights)), key=lambda i: weights[i])
        out[idx] = _to_cents(out[idx] + diff)
    return out


def _allocate_signed(total: Decimal, weights: list[Decimal]) -> list[Decimal]:
    """توزيع مبلغ على أوزان قد تكون إشاراتها مختلطة.

    `_allocate` مبنية على أوزان موجبة ومجموع موجب. في تفصيل الأكواد
    الضريبية قد يختلط الموجب بالسالب داخل الفترة نفسها (فاتورة بيع
    وعكس فاتورة سابقة على كود آخر)، وكان قلب إشارة الأوزان كلها عند
    مجموع سالب يقلب إشارة كل كود فيُحفظ التفصيل خطأً.

    القاعدة هنا: ما دام مجموع الأوزان يحمل إشارة المبلغ، فالتوزيع
    النسبي صحيح كما هو (المعامل `total / sum(weights)` موجب)، سواء
    كانت الأوزان كلها موجبة أو كلها سالبة أو مختلطة. وإلا (مجموع
    صفري أو إشارة معاكسة)، يُحتفظ بصافي كل كود كما هو ويُحمَّل فرق
    التقريب وحده على أكبر وزن مطلقًا — فلا تتغيّر إشارة أي كود.
    """
    total = _to_cents(total)
    if not weights:
        return []
    weights = [_to_cents(w) for w in weights]
    if total == 0:
        return [Decimal("0.00")] * len(weights)
    total_weight = sum(weights)
    if total_weight != 0 and (total_weight > 0) == (total > 0):
        raw = [total * w / total_weight for w in weights]
        out = [r.quantize(CENT, rounding=ROUND_HALF_UP) for r in raw]
        diff = total - sum(out)
        if diff != 0:
            idx = max(range(len(weights)), key=lambda i: abs(weights[i]))
            out[idx] = _to_cents(out[idx] + diff)
        return out
    out = list(weights)
    diff = total - sum(out)
    if diff != 0:
        idx = max(range(len(weights)), key=lambda i: abs(weights[i]))
        out[idx] = _to_cents(out[idx] + diff)
    return out


def _invoice_code_buckets(invoice, lines, header_discount_fc: Decimal):
    """أساس وضريبة كل كود في فاتورة — بعملة الفاتورة، من النسبة
    المخزنة على كل سطر (مصدر الحقيقة)، مع توزيع خصم المستند على
    البنود بنسبة كل بند (نفس قاعدة compute_doc_totals)."""
    subtotal_fc = sum((line.line_total or Decimal("0")) for line in lines)
    subtotal_fc = subtotal_fc.quantize(CENT, rounding=ROUND_HALF_UP)
    # حصص خصم المستند توزَّع بأكبر البواقي عبر `_allocate` — نفس قاعدة
    # compute_doc_totals. تقريب حصة كل سطر على حدة كان يجعل مجموع الحصص
    # مختلفًا عن الخصم بقرش (٣ بنود 33.33 بخصم 1.00: 0.33 لكل سطر = 0.99)،
    # فينحرف أساس كل كود ضريبي عن أرقام الفاتورة وإقرارها.
    line_totals = [(line.line_total or Decimal("0")) for line in lines]
    shares = _allocate(header_discount_fc, line_totals) if header_discount_fc else [Decimal("0.00")] * len(lines)
    buckets = {}
    for line, share in zip(lines, shares):
        base = (line.line_total or Decimal("0")) - share
        tax = (base * (line.tax_rate or Decimal("0")) / Decimal("100")).quantize(CENT, rounding=ROUND_HALF_UP)
        key = line.tax_code_id
        b = buckets.setdefault(key, {"base_fc": Decimal("0"), "tax_fc": Decimal("0"), "invoices": set()})
        b["base_fc"] += base
        b["tax_fc"] += tax
        b["invoices"].add(invoice.pk)
    return buckets


def _code_breakdown(
    company,
    period_start,
    period_end,
    invoice_model,
    line_relation,
    date_field,
    header_discount_attr,
    header_discount_fc_attr=None,
):
    """تفصيل ضريبة فواتير مرحّلة حسب الكود — المبالغ المخزنة على
    الفاتورة تُوزَّع على الأكواد بنسبة أساس كل كود، فتطابق التفصيلة
    إجمالي الإقرار تمامًا. سطور بلا كود في صف «بدون كود ضريبي»."""
    from django.db.models import Sum as _Sum

    from reports.services import _reversed_within_period

    # المستند المعكوس يبقى في فترته — ضريبته أُعلنت حينها — وقيد العكس
    # يُخصم من إقرار شهر العكس (انظر reports.services._reversed_within_period).
    # بلا ذلك كانت التفصيلة حسب الكود تُسقط ضريبة العكس من كل الشهور،
    # فيختلف مجموعها عن صافي vat_preview.
    base_qs = invoice_model.objects.filter(
        company=company,
        status__in=("POSTED", "REVERSED"),
        **{f"{date_field}__gte": period_start, f"{date_field}__lte": period_end},
    )
    invoices = list(base_qs.prefetch_related(f"{line_relation}__tax_code").order_by("pk"))
    reversed_docs = list(_reversed_within_period(invoice_model, company, period_start, period_end))
    reversed_ids = [doc.pk for doc in reversed_docs]
    # إجماليات مخزنة (بالعملة الأساسية) — مرجع المطابقة.
    stored = base_qs.aggregate(base=_Sum("subtotal"), tax=_Sum("tax_total"))
    stored_base = stored["base"] or Decimal("0")
    stored_tax = stored["tax"] or Decimal("0")
    # خصم المستندات التي عُكس قيدها داخل الفترة (مبالغ سالبة).
    if reversed_ids:
        reversed_totals = invoice_model.objects.filter(pk__in=reversed_ids).aggregate(
            base=_Sum("subtotal"), tax=_Sum("tax_total")
        )
        stored_base -= reversed_totals["base"] or Decimal("0")
        stored_tax -= reversed_totals["tax"] or Decimal("0")
    # خصم المستند الكلي (فاتورة البيع فقط) — الأساس الخاضع =
    # الصافي قبل الضريبة بعد خصم المستند.
    header_discount = Decimal("0")
    if header_discount_attr:
        header_discount = base_qs.aggregate(d=_Sum(header_discount_attr))["d"] or Decimal("0")
        if reversed_ids:
            header_discount -= invoice_model.objects.filter(pk__in=reversed_ids).aggregate(
                d=_Sum(header_discount_attr)
            )["d"] or Decimal("0")
    taxable_base = stored_base - header_discount
    merged = {}
    signed_docs = [(doc, 1) for doc in invoices] + [(doc, -1) for doc in reversed_docs]
    for inv, sign in signed_docs:
        lines = list(getattr(inv, line_relation).all())
        if not lines:
            continue
        disc = getattr(inv, header_discount_fc_attr, Decimal("0")) if header_discount_fc_attr else Decimal("0")
        # التحويل للأساسي لكل فاتورة بسعر صرفها قبل التجميع: تجميع
        # أوزان بعملات أجنبية مختلفة (100 يورو و100 دولار) ثم توزيع
        # إجمالي بالجنيه عليها يخلط عملتين بسعرين مختلفين.
        rate = Decimal(str(getattr(inv, "exchange_rate", None) or "1"))
        if getattr(inv, "currency_id", None) in (None, company.currency_id):
            rate = Decimal("1")
        for key, b in _invoice_code_buckets(inv, lines, disc or Decimal("0")).items():
            m = merged.setdefault(key, {"base": Decimal("0"), "tax": Decimal("0"), "invoices": set()})
            m["base"] += sign * b["base_fc"] * rate
            m["tax"] += sign * b["tax_fc"] * rate
            if sign > 0:
                m["invoices"] |= b["invoices"]
            else:
                m["invoices"] -= b["invoices"]
    codes = {c.pk: c for c in TaxCode.objects.filter(company=company, pk__in=[k for k in merged if k is not None])}
    keys = sorted(
        merged, key=lambda k: (codes[k].rate if k in codes else Decimal("0"), codes[k].code if k in codes else "")
    )
    base_weights = [merged[k]["base"] for k in keys]
    tax_weights = [merged[k]["tax"] for k in keys]
    # أوزان بإشارات مختلطة ممكنة: فترة بها فاتورة موجبة على كود وعكس
    # فاتورة سابقة على كود آخر. قلب الإشارة عند مجموع سالب كان يوزّع
    # المبلغ على أوزان بإشارات مقلوبة (فاتورة +100 على 14% وعكس -200
    # على 5% كانت تخرج -33.33 و-66.67 بدل +100.00 و-200.00)، فيُحفظ
    # التفصيل المحفوظ مع الإقرار بأرقام كود خاطئة الإشارة.
    base_alloc = _allocate_signed(taxable_base, base_weights)
    tax_alloc = _allocate_signed(stored_tax, tax_weights)
    rows = []
    for i, key in enumerate(keys):
        code = codes.get(key)
        rows.append(
            {
                "tax_code_id": key,
                "code": code.code if code else None,
                "name": code.name if code else "بدون كود ضريبي",
                "category": code.category if code else None,
                "rate": str(code.rate) if code else None,
                "is_recoverable": code.is_recoverable if code else None,
                "base": str(base_alloc[i]),
                "tax": str(tax_alloc[i]),
                "invoices": len(merged[key]["invoices"]),
            }
        )
    return {
        "rows": rows,
        "total_base": str(_to_cents(taxable_base)),
        "total_tax": str(_to_cents(stored_tax)),
    }


def vat_by_code(company: Company, period_start, period_end) -> dict:
    """إقرار القيمة المضافة مجمَّعًا حسب الأكواد الضريبية.

    المخرجات من فواتير المبيعات المرحّلة، والمدخلات من فواتير الشراء
    المرحّلة؛ المرتجعات المرحّلة سطر تسوية مستقل (بنودها بلا كود)،
    فتطابق المجاميع أرقام vat_preview تمامًا.
    """
    from purchasing.models import PurchaseInvoice, PurchaseReturn
    from reports.services import (
        _contracting_tax_totals,
        _medical_tax_totals,
        _posted_tax_totals,
        _restaurant_tax_totals,
    )
    from retail.models import SalesInvoice, SalesReturn

    output = _code_breakdown(
        company, period_start, period_end, SalesInvoice, "lines", "invoice_date", "discount_total", "discount_total_fc"
    )
    input_ = _code_breakdown(company, period_start, period_end, PurchaseInvoice, "lines", "invoice_date", None)
    sales_ret = _posted_tax_totals(SalesReturn, company, period_start, period_end, "return_date")
    # ضريبة المدخلات القابلة للاسترداد فقط (مرآة sales_tax): غير
    # القابلة تكلفة على 1200 لا على 2100، فلا تدخل صافي الإقرار —
    # وإلا ظهرت 190 بدل 140 في مثال 140 + 50. التفصيلة حسب الكود
    # تُبقي كل الأكواد للشفافية مع علامة is_recoverable لكل صف.
    from reports.services import _purchase_tax_split

    purch_split = _purchase_tax_split(PurchaseInvoice, company, period_start, period_end, "invoice_date")
    purch_ret_split = _purchase_tax_split(PurchaseReturn, company, period_start, period_end, "return_date")
    contracting = _contracting_tax_totals(company, period_start, period_end)
    if contracting["count"]:
        output["rows"].append(
            {
                "tax_code_id": None,
                "code": None,
                "name": "مستخلصات مقاولات",
                "category": None,
                "rate": None,
                "is_recoverable": None,
                "base": str(_to_cents(contracting["subtotal"])),
                "tax": str(_to_cents(contracting["tax"])),
                "invoices": contracting["count"],
            }
        )
        output["total_base"] = str(_to_cents(Decimal(output["total_base"]) + contracting["subtotal"]))
        output["total_tax"] = str(_to_cents(Decimal(output["total_tax"]) + contracting["tax"]))
    # فواتير الزيارات الطبية: ضريبتها ترحّل على 2100 كغيرها، وكانت
    # خارج الإقرار — فتبقى الإقرار صفرًا و 2100 يحمل الضريبة وحدها.
    medical = _medical_tax_totals(company, period_start, period_end)
    if medical["count"]:
        output["rows"].append(
            {
                "tax_code_id": None,
                "code": None,
                "name": "فواتير زيارات طبية",
                "category": None,
                "rate": None,
                "is_recoverable": None,
                "base": str(_to_cents(medical["subtotal"])),
                "tax": str(_to_cents(medical["tax"])),
                "invoices": medical["count"],
            }
        )
        output["total_base"] = str(_to_cents(Decimal(output["total_base"]) + medical["subtotal"]))
        output["total_tax"] = str(_to_cents(Decimal(output["total_tax"]) + medical["tax"]))
    # طلبات المطعم المدفوعة: ضريبتها على 2100 بلا كود ضريبي (نسبة البند
    # نصًا)، فتظهر سطرًا مستقلًا كالمستخلصات والفواتير الطبية — وبلاها
    # يدخل إقرار الشهر التالي بفارق رصيد 2100.
    restaurant = _restaurant_tax_totals(company, period_start, period_end)
    if restaurant["count"]:
        output["rows"].append(
            {
                "tax_code_id": None,
                "code": None,
                "name": "طلبات مطعم",
                "category": None,
                "rate": None,
                "is_recoverable": None,
                "base": str(_to_cents(restaurant["subtotal"])),
                "tax": str(_to_cents(restaurant["tax"])),
                "invoices": restaurant["count"],
            }
        )
        output["total_base"] = str(_to_cents(Decimal(output["total_base"]) + restaurant["subtotal"]))
        output["total_tax"] = str(_to_cents(Decimal(output["total_tax"]) + restaurant["tax"]))
    # دفعات العملاء المقدمة: ضريبة استحقت يوم القبض، فتظهر سطرًا مستقلًا
    # كالمستخلصات والفواتير الطبية وطلبات المطعم — وبلا هذا السطر تدخل
    # الإقرار كـ«حركات أخرى» بأساس صفر، أو تبقى رصيدًا في 2100.
    from retail.services import customer_advance_tax_events

    advances = customer_advance_tax_events(company, period_start, period_end)
    if advances["advances"] or advances["allocations"] or advances["refunds"]:
        output["rows"].append(
            {
                "tax_code_id": None,
                "code": None,
                "name": "دفعات مقدمة من العملاء",
                "category": None,
                "rate": None,
                "is_recoverable": None,
                "base": str(_to_cents(advances["subtotal"])),
                "tax": str(_to_cents(advances["tax"])),
                "invoices": advances["count"],
            }
        )
        output["total_base"] = str(_to_cents(Decimal(output["total_base"]) + advances["subtotal"]))
        output["total_tax"] = str(_to_cents(Decimal(output["total_tax"]) + advances["tax"]))
    output_tax = Decimal(output["total_tax"]) - sales_ret["tax"]
    input_tax = purch_split["recoverable"] - purch_ret_split["recoverable"]
    input_nonrec = purch_split["non_recoverable"] - purch_ret_split["non_recoverable"]
    return {
        "output": {
            **output,
            "returns_base": str(_to_cents(sales_ret["subtotal"])),
            "returns_tax": str(_to_cents(sales_ret["tax"])),
            "net_tax": str(_to_cents(output_tax)),
        },
        "input": {
            **input_,
            "returns_base": str(_to_cents(purch_ret_split["subtotal"])),
            "returns_tax": str(_to_cents(purch_ret_split["recoverable"])),
            "returns_tax_non_recoverable": str(_to_cents(purch_ret_split["non_recoverable"])),
            "non_recoverable_tax": str(_to_cents(input_nonrec)),
            "net_tax": str(_to_cents(input_tax)),
        },
        "net_payable": str(_to_cents(output_tax - input_tax)),
        "note_ar": "الأساس والضريبة لكل كود من النسبة المخزنة على بنود "
        "الفواتير المرحّلة؛ سطور بلا كود في صف «بدون كود "
        "ضريبي»؛ المرتجعات سطر تسوية (بنودها بلا كود). صافي "
        "المدخلات القابلة للاسترداد فقط؛ غير القابلة تكلفة.",
    }


# ---------------------------------------------------------------- خصم المنبع
def seed_wht_rates(company: Company):
    """بذر نسب خصم المنبع المصرية القياسية للشركة (مرة واحدة).

    مصر فقط — انظر seed_tax_codes: شركة غير مصرية لا تُبذر لها نسب
    مصرية، وتُرجع الموجود فقط.
    """
    if not is_feature_available(company.country, "withholding"):
        return WithholdingTaxRate.objects.filter(company=company, is_active=True)
    existing = set(WithholdingTaxRate.objects.filter(company=company).values_list("name", flat=True))
    to_create = [
        WithholdingTaxRate(company=company, name=name, rate=rate)
        for name, rate in _pack_wht_rates(company.country)
        if name not in existing
    ]
    WithholdingTaxRate.objects.bulk_create(to_create)
    return WithholdingTaxRate.objects.filter(company=company, is_active=True)


def assert_tax_rate_matches_code(code, tax_rate) -> None:
    """نسبة صريحة تخالف نسبة الكود الضريبي = تصنيف ضريبي مغلوط.

    الكود يحمل النسبة وفئته (معفاة/صفرية/عامة)، والتقارير والإقرار
    يصنّفان السطر بالكود ويحسبانه بالنسبة المخزنة. كود «معفاة» مع نسبة
    14% صريحة كان يُرحّل ضريبة 14% تحت تصنيف «معفاة» فيقرأ الإقرار رقمًا
    لا يطابق فئته. النسبة إمّا تُؤخذ من الكود (تُحذف من الطلب) أو يُحذف
    الكود إن أُريدت نسبة حرة.
    """
    if code is None or tax_rate in (None, ""):
        return
    try:
        given = Decimal(str(tax_rate))
    except (InvalidOperation, TypeError, ValueError):
        return  # يرفضه تحقق الحقل نفسه برسالة واضحة.
    expected = Decimal(str(code.rate or 0))
    if given != expected:
        raise ValueError(
            f"النسبة المرسلة ({given}%) تخالف نسبة الكود الضريبي {code.code} ({expected}%) — "
            "احذف النسبة لتُؤخذ من الكود، أو احذف الكود إن أردت نسبة حرة."
        )


def compute_wht(subtotal: Decimal, wht_rate: Decimal) -> Decimal:
    """مبلغ خصم المنبع = الصافي قبل الضريبة × النسبة (HALF_UP)."""
    if not wht_rate:
        return Decimal("0")
    return _to_cents(Decimal(subtotal) * Decimal(wht_rate) / Decimal("100"))


def withholding_tax_report(company: Company, date_from, date_to, branch=None) -> dict:
    """تقرير خصم المنبع: لكل مورّد ولكل عميل، من الفواتير والمرتجعات المرحّلة.

    المرتجع يعكس حصة خصم المنبع في الدفتر (مرتجع شراء: مدين 2130،
    مرتجع بيع: دائن 1140)، فلو تجاهله التقرير صار المستحق في التقرير
    أكبر من رصيد الحساب في الدفتر بالفرق نفسه. التقرير هنا مرآة الدفتر:
    فواتير − مرتجعات، بالمبلغ المخزّن في كل منهما.

    `branch` نطاق الفرع صريح: بلا فرع كان يُعدّ في كل فرع فيتضاعف
    (1,000 تصير 2,000 بين فرعين). والمعكوس لاحقًا يبقى في شهره
    ويُخصم في شهر قيد العكس — فلترة POSTED وحدها كانت تُسقطه من
    الشهرين فلا يطابق التقرير 2130/1140 في أيٍّ منهما.
    """
    from django.db.models import Q

    from purchasing.models import PurchaseInvoice, PurchaseReturn
    from retail.models import SalesInvoice, SalesReturn

    branch_q = Q(branch=branch) if branch is not None else Q()

    def _reversed_ids(model):
        qs = model.objects.filter(
            branch_q,
            company=company,
            status="REVERSED",
            journal_entry__reversals__entry_date__gte=date_from,
            journal_entry__reversals__entry_date__lte=date_to,
        )
        return set(qs.values_list("pk", flat=True))

    def _rows(bucket):
        rows = []
        total_base = Decimal("0")
        total_wht = Decimal("0")
        for row in bucket.values():
            if row["count"] == 0 and row["wht"] == 0:
                continue
            base = _to_cents(row["base"])
            wht = _to_cents(row["wht"])
            total_base += base
            total_wht += wht
            rows.append({**row["identity"], "invoices": row["count"], "base": str(base), "wht_amount": str(wht)})
        rows.sort(key=lambda r: r.get("supplier_name") or r.get("customer_name") or r.get("owner_name") or "")
        return rows, total_base, total_wht

    def _per_supplier():
        bucket = {}
        _inv_qs = PurchaseInvoice.objects.filter(
            branch_q,
            company=company,
            status__in=(PurchaseInvoice.Status.POSTED, PurchaseInvoice.Status.REVERSED),
            wht_amount__gt=0,
        )
        _inv_rows = list(
            _inv_qs.filter(invoice_date__gte=date_from, invoice_date__lte=date_to)
            .values("supplier__id", "supplier__name")
            .annotate(count=dj_models.Count("id"), base=dj_models.Sum("subtotal"), wht=dj_models.Sum("wht_amount"))
        )
        for row in (
            _inv_qs.filter(pk__in=_reversed_ids(PurchaseInvoice))
            .values("supplier__id", "supplier__name")
            .annotate(count=dj_models.Count("id"), base=dj_models.Sum("subtotal"), wht=dj_models.Sum("wht_amount"))
        ):
            _inv_rows.append({k: (-v if isinstance(v, (int, Decimal)) else v) for k, v in row.items()})
        for row in _inv_rows:
            b = bucket.setdefault(
                row["supplier__id"],
                {
                    "identity": {"supplier_id": row["supplier__id"], "supplier_name": row["supplier__name"]},
                    "count": 0,
                    "base": Decimal("0"),
                    "wht": Decimal("0"),
                },
            )
            b["count"] += row["count"]
            b["base"] += row["base"] or Decimal("0")
            b["wht"] += row["wht"] or Decimal("0")
        # مرتجعات الشراء: حصة خصم المنبع بنسبة الفاتورة الأصلية على
        # صافي المرتجع — نفس معادلة قيد المرتجع (مدين 2130).
        _ret_qs = PurchaseReturn.objects.filter(
            branch_q,
            company=company,
            status__in=(PurchaseReturn.Status.POSTED, PurchaseReturn.Status.REVERSED),
            purchase_invoice__wht_rate__gt=0,
            purchase_invoice__status__in=(PurchaseInvoice.Status.POSTED, PurchaseInvoice.Status.REVERSED),
        )
        returns = [
            (row, -1)
            for row in _ret_qs.filter(return_date__gte=date_from, return_date__lte=date_to).values(
                "supplier__id", "supplier__name", "subtotal", "purchase_invoice__wht_rate"
            )
        ] + [
            (row, 1)
            for row in _ret_qs.filter(pk__in=_reversed_ids(PurchaseReturn)).values(
                "supplier__id", "supplier__name", "subtotal", "purchase_invoice__wht_rate"
            )
        ]
        for row, _sign in returns:
            rate = row["purchase_invoice__wht_rate"] or Decimal("0")
            wht = _to_cents((row["subtotal"] or Decimal("0")) * rate / Decimal("100"))
            if wht == 0:
                continue
            b = bucket.setdefault(
                row["supplier__id"],
                {
                    "identity": {"supplier_id": row["supplier__id"], "supplier_name": row["supplier__name"]},
                    "count": 0,
                    "base": Decimal("0"),
                    "wht": Decimal("0"),
                },
            )
            b["count"] += _sign
            b["base"] += _sign * (row["subtotal"] or Decimal("0"))
            b["wht"] += _sign * wht
        # شهادات مقاول الباطن المعتمدة (مقاولات ٥): خصمها دائن حساب خصم
        # المنبع في الدفتر، فغيابها من التقرير يجعله أقل من رصيد 2130.
        from contracting.models import SubcontractorCertificate

        cert_branch_q = (
            Q(contract__project__branch=branch) | Q(contract__project__branch__isnull=True)
            if branch is not None
            else Q()
        )
        for row in (
            SubcontractorCertificate.objects.filter(
                cert_branch_q,
                company=company,
                status=SubcontractorCertificate.Status.APPROVED,
                certificate_date__gte=date_from,
                certificate_date__lte=date_to,
                withholding_amount__gt=0,
            )
            .values("contract__subcontractor__id", "contract__subcontractor__name")
            .annotate(
                count=dj_models.Count("id"), base=dj_models.Sum("amount"), wht=dj_models.Sum("withholding_amount")
            )
        ):
            key = ("subcontractor", row["contract__subcontractor__id"])
            b = bucket.setdefault(
                key,
                {
                    "identity": {
                        "supplier_id": None,
                        "supplier_name": row["contract__subcontractor__name"],
                        "subcontractor_id": row["contract__subcontractor__id"],
                    },
                    "count": 0,
                    "base": Decimal("0"),
                    "wht": Decimal("0"),
                },
            )
            b["count"] += row["count"]
            b["base"] += row["base"] or Decimal("0")
            b["wht"] += row["wht"] or Decimal("0")
        # تسويات أصحاب العربيات: خصم المنبع (١٪ على مستحقات المقاول)
        # يُقيَّد دائن حساب خصم المنبع في الدفتر، فغيابه من التقرير يجعل
        # التقرير أقل من رصيد 2130 بنفس المبلغ ويُسدَّد ما لم يُعلن. التسوية
        # المعكوسة لا تدخل: قيدها العكسي بتاريخ التسوية نفسه فيصفر أثرها.
        from logistics.models import OwnerSettlement

        for row in (
            OwnerSettlement.objects.filter(
                branch_q,
                company=company,
                status=OwnerSettlement.Status.POSTED,
                settlement_date__gte=date_from,
                settlement_date__lte=date_to,
                wht_amount__gt=0,
            )
            .values("owner__id", "owner__name")
            .annotate(count=dj_models.Count("id"), base=dj_models.Sum("wht_base"), wht=dj_models.Sum("wht_amount"))
        ):
            # الطرف الواحد سطر واحد: صاحب العربية سجل مورّد في نفس الجدول
            # (`OwnerSettlement.owner` ← partners.Supplier)، فمفتاحه مفتاح
            # مورّده — نفس القرار المعلن «دمج السطور لكل مورّد»، ونفس
            # تجميع مستند التسوية، فلا يختلف عدد سطور التقرير عن المستند.
            # و`owner_id`/`owner_name` في الهوية للعرض فقط.
            key = row["owner__id"]
            b = bucket.setdefault(
                key,
                {
                    "identity": {
                        "supplier_id": row["owner__id"],
                        "supplier_name": row["owner__name"],
                        "owner_id": row["owner__id"],
                        "owner_name": row["owner__name"],
                    },
                    "count": 0,
                    "base": Decimal("0"),
                    "wht": Decimal("0"),
                },
            )
            b["count"] += row["count"]
            b["base"] += row["base"] or Decimal("0")
            b["wht"] += row["wht"] or Decimal("0")
        return _rows(bucket)

    def _per_customer():
        bucket = {}
        _inv_qs = SalesInvoice.objects.filter(
            branch_q,
            company=company,
            status__in=(SalesInvoice.Status.POSTED, SalesInvoice.Status.REVERSED),
            wht_amount__gt=0,
        )
        _agg = {
            "count": dj_models.Count("id"),
            # الأساس هو الصافي بعد خصم الفاتورة — وهو ما حُسبت
            # عليه نسبة خصم المنبع أصلًا؛ subtotal وحده يعرض
            # 100,000 مع خصم 900 فتبدو النسبة 0.9% لا 1%.
            "base": dj_models.Sum(dj_models.F("subtotal") - dj_models.F("discount_total")),
            "wht": dj_models.Sum("wht_amount"),
        }
        _inv_rows = list(
            _inv_qs.filter(invoice_date__gte=date_from, invoice_date__lte=date_to)
            .values("customer__id", "customer__name")
            .annotate(**_agg)
        )
        for row in (
            _inv_qs.filter(pk__in=_reversed_ids(SalesInvoice)).values("customer__id", "customer__name").annotate(**_agg)
        ):
            _inv_rows.append({k: (-v if isinstance(v, (int, Decimal)) else v) for k, v in row.items()})
        for row in _inv_rows:
            b = bucket.setdefault(
                row["customer__id"],
                {
                    "identity": {"customer_id": row["customer__id"], "customer_name": row["customer__name"]},
                    "count": 0,
                    "base": Decimal("0"),
                    "wht": Decimal("0"),
                },
            )
            b["count"] += row["count"]
            b["base"] += row["base"] or Decimal("0")
            b["wht"] += row["wht"] or Decimal("0")
        # مرتجعات البيع: تعكس حصة الخصم دائنًا على 1140 بنفس المعادلة.
        _ret_qs = SalesReturn.objects.filter(
            branch_q,
            company=company,
            status__in=(SalesReturn.Status.POSTED, SalesReturn.Status.REVERSED),
            sales_invoice__wht_rate__gt=0,
            sales_invoice__status__in=(SalesInvoice.Status.POSTED, SalesInvoice.Status.REVERSED),
        )
        _fields = ("customer__id", "customer__name", "subtotal", "discount_total", "sales_invoice__wht_rate")
        returns = [
            (row, -1) for row in _ret_qs.filter(return_date__gte=date_from, return_date__lte=date_to).values(*_fields)
        ] + [(row, 1) for row in _ret_qs.filter(pk__in=_reversed_ids(SalesReturn)).values(*_fields)]
        for row, _sign in returns:
            rate = row["sales_invoice__wht_rate"] or Decimal("0")
            net = (row["subtotal"] or Decimal("0")) - (row["discount_total"] or Decimal("0"))
            wht = _to_cents(net * rate / Decimal("100"))
            if wht == 0:
                continue
            b = bucket.setdefault(
                row["customer__id"],
                {
                    "identity": {"customer_id": row["customer__id"], "customer_name": row["customer__name"]},
                    "count": 0,
                    "base": Decimal("0"),
                    "wht": Decimal("0"),
                },
            )
            b["count"] += _sign
            b["base"] += _sign * net
            b["wht"] += _sign * wht
        # مستخلصات مقاولات معتمدة/مدفوعة (مقاولات ٥): خصم العميل مدين
        # 1140 في قيد المستخلص، فغيابه يجعل التقرير أقل من رصيد 1140.
        # الأساس = قيمة المنفَّذ بعد الغرامة (amount المخزَّن) وهو أساس الخصم.
        from contracting.models import ProgressBilling

        billing_branch_q = Q(project__branch=branch) | Q(project__branch__isnull=True) if branch is not None else Q()
        for row in (
            ProgressBilling.objects.filter(
                billing_branch_q,
                company=company,
                status__in=(ProgressBilling.Status.APPROVED, ProgressBilling.Status.PAID),
                billing_date__gte=date_from,
                billing_date__lte=date_to,
                wht_amount__gt=0,
                project__client__isnull=False,
            )
            .values("project__client__id", "project__client__name")
            .annotate(count=dj_models.Count("id"), base=dj_models.Sum("amount"), wht=dj_models.Sum("wht_amount"))
        ):
            b = bucket.setdefault(
                row["project__client__id"],
                {
                    "identity": {
                        "customer_id": row["project__client__id"],
                        "customer_name": row["project__client__name"],
                    },
                    "count": 0,
                    "base": Decimal("0"),
                    "wht": Decimal("0"),
                },
            )
            b["count"] += row["count"]
            b["base"] += row["base"] or Decimal("0")
            b["wht"] += row["wht"] or Decimal("0")
        return _rows(bucket)

    sup_rows, sup_base, sup_wht = _per_supplier()
    cus_rows, cus_base, cus_wht = _per_customer()
    # الرصيد المستحق القائم آخر الفترة، لا حركة الفترة وحدها: التقرير
    # كان يعرض خصمًا خُصم فعلًا في فاتورة أُعيدت، أو خصمًا لسنة سابقة،
    # بلا رصيد يقابله على 2130/1140.
    from accounting.models import JournalEntry, JournalLine

    def _closing(code, sign):
        """رصيد الحساب حتى تاريخ التقرير من القيود الفعّالة.

        القيد المعكوس يبقى داخلًا وقيد عكسه يعادله، فما رُحّل بعد تاريخ
        التقرير لا يغيّر رصيده (إقفال لاحق لا يعيد كتابة ماضٍ).
        """
        branch_scope = Q(entry__branch=branch) if branch is not None else Q()
        # الحساب نفسه حين يُمرَّر كائنًا (حساب مربوط)، والكود حين يُمرَّر نصًا.
        lookup = Q(account=code) if hasattr(code, "pk") else Q(account__code=code)
        agg = (
            JournalLine.objects.filter(
                branch_scope,
                entry__company=company,
                entry__status__in=(JournalEntry.Status.POSTED, JournalEntry.Status.REVERSED),
                entry__entry_date__lte=date_to,
            )
            .filter(lookup)
            .aggregate(debit=dj_models.Sum("debit"), credit=dj_models.Sum("credit"))
        )
        return str(_to_cents(sign * ((agg["debit"] or Decimal("0")) - (agg["credit"] or Decimal("0")))))

    return {
        "company": company.id,
        "date_from": str(date_from),
        "date_to": str(date_to),
        "note_ar": "خصم المنبع من الفواتير والمرتجعات المرحّلة (فواتير − مرتجعات): "
        "يُحسب على الصافي قبل الضريبة، والمرتجع يعكس حصته من الخصم كما في "
        "الدفتر (2130 للمورّد و1140 للعميل). المورّد: خصمناه من المستحق له. "
        "العميل: خصمه منا في فاتورة آجلة.",
        "suppliers": sup_rows,
        "customers": cus_rows,
        "totals": {
            "supplier_base": str(_to_cents(sup_base)),
            "supplier_wht": str(_to_cents(sup_wht)),
            "customer_base": str(_to_cents(cus_base)),
            "customer_wht": str(_to_cents(cus_wht)),
        },
        # 2130 التزام (دائن موجب) و1140 أصل (مدين موجب).
        "outstanding": {
            "payable_2130": _closing(withholding_tax_account(company), -1),
            "receivable_1140": _closing("1140", 1),
        },
    }


# ------------------------------------------------------- إقرار القيمة المضافة
# قيود الإقرار نفسها (سداد/استرداد إقرار سابق، وتسويته اليدوية): تُحتسب
# في رصيد الفترة التي وقعت فيها لأنها حركات 2100 حقيقية، بخلاف ضريبة
# الفواتير التي تدخل بحساب الفترة لا بالرصيد الافتتاحي.
VAT_RETURN_SOURCES = ("vat_settlement", "vat_adjustment")


def _vat_prior_declared_outstanding(company, period_start, period_end, as_of_end=False) -> Decimal:
    """المستحق القائم على إقرارات سابقة **لحظة أول يوم** في الفترة.

    «المستحق» = صافي الإقرار ناقص ما سُدّد منه نقدًا قبل بداية الفترة، لا
    صافي الإقرار كاملًا: خصم الكامل كان يُسقط من الافتتاحي مبلغًا سُدّد
    فعلًا فينشأ رصيد دائن وهمي (إقرار 1,400 سُدّد منه 500 في فبراير كان
    يُخرج افتتاحي فبراير -500 بدل صفر، فصافي فبراير 200 بدل 700).

    صفوف المقاصة (بلا حساب خزينة) لا تُحتسب سدادًا نقديًا: لا حركة لها في
    2100، ولها مسارها المستقل أدناه.

    `as_of_end=True` يقيس المستحق **آخر** الفترة بدل أولها (سداد واقع داخل
    الفترة يُخصم): يُستخدم في سطر التسوية المعروض مع الإقرار فقط، ولا يدخل
    حساب الافتتاحي ولا صافي الإقرار.
    """
    from django.db.models import Q, Sum

    from accounting.models import JournalEntry

    total = Decimal("0")
    prior = VatReturn.objects.filter(company=company, period_end__lt=period_start, net_payable__gt=0).only(
        "id", "net_payable", "status", "offset_settled_at"
    )
    for prior_return in prior:
        # مقاصة قررها المحاسب قبل نهاية الفترة: استهلكت الرصيد الدائن في
        # الشهر نفسه، فلا يُستبعد الالتزام (قاعدة قائمة قبل هذا الإصلاح،
        # ومراجعتها في ورقة المقاصة المنفصلة).
        # المقاصة تُقاس بحدود الفترة المطلوبة: عند قياس **الافتتاحي**
        # (as_of_end=False) لا تدخل مقاصة وقعت داخل الشهر الحالي — وإلا
        # غيّرت الرصيد الافتتاحي ليوم 1 بأثر رجعي. وعند قياس المستحق آخر
        # الفترة (as_of_end=True) تدخل مقاصة كل ما وقع حتى نهايتها.
        if prior_return.status == VatReturn.Status.OFFSET and prior_return.offset_settled_at is not None:
            settled_on = local_date(prior_return.offset_settled_at)
            if settled_on <= (period_end if as_of_end else period_start - datetime.timedelta(days=1)):
                continue
        paid_before = VatReturnPayment.objects.filter(
            vat_return=prior_return,
            cancelled_at__isnull=True,
            treasury_account__isnull=False,
            **({"payment_date__lte": period_end} if as_of_end else {"payment_date__lt": period_start}),
        ).filter(
            Q(treasury_transaction__isnull=True)
            | Q(treasury_transaction__journal_entry__status=JournalEntry.Status.POSTED)
        ).aggregate(total=Sum("amount"))["total"] or Decimal("0")
        remaining = _to_cents(prior_return.net_payable) - _to_cents(paid_before)
        if remaining > 0:
            total += remaining
    return _to_cents(total)


def _vat_paid_this_period(company, period_start, period_end) -> Decimal:
    """صافي التسوية النقدية على إقرار **الفترة الجارية** داخل فترته.

    المصدر حركات الخزينة الموسومة `vat_settlement` على هذا الإقرار، لا جدول
    الدفعات: مسار الاسترداد (صافي سالب) يضبط قيد التسوية ولا يُسجّل صف دفعة،
    فقراءة السجل كانت تُظهر إقرارًا دائنًا استُرد نقدًا كأنه غير مسوّى
    (دين مسجَّل: يُغلق بصف دفعة سالب بعد فك قيد `ck_vat_payment_amount_positive`
    بهجرة). السداد موجب والاسترداد سالب، فيبقى السطر = صافي الحركة النقدية.

    `_vat_prior_declared_outstanding` تغطي الإقرارات السابقة فقط، فإقرار الشهر
    المسدَّد أو المسترد داخل الشهر كان يبقى في سطر التسوية مستحقًا كاملًا على
    شهر مسدَّد. هذا الحقل يخصمه، فيبقى السطر = رصيد 2100 آخر الفترة.

    صفوف المقاصة (بلا خزينة) لا تدخل: لا حركة نقدية لها ولا أثر في 2100.
    """
    from accounting.models import JournalEntry
    from treasury.models import TreasuryTransaction

    rows = TreasuryTransaction.objects.filter(
        company=company,
        journal_entry__source_type="vat_settlement",
        journal_entry__source_id__in=[
            str(pk)
            for pk in VatReturn.objects.filter(
                company=company, period_start=period_start, period_end=period_end
            ).values_list("pk", flat=True)
        ],
        journal_entry__status=JournalEntry.Status.POSTED,
        transaction_date__lte=period_end,
    ).values_list("kind", "amount")
    total = Decimal("0")
    for kind, amount in rows:
        total += amount if kind == TreasuryTransaction.Kind.PAYMENT else -amount
    return _to_cents(total)


def vat_opening_balance(company: Company, period_start, period_end=None) -> Decimal:
    """رصيد 2100 الافتتاحي للإقرار: حركات الحساب قبل أول يوم في الفترة.

    مع period_end تُضاف حركات الإقرارات الواقعة داخل الفترة نفسها بضابطين:

    1. التسوية اليدوية (`vat_adjustment`) كما هي: حركة 2100 حقيقية داخل
       الشهر وليست ضمن استبعاد الإقرارات السابقة.
    2. استرداد رصيد دائن لإقرار سابق (`vat_settlement` لإقرار صافي سالب)
       يُحتسب: الرصيد خرج نقدًا في الشهر، فإغفاله يجعل إقرار الشهر يدّعي
       الرصيد الدائن مرة ثانية.

    ولا يُضاف سداد إقرار سابق **مستحق** داخل الفترة: المستحق المستبعد
    محسوب لحظة أول الفترة، فإضافة السداد بعده تخصمه مرتين وتنشئ رصيدًا
    دائنًا وهميًا — عيب الافتتاحي عند سداد جزئي أو متأخر أو ملغى.

    ثم يُستبعد المستحق القائم على إقرارات سابقة لحظة أول الفترة (لا
    صافيها كاملًا): إقرار سابق مُعلن لا يُعاد إعلانه، والمُعلن منه هو
    الباقي عليه فعلًا.

    **القاعدة صريحة:** الافتتاحي = رصيد 2100 قبل الفترة **ناقص** المستحق
    الباقي على الإقرارات السابقة، لأن المستحق مُعلَن في إقرار سابق فلا
    يُعلَن مرتين. والهوية التي تربط الإقرار بالدفتر:

        رصيد 2100 آخر الفترة = المستحق الباقي على الإقرارات السابقة آخر الفترة
                              + صافي الإقرار

    وتُعرض حدودها في `vat_preview` (`prior_declared_outstanding`،
    `period_net`، `paid_this_period`، `total_payable`) حتى تُقرأ المطابقة بلا
    حساب يدوي. عكس
    فاتورة سابقة داخل الشهر يخفض صافي الإقرار (الفاتورة تُخصم من صافي
    المستندات مرة واحدة في `_vat_documents_tax`) ولا يمسّ المستحق المُعلَن،
    فيظهر الفرق 1,400 في السطر صراحةً لا مخفيًا.

    موجب = رصيد دائن (مستحق علينا يُرحّل من شهور سابقة)، سالب = رصيد مدين
    (لنا). الرصيد الدائن المتبقي في 2100 آخر شهر هو نفسه الافتتاحي في الشهر
    التالي — لا استرداد تلقائي: الرصيد يُستهلك في الإقرارات التالية ولا يخرج
    نقدًا إلا بتسوية صريحة.
    """
    from django.db.models import Sum

    from accounting.models import JournalLine
    from accounting.services import EFFECTIVE_STATUSES

    account = vat_account(company)
    totals = JournalLine.objects.filter(
        entry__company=company,
        entry__status__in=EFFECTIVE_STATUSES,
        entry__entry_date__lt=period_start,
        account=account,
    ).aggregate(credit=Sum("credit"), debit=Sum("debit"))
    credit = totals["credit"] or Decimal("0")
    debit = totals["debit"] or Decimal("0")
    if period_end is not None:
        inside_base = JournalLine.objects.filter(
            entry__company=company,
            entry__status__in=EFFECTIVE_STATUSES,
            entry__entry_date__gte=period_start,
            entry__entry_date__lte=period_end,
            account=account,
        )
        adjustments = inside_base.filter(entry__source_type="vat_adjustment").aggregate(
            credit=Sum("credit"), debit=Sum("debit")
        )
        credit += adjustments["credit"] or Decimal("0")
        debit += adjustments["debit"] or Decimal("0")
        credit_return_ids = [
            str(pk)
            for pk in VatReturn.objects.filter(
                company=company, period_end__lt=period_start, net_payable__lt=0
            ).values_list("pk", flat=True)
        ]
        if credit_return_ids:
            refunds = inside_base.filter(
                entry__source_type="vat_settlement", entry__source_id__in=credit_return_ids
            ).aggregate(credit=Sum("credit"), debit=Sum("debit"))
            credit += refunds["credit"] or Decimal("0")
            debit += refunds["debit"] or Decimal("0")
        credit -= _vat_prior_declared_outstanding(company, period_start, period_end)
    return _to_cents(credit - debit)


def _vat_account_movements(company, period_start, period_end, source_types=None) -> Decimal:
    """صافي حركات 2100 داخل الفترة (دائن − مدين) من القيود الفعّالة."""
    from django.db.models import Sum

    from accounting.models import JournalLine
    from accounting.services import EFFECTIVE_STATUSES

    rows = JournalLine.objects.filter(
        entry__company=company,
        entry__status__in=EFFECTIVE_STATUSES,
        entry__entry_date__gte=period_start,
        entry__entry_date__lte=period_end,
        account=vat_account(company),
    )
    if source_types is not None:
        rows = rows.filter(entry__source_type__in=source_types)
    totals = rows.aggregate(credit=Sum("credit"), debit=Sum("debit"))
    return _to_cents((totals["credit"] or Decimal("0")) - (totals["debit"] or Decimal("0")))


def vat_other_movements(company, period_start, period_end, document_net) -> Decimal:
    """حركات 2100 داخل الفترة التي لا تفسّرها المستندات ولا قيود الإقرار.

    المخرجات/المدخلات تُحسب من المستندات، والرصيد الافتتاحي يضم قيود
    الإقرار (سداد/استرداد/تسوية) الواقعة داخل الفترة. فقيد يدوي على 2100
    (تسوية ضريبية مشروعة) كان يبقى خارج الإقرار كليًا ويظل في الحساب
    بعد التسوية بلا تفسير في أي إقرار. الفرق هنا هو حركة الحساب الحقيقية
    ناقص ما فُسِّر بالفواتير وقيود الإقرار، فيدخل الإقرار ويصفّر التسويةُ
    الحسابَ كاملًا.
    """
    ledger = _vat_account_movements(company, period_start, period_end)
    returns_moves = _vat_account_movements(company, period_start, period_end, VAT_RETURN_SOURCES)
    return _to_cents(ledger - returns_moves - Decimal(document_net or 0))


def vat_net_payable(output_tax, input_tax, opening_balance, adjustment=Decimal("0")) -> Decimal:
    """صافي الإقرار = الرصيد الافتتاحي + مخرجات − مدخلات + التسوية اليدوية.

    مصدر واحد لكل مسار يحسب صافي الإقرار: المعاينة، إعادة حساب الإقرار،
    وتعديل التسوية من الشاشة. مسار التعديل كان يحسبها بلا الرصيد
    الافتتاحي، فيحفظ رقمًا أقل من الصحيح بمقدار الافتتاحي (5,000 افتتاحي
    + 20,000 مخرجات − 12,000 مدخلات + 1,000 تسوية = 14,000 لا 9,000).
    """
    return _to_cents(
        Decimal(output_tax or 0) - Decimal(input_tax or 0) + Decimal(opening_balance or 0) + Decimal(adjustment or 0)
    )


def vat_preview(company: Company, period_start, period_end) -> dict:
    """أرقام إقرار عن فترة من الفواتير المرحّلة (ملخص ضريبة المبيعات).

    الصافي = الرصيد الافتتاحي + مخرجات − مدخلات. رصيد دائن آخر
    الشهر لا يُسترد تلقائيًا: يبقى في 2100 فيدخل افتتاحيًا في إقرار الشهر
    التالي حتى يُستهلك. والرصيد المدين الافتتاحي (لنا) يُخصم من المستحق
    بالطريقة نفسها.
    """
    from reports.services import sales_tax

    summary = sales_tax(company, period_start, period_end)
    output = Decimal(str(summary["output"]["net_output_tax"]))
    input_tax = Decimal(str(summary["input"]["net_input_tax"]))
    opening = vat_opening_balance(company, period_start, period_end)
    # حركات 2100 التي لا تفسّرها الفواتير ولا قيود الإقرار (قيود يدوية:
    # تسويات ضريبية مشروعة) تدخل الإقرار صراحةً، وإلا بقيت في الحساب
    # بعد التسوية بلا تفسير في أي إقرار.
    other = vat_other_movements(company, period_start, period_end, _to_cents(output) - _to_cents(input_tax))
    # الصافي = الرصيد الافتتاحي + مخرجات − مدخلات + حركات أخرى: هو نفسه
    # رصيد 2100 آخر الفترة، فتسويته تصفّر الحساب بلا بقية.
    net = vat_net_payable(output, input_tax, opening, other)
    # سطر التسوية مع الدفتر: المستحق الباقي على الإقرارات السابقة آخر الفترة
    # + صافي الإقرار = رصيد 2100 آخر الفترة. لا يدخل أي منهما في حساب
    # `net_payable`؛ الغرض عرض المطابقة كاملة بدل أن يحسبها القارئ بيده.
    prior_outstanding = _vat_prior_declared_outstanding(company, period_start, period_end, as_of_end=True)
    paid_this_period = _vat_paid_this_period(company, period_start, period_end)
    total_payable = _to_cents(prior_outstanding + net - paid_this_period)
    return {
        "period_start": str(period_start),
        "period_end": str(period_end),
        "period_key": period_start.strftime("%Y-%m"),
        "opening_balance": str(opening),
        "output_tax": str(_to_cents(output)),
        "input_tax": str(_to_cents(input_tax)),
        "other_movements": str(other),
        "net_payable": str(net),
        # سطر التسوية: المستحق على الإقرارات السابقة (آخر الفترة) + صافي
        # الإقرار = رصيد 2100 آخر الفترة.
        "prior_declared_outstanding": str(prior_outstanding),
        "period_net": str(net),
        # السداد النقدي على إقرار الفترة نفسها داخل فترته: يُخصم من السطر
        # وإلا ظهر شهر مسدَّد بالكامل مستحقًا.
        "paid_this_period": str(paid_this_period),
        "total_payable": str(total_payable),
        # رصيد دائن آخر الفترة: يُرحّل افتتاحيًا للشهر التالي ولا يُسترد تلقائيًا.
        "carry_forward": str(_to_cents(-net) if net < 0 else Decimal("0.00")),
        "by_code": vat_by_code(company, period_start, period_end),
        "source": {
            "sales_invoices": summary["output"]["sales_invoices"],
            "sales_returns": summary["output"]["sales_returns"],
            "purchase_invoices": summary["input"]["purchase_invoices"],
            "purchase_returns": summary["input"]["purchase_returns"],
        },
    }


def create_vat_return(company: Company, period_start, period_end, user=None) -> VatReturn:
    """إنشاء إقرار مسودة عن شهر كامل (مفتاح YYYY-MM) — مرفوض إن وُجد
    إقرار عن الفترة نفسها.

    الفترة شهر كامل بالضبط: تبدأ أول الشهر وتنتهي آخر يوم من الشهر
    نفسه. فترة جزئية (مثل 1–15 يناير) كانت تمرّ وتحجز مفتاح 2026-01
    فتمنع الإقرار الصحيح عن يناير كاملًا عبر منع التكرار.
    """
    if period_start is None or period_end is None:
        raise ValueError("تواريخ فترة الإقرار مطلوبة.")
    if period_start.day != 1:
        raise ValueError("إقرار القيمة المضافة عن شهر كامل — ابدأ من أول الشهر.")
    last_day = calendar.monthrange(period_start.year, period_start.month)[1]
    expected_end = datetime.date(period_start.year, period_start.month, last_day)
    if period_end != expected_end:
        raise ValueError(
            "إقرار القيمة المضافة عن شهر كامل — نهاية الفترة يجب أن تكون آخر يوم "
            f"من الشهر نفسه ({expected_end})، لا {period_end}."
        )
    preview = vat_preview(company, period_start, period_end)
    from django.db import IntegrityError

    try:
        with transaction.atomic():
            obj, created = VatReturn.objects.get_or_create(
                company=company,
                period_key=preview["period_key"],
                defaults={
                    "period_start": period_start,
                    "period_end": period_end,
                    "opening_balance": Decimal(preview["opening_balance"]),
                    "output_tax": Decimal(preview["output_tax"]),
                    "input_tax": Decimal(preview["input_tax"]),
                    "other_movements": Decimal(preview["other_movements"]),
                    "net_payable": Decimal(preview["net_payable"]),
                    "created_by": user,
                },
            )
    except IntegrityError as exc:
        # إنشاءان متزامنان للفترة نفسها: فاز أحدهما بقيد الوحدة
        # (company, period_key) — الثاني يأخذ المسار البديل لا نسخة ثانية.
        obj = VatReturn.objects.filter(company=company, period_key=preview["period_key"]).first()
        created = False
        if obj is None:
            # فشل الإنشاء لسبب آخر (قيد أو بيانات ناقصة) — الرسالة العربية
            # الصريحة بدل AttributeError غامض على obj=None.
            raise ValueError(
                f"تعذّر إنشاء إقرار {preview['period_key']}: فشل الحفظ لتعارض في البيانات. "
                "راجع شاشة الإقرارات وأعد المحاولة، ولو تكرر أبلغ الدعم."
            ) from exc
    if not created:
        raise ValueError(
            f"يوجد إقرار بالفعل عن {preview['period_key']} (حالته: {obj.get_status_display()}). "
            "عدّله من شاشة الإقرارات (تحديث المسودة) أو قدّمه إن كان مسودة — لا يُنشأ إقرار ثانٍ لنفس الفترة."
        )
    log_action(
        user=user,
        company=company,
        action="create",
        resource_type="vat_return",
        object_id=obj.pk,
        label=obj.period_key,
        details={
            "period_start": str(obj.period_start),
            "period_end": str(obj.period_end),
            "opening_balance": str(obj.opening_balance),
            "output_tax": str(obj.output_tax),
            "input_tax": str(obj.input_tax),
            "net_payable": str(obj.net_payable),
        },
    )
    return obj


def _lock_vat_return(vat_return: VatReturn) -> VatReturn:
    """قفل صف الإقرار وإعادة قراءته — أساس منع التزامن (TAX-04):
    فحص الحالة/التسوية على الكائن الممرَّر وحده يسمح لعمليتين
    متزامنتين بالمرور معًا؛ القفل يجعل الثانية تنتظر ثم ترى
    نتيجة الأولى فتُرفض."""
    return VatReturn.objects.select_for_update().get(pk=vat_return.pk)


def _sync_vat_return(target: VatReturn, source: VatReturn) -> None:
    """نسخ حقول الصف المقفل إلى الكائن الممرَّر (الشاشة تسلسله)."""
    for field in (
        "status",
        "opening_balance",
        "output_tax",
        "input_tax",
        "adjustment",
        "adjustment_reason",
        "net_payable",
        "paid_amount",
        "settled_at",
        "settlement_entry_id",
        "offset_reason",
        "offset_settled_at",
        "offset_settled_by_id",
        "filed_record_id",
        "submitted_by_id",
        "submitted_at",
        "code_breakdown_snapshot",
    ):
        setattr(target, field, getattr(source, field))


def _recompute_vat_figures(locked: VatReturn) -> dict:
    """إعادة حساب أرقام الإقرار من الفواتير المرحّلة الآن (TAX-03)
    مع الاحتفاظ بالتسوية اليدوية المخزنة على الصف المقفل.
    يعيد المعاينة الحية (لقطة الأكواد A2 وفرق التقديم A3)."""
    preview = vat_preview(locked.company, locked.period_start, locked.period_end)
    locked.opening_balance = Decimal(preview["opening_balance"])
    locked.output_tax = Decimal(preview["output_tax"])
    locked.input_tax = Decimal(preview["input_tax"])
    locked.other_movements = Decimal(preview["other_movements"])
    locked.net_payable = vat_net_payable(
        locked.output_tax,
        locked.input_tax,
        locked.opening_balance,
        locked.adjustment + locked.other_movements,
    )
    return preview


def vat_return_code_breakdown(vat_return: VatReturn) -> dict:
    """A2: تفصيلة أكواد الإقرار — المقدَّم يقرأ لقطته المخزنة عند
    التقديم (لا تتغير بتعديل بطاقة الكود بعدها)، والمسودة حية."""
    if vat_return.code_breakdown_snapshot:
        return vat_return.code_breakdown_snapshot
    return vat_by_code(vat_return.company, vat_return.period_start, vat_return.period_end)


@transaction.atomic
def refresh_vat_return(vat_return: VatReturn) -> VatReturn:
    """إعادة ملء إقرار مسودة من الفواتير المرحّلة (مع الاحتفاظ بالتسوية)."""
    locked = _lock_vat_return(vat_return)
    if locked.status != VatReturn.Status.DRAFT:
        raise ValueError("لا يمكن تحديث إقرار مقدَّم.")
    net_before = locked.net_payable
    _recompute_vat_figures(locked)
    locked.save(update_fields=["opening_balance", "output_tax", "input_tax", "other_movements", "net_payable"])
    _sync_vat_return(vat_return, locked)
    log_action(
        user=None,
        company=locked.company,
        action="update",
        resource_type="vat_return",
        object_id=locked.pk,
        label=locked.period_key,
        details={
            "event": "vat_return_refreshed",
            "net_before": str(net_before),
            "net_after": str(locked.net_payable),
            "output_tax": str(locked.output_tax),
            "input_tax": str(locked.input_tax),
        },
    )
    return vat_return


def _open_posting_date(company, preferred):
    """تاريخ ترحيل فعّال: المفضَّل إن كانت فترته مفتوحة، وإلا أول فترة مفتوحة.

    تسوية إقرار لفترة في سنة مقفلة كانت تُرفض كليًا (post_journal يمنع
    الترحيل في فترة مقفلة)، فيبقى الإقرار بلا تسوية ولا مسار. التسوية
    تُرحَّل في فترة مفتوحة بدل رفض الإقرار كله.
    """
    from accounting.services import period_open_for

    if period_open_for(company, preferred):
        return preferred
    today = clock_today()
    if period_open_for(company, today):
        return today
    from core.models import Period

    period = (
        Period.objects.filter(
            fiscal_year__company=company,
            is_closed=False,
            fiscal_year__is_closed=False,
        )
        .order_by("-end_date")
        .first()
    )
    if period is not None:
        return period.end_date
    raise ValueError("لا توجد فترة محاسبية مفتوحة لترحيل تسوية الإقرار — أعد فتح فترة أولًا.")


def _post_manual_adjustment(vat_return: VatReturn, user=None):
    """ترحيل التسوية اليدوية للإقرار على 2100 مقابل 5990 — مرة واحدة.

    إشارة التسوية كما في net_payable: موجب = مستحق علينا أكثر، فيُضاف إلى
    الجانب الدائن: دائن 2100 / مدين 5990؛ وسالب = تخفيض المستحق، فمدين
    2100 / دائن 5990. (الوصف القديم كان مقلوبًا عن الترحيل الفعلي.)
    قيد بلا مصدر مستند آخر يُوسم vat_adjustment (مصدر نظامي معفى
    من حظر الترحيل داخل فترة إقرار مقدَّم، كقيد التسوية).
    """
    adjustment = _to_cents(Decimal(vat_return.adjustment or 0))
    if adjustment == 0:
        return None
    from accounting.models import JournalEntry
    from accounting.services import post_journal

    if JournalEntry.objects.filter(
        company=vat_return.company, source_type="vat_adjustment", source_id=str(vat_return.pk)
    ).exists():
        return None
    tax_account = vat_account(vat_return.company)
    difference_account = tax_settlement_difference_account(vat_return.company)
    # 2100 حساب صافٍ: مدين بضريبة المدخلات القابلة للاسترداد ودائن
    # بضريبة المخرجات، وصافي الإقرار = دائن − مدين + التسوية. فالتسوية
    # الموجبة (مستحق أكثر علينا) تُضاف إلى الجانب الدائن: دائن 2100 /
    # مدين 5990 — وبها يصير رصيد 2100 مساويًا لصافي الإقرار فيُقفل
    # بالتسوية بلا بقية.
    if adjustment > 0:
        lines = [
            {"account": difference_account, "debit": adjustment, "credit": Decimal("0")},
            {"account": tax_account, "debit": Decimal("0"), "credit": adjustment},
        ]
    else:
        lines = [
            {"account": tax_account, "debit": -adjustment, "credit": Decimal("0")},
            {"account": difference_account, "debit": Decimal("0"), "credit": -adjustment},
        ]
    entry = post_journal(
        company=vat_return.company,
        entry_date=_open_posting_date(vat_return.company, vat_return.period_end),
        description=f"تسوية يدوية إقرار القيمة المضافة {vat_return.period_key}",
        lines=lines,
        source_type="vat_adjustment",
        source_id=str(vat_return.pk),
        created_by=user,
    )
    log_action(
        user=user,
        company=vat_return.company,
        action="post",
        resource_type="vat_return",
        object_id=vat_return.pk,
        label=vat_return.period_key,
        details={"event": "manual_adjustment", "amount": str(adjustment), "entry": entry.number},
    )
    return entry


def declared_vat_net_payable(vat_return) -> Decimal:
    """آخر رقم أُعلن للفترة: الإقرار الأصلي أو آخر تعديل مقيَّد عليه."""
    last = (
        VatReturnAmendment.objects.filter(original=vat_return, status=VatReturnAmendment.Status.POSTED)
        .order_by("-id")
        .first()
    )
    if last is not None:
        return last.corrected_net_payable
    return vat_return.net_payable or Decimal("0")


@transaction.atomic
def amend_vat_return(
    vat_return: VatReturn,
    *,
    corrected_net_payable,
    reason: str,
    difference_account,
    user=None,
    entry_date=None,
) -> VatReturnAmendment:
    """إقرار معدّل: يسجّل الرقم الصحيح ويقيّد الفرق عن آخر رقم مُعلن وحده.

    الإقرار الأصلي لا يُعدَّل ولا يُمسّ. تعديلان بنفس الرقم: الثاني فرقه
    صفر فلا يُقيَّد (سيناريو التكرار). الفرق الموجب دائن ٢١٠٠ / مدين حساب
    الفرق، والسالب عكسه — الحساب مربوط صريحًا على المستند لا يُنشأ صامتًا.
    """
    original = _lock_vat_return(vat_return)
    if original.status == VatReturn.Status.DRAFT:
        raise ValueError("الإقرار لم يُقدَّم بعد — عدّل مسودته بدل إصدار إقرار معدّل.")
    reason = (reason or "").strip()
    if not reason:
        raise ValueError("سبب التعديل مطلوب — الإقرار المعدّل بلا سبب لا يُقبل.")
    corrected = Decimal(str(corrected_net_payable or "0")).quantize(CENT, rounding=ROUND_HALF_UP)
    declared = declared_vat_net_payable(original)
    difference = (corrected - declared).quantize(CENT, rounding=ROUND_HALF_UP)
    if difference == 0:
        raise ValueError("لا فرق بين الرقم الصحيح وآخر رقم مُعلن — لا حاجة لإقرار معدّل.")
    if difference_account is None:
        raise ValueError("اختر حساب فرق الإقرار — الفرق لا يُرحّل بلا حساب مربوط.")
    if difference_account.company_id != original.company_id:
        raise ValueError("حساب فرق الإقرار تابع لشركة أخرى — اختر حسابًا من دليل الشركة.")
    if not difference_account.is_active:
        raise ValueError("حساب فرق الإقرار غير نشط — اختر حسابًا نشطًا.")
    entry = post_journal(
        company=original.company,
        entry_date=entry_date or clock_today(),
        description=f"إقرار قيمة مضافة معدّل {original.period_key} — فرق {difference}",
        lines=(
            [
                {"account": difference_account, "debit": difference, "credit": Decimal("0")},
                {"account": vat_account(original.company), "debit": Decimal("0"), "credit": difference},
            ]
            if difference > 0
            else [
                {"account": vat_account(original.company), "debit": -difference, "credit": Decimal("0")},
                {"account": difference_account, "debit": Decimal("0"), "credit": -difference},
            ]
        ),
        source_type="vat_return_amendment",
        source_id=str(original.pk),
        created_by=user,
    )
    amendment = VatReturnAmendment.objects.create(
        company=original.company,
        original=original,
        period_key=original.period_key,
        reason=reason,
        declared_net_payable=declared,
        corrected_net_payable=corrected,
        difference=difference,
        difference_account=difference_account,
        journal_entry=entry,
        created_by=user,
    )
    log_action(
        user=user,
        company=original.company,
        action="post",
        resource_type="vat_return_amendment",
        object_id=amendment.pk,
        label=f"إقرار معدّل {original.period_key}",
        details={
            "declared": str(declared),
            "corrected": str(corrected),
            "difference": str(difference),
            "reason": reason,
        },
    )
    return amendment


def _assess_late_filing_penalty(vat_return, due_date, *, user=None):
    """غرامة تأخير تقديم الإقرار (هـ١٢): تُقيَّم مقابل تاريخ الاستحقاق.

    أيام التأخير تُحفظ على الإقرار دائمًا (ولو بلا غرامة) لتظهر في الشاشة
    والتقرير. الغرامة = مبلغ ثابت + نسبة من الضريبة المستحقة لكل شهر تأخير
    أو جزء منه، بقيم سياسة الشركة — ولا تُخترع نسبة من الكود.

    بلا سياسة أو بقيم صفر: لا غرامة ولا حاجة لربط حسابات. بوجود غرامة
    مستحقة وربط ناقص: يُرفض التقديم برسالة تسمّي الحساب الناقص، فلا تُقدَّم
    فترة على المصلحة بلا تقييد غرامتها.
    """
    today = clock_today()
    days_late = max((today - due_date).days, 0)
    vat_return.late_days = days_late
    if days_late <= 0:
        return 0, Decimal("0")
    policy = VatFilingPenaltyPolicy.objects.filter(company=vat_return.company).first()
    if policy is None:
        return days_late, Decimal("0")
    base = vat_return.net_payable or Decimal("0")
    if base < 0:
        base = Decimal("0")
    months = Decimal(math.ceil(days_late / 30))
    penalty = (policy.fixed_amount or Decimal("0")) + (
        base * (policy.percent_per_month or Decimal("0")) / Decimal("100") * months
    )
    penalty = penalty.quantize(CENT, rounding=ROUND_HALF_UP)
    if penalty <= 0:
        return days_late, Decimal("0")
    missing = []
    if policy.expense_account_id is None:
        missing.append("مصروف غرامات التأخير")
    if policy.payable_account_id is None:
        missing.append("غرامات مستحقة للمصلحة")
    if missing:
        raise ValueError(
            "ربط حسابات غرامة تأخير الإقرار ناقص ("
            + " · ".join(missing)
            + ") — اضبطه من سياسة غرامة تأخير الإقرار قبل تقديم إقرار متأخر."
        )
    for account, label in (
        (policy.expense_account, "مصروف غرامات التأخير"),
        (policy.payable_account, "غرامات مستحقة للمصلحة"),
    ):
        if account.company_id != vat_return.company_id:
            raise ValueError(f"حساب {label} تابع لشركة أخرى — صحّح الربط.")
        if not account.is_active:
            raise ValueError(f"حساب {label} غير نشط — صحّح الربط.")
    entry = post_journal(
        company=vat_return.company,
        entry_date=today,
        description=f"غرامة تأخير تقديم إقرار {vat_return.period_key} ({days_late} يوم)",
        lines=[
            {"account": policy.expense_account, "debit": penalty, "credit": Decimal("0")},
            {"account": policy.payable_account, "debit": Decimal("0"), "credit": penalty},
        ],
        source_type="vat_return_penalty",
        source_id=str(vat_return.pk),
        created_by=user,
    )
    vat_return.late_penalty = penalty
    vat_return.penalty_entry = entry
    return days_late, penalty


@transaction.atomic
def submit_vat_return(vat_return: VatReturn, user=None) -> VatReturn:
    """تقديم الإقرار: ينشئ سجل تقديم في التقويم الضريبي (فيوقف تنبيه
    الفترة) ويسجَّل في سجل التدقيق. التسوية بقيد منفصل صريح (settle).

    TAX-03: الأرقام تُعاد حسابها من الفواتير المرحّلة لحظة التقديم
    (تحت قفل الصف) فتدخل الفواتير المتأخرة بعد إنشاء المسودة؛
    الاعتماد على الأرقام المخزنة كان يقدّم إقرارًا ناقصًا."""
    passed = vat_return
    vat_return = _lock_vat_return(vat_return)
    if vat_return.status != VatReturn.Status.DRAFT:
        raise ValueError("هذا الإقرار مقدَّم بالفعل.")
    # ترتيب التقديم: إقرار شهر لا يُقدَّم قبل إقرار الشهر السابق إن كان
    # فيه مستندات ضريبية مرحّلة. تقديم اللاحق أولًا يجعله يضم ضريبة
    # السابق (الافتتاحي) فيُعلن المبلغ مرتين، ويبقى السابق بلا أرقام
    # صحيحة ولا يُسوَّى.
    earlier = _earlier_unfiled_vat_month(vat_return.company, vat_return.period_start)
    if earlier is not None:
        raise ValueError(
            f"قدّم إقرار {earlier} الأول — فيه مستندات ضريبية مرحّلة لم تُعلن بعد، "
            "وتقديم إقرار الشهر التالي قبلها يجعله تراكميًا فلا يُسوَّى."
        )
    # لا تقديم عن فترة لم تنتهِ: الشهر الجاري قد تدخله فواتير بعد التقديم
    # فلا يعود الإقرار يعبّر عن الفترة كلها، وسجل التقديم في التقويم
    # الضريبي يغلق الفترة على المصلحة قبل انتهائها. الشرط: آخر يوم في
    # الفترة مضى فعلًا (نهاية الشهر الماضي أو أقدم).
    today = clock_today()
    if vat_return.period_end >= today:
        raise ValueError(
            "لا يمكن تقديم إقرار عن فترة لم تنتهِ بعد — آخر يوم فيها "
            f"{vat_return.period_end} لم يمضِ. قدِّم الإقرار بعد انتهاء الفترة."
        )
    # A3: أرقام المعاينة/المسودة كما رآها المستخدم قبل التقديم.
    preview_figures = {
        "opening_balance": vat_return.opening_balance,
        "output_tax": vat_return.output_tax,
        "input_tax": vat_return.input_tax,
        "net_payable": vat_return.net_payable,
    }
    live_preview = _recompute_vat_figures(vat_return)
    # A2: لقطة تفصيلة الأكواد على صف الإقرار نفسه لحظة التقديم.
    vat_return.code_breakdown_snapshot = live_preview["by_code"]
    from alerts.models import TaxFilingRecord
    from alerts.services import tax_due_periods

    periods = tax_due_periods(vat_return.company)["periods"]
    period = next((p for p in periods if p["period_key"] == vat_return.period_key), None)

    def _as_date(value):
        """`tax_due_periods` تُرجع تواريخ ISO كنصوص.

        تمرير النص إلى `DateField` يُنشئ الكائن في الذاكرة نصًّا (Django لا
        يحوّله قبل الحفظ)، فيسقط حساب أيام التأخير `today - due_date`
        بـTypeError — 500 على تقديم الإقرار في أول تقديم لكل فترة.
        """
        if isinstance(value, str):
            return datetime.date.fromisoformat(value)
        return value

    # الفترة غير موجودة في قائمة المستحق إما لأن سجل تقديمها موجود
    # بالفعل أو لأنها خارج نطاق التقويم (شركة جديدة قبل إنشائها
    # مثلًا). في الحالتين get_or_create: create() وحدها كانت تصطدم
    # بقيد الوحدة (company, period_key) إن وُجد السجل فتفشل عملية
    # التقديم كلها بدل إكمالها وربط السجل القائم.
    record, _ = TaxFilingRecord.objects.get_or_create(
        company=vat_return.company,
        period_key=vat_return.period_key,
        defaults={
            "period_start": _as_date(period["period_start"] if period else vat_return.period_start),
            "period_end": _as_date(period["period_end"] if period else vat_return.period_end),
            "due_date": _as_date(period["due_date"] if period else vat_return.period_end + datetime.timedelta(days=15)),
            "filed_by": user,
            "notes": "إقرار قيمة مضافة",
        },
    )
    # غرامة التأخير: تُقيَّم قبل تثبيت التقديم، فإقرار متأخر بلا ربط حسابات
    # يُرفض كاملًا ولا يُعلن على المصلحة.
    _assess_late_filing_penalty(
        vat_return,
        _as_date(record.due_date) or (vat_return.period_end + datetime.timedelta(days=15)),
        user=user,
    )
    vat_return.status = VatReturn.Status.SUBMITTED
    vat_return.submitted_by = user
    vat_return.submitted_at = timezone.now()
    vat_return.filed_record = record
    vat_return.save(
        update_fields=[
            "opening_balance",
            "output_tax",
            "input_tax",
            "other_movements",
            "net_payable",
            "status",
            "submitted_by",
            "submitted_at",
            "filed_record",
            "code_breakdown_snapshot",
            "late_days",
            "late_penalty",
            "penalty_entry",
        ]
    )
    submitted_figures = {
        "opening_balance": vat_return.opening_balance,
        "output_tax": vat_return.output_tax,
        "input_tax": vat_return.input_tax,
        "net_payable": vat_return.net_payable,
    }
    # التسوية اليدوية قيد صريح لا مجرد رقم على الإقرار: بلا ترحيلها
    # يبقى رصيد 2100 في الدفتر على ضريبة الفواتير وحدها، فتُدفع/تُسترد
    # تسوية الإقرار كاملة عليه ويبقى فيه فرق دائم بقيمة التسوية.
    # تُرحّل هنا (لحظة التقديم) لأن التسوية لا تُعدّل بعد التقديم.
    _post_manual_adjustment(vat_return, user)
    difference = {k: _to_cents(submitted_figures[k] - preview_figures[k]) for k in submitted_figures}
    if vat_return.adjustment_reason:
        diff_reason = vat_return.adjustment_reason
    elif any(difference.values()):
        diff_reason = "فواتير مرحّلة بعد إنشاء/تحديث المسودة دخلت عند التقديم"
    else:
        diff_reason = "لا فرق بين المعاينة والمقدَّم"
    log_action(
        user=user,
        company=vat_return.company,
        action="submit",
        resource_type="vat_return",
        object_id=vat_return.pk,
        label=vat_return.period_key,
        details={
            "net_payable": str(vat_return.net_payable),
            "adjustment": str(vat_return.adjustment),
            "reason": vat_return.adjustment_reason,
            # A3: المعاينة مقابل المقدَّم والفرق وسببه في التدقيق.
            "preview": {k: str(v) for k, v in preview_figures.items()},
            "submitted": {k: str(v) for k, v in submitted_figures.items()},
            "difference": {k: str(v) for k, v in difference.items()},
            "difference_reason": diff_reason,
        },
    )
    _sync_vat_return(passed, vat_return)
    return vat_return


def tax_code_usage(code):
    """استخدام الكود في مستندات مرحّلة **ومسودات** وأصناف — أساس حارس تعديله/حذفه.

    نسبة الضريبة المخزنة على سطر الفاتورة هي مصدر حساب الضريبة، لكن
    «قابلية الاسترداد» تُقرأ من بطاقة الكود الحية عند إعداد الإقرار
    (reports._purchase_tax_split). فتغييرها — أو حذف الكود (SET_NULL
    على سطور الشراء) — يعيد تصنيف ضريبة فواتير مرحّلة ويغيّر إقرارات
    شهور أُعدّت، بلا قيد ولا أثر.

    المسودات داخلة كذلك: سطر مسودة يحمل الكود يترحّل لاحقًا بمعالجة
    الكود وقت الترحيل، فحذف الكود أو قلب قابليته للاسترداد بين إنشاء
    المسودة وترحيلها يغيّر تصنيف ضريبتها بعد أن اعتُمدت في الشاشة.
    """
    from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
    from retail.models import Product, SalesInvoice, SalesInvoiceLine

    draft_purchase = (PurchaseInvoice.Status.DRAFT,)
    draft_sales = (SalesInvoice.Status.DRAFT, SalesInvoice.Status.PENDING_APPROVAL)
    return {
        "purchase_lines": PurchaseInvoiceLine.objects.filter(tax_code=code, invoice__status="POSTED").count(),
        "sales_lines": SalesInvoiceLine.objects.filter(tax_code=code, invoice__status="POSTED").count(),
        "draft_purchase_lines": PurchaseInvoiceLine.objects.filter(
            tax_code=code, invoice__status__in=draft_purchase
        ).count(),
        "draft_sales_lines": SalesInvoiceLine.objects.filter(tax_code=code, invoice__status__in=draft_sales).count(),
        "products": Product.objects.filter(tax_code=code).count(),
    }


def assert_tax_code_treatment_editable(code, *, changes_treatment):
    """يمنع تغيير معالجة كود مستخدم، أو حذفه، بأثر رجعي على إقرارات سابقة."""
    usage = tax_code_usage(code)
    used = (
        usage["purchase_lines"]
        + usage["sales_lines"]
        + usage["draft_purchase_lines"]
        + usage["draft_sales_lines"]
        + usage["products"]
    )
    if not used:
        return
    where = (
        f"{usage['purchase_lines']} سطر شراء و{usage['sales_lines']} سطر بيع مرحّل "
        f"و{usage['draft_purchase_lines']} سطر شراء مسودة و{usage['draft_sales_lines']} سطر بيع مسودة "
        f"و{usage['products']} صنف"
    )
    if changes_treatment:
        raise ValueError(
            f"الكود مستخدم في {where} — تغيير «قابلية الاسترداد» أو «الفئة» يعيد تصنيف ضريبة "
            "فواتير مرحّلة ويغيّر إقرارات شهور سابقة. أوقف الكود (سريان ينتهي) وأنشئ كودًا جديدًا "
            "بالمعالجة الجديدة."
        )
    raise ValueError(
        f"الكود مستخدم في {where} — لا يُحذف، وإلا فقدت سطور الفواتير مرجعها وتغيّر تصنيف ضريبتها. "
        "أوقفه (أوقف التنشيط أو أنهِ سريانه) بدل الحذف."
    )


def vat_account_balance(company):
    """رصيد حساب ضريبة القيمة المضافة 2100 من القيود الفعّالة.

    موجب = مستحق علينا يُدفع، سالب = رصيد لنا يُسترد. القيود الفعّالة
    (مرحّلة + معكوسة يلغيها قيد العكس) كما في EFFECTIVE_STATUSES — نفس
    حساب available_liability_balance لالتزام المرتبات.
    """
    from django.db.models import Sum

    from accounting.models import JournalLine
    from accounting.services import EFFECTIVE_STATUSES

    totals = JournalLine.objects.filter(
        entry__company=company,
        entry__status__in=EFFECTIVE_STATUSES,
        account=vat_account(company),
    ).aggregate(credit=Sum("credit"), debit=Sum("debit"))
    return (totals["credit"] or Decimal("0")) - (totals["debit"] or Decimal("0"))


def vat_settled_totals(vat_returns) -> dict:
    """المسدَّد لكل إقرار في استعلام واحد — {return_id: total}.

    نفس قاعدة ``vat_settled_total`` بالضبط (نفس المصدر ونفس نوع الحركة)،
    لكن مجموعًا مرة واحدة لكل الإقرارات. لوحة الاستحقاقات تقرأ المسدد
    لكل إقرار داخل الأفق مع كل فتح للرئيسية، فاستعلام لكل إقرار كان
    يجعل عدد الاستعلامات ينمو مع عدد الفترات.
    """
    from accounting.models import JournalEntry
    from treasury.models import TreasuryTransaction

    returns = list(vat_returns)
    if not returns:
        return {}
    ids = {str(vat_return.pk): vat_return.pk for vat_return in returns}
    totals = {pk: Decimal("0") for pk in ids.values()}
    transactions = TreasuryTransaction.objects.filter(
        company=returns[0].company,
        journal_entry__source_type="vat_settlement",
        journal_entry__source_id__in=list(ids),
        journal_entry__status=JournalEntry.Status.POSTED,
    ).select_related("journal_entry")
    for txn in transactions:
        key = txn.journal_entry.source_id
        if key not in ids:
            continue
        totals[ids[key]] += txn.amount if txn.kind == TreasuryTransaction.Kind.PAYMENT else -txn.amount
    return {pk: _to_cents(total) for pk, total in totals.items()}


def vat_settled_total(vat_return) -> Decimal:
    """إجمالي ما سُدّد من الإقرار: حركات تسويته المرحّلة على الخزينة.

    التسوية الجزئية تُرحَّل كحركة خزينة موسومة vat_settlement بمصدر
    الإقرار، فمجموعها الفعّال هو المسدَّد فعلًا. بلا هذا المجموع كان
    الإقرار لا يعرف أنه سُدّد بعضه فيرفض أي تسوية تانية أو يقبل تكرار
    السداد كاملًا.
    """
    return vat_settled_totals([vat_return]).get(vat_return.pk, Decimal("0"))


def vat_refunded_total(vat_return) -> Decimal:
    """إجمالي ما استُرد نقدًا من رصيد الإقرار الدائن (الصفوف الحيّة).

    مثل vat_settled_total للمسدَّد: الصف يبقى بعد إلغائه، فالمجموع من
    الصفوف غير الملغاة وحدها. بلا هذا المجموع كان الاسترداد الجزئي
    يمنع أي استرداد تالٍ (الإقرار يُقفل من أول استرداد) ويُقبل استرداد
    يتجاوز الرصيد الدائن.
    """
    from .models import VatReturnRefund

    total = VatReturnRefund.objects.filter(vat_return=vat_return, cancelled_at__isnull=True).aggregate(
        total=dj_models.Sum("amount")
    )["total"]
    return _to_cents(total or Decimal("0"))


def _refresh_vat_refund_state(locked: VatReturn, user=None) -> VatReturn:
    """اشتقاق حالة الإقرار من صفوف الاسترداد (تحت قفل الصف).

    REFUND عند استرداد الرصيد الدائن كاملًا، وSUBMITTED ما دام باقٍ،
    وقيد الإقفال (settlement_entry) يتبع نفس الشرط مثل السداد تمامًا.
    """
    refunded = vat_refunded_total(locked)
    net = locked.net_payable or Decimal("0")
    if net >= 0:
        return locked
    update_fields = []
    if refunded >= _to_cents(-net):
        last = (
            locked.refunds.filter(cancelled_at__isnull=True)
            .select_related("treasury_transaction")
            .order_by("-refund_date", "-pk")
            .first()
        )
        entry_id = last.treasury_transaction.journal_entry_id if last and last.treasury_transaction_id else None
        if entry_id and locked.settlement_entry_id != entry_id:
            locked.settlement_entry_id = entry_id
            update_fields.append("settlement_entry")
        if locked.status != VatReturn.Status.REFUND:
            locked.status = VatReturn.Status.REFUND
            update_fields.append("status")
        if locked.settled_at is None:
            locked.settled_at = timezone.now()
            update_fields.append("settled_at")
    else:
        if locked.status == VatReturn.Status.REFUND:
            locked.status = VatReturn.Status.SUBMITTED
            update_fields.append("status")
        if locked.settlement_entry_id is not None:
            locked.settlement_entry = None
            update_fields.append("settlement_entry")
        if locked.settled_at is not None:
            locked.settled_at = None
            update_fields.append("settled_at")
    if update_fields:
        locked.save(update_fields=update_fields)
    return locked


@transaction.atomic
def settle_vat_return(
    vat_return: VatReturn,
    *,
    treasury_account,
    settlement_date,
    amount=None,
    user=None,
    confirm_negative_treasury=None,
    allow_credit_refund=False,
    note="",
):
    """تسوية إقرار مقدَّم: صافي مستحق يُدفع (مدين 2100 / دائن الخزينة)،
    وصافي دائن يُسترد (مدين الخزينة / دائن 2100). قيد واحد متوازن.

    TAX-04: قفل صف الإقرار أولًا (قبل قفل الخزينة دائمًا) —
    تسويتان متزامنتان: الثانية تنتظر ثم ترى settlement_entry
    فتُرفض، فلا ينشأ قيدان ولا تُخصم الخزينة مرتين.

    settlement_date إلزامي وهو تاريخ السداد/الاسترداد الفعلي:
    به يُرحَّل قيد التسوية وتُسجَّل حركة الخزينة، لا بنهاية فترة
    الإقرار — إقرار يناير المسدد في 20 فبراير يظهر خروج نقديته
    في فبراير، وpost_journal يتحقق أن فترة ذلك التاريخ مفتوحة.

    التسوية تمرّ على post_treasury_transaction لا على إنشاء حركة
    خزينة مباشرة، فتشملها ضوابط الخزينة نفسها: رفض الحساب غير
    النشط، وطلب تأكيد صريح عند صرف أكبر من الرصيد، وبوابة الاعتماد
    المالي، وتحديث الرصيد تحت قفل الحساب. وسم القيد يبقى
    vat_settlement (مصدر نظامي معفى من حظر الترحيل داخل فترة إقرار
    مقدَّم) حتى لا تتغير معاملة تاريخ التسوية الواقع داخل فترة
    الإقرار المقدَّم.
    """
    if settlement_date is None or settlement_date == "":
        raise ValueError("تاريخ التسوية الفعلي إلزامي.")
    if isinstance(settlement_date, str):
        try:
            settlement_date = datetime.date.fromisoformat(settlement_date)
        except ValueError:
            raise ValueError("تاريخ التسوية غير صحيح (YYYY-MM-DD).") from None
    if isinstance(settlement_date, datetime.datetime):
        settlement_date = settlement_date.date()
    if not isinstance(settlement_date, datetime.date):
        raise ValueError("تاريخ التسوية غير صحيح (YYYY-MM-DD).")
    passed = vat_return
    vat_return = _lock_vat_return(vat_return)
    if vat_return.status in (VatReturn.Status.SETTLED, VatReturn.Status.REFUND):
        # REFUND مقفول بنفس منطق SETTLED: الرصيد الدائن استُرد كاملًا.
        raise ValueError("هذا الإقرار سُوّي بالفعل — مسدد/مسترد بالكامل، لا تسوية أخرى عليه.")
    if vat_return.status != VatReturn.Status.SUBMITTED:
        raise ValueError("التسوية بعد التقديم فقط.")
    if vat_return.settlement_entry_id is not None:
        raise ValueError("هذا الإقرار سُوّي بالفعل.")
    net = vat_return.net_payable
    if net == 0:
        raise ValueError("صافي الإقرار صفر — لا تسوية مطلوبة.")
    if net < 0 and not allow_credit_refund:
        # رصيد دائن آخر الفترة لا يُسترد تلقائيًا: يبقى في 2100 فيدخل
        # افتتاحيًا في إقرار الشهر التالي حتى يُستهلك. الاسترداد النقدي
        # إجراء صريح (allow_credit_refund) لا يمرّ به مسار التسوية العادي.
        raise ValueError(
            f"صافي الإقرار {net} رصيد دائن — يُرحّل افتتاحيًا إلى إقرار الشهر التالي، "
            "ولا يُسترد تلقائيًا. لا تسوية نقدية على رصيد دائن."
        )
    if treasury_account.company_id != vat_return.company_id:
        raise ValueError("حساب الخزينة لا ينتمي إلى الشركة.")
    # حارس الرصيد: 2100 يحمل مستحق الإقرار عند التقديم (submit). لو الرصيد
    # أقل من المبلغ (قيد تقديم مُعكوس، أو إقرار سابق استهلكه) فالتسوية كانت
    # تدفع أو تسترد نقدًا لا يقابله مستحق. الفحص على الرصيد المتاح كله.
    available = vat_account_balance(vat_return.company)
    # التسوية الجزئية: المتاح قد يغطي بعض المستحق فقط (رصيد 2100 أقل من
    # صافي الإقرار). كان ذلك يمنع أي سداد ويترك الإقرار SUBMITTED للأبد
    # بلا مسار. الآن يُسدَّد المتاح ويبقى الباقي مستحقًا على الإقرار.
    already_settled = vat_settled_total(vat_return) if net > 0 else Decimal("0")
    outstanding = _to_cents(net - already_settled) if net > 0 else _to_cents(-net)
    if net > 0:
        if outstanding <= 0:
            raise ValueError("هذا الإقرار سُوّي بالفعل.")
        pay_amount = _to_cents(Decimal(str(amount))) if amount not in (None, "") else outstanding
        if pay_amount <= 0:
            raise ValueError("مبلغ التسوية يجب أن يكون أكبر من صفر.")
        if pay_amount > outstanding:
            raise ValueError(f"مبلغ التسوية {pay_amount} أكبر من المتبقي على الإقرار ({outstanding}).")
        if available < pay_amount:
            raise ValueError(
                f"رصيد ضريبة القيمة المضافة (2100) المتاح {available} لا يغطي مبلغ التسوية {pay_amount} — "
                "سدّد المتاح (تسوية جزئية) أو راجع الإقرار والقيود."
            )
    else:
        # الرصيد الدائن: الاسترداد النقدي صريح، والمبلغ المطلوب يُقرأ ولا
        # يُتجاهل. استرداد جزئي يبقى مسموحًا ويترك الباقي على الإقرار،
        # تمامًا كالسداد الجزئي — وإلا استُرد الرصيد كله رغمًا عن الطالب.
        already_refunded = vat_refunded_total(vat_return)
        outstanding = _to_cents(-net - already_refunded)
        if outstanding <= 0:
            raise ValueError("رصيد هذا الإقرار الدائن استُرد بالفعل — لا استرداد آخر عليه.")
        pay_amount = _to_cents(Decimal(str(amount))) if amount not in (None, "") else outstanding
        if pay_amount <= 0:
            raise ValueError("مبلغ الاسترداد يجب أن يكون أكبر من صفر.")
        if pay_amount > outstanding:
            raise ValueError(f"مبلغ الاسترداد {pay_amount} أكبر من المتبقي للاسترداد ({outstanding}).")
        # الحارس على الرصيد المتاح يقارن المبلغ المطلوب لا الصافي كله:
        # استرداد جزئي سابق خفّض 2100، فمقارنته بالصافي تمنع إكمال الباقي.
        if -available < pay_amount:
            raise ValueError(
                f"الرصيد المتاح للاسترداد في 2100 ({-available}) لا يغطي مبلغ الاسترداد ({pay_amount}) — لا يُسترد أكثر مما استُحق."
            )

    from treasury.models import TreasuryTransaction
    from treasury.services import post_treasury_transaction

    # صرف المستحق (PAYMENT): مدين 2100 / دائن الخزينة. استرداد الرصيد
    # الدائن (RECEIPT): مدين الخزينة / دائن 2100 — نفس سطري القيد
    # القديمين، لكن عبر الخزينة فتُطبَّق ضوابطها كلها.
    # رصيد 2100 هنا يساوي الصافي بما فيه التسوية اليدوية، لأن التسوية
    # تُرحّل قيدًا صريحًا على 2100 عند التقديم (submit) — فالتسوية
    # تُقفل الحساب ولا تُبقي فيه بقية.
    txn = post_treasury_transaction(
        company=vat_return.company,
        treasury_account=treasury_account,
        kind=(TreasuryTransaction.Kind.PAYMENT if net > 0 else TreasuryTransaction.Kind.RECEIPT),
        amount=pay_amount,
        transaction_date=settlement_date,
        description=f"تسوية إقرار القيمة المضافة {vat_return.period_key}",
        counterpart_account=vat_account(vat_return.company),
        created_by=user,
        confirm_negative_treasury=confirm_negative_treasury,
        # قيد التسوية يحرّك خزينة فرع بعينه، فيُنسب لفرعها حتى
        # يظهر في ميزان الفرع نفسه لا في «كل الفروع» فقط.
        branch=treasury_account.branch,
        journal_source_type="vat_settlement",
        journal_source_id=str(vat_return.pk),
    )
    entry = txn.journal_entry
    # كل تسوية (كاملة أو جزئية) تُسجَّل دفعةً في سجل الدفعات: السجل هو
    # المصدر الوحيد لـ«المسدَّد»، فإقرار مقفل بلا صف دفعة يجعل التقارير
    # تقرأ صفرًا بينما الحالة تقول «مسوّى».
    if net > 0:
        already = _to_cents(vat_settled_total(vat_return) - pay_amount)
        VatReturnPayment.objects.create(
            vat_return=vat_return,
            amount=pay_amount,
            payment_date=settlement_date,
            treasury_account=treasury_account,
            treasury_transaction=txn,
            created_by=user,
            note=(
                str(note or "")[:300]
                or ("تسوية كاملة" if already <= 0 and _to_cents(pay_amount) >= _to_cents(net) else "تسوية جزئية")
            ),
        )
        _refresh_vat_payment_state(vat_return, user)
    if net < 0:
        from .models import VatReturnRefund

        # صف الدفعة السالب: الاسترداد حركة نقدية على الإقرار، فتُوثَّق في سجل
        # الدفعات كما يُوثَّق السداد — بدل أن يبقى الدين مسجَّلًا في تعليق
        # كود. «المسدَّد» يستثني السالب، والاسترداد يُقرأ من صفوف
        # VatReturnRefund كما كان.
        VatReturnPayment.objects.create(
            vat_return=vat_return,
            amount=-_to_cents(pay_amount),
            payment_date=settlement_date,
            treasury_account=treasury_account,
            treasury_transaction=txn,
            created_by=user,
            note=(f"استرداد رصيد دائن — {str(note or '')[:280]}"),
        )
        VatReturnRefund.objects.create(
            vat_return=vat_return,
            amount=pay_amount,
            refund_date=settlement_date,
            treasury_account=treasury_account,
            treasury_transaction=txn,
            created_by=user,
            note=str(note or "")[:300],
        )
        # الحالة والقفل يُشتقان من صفوف الاسترداد: REFUND عند استرداد
        # الرصيد كاملًا، وإلا يبقى SUBMITTED بباقيه.
        _refresh_vat_refund_state(vat_return, user)
    # التسوية الكاملة وحدها تُغلق الإقرار؛ الجزئية تبقيه SUBMITTED بباقيه
    # حتى تُكمَّل بتسوية تالية.
    elif _to_cents(vat_settled_total(vat_return)) >= _to_cents(net):
        vat_return.settlement_entry = entry
        vat_return.save(update_fields=["settlement_entry"])
    _sync_vat_return(passed, vat_return)
    log_action(
        user=user,
        company=vat_return.company,
        action="post",
        resource_type="vat_return",
        object_id=vat_return.pk,
        label=vat_return.period_key,
        details={
            "settlement": entry.number,
            "treasury_transaction": txn.pk,
            "net": str(net),
            "settlement_date": str(settlement_date),
        },
    )
    return vat_return


def _parse_settlement_date(value):
    """تاريخ سداد/تسوية فعلي (date أو YYYY-MM-DD) — إلزامي وواضح."""
    if value is None or value == "":
        raise ValueError("تاريخ التسوية الفعلي إلزامي.")
    if isinstance(value, str):
        try:
            value = datetime.date.fromisoformat(value)
        except ValueError:
            raise ValueError("تاريخ التسوية غير صحيح (YYYY-MM-DD).") from None
    if isinstance(value, datetime.datetime):
        value = value.date()
    if not isinstance(value, datetime.date):
        raise ValueError("تاريخ التسوية غير صحيح (YYYY-MM-DD).")
    return value


def vat_return_paid_amount(vat_return: VatReturn) -> Decimal:
    """مجموع الدفعات الحيّة (غير الملغاة) على الإقرار — مصدر الحقيقة للمسدَّد."""
    from django.db.models import Sum

    from django.db.models import Q

    from accounting.models import JournalEntry

    # الدفعة تُحتسب «مسددة» ما دام قيدها ساريًا: عكس التسوية من شاشة
    # الإقرار يقلب القيد POSTED، فتنزل من المسدَّد تلقائيًا بلا صف يتيم.
    total = (
        VatReturnPayment.objects.filter(vat_return=vat_return, cancelled_at__isnull=True, amount__gt=0)
        .filter(
            Q(treasury_transaction__isnull=True)
            | Q(treasury_transaction__journal_entry__status=JournalEntry.Status.POSTED)
        )
        .aggregate(total=Sum("amount"))["total"]
    )
    return _to_cents(total or Decimal("0"))


def _refresh_vat_payment_state(locked: VatReturn, user=None) -> VatReturn:
    """إعادة حساب المسدَّد وحالة الإقفال من الدفعات الحيّة (تحت قفل الصف).

    الإقرار يُقفل ماليًا (settlement_entry) فقط حين يصير المتبقي صفرًا؛
    وقبل ذلك يبقى مفتوحًا برصيد متبقٍ حتى لو سُدّد منه جزء. وإلغاء دفعة
    يعيده مفتوحًا ويمسح الإقفال، فلا يبقى إقرار «مقفل» ورصيده غير مسدَّد.
    """
    paid = vat_return_paid_amount(locked)
    net = locked.net_payable or Decimal("0")
    update_fields = ["paid_amount"]
    locked.paid_amount = paid
    if net > 0 and paid >= net:
        last = (
            VatReturnPayment.objects.filter(vat_return=locked, cancelled_at__isnull=True)
            .select_related("treasury_transaction")
            .order_by("-payment_date", "-pk")
            .first()
        )
        entry_id = last.treasury_transaction.journal_entry_id if last and last.treasury_transaction_id else None
        if entry_id and locked.settlement_entry_id != entry_id:
            locked.settlement_entry_id = entry_id
            update_fields.append("settlement_entry")
        if locked.settled_at is None:
            locked.settled_at = timezone.now()
            update_fields.append("settled_at")
    else:
        if locked.settlement_entry_id is not None:
            locked.settlement_entry = None
            update_fields.append("settlement_entry")
        if locked.settled_at is not None:
            locked.settled_at = None
            update_fields.append("settled_at")
    # الحالة مشتقة من الدفعات، لا مضبوطة يدويًا: SETTLED عند تمام السداد،
    # وSUBMITTED ما دام هناك باقٍ. الإقفال (settlement_entry) يتبع نفس الشرط.
    if locked.status not in (VatReturn.Status.OFFSET, VatReturn.Status.REFUND):
        wanted = VatReturn.Status.SETTLED if net > 0 and paid >= net else VatReturn.Status.SUBMITTED
        # لا رجوع من OFFSET هنا (له مسار صريح)، لكن SETTLED يرجع SUBMITTED
        # حين يختل شرطه: عكس تسوية، أو صيرورة الإقرار رصيدًا دائنًا بعد
        # تصفير التسوية اليدوية.
        if locked.status != wanted:
            locked.status = wanted
            update_fields.append("status")
    locked.save(update_fields=update_fields)
    return locked


@transaction.atomic
def pay_vat_return(
    vat_return: VatReturn,
    *,
    amount,
    treasury_account,
    payment_date,
    user=None,
    confirm_negative_treasury=None,
    note="",
):
    """سداد إقرار مقدَّم بمبلغ صريح (جزئي أو كامل) — على مسار التسوية نفسه.

    مسار واحد للتسوية: الكاملة والجزئية والمقاصة كلها تمرّ على
    settle_vat_return وتُسجَّل صفًا في VatReturnPayment، فلا تنفصل الحالة
    عن السجل: أي تقرير يقرأ «المسدَّد» من الدفعات يرى كل تسوية.
    """
    return settle_vat_return(
        vat_return,
        treasury_account=treasury_account,
        settlement_date=payment_date,
        amount=amount,
        user=user,
        confirm_negative_treasury=confirm_negative_treasury,
        note=note,
    )


@transaction.atomic
def cancel_vat_payment(payment: VatReturnPayment, *, reason, user=None) -> VatReturnPayment:
    """إلغاء دفعة سداد: عكس قيدها وإرجاع الإقرار مفتوحًا بالمتبقي.

    الإلغاء لا يحذف الصف ولا قيده: قيد عكسي بتاريخ الإلغاء (لا يُعاد كتابة
    الماضي)، والدفعة تُوسم ملغاة بالسبب ومَن ألغاها، والمسدَّد يُعاد حسابه
    من الدفعات الحيّة.
    """
    reason = str(reason or "").strip()
    if not reason:
        raise ValueError("إلغاء الدفعة يحتاج سببًا مكتوبًا يُسجَّل في سجل التدقيق.")
    # القفل على صف الدفعة وحده: select_related على حركة خزينة قابلة للفراغ
    # يُنتج join خارجيًا لا يقبله FOR UPDATE في PostgreSQL.
    payment = VatReturnPayment.objects.select_for_update().get(pk=payment.pk)
    if payment.cancelled_at is not None:
        raise ValueError("هذه الدفعة ملغاة بالفعل.")
    vat_return = _lock_vat_return(payment.vat_return)
    if vat_return.status == VatReturn.Status.OFFSET:
        raise ValueError("الإقرار مقفل مقابل الرصيد الدائن — لا إلغاء لدفعة عليه.")

    from accounting.models import JournalEntry
    from treasury.services import reverse_treasury_transaction

    reversal_entry = None
    txn = payment.treasury_transaction
    if txn is not None and txn.journal_entry_id is not None:
        reverse_treasury_transaction(txn, created_by=user, from_document=True)
        reversal_entry = JournalEntry.objects.filter(
            company=vat_return.company, source_type="treasury_reversal", source_id=str(txn.pk)
        ).first()
    payment.cancelled_at = timezone.now()
    payment.cancelled_by = user
    payment.cancel_reason = reason[:300]
    payment.reversal_entry = reversal_entry
    payment.save(update_fields=["cancelled_at", "cancelled_by", "cancel_reason", "reversal_entry"])
    _refresh_vat_payment_state(vat_return, user)
    log_action(
        user=user,
        company=vat_return.company,
        action="reverse",
        resource_type="vat_return",
        object_id=vat_return.pk,
        label=vat_return.period_key,
        details={
            "event": "vat_return_payment_cancelled",
            "payment": payment.pk,
            "amount": str(payment.amount),
            "reason": reason,
            "remaining_after": str(vat_return.remaining_amount),
            "payment_status": vat_return.payment_status,
            "reversal_entry": reversal_entry.number if reversal_entry is not None else "",
        },
    )
    return payment


def _earlier_unfiled_vat_month(company, period_start, months_back=24):
    """أقدم شهر قبل الفترة فيه حركة ضريبة على 2100 بلا إقرار مقدَّم — أو None.

    الفحص على **الدفتر** لا على نوع المستند: كل ما يزيد 2100 داخل الشهر
    (فواتير بيع وشراء، مطعم، مقاولات، طبية، استيراد، قيد يدوي) ضريبة لم
    تُعلن إن لم يكن للشهر إقرار. حصر الفحص في فواتير البيع/الشراء كان
    يفوّت باقي المصادر، فيُقدَّم إقرار لاحق تراكميًا ويبقى الشهر السابق
    بلا أرقام صحيحة ولا يُسوَّى.

    تُستبعد القيود النظامية التي لا تغيّر أرقام الإقرار (تسويته، الإقفال،
    الافتتاحي، إعادة التقييم...) من FILED_PERIOD_EXEMPT_SOURCES، وكذلك ما
    يزيد الحركة الدائنة فقط: شهر فيه سداد فقط ليس شهر ضريبة غير معلنة.

    البحث محدود بـ24 شهرًا: ما قبلها خارج نطاق التقويم الضريبي العملي.
    """
    from django.db.models.functions import TruncMonth

    from accounting.models import JournalLine
    from accounting.services import EFFECTIVE_STATUSES, FILED_PERIOD_EXEMPT_SOURCES

    # الشهر المقدَّم يُعرَف من تاريخ بداية فترته لا من مفتاح نصي: المفتاح
    # قد يكون فارغًا في إقرارات أُنشئت خارج create_vat_return، فيُقرأ شهر
    # مقدَّم على أنه غير مقدَّم.
    filed = {
        (day.year, day.month)
        for day in VatReturn.objects.filter(
            company=company,
            status__in=VAT_FILED_STATUSES,
            period_start__lt=period_start,
        ).values_list("period_start", flat=True)
    }
    start = period_start - datetime.timedelta(days=31 * months_back)
    # مصادر الافتتاحي: القيد الافتتاحي الرسمي (opening_entry) مستبعد أصلًا،
    # وهذان مصدران مستخدمان في مسارات الافتتاح/التصحيح — لا يمثلان نشاطًا
    # ضريبيًا يُقدَّم عنه إقرار.
    opening_sources = ("opening_entry", "opening_balance", "opening_adjustment")
    rows = (
        JournalLine.objects.filter(
            entry__company=company,
            entry__status__in=EFFECTIVE_STATUSES,
            entry__entry_date__gte=start,
            entry__entry_date__lt=period_start,
            account=vat_account(company),
        )
        .exclude(entry__source_type__in=FILED_PERIOD_EXEMPT_SOURCES)
        .exclude(entry__source_type__in=opening_sources)
        .annotate(month=TruncMonth("entry__entry_date"))
        .values("month")
        .annotate(credit=dj_models.Sum("credit"), debit=dj_models.Sum("debit"))
    )
    if not filed:
        # شركة لم تقدّم أي إقرار بعد: قيودها اليدوية قبل أول تقديم هي
        # رصيد افتتاحي بطبيعتها (تدخل افتتاحي أول إقرار)، لا شهر ضريبة
        # غير معلنة — وإلا مُنعت كل شركة تبدأ نشاطها بقيد افتتاحي يدوي
        # على 2100 من تقديم أول إقرار لها. المستندات (فواتير/مطعم/مقاولات/
        # طبية) تظل محسوبة في كل الأحوال.
        rows = rows.exclude(entry__source_type="")
    pending = []
    for row in rows:
        if row["month"] is None:
            continue
        accrued = _to_cents((row["credit"] or Decimal("0")) - (row["debit"] or Decimal("0")))
        if accrued <= 0:
            continue
        key = (row["month"].year, row["month"].month)
        if key not in filed:
            pending.append(key)
    return f"{pending[0][0]:04d}-{pending[0][1]:02d}" if pending else None


@transaction.atomic
def reverse_vat_settlement(vat_return: VatReturn, *, user=None) -> VatReturn:
    """عكس تسوية إقرار مقدَّم: حركة الخزينة وقيدها والتسوية اليدوية معًا.

    عكس حركة التسوية من شاشة الخزينة كان يردّ النقد ويرجّع 2100 دائنًا
    ويترك الإقرار حاملًا settlement_entry معكوسًا فيرفض أي تسوية تانية.
    المسار الصحيح واحد: من شاشة الإقرار، فتُعكس الحركة وقيدها معًا
    (from_document) وتُصفَّر التسوية اليدوية ويعود الإقرار قابلًا للتسوية.
    """
    from accounting.models import JournalEntry
    from treasury.models import TreasuryTransaction
    from treasury.services import reverse_treasury_transaction

    locked = _lock_vat_return(vat_return)
    if locked.settlement_entry_id is None:
        if locked.status == VatReturn.Status.OFFSET:
            raise ValueError(
                "هذا الإقرار مقفل مقابل رصيد دائن — لا تسوية نقدية تُعكس. "
                "لفتحه استخدم «فتح إقرار مقفل» (reopen) بسبب مكتوب."
            )
        raise ValueError("الإقرار غير مسوَّى — لا تسوية تُعكس.")
    if locked.settlement_entry.status != JournalEntry.Status.POSTED:
        raise ValueError("قيد التسوية معكوس بالفعل.")
    txn = TreasuryTransaction.objects.filter(journal_entry_id=locked.settlement_entry_id).first()
    if txn is None:
        raise ValueError("تسوية الإقرار بلا حركة خزينة — راجع سجل التدقيق.")
    reverse_treasury_transaction(txn, created_by=user, from_document=True)
    locked.refresh_from_db()
    # الدفعة التي أنشأتها هذه التسوية تُلغى معها — والتي أنشأتها تسوية
    # جزئية سابقة تبقى حيّة. بلا ذلك تبقى الدفعة «مسددة» في السجل بينما
    # قيدها معكوس، فتُقرأ الحالة SETTLED ويُرفض أي سداد تالٍ.
    reversal_entry = JournalEntry.objects.filter(
        company=locked.company, source_type="treasury_reversal", source_id=str(txn.pk)
    ).first()
    for payment in VatReturnPayment.objects.select_for_update().filter(vat_return=locked, treasury_transaction=txn):
        if payment.cancelled_at is not None:
            continue
        payment.cancelled_at = timezone.now()
        payment.cancelled_by = user
        payment.cancel_reason = "عكس تسوية الإقرار"
        payment.reversal_entry = reversal_entry
        payment.save(update_fields=["cancelled_at", "cancelled_by", "cancel_reason", "reversal_entry"])
    # الاسترداد الذي أنشأته هذه التسوية يُلغى معها بنفس المنطق: الصف يبقى
    # للأثر وقيده معكوس، والحالة تعود مشتقة من الصفوف الحيّة.
    from .models import VatReturnRefund

    for refund in VatReturnRefund.objects.select_for_update().filter(vat_return=locked, treasury_transaction=txn):
        if refund.cancelled_at is not None:
            continue
        refund.cancelled_at = timezone.now()
        refund.cancelled_by = user
        refund.cancel_reason = "عكس تسوية الإقرار"
        refund.reversal_entry = reversal_entry
        refund.save(update_fields=["cancelled_at", "cancelled_by", "cancel_reason", "reversal_entry"])
    # الحالة والمسدَّد يعودان مشتقين من الدفعات الحيّة. التسوية اليدوية
    # **لا** تُصفَّر بعكس السداد: تصفيرها كان يغيّر صافي إقرار مقدَّم بأثر
    # رجعي، وقد أُلغي ذلك عمدًا (accounting/services.py، ٢٠ ديسمبر ٢٠٢٦).
    _refresh_vat_payment_state(locked, user)
    _refresh_vat_refund_state(locked, user)
    locked.refresh_from_db()
    log_action(
        user=user,
        company=locked.company,
        action="reverse",
        resource_type="vat_return",
        object_id=locked.pk,
        label=locked.period_key,
        details={"settlement_reversal": str(locked.settlement_entry_id), "treasury_transaction": txn.pk},
    )
    return locked


# ملاحظة دفعة المقاصة: بها يُتعرَّف على دفعة المقاصة عند فتح الإقرار،
# فلا تُلغى أي دفعة أخرى (نقدية أو جزئية) بالخطأ.
OFFSET_PAYMENT_NOTE = "مقاصة مقابل رصيد دائن"


@transaction.atomic
def settle_vat_return_by_offset(vat_return: VatReturn, *, reason, user=None) -> VatReturn:
    """إقفال إقرار مقدَّم مقابل رصيد دائن ناتج عن عكس — بلا حركة نقدية.

    الحالة التي يعالجها: فاتورة أُعلنت ضريبتها في إقرار ثم عُكست بعد
    التقديم. قيد العكس ألغى الالتزام من 2100 (صار صفرًا)، وإقرار الشهر
    المقدَّم ما زال يقول «مستحق» فلا يقبله حارس الرصيد في التسوية
    النقدية، ويبقى معلقًا بلا مسار.

    المتبقي بعد سداد جزئي يُقفل كذلك: إقرار سُدّد منه جزء نقدًا ثم عُكست
    فاتورة فصار 2100 صفرًا لا مسار له غيرهما (السداد يرفض لغياب الرصيد
    والمقاصة كانت ترفض لوجود سداد) — فتُقفل المقاصة المتبقي وحده.

    الإقفال إجراء صريح يقرره المحاسب بسبب مكتوب: لا يُرحّل قيدًا لأن
    الدفتر صافٍ أصلًا (قيد الفاتورة وقيد عكسها يلغي أحدهما الآخر في
    2100)، وأي قيد هنا يخلق التزامًا أو رصيدًا وهميًا. الأثر المسجَّل:
    حالة الإقرار OFFSET + السبب + مَن قرره ومتى + سجل تدقيق.
    """
    reason = str(reason or "").strip()
    if not reason:
        raise ValueError("الإقفال مقابل الرصيد الدائن يحتاج سببًا مكتوبًا يُسجَّل في سجل التدقيق.")
    passed = vat_return
    vat_return = _lock_vat_return(vat_return)
    if vat_return.status == VatReturn.Status.OFFSET:
        raise ValueError("هذا الإقرار مقفل مقابل الرصيد الدائن بالفعل.")
    if vat_return.status != VatReturn.Status.SUBMITTED:
        raise ValueError("الإقفال مقابل الرصيد الدائن بعد التقديم فقط.")
    if vat_return.settlement_entry_id is not None:
        raise ValueError("هذا الإقرار سُوّي نقدًا بالفعل.")
    if vat_return.net_payable <= 0:
        raise ValueError("لا مستحق على هذا الإقرار — لا شيء يُقفل.")
    paid_so_far = vat_return_paid_amount(vat_return)
    # المتبقي بعد أي سداد جزئي هو ما يُقفل. كان الإقفال ممنوعًا كليًا بعد
    # سداد نقدي، فإقرار سُدّد منه 400 ثم عُكست فاتورة صار 2100 صفرًا يقع في
    # مأزق: السداد النقدي يرفض (لا رصيد يغطي المتبقي) والمقاصة ترفض (سبق
    # سداد نقدي) — فلا مسار إقفال نظامي إلا بإلغاء سداد وقع فعلًا.
    # القرار المحاسبي: تُقفل المقاصة **المتبقي وحده** (صافي الإقرار − ما
    # سُدّد نقدًا)، وتبقى الدفعات النقدية على حالها في السجل والتدقيق.
    remaining = _to_cents(vat_return.net_payable) - _to_cents(paid_so_far)
    if remaining <= 0:
        raise ValueError("لا مستحق متبقٍ على هذا الإقرار — لا شيء يُقفل مقابل الرصيد الدائن.")
    available = vat_account_balance(vat_return.company)
    if available > 0:
        raise ValueError(
            f"رصيد 2100 المتاح {available} يغطي المستحق — سوِّ الإقرار نقدًا من الخزينة، "
            "والإقفال مقابل الرصيد الدائن للحالة التي صار فيها الرصيد صفرًا أو دائنًا بعد عكس."
        )
    before = {"status": vat_return.status, "net_payable": str(vat_return.net_payable), "balance": str(available)}
    # المقاصة تُسجَّل دفعةً أيضًا (بلا خزينة): الإقرار «سُوّي»، فالسجل
    # يقول ذلك بدل أن يقرأ المسدَّد صفرًا على إقرار مقفل.
    VatReturnPayment.objects.create(
        vat_return=vat_return,
        amount=remaining,
        payment_date=vat_return.period_end,
        treasury_account=None,
        treasury_transaction=None,
        created_by=user,
        note=(
            OFFSET_PAYMENT_NOTE
            if paid_so_far == 0
            else f"{OFFSET_PAYMENT_NOTE} — المتبقي بعد سداد نقدي {_to_cents(paid_so_far)}"
        ),
    )
    vat_return.status = VatReturn.Status.OFFSET
    vat_return.offset_reason = reason
    vat_return.offset_settled_at = timezone.now()
    vat_return.offset_settled_by = user
    vat_return.save(update_fields=["status", "offset_reason", "offset_settled_at", "offset_settled_by"])
    _refresh_vat_payment_state(vat_return, user)
    log_action(
        user=user,
        company=vat_return.company,
        action="post",
        resource_type="vat_return",
        object_id=vat_return.pk,
        label=vat_return.period_key,
        details={
            "event": "vat_return_offset_settled",
            "reason": reason,
            "before": before,
            "after": {"status": vat_return.status, "balance": str(available)},
        },
    )
    _sync_vat_return(passed, vat_return)
    return vat_return


@transaction.atomic
def reopen_vat_return_by_offset(vat_return: VatReturn, *, reason, user=None) -> VatReturn:
    """فتح إقرار أُقفل مقابل رصيد دائن (OFFSET) — إلغاء قرار لا عكس قيد.

    المقاصة ليست سدادًا نقديًا: لا قيد ولا حركة خزينة ولا أثر في 2100،
    والأثر الوحيد المسجَّل قرار إداري (الحالة + السبب + من قرره + وقت).
    فالتراجع عنها **إلغاء ذلك القرار** وإعادة الإقرار إلى حالته المشتقة
    من الدفعات الحيّة — بلا قيد عكسي ولا أثر في الدفتر، تمامًا كما لم
    يُرحَّل قيد عند الإقفال.

    لا يُفتح إقرار OFFSET إن كان بعده إقرار مقدَّم أو مسدَّد: أرقام
    اللاحق صدرت على أساس الإقفال، ففتح السابق يغيّر ما أُعلن عنه.
    """
    reason = str(reason or "").strip()
    passed = vat_return
    locked = _lock_vat_return(vat_return)
    if locked.status != VatReturn.Status.OFFSET:
        raise ValueError("هذا الإقرار ليس مقفلًا مقابل رصيد دائن — لا شيء يُفتح.")
    if not reason:
        raise ValueError("فتح إقرار مقفل يحتاج سببًا مكتوبًا يُسجَّل في سجل التدقيق.")
    # كل حالة «اعتُمد فيها الإقرار» تمنع فتح الأقدم: التقديم والسداد
    # والمقاصة والاسترداد. إسقاط OFFSET وREFUND كان يسمح بفتح إقرار شهر
    # سابق رغم أن إقرار الشهر التالي أُقفل بالمقاصة أو استُرد.
    later = VatReturn.objects.filter(
        company=locked.company,
        period_start__gt=locked.period_end,
        status__in=(
            VatReturn.Status.SUBMITTED,
            VatReturn.Status.SETTLED,
            VatReturn.Status.OFFSET,
            VatReturn.Status.REFUND,
        ),
    ).exists()
    if later:
        raise ValueError("لا يُفتح إقرار سُوّي بعده إقرار مقدَّم — افتح اللاحق أولًا أو ابدأ من آخر فترة مقدَّمة.")
    from accounting.services import period_open_for

    if not period_open_for(locked.company, locked.period_end):
        raise ValueError("السنة المالية مقفولة — لا يُعدَّل إقرار داخلها.")
    before = {
        "status": locked.status,
        "net_payable": str(locked.net_payable),
        "balance": str(vat_account_balance(locked.company)),
    }
    # الدفعة التي أنشأتها المقاصة تُلغى (لا تُحذف) — نفس عرف cancel_vat_payment.
    cancelled = 0
    for payment in VatReturnPayment.objects.select_for_update().filter(
        vat_return=locked,
        treasury_transaction__isnull=True,
        note=OFFSET_PAYMENT_NOTE,
        cancelled_at__isnull=True,
    ):
        payment.cancelled_at = timezone.now()
        payment.cancelled_by = user
        payment.cancel_reason = "فتح إقرار مقفل مقابل رصيد دائن"
        payment.save(update_fields=["cancelled_at", "cancelled_by", "cancel_reason"])
        cancelled += 1
    locked.offset_reason = ""
    locked.offset_settled_at = None
    locked.offset_settled_by = None
    # SUBMITTED صراحةً أولًا: `_refresh_vat_payment_state` لا ترجع من OFFSET
    # بمساراتها العادية (للإقفال مسار صريح)، فنضبط الحالة قبل الاشتقاق.
    locked.status = VatReturn.Status.SUBMITTED
    locked.save(update_fields=["status", "offset_reason", "offset_settled_at", "offset_settled_by"])
    _refresh_vat_payment_state(locked, user)
    locked.refresh_from_db()
    log_action(
        user=user,
        company=locked.company,
        action="reopen",
        resource_type="vat_return",
        object_id=locked.pk,
        label=locked.period_key,
        details={
            "event": "vat_return_offset_reopened",
            "reason": reason,
            "before": before,
            "after": {
                "status": locked.status,
                "balance": str(vat_account_balance(locked.company)),
                "paid": str(vat_return_paid_amount(locked)),
            },
            "cancelled_payments": cancelled,
        },
    )
    _sync_vat_return(passed, locked)
    return locked


def wht_account_balance(company):
    """رصيد 2130 (ضريبة خصم منبع مستحقة) من القيود الفعّالة — موجب = مستحق للمصلحة."""
    from django.db.models import Sum

    from accounting.models import JournalLine
    from accounting.services import EFFECTIVE_STATUSES

    totals = JournalLine.objects.filter(
        entry__company=company,
        entry__status__in=EFFECTIVE_STATUSES,
        account=withholding_tax_account(company),
    ).aggregate(credit=Sum("credit"), debit=Sum("debit"))
    return _to_cents((totals["credit"] or Decimal("0")) - (totals["debit"] or Decimal("0")))


@transaction.atomic
def create_wht_settlement(company, period_start, period_end, user=None, notes=""):
    """إنشاء مستند تسوية خصم منبع لفترة: لقطة المخصوم لكل مورّد + رصيد 2130.

    اللقطة لا تُعاد حسابها لاحقًا: المستند دليل على ما أُعلن في الفترة،
    وتعديل فاتورة قديمة لا يغيّر مستندًا صادرًا. الفترة الواحدة لها
    مستند واحد (قيد الوحدة) فلا تُسوّى مرة ثانية.
    """
    from contracting.models import Subcontractor, SubcontractorCertificate
    from logistics.models import OwnerSettlement
    from partners.models import Supplier
    from purchasing.models import PurchaseInvoice

    from .models import WhtSettlement, WhtSettlementLine

    period_key = f"{period_start:%Y-%m}"
    if period_end < period_start:
        raise ValueError("فترة التسوية غير صحيحة: نهايتها قبل بدايتها.")
    # مستند الفترة واحد لكل شركة. مفتاح الشهر يحرس الشهر التقويمي وحده،
    # ففترة ١٥ يناير — ١٤ فبراير كانت تمرّ بجانب مستند ١–٣١ يناير وتُسوّي
    # الخصم نفسه مرتين. الحارس هنا على التداخل الفعلي لا على المفتاح.
    overlap = (
        WhtSettlement.objects.filter(
            company=company,
            period_start__lte=period_end,
            period_end__gte=period_start,
        )
        .order_by("period_start")
        .first()
    )
    if overlap is not None:
        raise ValueError(
            f"فترة التسوية ({period_start} — {period_end}) تتداخل مع مستند قائم "
            f"({overlap.period_key}: {overlap.period_start} — {overlap.period_end}) — "
            "الخصم نفسه لا يُسوّى مرتين؛ صحّح الفترة أو استخدم المستند القائم."
        )
    report = withholding_tax_report(company, period_start, period_end)
    rows = report.get("suppliers") or []
    if not rows:
        raise ValueError("لا يوجد خصم منبع على فواتير شراء مرحّلة في هذه الفترة — لا شيء يُسوّى.")
    settlement = WhtSettlement.objects.create(
        company=company,
        period_key=period_key,
        period_start=period_start,
        period_end=period_end,
        ledger_balance=wht_account_balance(company),
        notes=str(notes or "")[:300],
        created_by=user,
    )
    # الطرف الواحد سطر واحد: مقاول باطن مربوط بمورّد، وعنده فاتورة شراء
    # في الفترة نفسها، كان يطلع صفين في التقرير وسطرين في المستند لنفس
    # المورّد — وخصم المنبع في المستند يُجمَّع لكل مورّد. فتُدمج الصفوف
    # بالمورّد (أو بالمقاول حين لا مورّد له)، ويبقى تفصيل المصدر — فاتورة
    # شراء أم شهادة باطن — في لقطة المستند لا في سطوره.
    parties = {}
    for row in rows:
        subcontractor_id = row.get("subcontractor_id")
        supplier_id = row.get("supplier_id")
        owner_id = row.get("owner_id")
        if owner_id is not None:
            # صاحب العربية طرف في جدول المورّدين نفسه، فسطر المستند يُجمع
            # بمورّده: خصمه مع فواتير شرائه (إن وُجدت) في سطر واحد للطرف،
            # واسمه من بطاقة المورّد لا من نص فارغ.
            supplier_id = owner_id
        if subcontractor_id is not None:
            # شهادة مقاول باطن: الطرف مقاول لا مورّد فاتورة. يُربط بمورّد
            # المقاول إن كان في بطاقته مورّد مرتبط، وإلا يبقى بلا مورّد.
            supplier_id = (
                Subcontractor.objects.filter(pk=subcontractor_id).values_list("supplier_id", flat=True).first()
            )
        key = ("supplier", supplier_id) if supplier_id is not None else ("subcontractor", subcontractor_id)
        party = parties.setdefault(
            key,
            {
                "supplier_id": supplier_id,
                "subcontractor_ids": [],
                "name": str(row.get("supplier_name") or ""),
                "count": 0,
                "base": Decimal("0"),
                "wht": Decimal("0"),
            },
        )
        if supplier_id is not None:
            party["name"] = (
                Supplier.objects.filter(pk=supplier_id).values_list("name", flat=True).first() or party["name"]
            )
        if subcontractor_id is not None and subcontractor_id not in party["subcontractor_ids"]:
            party["subcontractor_ids"].append(subcontractor_id)
        party["count"] += int(row.get("invoices") or 0)
        party["base"] += _to_cents(Decimal(str(row.get("base") or "0")))
        party["wht"] += _to_cents(Decimal(str(row.get("wht_amount") or "0")))

    total = Decimal("0")
    for party in parties.values():
        documents = []
        if party["supplier_id"] is not None:
            documents += [
                {
                    "number": inv["number"],
                    "date": inv["invoice_date"].isoformat(),
                    "base": str(_to_cents(inv["subtotal"] or Decimal("0"))),
                    "wht": str(_to_cents(inv["wht_amount"] or Decimal("0"))),
                    "kind": "purchase_invoice",
                }
                for inv in PurchaseInvoice.objects.filter(
                    company=company,
                    supplier_id=party["supplier_id"],
                    status=PurchaseInvoice.Status.POSTED,
                    invoice_date__gte=period_start,
                    invoice_date__lte=period_end,
                    wht_amount__gt=0,
                )
                .order_by("invoice_date", "pk")
                .values("number", "invoice_date", "subtotal", "wht_amount")
            ]
        if party["supplier_id"] is not None:
            # تسويات صاحب العربية المحتجَز فيها خصم منبع: تظهر في لقطة
            # المستند كدليل على مصدر الخصم، لا رقمًا بلا مستند.
            documents += [
                {
                    "number": sett["number"],
                    "date": sett["settlement_date"].isoformat(),
                    "base": str(_to_cents(sett["wht_base"] or Decimal("0"))),
                    "wht": str(_to_cents(sett["wht_amount"] or Decimal("0"))),
                    "kind": "owner_settlement",
                }
                for sett in OwnerSettlement.objects.filter(
                    company=company,
                    owner_id=party["supplier_id"],
                    status=OwnerSettlement.Status.POSTED,
                    settlement_date__gte=period_start,
                    settlement_date__lte=period_end,
                    wht_amount__gt=0,
                )
                .order_by("settlement_date", "pk")
                .values("number", "settlement_date", "wht_base", "wht_amount")
            ]
        for subcontractor_id in party["subcontractor_ids"]:
            documents += [
                {
                    "number": cert["number"] or f"شهادة {cert['pk']}",
                    "date": cert["certificate_date"].isoformat(),
                    "base": str(_to_cents(cert["amount"] or Decimal("0"))),
                    "wht": str(_to_cents(cert["withholding_amount"] or Decimal("0"))),
                    "kind": "subcontractor_certificate",
                }
                for cert in SubcontractorCertificate.objects.filter(
                    company=company,
                    contract__subcontractor_id=subcontractor_id,
                    status=SubcontractorCertificate.Status.APPROVED,
                    certificate_date__gte=period_start,
                    certificate_date__lte=period_end,
                    withholding_amount__gt=0,
                )
                .order_by("certificate_date", "pk")
                .values("pk", "number", "certificate_date", "amount", "withholding_amount")
            ]
        wht = _to_cents(party["wht"])
        WhtSettlementLine.objects.create(
            settlement=settlement,
            supplier_id=party["supplier_id"],
            supplier_name=str(party["name"] or "")[:255],
            invoices_count=party["count"],
            base_amount=_to_cents(party["base"]),
            wht_amount=wht,
            documents=documents,
        )
        total += wht
    settlement.total_withheld = total
    settlement.save(update_fields=["total_withheld"])
    log_action(
        user=user,
        company=company,
        action="create",
        resource_type="wht_settlement",
        object_id=settlement.pk,
        label=settlement.period_key,
        details={
            "total_withheld": str(total),
            "ledger_balance": str(settlement.ledger_balance),
            "suppliers": len(parties),
        },
    )
    return settlement


def wht_settlement_paid_total(settlement) -> Decimal:
    """المسدَّد على المستند من الدفعات الحيّة (غير الملغاة) — مصدر الحالة.

    صف الدفعة يبقى بعد إلغائها للأثر، فلا يُقرأ المسدَّد من مجموع الصفوف
    كلها: الملغاة خرج قيدها من الدفتر ولم يبقَ لها أثر مالي.
    """
    from .models import WhtSettlementPayment

    total = WhtSettlementPayment.objects.filter(settlement=settlement, cancelled_at__isnull=True).aggregate(
        total=dj_models.Sum("amount")
    )["total"]
    return _to_cents(total or Decimal("0"))


def refresh_wht_settlement_state(settlement):
    """إعادة اشتقاق المسدَّد والحالة من الدفعات الحيّة (تحت قفل المستند).

    السداد والإلغاء يمرّان من هنا، فحالة المستند ومبلغه المسدَّد يتبعان
    الدفعات الفعّالة دائمًا ولا تُكتبان يدويًا في مسار واحد دون الآخر.
    """
    from .models import WhtSettlement

    paid = wht_settlement_paid_total(settlement)
    withheld = _to_cents(settlement.total_withheld or Decimal("0"))
    settlement.paid_amount = paid
    if paid >= withheld and withheld > 0:
        settlement.status = WhtSettlement.Status.PAID
        if settlement.settled_at is None:
            settlement.settled_at = timezone.now()
    else:
        settlement.status = WhtSettlement.Status.PARTIAL if paid > 0 else WhtSettlement.Status.DRAFT
        settlement.settled_at = None
    settlement.save(update_fields=["paid_amount", "status", "settled_at"])
    return settlement


@transaction.atomic
def pay_wht_settlement(
    settlement,
    *,
    amount,
    treasury_account,
    payment_date,
    user=None,
    confirm_negative_treasury=None,
    note="",
):
    """سداد مستند تسوية خصم المنبع: مدين 2130 / دائن الخزينة (جزئي أو كامل).

    لا يُسدَّد أكثر من إجمالي المخصوم في المستند، ولا أكثر من رصيد 2130
    المتاح في الدفتر: تسوية الخصم تُخرج ما خُصم فعلًا، لا ما لم يُخصم.
    """
    from treasury.models import TreasuryTransaction
    from treasury.services import post_treasury_transaction

    from .models import WhtSettlement, WhtSettlementPayment

    amount = _to_cents(Decimal(str(amount if amount not in (None, "") else "0")))
    if amount <= 0:
        raise ValueError("مبلغ السداد يجب أن يكون أكبر من صفر.")
    payment_date = _parse_settlement_date(payment_date)
    locked = WhtSettlement.objects.select_for_update().get(pk=settlement.pk)
    if locked.status == WhtSettlement.Status.PAID:
        raise ValueError("هذا المستند مسدد بالكامل.")
    # تاريخ السداد الفعلي: لا مستقبل (مال لم يُدفع) ولا قبل نهاية الفترة
    # (الخصم لم يصبح مستحقًا للمصلحة بعد، فسداد 2130 قبله يجعله مدينًا بلا
    # التزام مقابل ويُخرج نقدية عن خصم لم يُورَّد).
    if payment_date > clock_today():
        raise ValueError(f"تاريخ السداد ({payment_date}) مستقبلي — لا يُسدَّد مبلغ لم يُدفع بعد.")
    if payment_date < locked.period_end:
        raise ValueError(
            f"تاريخ السداد ({payment_date}) قبل نهاية فترة المستند ({locked.period_end}) — "
            "الخصم يُورَّد للمصلحة بعد انتهاء الفترة، لا قبلها."
        )
    paid = wht_settlement_paid_total(locked)
    remaining = _to_cents((locked.total_withheld or Decimal("0")) - paid)
    if remaining <= 0:
        raise ValueError("لا متبقي على هذا المستند.")
    if amount > remaining:
        raise ValueError(f"المبلغ {amount} يتجاوز المتبقي على المستند {remaining}.")
    if treasury_account.company_id != locked.company_id:
        raise ValueError("حساب الخزينة لا ينتمي إلى الشركة.")
    available = wht_account_balance(locked.company)
    if available < amount:
        raise ValueError(
            f"رصيد 2130 المتاح {available} لا يغطي مبلغ السداد {amount} — "
            "الخصم المسجل في الدفتر أقل من المبلغ المطلوب سداده."
        )
    txn = post_treasury_transaction(
        company=locked.company,
        treasury_account=treasury_account,
        kind=TreasuryTransaction.Kind.PAYMENT,
        amount=amount,
        transaction_date=payment_date,
        description=f"تسوية خصم المنبع {locked.period_key}",
        counterpart_account=withholding_tax_account(locked.company),
        created_by=user,
        confirm_negative_treasury=confirm_negative_treasury,
        branch=treasury_account.branch,
        journal_source_type="wht_settlement",
        journal_source_id=str(locked.pk),
    )
    WhtSettlementPayment.objects.create(
        settlement=locked,
        amount=amount,
        payment_date=payment_date,
        treasury_account=treasury_account,
        treasury_transaction=txn,
        note=str(note or "")[:300],
        created_by=user,
    )
    paid = _to_cents(paid + amount)
    refresh_wht_settlement_state(locked)
    log_action(
        user=user,
        company=locked.company,
        action="post",
        resource_type="wht_settlement",
        object_id=locked.pk,
        label=locked.period_key,
        details={
            "event": "wht_settlement_payment",
            "amount": str(amount),
            "paid_total": str(paid),
            "remaining": str(locked.remaining_amount),
            "treasury_transaction": txn.pk,
            "entry": txn.journal_entry.number if txn.journal_entry_id else "",
        },
    )
    return locked


@transaction.atomic
def cancel_wht_settlement_payment(payment, *, reason, user=None):
    """إلغاء دفعة سداد تسوية خصم المنبع: عكس قيدها وإرجاع المتبقي.

    بلا هذا المسار كان سداد التسوية بالخطأ لا يُصحَّح: حركة الخزينة
    ترفض العكس (حركة مستند)، وعكس القيد من دفتر اليومية — لو مرّ —
    يرد 2130 ويترك المستند «مسددًا» بلا مسار لإعادة السداد، فينفصل
    المستند عن الأستاذ. الإلغاء يعكس الحركة والقيد معًا، ويوسم الصف
    ملغى بالسبب ومَن ألغاه، ويعيد اشتقاق المسدَّد والحالة من الدفعات
    الحيّة.
    """
    from accounting.models import JournalEntry
    from treasury.services import reverse_treasury_transaction

    from .models import WhtSettlement, WhtSettlementPayment

    reason = str(reason or "").strip()
    if not reason:
        raise ValueError("إلغاء الدفعة يحتاج سببًا مكتوبًا يُسجَّل في سجل التدقيق.")
    payment = WhtSettlementPayment.objects.select_for_update().get(pk=payment.pk)
    if payment.cancelled_at is not None:
        raise ValueError("هذه الدفعة ملغاة بالفعل.")
    settlement = WhtSettlement.objects.select_for_update().get(pk=payment.settlement_id)
    reversal_entry = None
    txn = payment.treasury_transaction
    if txn is not None and txn.journal_entry_id is not None:
        reverse_treasury_transaction(txn, created_by=user, from_document=True)
        reversal_entry = JournalEntry.objects.filter(
            company=settlement.company, source_type="treasury_reversal", source_id=str(txn.pk)
        ).first()
    payment.cancelled_at = timezone.now()
    payment.cancelled_by = user
    payment.cancel_reason = reason[:300]
    payment.reversal_entry = reversal_entry
    payment.save(update_fields=["cancelled_at", "cancelled_by", "cancel_reason", "reversal_entry"])
    refresh_wht_settlement_state(settlement)
    log_action(
        user=user,
        company=settlement.company,
        action="reverse",
        resource_type="wht_settlement",
        object_id=settlement.pk,
        label=settlement.period_key,
        details={
            "event": "wht_settlement_payment_cancelled",
            "payment": payment.pk,
            "amount": str(payment.amount),
            "reason": reason,
            "paid_total": str(settlement.paid_amount),
            "remaining": str(settlement.remaining_amount),
            "payment_status": settlement.status,
            "reversal_entry": reversal_entry.number if reversal_entry is not None else "",
        },
    )
    return payment
