"""خدمات التجزئة: ترحيل فواتير وعكسها ونقطة بيع ومرتجعات وتحويلات وتسويات.

كل القيود تمر عبر post_journal. تكلفة البضاعة من محرك التكلفة (costing.py)
حسب طريقة كل منتج (FIFO / متوسط متحرك / معيارية) — لا من سعر شراء ثابت.
"""
import datetime
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from accounting.services import get_account, get_or_create_account, post_journal, reverse_journal
from audit.services import log_action
from core.models import Company

from .costing import (
    consume_stock, current_unit_cost, receive_stock, restore_stock,
    standard_unit_cost, transfer_stock,
)
from .models import (
    CustomerReceipt, PosSession, Product, SalesInvoice, SalesInvoiceLine, SalesOrder,
    SalesOrderLine, SalesPayment, SalesQuotation, SalesReturn, Stock,
    StockAdjustment, StockMovement, StockTransfer,
)

CENT = Decimal("0.01")


def _next_number(company: Company, counter_field: str, prefix: str) -> str:
    """رقم متسلسل جديد من عدّاد الشركة (داخل معاملة ذرية)."""
    locked = Company.objects.select_for_update().get(pk=company.pk)
    value = getattr(locked, counter_field) + 1
    setattr(locked, counter_field, value)
    locked.save(update_fields=[counter_field])
    return f"{prefix}-{value:05d}"


def compute_doc_totals(lines, invoice_discount=Decimal("0")):
    """إجماليات مستند من بنوده (بعد خصم البنود).

    الخصم على مستوى المستند يوزَّع على البنود بنسبة كل بند من الإجمالي،
    والضريبة تُحسب على صافي كل بند بعد حصته من الخصم.
    يعيد (subtotal, discount_total, tax_total, total).
    """
    subtotal = Decimal("0")
    for line in lines:
        subtotal += (line.line_total or Decimal("0"))
    subtotal = subtotal.quantize(CENT)
    discount_total = Decimal(str(invoice_discount or "0")).quantize(CENT)
    if discount_total < 0:
        raise ValueError("الخصم لا يمكن أن يكون سالبًا.")
    if discount_total > subtotal:
        raise ValueError("خصم المستند أكبر من إجمالي البنود.")
    tax_total = Decimal("0")
    for line in lines:
        share = (
            (line.line_total / subtotal * discount_total).quantize(CENT)
            if subtotal > 0 else Decimal("0")
        )
        base = line.line_total - share
        tax_total += (base * line.tax_rate / Decimal("100")).quantize(CENT)
    net = subtotal - discount_total
    return subtotal, discount_total, tax_total.quantize(CENT), (net + tax_total).quantize(CENT)


def compute_invoice_totals(invoice: SalesInvoice) -> SalesInvoice:
    """حساب إجماليات الفاتورة من بنودها (خصومات + ضريبة).

    بنود الفاتورة بعملتها: الخصم المدخل (discount_total_fc) والبنود
    بعملة الفاتورة؛ الإجماليات *_fc بالعملة الأصلية، والإجماليات
    (subtotal/discount_total/tax_total/total) بالعملة الأساسية بعد
    التحويل بسعر صرف الفاتورة — فالدفاتر والتقارير بالأساسي دائمًا.
    """
    subtotal_fc, discount_fc, tax_fc, total_fc = compute_doc_totals(
        invoice.lines.all(), invoice.discount_total_fc
    )
    from currency.services import split_invoice_totals

    split = split_invoice_totals(
        invoice.company, invoice.currency, invoice.exchange_rate,
        subtotal_fc, discount_fc, tax_fc, total_fc)
    invoice.subtotal = split["subtotal"]
    invoice.discount_total = split["discount_total"]
    invoice.tax_total = split["tax_total"]
    invoice.total = split["total"]
    invoice.subtotal_fc = split["subtotal_fc"]
    invoice.discount_total_fc = split["discount_total_fc"]
    invoice.tax_total_fc = split["tax_total_fc"]
    invoice.total_fc = split["total_fc"]
    # خصم المنبع: نسبة على الصافي قبل الضريبة بعملة الفاتورة.
    from currency.services import compute_wht_amounts

    wht_fc, wht_base = compute_wht_amounts(
        subtotal_fc - discount_fc, invoice.wht_rate, invoice.exchange_rate)
    invoice.wht_amount_fc = wht_fc
    invoice.wht_amount = wht_base
    return invoice


def customer_outstanding(company, customer) -> Decimal:
    """رصيد العميل المستحق: افتتاحي + فواتير آجلة مرحّلة − تحصيلات − مرتجعات آجلة."""
    total = customer.opening_balance or Decimal("0")
    total += sum(
        (inv.total - (inv.wht_amount or Decimal("0")) for inv in SalesInvoice.objects.filter(
            company=company, customer=customer,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.POSTED,
        )),
        Decimal("0"),
    )
    total -= sum(
        (r.amount for r in CustomerReceipt.objects.filter(
            company=company, customer=customer
        )),
        Decimal("0"),
    )
    total -= sum(
        (ret.total for ret in SalesReturn.objects.filter(
            company=company, customer=customer,
            status=SalesReturn.Status.POSTED, treasury_account__isnull=True,
        )),
        Decimal("0"),
    )
    return total.quantize(CENT)


# ---------------------------------------------------------------------------
# حالة سداد الفواتير — للعرض فقط (لا تغيّر أي ترحيل).
#
# حقيقة الربط: دفعات الفاتورة (SalesPayment) مربوطة بالفاتورة مباشرة
# (تُنشأ عند ترحيل فاتورة نقدي/بنك/مختلط)، أما إيصالات التحصيل
# (CustomerReceipt) فعلى مستوى العميل بلا ربط بفاتورة — والمرتجعات
# مربوطة بالفاتورة (SalesReturn.sales_invoice).
# لذلك تُحسب حالة السداد كالتالي:
# - دفعة مباشرة على الفاتورة + تخصيص إيصالات العميل بتسلسل الأقدم
#   أولًا (FIFO) على فواتيره الآجلة المرحّلة المفتوحة.
# - إيصال التحصيل يستهلك أولًا الرصيد الافتتاحي للعميل (أقدم دين)،
#   ثم الفواتير من الأقدم — لأن حارس التحصيل يحسب المستحق شاملًا
#   الرصيد الافتتاحي، فالإيصال قد يكون سداده لا سداد فاتورة.
# - أي مرتجع مرحّل مربوط بالفاتورة (آجل أو نقدي) يخفّض المستحق
#   عليها: فاتورة أُرجعت بالكامل مستحقها صفر وحالتها "مرتجعة"، لا
#   "غير مسددة". والمدفوع يُحسب بما لا يتجاوز المستحق بعد المرتجعات.
# - فاتورة معكوسة ليست "غير مسددة" — حالتها معكوسة ومغلقة.
# - فاتورة غير مرحّلة بعد (مسودة/بانتظار/معتمدة/مرفوضة) لا حالة سداد
#   لها (لا شيء مستحق عليها بعد).
# ---------------------------------------------------------------------------

