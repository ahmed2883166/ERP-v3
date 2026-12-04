"""خدمات الضرائب: خصم المنبع وإقرار القيمة المضافة.

- خصم المنبع: على صافي فاتورة الشراء قبل الضريبة (المعتاد المصري)؛
  وعلى فاتورة البيع الآجل بالطريقة نفسها (يخصمها العميل منا).
- إقرار القيمة المضافة: يُملأ من الفواتير المرحّلة فقط (من ملخص
  ضريبة المبيعات نفسه)؛ التقديم ينشئ سجل تقديم في التقويم الضريبي
  (فيوقف تنبيه الفترة)، والتسوية قيد منفصل صريح.
"""
import datetime
from decimal import Decimal, ROUND_HALF_UP

from django.db import models as dj_models
from django.db import transaction
from django.utils import timezone

from accounting.services import get_account, post_journal
from audit.services import log_action
from core.models import Company

from .models import DEFAULT_WHT_RATES, VatReturn, WithholdingTaxRate

CENT = Decimal("0.01")


def _to_cents(value: Decimal) -> Decimal:
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


# ---------------------------------------------------------------- خصم المنبع
def seed_wht_rates(company: Company):
    """بذر نسب خصم المنبع المصرية القياسية للشركة (مرة واحدة)."""
    existing = set(
        WithholdingTaxRate.objects.filter(company=company)
        .values_list("name", flat=True))
    to_create = [
        WithholdingTaxRate(company=company, name=name, rate=rate)
        for name, rate in DEFAULT_WHT_RATES
        if name not in existing
    ]
    WithholdingTaxRate.objects.bulk_create(to_create)
    return WithholdingTaxRate.objects.filter(company=company, is_active=True)


def compute_wht(subtotal: Decimal, wht_rate: Decimal) -> Decimal:
    """مبلغ خصم المنبع = الصافي قبل الضريبة × النسبة (HALF_UP)."""
    if not wht_rate:
        return Decimal("0")
    return _to_cents(
        Decimal(subtotal) * Decimal(wht_rate) / Decimal("100"))


def withholding_tax_report(company: Company, date_from, date_to) -> dict:
    """تقرير خصم المنبع: لكل مورّد ولكل عميل، من الفواتير المرحّلة."""
    from purchasing.models import PurchaseInvoice
    from retail.models import SalesInvoice

    def _per_supplier():
        rows = []
        total_base = Decimal("0")
        total_wht = Decimal("0")
        for row in (
            PurchaseInvoice.objects.filter(
                company=company, status=PurchaseInvoice.Status.POSTED,
                invoice_date__gte=date_from, invoice_date__lte=date_to,
                wht_amount__gt=0,
            )
            .values("supplier__id", "supplier__name")
            .annotate(
                count=dj_models.Count("id"),
                base=dj_models.Sum("subtotal"),
                wht=dj_models.Sum("wht_amount"),
            )
            .order_by("supplier__name")
        ):
            base = row["base"] or Decimal("0")
            wht = row["wht"] or Decimal("0")
            total_base += base
            total_wht += wht
            rows.append({
                "supplier_id": row["supplier__id"],
                "supplier_name": row["supplier__name"],
                "invoices": row["count"],
                "base": str(_to_cents(base)),
                "wht_amount": str(_to_cents(wht)),
            })
        return rows, total_base, total_wht

    def _per_customer():
        rows = []
        total_base = Decimal("0")
        total_wht = Decimal("0")
        for row in (
            SalesInvoice.objects.filter(
                company=company, status=SalesInvoice.Status.POSTED,
                invoice_date__gte=date_from, invoice_date__lte=date_to,
                wht_amount__gt=0,
            )
            .values("customer__id", "customer__name")
            .annotate(
                count=dj_models.Count("id"),
                base=dj_models.Sum("subtotal"),
                wht=dj_models.Sum("wht_amount"),
            )
            .order_by("customer__name")
        ):
            base = row["base"] or Decimal("0")
            wht = row["wht"] or Decimal("0")
            total_base += base
            total_wht += wht
            rows.append({
                "customer_id": row["customer__id"],
                "customer_name": row["customer__name"],
                "invoices": row["count"],
                "base": str(_to_cents(base)),
                "wht_amount": str(_to_cents(wht)),
            })
        return rows, total_base, total_wht

    sup_rows, sup_base, sup_wht = _per_supplier()
    cus_rows, cus_base, cus_wht = _per_customer()
    return {
        "company": company.id,
        "date_from": str(date_from),
        "date_to": str(date_to),
        "note_ar": "خصم المنبع من الفواتير المرحّلة فقط؛ يُحسب على الصافي "
                   "قبل الضريبة. المورّد: خصمناه من المستحق له. العميل: "
                   "خصمه منا في فاتورة آجلة.",
        "suppliers": sup_rows,
        "customers": cus_rows,
        "totals": {
            "supplier_base": str(_to_cents(sup_base)),
            "supplier_wht": str(_to_cents(sup_wht)),
            "customer_base": str(_to_cents(cus_base)),
            "customer_wht": str(_to_cents(cus_wht)),
        },
    }