PAYMENT_STATUS_PAID = "paid"
PAYMENT_STATUS_PARTIAL = "partial"
PAYMENT_STATUS_UNPAID = "unpaid"
PAYMENT_STATUS_REVERSED = "reversed"
PAYMENT_STATUS_RETURNED = "returned"


def sales_invoice_payment_map(company, invoices):
    """خريطة {معرّف الفاتورة: {payment_status, paid_amount, remaining_amount}}.

    تُحسب لكل عميل مرة واحدة: كل فواتيره الآجلة المرحّلة (لاكتمال
    التخصيص عبر الصفحات)، وإيصالاته، ومرتجعاته — فلا استعلامات N+1.
    """
    from django.db.models import Sum

    invoices = list(invoices)
    result = {}
    if not invoices:
        return result
    by_customer = {}
    for inv in invoices:
        by_customer.setdefault(inv.customer_id, []).append(inv)
    for customer_id, requested in by_customer.items():
        # كل الفواتير المرحّلة للعميل (للتخصيص الصحيح مهما كانت الصفحة).
        posted = list(SalesInvoice.objects.filter(
            company=company, customer_id=customer_id,
            status=SalesInvoice.Status.POSTED,
        ).order_by("invoice_date", "id"))
        posted_ids = [i.pk for i in posted]
        # المرتجعات المرحّلة المرتبطة بفاتورة — أي مرتجع (آجل أو نقدي)
        # يخفّض المستحق على الفاتورة.
        returns = {
            row["sales_invoice_id"]: row["total"] or Decimal("0")
            for row in SalesReturn.objects.filter(
                company=company, customer_id=customer_id,
                status=SalesReturn.Status.POSTED, sales_invoice__isnull=False,
            ).values("sales_invoice_id").annotate(total=Sum("total"))
        }
        # الدفعات المباشرة على الفواتير.
        direct = {
            row["invoice_id"]: row["total"] or Decimal("0")
            for row in SalesPayment.objects.filter(
                invoice_id__in=posted_ids).values("invoice_id").annotate(
                total=Sum("amount"))
        }
        # مجمع الإيصالات (بلا ربط بفاتورة) — يُخصَّص FIFO.
        pool = sum(
            (r.amount for r in CustomerReceipt.objects.filter(
                company=company, customer_id=customer_id)),
            Decimal("0"),
        )
        # الرصيد الافتتاحي أولًا (أقدم دين على العميل).
        if customer_id is not None:
            from partners.models import Customer
            cust = Customer.objects.filter(pk=customer_id).first()
            opening_balance = (cust.opening_balance or Decimal("0")) if cust else Decimal("0")
        else:
            opening_balance = Decimal("0")
        pool -= min(pool, opening_balance)
        # التخصيص: الأقدم أولًا، بما لا يتجاوز المتبقي على كل فاتورة.
        allocated = {}
        for inv in posted:
            owed = (inv.total - (inv.wht_amount or Decimal("0"))
                    - returns.get(inv.pk, Decimal("0"))).quantize(CENT)
            paid_direct = direct.get(inv.pk, Decimal("0"))
            remaining = (owed - paid_direct).quantize(CENT)
            take = Decimal("0")
            if remaining > 0 and pool > 0:
                take = min(remaining, pool)
                pool -= take
            paid = (paid_direct + take).quantize(CENT)
            if owed > 0 and paid > owed:
                paid = owed
            allocated[inv.pk] = (owed, paid if owed > 0 else Decimal("0"))
        for inv in requested:
            if inv.status == SalesInvoice.Status.REVERSED:
                result[inv.pk] = {
                    "payment_status": PAYMENT_STATUS_REVERSED,
                    "paid_amount": Decimal("0"),
                    "remaining_amount": Decimal("0"),
                }
            elif inv.status != SalesInvoice.Status.POSTED:
                result[inv.pk] = {
                    "payment_status": None,
                    "paid_amount": Decimal("0"),
                    "remaining_amount": Decimal("0"),
                }
            else:
                owed, paid = allocated.get(inv.pk, (inv.total, Decimal("0")))
                remaining = (owed - paid).quantize(CENT)
                if owed <= 0:
                    status = PAYMENT_STATUS_RETURNED
                elif paid <= 0:
                    status = PAYMENT_STATUS_UNPAID
                elif paid >= owed:
                    status = PAYMENT_STATUS_PAID
                else:
                    status = PAYMENT_STATUS_PARTIAL
                result[inv.pk] = {
                    "payment_status": status,
                    "paid_amount": paid.quantize(CENT),
                    "remaining_amount": max(remaining, Decimal("0")).quantize(CENT),
                }
    return result


def sales_invoice_payment_for(context, invoice):
    """حالة سداد فاتورة واحدة مع تخزين مؤقت لكل عميل في سياق الطلب."""
    cache = context.setdefault("_sales_payment_map", {})
    key = invoice.customer_id
    if key not in cache:
        cache[key] = sales_invoice_payment_map(
            invoice.company, [invoice])
        # الخريطة تُبنى لكل فواتير العميل المرحّلة، فتكفي لكل فواتيره
        # في الطلب نفسه؛ لكن البناء هنا بفاتورة واحدة يبني خريطة كاملة
        # للعميل — لذا نعيد استخدامها لكل فاتورة أخرى لنفس العميل.
    return cache[key].get(invoice.pk, {
        "payment_status": None,
        "paid_amount": Decimal("0"),
        "remaining_amount": Decimal("0"),
    })


def _sync_invoice_payments(invoice: SalesInvoice):
    """تجهيز دفعات الفاتورة قبل الترحيل حسب طريقة الدفع.

    - آجل: بلا دفعات.
    - نقدي/بنك: دفعة واحدة من حساب الخزينة بقيمة الإجمالي.
    - مختلط: دفعات موجودة أصلًا ويجب أن تساوي الإجمالي.
    """
    if invoice.payment_method == SalesInvoice.PaymentMethod.CREDIT:
        invoice.payments.all().delete()
        return
    if invoice.payment_method == SalesInvoice.PaymentMethod.MIXED:
        rows = list(invoice.payments.all())
        if not rows:
            raise ValueError("الدفع المختلط يحتاج دفعات (نقدي + بنك).")
        paid = sum((r.amount for r in rows), Decimal("0"))
        if paid != invoice.total:
            raise ValueError(
                f"مجموع الدفعات ({paid}) لا يساوي إجمالي الفاتورة ({invoice.total})."
            )
        return
    # نقدي أو بنك — دفعة واحدة.
    if invoice.treasury_account is None:
        raise ValueError("فاتورة النقد/البنك تحتاج حساب خزينة.")
    invoice.payments.all().delete()
    SalesPayment.objects.create(
        invoice=invoice, treasury_account=invoice.treasury_account,
        method=invoice.payment_method, amount=invoice.total,
    )


# ---------------------------------------------------------------------------
# اعتماد فواتير المبيعات — الآلية مأخوذة من البرنامج القديم (erpsystem،
# nexus_next/backend/approvals): الموظف يرسل للاعتماد، والمدير/المحاسب
# يقرر، ولا يجوز لمنشئ الفاتورة أن يعتمدها، والرفض بسبب مكتوب.
# الفرق هنا: الاعتماد حالة على الفاتورة نفسها (لا طلب اعتماد منفصل)،
# والفاتورة مقفلة على التعديل وهي بانتظار الاعتماد — فلا حاجة لمقارنة
# لقطة وقت الطلب كما في البرنامج القديم.
# ---------------------------------------------------------------------------


def _require_approver(user, company):
    """التحقق أن المستخدم مدير/محاسب يملك retail:approve."""
    if user is None or not getattr(user, "pk", None):
        raise ValueError("الاعتماد يحتاج مستخدمًا مسجلًا.")
    from permissions.services import user_has_permission

    if not user_has_permission(user, company, "retail", "approve"):
        raise ValueError("اعتماد فواتير المبيعات متاح للمدير والمحاسب فقط.")


@transaction.atomic
def submit_sales_invoice(invoice: SalesInvoice, *, user=None) -> SalesInvoice:
    """إرسال فاتورة مسودة (أو مرفوضة بعد تعديلها) للاعتماد."""
    if invoice.status not in (SalesInvoice.Status.DRAFT, SalesInvoice.Status.REJECTED):
        raise ValueError("لا يمكن إرسال فاتورة ليست مسودة أو مرفوضة للاعتماد.")
    if not invoice.lines.exists():
        raise ValueError("الفاتورة بلا بنود.")
    invoice.status = SalesInvoice.Status.PENDING_APPROVAL
    invoice.rejection_reason = ""
    invoice.save(update_fields=["status", "rejection_reason"])
    log_action(user=user, company=invoice.company, action="submit",
               resource_type="sales_invoice", object_id=invoice.pk,
               label=invoice.number, details={"total": str(invoice.total)})
    return invoice


@transaction.atomic
def approve_sales_invoice(invoice: SalesInvoice, *, user=None) -> SalesInvoice:
    """اعتماد فاتورة بانتظار الاعتماد — المدير/المحاسب فقط، وليس منشئها."""
    if invoice.status != SalesInvoice.Status.PENDING_APPROVAL:
        raise ValueError("لا يمكن اعتماد فاتورة ليست بانتظار الاعتماد.")
    _require_approver(user, invoice.company)
    if invoice.created_by_id is not None and invoice.created_by_id == user.pk:
        raise ValueError("لا يجوز أن يعتمد منشئ الفاتورة فاتورته.")
    invoice.status = SalesInvoice.Status.APPROVED
    invoice.approved_by = user
    invoice.approved_at = timezone.now()
    invoice.save(update_fields=["status", "approved_by", "approved_at"])
    log_action(user=user, company=invoice.company, action="approve",
               resource_type="sales_invoice", object_id=invoice.pk,
               label=invoice.number, details={"total": str(invoice.total)})
    return invoice


@transaction.atomic
def reject_sales_invoice(invoice: SalesInvoice, *, user=None, reason="") -> SalesInvoice:
    """رفض فاتورة بانتظار الاعتماد — سبب الرفض إلزامي ويظهر للموظف."""
    if invoice.status != SalesInvoice.Status.PENDING_APPROVAL:
        raise ValueError("لا يمكن رفض فاتورة ليست بانتظار الاعتماد.")
    _require_approver(user, invoice.company)
    if invoice.created_by_id is not None and invoice.created_by_id == user.pk:
        raise ValueError("لا يجوز أن يرفض منشئ الفاتورة فاتورته.")
    reason = str(reason or "").strip()
    if not reason:
        raise ValueError("سبب الرفض مطلوب.")
    invoice.status = SalesInvoice.Status.REJECTED
    invoice.rejection_reason = reason[:500]
    invoice.save(update_fields=["status", "rejection_reason"])
    log_action(user=user, company=invoice.company, action="reject",
               resource_type="sales_invoice", object_id=invoice.pk,
               label=invoice.number, details={"reason": invoice.rejection_reason})
    return invoice


@transaction.atomic
def check_credit_limit(invoice: SalesInvoice, *, allow_over_limit=False) -> None:
    """فحص حد الائتمان قبل ترحيل بيع آجل — يرفض بصوت عالٍ عند التجاوز.

    القاعدة: حد الائتمان صفر يعني بلا حد. التجاوز مرفوض افتراضيًا؛
    والتجاوز الصريح (allow_over_limit) مسموح فقط من المدير المعتمِد
    (الواجهة تتحقق من صلاحية retail:approve) ويُسجَّل في التدقيق.
    """
    if invoice.payment_method != SalesInvoice.PaymentMethod.CREDIT:
        return
    customer = invoice.customer
    if customer is None or not customer.credit_limit:
        return
    outstanding = customer_outstanding(invoice.company, customer)
    new_total = outstanding + invoice.total
    if new_total > customer.credit_limit:
        if allow_over_limit:
            log_action(user=None, company=invoice.company, action="approve",
                       resource_type="sales_invoice", object_id=invoice.pk,
                       label=invoice.number,
                       details={"credit_limit_override": True,
                                "outstanding_before": str(outstanding),
                                "invoice_total": str(invoice.total),
                                "credit_limit": str(customer.credit_limit)})
            return
        raise ValueError(
            f"تجاوز حد الائتمان للعميل {customer.name}: المستحق الحالي "
            f"{outstanding} + الفاتورة {invoice.total} = {new_total} "
            f"يتجاوز الحد {customer.credit_limit}.")