# ------------------------------------------------------- إقرار القيمة المضافة
def vat_preview(company: Company, period_start, period_end) -> dict:
    """أرقام إقرار عن فترة من الفواتير المرحّلة (ملخص ضريبة المبيعات)."""
    from reports.services import sales_tax

    summary = sales_tax(company, period_start, period_end)
    output = Decimal(str(summary["output"]["net_output_tax"]))
    input_tax = Decimal(str(summary["input"]["net_input_tax"]))
    return {
        "period_start": str(period_start),
        "period_end": str(period_end),
        "period_key": period_start.strftime("%Y-%m"),
        "output_tax": str(_to_cents(output)),
        "input_tax": str(_to_cents(input_tax)),
        "net_payable": str(_to_cents(output - input_tax)),
        "source": {
            "sales_invoices": summary["output"]["sales_invoices"],
            "sales_returns": summary["output"]["sales_returns"],
            "purchase_invoices": summary["input"]["purchase_invoices"],
            "purchase_returns": summary["input"]["purchase_returns"],
        },
    }


def create_vat_return(company: Company, period_start, period_end, user=None) -> VatReturn:
    """إنشاء إقرار مسودة عن شهر (مفتاح YYYY-MM) — مرفوض إن وُجد إقرار
    عن الفترة نفسها."""
    if period_start.day != 1:
        raise ValueError("إقرار القيمة المضافة عن شهر كامل — ابدأ من أول الشهر.")
    preview = vat_preview(company, period_start, period_end)
    obj, created = VatReturn.objects.get_or_create(
        company=company, period_key=preview["period_key"],
        defaults={
            "period_start": period_start,
            "period_end": period_end,
            "output_tax": Decimal(preview["output_tax"]),
            "input_tax": Decimal(preview["input_tax"]),
            "net_payable": Decimal(preview["net_payable"]),
            "created_by": user,
        },
    )
    if not created:
        raise ValueError(
            f"يوجد إقرار بالفعل عن {preview['period_key']} "
            f"(حالته: {obj.get_status_display()}).")
    return obj


def refresh_vat_return(vat_return: VatReturn) -> VatReturn:
    """إعادة ملء إقرار مسودة من الفواتير المرحّلة (مع الاحتفاظ بالتسوية)."""
    if vat_return.status != VatReturn.Status.DRAFT:
        raise ValueError("لا يمكن تحديث إقرار مقدَّم.")
    preview = vat_preview(
        vat_return.company, vat_return.period_start, vat_return.period_end)
    vat_return.output_tax = Decimal(preview["output_tax"])
    vat_return.input_tax = Decimal(preview["input_tax"])
    vat_return.net_payable = _to_cents(
        vat_return.output_tax - vat_return.input_tax + vat_return.adjustment)
    vat_return.save(update_fields=["output_tax", "input_tax", "net_payable"])
    return vat_return