def post_sales_invoice(invoice: SalesInvoice, *, created_by=None, pos=False,
                       allow_over_limit=False) -> SalesInvoice:
    """ترحيل فاتورة معتمدة: خصم المخزون بتكلفة فعلية + قيد محاسبي. ذري بالكامل.

    الترحيل العادي يتطلب APPROVED. نقطة البيع (pos=True) معفاة: بيع نقدي
    فوري عند الكاشير يُرحَّل من المسودة مباشرة.
    """
    if pos:
        if invoice.status != SalesInvoice.Status.DRAFT:
            raise ValueError("لا يمكن ترحيل فاتورة ليست مسودة.")
    elif invoice.status != SalesInvoice.Status.APPROVED:
        raise ValueError("الفاتورة تحتاج اعتماد المدير قبل الترحيل.")
    lines = list(invoice.lines.select_related("product").all())
    if not lines:
        raise ValueError("الفاتورة بلا بنود.")
    compute_invoice_totals(invoice)
    # فحص حد الائتمان قبل أي خصم مخزون أو قيد.
    check_credit_limit(invoice, allow_over_limit=allow_over_limit)

    # 1) خصم المخزون بتكلفة فعلية حسب طريقة كل منتج.
    cogs_total = Decimal("0")
    for line in lines:
        cogs = consume_stock(
            company=invoice.company, branch=invoice.branch, product=line.product,
            quantity=line.quantity, kind=StockMovement.Kind.SALE,
            source_type="sales_invoice", source_id=invoice.number,
            created_by=created_by,
        )
        line.unit_cost = (cogs / line.quantity).quantize(Decimal("0.0001")) if line.quantity else Decimal("0")
        line.cogs_amount = cogs
        line.save(update_fields=["unit_cost", "cogs_amount"])
        cogs_total += cogs

    # 2) الدفعات.
    _sync_invoice_payments(invoice)

    # 3) القيد المحاسبي.
    company = invoice.company
    journal_lines = []
    if invoice.payment_method == SalesInvoice.PaymentMethod.CREDIT:
        if invoice.customer is None:
            raise ValueError("الفاتورة الآجلة تحتاج عميلًا.")
        # المستحق على العميل بعد خصم المنبع الذي يخصمه العميل منا؛
        # المخصوم يُثبت مدينة على 1140 «ضريبة خصم منبع مدينة».
        journal_lines.append(
            {"account": get_account(company, "1100"),
             "debit": invoice.total - invoice.wht_amount, "credit": Decimal("0"),
             "debit_fc": invoice.total_fc - invoice.wht_amount_fc,
             "credit_fc": Decimal("0")}
        )
        if invoice.wht_amount > 0:
            journal_lines.append(
                {"account": get_account(company, "1140"),
                 "debit": invoice.wht_amount, "credit": Decimal("0"),
                 "debit_fc": invoice.wht_amount_fc, "credit_fc": Decimal("0")}
            )
    else:
        for payment in invoice.payments.all():
            journal_lines.append(
                {"account": payment.treasury_account.account, "debit": payment.amount, "credit": Decimal("0")}
            )
    journal_lines.append(
        {"account": get_account(company, "4000"), "debit": Decimal("0"),
         "credit": invoice.subtotal - invoice.discount_total,
         "debit_fc": Decimal("0"),
         "credit_fc": invoice.subtotal_fc - invoice.discount_total_fc}
    )
    if invoice.tax_total > 0:
        journal_lines.append(
            {"account": get_account(company, "2100"), "debit": Decimal("0"), "credit": invoice.tax_total,
             "debit_fc": Decimal("0"), "credit_fc": invoice.tax_total_fc}
        )
    if cogs_total > 0:
        journal_lines.append(
            {"account": get_account(company, "5000"), "debit": cogs_total, "credit": Decimal("0")}
        )
        journal_lines.append(
            {"account": get_account(company, "1200"), "debit": Decimal("0"), "credit": cogs_total}
        )

    entry = post_journal(
        company=company,
        entry_date=invoice.invoice_date,
        description=f"فاتورة مبيعات {invoice.number}",
        lines=journal_lines,
        source_type="sales_invoice",
        source_id=str(invoice.pk),
        created_by=created_by,
        currency=invoice.currency,
        exchange_rate=invoice.exchange_rate,
    )
    # تحديث أرصدة الخزينة النقدية/البنكية — القيد وحده لا يكفي،
    # فرفض الدفع عند عدم كفاية الرصيد يعتمد على current_balance.
    if invoice.payment_method != SalesInvoice.PaymentMethod.CREDIT:
        from treasury.models import TreasuryAccount

        for payment in invoice.payments.all():
            locked = TreasuryAccount.objects.select_for_update().get(
                pk=payment.treasury_account_id)
            locked.current_balance += payment.amount
            locked.save(update_fields=["current_balance"])
    invoice.journal_entry = entry
    invoice.status = SalesInvoice.Status.POSTED
    invoice.save(update_fields=["subtotal", "discount_total", "tax_total", "total",
                                "subtotal_fc", "discount_total_fc", "tax_total_fc",
                                "total_fc", "wht_amount", "wht_amount_fc",
                                "journal_entry", "status"])
    log_action(user=created_by, company=company, action="post",
               resource_type="sales_invoice", object_id=invoice.pk,
               label=invoice.number, details={"total": str(invoice.total)})
    if invoice.sales_order_id:
        _refresh_order_status(invoice.sales_order)
    return invoice


def _refresh_order_status(order: SalesOrder):
    """تحديث حالة أمر البيع حسب الكميات المُفوترة."""
    fully = all(
        line.invoiced_quantity >= line.quantity for line in order.lines.all()
    )
    if fully and order.status != SalesOrder.Status.CANCELLED:
        order.status = SalesOrder.Status.INVOICED
        order.save(update_fields=["status"])


@transaction.atomic
def reverse_sales_invoice(invoice: SalesInvoice, *, created_by=None) -> SalesInvoice:
    """عكس فاتورة مرحّلة: إعادة المخزون بتكلفته الأصلية + عكس القيد."""
    if invoice.status != SalesInvoice.Status.POSTED:
        raise ValueError("لا يمكن عكس فاتورة غير مرحّلة.")
    if invoice.journal_entry is None:
        raise ValueError("الفاتورة بلا قيد لعكسه.")
    for line in invoice.lines.select_related("product").all():
        restore_stock(
            company=invoice.company, branch=invoice.branch, product=line.product,
            quantity=line.quantity,
            unit_cost=line.unit_cost or current_unit_cost(invoice.company, invoice.branch, line.product),
            kind=StockMovement.Kind.SALES_RETURN,
            source_type="sales_invoice_reverse", source_id=invoice.number,
            created_by=created_by,
        )
    reverse_journal(invoice.journal_entry, created_by=created_by)
    # إعادة أرصدة الخزينة كما كانت قبل الترحيل.
    if invoice.payment_method != SalesInvoice.PaymentMethod.CREDIT:
        from treasury.models import TreasuryAccount

        for payment in invoice.payments.all():
            locked = TreasuryAccount.objects.select_for_update().get(
                pk=payment.treasury_account_id)
            locked.current_balance -= payment.amount
            locked.save(update_fields=["current_balance"])
    invoice.status = SalesInvoice.Status.REVERSED
    invoice.save(update_fields=["status"])
    log_action(user=created_by, company=invoice.company, action="reverse",
               resource_type="sales_invoice", object_id=invoice.pk,
               label=invoice.number, details={"total": str(invoice.total)})
    return invoice


@transaction.atomic
def pos_sale(*, company, branch, payment_method, treasury_account=None,
             items, payments=None, customer=None, invoice_discount=Decimal("0"),
             created_by=None) -> SalesInvoice:
    """بيع سريع (نقطة بيع): إنشاء فاتورة من items وترحيلها فورًا.

    items: قائمة {product (كائن أو id), quantity, discount_amount?}.
    payments: للدفع المختلط قائمة {method, treasury_account, amount}.
    """
    locked = Company.objects.select_for_update().get(pk=company.pk)
    locked.invoice_counter += 1
    number = f"INV-{locked.invoice_counter:05d}"
    locked.save(update_fields=["invoice_counter"])

    invoice = SalesInvoice.objects.create(
        company=company, branch=branch, customer=customer, number=number,
        invoice_date=datetime.date.today(),
        payment_method=payment_method, treasury_account=treasury_account,
        discount_total=Decimal(str(invoice_discount or "0")),
        created_by=created_by,
    )
    for item in items:
        product = item["product"]
        if isinstance(product, int):
            product = Product.objects.get(pk=product, company=company)
        SalesInvoiceLine.objects.create(
            invoice=invoice, product=product,
            quantity=Decimal(str(item["quantity"])),
            unit_price=Decimal(str(item.get("unit_price") or product.sale_price)),
            tax_rate=Decimal(str(item.get("tax_rate", product.tax_rate))),
            discount_amount=Decimal(str(item.get("discount_amount") or "0")),
        )
    if payment_method == SalesInvoice.PaymentMethod.MIXED and payments:
        from treasury.models import TreasuryAccount

        for pay in payments:
            account = pay["treasury_account"]
            if isinstance(account, int):
                account = TreasuryAccount.objects.get(pk=account, company=company)
            SalesPayment.objects.create(
                invoice=invoice, treasury_account=account,
                method=pay.get("method", "CASH"),
                amount=Decimal(str(pay["amount"])),
            )
    compute_invoice_totals(invoice)
    invoice.save(update_fields=["subtotal", "discount_total", "tax_total", "total"])
    log_action(user=created_by, company=company, action="create",
               resource_type="sales_invoice", object_id=invoice.pk,
               label=invoice.number,
               details={"total": str(invoice.total), "source": "pos"})
    return post_sales_invoice(invoice, created_by=created_by, pos=True)


# ---------------------------------------------------------------------------
# مرتجعات المبيعات
# ---------------------------------------------------------------------------

def compute_return_totals(sales_return: SalesReturn) -> SalesReturn:
    """إجماليات المرتجع من بنوده."""
    subtotal, discount_total, tax_total, total = compute_doc_totals(
        sales_return.lines.all(), sales_return.discount_total
    )
    sales_return.subtotal = subtotal
    sales_return.discount_total = discount_total
    sales_return.tax_total = tax_total
    sales_return.total = total
    return sales_return