@transaction.atomic
def submit_vat_return(vat_return: VatReturn, user=None) -> VatReturn:
    """تقديم الإقرار: ينشئ سجل تقديم في التقويم الضريبي (فيوقف تنبيه
    الفترة) ويسجَّل في سجل التدقيق. التسوية بقيد منفصل صريح (settle)."""
    if vat_return.status != VatReturn.Status.DRAFT:
        raise ValueError("هذا الإقرار مقدَّم بالفعل.")
    from alerts.models import TaxFilingRecord
    from alerts.services import tax_due_periods

    periods = tax_due_periods(vat_return.company)["periods"]
    period = next(
        (p for p in periods if p["period_key"] == vat_return.period_key), None)
    if period is None:
        # الفترة مقدَّمة في التقويم بالفعل أو خارج نطاقه (شركة جديدة
        # قبل إنشائها مثلًا): نسجّلها مباشرة من تواريخ الإقرار.
        due_date = vat_return.period_end + datetime.timedelta(days=15)
        record = TaxFilingRecord.objects.create(
            company=vat_return.company, period_key=vat_return.period_key,
            period_start=vat_return.period_start,
            period_end=vat_return.period_end,
            due_date=due_date, filed_by=user,
            notes="إقرار قيمة مضافة")
    else:
        record, _ = TaxFilingRecord.objects.get_or_create(
            company=vat_return.company, period_key=vat_return.period_key,
            defaults={
                "period_start": period["period_start"],
                "period_end": period["period_end"],
                "due_date": period["due_date"],
                "filed_by": user,
                "notes": "إقرار قيمة مضافة",
            },
        )
    vat_return.net_payable = _to_cents(
        vat_return.output_tax - vat_return.input_tax + vat_return.adjustment)
    vat_return.status = VatReturn.Status.SUBMITTED
    vat_return.submitted_by = user
    vat_return.submitted_at = timezone.now()
    vat_return.filed_record = record
    vat_return.save(update_fields=[
        "net_payable", "status", "submitted_by", "submitted_at",
        "filed_record"])
    log_action(user=user, company=vat_return.company, action="submit",
               resource_type="vat_return", object_id=vat_return.pk,
               label=vat_return.period_key,
               details={"net_payable": str(vat_return.net_payable),
                        "adjustment": str(vat_return.adjustment),
                        "reason": vat_return.adjustment_reason})
    return vat_return


@transaction.atomic
def settle_vat_return(vat_return: VatReturn, *, treasury_account, user=None):
    """تسوية إقرار مقدَّم: صافي مستحق يُدفع (مدين 2100 / دائن الخزينة)،
    وصافي دائن يُسترد (مدين الخزينة / دائن 2100). قيد واحد متوازن."""
    if vat_return.status != VatReturn.Status.SUBMITTED:
        raise ValueError("التسوية بعد التقديم فقط.")
    if vat_return.settlement_entry is not None:
        raise ValueError("هذا الإقرار سُوّي بالفعل.")
    net = vat_return.net_payable
    if net == 0:
        raise ValueError("صافي الإقرار صفر — لا تسوية مطلوبة.")
    if treasury_account.company_id != vat_return.company_id:
        raise ValueError("حساب الخزينة لا ينتمي إلى الشركة.")
    if net > 0:
        lines = [
            {"account": get_account(vat_return.company, "2100"),
             "debit": net, "credit": Decimal("0")},
            {"account": treasury_account.account,
             "debit": Decimal("0"), "credit": net},
        ]
    else:
        lines = [
            {"account": treasury_account.account,
             "debit": -net, "credit": Decimal("0")},
            {"account": get_account(vat_return.company, "2100"),
             "debit": Decimal("0"), "credit": -net},
        ]
    entry = post_journal(
        company=vat_return.company,
        entry_date=timezone.now().date(),
        description=f"تسوية إقرار القيمة المضافة {vat_return.period_key}",
        lines=lines,
        source_type="vat_settlement",
        source_id=str(vat_return.pk),
        created_by=user,
    )
    # تحديث رصيد الخزينة النقدي كما في باقي حركات الخزينة:
    # دفعنا (net>0) فينقص الرصيد، واسترددنا (net<0) فيزيد.
    locked = treasury_account.__class__.objects.select_for_update().get(
        pk=treasury_account.pk)
    locked.current_balance = treasury_account.current_balance - net
    locked.save(update_fields=["current_balance"])
    vat_return.settlement_entry = entry
    vat_return.save(update_fields=["settlement_entry"])
    log_action(user=user, company=vat_return.company, action="post",
               resource_type="vat_return", object_id=vat_return.pk,
               label=vat_return.period_key,
               details={"settlement": entry.number, "net": str(net)})
    return vat_return