@transaction.atomic
def post_sales_return(sales_return: SalesReturn, *, created_by=None) -> SalesReturn:
    """ترحيل مرتجع: إعادة المخزون بتكلفة البيع الأصلية + قيد عكس البيع."""
    if sales_return.status != SalesReturn.Status.DRAFT:
        raise ValueError("لا يمكن ترحيل مرتجع ليس مسودة.")
    # مرتجع فاتورة بعملة أجنبية غير مدعوم بعد: أسعار بنود المرتجع
    # منسوخة من الفاتورة بعملتها، وترحيلها كأنها بالأساسي يرحّل
    # مبالغ خاطئة — يُرفض برسالة واضحة بدل قيد خاطئ.
    if (sales_return.sales_invoice_id is not None
            and sales_return.sales_invoice.currency_id is not None):
        raise ValueError(
            "مرتجع فاتورة بعملة أجنبية غير مدعوم بعد — "
            "سجّل المرتجع كقيد يدوي بعملة الشركة.")
    lines = list(sales_return.lines.select_related("product").all())
    if not lines:
        raise ValueError("المرتجع بلا بنود.")
    compute_return_totals(sales_return)

    # لا يمكن رد كمية أكبر مما بِيع في بند الفاتورة الأصلي.
    from django.db.models import Sum as _Sum

    from .models import SalesReturnLine

    for line in lines:
        if line.invoice_line_id:
            returned_so_far = SalesReturnLine.objects.filter(
                invoice_line=line.invoice_line,
                sales_return__status=SalesReturn.Status.POSTED,
            ).aggregate(total=_Sum("quantity"))["total"] or Decimal("0")
            if returned_so_far + line.quantity > line.invoice_line.quantity:
                raise ValueError(
                    f"كمية المرتجع من {line.product.name} "
                    f"({returned_so_far + line.quantity}) تتجاوز الكمية المباعة "
                    f"({line.invoice_line.quantity})."
                )

    cogs_total = Decimal("0")
    for line in lines:
        if line.invoice_line_id:
            line.unit_cost = line.invoice_line.unit_cost or line.unit_cost
        if not line.unit_cost:
            line.unit_cost = current_unit_cost(
                sales_return.company, sales_return.branch, line.product
            )
        restore_stock(
            company=sales_return.company, branch=sales_return.branch,
            product=line.product, quantity=line.quantity, unit_cost=line.unit_cost,
            kind=StockMovement.Kind.SALES_RETURN,
            source_type="sales_return", source_id=sales_return.number,
            created_by=created_by,
        )
        line.cogs_amount = (line.quantity * line.unit_cost).quantize(CENT)
        line.save(update_fields=["unit_cost", "cogs_amount"])
        cogs_total += line.cogs_amount

    company = sales_return.company
    net_sales = sales_return.subtotal - sales_return.discount_total
    journal_lines = [
        {"account": get_account(company, "4000"), "debit": net_sales, "credit": Decimal("0")},
    ]
    if sales_return.tax_total > 0:
        journal_lines.append(
            {"account": get_account(company, "2100"), "debit": sales_return.tax_total, "credit": Decimal("0")}
        )
    if sales_return.treasury_account is not None:
        # رد نقدي من الخزينة — تحقق من الرصيد وحدّثه.
        from treasury.models import TreasuryAccount

        locked = TreasuryAccount.objects.select_for_update().get(
            pk=sales_return.treasury_account.pk
        )
        if locked.current_balance < sales_return.total:
            raise ValueError("رصيد حساب الخزينة لا يكفي لرد المبلغ.")
        journal_lines.append(
            {"account": locked.account, "debit": Decimal("0"), "credit": sales_return.total}
        )
    elif sales_return.customer is not None:
        journal_lines.append(
            {"account": get_account(company, "1100"), "debit": Decimal("0"), "credit": sales_return.total}
        )
    else:
        raise ValueError("المرتجع يحتاج عميلًا أو حساب خزينة لرد المبلغ.")
    if cogs_total > 0:
        journal_lines.append(
            {"account": get_account(company, "1200"), "debit": cogs_total, "credit": Decimal("0")}
        )
        journal_lines.append(
            {"account": get_account(company, "5000"), "debit": Decimal("0"), "credit": cogs_total}
        )

    entry = post_journal(
        company=company,
        entry_date=sales_return.return_date,
        description=f"مرتجع مبيعات {sales_return.number}",
        lines=journal_lines,
        source_type="sales_return",
        source_id=str(sales_return.pk),
        created_by=created_by,
    )
    if sales_return.treasury_account is not None:
        locked = TreasuryAccount.objects.select_for_update().get(
            pk=sales_return.treasury_account.pk
        )
        locked.current_balance -= sales_return.total
        locked.save(update_fields=["current_balance"])
    sales_return.journal_entry = entry
    sales_return.status = SalesReturn.Status.POSTED
    sales_return.save(update_fields=[
        "subtotal", "discount_total", "tax_total", "total", "journal_entry", "status",
    ])
    log_action(user=created_by, company=sales_return.company, action="post",
               resource_type="sales_return", object_id=sales_return.pk,
               label=sales_return.number, details={"total": str(sales_return.total)})
    return sales_return


@transaction.atomic
def reverse_sales_return(sales_return: SalesReturn, *, created_by=None) -> SalesReturn:
    """عكس مرتجع مرحّل: خصم المخزون مجددًا + عكس قيده + رد مبلغ الخزينة."""
    if sales_return.status != SalesReturn.Status.POSTED:
        raise ValueError("لا يمكن عكس مرتجع غير مرحّل.")
    if sales_return.journal_entry is None:
        raise ValueError("المرتجع بلا قيد لعكسه.")
    for line in sales_return.lines.select_related("product").all():
        consume_stock(
            company=sales_return.company, branch=sales_return.branch,
            product=line.product, quantity=line.quantity,
            kind=StockMovement.Kind.SALES_RETURN,
            source_type="sales_return_reverse", source_id=sales_return.number,
            created_by=created_by,
        )
    if sales_return.treasury_account is not None:
        from treasury.models import TreasuryAccount

        locked = TreasuryAccount.objects.select_for_update().get(
            pk=sales_return.treasury_account.pk
        )
        locked.current_balance += sales_return.total
        locked.save(update_fields=["current_balance"])
    reverse_journal(sales_return.journal_entry, created_by=created_by)
    sales_return.status = SalesReturn.Status.REVERSED
    sales_return.save(update_fields=["status"])
    log_action(user=created_by, company=sales_return.company, action="reverse",
               resource_type="sales_return", object_id=sales_return.pk,
               label=sales_return.number, details={"total": str(sales_return.total)})
    return sales_return


# ---------------------------------------------------------------------------
# عروض الأسعار وأوامر البيع
# ---------------------------------------------------------------------------

def compute_quotation_totals(quotation: SalesQuotation) -> SalesQuotation:
    subtotal, discount_total, tax_total, total = compute_doc_totals(
        quotation.lines.all(), quotation.discount_total
    )
    quotation.subtotal = subtotal
    quotation.discount_total = discount_total
    quotation.tax_total = tax_total
    quotation.total = total
    return quotation


def compute_order_totals(order: SalesOrder) -> SalesOrder:
    subtotal, discount_total, tax_total, total = compute_doc_totals(
        order.lines.all(), order.discount_total
    )
    order.subtotal = subtotal
    order.discount_total = discount_total
    order.tax_total = tax_total
    order.total = total
    return order


@transaction.atomic
def accept_quotation(quotation: SalesQuotation, *, created_by=None) -> SalesQuotation:
    """قبول عرض سعر (مع التحقق من صلاحيته)."""
    if quotation.status not in (
        SalesQuotation.Status.DRAFT, SalesQuotation.Status.SENT,
    ):
        raise ValueError("لا يمكن قبول عرض بهذه الحالة.")
    if quotation.valid_until and quotation.valid_until < datetime.date.today():
        quotation.status = SalesQuotation.Status.EXPIRED
        quotation.save(update_fields=["status"])
        raise ValueError("انتهت صلاحية العرض.")
    quotation.status = SalesQuotation.Status.ACCEPTED
    quotation.save(update_fields=["status"])
    return quotation


@transaction.atomic
def convert_quotation_to_order(quotation: SalesQuotation, *, created_by=None) -> SalesOrder:
    """تحويل عرض مقبول إلى أمر بيع (بنفس البنود والأسعار)."""
    if quotation.status != SalesQuotation.Status.ACCEPTED:
        raise ValueError("لا يمكن تحويل عرض غير مقبول إلى أمر بيع.")
    number = _next_number(quotation.company, "sales_order_counter", "SO")
    order = SalesOrder.objects.create(
        company=quotation.company, branch=quotation.branch,
        customer=quotation.customer, quotation=quotation, number=number,
        order_date=datetime.date.today(), status=SalesOrder.Status.CONFIRMED,
        discount_total=quotation.discount_total,
        created_by=created_by,
    )
    for line in quotation.lines.all():
        SalesOrderLine.objects.create(
            order=order, product=line.product, quantity=line.quantity,
            unit_price=line.unit_price, tax_rate=line.tax_rate,
            discount_amount=line.discount_amount,
        )
    compute_order_totals(order)
    order.save(update_fields=["subtotal", "discount_total", "tax_total", "total"])
    quotation.status = SalesQuotation.Status.CONVERTED
    quotation.save(update_fields=["status"])
    return order


@transaction.atomic
def convert_order_to_invoice(order: SalesOrder, *, created_by=None) -> SalesInvoice:
    """إنشاء فاتورة مسودة من أمر بيع — بالكميات غير المُفوترة فقط.

    لا ترحيل هنا (الفاتورة مسودة)، فلا ازدواج في القيد أو المخزون.
    """
    if order.status == SalesOrder.Status.CANCELLED:
        raise ValueError("لا يمكن فوترة أمر ملغي.")
    remaining = [
        line for line in order.lines.all()
        if line.quantity - line.invoiced_quantity > 0
    ]
    if not remaining:
        raise ValueError("كل بنود الأمر مُفوترة بالفعل.")
    number = _next_number(order.company, "invoice_counter", "INV")
    invoice = SalesInvoice.objects.create(
        company=order.company, branch=order.branch, customer=order.customer,
        sales_order=order, number=number,
        invoice_date=datetime.date.today(),
        payment_method=SalesInvoice.PaymentMethod.CREDIT,
        discount_total=order.discount_total,
        created_by=created_by,
    )
    for line in remaining:
        qty = line.quantity - line.invoiced_quantity
        SalesInvoiceLine.objects.create(
            invoice=invoice, product=line.product, quantity=qty,
            unit_price=line.unit_price, tax_rate=line.tax_rate,
            discount_amount=(
                line.discount_amount * qty / line.quantity
            ).quantize(CENT) if line.quantity else Decimal("0"),
        )
        line.invoiced_quantity = line.quantity
        line.save(update_fields=["invoiced_quantity"])
    compute_invoice_totals(invoice)
    invoice.save(update_fields=["subtotal", "discount_total", "tax_total", "total"])
    log_action(user=created_by, company=order.company, action="create",
               resource_type="sales_invoice", object_id=invoice.pk,
               label=invoice.number,
               details={"total": str(invoice.total), "source": "sales_order",
                        "order": order.number})
    _refresh_order_status(order)
    return invoice


# ---------------------------------------------------------------------------
# إيصالات العملاء
# ---------------------------------------------------------------------------

@transaction.atomic
def create_customer_receipt(*, company, branch, customer, treasury_account,
                             amount, receipt_date=None, notes="",
                             created_by=None) -> CustomerReceipt:
    """إيصال تحصيل: قبض خزينة مقابل ذمم العميل (حساب 1100).

    يُرفض التحصيل الزائد عن المستحق.
    """
    from treasury.services import post_treasury_transaction

    amount = Decimal(str(amount))
    if amount <= 0:
        raise ValueError("المبلغ يجب أن يكون أكبر من صفر.")
    outstanding = customer_outstanding(company, customer)
    if amount > outstanding:
        raise ValueError(
            f"المبلغ ({amount}) أكبر من المستحق على العميل ({outstanding})."
        )
    number = _next_number(company, "receipt_counter", "RCPT")
    txn = post_treasury_transaction(
        company=company, treasury_account=treasury_account,
        kind="RECEIPT", amount=amount,
        transaction_date=receipt_date or datetime.date.today(),
        description=f"تحصيل من العميل {customer.name} — {number}",
        counterpart_account=get_account(company, "1100"),
        created_by=created_by,
    )
    receipt = CustomerReceipt.objects.create(
        company=company, branch=branch, customer=customer,
        treasury_account=treasury_account, treasury_transaction=txn,
        number=number, receipt_date=receipt_date or datetime.date.today(),
        amount=amount, notes=notes, created_by=created_by,
    )
    return receipt


# ---------------------------------------------------------------------------
# تحويلات وتسويات المخزون
# ---------------------------------------------------------------------------

@transaction.atomic
def post_stock_transfer(transfer: StockTransfer, *, created_by=None) -> StockTransfer:
    """ترحيل تحويل مخزون: نقل الكمية والتكلفة بين الفرعين (بلا قيد)."""
    if transfer.status != StockTransfer.Status.DRAFT:
        raise ValueError("لا يمكن ترحيل تحويل ليس مسودة.")
    if transfer.from_branch_id == transfer.to_branch_id:
        raise ValueError("فرع المصدر والوجهة هما نفس الفرع.")
    lines = list(transfer.lines.select_related("product").all())
    if not lines:
        raise ValueError("التحويل بلا بنود.")
    for line in lines:
        total = transfer_stock(
            company=transfer.company, from_branch=transfer.from_branch,
            to_branch=transfer.to_branch, product=line.product,
            quantity=line.quantity,
            source_type="stock_transfer", source_id=transfer.number,
            created_by=created_by,
        )
        line.unit_cost = (total / line.quantity).quantize(Decimal("0.0001")) if line.quantity else Decimal("0")
        line.save(update_fields=["unit_cost"])
    transfer.status = StockTransfer.Status.POSTED
    transfer.save(update_fields=["status"])
    return transfer


@transaction.atomic
def post_stock_adjustment(adjustment: StockAdjustment, *, created_by=None) -> StockAdjustment:
    """ترحيل تسوية/جرد: تطبيق الفروقات على المخزون + قيد للفرق.

    الزيادة: مدين مخزون 1200 / دائن إيرادات أخرى 4200.
    العجز: مدين فروقات جرد 5200 / دائن مخزون 1200.
    يُرفض الترحيل إن تغيّر الرصيد الدفتري منذ الجرد (أعد الجرد).
    """
    if adjustment.status != StockAdjustment.Status.DRAFT:
        raise ValueError("لا يمكن ترحيل تسوية ليست مسودة.")
    lines = list(adjustment.lines.select_related("product").all())
    if not lines:
        raise ValueError("التسوية بلا بنود.")
    gain_value = Decimal("0")
    loss_value = Decimal("0")
    journal_lines = []
    for line in lines:
        stock = Stock.objects.select_for_update().filter(
            company=adjustment.company, branch=adjustment.branch,
            product=line.product,
        ).first()
        current_qty = stock.quantity if stock else Decimal("0")
        if current_qty != line.system_quantity:
            raise ValueError(
                f"تغيّر الرصيد الدفتري لـ {line.product.name} منذ الجرد "
                f"({line.system_quantity} ← {current_qty}) — أعد الجرد."
            )
        diff = line.counted_quantity - line.system_quantity
        if diff == 0:
            continue
        if diff > 0:
            unit_cost = current_unit_cost(
                adjustment.company, adjustment.branch, line.product
            )
            line.unit_cost = unit_cost
            line.save(update_fields=["unit_cost"])
            receive_stock(
                company=adjustment.company, branch=adjustment.branch,
                product=line.product, quantity=diff, unit_cost=unit_cost,
                kind=StockMovement.Kind.ADJUSTMENT_GAIN,
                source_type="stock_adjustment", source_id=adjustment.number,
                created_by=created_by,
            )
            gain_value += (diff * unit_cost).quantize(CENT)
        else:
            cogs = consume_stock(
                company=adjustment.company, branch=adjustment.branch,
                product=line.product, quantity=-diff,
                kind=StockMovement.Kind.ADJUSTMENT_LOSS,
                source_type="stock_adjustment", source_id=adjustment.number,
                created_by=created_by,
            )
            line.unit_cost = (cogs / (-diff)).quantize(Decimal("0.0001"))
            line.save(update_fields=["unit_cost"])
            loss_value += cogs
    if gain_value > 0:
        journal_lines.append(
            {"account": get_account(adjustment.company, "1200"), "debit": gain_value, "credit": Decimal("0")}
        )
        journal_lines.append(
            {"account": get_account(adjustment.company, "4200"), "debit": Decimal("0"), "credit": gain_value}
        )
    if loss_value > 0:
        journal_lines.append(
            {"account": get_or_create_account(adjustment.company, "5200"), "debit": loss_value, "credit": Decimal("0")}
        )
        journal_lines.append(
            {"account": get_account(adjustment.company, "1200"), "debit": Decimal("0"), "credit": loss_value}
        )
    if journal_lines:
        entry = post_journal(
            company=adjustment.company,
            entry_date=adjustment.adjustment_date,
            description=f"تسوية مخزون {adjustment.number}",
            lines=journal_lines,
            source_type="stock_adjustment",
            source_id=str(adjustment.pk),
            created_by=created_by,
        )
        adjustment.journal_entry = entry
    adjustment.status = StockAdjustment.Status.POSTED
    adjustment.save(update_fields=["journal_entry", "status"])
    return adjustment


# ---------------------------------------------------------------------------
# جلسات نقاط البيع والتقرير اليومي (Z)
# ---------------------------------------------------------------------------

def z_report(*, company, branch, report_date):
    """تقرير الإغلاق اليومي (Z): مبيعات اليوم والدفعات والمرتجعات."""
    invoices = SalesInvoice.objects.filter(
        company=company, branch=branch,
        invoice_date=report_date, status=SalesInvoice.Status.POSTED,
    ).prefetch_related("payments", "lines")
    returns = SalesReturn.objects.filter(
        company=company, branch=branch,
        return_date=report_date, status=SalesReturn.Status.POSTED,
    )
    sales_total = sum((inv.total for inv in invoices), Decimal("0"))
    sales_count = invoices.count()
    discount_total = sum((inv.discount_total for inv in invoices), Decimal("0"))
    tax_total = sum((inv.tax_total for inv in invoices), Decimal("0"))
    cash_total = Decimal("0")
    bank_total = Decimal("0")
    for inv in invoices:
        for pay in inv.payments.all():
            if pay.method == SalesPayment.Method.CASH:
                cash_total += pay.amount
            else:
                bank_total += pay.amount
    returns_total = sum((r.total for r in returns), Decimal("0"))
    returns_count = returns.count()
    cash_returns = sum(
        (r.total for r in returns if r.treasury_account_id is not None),
        Decimal("0"),
    )
    return {
        "date": str(report_date),
        "branch": branch.id,
        "sales_count": sales_count,
        "sales_total": sales_total.quantize(CENT),
        "discount_total": discount_total.quantize(CENT),
        "tax_total": tax_total.quantize(CENT),
        "cash_total": cash_total.quantize(CENT),
        "bank_total": bank_total.quantize(CENT),
        "returns_count": returns_count,
        "returns_total": returns_total.quantize(CENT),
        "cash_returns": cash_returns.quantize(CENT),
        "net_cash": (cash_total - cash_returns).quantize(CENT),
        "net_total": (sales_total - returns_total).quantize(CENT),
    }


@transaction.atomic
def close_pos_session(session: PosSession, *, counted_cash, closed_by=None) -> PosSession:
    """إغلاق جلسة نقطة بيع: مطابقة النقدية المتوقعة مع المعدودة."""
    if session.status != PosSession.Status.OPEN:
        raise ValueError("الجلسة مغلقة بالفعل.")
    counted_cash = Decimal(str(counted_cash))
    now = timezone.now()
    cash_sales = Decimal("0")
    invoices = SalesInvoice.objects.filter(
        company=session.company, branch=session.branch,
        status=SalesInvoice.Status.POSTED,
        created_at__gte=session.opened_at, created_at__lte=now,
    ).prefetch_related("payments")
    for inv in invoices:
        for pay in inv.payments.all():
            if (pay.method == SalesPayment.Method.CASH
                    and pay.treasury_account_id == session.treasury_account_id):
                cash_sales += pay.amount
    cash_returns = sum(
        (r.total for r in SalesReturn.objects.filter(
            company=session.company, branch=session.branch,
            status=SalesReturn.Status.POSTED,
            treasury_account=session.treasury_account,
            created_at__gte=session.opened_at, created_at__lte=now,
        )),
        Decimal("0"),
    )
    expected = session.opening_balance + cash_sales - cash_returns
    session.expected_cash = expected.quantize(CENT)
    session.counted_cash = counted_cash.quantize(CENT)
    session.cash_difference = (counted_cash - expected).quantize(CENT)
    session.status = PosSession.Status.CLOSED
    session.closed_at = now
    session.closed_by = closed_by
    session.save(update_fields=[
        "expected_cash", "counted_cash", "cash_difference",
        "status", "closed_at", "closed_by",
    ])
    return session
