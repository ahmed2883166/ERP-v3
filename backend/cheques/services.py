"""خدمات الشيكات: التسجيل (بلا قيد) → الاستحقاق → التحصيل/الصرف
(القيد الوحيد) → الارتداد (عكس القيد) أو الإلغاء.

التحصيل يعيد استخدام خدمات التحصيل/الدفع القائمة حتى يبقى كل شيء
متسقًا في النظام:
- شيك وارد محصَّل = إيصال تحصيل من العميل (مدين البنك / دائن 1100)،
  فينخفض المستحق على العميل وتتحدث حالة سداد فواتيره.
- شيك صادر مصروف = دفعة لمورّد (مدين 2000 / دائن البنك)،
  فينخفض المستحق للمورّد.
حارسا التحصيل والدفع يرفضان المبلغ الزائد عن المستحق — فشيك وارد
لا يُحصَّل إلا وفي مقابله دين قائم (فاتورة أو رصيد افتتاحي)، وشيك
مقدم (دفعة مقدمة بلا دين) يُرفَض تحصيله حتى تُسجَّل الفاتورة أولًا.

الارتداد بعد التحصيل: يُعكَس المستند نفسه عبر مساره المخصص
(reverse_customer_receipt / reverse_supplier_payment) — فيُعكَس القيد
ويردّ reverse_journal رصيد الخزينة التشغيلي، ويبقى الإيصال/الدفعة
محفوظًا بحالة REVERSED وتخصيصاته للسجل، وكل تقارير الذمم تستبعد
تخصيص المستند المعكوس فتعود أرصدة الفواتير كما كانت.
الشيك نفسه + سجل التدقيق يحفظان الأثر كاملًا — لا شطب صامت.
"""

import datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.db import IntegrityError, transaction
from django.db.models import CharField, DecimalField, OuterRef, Subquery, Sum
from django.db.models.functions import Cast, Coalesce
from django.utils import timezone

from accounting.models import JournalEntry
from accounting.services import bank_fees_account, customer_control_account, get_or_create_account, reverse_journal
from audit.services import log_action
from core.dates_ar import fmt_date_ar
from core.permissions import assert_treasury_in_branch
from treasury.services import post_treasury_transaction
from treasury.models import TreasuryAccount, TreasuryTransaction

from .models import Cheque, ChequeAllocation, ChequeClearance
from core.clock import today as clock_today

from . import post_dated, under_collection

ZERO = Decimal("0")

# ربط رسوم الارتداد بالشيك: الحركة تُوسم بمصدر قيدها لا بعمود في الشيك
# (انظر charge_bounce_fee) — المصدر هو الحقيقة الوحيدة، فلا يُكرَّر المبلغ
# في مكانين يتفرقان.
BOUNCE_FEE_SOURCE = "cheque_bounce_fee"


def bounce_fees_total(cheque):
    """مجموع رسوم الارتداد المرحّلة على شيك — صفر لو لم تُسجَّل رسوم.

    يُقرأ من حركات الخزينة الموسومة بمصدر `cheque_bounce_fee` ورقم الشيك،
    والمقيدة فقط (مسودة القيد ليست رسومًا واقعة). والمحسوب مسبقًا من
    `with_bounce_fees` يُستخدم إن وُجد فلا استعلام لكل صف.
    """
    annotated = getattr(cheque, "bounce_fees_total", None)
    if annotated is not None:
        return annotated
    total = (
        TreasuryTransaction.objects.filter(
            company_id=cheque.company_id,
            journal_entry__source_type=BOUNCE_FEE_SOURCE,
            journal_entry__source_id=str(cheque.pk),
            journal_entry__status=JournalEntry.Status.POSTED,
        ).aggregate(total=Sum("amount"))["total"]
        or ZERO
    )
    cheque.bounce_fees_total = total
    return total


def with_bounce_fees(queryset):
    """مجموع رسوم الارتداد لكل شيك في استعلام واحد (لا استعلام لكل صف).

    الصفحة تحمل حتى ١٠٠ شيك، وقراءة الرسوم صفًا صفًا تعني ١٠٠ استعلام
    إضافي لكل صفحة. الـSubquery يستخدم شرط الربط الموثوق نفسه.
    """
    fees = (
        TreasuryTransaction.objects.filter(
            journal_entry__source_type=BOUNCE_FEE_SOURCE,
            journal_entry__source_id=Cast(OuterRef("pk"), output_field=CharField()),
            journal_entry__status=JournalEntry.Status.POSTED,
        )
        .order_by()
        .values("journal_entry__source_id")
        .annotate(total=Sum("amount"))
        .values("total")
    )
    return queryset.annotate(
        bounce_fees_total=Coalesce(
            Subquery(fees, output_field=DecimalField(max_digits=15, decimal_places=2)),
            ZERO,
            output_field=DecimalField(max_digits=15, decimal_places=2),
        )
    )


# حدود الحقول النصية في النموذج — تُفحص هنا فتصل الرسالة عربية واضحة
# بدل خطأ قاعدة بيانات أو قصّ صامت.
CHEQUE_NUMBER_MAX = 64
BANK_NAME_MAX = 255
INVOICE_NUMBER_MAX = 64
# max_digits=15 وdecimal_places=2: الجزء الصحيح 13 رقمًا كحد أقصى.
AMOUNT_MAX = Decimal(10) ** 13


def _money(value, *, label="المبلغ"):
    """مبلغ من الطلب → Decimal بمنزلتين.

    الطلب يصل نصًا أو رقمًا؛ Decimal(str(...)) على نص غير رقمي يرفع
    InvalidOperation (ليس ValueError) فيصير الرد 500 بدل 400، والقيمة
    NaN/Infinity تمرّ إلى القاعدة. هنا يُرفض كل ذلك برسالة عربية،
    ويُرفض ما يزيد عن منزلتين عشريتين بدل تقريبه صامتًا.
    """
    if value is None or (isinstance(value, str) and not value.strip()):
        raise ValueError(f"{label} مطلوب.")
    try:
        amount = Decimal(str(value).strip())
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(f"{label} غير صالح: {value} — أدخل رقمًا.") from None
    if not amount.is_finite():
        raise ValueError(f"{label} غير صالح — أدخل رقمًا.")
    if amount.as_tuple().exponent < -2:
        raise ValueError(f"{label} بمنزلتين عشريتين على الأكثر.")
    if abs(amount) >= AMOUNT_MAX:
        raise ValueError(f"{label} أكبر من الحد المسموح.")
    return amount


def _text(value, *, label, max_length, required=False):
    """نص الطلب: بلا مسافات طرفية، وبطول داخل حدود الحقل."""
    text = "" if value is None else str(value).strip()
    if not text:
        if required:
            raise ValueError(f"{label} مطلوب.")
        return ""
    if len(text) > max_length:
        raise ValueError(f"{label} أطول من {max_length} حرفًا.")
    return text


def _invoice_id(value):
    """معرّف فاتورة من الطلب → عدد صحيح موجب، وإلا رسالة واضحة."""
    if value in (None, ""):
        return None
    try:
        invoice_id = int(value)
    except (TypeError, ValueError):
        raise ValueError("معرّف الفاتورة المرتبطة غير صالح.") from None
    if invoice_id <= 0:
        raise ValueError("معرّف الفاتورة المرتبطة غير صالح.")
    return invoice_id


def _cheque_branch(cheque, *, user=None, account=None, active_branch=None):
    """فرع إيصال التحصيل/دفعة المورّد — فرع الشيك أولًا.

    فرع الشيك هو أساس عزل الشيكات، فالقيد يُرحَّل عليه لا على فرع
    المستخدم ولا على الفرع الرئيسي (بلا هذا الفحص كان محاسب فرع
    يحصّل شيك فرع آخر فيُرحَّل قيده في فرعه). الشيك بلا فرع (صف قديم
    قبل ميزة الفروع) يأخذ فرع حساب البنك، وإلا فرع المستخدم، وإلا
    الفرع الرئيسي — وكلها بشرط أن تكون من شركة الشيك نفسها.
    active_branch: نطاق الطلب؛ فرع آخر خارجه يُرفض صراحةً.
    """
    company = cheque.company
    if cheque.branch_id is not None:
        if cheque.branch.company_id != company.pk:
            raise ValueError("فرع الشيك لا ينتمي إلى هذه الشركة — راجع بيانات الشيك.")
        branch = cheque.branch
    else:
        branch = None
        candidates = (
            getattr(account, "branch", None),
            getattr(user, "branch", None),
            company.branches.filter(is_main=True).first(),
        )
        for candidate in candidates:
            if candidate is not None and candidate.company_id == company.pk:
                branch = candidate
                break
        if branch is None:
            raise ValueError("لا يوجد فرع لإتمام التحصيل/الصرف — عيّن فرعًا للشيك أو لحساب البنك.")
    if active_branch is not None and branch.pk != active_branch.pk:
        raise ValueError("الشيك تابع لفرع آخر خارج نطاقك.")
    return branch


def _assert_cheque_in_scope(cheque, active_branch):
    """نطاق فرع الشيك لإجراء لا يُرحّل في فرع (ارتداد/إلغاء).

    الشيك بلا فرع يبقى ظاهرًا في كل الفروع (اتفاق الصفوف القديمة)، فلا
    يُرفض؛ أما شيك فرع آخر فلا يُحرَّك من فرع المستخدم.
    """
    if active_branch is None:
        return
    if cheque.branch_id is not None and cheque.branch_id != active_branch.pk:
        raise ValueError("الشيك تابع لفرع آخر خارج نطاقك.")


def _allocation_rows(allocations):
    """تخصيصات التحصيل/الصرف من الطلب: قائمة قواميس فيها فاتورة.

    كانت تُقرأ بـfirst.get(...) مباشرةً: طلب يرسل نصًا أو قاموسًا بدل
    قائمة يُسقط الطلب بـ500 بعد أن تُرحَّل حركة الخزينة.
    """
    if allocations in (None, "", []):
        return None
    if not isinstance(allocations, (list, tuple)):
        raise ValueError("تخصيصات الشيك يجب أن تكون قائمة من {invoice, amount}.")
    rows = []
    for row in allocations:
        if not isinstance(row, dict):
            raise ValueError("تخصيصات الشيك يجب أن تكون قائمة من {invoice, amount}.")
        has_invoice = (
            _invoice_id(row.get("invoice") if row.get("invoice") is not None else row.get("invoice_id")) is not None
        )
        has_accrual = row.get("accrual") not in (None, "")
        if not has_invoice and not has_accrual:
            raise ValueError("كل تخصيص يحتاج فاتورة أو استحقاق مصروف.")
        rows.append(row)
    return rows


def _plan_rows(allocations):
    """سطور خطة التوزيع من الطلب: [{invoice, amount}] بلا تكرار وبمبالغ موجبة.

    التوزيع يصل من الشاشة كقائمة؛ تُطبَّع هنا قبل أي حفظ حتى لا تدخل
    صفوف مكررة أو مبالغ صفرية على خطة تخصيص مالي.
    """
    rows = _allocation_rows(allocations)
    if not rows:
        return []
    seen_invoices = set()
    seen_accruals = set()
    plan = []
    for row in rows:
        raw_accrual = row.get("accrual")
        if raw_accrual not in (None, ""):
            # سطر استحقاق مصروف: لا فاتورة ولا مبلغ أجنبي (الاستحقاق بعملة
            # الشركة)، والتكرار مرفوض مثل الفاتورة.
            accrual_id = int(raw_accrual)
            if accrual_id <= 0:
                raise ValueError("استحقاق غير صالح في توزيع الشيك.")
            if accrual_id in seen_accruals:
                raise ValueError("استحقاق مكرر في توزيع الشيك.")
            seen_accruals.add(accrual_id)
            amount = _money(row.get("amount"), label="مبلغ التوزيع")
            if amount <= 0:
                raise ValueError("مبلغ التوزيع يجب أن يكون أكبر من صفر.")
            plan.append({"invoice_id": None, "accrual_id": accrual_id, "amount": amount, "amount_fc": None})
            continue
        invoice_id = _invoice_id(row.get("invoice") if row.get("invoice") is not None else row.get("invoice_id"))
        if invoice_id in seen_invoices:
            raise ValueError("فاتورة مكررة في توزيع الشيك.")
        seen_invoices.add(invoice_id)
        amount = _money(row.get("amount"), label="مبلغ التوزيع")
        if amount <= 0:
            raise ValueError("مبلغ التوزيع يجب أن يكون أكبر من صفر.")
        amount_fc = row.get("amount_fc")
        plan.append(
            {
                "invoice_id": invoice_id,
                "accrual_id": None,
                "amount": amount,
                "amount_fc": _money(amount_fc, label="المبلغ الأجنبي الموزَّع") if amount_fc not in (None, "") else None,
            }
        )
    return plan


def _load_plan_invoice(kind, company, invoice_id):
    """الفاتورة التي يشير إليها سطر التوزيع — بيع للوارد وشراء للصادر."""
    if kind == Cheque.Kind.RECEIVED:
        from retail.models import SalesInvoice

        return SalesInvoice.objects.filter(pk=invoice_id, company=company).first()
    from purchasing.models import PurchaseInvoice

    return PurchaseInvoice.objects.filter(pk=invoice_id, company=company).first()


def _resolve_cheque_currency(company, *, currency, exchange_rate, amount_fc, amount, issue_date):
    """يتحقق من عملة الشيك وسعره وقيمته الأجنبية ويعيدها متسقة (بند ٣٣).

    الشيك بالعملة المحلية لا يحمل حقولًا أجنبية. الشيك الأجنبي يحمل عملته،
    وقيمته بعملتها، وسعرًا يجعل `amount` (المبلغ المحلي) = القيمة × السعر.
    ما ينقص يُشتق من الاثنين الآخرين، وما يتناقض يُرفض بدل أن يُخزَّن
    مستند يقول رقمين مختلفين عن نفس الورقة.
    """
    if currency is None:
        if amount_fc not in (None, "") or exchange_rate not in (None, ""):
            raise ValueError("المبلغ الأجنبي وسعر الصرف يحتاجان عملة شيك أجنبية — حدّد العملة أولًا.")
        return None, None, None
    if currency.pk == company.currency_id:
        # عملة الشركة نفسها: لا معنى لحقول أجنبية — وكانت تُهمَل بصمت،
        # فيُدخل المستخدم مبلغًا بعملة أخرى أو سعر صرف ويُحفظ الشيك بلا
        # أثر لهما ويظن أن الورقة أجنبية. الرفض الصريح أوضح (بند ٨).
        if amount_fc not in (None, "") or exchange_rate not in (None, ""):
            raise ValueError(
                "عملة الشيك هي عملة الشركة — لا تُدخل مبلغًا بعملة أجنبية أو سعر صرف. "
                "لتسجيل شيك بعملة أخرى اختر عملته أولًا."
            )
        return None, None, None
    amount = _money(amount, label="مبلغ الشيك")
    fc = _money(amount_fc, label="المبلغ بعملة الشيك") if amount_fc not in (None, "") else None
    rate = Decimal(str(exchange_rate)) if exchange_rate not in (None, "") else None
    if rate is not None and rate <= 0:
        raise ValueError("سعر الصرف يجب أن يكون أكبر من صفر.")
    if fc is not None and fc <= 0:
        raise ValueError("المبلغ بعملة الشيك يجب أن يكون أكبر من صفر.")
    if fc is None and rate is None:
        raise ValueError("الشيك الأجنبي يحتاج المبلغ بعملة الشيك أو سعر الصرف — أحدهما على الأقل.")
    if fc is None:
        fc = (amount / rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if rate is None:
        rate = (amount / fc).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
    expected = (fc * rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if abs(expected - amount) > Decimal("0.01"):
        raise ValueError(
            f"المبلغ المحلي ({amount}) لا يساوي قيمة الشيك بعملته ({fc} × {rate} = {expected}) — صحّح السعر أو المبلغ."
        )
    return currency, rate, fc


def _medical_invoice_for_cheque(company, invoice_id):
    """فاتورة الزيارة التي يسددها شيك طبي — مرحّلة وتخص الشركة.

    الاستيراد محلي مثل `_load_plan_invoice`: موديول الشيكات لا يعتمد على
    موديولات النشاط في وقت التحميل.
    """
    from medical.models import VisitInvoice

    invoice_id = _invoice_id(invoice_id)
    if invoice_id is None:
        raise ValueError("معرّف فاتورة الزيارة غير صالح.")
    invoice = VisitInvoice.objects.filter(pk=invoice_id, company=company).first()
    if invoice is None:
        raise ValueError("فاتورة الزيارة غير موجودة في هذه الشركة.")
    if invoice.status != VisitInvoice.Status.POSTED:
        raise ValueError(f"فاتورة الزيارة {invoice.number} غير مرحّلة — لا يُسدد عليها شيك.")
    return invoice


def _assert_medical_cheque_within_due(invoice, party_type, amount):
    """شيك المريض/التأمين لا يتجاوز متبقي ذمة الفاتورة (بند ٢).

    شيك «رصيد» أكبر من المستحق يُقيّد 1100/1120 دائنًا بلا دين يقابله: تُقفل
    الذمة في الدفتر وتبقى الفاتورة ظاهرة في المستحق، فيصير للمبلغ باب تحصيل
    ثانٍ (سيناريو 16,000 على فاتورة 16,000). المقدمة قبل الفاتورة لها مستندها:
    سلفة مريض (PatientAdvance) تُستهلك تلقائيًا على الفاتورة عند ترحيلها.

    المتبقي يُقاس بنفس منطق `patient_outstanding`/`insurance_outstanding`
    (يحسب الشيكات والسلف غير الملغاة)، فشيكان على نفس الذمة لا يتجاوزانها
    معًا. المبلغ محلي والذمة بعملة الفاتورة، فالمقارنة بالأساسي.
    """
    from medical.services import insurance_outstanding, patient_outstanding

    if party_type == Cheque.PartyType.PATIENT:
        remaining = patient_outstanding(invoice)
        label = "حصة المريض المتبقية"
        hint = "لو المبلغ دفعة مقدمة قبل الفاتورة، سجّله سلفة مريض — تُستهلك تلقائيًا على الفاتورة."
    else:
        remaining = insurance_outstanding(invoice)
        label = "متبقي المطالبة المعتمدة"
        hint = "شيك التأمين يُسدد مطالبة معتمدة، لا أكثر من متبقيها."
    remaining_base = invoice.to_base(remaining) if hasattr(invoice, "to_base") else remaining
    if amount > remaining_base:
        raise ValueError(
            f"مبلغ الشيك ({amount}) أكبر من {label} على فاتورة الزيارة {invoice.number or invoice.pk} "
            f"({remaining_base}) — شيك أكبر من الذمة يترك رصيدًا دائنًا بلا فاتورة تحمله. {hint}"
        )


def _validate_plan_rows(*, company, kind, customer, supplier, branch, plan, amount, check_remaining=False):
    """خطة التوزيع: فواتير الطرف نفسه، مرحّلة، وفي حدود مبلغ الشيك.

    الفحص هنا للشكل والانتماء فقط — المتبقي الفعلي يُفحص عند التحصيل/
    الصرف لأن الفواتير قد تتغير بين الإصدار والتحصيل، فيُرفض هناك
    برسالة من خدمة الإيصال/الدفعة نفسها.

    check_remaining=True (عند إنشاء الشيك — بند ١٦): يُرفض تخصيص فاتورة
    مسددة بالكامل أو تخصيص يتجاوز متبقيها. بلا هذا كان شيك وارد يُخصص
    على فاتورة مسددة يُقبل ويرحّل قيد استلام بلا دين يقابله (1100 دائن
    شبحي)، وهو باب تحصيل مزدوج.
    """
    if not plan:
        return
    total = sum((row["amount"] for row in plan), Decimal("0"))
    if total > Decimal(str(amount)):
        raise ValueError(f"مجموع التوزيع ({total}) أكبر من مبلغ الشيك ({amount}).")
    for row in plan:
        invoice = _load_plan_invoice(kind, company, row["invoice_id"])
        if invoice is None:
            raise ValueError("الفاتورة الموزَّع عليها الشيك غير موجودة.")
        if invoice.status != "POSTED":
            raise ValueError(f"الفاتورة {invoice.number} غير مرحّلة — لا يُوزَّع عليها شيك.")
        if kind == Cheque.Kind.RECEIVED and invoice.customer_id != customer.pk:
            raise ValueError(f"الفاتورة {invoice.number} لا تخص العميل {customer.name}.")
        if kind == Cheque.Kind.ISSUED and invoice.supplier_id != supplier.pk:
            raise ValueError(f"الفاتورة {invoice.number} لا تخص المورّد {supplier.name}.")
        if branch is not None and invoice.branch_id != branch.pk:
            raise ValueError(f"فاتورة التوزيع {invoice.number} من فرع آخر — التوزيع لا يعبر الفروع.")
        if check_remaining:
            # بند ١٦: الفاتورة المسددة بالكامل لا تُخصص. أما تخصيص أكثر من
            # المتبقي على فاتورة مفتوحة فمقصود: الزيادة تصير رصيدًا لصالح
            # الطرف (`_apply_post_dated_settlements` توزّعه FIFO ثم مقدمًا)،
            # وهي حالة معتمدة بتستات «زيادة الشيك عن المديونية». ولذلك لا
            # تُقارن قيمة السطر بالمتبقي — المقارنة كانت ترفض الزيادة
            # المشروعة، وتكسر الشيك الأجنبي الأكبر محليًا من فاتورته.
            if _plan_invoice_remaining(company, kind, invoice) <= 0:
                raise ValueError(
                    f"الفاتورة {invoice.number} مسددة بالكامل — لا يُخصص عليها شيك؛ "
                    "الشيك الوارد على رصيد الطرف يُسجَّل بتخصيص «رصيد العميل»."
                )


def _plan_invoice_remaining(company, kind, invoice):
    """المتبقي القابل للتخصيص على فاتورة التوزيع (بند ١٦)."""
    if kind == Cheque.Kind.RECEIVED:
        from retail.services import invoice_remaining_for_allocation

        return invoice_remaining_for_allocation(company, invoice)
    from purchasing.services import purchase_invoice_remaining_for_allocation

    return purchase_invoice_remaining_for_allocation(company, invoice)


def _plan_primary(plan, kind, company):
    """الفاتورة الأساسية للعرض (رقم + معرّف) من أول سطر في الخطة."""
    if not plan:
        return None, ""
    first = plan[0]
    invoice = _load_plan_invoice(kind, company, first["invoice_id"])
    return first["invoice_id"], (invoice.number if invoice is not None else "")


def _store_plan(cheque, plan, *, created_by=None):
    """(إعادة) كتابة خطة توزيع الشيك — تحذف القديم وتكتب الجديد.

    المبلغ يمر على `_money` فلا يُقرَّب مبلغ بثلاث خانات عشريتان بصمت.
    """
    ChequeAllocation.objects.filter(cheque=cheque).delete()
    if not plan:
        return
    rows = []
    for row in plan:
        amount = _money(row["amount"], label="مبلغ التوزيع")
        amount_fc = row.get("amount_fc")
        rows.append(
            ChequeAllocation(
                cheque=cheque,
                document_type=(
                    ChequeAllocation.DocumentType.ACCRUAL
                    if row.get("accrual_id")
                    else ChequeAllocation.DocumentType.INVOICE
                ),
                invoice_id=row["invoice_id"],
                accrual_id=row.get("accrual_id") or None,
                amount=amount,
                amount_fc=_money(amount_fc, label="المبلغ الأجنبي الموزَّع") if amount_fc not in (None, "") else None,
                created_by=created_by,
            )
        )
    ChequeAllocation.objects.bulk_create(rows)


def _consume_plan(cheque, allocations, *, created_by=None):
    """بند ٤٩: خطة الشيك بعد تحصيل جزئي = الباقي غير المنفَّذ.

    خطة الشيك تُنفَّذ بالمقدار المحصَّل فقط؛ إبقاؤها كما هي كان يعرض
    فاتورة سُدِّد جزءها كأنها ما زالت مستحقة بالمبلغ القديم كله.
    """
    executed = {}
    for row in allocations or []:
        invoice_id = _invoice_id(row.get("invoice") if row.get("invoice") is not None else row.get("invoice_id"))
        executed[invoice_id] = executed.get(invoice_id, ZERO) + Decimal(str(row.get("amount") or "0"))
    remaining = []
    for row in cheque.allocations.all().order_by("id"):
        used = executed.pop(row.invoice_id, ZERO)
        left = Decimal(row.amount) - used
        if left > 0:
            remaining.append({"invoice_id": row.invoice_id, "amount": left, "amount_fc": row.amount_fc})
    _store_plan(cheque, remaining, created_by=created_by)


def _require_bank_account(account):
    if account is None:
        raise ValueError("حدّد حساب البنك للتحصيل/الصرف.")
    if account.kind != TreasuryAccount.Kind.BANK:
        raise ValueError("حساب التحصيل/الصرف يجب أن يكون حساب بنك.")


@transaction.atomic
def create_cheque(
    *,
    company,
    kind,
    cheque_number,
    bank_name,
    amount,
    issue_date,
    due_date,
    customer=None,
    supplier=None,
    related_invoice_id=None,
    related_invoice_number="",
    treasury_account=None,
    notes="",
    branch=None,
    created_by=None,
    replaces=None,
    allocations=None,
    allocate_to_balance=False,
    party_type=None,
    medical_invoice_id=None,
    currency=None,
    exchange_rate=None,
    amount_fc=None,
):
    """تسجيل شيك جديد — بلا أي قيد محاسبي (وعد فقط).

    party_type/medical_invoice_id (بند ٢ و٣ — حرج طبي): شيك المريض وشيك
    شركة التأمين. الشيك الوارد الطبي لا يخص عميلًا في `partners`، بل فاتورة
    زيارة: المريض حصته على 1100، وشركة التأمين ذمتها على 1120. الربط
    بالفاتورة هو ما يجعل التحصيل يسوّي المستحق ويمنع التحصيل الثاني.

    replaces: الشيك المرتد/الملغى الذي يحل هذا الشيك محله (M-013). الربط
    يُسجَّل على البديل، ولا يغيّر حالة الأصل: الأصل يبقى مرتدًا كما وقع
    (التاريخ لا يُعاد كتابته)، والبديل يُظهر ما حلّ محله.
    allocations: خطة توزيع الشيك على فواتير [{invoice, amount}] — تُحفظ
    كسطور خطة (ChequeAllocation) ولا ترحّل شيئًا؛ تُنفَّذ تخصيصات فعلية
    عند التحصيل/الصرف. مجموعها لا يتجاوز مبلغ الشيك، والباقي يبقى على
    الحساب عند التحصيل بدل توزيع FIFO صامت.

    بند ٢٢٧: الشيك الوارد لا يُسجَّل بلا تصنيف — إمّا `allocations`
    (فواتير محددة) أو `allocate_to_balance=True` (رصيد العميل معلنًا).
    بلا الاثنين يُرفض برسالة تسمّي الخيارين: شيك وارد بلا تصنيف يترك
    1100 دائنًا بلا فاتورة تحمله، فتختلف الأعمار عن الدفتر بلا أن يظهر
    سبب. الاستدعاء الداخلي الذي يريد رصيد العميل يمرّر العلم صراحةً.
    """
    amount = _money(amount, label="مبلغ الشيك")
    if amount <= 0:
        raise ValueError("مبلغ الشيك يجب أن يكون أكبر من صفر.")
    cheque_number = _text(cheque_number, label="رقم الشيك", max_length=CHEQUE_NUMBER_MAX, required=True)
    bank_name = _text(bank_name, label="اسم البنك", max_length=BANK_NAME_MAX, required=True)
    related_invoice_number = _text(related_invoice_number, label="رقم الفاتورة المرتبطة", max_length=INVOICE_NUMBER_MAX)
    notes = _text(notes, label="الملاحظات", max_length=4000)
    related_invoice_id = _invoice_id(related_invoice_id)
    # تواريخ الواجهة تصل نصًا — نحوّلها إلى date قبل الحفظ حتى تبقى
    # خصائص النموذج (مثل is_overdue) صحيحة على النسخة في الذاكرة.
    from django.utils.dateparse import parse_date

    if isinstance(issue_date, str):
        issue_date = parse_date(issue_date)
    if isinstance(due_date, str):
        due_date = parse_date(due_date)
    if issue_date is None or due_date is None:
        raise ValueError("تاريخ الإصدار وتاريخ الاستحقاق مطلوبان بصيغة صحيحة.")
    if due_date < issue_date:
        raise ValueError("تاريخ الاستحقاق لا يمكن أن يكون قبل تاريخ الإصدار.")
    # طرف الشيك: عميل افتراضيًا، أو مريض/شركة تأمين على فاتورة زيارة.
    party_type = party_type or Cheque.PartyType.CUSTOMER
    if party_type not in Cheque.PartyType.values:
        raise ValueError("نوع طرف الشيك غير صحيح.")
    medical_invoice = None
    if kind == Cheque.Kind.RECEIVED:
        if party_type == Cheque.PartyType.CUSTOMER:
            if customer is None:
                raise ValueError("الشيك الوارد يحتاج عميلًا.")
            if medical_invoice_id is not None:
                raise ValueError("شيك العميل لا يرتبط بفاتورة زيارة — اختر نوع الطرف مريضًا أو شركة تأمين.")
        else:
            if customer is not None:
                raise ValueError("شيك المريض/التأمين لا يرتبط بعميل — الربط بفاتورة الزيارة.")
            if medical_invoice_id in (None, ""):
                raise ValueError("شيك المريض/التأمين يحتاج فاتورة زيارة مرتبطة — هي ما يسدده الشيك.")
            medical_invoice = _medical_invoice_for_cheque(company, medical_invoice_id)
            medical_invoice_id = medical_invoice.pk
            _assert_medical_cheque_within_due(medical_invoice, party_type, amount)
        if supplier is not None:
            raise ValueError("الشيك الوارد لا يرتبط بمورّد.")
        if customer is not None and customer.company_id != company.pk:
            raise ValueError("العميل لا ينتمي إلى هذه الشركة.")
    elif kind == Cheque.Kind.ISSUED:
        if party_type != Cheque.PartyType.CUSTOMER:
            raise ValueError("نوع الطرف المريض/التأمين للشيك الوارد فقط.")
        if supplier is None:
            raise ValueError("الشيك الصادر يحتاج مورّدًا.")
        if customer is not None:
            raise ValueError("الشيك الصادر لا يرتبط بعميل.")
        if supplier.company_id != company.pk:
            raise ValueError("المورّد لا ينتمي إلى هذه الشركة.")
    else:
        raise ValueError("نوع الشيك غير صحيح.")
    # بند ٣٣: عملة الشيك وسعره وقيمته الأجنبية — تصف الورقة نفسها، والمبلغ
    # المحلي (`amount`) يبقى أساس كل القيود والتقارير.
    currency, exchange_rate, amount_fc = _resolve_cheque_currency(
        company,
        currency=currency,
        exchange_rate=exchange_rate,
        amount_fc=amount_fc,
        amount=amount,
        issue_date=issue_date,
    )
    plan = _plan_rows(allocations)
    # بند ٢٢٧: لا سكوت على شيك وارد بلا تصنيف.
    if medical_invoice is not None:
        # شيك طبي مصنَّف بفاتورته — لا يحتاج خطة توزيع تجزئة.
        allocate_to_balance = True
    if kind == Cheque.Kind.RECEIVED and not plan and not allocate_to_balance:
        raise ValueError(
            "الشيك الوارد لازم يتخصص: حدّد فواتير التوزيع (allocations)، "
            "أو أعلن تخصيصه لرصيد العميل (allocate_to_balance) — لا يُسجَّل شيك وارد بلا تصنيف."
        )
    allocation_mode = ""
    if plan:
        allocation_mode = Cheque.AllocationMode.INVOICES
    elif kind == Cheque.Kind.RECEIVED:
        allocation_mode = Cheque.AllocationMode.BALANCE
    if plan:
        _validate_plan_rows(
            company=company,
            kind=kind,
            customer=customer,
            supplier=supplier,
            branch=branch,
            plan=plan,
            amount=amount,
            check_remaining=True,
        )
        # الفاتورة الأساسية = أول سطر في الخطة، لتغذية related_invoice_id
        # القديم الذي يعتمد عليه التحصيل الافتراضي. أما related_invoice_number
        # فحقل عرض للشيكات القديمة فقط: لا يُكتب فيه جديد (التوزيع هو المصدر).
        related_invoice_id, _ = _plan_primary(plan, kind, company)
    if replaces is not None:
        replaces = _validate_replacement(company, kind, customer=customer, supplier=supplier, replaces=replaces)
    if treasury_account is not None:
        _require_bank_account(treasury_account)
        if treasury_account.company_id != company.pk:
            raise ValueError("حساب البنك لا ينتمي إلى هذه الشركة.")
    if branch is not None and branch.company_id != company.pk:
        raise ValueError("الفرع لا ينتمي إلى هذه الشركة.")
    # التكرار في نطاق البنك المسحوب عليه: رقمان متطابقان من بنكين
    # مختلفين شيكان مختلفان ولا يصح رفض الثاني. الشيك الملغى لا يحجز
    # رقمه: رقمه يعود متاحًا لشيك جديد.
    if (
        Cheque.objects.filter(
            company=company,
            kind=kind,
            bank_name=bank_name,
            cheque_number=cheque_number,
        )
        .exclude(status=Cheque.Status.CANCELLED)
        .exists()
    ):
        raise ValueError("رقم الشيك مكرر لنفس النوع والبنك في هذه الشركة.")
    if related_invoice_id is not None:
        _validate_invoice_link(kind, related_invoice_id, company=company)
    # فحص التكرار أعلاه ليس حصريًا: طلبان متزامنان يمرّان معًا ثم يرفض
    # القيد الفريد في القاعدة طلبهما بـIntegrityError (500). النقطة
    # المحفوظة تحوّل ذلك إلى نفس رسالة التكرار العربية.
    try:
        with transaction.atomic():
            cheque = Cheque.objects.create(
                company=company,
                kind=kind,
                cheque_number=cheque_number,
                bank_name=bank_name,
                amount=amount,
                issue_date=issue_date,
                due_date=due_date,
                customer=customer,
                supplier=supplier,
                related_invoice_id=related_invoice_id,
                related_invoice_number=related_invoice_number,
                treasury_account=treasury_account,
                notes=notes,
                branch=branch,
                created_by=created_by,
                replaces=replaces,
                allocation_mode=allocation_mode,
                party_type=party_type,
                medical_invoice_id=medical_invoice_id,
                currency=currency,
                exchange_rate=exchange_rate,
                amount_fc=amount_fc,
                medical_invoice_number=(medical_invoice.number if medical_invoice is not None else ""),
            )
        _store_plan(cheque, plan, created_by=created_by)
    except IntegrityError as exc:
        if (
            Cheque.objects.filter(company=company, kind=kind, cheque_number=cheque_number)
            .exclude(status=Cheque.Status.CANCELLED)
            .exists()
        ):
            raise ValueError("رقم الشيك مكرر لنفس النوع في هذه الشركة.") from exc
        raise ValueError("تعذّر حفظ الشيك — تحقق من بياناته.") from exc
    # بند 44: الشيك الصادر المؤجل يُرحَّل عند الإصدار (مفتاح الشركة؛ لا أثر رجعي على الشيكات القديمة).
    post_dated.post_issue(cheque, user=created_by, branch=branch)
    # بند ٣٢: الشيك الوارد المؤجل يُرحّل عند الاستلام (مدين أوراق قبض /
    # دائن العميل) بنفس مفتاح الشركة.
    post_dated.post_receipt(cheque, user=created_by, branch=branch)
    log_action(
        user=created_by,
        company=company,
        action="create",
        resource_type="cheque",
        object_id=cheque.pk,
        label=f"شيك {cheque_number} — {amount}",
        details={
            "kind": kind,
            "partner": cheque.partner_name,
            "due_date": str(due_date),
            **({"allocations": len(plan)} if plan else {}),
        },
    )
    return cheque


def _default_allocations_for_linked_invoice(cheque, amount, branch):
    """قائمة تخصيص تبدأ بالفاتورة المربوطة بالشيك ثم FIFO على الباقي.

    الشيك المربوط بفاتورة كان يمرّر `allocations=None`، فيوزّع الإيصال/
    الدفعة المبلغ **FIFO على أقدم فواتير الطرف**: شيك فاتورة أغسطس يُغلق
    فاتورة مايو المفتوحة ويترك أغسطس «مستحقة» في الكشف والأعمار، ورقم
    الفاتورة المربوطة على الشيك كان للعرض فقط. نبني هنا قائمة التخصيص
    نفسها التي كان المستخدم سيكتبها يدويًا (فتُفحص وتُخزَّن بالمسار الصريح
    نفسه: فاتورة مرحّلة، نفس الطرف، نفس الفرع، المبلغ ≤ المتبقي).

    تعيد **قائمة فارغة** حين لا تكفي الفواتير المفتوحة لتغطية المبلغ أو لا
    فاتورة مربوطة، فيبقى السلوك القديم (إيصال بلا تخصيص / سلفة). كانت تعيد
    None، ومسار الإصدار المؤجل كان يجمع على الناتج مباشرة فيرمي TypeError
    لكل شيك صادر بلا فاتورة مربوطة — وهي الحالة الشائعة.
    """
    amount = Decimal(str(amount))
    if amount <= 0 or branch is None or cheque.related_invoice_id is None:
        return []
    from accounting.services import effective_linked_journal_q

    left = amount
    rows = []
    if cheque.kind == Cheque.Kind.RECEIVED:
        from retail.models import SalesInvoice
        from retail.services import invoice_remaining_for_allocation as remaining_for

        invoices = SalesInvoice.objects.filter(
            company=cheque.company,
            customer_id=cheque.customer_id,
            branch=branch,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.POSTED,
        ).filter(effective_linked_journal_q("journal_entry"))
    else:
        from purchasing.models import PurchaseInvoice
        from purchasing.services import purchase_invoice_remaining_for_allocation as remaining_for

        invoices = PurchaseInvoice.objects.filter(
            company=cheque.company,
            supplier_id=cheque.supplier_id,
            branch=branch,
            status=PurchaseInvoice.Status.POSTED,
        ).filter(effective_linked_journal_q("journal_entry"))
    linked = invoices.filter(pk=cheque.related_invoice_id).first()
    if linked is not None:
        try:
            remaining = remaining_for(cheque.company, linked)
        except ValueError:
            remaining = Decimal("0")
        take = min(remaining, left)
        if take > 0:
            rows.append({"invoice": linked.pk, "amount": take})
            left -= take
    if left > 0:
        for invoice in invoices.exclude(pk=cheque.related_invoice_id).order_by("invoice_date", "id"):
            if left <= 0:
                break
            try:
                remaining = remaining_for(cheque.company, invoice)
            except ValueError:
                continue
            if remaining <= 0:
                continue
            take = min(remaining, left)
            rows.append({"invoice": invoice.pk, "amount": take})
            left -= take
    if left > 0 or not rows:
        return []
    return rows


def _validate_replacement(company, kind, *, customer, supplier, replaces):
    """الشيك المستبدَل: مرتد أو ملغى، من النوع نفسه والشركة نفسها، ولم يُستبدل بعد."""
    old = Cheque.objects.select_for_update().filter(pk=replaces.pk).first()
    if old is None:
        raise ValueError("الشيك المستبدَل غير موجود.")
    if old.company_id != company.pk:
        raise ValueError("الشيك المستبدَل من شركة أخرى.")
    if old.kind != kind:
        raise ValueError("البديل يحل محل شيك من النوع نفسه — وارد لوارد وصادر لصادر.")
    if old.status not in (Cheque.Status.BOUNCED, Cheque.Status.CANCELLED):
        raise ValueError(f"لا يمكن استبدال شيك حالته {old.get_status_display()} — الاستبدال للمرتد أو الملغى.")
    if Cheque.objects.filter(replaces=old).exists():
        raise ValueError("هذا الشيك استُبدل بالفعل بشيك آخر.")
    if customer is not None and old.customer_id not in (None, customer.pk):
        raise ValueError("الشيك المستبدَل لعميل آخر.")
    if supplier is not None and old.supplier_id not in (None, supplier.pk):
        raise ValueError("الشيك المستبدَل لمورّد آخر.")
    return old


def _validate_invoice_link(kind, invoice_id, *, company):
    """الفاتورة المرتبطة موجودة وفي الشركة نفسها (استيراد كسول حتى لا
    يرتبط موديول النواة بموديولات النشاط عند التحميل)."""
    if kind == Cheque.Kind.RECEIVED:
        from retail.models import SalesInvoice

        exists = SalesInvoice.objects.filter(pk=invoice_id, company=company).exists()
    else:
        from purchasing.models import PurchaseInvoice

        exists = PurchaseInvoice.objects.filter(pk=invoice_id, company=company).exists()
    if not exists:
        raise ValueError("الفاتورة المرتبطة غير موجودة.")


@transaction.atomic
def deposit_cheque(cheque, *, user=None, deposit_date=None, active_branch=None):
    """إيداع شيك في البنك للتحصيل.

    مع تفعيل ترحيل الشيكات المؤجلة يفتح الإيداع قيد «شيكات برسم التحصيل»
    (1130) مقابل حساب النقدية/البنك (انظر ``cheques.under_collection``)،
    وبلا تفعيل يبقى انتقال حالة بلا قيد. في الحالتين الشيك المودع ليس
    نقدًا بعد: لا يمسّ 1010 عند الإيداع، ولا ذمة العميل/المورّد ولا
    أعمارها، ولا يُحتسب في «المعلّق» ولا في «المحصّل» — له خانة ثالثة حتى
    يُحصَّل (CLEARED) أو يرتد (BOUNCED).
    """
    # قفل الصف وإعادة القراءة (نمط clear_cheque): إيداع متزامن مع
    # تحصيل/إلغاء آخر يتسلسل ويرى الحالة الجديدة.
    Cheque.objects.select_for_update().get(pk=cheque.pk)
    cheque.refresh_from_db()
    _assert_cheque_in_scope(cheque, active_branch)
    # الإيداع للتحصيل خاص بالشيكات الواردة: الشيك الصادر يخرج من درجنا
    # بمجرد تسليمه للمورّد، ولا معنى لإيداعه في البنك.
    if cheque.kind != Cheque.Kind.RECEIVED:
        raise ValueError("الشيك الصادر لا يُودَع للتحصيل — الإيداع لشيكات العملاء الواردة فقط.")
    # المرتد يُقدَّم من جديد: البنك يرفضه مرة ويعود للمحاسب، فإيداعه ثانية
    # مسار طبيعي (وكان مقفولًا نهائيًا بحالة BOUNCED).
    if cheque.status not in (Cheque.Status.PENDING, Cheque.Status.DUE, Cheque.Status.BOUNCED):
        raise ValueError(f"لا يمكن إيداع شيك حالته {cheque.get_status_display()}.")
    deposit_date = deposit_date or clock_today()
    if isinstance(deposit_date, str):
        from django.utils.dateparse import parse_date

        try:
            parsed = parse_date(deposit_date)
        except ValueError:
            parsed = None
        if parsed is None:
            raise ValueError(f"تاريخ الإيداع غير صالح: {deposit_date} — أدخل تاريخًا صحيحًا بصيغة YYYY-MM-DD.")
        deposit_date = parsed
    if deposit_date > clock_today():
        raise ValueError("تاريخ الإيداع لا يمكن أن يكون في المستقبل.")
    if deposit_date < cheque.issue_date:
        raise ValueError(f"تاريخ الإيداع ({deposit_date}) يسبق تاريخ إصدار الشيك ({cheque.issue_date}).")
    # بند ١٧: إعادة تقديم شيك مرتد كانت تكتفي بتغيير الحالة، فقيد الاستلام
    # (مدين أوراق قبض / دائن 1100) الذي عكسه الارتداد لا يعود — تبقى الورقة
    # في البنك وأوراق القبض صفرًا حتى التحصيل. يُرحَّل القيد من جديد بتاريخ
    # الإيداع كما في الاستلام الأول.
    if cheque.status == Cheque.Status.BOUNCED and cheque.post_dated_receipt_entry_id:
        from . import post_dated

        post_dated.ensure_receipt_entry(cheque, user=user, branch=cheque.branch, entry_date=deposit_date)
    cheque.status = Cheque.Status.UNDER_COLLECTION
    if cheque.first_deposit_date is None:
        cheque.first_deposit_date = deposit_date
    cheque.deposit_date = deposit_date
    cheque.save(update_fields=["status", "deposit_date", "first_deposit_date"])
    # العُرف المحاسبي: الشيك المودع يقف في «شيكات برسم التحصيل» (مدين 1130 /
    # دائن ذمة الطرف) — قيد واحد بلا أي سطر على البنك، يُعكس عند سحب الإيداع.
    under_collection.post_deposit(cheque, user=user, branch=cheque.branch, entry_date=deposit_date)
    log_action(
        user=user,
        company=cheque.company,
        action="update",
        resource_type="cheque",
        object_id=cheque.pk,
        label=f"شيك {cheque.cheque_number} — {cheque.amount}",
        details={
            "event": "cheque_deposited",
            "kind": cheque.kind,
            "partner": cheque.partner_name,
            "deposit_date": str(deposit_date),
        },
    )
    return cheque


def refresh_due_cheques(company):
    """نقل الشيكات بانتظار الاستحقاق التي بلغت تاريخ استحقاقها إلى
    حالة «مستحق». يُستدعى عند عرض القوائم — لا تحصيل تلقائي أبدًا."""
    today = clock_today()
    return Cheque.objects.filter(
        company=company,
        status=Cheque.Status.PENDING,
        due_date__lte=today,
    ).update(status=Cheque.Status.DUE)


class EarlyChequeCollectionConfirmationRequired(Exception):
    """تحذير: تحصيل شيك وارد قبل تاريخ استحقاقه — يحتاج تأكيدًا صريحًا.

    الشيك ورقة دفع تحت الطلب فتحصيله المبكر جائز، لكنه يُدخل البنك
    ويصفّر ذمة العميل قبل تاريخ الشيك، فلا يمر بصمت. ليس ValueError
    عمدًا (يصل إلى معالج الاستثناءات الموحد فيُرجع 409 بكود منظم).
    """

    code = "early_cheque_collection_confirmation_required"

    def __init__(self, warnings):
        self.warnings = warnings
        w = warnings[0]
        super().__init__(
            f"الشيك مستحق في {w['due_date_ar']} — تحصيله قبل ميعاده (تاريخ التحصيل {w['clear_date_ar']}). تأكيد؟"
        )

    def __reduce__(self):
        return (self.__class__, (self.warnings,))


@transaction.atomic
def set_cheque_allocations(cheque, allocations, *, user=None, active_branch=None):
    """استبدال خطة توزيع شيك لم يُحصَّل بعد.

    لا يرحّل شيئًا: الشيك عند الإصدار وعد بلا قيد، والتوزيع يصبح تخصيصًا
    فعليًا عند التحصيل/الصرف. التعديل مقصور على الشيك المنتظر/المستحق —
    شيك محصَّل توزيعه محفوظ على الإيصال/الدفعة نفسها.
    """
    Cheque.objects.select_for_update().get(pk=cheque.pk)
    cheque.refresh_from_db()
    _assert_cheque_in_scope(cheque, active_branch)
    if cheque.status not in (Cheque.Status.PENDING, Cheque.Status.DUE, Cheque.Status.STOPPED):
        raise ValueError("لا يمكن تعديل توزيع شيك بعد تحصيله أو ارتداده أو إلغائه.")
    # صادر مؤجل رُحّلت دفعته بتخصيصاتها عند الإصدار: تغيير الخطة بعده
    # يفصلها عن تخصيصات الدفعة القائمة. الوارد خطته تُطبَّق عند التحصيل
    # فتبقى قابلة للتعديل قبله.
    if cheque.kind == Cheque.Kind.ISSUED and cheque.post_dated_issue_payment_id:
        assert_post_dated_terms_edit_allowed(cheque, field_label="توزيع الشيك على الفواتير")
    plan = _plan_rows(allocations)
    if plan:
        _validate_plan_rows(
            company=cheque.company,
            kind=cheque.kind,
            customer=cheque.customer,
            supplier=cheque.supplier,
            branch=cheque.branch,
            plan=plan,
            amount=cheque.amount,
        )
        related_invoice_id, _ = _plan_primary(plan, cheque.kind, cheque.company)
    else:
        related_invoice_id = None
    _store_plan(cheque, plan, created_by=user)
    cheque.related_invoice_id = related_invoice_id
    cheque.invoice_link_mismatch = None
    # بند ٢٢٧: التصنيف يتبع آخر إعلان — خطة فواتير أم رصيد عميل معلن.
    if plan:
        cheque.allocation_mode = Cheque.AllocationMode.INVOICES
    else:
        cheque.allocation_mode = Cheque.AllocationMode.BALANCE
    # related_invoice_number لا يُكتب: يبقى نصًا تاريخيًا لشيكات ما قبل التوزيع.
    cheque.save(update_fields=["related_invoice_id", "invoice_link_mismatch", "allocation_mode"])
    log_action(
        user=user,
        company=cheque.company,
        action="update",
        resource_type="cheque",
        object_id=cheque.pk,
        label=f"شيك {cheque.cheque_number} — {cheque.amount}",
        details={"allocations": len(plan)},
    )
    return cheque


def _post_clearance_fx(cheque, *, rate, branch, user, confirm_negative_treasury=None):
    """فرق صرف تحصيل شيك أجنبي — على حسابه لا على الصندوق.

    الشيك سُجّل بعملته وسعر يومه، فقيمته الدفترية (`amount`) ثابتة. البنك
    يستقبل فعلًا `amount_fc × سعر التحصيل`، والفرق بين الرقمين فرق صرف
    محقق: مدين البنك/دائن 4710 أرباح، أو مدين 5710 خسائر/دائن البنك.
    الذمة أُقفلت بقيمتها الدفترية، فتحميل الفرق على الصندوق كان يجعل
    رصيد البنك يخالف كشفه ويخفي الربح/الخسارة في حساب النقدية.
    """
    from accounting.services import linked_account
    from treasury.services import post_treasury_transaction

    # شيك محلي (بلا عملة أجنبية أو بعملة الشركة): لا فرق ولا سعر. غياب
    # السعر هنا طبيعي — كل الشيكات المحلية تمرّ من هذا المسار.
    if cheque.currency_id is None or cheque.amount_fc is None or cheque.currency_id == cheque.company.currency_id:
        if rate in (None, ""):
            return None
        raise ValueError("سعر صرف التحصيل للشيك الأجنبي فقط — هذا الشيك بعملة الشركة أو بلا مبلغ أجنبي مسجَّل.")
    effective = Decimal(str(rate)) if rate not in (None, "") else Decimal(cheque.exchange_rate or 0)
    if effective <= 0:
        raise ValueError("سعر صرف التحصيل يجب أن يكون أكبر من صفر.")
    base_received = (Decimal(cheque.amount_fc) * effective).quantize(Decimal("0.01"))
    difference = base_received - Decimal(cheque.amount)
    cheque.clearance_rate = effective
    if difference == 0:
        cheque.save(update_fields=["clearance_rate"])
        return None
    gain = difference > 0
    txn = post_treasury_transaction(
        company=cheque.company,
        treasury_account=cheque.treasury_account,
        kind="RECEIPT" if gain else "PAYMENT",
        amount=abs(difference),
        transaction_date=cheque.cleared_date,
        description=(
            f"فرق صرف تحصيل شيك {cheque.cheque_number} — {cheque.amount_fc} {cheque.currency.code} بسعر {effective}"
        ),
        counterpart_account=linked_account(
            cheque.company, "realized_fx_gain_account" if gain else "realized_fx_loss_account"
        ),
        created_by=user,
        branch=branch,
        confirm_negative_treasury=confirm_negative_treasury,
        journal_source_type="cheque_clearance_fx",
        journal_source_id=cheque.pk,
    )
    cheque.clearance_fx_transaction = txn
    cheque.save(update_fields=["clearance_rate", "clearance_fx_transaction"])
    return txn


def _reverse_clearance_fx(cheque, *, user=None):
    """عكس حركة فرق الصرف مع عكس التحصيل/الارتداد — البنك يرجع كما كان."""
    if not cheque.clearance_fx_transaction_id:
        return None
    from treasury.services import reverse_treasury_transaction

    txn = cheque.clearance_fx_transaction
    if txn.journal_entry_id and txn.journal_entry.status == "POSTED":
        # from_document: الحركة موسمة بمصدر المستند (الشيك) فحارس الخزينة
        # يرفض عكسها مباشرة ويوجّه لشاشة المستند — ونحن في مسار عكس
        # المستند نفسه (عكس التحصيل/الارتداد).
        reverse_treasury_transaction(txn, created_by=user, from_document=True)
    return txn


@transaction.atomic
def clear_cheque(
    cheque,
    *,
    user=None,
    treasury_account=None,
    clear_date=None,
    allocations=None,
    confirm_negative_treasury=None,
    active_branch=None,
    confirm_early_collection=None,
    early_collection_reason="",
    clearance_rate=None,
    amount=None,
):
    """تحصيل شيك وارد / صرف شيك صادر — الإجراء الوحيد الذي يرحّل قيدًا.

    وارد: إيصال تحصيل (مدين البنك / دائن 1100).
    صادر: دفعة مورّد (مدين 2000 / دائن البنك).
    لا تحصيل تلقائي: يُستدعى صراحةً من المستخدم فقط.
    allocations اختياري: [{invoice, amount}] — تخصيص مخزَّن على
    فواتير محددة من الشيك (يُمرَّر للإيصال/الدفعة)؛ ويُضبط
    related_invoice_id على أول فاتورة للعرض.

    بند ٤٩ — التحصيل الجزئي: `amount` هو الجزء المحصَّل الآن (فارغ = كل
    المتبقي). جزء أقل من المتبقي يُرحَّل قيده ويبقى الشيك مفتوحًا بحالة
    PARTIAL والباقي مستحقًا على الورقة، وخطتها تُقلَّل بمقدار ما نُفِّذ.
    التحصيل الكامل يُقفل الشيك CLEARED كما كان. الشيك الأجنبي يُحصَّل
    كاملًا فقط: فرق الصرف يُحسب على المبلغ الأجنبي كله لا على جزء.
    """
    # قفل صف الشيك أولًا: طلبا تحصيل متزامنان يتسلسلان والثاني يرى
    # الحالة CLEARED فيُرفض — بلا القفل كان كلاهما يقرأ PENDING
    # ويرحّل قيد تحصيل مستقل. القفل على الصف نفسه ثم تحديث الكائن
    # الممرَّر (لا استبداله) حتى يرى المتصل الحالة والقيد الجديدين.
    Cheque.objects.select_for_update().get(pk=cheque.pk)
    cheque.refresh_from_db()
    # سعر صرف التحصيل يُفحص قبل أي قيد أو تغيير حالة: رفض متأخر كان يترك
    # الشيك محصَّلًا ثم يفشل (لا معاملة ذرية حول الخدمة كلها).
    if clearance_rate not in (None, ""):
        if cheque.currency_id is None or cheque.amount_fc is None or cheque.currency_id == cheque.company.currency_id:
            raise ValueError("سعر صرف التحصيل للشيك الأجنبي فقط — هذا الشيك بعملة الشركة أو بلا مبلغ أجنبي مسجَّل.")
        if Decimal(str(clearance_rate)) <= 0:
            raise ValueError("سعر صرف التحصيل يجب أن يكون أكبر من صفر.")
    # شيك وارد مرتد: الإيداع يعيد الورقة للبنك ويسجّل تاريخ تقديمها.
    # التحصيل مباشرة من BOUNCED كان يتخطى الإيداع الثاني، فيُحصّل الشيك
    # وتاريخ إيداعه قديم. يُقدَّم من جديد أولًا (deposit_cheque يقبل BOUNCED).
    # الشيك الصادر لا يُودَع أصلًا، فإعادة صرفه بعد الارتداد تبقى كما هي.
    if cheque.kind == Cheque.Kind.RECEIVED and cheque.status == Cheque.Status.BOUNCED:
        raise ValueError(
            "الشيك الوارد المرتد يُقدَّم من جديد (إيداع ثانٍ) قبل التحصيل — سجّل الإيداع بتاريخ التقديم ثم حصّله."
        )
    if cheque.status not in (
        Cheque.Status.PENDING,
        Cheque.Status.UNDER_COLLECTION,
        Cheque.Status.DUE,
        # المرتد الصادر يُحصَّل بعد إعادة التقديم.
        Cheque.Status.BOUNCED,
        # بند ٤٩: المتبقي على الشيك المحصَّل جزئيًا يُحصَّل بعدها.
        Cheque.Status.PARTIAL,
    ):
        raise ValueError(f"لا يمكن تحصيل/صرف شيك حالته {cheque.get_status_display()}.")
    # بند ٤٩: الجزء المحصَّل الآن. الورقة قد تكون أكبر من المستحق أو
    # تُحصَّل على دفعات — المحصَّل يُرحَّل والباقي يبقى على الورقة.
    total_amount = Decimal(cheque.amount or 0)
    already_collected = Decimal(cheque.collected_amount or 0)
    outstanding = total_amount - already_collected
    if outstanding <= 0:
        raise ValueError("الشيك محصَّل بالكامل — لا مبلغ متبقٍّ لتحصيله.")
    if amount in (None, ""):
        portion = outstanding
    else:
        portion = _money(amount, label="المبلغ المحصَّل")
        if portion <= 0:
            raise ValueError("المبلغ المحصَّل يجب أن يكون أكبر من صفر.")
        if portion > outstanding:
            raise ValueError(f"المبلغ المطلوب تحصيله ({portion}) أكبر من المتبقي على الشيك ({outstanding}).")
    partial = portion < outstanding
    # الشيك الأجنبي: فرق الصرف يُقارن المبلغ الأجنبي كاملًا بالقيمة
    # الدفترية، فلا يصحّ على جزء — الجزئي للشيك المحلي وحده.
    if partial and (
        cheque.amount_fc is not None
        or (cheque.currency_id is not None and cheque.currency_id != cheque.company.currency_id)
    ):
        raise ValueError(
            "الشيك بعملة أجنبية يُحصَّل كاملًا — فرق الصرف يُحسب على المبلغ الأجنبي كله لا على جزء. "
            "سجّل التحصيل الجزئي على شيك محلي."
        )
    if partial and clearance_rate not in (None, ""):
        raise ValueError("سعر صرف التحصيل مع تحصيل جزئي غير مدعوم — حصّل الشيك الأجنبي كاملًا.")
    account = treasury_account or cheque.treasury_account
    _require_bank_account(account)
    if account.company_id != cheque.company_id:
        raise ValueError("حساب البنك لا ينتمي إلى هذه الشركة.")
    # فرع حساب البنك يُفحص دائمًا — حتى الحساب المحفوظ مسبقًا على الشيك،
    # لا الحساب المرسل في الطلب فقط: بلا هذا الفحص كان مستخدم فرع
    # يحصّل/يصرف على حساب فرع آخر بمجرد أنه كان محفوظًا على الشيك.
    assert_treasury_in_branch(account, active_branch)
    # فرع القيد: فرع الشيك (انظر _cheque_branch) — لا فرع المستخدم ولا
    # الفرع الرئيسي. وفرع حساب البنك يُفحص دائمًا، حتى الحساب المحفوظ
    # مسبقًا على الشيك، لا الحساب المرسل في الطلب فقط.
    branch = _cheque_branch(cheque, user=user, account=account, active_branch=active_branch)
    # قائمة فارغة أرسلها المستخدم صراحةً تعني «بلا توزيع: الكل على الحساب»،
    # وليست «استخدم الخطة» — الفرق بين «لم يُرسل» و«أُرسل فارغًا».
    allocations_given = allocations not in (None, "")
    allocations = _allocation_rows(allocations) or []
    # manual_allocations: المستخدم هو من حدّد الفواتير (خطة على الشيك أو
    # توزيع أرسله مع التحصيل) — فالباقي غير الموزَّع يبقى على الحساب ولا
    # يُوزَّع FIFO صامتًا. بلا توزيع من المستخدم يبقى السلوك القديم كما هو.
    manual_allocations = False
    if allocations_given and not allocations and cheque.related_invoice_id:
        # شيك مربوط بفاتورة أُرسل بتوزيع فارغ (شاشة لا توزيع فيها): يُستخدم
        # التخصيص الافتراضي على الفاتورة المربوطة، لا «الكل على الحساب».
        # بلا هذا كان كل شيك قديم مربوط يُحصَّل بلا تخصيص فتظل فاتورته مفتوحة.
        allocations = _default_allocations_for_linked_invoice(cheque, portion, branch) or []
        manual_allocations = False
    elif allocations_given:
        manual_allocations = True
        allocations = allocations or []
    elif cheque.allocations.exists():
        allocations = [
            {"invoice": row.invoice_id, "amount": row.amount, "amount_fc": row.amount_fc}
            for row in cheque.allocations.all().order_by("id")
        ]
        manual_allocations = True
    elif cheque.related_invoice_id:
        # شيك مربوط بفاتورة بلا خطة: التخصيص الافتراضي يبدأ بها لا بأقدم
        # فاتورة مفتوحة للطرف (M-095).
        allocations = _default_allocations_for_linked_invoice(cheque, portion, branch) or []
    clear_date = clear_date or clock_today()
    if isinstance(clear_date, str):
        from django.utils.dateparse import parse_date

        try:
            parsed = parse_date(clear_date)
        except ValueError:
            parsed = None
        if parsed is None:
            raise ValueError(f"تاريخ التحصيل/الصرف غير صالح: {clear_date} — أدخل تاريخًا صحيحًا بصيغة YYYY-MM-DD.")
        clear_date = parsed
    # تحصيل بتاريخ مستقبلي يرحّل قيدًا في فترة لم تحدث بعد، ويقفل أرصدة
    # شهر قادم قبل نهايته — يُرفض.
    if clear_date > clock_today():
        raise ValueError("تاريخ التحصيل/الصرف لا يمكن أن يكون في المستقبل.")
    # الشيك الصادر مؤجل السداد: صرفه قبل تاريخ استحقاقه يخرج من البنك
    # قبل أن يحق للمورّد تحصيله.
    if cheque.kind == Cheque.Kind.ISSUED and clear_date < cheque.due_date:
        raise ValueError(
            f"لا يمكن صرف شيك صادر قبل تاريخ استحقاقه ({cheque.due_date}) — تاريخ الصرف المطلوب {clear_date}."
        )
    # الشيك الوارد المؤجل: التحصيل قبل الاستحقاق جائز (ورقة دفع تحت
    # الطلب) لكن بتأكيد صريح. confirm_early_collection=False هي «لم
    # يؤكَّد» (الواجهة تمرّرها دائمًا)؛ None لمستدعٍ برمجي داخلي لا
    # واجهة له فلا يُسأل. السبب الاختياري يُسجَّل في سجل التدقيق.
    early_collection = cheque.kind == Cheque.Kind.RECEIVED and clear_date < cheque.due_date
    if early_collection and confirm_early_collection is False:
        raise EarlyChequeCollectionConfirmationRequired(
            [
                {
                    "cheque_number": cheque.cheque_number,
                    "due_date": cheque.due_date,
                    "due_date_ar": fmt_date_ar(cheque.due_date),
                    "clear_date": clear_date,
                    "clear_date_ar": fmt_date_ar(clear_date),
                }
            ]
        )
    # تحصيل قبل الإيداع غير ممكن: الشيك لم يكن في البنك بعد.
    if cheque.deposit_date is not None and clear_date < cheque.deposit_date:
        raise ValueError(f"تاريخ التحصيل/الصرف ({clear_date}) يسبق تاريخ إيداع الشيك ({cheque.deposit_date}).")
    # لا تحصيل/صرف قبل إصدار الشيك أصلًا.
    if clear_date < cheque.issue_date:
        raise ValueError(f"تاريخ التحصيل/الصرف ({clear_date}) يسبق تاريخ إصدار الشيك ({cheque.issue_date}).")
    # بند ٣٢: الشيك الوارد المؤجل ليس له إيصال عميل، فالتوزيع الذي عدّله
    # المستخدم في شاشة التحصيل يعيش على خطة الشيك ويُحسب منه في الأعمار.
    # بلا هذا الفحص كان التوزيع يُحفظ في الخطة ويُتجاهل في القيد بلا رسالة.
    #
    # الفحص للتوزيع **الجديد** الذي يرسله المستخدم مع التحصيل وحده: الخطة
    # المحفوظة على الشيك سُدِّدت فعلًا عند الاستلام/الإيداع (قيد ١١٢٠/١١٠٠
    # أو ١١٣٠/١١٠٠)، والتحصيل هنا حركة نقد على ١١٣٠ لا تخصيص جديد — فمقارنة
    # الخطة بالجزء المحصَّل الآن كانت ترفض أي تحصيل جزئي لشيك موزَّع
    # («مجموع التوزيع ١٠٠٠ أكبر من مبلغ الشيك ٤٠٠»)، وهو الحال العادي لكل
    # شيك مخصص على فاتورة. والحد الأعلى للتوزيع الجديد هو المتبقي على
    # الورقة كلها (المبلغ − المحصَّل سابقًا) لا الجزء المحصَّل في هذه الحركة.
    if (
        cheque.kind == Cheque.Kind.RECEIVED
        and allocations_given
        and (cheque.post_dated_receipt_entry_id or under_collection.live_entry(cheque))
        and allocations
    ):
        _validate_plan_rows(
            company=cheque.company,
            kind=cheque.kind,
            customer=cheque.customer,
            supplier=cheque.supplier,
            branch=branch,
            plan=[
                {
                    "invoice_id": _invoice_id(
                        row.get("invoice") if row.get("invoice") is not None else row.get("invoice_id")
                    ),
                    "amount": Decimal(str(row.get("amount") or "0")),
                }
                for row in allocations
            ],
            amount=outstanding,
        )
    if cheque.kind == Cheque.Kind.RECEIVED and (
        cheque.post_dated_receipt_entry_id or under_collection.live_entry(cheque)
    ):
        # بند ٣٢: السداد وقع عند الاستلام (خطة الشيك على الفواتير + قيد
        # 1120/1100)، فلا إيصال عميل جديد عند التحصيل. لكن التوزيع الذي
        # عدّله المستخدم في شاشة التحصيل يُكتب على خطة الشيك — الأعمار
        # تُحسب من الخطة (`_apply_post_dated_settlements`)، فإهماله كان
        # يُبقي التوزيع الافتراضي عند الاستلام ويخالف ما أدخله المستخدم
        # (فاتورة قديمة تظهر مسدَّدة رغم تخصيص ٢٠٠٠ عليها فقط).
        if allocations_given and allocations:
            plan = _plan_rows(allocations)
            _store_plan(cheque, plan, created_by=user)
            primary_id, _ = _plan_primary(plan, cheque.kind, cheque.company)
            if primary_id is not None and primary_id != cheque.related_invoice_id:
                cheque.related_invoice_id = primary_id
                cheque.save(update_fields=["related_invoice_id"])
        allocations = []
        manual_allocations = False
    if cheque.kind == Cheque.Kind.RECEIVED:
        # بند ٣٢: الشيك الوارد المؤجل سُدّدت ذمته عند الاستلام، فتحصيله
        # يقفل «أوراق قبض» وحده: مدين البنك / دائن أوراق قبض — لا إيصال
        # عميل ثانٍ يُدين 1100 مرتين.
        # إعادة تحصيل شيك مؤجل ارتد: قيد استلامه معكوس — يُرحَّل من جديد
        # قبل التحصيل فيبقى الشيك مؤجلًا بدل أن يصير إيصال عميل عادي.
        post_dated.ensure_receipt_entry(cheque, user=user, branch=branch, entry_date=clear_date)
        # الشيك المودع للتحصيل: مدين البنك / دائن 1130 — سطر واحد، بلا
        # إيصال عميل (ذمة العميل سُدّدت عند الإيداع).
        deposited_txn = under_collection.post_clearance(
            cheque,
            user=user,
            treasury_account=account,
            clear_date=clear_date,
            confirm_negative_treasury=confirm_negative_treasury,
            branch=branch,
            amount=portion,
        )
        receipt_interim = (
            None
            if deposited_txn is not None
            else post_dated.post_receipt_clearance(
                cheque,
                user=user,
                treasury_account=account,
                clear_date=clear_date,
                confirm_negative_treasury=confirm_negative_treasury,
                branch=branch,
                amount=portion,
            )
        )
        if deposited_txn is not None:
            cheque.journal_entry = deposited_txn.journal_entry
            receipt = None
        elif receipt_interim is not None:
            cheque.journal_entry = receipt_interim.journal_entry
            receipt = None
        elif cheque.party_type != Cheque.PartyType.CUSTOMER:
            # بند ٢ و٣: شيك المريض/شركة التأمين يقفل ذمة الفاتورة مباشرة —
            # مدين البنك / دائن 1100 (المريض) أو 1120 (التأمين). لا إيصال
            # عميل: الطرف ليس عميلًا في `partners`، وذمة الزيارة تُقرأ من
            # الشيك نفسه (`medical._cheque_settled`).
            from treasury.services import post_treasury_transaction

            party_label = "مريض" if cheque.party_type == Cheque.PartyType.PATIENT else "تأمين"
            medical_txn = post_treasury_transaction(
                company=cheque.company,
                treasury_account=account,
                kind="RECEIPT",
                amount=portion,
                transaction_date=clear_date,
                description=(
                    f"تحصيل شيك {party_label} رقم {cheque.cheque_number} — {cheque.bank_name}"
                    f" — فاتورة زيارة {cheque.medical_invoice_number}"
                ),
                counterpart_account=post_dated.settlement_account(cheque),
                created_by=user,
                branch=branch,
                confirm_negative_treasury=confirm_negative_treasury,
                journal_source_type="cheque_medical",
                journal_source_id=cheque.pk,
            )
            cheque.journal_entry = medical_txn.journal_entry
            receipt = None
        else:
            from retail.services import create_customer_receipt

            receipt = create_customer_receipt(
                company=cheque.company,
                branch=branch,
                customer=cheque.customer,
                treasury_account=account,
                amount=portion,
                receipt_date=clear_date,
                notes=f"تحصيل شيك رقم {cheque.cheque_number} — {cheque.bank_name}",
                allocations=allocations,
                created_by=user,
                confirm_negative_treasury=confirm_negative_treasury,
                manual_allocations=manual_allocations,
                # تحصيل الشيك يخصّص على فواتير: مبلغ أكبر من إجمالي المستحق
                # خطأ تسجيل يُرفض، لا دفعة مقدمة (بخلاف إيصال العميل).
                refuse_above_outstanding=True,
            )
        if receipt is not None:
            cheque.clearance_receipt_id = receipt.pk
            cheque.journal_entry = receipt.treasury_transaction.journal_entry
    else:
        # الشيك المؤجل سُدّد عند الإصدار (مدين 2000 / دائن 2105)، فتحصيله
        # يُقفل الوسيط وحده: مدين 2105 / دائن البنك — لا دفعة مورد ثانية
        # تُدين 2000 مرتين.
        interim_txn = post_dated.post_clearance(
            cheque,
            user=user,
            treasury_account=account,
            clear_date=clear_date,
            confirm_negative_treasury=confirm_negative_treasury,
            branch=branch,
            amount=portion,
        )
        if interim_txn is not None:
            cheque.journal_entry = interim_txn.journal_entry
        else:
            from purchasing.services import create_supplier_payment

            payment = create_supplier_payment(
                company=cheque.company,
                branch=branch,
                supplier=cheque.supplier,
                treasury_account=account,
                payment_date=clear_date,
                amount=portion,
                notes=f"صرف شيك رقم {cheque.cheque_number} — {cheque.bank_name}",
                user=user,
                allocations=allocations,
                confirm_negative_treasury=confirm_negative_treasury,
                manual_allocations=manual_allocations,
            )
            cheque.clearance_payment_id = payment.pk
            cheque.journal_entry = payment.treasury_transaction.journal_entry
    allocated_ids = {
        _invoice_id(row.get("invoice") if row.get("invoice") is not None else row.get("invoice_id"))
        for row in allocations
    }
    if allocations and cheque.related_invoice_id is None:
        # شيك بلا ربط: الرقم يُسجَّل من أول تخصيص للعرض (السلوك القديم).
        first = allocations[0]
        first_id = _invoice_id(first.get("invoice") if first.get("invoice") is not None else first.get("invoice_id"))
        cheque.related_invoice_id = first_id
    elif cheque.related_invoice_id is not None and not cheque.post_dated_issue_payment_id:
        # شيك مربوط: الربط لا يُكتب فوقه. لو لم يقع تخصيص على الفاتورة
        # المربوطة (توزيع مختلف أو جزء بقي على الحساب) يُعلَم التنبيه في
        # الشاشة بدل أن يبقى الرقم يعد بسداد لم يحدث.
        cheque.invoice_link_mismatch = cheque.related_invoice_id not in allocated_ids
    # خطة الشيك تعكس ما نُفِّذ فعلًا بعد التحصيل، فتعرض الشاشة التوزيع
    # الحقيقي لا نية قديمة تغيّرت أثناء التحصيل.
    # الشيك المؤجل نُفِّذت خطته عند الإصدار؛ تحصيله بلا تخصيصات جديدة لا
    # يمحو الخطة (وإلا اختفى توزيع تم فعلًا من الشاشة).
    # الشيك المؤجل الوارد نُفِّذت خطته عند الاستلام، وخطة التحصيل كُتبت في
    # فرع بند ٣٢ أعلاه؛ محوها هنا بخطة فارغة كان يمسح توزيع المستخدم.
    if partial:
        # بند ٤٩: الباقي ما زال مستحقًا — خطته تبقى للباقي بعد خصم ما
        # نُفِّذ الآن، فلا يظهر توزيع صُرف فعلًا على أنه مستحق.
        _consume_plan(cheque, allocations, created_by=user)
    elif allocations or not (
        cheque.post_dated_issue_payment_id
        or cheque.post_dated_receipt_entry_id
        or under_collection.live_entry(cheque) is not None
    ):
        _store_plan(
            cheque,
            [
                {
                    "invoice_id": _invoice_id(
                        row.get("invoice") if row.get("invoice") is not None else row.get("invoice_id")
                    ),
                    "amount": Decimal(str(row.get("amount") or "0")),
                    "amount_fc": row.get("amount_fc"),
                }
                for row in allocations
            ],
            created_by=user,
        )
    # الشيك بلا فرع يُنسب لفرع تحصيله، فالشيكات القديمة تخرج من «بلا فرع»
    # بلا إجراء يدوي، ولا يبقى منها ما يُرحَّل بلا فرع.
    if cheque.branch_id is None:
        cheque.branch = branch
    cheque.treasury_account = account
    # بند ٤٩: المحصَّل تراكميًا يقود الحالة — الجزء يقفل جزئيًا، وإتمام
    # المبلغ يقفل الورقة.
    cheque.collected_amount = already_collected + portion
    if partial:
        cheque.status = Cheque.Status.PARTIAL
    else:
        cheque.status = Cheque.Status.CLEARED
        cheque.reversal_entry = None
        cheque.bounced_at = None
        cheque.bounced_date = None
    cheque.cleared_at = timezone.now()
    # التاريخ التجاري بجانب وقت الإدخال (TRE-10).
    cheque.cleared_date = clear_date
    cheque.save(
        update_fields=[
            "treasury_account",
            "branch",
            "status",
            "collected_amount",
            "cleared_at",
            "cleared_date",
            "bounced_date",
            "journal_entry",
            "reversal_entry",
            "bounced_at",
            "clearance_receipt_id",
            "clearance_payment_id",
            "related_invoice_id",
            "related_invoice_number",
            "invoice_link_mismatch",
        ]
    )
    # بند ٨ (٢): سعر صرف يوم التحصيل للشيك الأجنبي، وفرق الصرف على 4710/5710.
    _post_clearance_fx(
        cheque,
        rate=clearance_rate,
        branch=branch,
        user=user,
        confirm_negative_treasury=confirm_negative_treasury,
    )
    ChequeClearance.objects.create(cheque=cheque, journal_entry=cheque.journal_entry, amount=portion)
    log_action(
        user=user,
        company=cheque.company,
        action="post",
        resource_type="cheque",
        object_id=cheque.pk,
        label=f"شيك {cheque.cheque_number} — {cheque.amount}",
        details={
            "kind": cheque.kind,
            "partner": cheque.partner_name,
            "journal_entry": cheque.journal_entry.number if cheque.journal_entry else None,
            "amount": str(portion),
            "collected_amount": str(cheque.collected_amount),
            "remaining_amount": str(cheque.remaining_amount),
            "partial": partial,
            **(
                {
                    "early_collection": True,
                    "due_date": str(cheque.due_date),
                    "clear_date": str(clear_date),
                    "reason": str(early_collection_reason or "").strip(),
                }
                if early_collection
                else {}
            ),
        },
    )
    return cheque


def has_post_dated_entry_posted(cheque):
    """هل للشيك قيد مؤجل قائم (غير معكوس) — إصدار صادر أو استلام وارد؟

    رابط قيد الاستلام يبقى بعد عكسه (لتعرف إعادة التحصيل أنه مؤجل)،
    فالرابط وحده لا يعني قيدًا قائمًا: الحالة هي الفيصل.
    """
    from accounting.models import JournalEntry

    entry_ids = [
        entry_id for entry_id in (cheque.post_dated_interim_entry_id, cheque.post_dated_receipt_entry_id) if entry_id
    ]
    if (
        entry_ids
        and JournalEntry.objects.filter(pk__in=entry_ids).exclude(status=JournalEntry.Status.REVERSED).exists()
    ):
        return True
    if cheque.post_dated_issue_payment_id:
        from purchasing.models import SupplierPayment

        return SupplierPayment.objects.filter(pk=cheque.post_dated_issue_payment_id).exclude(status="REVERSED").exists()
    return False


def has_posted_financial_effect(cheque):
    """هل للشيك أثر محاسبي قائم من أي مسار — لا الشيك المؤجل وحده؟

    ``has_post_dated_entry_posted`` يفحص قيدَي الشيك المؤجل فقط، فشيك
    رُحّل له أثر آخر (تحصيل/صرف/إيصال) بقي مبلغه وطرفه وتاريخه قابلًا
    للتعديل من الشاشة، والمستند يخالف قيده. هنا تُجمع كل روابط الأثر:
    قيد الشيك نفسه، قيدا المؤجل، وقيود التحصيل — ويُعدّ الأثر قائمًا ما
    دام أحد قيوده غير معكوس.
    """
    from accounting.models import JournalEntry

    entry_ids = [
        cheque.journal_entry_id,
        cheque.post_dated_interim_entry_id,
        cheque.post_dated_receipt_entry_id,
        # قيد الإيداع في «شيكات برسم التحصيل» أثر قائم كذلك: تعديل مبلغ
        # الشيك بعده يترك قيدًا بمبلغ قديم.
        cheque.under_collection_entry_id,
    ]
    entry_ids.extend(cheque.clearances.values_list("journal_entry_id", flat=True))
    entry_ids = [entry_id for entry_id in entry_ids if entry_id]
    if not entry_ids:
        return False
    return JournalEntry.objects.filter(pk__in=entry_ids).exclude(status=JournalEntry.Status.REVERSED).exists()


def has_allocation_plan(cheque):
    """هل على الشيك خطة توزيع على فواتير؟

    الخطة التزام مبني على مبلغ الشيك: تعديل المبلغ بعد توزيعه يترك
    فواتير مخصَّصة بمبلغ لا يخص الشيك الذي يغطيها — حتى لو لم يُرحَّل
    قيد بعد. القرار (٢٥ كانون الأول): الشيك الموزَّع يُقفل مبلغه وطرفه
    وتاريخه، والتعديل بعكس التوزيع ثم إعادة التوزيع أو بشيك جديد.
    """
    return cheque.allocations.exists()


def assert_amount_edit_allowed(cheque, new_amount):
    """بند 40 + جديد2: منع تعديل مبلغ شيك مؤجل رُحّل قيده — صادرًا أو واردًا.

    قيد الإصدار (مدين 2000 / دائن 2105) وقيد الاستلام (مدين أوراق قبض /
    دائن 1100) كُتبا بمبلغ الشيك وقت الترحيل، وتحصيله يُقفل الوسيط/أوراق
    القبض بمبلغ الشيك الحالي. تعديل المبلغ بعد الترحيل يترك فرقًا دائمًا
    (10,000 مرحّلة ثم 12,000 عند التحصيل = 2,000 للأبد) ولا يُحرّك ذمة
    الطرف. التصحيح المسموح: عكس الإصدار/الاستلام ثم شيك جديد.
    """
    if new_amount is None or _money(new_amount, label="مبلغ الشيك") == cheque.amount:
        return
    if has_allocation_plan(cheque):
        raise ValueError(
            "الشيك موزَّع على فواتير — لا يمكن تعديل مبلغه قبل عكس توزيعه. "
            "احذف التوزيع (أو اعكسه) ثم عدّل المبلغ وأعد التوزيع، أو سجّل شيكًا جديدًا."
        )
    if has_post_dated_entry_posted(cheque):
        raise ValueError(
            "الشيك المؤجل رُحّل قيده بمبلغ "
            f"{cheque.amount} — لا يمكن تعديل مبلغه بعد الترحيل، وإلا بقي فرق دائم في 2105/أوراق القبض. "
            "اعكس الإصدار/الاستلام (ألغِ الشيك أو اعكس ارتداده) ثم سجّل شيكًا جديدًا بالمبلغ الصحيح."
        )
    # أي أثر آخر (تحصيل/صرف/إيصال) يقفل المبلغ كذلك: مستند بمبلغ وقيد
    # بمبلغ آخر يترك فرقًا دائمًا في ذمة الطرف لا يظهر في أي تقرير.
    if has_posted_financial_effect(cheque):
        raise ValueError(
            f"الشيك رُحّل له أثر محاسبي بمبلغ {cheque.amount} — لا يمكن تعديل مبلغه بعد الترحيل. "
            "اعكس الأثر (تحصيل/صرف/إيصال) ثم سجّل شيكًا جديدًا بالمبلغ الصحيح."
        )


def assert_post_dated_terms_edit_allowed(cheque, *, field_label, plan_lock=False):
    """جديد2: منع تعديل طرف/استحقاق/بنك شيك مؤجل رُحّل قيده.

    تغيير المورّد/العميل بعد قيد الإصدار/الاستلام يترك الطرف القديم
    مسددًا/مخصومًا والجديد قائمًا بلا قيد، وتغيير الاستحقاق/البنك يفصل
    الشيك عن قيد وسيطه وتاريخه. التصحيح: عكس القيد ثم شيك جديد.
    """
    if plan_lock and has_allocation_plan(cheque):
        raise ValueError(
            f"الشيك موزَّع على فواتير — لا يمكن تعديل {field_label} قبل عكس توزيعه. "
            "احذف التوزيع (أو اعكسه) ثم عدّل وأعد التوزيع، أو سجّل شيكًا جديدًا."
        )
    if has_post_dated_entry_posted(cheque):
        raise ValueError(
            f"الشيك المؤجل رُحّل قيده بالفعل — لا يمكن تعديل {field_label} بعد الترحيل، "
            "وإلا انفصل الشيك عن قيده وذمة طرفه. اعكس الإصدار/الاستلام ثم سجّل شيكًا جديدًا."
        )
    if has_posted_financial_effect(cheque):
        raise ValueError(
            f"الشيك رُحّل له أثر محاسبي بالفعل — لا يمكن تعديل {field_label} بعد الترحيل، "
            "وإلا انفصل الشيك عن قيده وذمة طرفه. اعكس الأثر ثم سجّل شيكًا جديدًا."
        )


@transaction.atomic
def bounce_cheque(cheque, *, user=None, active_branch=None, reason="", bounce_date=None):
    """ارتداد شيك.

    - لم يُحصَّل بعد (بانتظار/مستحق): يُعلَّم مرتدًا بلا أي قيد.
    - محصَّل بالفعل: يُعكَس مستند التحصيل/الصرف من مساره المخصص
      (reverse_customer_receipt / reverse_supplier_payment): قيد العكس
      يلغي القيد ويردّ رصيد الخزينة التشغيلي، والإيصال/الدفعة يبقى
      محفوظًا بحالة REVERSED وتخصيصاته، فتعود ذمة العميل/المورّد
      وأرصدة الفواتير وأعمارها كما كانت. الحذف المباشر للمستند كان
      يمحو التخصيصات بلا أثر ويترك حركة الخزينة بلا مستند يشرحها.
    الشيك + سجل التدقيق يحفظان الأثر — الارتداد لا يشطب دينًا بصمت.
    """
    # قفل صف الشيك وإعادة قراءته قبل فحص الحالة (نمط clear_cheque):
    # ارتداد متزامن مع تحصيل/ارتداد آخر يتسلسل ويرى الحالة الجديدة.
    Cheque.objects.select_for_update().get(pk=cheque.pk)
    cheque.refresh_from_db()
    _assert_cheque_in_scope(cheque, active_branch)
    # الارتداد إجراء مالي يغيّر مصير ورقة الدفع: يُسجَّل بسبب مكتوب وتاريخ
    # عمل (كانا يُسجَّلان بزر واحد بلا تبرير ولا تاريخ يختاره المستخدم).
    # الإلزام عند حد الواجهة (ChequeActionSerializer) — الخدمة تسجّل ما
    # يُمرَّر وتقبل النداء البرمجي بلا سبب (اختبارات/سكربتات قديمة).
    reason = (reason or "").strip()
    if bounce_date is None:
        bounce_date = clock_today()
    elif isinstance(bounce_date, str):
        from django.utils.dateparse import parse_date

        bounce_date = parse_date(bounce_date)
        if bounce_date is None:
            raise ValueError("تاريخ الارتداد غير صحيح.")
    # بند 30: تاريخ الإجراء يحكم قيد العكس، فلا يُقبل تاريخ مستقبلي (ارتداد
    # لم يقع بعد) ولا تاريخ يسبق إصدار الشيك نفسه (حدث قبل وجود الورقة).
    today = clock_today()
    if bounce_date > today:
        raise ValueError(f"تاريخ الارتداد {bounce_date} في المستقبل — سجّل الارتداد بتاريخ حدوثه.")
    if cheque.issue_date is not None and bounce_date < cheque.issue_date:
        raise ValueError(f"تاريخ الارتداد {bounce_date} يسبق تاريخ إصدار الشيك {cheque.issue_date}.")
    # شيكات-٣ / fix3-3: الارتداد لا يسبق التحصيل/الإيداع — تحصيل
    # ٢٠/٦ وارتداد ١٥/٦ كان مقبولًا فيقع قيد العكس قبل قيد الأصل
    # ويقلب أعمار الفترة. بلا cleared_date يُقرأ تاريخ قيد التحصيل.
    cleared_on = cheque.cleared_date or (
        cheque.journal_entry.entry_date if cheque.status == Cheque.Status.CLEARED and cheque.journal_entry_id else None
    )
    if cleared_on is not None and bounce_date < cleared_on:
        raise ValueError(
            f"تاريخ الارتداد {bounce_date} يسبق تاريخ تحصيل/صرف الشيك {cleared_on} — الارتداد يقع بعد التحصيل لا قبله."
        )
    if cheque.deposit_date is not None and bounce_date < cheque.deposit_date:
        raise ValueError(f"تاريخ الارتداد {bounce_date} يسبق تاريخ إيداع الشيك {cheque.deposit_date}.")
    if cheque.status in (
        Cheque.Status.PENDING,
        Cheque.Status.UNDER_COLLECTION,
        Cheque.Status.DUE,
    ):
        # بند 39: الشيك الصادر المؤجل رُحّل قيد إصداره (مدين 2000 / دائن
        # 2105). ارتداده قبل الصرف كان يُعلّمه مرتدًا ويترك قيد الإصدار
        # قائمًا، فيبقى 2000 مدينًا و2105 دائنًا على التزام سُدِّد مرتين
        # عند الاستبدال. محو أثر الإصدار هنا كالإلغاء تمامًا.
        # الشيك المودع: قيد «شيكات برسم التحصيل» يُعكس فيرجع الشيك وذمته.
        if under_collection.live_entry(cheque) is not None:
            under_collection.reverse_deposit(cheque, user=user, entry_date=bounce_date)
        if (
            cheque.post_dated_issue_payment_id
            or cheque.post_dated_receipt_entry_id
            or cheque.post_dated_interim_entry_id
        ):
            post_dated.undo_issue(cheque, user=user, entry_date=bounce_date)
        cheque.status = Cheque.Status.BOUNCED
        cheque.bounced_at = timezone.now()
        cheque.bounced_date = bounce_date
        cheque.bounce_reason = reason[:255]
        cheque.action_date = bounce_date
        # بند ٤٩: الورقة ارتدت فلا تحصيل قائمًا عليها — إعادة تحصيلها بعد
        # الارتداد تبدأ من الصفر لا من «محصَّل بالكامل».
        cheque.collected_amount = ZERO
        cheque.save(
            update_fields=[
                "status",
                "bounced_at",
                "bounced_date",
                "bounce_reason",
                "action_date",
                "collected_amount",
            ]
        )
        log_action(
            user=user,
            company=cheque.company,
            action="reverse",
            resource_type="cheque",
            object_id=cheque.pk,
            label=f"شيك {cheque.cheque_number} — {cheque.amount}",
            details={"kind": cheque.kind, "cleared": False, "reason": reason, "action_date": str(bounce_date)},
        )
        return cheque
    # بند ٤٩: الجزئي له قيود تحصيل قائمة — عكسها أولًا بسبب مكتوب ثم
    # يُسجَّل الارتداد، وإلا بقي جزء محصَّل على ورقة ارتدت.
    if cheque.status == Cheque.Status.PARTIAL:
        raise ValueError(
            "الشيك محصَّل جزئيًا — اعكس التحصيل الجزئي أولًا (بسبب مكتوب) ثم سجّل الارتداد، "
            "حتى لا يبقى جزء محصَّل على ورقة ارتدت."
        )
    if cheque.status == Cheque.Status.STOPPED:
        raise ValueError("الشيك موقوف الصرف ولم يُقدَّم — ألغِ الإيقاف ثم سجّل ما يقع عليه (ارتداد أو إلغاء).")
    if cheque.status != Cheque.Status.CLEARED:
        raise ValueError(f"لا يمكن ارتداد شيك حالته {cheque.get_status_display()}.")
    entry = cheque.journal_entry
    if entry is None:
        raise ValueError("الشيك المحصَّل بلا قيد تحصيل — راجع سجل التدقيق.")
    # الخروج من CLEARED قبل عكس الدفعة: حارس reverse_supplier_payment
    # يرفض عكس دفعة «صرف شيك محصَّل» ويوجّه إلى ارتداد الشيك — وهو ما
    # نفعله هنا. الفشل بعدها يتراجع بالمعاملة كاملة.
    cheque.status = Cheque.Status.BOUNCED
    cheque.bounced_at = timezone.now()
    cheque.bounced_date = bounce_date
    cheque.bounce_reason = reason[:255]
    cheque.action_date = bounce_date
    # الارتداد يعكس مستند التحصيل فتخرج التخصيصات من الحساب — تنبيه
    # عدم التطابق لم يبقَ له معنى.
    cheque.invoice_link_mismatch = None
    # بند ٤٩: عكس التحصيل بالارتداد يمحو أثر التحصيل — لا يبقى مبلغ محصَّل.
    cheque.collected_amount = ZERO
    cheque.save(
        update_fields=[
            "status",
            "bounced_at",
            "bounced_date",
            "bounce_reason",
            "action_date",
            "invoice_link_mismatch",
            "collected_amount",
        ]
    )
    # عكس المستند من مساره المخصص — لا reverse_journal + delete يدويًا:
    # العكس عبر المستند يردّ رصيد الخزينة (reverse_journal داخل المسار)
    # ويحفظ التخصيصات، فتعود أرصدة الفواتير والذمم كما كانت.
    reversal = None
    # فرق الصرف المرحّل مع التحصيل يُعكس أولًا، وإلا بقي البنك ناقصًا/زائدًا
    # بعد ارتداد الشيك.
    _reverse_clearance_fx(cheque, user=user)
    if cheque.kind == Cheque.Kind.RECEIVED and cheque.clearance_receipt_id:
        from retail.models import CustomerReceipt
        from retail.services import reverse_customer_receipt

        receipt = CustomerReceipt.objects.filter(pk=cheque.clearance_receipt_id, company=cheque.company).first()
        if receipt is None:
            raise ValueError("إيصال التحصيل المرتبط بالشيك غير موجود — راجع سجل التدقيق.")
        # مسار الشيك: ارتداد الشيك يعكس إيصال تحصيله — نفس استثناء مسار
        # الشيك في الطرف الآخر (الدفعة تحت، سطر ١٧٨٤). بدونه صار كل ارتداد
        # يرفضه حارس شاشة الإيصالات.
        reversal = reverse_customer_receipt(
            receipt, created_by=user, entry_date=bounce_date, allow_cheque_clearance=True
        ).reversal_entry
    elif cheque.kind == Cheque.Kind.ISSUED and cheque.clearance_payment_id:
        from purchasing.models import SupplierPayment
        from purchasing.services import reverse_supplier_payment

        payment = SupplierPayment.objects.filter(pk=cheque.clearance_payment_id, company=cheque.company).first()
        if payment is None:
            raise ValueError("دفعة المورّد المرتبطة بالشيك غير موجودة — راجع سجل التدقيق.")
        reversal = reverse_supplier_payment(
            payment, user=user, entry_date=bounce_date, allow_cheque_clearance=True
        ).reversal_entry
    else:
        # شيك محصَّل قديم بلا معرّف المستند (قبل ربط الشيك بالمستند):
        # العكس على القيد وحده، والمستند غير معروف فلا يُمسّ. هذا ارتداد
        # فعلًا، فيُعلَم العكس بذلك ليكتب حالة الشيك.
        reversal = reverse_journal(entry, created_by=user, entry_date=bounce_date, _cheque_bounce_reversal=True)
    if reversal is None:
        raise ValueError("تعذّر عكس مستند الشيك — راجع سجل التدقيق.")
    # الشيك المؤجل: عكس التصفية وحده يترك 2105 دائنًا بقيد الإصدار،
    # فمحو أثر الإصدار واجب — وإلا بقيت ذمة المورد مسدَّدة على شيك ارتد.
    # الشيك المودع: عكس التحصيل أعاد 1130، فقيد الإيداع يُعكس أيضًا وإلا
    # بقيت الورقة في «شيكات برسم التحصيل» وهي عادت للدرج مرتدة.
    if under_collection.live_entry(cheque) is not None:
        under_collection.reverse_deposit(cheque, user=user, entry_date=bounce_date)
    if cheque.post_dated_issue_payment_id or cheque.post_dated_receipt_entry_id or cheque.post_dated_interim_entry_id:
        post_dated.undo_issue(cheque, user=user, entry_date=bounce_date)
    cheque.reversal_entry = reversal
    cheque.save(update_fields=["reversal_entry"])
    log_action(
        user=user,
        company=cheque.company,
        action="reverse",
        resource_type="cheque",
        object_id=cheque.pk,
        label=f"شيك {cheque.cheque_number} — {cheque.amount}",
        details={
            "kind": cheque.kind,
            "cleared": True,
            "reason": reason,
            "action_date": str(bounce_date),
            "reversed_entry": entry.number,
            "reversal_entry": reversal.number,
        },
    )
    return cheque


@transaction.atomic
def reverse_bounce(cheque, *, user=None, active_branch=None, reason="", action_date=None):
    """عكس ارتداد شيك محصَّل: يعيد الشيك «محصَّلًا» وأثره المحاسبي كما كان.

    الارتداد يعكس مستند التحصيل/الصرف **ويمحو أثر الإصدار المؤجل**
    (`post_dated.undo_issue`)، فالشيك يبقى مرتدًّا ما لم يُعَد ترحيل ذلك
    الأثر. عكس قيد العكس وحده كان يرجّع الشيك «محصَّلًا» والمورّد غير
    مسدَّد: ورقة تقول سُدّدت ودفاتر تقول لم تُسدد.

    الخطوات: (١) عكس قيد العكس فيعود قيد التحصيل/الصرف فعّالًا، (٢) إعادة
    ترحيل الإصدار/الاستلام المؤجل — وكلاهما idempotent: `post_issue`
    و`ensure_receipt_entry` يعيدان الموجود بلا تكرار.
    """
    Cheque.objects.select_for_update().get(pk=cheque.pk)
    cheque.refresh_from_db()
    _assert_cheque_in_scope(cheque, active_branch)
    reason = (reason or "").strip()
    if cheque.status != Cheque.Status.BOUNCED:
        raise ValueError(f"لا يمكن عكس ارتداد شيك حالته {cheque.get_status_display()}.")
    if cheque.reversal_entry_id is None:
        raise ValueError("الشيك المرتد بلا قيد عكس (ارتد قبل التحصيل) — لا أثر محاسبي يُعاد.")
    if action_date is None:
        action_date = clock_today()
    elif isinstance(action_date, str):
        from django.utils.dateparse import parse_date

        action_date = parse_date(action_date)
        if action_date is None:
            raise ValueError("تاريخ عكس الارتداد غير صحيح.")
    if action_date > clock_today():
        raise ValueError(f"تاريخ عكس الارتداد {action_date} في المستقبل.")
    entry = JournalEntry.objects.filter(pk=cheque.reversal_entry_id, company=cheque.company).first()
    if entry is None:
        raise ValueError("قيد عكس الارتداد غير موجود — راجع سجل التدقيق.")
    # (١) قيد التحصيل/الصرف الأصلي يعود فعّالًا.
    reverse_journal(entry, created_by=user, entry_date=action_date)
    # (٢) أثر الإصدار/الاستلام المؤجل يُرحَّل من جديد (بلا تكرار).
    if cheque.kind == Cheque.Kind.RECEIVED:
        post_dated.ensure_receipt_entry(cheque, user=user, branch=cheque.branch, entry_date=action_date)
    else:
        # بتاريخ الإجراء لا بتاريخ الإصدار الأصلي: إعادة الترحيل بعد عكس
        # الارتداد كانت تقع بتاريخ الإصدار، فقد تفشل إن كانت فترته مقفلة
        # (بخلاف فرع الشيك الوارد الذي يمرّر entry_date أصلًا).
        #
        # force=True: العكس يعيد أثرًا أُزيل فعلًا بـundo_issue، وقد يكون
        # الشيك استحق فعلًا (الارتداد يقع بعد التحصيل عند الاستحقاق)،
        # فـis_post_dated_issued صارت False وكان post_issue يخرج بلا ترحيل:
        # الشيك يعود «محصَّلًا» والمورّد غير مسدَّد — ورقة تقول سُدّدت
        # والدفاتر تقول لم تُسدد.
        post_dated.post_issue(cheque, user=user, branch=cheque.branch, entry_date=action_date, force=True)
    cheque.status = Cheque.Status.CLEARED
    cheque.bounced_at = None
    cheque.bounced_date = None
    cheque.bounce_reason = ""
    cheque.action_date = action_date
    cheque.reversal_entry = None
    # بند ٤٩: الشيك عاد محصَّلًا بكامل قيمته.
    cheque.collected_amount = cheque.amount
    cheque.save(
        update_fields=[
            "status",
            "bounced_at",
            "bounced_date",
            "bounce_reason",
            "action_date",
            "reversal_entry",
            "collected_amount",
        ]
    )
    log_action(
        user=user,
        company=cheque.company,
        action="reverse",
        resource_type="cheque",
        object_id=cheque.pk,
        label=f"شيك {cheque.cheque_number} — {cheque.amount}",
        details={
            "kind": cheque.kind,
            "event": "reverse_bounce",
            "reason": reason,
            "action_date": str(action_date),
            "reversed_bounce_entry": entry.number,
        },
    )
    return cheque


def _live_clearances(cheque):
    """تحصيلات الشيك السارية (غير المعكوسة)، من الأحدث إلى الأقدم.

    `ChequeClearance` سجل دائم لكل تحصيل وقع (يقرأه التقرير التاريخي
    `_cheque_open_at`)، فصفوف التحصيلات المعكوسة تبقى فيه بعد عكسها. ترتيب
    الصفوف وحدها كان يجعل العكس التالي يقرأ التحصيل المعكوس نفسه، فيردّ
    جزءًا وهميًا ويعكس مستندًا معكوسًا.
    """
    live = []
    for clearance in cheque.clearances.select_related("journal_entry").order_by("-journal_entry__entry_date", "-id"):
        entry = clearance.journal_entry
        if entry is None:
            continue
        if entry.status == JournalEntry.Status.REVERSED or entry.reversals.exists():
            continue
        live.append(clearance)
    return live


def _clearance_document_ids(cheque, clearance):
    """(إيصال العميل، دفعة المورّد) اللذان رحّلا قيد تحصيلٍ بعينه.

    المستند لا يُخزَّن على صف التحصيل، فيُستدل عليه من قيده: الإيصال/الدفعة
    يملكان حركة خزينة تحمل قيد التحصيل نفسه.
    """
    entry = clearance.journal_entry
    if entry is None:
        return None, None
    from purchasing.models import SupplierPayment
    from retail.models import CustomerReceipt

    receipt_id = (
        CustomerReceipt.objects.filter(company=cheque.company, treasury_transaction__journal_entry=entry)
        .values_list("pk", flat=True)
        .first()
    )
    payment_id = (
        SupplierPayment.objects.filter(company=cheque.company, treasury_transaction__journal_entry=entry)
        .values_list("pk", flat=True)
        .first()
    )
    return receipt_id, payment_id


@transaction.atomic
def reverse_cheque_clearance(
    cheque,
    *,
    user=None,
    active_branch=None,
    reason="",
    restore_status=None,
    action_date=None,
    clearance=None,
):
    """عكس تحصيل/صرف شيك محصَّل لتصحيح خطأ — بلا تسجيل ارتداد.

    الشيك المحصَّل كان الطريق الوحيد لعكسه هو الارتداد، فيُسجَّل مرتدًا وهو
    لم يرتد ويتلوث تقرير المرتدّات. هذا المسار يعكس مستند التحصيل/الصرف
    ويُرجع الشيك لحالته السابقة (انتظار الاستحقاق أو ملغى) بلا أي أثر ارتداد:
    لا ``bounced_at`` ولا ``bounce_reason``.

    - السبب إلزامي: العكس يحرّك خزينة وذممًا وأعمارًا، فيُسجَّل في التدقيق.
    - العكس يمر على مستند التحصيل/الصرف المخصص (reverse_customer_receipt /
      reverse_supplier_payment) فيرجع القيد والخزينة والتخصيصات والفواتير
      وأعمارها كما كانت، ويبقى المستند محفوظًا بحالة REVERSED.
    - الحالة بعدها: ``restore_status`` (PENDING/DUE/CANCELLED)؛ وإن لم تُمرَّر
      تُحسب من تاريخ الاستحقاق.

    ``clearance``: صف `ChequeClearance` بعينه أو معرّفه — يُعكس هو وحده بدل
    آخر تحصيل سارٍ. بلا تمريره يبقى السلوك القديم (آخر تحصيل سارٍ، أي سلسلة
    عكس من الآخر إلى الأول). تمريره يجعل عكس أي جزء صحيحًا في أي ترتيب:
    الشيك يُعاد حسابه من التحصيلات السارية الباقية، لا بطرح جزء.
    """
    Cheque.objects.select_for_update().get(pk=cheque.pk)
    cheque.refresh_from_db()
    _assert_cheque_in_scope(cheque, active_branch)
    reason = (reason or "").strip()
    if not reason:
        raise ValueError("سبب عكس التحصيل مطلوب — يُسجَّل في سجل التدقيق.")
    if cheque.status not in (Cheque.Status.CLEARED, Cheque.Status.PARTIAL):
        raise ValueError(f"لا يمكن عكس تحصيل شيك حالته {cheque.get_status_display()} — العكس للشيك المحصَّل فقط.")
    entry = cheque.journal_entry
    if entry is None:
        raise ValueError("الشيك المحصَّل بلا قيد تحصيل — راجع سجل التدقيق.")
    restore = (restore_status or "").strip().upper()
    allowed = (
        "",
        Cheque.Status.PENDING,
        Cheque.Status.DUE,
        Cheque.Status.CANCELLED,
        Cheque.Status.UNDER_COLLECTION,
    )
    if restore not in allowed:
        raise ValueError("الحالة بعد عكس التحصيل يجب أن تكون PENDING أو DUE أو CANCELLED.")
    if not restore:
        restore = (
            Cheque.Status.DUE
            if cheque.due_date is not None and cheque.due_date <= clock_today()
            else Cheque.Status.PENDING
        )
    # الشيك المودع يعود «مودعًا للتحصيل» لا منتظرًا: الورقة ما زالت في البنك
    # وقيد الإيداع قائم — إرجاعه «بانتظار» يجعل شيكًا مودعًا يبدو في الدرج.
    if under_collection.live_entry(cheque) is not None and restore in (Cheque.Status.PENDING, Cheque.Status.DUE):
        restore = Cheque.Status.UNDER_COLLECTION
    # بند ٤٩: عكس الجزء الأخير وحده — تحصيلات سابقة صحيحة لا تُمحى.
    # العكس التالي يأخذ آخر تحصيل **سارٍ**، لا آخر صف في السجل (المعكوس يبقى
    # صفًا دائمًا للتقارير التاريخية).
    live_clearances = _live_clearances(cheque)
    target_clearance = live_clearances[0] if live_clearances else None
    if clearance not in (None, ""):
        requested_id = clearance.pk if isinstance(clearance, ChequeClearance) else int(clearance)
        target_clearance = next((row for row in live_clearances if row.pk == requested_id), None)
        if target_clearance is None:
            raise ValueError(
                "التحصيل المطلوب عكسه غير سارٍ على هذا الشيك — إما عُكس من قبل أو لا يخصّه. "
                "اختر تحصيلًا من تحصيلات الشيك السارية."
            )
    remaining_live = [row for row in live_clearances if target_clearance is None or row.pk != target_clearance.pk]
    previous_clearance = remaining_live[0] if remaining_live else None
    portion = (
        Decimal(target_clearance.amount)
        if target_clearance is not None and target_clearance.amount
        else Decimal(cheque.amount)
    )
    remaining_after = Decimal(cheque.collected_amount or 0) - portion
    # قيد العكس هو قيد التحصيل المطلوب نفسه — لا القيد الساري على الشيك.
    if target_clearance is not None and target_clearance.journal_entry_id != entry.pk:
        entry = target_clearance.journal_entry
        if entry is None:
            raise ValueError("التحصيل المطلوب عكسه بلا قيد — راجع سجل التدقيق.")
    if remaining_after > 0 and restore == Cheque.Status.CANCELLED:
        raise ValueError("لا يمكن إلغاء شيك عليه تحصيل جزئي — اعكس بقية التحصيلات أولًا.")
    if action_date is None:
        action_date = clock_today()
    elif isinstance(action_date, str):
        from django.utils.dateparse import parse_date

        action_date = parse_date(action_date)
        if action_date is None:
            raise ValueError("تاريخ عكس التحصيل غير صحيح.")
    # إلغاء شيك مودع بعد عكس تحصيله: قيد الإيداع يُعكس مع الإلغاء.
    if restore == Cheque.Status.CANCELLED and under_collection.live_entry(cheque) is not None:
        under_collection.reverse_deposit(cheque, user=user, entry_date=action_date)
    # الخروج من CLEARED قبل عكس المستند: حارس reverse_supplier_payment يرفض
    # عكس دفعة «صرف شيك محصَّل». الفشل بعدها يتراجع بالمعاملة كاملة.
    # المستند الرئيسي على الشيك (إيصال العميل/دفعة المورّد) يعود إلى مستند
    # التحصيل السابق الساري مع العكس الجزئي: بقاؤه على المستند المعكوس كان
    # يجعل العكس التالي يعكس الإيصال المعكوس نفسه (خطأ «معكوس بالفعل») أو
    # يردّ مبلغًا من مستند غير مستنده. ومع العكس الكامل لا يبقى تحصيل سارٍ،
    # فيُفرَّغ الحقلان.
    new_receipt_id = None
    new_payment_id = None
    if remaining_after > 0:
        cheque.status = Cheque.Status.PARTIAL
        if previous_clearance is not None:
            new_receipt_id, new_payment_id = _clearance_document_ids(cheque, previous_clearance)
        cheque.cleared_date = previous_clearance.journal_entry.entry_date if previous_clearance is not None else None
        cheque.cleared_at = timezone.now()
    else:
        cheque.status = restore
        cheque.cleared_at = None
        cheque.cleared_date = None
    cheque.action_date = action_date
    cheque.invoice_link_mismatch = None
    if restore == Cheque.Status.CANCELLED:
        cheque.cancel_reason = reason[:255]
    cheque.save(
        update_fields=[
            "status",
            "collected_amount",
            "cleared_at",
            "cleared_date",
            "action_date",
            "cancel_reason",
            "invoice_link_mismatch",
        ]
    )
    reversal = None
    # فرق الصرف المرحّل مع التحصيل يُعكس معه: البنك يرجع لرصيده قبل الفرق.
    # لا يُعكس إلا حين لا يبقى تحصيل سارٍ: الفرق يخص الورقة كلها لا جزءًا.
    if not remaining_live:
        _reverse_clearance_fx(cheque, user=user)
    # مستند التحصيل المعكوس هو مستند التحصيل المطلوب نفسه، لا آخر مستند محفوظ
    # على الشيك: عكس جزء أقدم كان يعكس آخر دفعة ويترك المطلوب قائمًا.
    target_receipt_id, target_payment_id = (
        _clearance_document_ids(cheque, target_clearance) if target_clearance is not None else (None, None)
    )
    if cheque.kind == Cheque.Kind.RECEIVED and (target_receipt_id or cheque.clearance_receipt_id):
        from retail.models import CustomerReceipt
        from retail.services import reverse_customer_receipt

        receipt = CustomerReceipt.objects.filter(
            pk=target_receipt_id or cheque.clearance_receipt_id, company=cheque.company
        ).first()
        if receipt is None:
            raise ValueError("إيصال التحصيل المرتبط بالشيك غير موجود — راجع سجل التدقيق.")
        reversal = reverse_customer_receipt(
            receipt, created_by=user, entry_date=action_date, allow_cheque_clearance=True
        ).reversal_entry
    elif cheque.kind == Cheque.Kind.ISSUED and (target_payment_id or cheque.clearance_payment_id):
        from purchasing.models import SupplierPayment
        from purchasing.services import reverse_supplier_payment

        payment = SupplierPayment.objects.filter(
            pk=target_payment_id or cheque.clearance_payment_id, company=cheque.company
        ).first()
        if payment is None:
            raise ValueError("دفعة المورّد المرتبطة بالشيك غير موجودة — راجع سجل التدقيق.")
        reversal = reverse_supplier_payment(
            payment, user=user, entry_date=action_date, allow_cheque_clearance=True
        ).reversal_entry
    else:
        # شيك محصَّل قديم بلا معرّف المستند: العكس على القيد وحده.
        reversal = reverse_journal(entry, created_by=user, entry_date=action_date)
    if reversal is None:
        raise ValueError("تعذّر عكس مستند الشيك — راجع سجل التدقيق.")
    # تصحيح تحصيل شيك مؤجل: يُردّ أثر الإصدار كذلك، وإلا بقيت ذمة المورد
    # مسدَّدة و2105 دائنًا على شيك عاد لحالة ما قبل التحصيل.
    # بند ٣٢: الشيك الوارد المؤجل العائد لدرج الانتظار يحتفظ بقيد استلامه —
    # عكسه كان يمحو «أوراق قبض» ويردّ ذمة العميل وهي لم تعد قائمة.
    # الإلغاء وحده (والشيك الصادر) يمحو أثر الإصدار/الاستلام.
    if remaining_after <= 0 and (restore == Cheque.Status.CANCELLED or cheque.kind == Cheque.Kind.ISSUED):
        if (
            cheque.post_dated_issue_payment_id
            or cheque.post_dated_receipt_entry_id
            or cheque.post_dated_interim_entry_id
        ):
            post_dated.undo_issue(cheque, user=user, entry_date=action_date)
    # العكس العام لم يعد يلمس حالة الشيك (cheque_bounce=False)، فلم يبقَ
    # إلا ربط قيد العكس؛ الحالة المطلوبة كُتبت قبل العكس.
    cheque.refresh_from_db()
    # بند ٤٩: الباقي بعد العكس. الجزئي يبقى مفتوحًا على آخر قيد سارٍ.
    cheque.collected_amount = remaining_after if remaining_after > 0 else Decimal("0")
    if remaining_after > 0 and previous_clearance is not None:
        cheque.journal_entry = previous_clearance.journal_entry
    cheque.reversal_entry = reversal
    # المستند الرئيسي يُكتب بعد عكس مستند التحصيل الأخير لا قبله: العكس نفسه
    # يقرأ `clearance_receipt_id`/`clearance_payment_id` ليعكس المستند المعني.
    cheque.clearance_receipt_id = new_receipt_id
    cheque.clearance_payment_id = new_payment_id
    cheque.save(
        update_fields=[
            "reversal_entry",
            "collected_amount",
            "journal_entry",
            "clearance_receipt_id",
            "clearance_payment_id",
        ]
    )
    log_action(
        user=user,
        company=cheque.company,
        action="reverse",
        resource_type="cheque",
        object_id=cheque.pk,
        label=f"شيك {cheque.cheque_number} — {cheque.amount}",
        details={
            "kind": cheque.kind,
            "cleared": True,
            "reason": reason,
            "action_date": str(action_date),
            "reversed_entry": entry.number,
            "reversal_entry": reversal.number,
            "restore_status": restore,
            "bounced": False,
        },
    )
    return cheque


@transaction.atomic
def cancel_cheque(cheque, *, user=None, active_branch=None, reason="", cancel_date=None):
    """إلغاء شيك بانتظار الاستحقاق أو مستحق — بلا أي قيد."""
    # قفل صف الشيك وإعادة قراءته قبل فحص الحالة (نمط clear_cheque).
    Cheque.objects.select_for_update().get(pk=cheque.pk)
    cheque.refresh_from_db()
    _assert_cheque_in_scope(cheque, active_branch)
    # الشيك المودع ليس حرًا في الإلغاء: الورقة في البنك. إلغاؤه مباشرة
    # كان يترك الشيك عند البنك والدفاتر تقول ملغى، وبلا تاريخ سحب.
    # يُرجع الإيداع أولًا (revert_cheque_action) فيرجع PENDING ويُمسح
    # تاريخ الإيداع، ثم يُلغى.
    if cheque.status == Cheque.Status.UNDER_COLLECTION:
        raise ValueError(
            "الشيك مودع في البنك — ارجع الإيداع أولًا (عكس الإيداع) ثم ألغِه، حتى لا يبقى الشيك عند البنك والدفاتر تلغيه."
        )
    # الشيك المرتد الذي خُصمت رسومه لا يُلغى قبل عكس الرسوم: الإلغاء يترك
    # مصروفًا مرحّلًا بلا مستند يبرره (TRE-6).
    if cheque.status == Cheque.Status.BOUNCED:
        fee_txn = (
            TreasuryTransaction.objects.filter(
                company=cheque.company,
                journal_entry__source_type="cheque_bounce_fee",
                journal_entry__source_id=str(cheque.pk),
                journal_entry__status=JournalEntry.Status.POSTED,
            )
            .select_related("journal_entry")
            .first()
        )
        if fee_txn is not None:
            raise ValueError(
                "رسوم الارتداد متخصومة على هذا الشيك (الحركة "
                f"{fee_txn.pk}) — اعكس رسوم الارتداد الأول ثم ألغِ الشيك، وإلا بقي مصروف بلا مستند."
            )
    # الشيك المرتد يُلغى أيضًا: ورقة ارتدت ولن تُستخدم تُغلق بدل أن تبقى
    # مرتدة بلا نهاية. المصفّى لا يُلغى (قيده قائم) — يُعكس أولًا.
    if cheque.status == Cheque.Status.PARTIAL:
        raise ValueError("الشيك محصَّل جزئيًا — اعكس التحصيل الجزئي أولًا ثم ألغِه، حتى لا يبقى نقد دخل بلا مستند.")
    if cheque.status not in (
        Cheque.Status.PENDING,
        Cheque.Status.DUE,
        Cheque.Status.BOUNCED,
        # بند ٤٩: الموقوف عن الصرف يُلغى (الورقة تُتلَف) — وهو المسار
        # الطبيعي بعد تعليمة إيقاف لن تُلغى.
        Cheque.Status.STOPPED,
    ):
        raise ValueError(f"لا يمكن إلغاء شيك حالته {cheque.get_status_display()}.")
    # السبب يُلزَم به عند حد الواجهة (ChequeActionSerializer) ويُسجَّل هنا.
    reason = (reason or "").strip()
    if cancel_date is None:
        cancel_date = clock_today()
    elif isinstance(cancel_date, str):
        from django.utils.dateparse import parse_date

        cancel_date = parse_date(cancel_date)
        if cancel_date is None:
            raise ValueError("تاريخ الإلغاء غير صحيح.")
    # شيك مؤجل أُلغي قبل التحصيل: قيد الإصدار يُعكس كاملًا (ذمة المورد
    # ترجع، والوسيط يُقفل) — الشيك لم يُصرف فلا يبقى له أثر.
    if cheque.post_dated_issue_payment_id or cheque.post_dated_receipt_entry_id or cheque.post_dated_interim_entry_id:
        post_dated.undo_issue(cheque, user=user, entry_date=cancel_date)
    cheque.status = Cheque.Status.CANCELLED
    cheque.cancel_reason = reason[:255]
    cheque.action_date = cancel_date
    cheque.cancelled_at = cancel_date
    cheque.save(update_fields=["status", "cancel_reason", "action_date", "cancelled_at"])
    log_action(
        user=user,
        company=cheque.company,
        action="reject",
        resource_type="cheque",
        object_id=cheque.pk,
        label=f"شيك {cheque.cheque_number} — {cheque.amount}",
        details={
            "kind": cheque.kind,
            "partner": cheque.partner_name,
            "reason": reason,
            "action_date": str(cancel_date),
        },
    )
    return cheque


@transaction.atomic
def revert_cheque_action(cheque, *, user=None, active_branch=None, reason="", action_date=None):
    """عكس إجراء سابق على الشيك **قبل** التحصيل: إلغاء أو إيداع أو ارتداد.

    الإلغاء والإيداع والارتداد قبل التحصيل لا ترحّل قيودًا، لكنها كانت
    نهائية: شيك أُلغي بالخطأ أو أُودع في البنك الخطأ أو سُجّل مرتدًا بلا
    سبب يبقى كذلك للأبد. هذا المسار يرجّعه لحالته السابقة (انتظار
    الاستحقاق أو مستحقًا حسب تاريخ الاستحقاق) ويمسح أثر الإجراء، مع سبب
    إلزامي في سجل التدقيق.

    - الشيك المحصَّل لا يُرجَع من هنا: له عكس تحصيل (`reverse_cheque_clearance`).
    - الشيك المرتد **بعد** تحصيل (له قيد عكس) لا يُرجَع من هنا: عكس الارتداد
      هو المسار، وإلا بقي قيد العكس بلا مستند يشرحه.
    """
    Cheque.objects.select_for_update().get(pk=cheque.pk)
    cheque.refresh_from_db()
    _assert_cheque_in_scope(cheque, active_branch)
    reason = (reason or "").strip()
    if not reason:
        raise ValueError("سبب عكس الإجراء مطلوب — يُسجَّل في سجل التدقيق.")
    if action_date is None:
        action_date = clock_today()
    elif isinstance(action_date, str):
        from django.utils.dateparse import parse_date

        action_date = parse_date(action_date)
        if action_date is None:
            raise ValueError("تاريخ عكس الإجراء غير صحيح.")
    if cheque.status == Cheque.Status.CLEARED:
        raise ValueError("الشيك محصَّل — اعكس التحصيل أولًا ثم راجع الإجراء.")
    if cheque.status == Cheque.Status.STOPPED:
        raise ValueError("الشيك موقوف الصرف — استخدم «إلغاء الإيقاف» لا عكس الإجراء.")
    if cheque.status == Cheque.Status.PARTIAL:
        raise ValueError("الشيك محصَّل جزئيًا — اعكس التحصيل الجزئي لا الإجراء.")
    if cheque.status == Cheque.Status.BOUNCED and cheque.reversal_entry_id:
        raise ValueError("الشيك ارتد بعد تحصيل — اعكس الارتداد بدل عكس الإجراء.")
    if cheque.status not in (Cheque.Status.CANCELLED, Cheque.Status.UNDER_COLLECTION, Cheque.Status.BOUNCED):
        raise ValueError(f"لا يوجد إجراء مسبق على شيك حالته {cheque.get_status_display()} ليعُكس.")
    previous = cheque.status
    restore = (
        Cheque.Status.DUE if cheque.due_date is not None and cheque.due_date <= clock_today() else Cheque.Status.PENDING
    )
    cheque.status = restore
    # يُمسح أثر الإجراء الذي يُعكس هو فقط: عكس ارتداد شيك مودع كان يمسح
    # تاريخ إيداعه أيضًا فيضيع أثر الإيداع الصحيح.
    if previous == Cheque.Status.CANCELLED:
        cheque.cancel_reason = ""
    if previous == Cheque.Status.BOUNCED:
        cheque.bounce_reason = ""
        cheque.bounced_at = None
        # بند ٤٣: تاريخ الارتداد التجاري يُمسح معه — كان يبقى فيظل الشيك
        # «مرتدًا بتاريخ» في الأعمار والتقارير بعد إلغاء الارتداد.
        cheque.bounced_date = None
    if previous == Cheque.Status.UNDER_COLLECTION:
        cheque.deposit_date = None
        # سحب الإيداع يعكس قيد «شيكات برسم التحصيل» (مدين 1130 / دائن ذمة
        # الطرف) فيرجع الشيك وذمته وأعماره كما كانوا قبل الإيداع.
        under_collection.reverse_deposit(cheque, user=user, entry_date=action_date)
    cheque.action_date = action_date
    cheque.save(
        update_fields=[
            "status",
            "cancel_reason",
            "bounce_reason",
            "bounced_at",
            "bounced_date",
            "deposit_date",
            "action_date",
        ]
    )
    # بند ٤٣: عكس إلغاء شيك صادر مؤجل كان يرجّعه «بانتظار» بلا قيد إصدار،
    # لأن الإلغاء محا أثر الإصدار (undo_issue) ولا شيء يعيده — فيبقى الشيك
    # بلا أثر محاسبي وهو قائم من جديد. يُرحَّل الإصدار من جديد هنا.
    if previous in (Cheque.Status.CANCELLED, Cheque.Status.BOUNCED):
        from . import post_dated as post_dated_module

        # جديد٥: عكس إلغاء/ارتداد وارد مؤجل يعيد قيد استلامه (force:
        # الاستحقاق قد يكون مضى) — كان يعود قائمًا بلا أثر وذمته في 1100
        # كأن لا ورقة. والصادر يعيد قيد إصداره حتى بعد مرور الاستحقاق —
        # بشرط أن يكون له قيد مؤجل سابق فعلًا، فالشيك العادي لا يُرحَّل له شيء.
        if cheque.kind == Cheque.Kind.RECEIVED:
            post_dated_module.ensure_receipt_entry(cheque, user=user, branch=cheque.branch, entry_date=action_date)
        else:
            had_post_dated = JournalEntry.objects.filter(
                company=cheque.company,
                source_type="cheque_post_dated",
                source_id=str(cheque.pk),
            ).exists()
            post_dated_module.post_issue(cheque, user=user, force=had_post_dated)
    log_action(
        user=user,
        company=cheque.company,
        action="reverse",
        resource_type="cheque",
        object_id=cheque.pk,
        label=f"شيك {cheque.cheque_number} — {cheque.amount}",
        details={
            "kind": cheque.kind,
            "previous_status": previous,
            "restored_status": restore,
            "reason": reason,
            "action_date": str(action_date),
        },
    )
    return cheque


@transaction.atomic
def delete_cheque(cheque, *, user=None, active_branch=None):
    """حذف شيك لم يترك أثرًا إلا قيد إنشائه — يُعكس القيد ثم يُحذف المستند.

    الشيك المسودة هو شيك أُدخل بالغلط ولم يُستخدم: لم يُودَع ولم يُحصَّل ولم
    يُخصَّص على فواتير ولم يُسجَّل عليه إجراء. الشركة الجديدة تُرحّل قيد
    استلام الشيك الوارد (أو إصدار الصادر المؤجل) لحظة الإنشاء، فالحذف يعكس
    ذلك القيد **في نفس المعاملة** — وإلا بقيت ذمة معلّقة على شيك لم يبقَ له
    وجود. أي أثر آخر (تحصيل · إيداع للتحصيل · ارتداد · إلغاء · إيقاف ·
    رسوم · تخصيص فواتير · قيد ثانٍ) ⇒ رفض برسالة تسمّي السبب: المستخدم
    يُلغى أو يُعكس أثره، ولا يُحذف.
    """
    Cheque.objects.select_for_update().get(pk=cheque.pk)
    cheque.refresh_from_db()
    _assert_cheque_in_scope(cheque, active_branch)
    blockers = []
    if cheque.status != Cheque.Status.PENDING:
        blockers.append(f"حالته {cheque.get_status_display()}")
    if cheque.journal_entry_id or cheque.reversal_entry_id:
        blockers.append("عليه قيد تحصيل/صرف")
    if cheque.under_collection_entry_id:
        blockers.append("سبق إيداعه للتحصيل")
    if cheque.clearance_receipt_id or cheque.clearance_payment_id or cheque.clearances.exists():
        blockers.append("عليه تحصيل/صرف")
    if cheque.deposit_date or cheque.first_deposit_date:
        blockers.append("سبق إيداعه")
    if cheque.collected_amount:
        blockers.append("محصَّل جزئيًا")
    if cheque.action_date or cheque.stop_date or cheque.stop_presented_date:
        blockers.append("عليه إجراء (إيقاف/ارتداد/إلغاء)")
    if bounce_fees_total(cheque):
        blockers.append("عليه رسوم ارتداد")
    if cheque.allocations.exists():
        blockers.append("موزَّع على فواتير")
    if blockers:
        raise ValueError("لا يمكن حذف الشيك — " + "، ".join(blockers) + ". الشيك المستخدم يُلغى أو يُعكس أثره، ولا يُحذف.")
    # قيد الإنشاء وحده هو المسموح بعكسه مع الحذف.
    creation_entry = bool(
        cheque.post_dated_issue_payment_id or cheque.post_dated_interim_entry_id or cheque.post_dated_receipt_entry_id
    )
    reversed_entries = []
    if creation_entry:
        post_dated.undo_issue(cheque, user=user, entry_date=clock_today())
        reversed_entries = list(
            JournalEntry.objects.filter(
                company=cheque.company,
                reversal_of__source_type="cheque_post_dated",
                reversal_of__source_id=str(cheque.pk),
            ).values_list("number", flat=True)
        )
    snapshot = {
        "cheque_number": cheque.cheque_number,
        "kind": cheque.kind,
        "bank_name": cheque.bank_name,
        "amount": str(cheque.amount),
        "partner": cheque.partner_name,
        "issue_date": str(cheque.issue_date),
        "due_date": str(cheque.due_date),
        "status": cheque.status,
        "creation_entry_reversed": creation_entry,
        "reversed_entries": reversed_entries,
    }
    company = cheque.company
    cheque_pk = cheque.pk
    cheque.delete()
    log_action(
        user=user,
        company=company,
        action="delete",
        resource_type="cheque",
        object_id=cheque_pk,
        label=f"شيك {snapshot['cheque_number']} — {snapshot['amount']}",
        details={"event": "cheque_deleted", **snapshot},
    )
    return cheque_pk


CHEQUE_AGING_BUCKETS = (
    ("not_due", "لم يستحق"),
    ("d1_30", "١–٣٠ يومًا"),
    ("d31_60", "٣١–٦٠ يومًا"),
    ("d61_90", "٦١–٩٠ يومًا"),
    ("d90_plus", "أكثر من ٩٠ يومًا"),
)

# الشيكات المفتوحة في تقرير الأعمار: لم تُحصَّل ولم تُلغَ. المودع للتحصيل
# ما زال ورقة لم تُقبض، والمرتد ورقة لم تُسدَّد — كلاهما يُتابَع بالعمر.
CHEQUE_AGING_OPEN_STATUSES = (
    Cheque.Status.PENDING,
    Cheque.Status.DUE,
    Cheque.Status.UNDER_COLLECTION,
    Cheque.Status.BOUNCED,
    # بند ٤٩: الموقوف عن الصرف والجزئي ورقتان لم تُسدَّدا بعد.
    Cheque.Status.STOPPED,
    Cheque.Status.PARTIAL,
)


def _cheque_aging_bucket(days_late):
    if days_late <= 0:
        return "not_due"
    if days_late <= 30:
        return "d1_30"
    if days_late <= 60:
        return "d31_60"
    if days_late <= 90:
        return "d61_90"
    return "d90_plus"


def _cheque_open_at(cheque, as_of_date):
    """هل كان الشيك ورقة مفتوحة في تاريخ التقرير؟

    TRE-2: التقرير التاريخي لا يُقرأ من الحالة الحالية. شيك حُصّل في ٢٠٢٦
    كان مفتوحًا في ٢٠٢٥، وشيك أُلغي بعده كان مفتوحًا قبله — والحكم من
    الحالة الحالية كان يُدخل المحصّل والمُلغى في تقرير سنة سابقة ويُخرج
    ما كان مفتوحًا فيها. الحكم هنا من تواريخ المستندات نفسها: تاريخ
    الإصدار، وقيد التحصيل/الصرف (entry_date)، وقيد عكسه عند الارتداد،
    وتاريخ إجراء الإلغاء.
    """
    if cheque.issue_date is not None and cheque.issue_date > as_of_date:
        return False
    # بند ٤٩: الشيك المحصَّل جزئيًا ما زال مفتوحًا بالباقي ولو رُحّل له قيد
    # تحصيل — اعتباره مقفلًا كان يُسقط الباقي من الأعمار تمامًا. الحالة
    # وحدها هي الدليل: الشيك المصفّى قديمًا بلا عمود «المحصَّل» (صفر) لا
    # يُقرأ مفتوحًا.
    if cheque.status == Cheque.Status.PARTIAL:
        return True
    if cheque.status == Cheque.Status.CANCELLED:
        # بلا تاريخ إجراء (شيك قديم) لا نعرف متى أُلغي: يُستبعد من التقرير
        # التاريخي بدل أن يُخمّن.
        return bool(cheque.action_date and cheque.action_date > as_of_date)
    # إعادة بناء من **كل** أحداث التحصيل لا من الزوج الحالي (قيد + عكس):
    # الشيك الذي حُصّل ثم ارتد ثم أُعيد تحصيله يحمل في الملف قيد التحصيل
    # الأخير وحده، فتقرير تاريخي بين التحصيل الأول والارتداد كان يراه
    # مفتوحًا وهو محصَّل وقتها. كل تحصيل مسجَّل في `ChequeClearance`،
    # ولكل قيد عكوسه (`reversal_of`) بتاريخه: الورقة مفتوحة في تاريخ إن
    # لم يكن لها تحصيل سارٍ فيه.
    clearances = list(cheque.clearances.select_related("journal_entry").order_by("journal_entry__entry_date"))
    if clearances:
        for clearance in clearances:
            entry = clearance.journal_entry
            if entry.entry_date > as_of_date:
                continue
            reversal = entry.reversals.filter(entry_date__lte=as_of_date).order_by("entry_date", "id").first()
            if reversal is None:
                return False
        return True
    # بيانات قبل `ChequeClearance`: الزوج الحالي هو ما لدينا.
    entry = cheque.journal_entry
    if entry is not None and entry.entry_date <= as_of_date:
        reversal = cheque.reversal_entry
        if reversal is None or reversal.entry_date > as_of_date:
            return False
    return True


def cheque_aging(company, *, as_of_date=None, branch=None, kind=None, base_queryset=None) -> dict:
    """أعمار الشيكات المفتوحة بشرائح ومجاميع — وارد وصادر.

    الشريحة تُحسب من تاريخ الاستحقاق حتى تاريخ التقرير: لم يستحق، ثم
    ١–٣٠، ٣١–٦٠، ٦١–٩٠، وأكثر من ٩٠. الشيك المحصَّل والمُلغى خارج
    التقرير (أُقفل)، والمودع للتحصيل والمرتد داخلان (ورقة لم تُقبض بعد).

    TRE-2: التقرير بتاريخ ماضٍ يُحسب تاريخيًا — الورقة تدخل إن كانت
    موجودة وقتها ولم تكن مصفّاة/ملغاة وقتها — لا بحالتها اليوم.
    """
    as_of_date = as_of_date or clock_today()
    if isinstance(as_of_date, str):
        from django.utils.dateparse import parse_date

        parsed = parse_date(as_of_date)
        if parsed is None:
            raise ValueError(f"تاريخ التقرير غير صحيح: {as_of_date} — استخدم YYYY-MM-DD.")
        as_of_date = parsed
    # base_queryset يتيح للواجهة تمرير نفس تصفية الفروع المستخدمة في بقية
    # الشاشات (apply_branch_filter) فلا يرى مستخدم فرع شيكات غيره.
    rows = (base_queryset if base_queryset is not None else Cheque.objects.filter(company=company)).select_related(
        "journal_entry", "reversal_entry"
    )
    # بند ٢٢٦ + شيكات-١ / fix3-1: الأصل المستبدَل ورقة أُغلقت
    # بالبديل — بقاؤه مع بديله يضاعف الإجمالي (60,000 لدين 30,000)،
    # لكن الاستبعاد مؤرخ بتاريخ الاستبدال فقط: تقرير قبل الاستبدال
    # يُظهر الأصل قائمًا كما كان، لا صفرًا بأثر رجعي. بديل بلا تاريخ
    # إصدار يُؤرخ بتاريخ إنشائه لا يُترك الأصل معه للأبد.
    replaced_from = {}
    for replaces_id, replacement_issue, replacement_created in Cheque.objects.filter(
        company=company, replaces_id__isnull=False
    ).values_list("replaces_id", "issue_date", "created_at"):
        replaced_on = replacement_issue or (replacement_created.date() if replacement_created is not None else None)
        if replaced_on is None:
            continue
        if replaces_id not in replaced_from or replaced_on < replaced_from[replaces_id]:
            replaced_from[replaces_id] = replaced_on
    if branch is not None:
        rows = rows.filter(branch=branch)
    if kind:
        rows = rows.filter(kind=kind)
    zero = Decimal("0")
    totals = {key: zero for key, _label in CHEQUE_AGING_BUCKETS}
    counts = {key: 0 for key, _label in CHEQUE_AGING_BUCKETS}
    by_kind = {
        cheque_kind: {
            "buckets": {key: zero for key, _label in CHEQUE_AGING_BUCKETS},
            "counts": {key: 0 for key, _label in CHEQUE_AGING_BUCKETS},
            "total": zero,
            "count": 0,
        }
        for cheque_kind in (Cheque.Kind.RECEIVED, Cheque.Kind.ISSUED)
    }
    grand_total = zero
    open_count = 0
    for cheque in rows:
        replaced_on = replaced_from.get(cheque.pk)
        if replaced_on is not None and replaced_on <= as_of_date:
            continue
        if not _cheque_open_at(cheque, as_of_date):
            continue
        key = _cheque_aging_bucket((as_of_date - cheque.due_date).days)
        # بند ٤٩: المفتوح من الورقة هو الباقي بعد التحصيل الجزئي. الشيك
        # المصفّى/المرتد يبقى بمبلغه كاملًا في تقرير تاريخي سابق لتحصيله،
        # فالتقليل للجزئي وحده.
        amount = (
            (cheque.amount or zero) - (cheque.collected_amount or zero)
            if cheque.status == Cheque.Status.PARTIAL
            else (cheque.amount or zero)
        )
        totals[key] += amount
        counts[key] += 1
        bucket_kind = by_kind[cheque.kind]
        bucket_kind["buckets"][key] += amount
        bucket_kind["counts"][key] += 1
        bucket_kind["total"] += amount
        bucket_kind["count"] += 1
        grand_total += amount
        open_count += 1
    return {
        "as_of_date": str(as_of_date),
        "buckets": [
            {"key": key, "label": label, "total": totals[key], "count": counts[key]}
            for key, label in CHEQUE_AGING_BUCKETS
        ],
        "by_kind": by_kind,
        "grand_total": grand_total,
        "open_count": open_count,
    }


@transaction.atomic
def charge_bounce_fee(
    cheque,
    *,
    amount,
    expense_account=None,
    treasury_account=None,
    fee_date=None,
    user=None,
    active_branch=None,
    confirm_duplicate_bounce=False,
    duplicate_bounce_reason="",
    charge_to_customer=False,
):
    """رسوم ارتداد يخصمها البنك على الشيك المرتد — صرف من الخزينة.

    الرسوم ليست دَينًا على العميل ولا تخفيضًا لمبلغ الشيك: هي مصروف
    بنكي يتحمله هو. تُسجَّل حركة خزينة (صرف) بحساب مصروف يختاره
    المحاسب — الدليل الافتراضي بلا حساب «مصروفات بنكية» مخصص، وفرض
    حساب واحد كان سيرحّل رسوم كل بنك على بند لا يخصه. القيد يُوسم
    بمصدره (`cheque_bounce_fee` + رقم الشيك) فيظهر في دفتر الشيك
    وفي دفتر الحركة معًا.
    """
    Cheque.objects.select_for_update().get(pk=cheque.pk)
    cheque.refresh_from_db()
    _assert_cheque_in_scope(cheque, active_branch)
    # TRE-6: الرسوم على الشيك المرتد وحده. الشيك الملغى لم يُعرض على البنك
    # أصلًا فلا رسوم ارتداد عليه — وكان مقبولًا فرُسمت رسوم على إلغاء.
    if cheque.status != Cheque.Status.BOUNCED:
        raise ValueError(f"رسوم الارتداد تُسجَّل على شيك مرتد — حالة الشيك {cheque.get_status_display()}.")
    # TRE-6 + بند ٣٣: رسوم واحدة لكل ارتداد. المقارنة بتاريخ **الارتداد**
    # لا بتاريخ حركة الرسوم: ارتداد واحد برسوم مسجَّلة في اليوم التالي كان
    # يمرّ لأن التاريخين مختلفان، فيُخصم المصروف مرتين على نفس الورقة.
    # ارتداد جديد فعليًا يحدّث `bounced_date` فيصبح تاريخه بعد الرسوم
    # السابقة، فيُقبل بحرية.
    bounce_day = cheque.bounced_date or cheque.action_date
    duplicate = TreasuryTransaction.objects.filter(
        company=cheque.company,
        journal_entry__source_type="cheque_bounce_fee",
        journal_entry__source_id=str(cheque.pk),
        journal_entry__status=JournalEntry.Status.POSTED,
    )
    for txn in duplicate.select_related("journal_entry"):
        if bounce_day is None or txn.transaction_date >= bounce_day:
            if not confirm_duplicate_bounce:
                raise ValueError(
                    f"رسوم ارتداد مسجَّلة بالفعل لهذا الشيك في الحركة {txn.pk} — لا تُسجَّل الرسوم مرتين على نفس "
                    "الارتداد. لو ده ارتداد جديد فعلًا على نفس الورقة، أعد الإرسال بتأكيد صريح "
                    "(confirm_duplicate_bounce) وسبب مكتوب."
                )
            if not (duplicate_bounce_reason or "").strip():
                raise ValueError("سبب تسجيل رسوم ارتداد ثانية مطلوب — التكرار بلا سبب لا يُقبل.")
    fee = _money(amount, label="رسوم الارتداد")
    if fee <= 0:
        raise ValueError("رسوم الارتداد يجب أن تكون أكبر من صفر.")
    # بند ٣٣: الرسوم لا تتجاوز قيمة الشيك — رسوم 30,000 على شيك 10,000
    # مصروف لا يبرره البنك.
    if cheque.amount is not None and fee > cheque.amount:
        raise ValueError(f"رسوم الارتداد ({fee}) أكبر من مبلغ الشيك ({cheque.amount}) — راجع قيمة الرسوم.")
    # fix3-6: تحميل الرسوم على العميل خيار صريح (الافتراضي مصروف بنكي
    # كما كان): مدين ذمم العملاء 1100 بدل المصروف، فيعود المبلغ مستحقًا
    # على العميل صاحب الشيك المرتد. وارد فقط — صادر لا عميل له.
    if charge_to_customer:
        if cheque.kind != Cheque.Kind.RECEIVED or cheque.customer_id is None:
            raise ValueError("تحميل رسوم الارتداد على العميل لشيك وارد له عميل فقط.")
        expense_account = customer_control_account(cheque.company)
    elif expense_account is None:
        # الافتراضي: حساب البنوك والعمولات المستقل (6010) — قابل للتغيير
        # بباراميتر لكل عملية.
        expense_account = bank_fees_account(cheque.company)
    if expense_account.company_id != cheque.company_id:
        raise ValueError("حساب المصروف لا ينتمي إلى شركة الشيك.")
    # شيكات-٦ / fix3-6: الرسوم مصروف بنكي — حساب إيراد (4000) كان
    # مقبولًا فيخفض الإيراد بدل إظهار مصروف، وحساب أصل/خصم يعلّقها
    # في الميزان. الاستثناء الوحيد تحميلها على العميل صراحةً أعلاه
    # (مدين 1100 أصل بطبيعته).
    if not charge_to_customer and expense_account.kind != "expense":
        raise ValueError(
            f"حساب رسوم الارتداد يجب أن يكون حساب مصروفات — {expense_account.code} "
            f"({expense_account.name_ar}) حساب {expense_account.get_kind_display()}؛ "
            "اختر حساب مصروفات بنكية (مثل 6010)."
        )
    account = treasury_account or cheque.treasury_account
    if account is None:
        raise ValueError("حدّد حساب الخزينة الذي خصم الرسوم.")
    if account.company_id != cheque.company_id:
        raise ValueError("حساب الخزينة لا ينتمي إلى شركة الشيك.")
    assert_treasury_in_branch(account, active_branch)
    day = fee_date or cheque.action_date or clock_today()
    if isinstance(day, str):
        from django.utils.dateparse import parse_date

        parsed = parse_date(day)
        if parsed is None:
            raise ValueError("تاريخ الرسوم غير صحيح.")
        day = parsed
    movement = post_treasury_transaction(
        company=cheque.company,
        treasury_account=account,
        kind=TreasuryTransaction.Kind.PAYMENT,
        amount=fee,
        transaction_date=day,
        description=f"رسوم ارتداد شيك {cheque.cheque_number} — {cheque.bank_name}",
        counterpart_account=expense_account,
        created_by=user,
        branch=cheque.branch,
        journal_source_type="cheque_bounce_fee",
        journal_source_id=str(cheque.pk),
    )
    log_action(
        user=user,
        company=cheque.company,
        action="post",
        resource_type="cheque",
        object_id=cheque.pk,
        label=f"شيك {cheque.cheque_number} — {cheque.amount}",
        details={
            "kind": "bounce_fee",
            "amount": str(fee),
            "expense_account": expense_account.code,
            "charge_to_customer": bool(charge_to_customer),
            "treasury_account": account.name,
            "journal": movement.journal_entry.number if movement.journal_entry_id else "",
        },
    )
    return movement


@transaction.atomic
def _replacement_plan(cheque, new_amount, new_amount_fc=None):
    """خطة توزيع الشيك البديل — مقصوصة على مبلغه (بند ١٥).

    نسخ خطة الأصل حرفيًا كان يرفض البديل الأقل: «مجموع التوزيع (40,000)
    أكبر من مبلغ الشيك (35,000)»، فتُترك الحالة بلا مسار (البديل اليدوي
    بنفس التخصيص كان ينجح). هنا يُوزَّع بالمبلغ الجديد بالأقدم أولًا،
    والفرق يبقى على رصيد الطرف يُسوَّى بسند قبض/صرف — وهو ما كان يفعله
    المستخدم يدويًا.

    بند ٦: السطر المقصوص جزئيًا كان يُسقط `amount_fc` (كانت تُنسخ مع
    السطر الكامل وحده)، فيضيع المبلغ الأجنبي الموزَّع على تلك الفاتورة
    ويُحسب سدادها بالعملة المحلية وحدها. القيمة الأجنبية تُقسم بنسبة
    القص نفسها؛ والفرق الذي ينتج عن التقريب يبقى على السطر الأخير حتى
    يساوي مجموع الخطة القيمة الأجنبية للشيك البديل.
    التسوية نفسها في نهاية الدالة: مجموع القيم الأجنبية للأسطر = القيمة
    الأجنبية للشيك البديل بالقرش، وإلا طالب التوزيع بعملة أجنبية أكبر
    من التي تحملها الورقة فتسدد الفواتير أكثر مما حُصّل.
    """
    rows = list(cheque.allocations.all().order_by("id"))
    if not rows:
        return None
    plan = []
    left = new_amount
    for row in rows:
        if left <= 0:
            break
        take = min(row.amount, left)
        if take <= 0:
            continue
        entry = {"invoice": row.invoice_id, "amount": take}
        if row.amount_fc:
            if take == row.amount:
                entry["amount_fc"] = row.amount_fc
            else:
                share = (Decimal(row.amount_fc) * take / Decimal(row.amount)).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                )
                if share > 0:
                    entry["amount_fc"] = share
        plan.append(entry)
        left -= take
    return plan or None


def _rebalance_plan_foreign(plan, target_fc, *, rate=None, unchanged=False):
    """تسوية القيم الأجنبية للخطة مع قيمة الشيك البديل (بند ٦).

    نِسَب الأسطر تأتي من الشيك الأصلي، ونسبة الشيك الجديد من مبلغه، فقد
    يطالب التوزيع بعملة أجنبية أكبر أو أقل من التي تحملها الورقة. القيد
    الوحيد هنا: **مجموع** القيم الأجنبية للأسطر = قيمة الشيك البديل.

    بلا قص (`unchanged`) لا يُعاد كتابة أي قرش: التوزيع يبقى كما هو، لأن
    الورقة نفسها لم تتغيّر. وعند القص تُقاس كل الأسطر بالنسبة نفسها
    (توزيع نسبي)، فلا ينتقل سداد من فاتورة إلى أخرى بغير نسبته، والقروش
    الباقية بعد التقريب تُضاف إلى آخر سطر يحمل قيمة أجنبية.

    لا سقف لكل سطر: علاقة `amount` بـ`amount_fc` ليست ثابتة في البرنامج
    (شيك أجنبي أكبر محليًا من فاتورته حالة معتمدة)، فسطر بنسبة مختلفة عن
    سعر الشيك بيانات مشروعة. فرق كبير في النسبة يُعاد كتحذير للعرض فقط،
    ولا يمنع الاستبدال.
    """
    if not plan:
        return []
    rows = [entry for entry in plan if entry.get("amount_fc")]
    if unchanged or target_fc in (None, "") or not rows:
        return []
    target = Decimal(str(target_fc))
    allocated = sum((Decimal(entry["amount_fc"]) for entry in rows), Decimal("0"))
    if allocated <= 0:
        return []
    if allocated != target:
        factor = target / allocated
        for entry in rows:
            entry["amount_fc"] = (Decimal(entry["amount_fc"]) * factor).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
        residual = (target - sum((Decimal(entry["amount_fc"]) for entry in rows), Decimal("0"))).quantize(
            Decimal("0.01")
        )
        if residual != 0:
            holder = rows[-1]
            adjusted = Decimal(holder["amount_fc"]) + residual
            holder["amount_fc"] = adjusted if adjusted > 0 else Decimal("0.00")
    warnings = []
    rate = Decimal(str(rate)) if rate not in (None, "") else None
    if rate is not None and rate > 0:
        for entry in rows:
            local = Decimal(entry["amount"])
            implied = Decimal(entry["amount_fc"]) * rate
            if local > 0 and abs(implied - local) > (local * Decimal("0.01")):
                warnings.append(
                    f"توزيع الشيك البديل: قيمة السطر الأجنبية ({entry['amount_fc']}) "
                    f"لا تناسب مبلغه المحلي ({entry['amount']}) بسعر {rate} — راجع التوزيع."
                )
    return warnings


def _replacement_currency_fields(cheque, new_amount, *, currency=None, exchange_rate=None, amount_fc=None):
    """عملة الشيك البديل وسعره وقيمته الأجنبية (بند ٦).

    البديل كان يُنشأ بلا عملة ولا سعر ولا قيمة أجنبية: شيك أجنبي مرتد
    يصير عند الاستبدال ورقة محلية، فيضيع بُعد العملة كلّه من الشيك
    والتوزيع والتحصيل. هنا تُورَّث عملة الأصل وسعره، وتُشتق القيمة
    الأجنبية بالنسبة نفسها حين يتغيّر المبلغ. ولو لم يستقم المبلغ الجديد
    على السعر المورَّث عند تقريب القيمة الأجنبية إلى قرشين، يُشتق السعر
    من القيمة الأجنبية المقروبة (فرق أقل من نصف قرش أجنبي) بدل رفض
    الاستبدال أو تغيير مبلغ المستخدم.
    """
    if cheque.currency_id is None or cheque.currency_id == cheque.company.currency_id:
        return currency, exchange_rate, amount_fc
    if currency is None:
        currency = cheque.currency
    if currency.pk != cheque.currency_id:
        # عملة أخرى غير عملة الأصل: لا تُورَّث قيمة أجنبية ولا سعر.
        return currency, exchange_rate, amount_fc
    if exchange_rate in (None, ""):
        exchange_rate = cheque.exchange_rate
    if amount_fc not in (None, "") or cheque.amount_fc is None:
        return currency, exchange_rate, amount_fc
    new_amount = Decimal(str(new_amount))
    if new_amount == Decimal(cheque.amount):
        return currency, exchange_rate, cheque.amount_fc
    rate = Decimal(str(exchange_rate)) if exchange_rate not in (None, "") else Decimal("0")
    if rate <= 0:
        raise ValueError("سعر صرف الشيك البديل يجب أن يكون أكبر من صفر.")
    fc = (new_amount / rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if fc <= 0:
        raise ValueError("المبلغ بعملة الشيك البديل يجب أن يكون أكبر من صفر.")
    expected = (fc * rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if abs(expected - new_amount) > Decimal("0.01"):
        # المبلغ المحلي لا يستقيم على السعر المورَّث عند تقريب القيمة
        # الأجنبية إلى قرشين. لا نرفض الاستبدال (مبلغ المستخدم هو الأصل)
        # ولا نغيّر المبلغ المحلي: نترك السعر يُشتق من القيمة الأجنبية
        # المقروبة، فيبقى فرق السعر أقل من نصف قرش أجنبي.
        exchange_rate = None
    return currency, exchange_rate, fc


@transaction.atomic
def replace_cheque(
    cheque,
    *,
    cheque_number,
    bank_name=None,
    amount=None,
    issue_date=None,
    due_date=None,
    notes="",
    currency=None,
    exchange_rate=None,
    amount_fc=None,
    user=None,
    active_branch=None,
):
    """شيك بديل لشيك مرتد: شيك جديد مرتبط بالأصل في ملاحظات الاثنين.

    الارتداد يُغلق الشيك القديم بلا قيد (أو يعكس تحصيله)، ولا يبقى في
    النظام ما يربط الورقة البديلة بالأصل — فيصير للعميل/المورد ورقتان
    بلا صلة، وتضيع متابعة «هل استُبدل الشيك فعلًا». الشيك البديل مستند
    جديد كامل الأثر (بلا قيد حتى التحصيل)، والربط نصّي في الملاحظات
    حتى لا يُضاف حقل يحتاج هجرة على بيانات قائمة.
    """
    Cheque.objects.select_for_update().get(pk=cheque.pk)
    cheque.refresh_from_db()
    _assert_cheque_in_scope(cheque, active_branch)
    if cheque.status != Cheque.Status.BOUNCED:
        raise ValueError(f"لا يمكن استبدال شيك حالته {cheque.get_status_display()} — الاستبدال للشيك المرتد.")
    amount = cheque.amount if amount in (None, "") else amount
    issue_date = issue_date or clock_today()
    due_date = due_date or issue_date
    # بند ٦: البديل يرث عملة الأصل وسعره وقيمته الأجنبية (أو يأخذها صراحةً).
    currency, exchange_rate, amount_fc = _replacement_currency_fields(
        cheque, amount, currency=currency, exchange_rate=exchange_rate, amount_fc=amount_fc
    )
    plan = _replacement_plan(cheque, Decimal(str(amount)))
    warnings = _rebalance_plan_foreign(
        plan,
        amount_fc,
        rate=exchange_rate or cheque.exchange_rate,
        unchanged=Decimal(str(amount)) == Decimal(cheque.amount),
    )
    replacement = create_cheque(
        company=cheque.company,
        kind=cheque.kind,
        cheque_number=cheque_number,
        bank_name=bank_name or cheque.bank_name,
        amount=amount,
        issue_date=issue_date,
        due_date=due_date,
        customer=cheque.customer,
        supplier=cheque.supplier,
        related_invoice_id=cheque.related_invoice_id or None,
        related_invoice_number=cheque.related_invoice_number,
        treasury_account=cheque.treasury_account,
        notes=notes,
        # الربط الحقيقي بالأصل (M-013): الحقل موجود على الموديل والشاشة
        # بتدعمه، وكان البديل يُنشأ بلا `replaces` فيظهر بلا صلة بالأصل
        # ولا في `replaced_by`، والربط نصّي في الملاحظات وحده.
        replaces=cheque,
        branch=cheque.branch,
        created_by=user,
        currency=currency,
        exchange_rate=exchange_rate,
        amount_fc=amount_fc,
        # البديل ورقة أخرى للالتزام نفسه: توزيعه على الفواتير يُنسخ.
        # بند ٢٨: البديل ورقة أخرى للالتزام نفسه، فقيمة التخصيص الأجنبية
        # (amount_fc) تُنسخ معه — بلاها يضيع مبلغ العملة الأجنبية ويُعاد
        # حساب السداد بالعملة المحلية وحدها.
        allocations=plan,
        # بند ٢٢٧: البديل يرث تصنيف الأصل — شيك وارد بلا خطة يبقى «رصيد
        # عميل» صريحًا، وإلا رُفض الاستبدال برسالة «لازم يتخصص».
        allocate_to_balance=(
            cheque.kind == Cheque.Kind.RECEIVED and cheque.allocation_mode != Cheque.AllocationMode.INVOICES
        ),
    )
    stamp = f"استُبدل بالشيك رقم {replacement.cheque_number}"
    old_notes = (cheque.notes or "").strip()
    cheque.notes = f"{old_notes}\n{stamp}".strip() if old_notes else stamp
    cheque.save(update_fields=["notes"])
    link = f"بديل للشيك رقم {cheque.cheque_number} المرتد"
    replacement.notes = f"{link}\n{notes}".strip() if notes else link
    replacement.save(update_fields=["notes"])
    log_action(
        user=user,
        company=cheque.company,
        action="create",
        resource_type="cheque",
        object_id=replacement.pk,
        label=f"شيك {replacement.cheque_number} — {replacement.amount}",
        details={
            "replaces": cheque.cheque_number,
            "replaced_cheque_id": cheque.pk,
            **({"warnings": warnings} if warnings else {}),
        },
    )
    replacement.warnings = warnings
    return replacement


def _parse_business_date(value, *, label):
    """تاريخ عمل من الطلب: YYYY-MM-DD أو date، والافتراضي اليوم."""
    if value in (None, ""):
        return clock_today()
    if isinstance(value, datetime.date):
        return value
    from django.utils.dateparse import parse_date

    parsed = parse_date(str(value))
    if parsed is None:
        raise ValueError(f"{label} غير صحيح: {value} — استخدم YYYY-MM-DD.")
    return parsed


@transaction.atomic
def stop_cheque_payment(cheque, *, user=None, active_branch=None, reason="", stop_date=None):
    """بند ٤٩: إيقاف صرف شيك صادر — تعليمة للمصرف، لا صرف ولا إلغاء.

    القرار المحاسبي (المتعارف عليه): إيقاف الصرف لا يسدّد الالتزام ولا
    يُسقطه — المورّد ما زال مستحقًا، والورقة قائمة. الأثر الوحيد أن قيد
    الإصدار المؤجل (مدين ٢٠٠٠ / دائن ٢١٠٥) يُعكس: الالتزام يرجع ذمة
    عادية على المورّد وتُعاد فاتورته مفتوحة، ولا يبقى مبلغ في «شيكات
    صادرة مستحقة» على ورقة لن تُصرف. لا مصروف ولا إيراد هنا.

    إلغاء الإيقاف يُعيد قيد الإصدار (lift_cheque_stop)، فيعود الشيك
    كما كان بلا أثر مزدوج.
    """
    Cheque.objects.select_for_update().get(pk=cheque.pk)
    cheque.refresh_from_db()
    _assert_cheque_in_scope(cheque, active_branch)
    reason = (reason or "").strip()
    if cheque.kind != Cheque.Kind.ISSUED:
        raise ValueError("إيقاف الصرف للشيكات الصادرة فقط — شيك العميل الوارد يوقفه عميله، وسجّل ما يقع عليه بارتداده.")
    if cheque.status not in (Cheque.Status.PENDING, Cheque.Status.DUE):
        raise ValueError(f"لا يمكن إيقاف صرف شيك حالته {cheque.get_status_display()}.")
    stop_date = _parse_business_date(stop_date, label="تاريخ إيقاف الصرف")
    if stop_date > clock_today():
        raise ValueError(f"تاريخ إيقاف الصرف {stop_date} في المستقبل — سجّله بتاريخ التعليمة.")
    if cheque.issue_date is not None and stop_date < cheque.issue_date:
        raise ValueError(f"تاريخ إيقاف الصرف {stop_date} يسبق تاريخ إصدار الشيك {cheque.issue_date}.")
    had_post_dated = bool(
        cheque.post_dated_issue_payment_id or cheque.post_dated_interim_entry_id or cheque.post_dated_receipt_entry_id
    )
    if had_post_dated:
        post_dated.undo_issue(cheque, user=user, entry_date=stop_date)
    cheque.status = Cheque.Status.STOPPED
    cheque.stop_date = stop_date
    cheque.stop_reason = reason[:255]
    cheque.stopped_at = timezone.now()
    cheque.stop_presented_date = None
    cheque.action_date = stop_date
    cheque.save(
        update_fields=[
            "status",
            "stop_date",
            "stop_reason",
            "stopped_at",
            "stop_presented_date",
            "action_date",
        ]
    )
    log_action(
        user=user,
        company=cheque.company,
        action="update",
        resource_type="cheque",
        object_id=cheque.pk,
        label=f"شيك {cheque.cheque_number} — {cheque.amount}",
        details={
            "event": "cheque_payment_stopped",
            "kind": cheque.kind,
            "partner": cheque.partner_name,
            "reason": reason,
            "stop_date": str(stop_date),
            "reversed_issue_entry": had_post_dated,
        },
    )
    return cheque


@transaction.atomic
def lift_cheque_stop(cheque, *, user=None, active_branch=None, reason="", action_date=None):
    """بند ٤٩: إلغاء إيقاف الصرف — يعيد الشيك لما كان ويُرحّل قيده المؤجل.

    الإيقاف عكس أثر الإصدار؛ إلغاؤه بلا إعادة الترحيل كان يترك الشيك
    قائمًا بلا أثر محاسبي وذمة المورّد مفتوحة في ٢٠٠٠ بينما الورقة
    ستُصرف — فيُسدد الالتزام مرتين. الإعادة مشروطة بأن يكون للشيك قيد
    إصدار سابق فعلًا.
    """
    Cheque.objects.select_for_update().get(pk=cheque.pk)
    cheque.refresh_from_db()
    _assert_cheque_in_scope(cheque, active_branch)
    reason = (reason or "").strip()
    if cheque.status != Cheque.Status.STOPPED:
        raise ValueError(f"لا يمكن إلغاء إيقاف شيك حالته {cheque.get_status_display()} — الشيك غير موقوف.")
    action_date = _parse_business_date(action_date, label="تاريخ إلغاء الإيقاف")
    if action_date > clock_today():
        raise ValueError(f"تاريخ إلغاء الإيقاف {action_date} في المستقبل.")
    had_post_dated = JournalEntry.objects.filter(
        company=cheque.company,
        source_type="cheque_post_dated",
        source_id=str(cheque.pk),
    ).exists()
    cheque.status = (
        Cheque.Status.DUE if cheque.due_date is not None and cheque.due_date <= clock_today() else Cheque.Status.PENDING
    )
    cheque.stop_date = None
    cheque.stop_reason = ""
    cheque.stopped_at = None
    cheque.stop_presented_date = None
    cheque.action_date = action_date
    cheque.save(
        update_fields=[
            "status",
            "stop_date",
            "stop_reason",
            "stopped_at",
            "stop_presented_date",
            "action_date",
        ]
    )
    if had_post_dated:
        post_dated.post_issue(cheque, user=user, branch=cheque.branch, force=True, entry_date=action_date)
    log_action(
        user=user,
        company=cheque.company,
        action="update",
        resource_type="cheque",
        object_id=cheque.pk,
        label=f"شيك {cheque.cheque_number} — {cheque.amount}",
        details={
            "event": "cheque_payment_stop_lifted",
            "reason": reason,
            "action_date": str(action_date),
            "restored_issue_entry": had_post_dated,
        },
    )
    return cheque


@transaction.atomic
def record_stop_presentment(
    cheque,
    *,
    user=None,
    active_branch=None,
    presented_date=None,
    paid=False,
    treasury_account=None,
    confirm_negative_treasury=None,
    note="",
):
    """بند ٤٩: الشيك قُدِّم بعد الإيقاف — رُدّ، أو صُرف رغم الإيقاف.

    - رُدّ (الافتراضي): واقعة مصرفية تُسجَّل بتاريخها على الورقة، بلا
      قيد — الإيقاف نجح والالتزام كما هو (ذمة المورّد مفتوحة).
    - صُرف رغم الإيقاف: المال خرج فعلًا، فلا يبقى الشيك موقوفًا والدفاتر
      تقول لم يُصرف — يُسجَّل صرفًا كاملًا بتاريخ التقديم، وتُحفظ
      تعليمة الإيقاف وسببها في الملف للتدقيق.
    """
    Cheque.objects.select_for_update().get(pk=cheque.pk)
    cheque.refresh_from_db()
    _assert_cheque_in_scope(cheque, active_branch)
    if cheque.status != Cheque.Status.STOPPED:
        raise ValueError("تسجيل التقديم بعد الإيقاف للشيك الموقوف عن الصرف فقط.")
    presented_date = _parse_business_date(presented_date, label="تاريخ التقديم")
    if presented_date > clock_today():
        raise ValueError(f"تاريخ التقديم {presented_date} في المستقبل.")
    if cheque.issue_date is not None and presented_date < cheque.issue_date:
        raise ValueError(f"تاريخ التقديم {presented_date} يسبق تاريخ إصدار الشيك {cheque.issue_date}.")
    cheque.stop_presented_date = presented_date
    if not paid:
        cheque.save(update_fields=["stop_presented_date"])
        log_action(
            user=user,
            company=cheque.company,
            action="update",
            resource_type="cheque",
            object_id=cheque.pk,
            label=f"شيك {cheque.cheque_number} — {cheque.amount}",
            details={
                "event": "cheque_presented_after_stop",
                "presented_date": str(presented_date),
                "outcome": "RETURNED",
                "note": note,
            },
        )
        return cheque
    # صُرف رغم الإيقاف: يُخرج من حالة الإيقاف ثم يُسجَّل صرفًا فعليًا.
    cheque.status = (
        Cheque.Status.DUE
        if cheque.due_date is not None and cheque.due_date <= presented_date
        else Cheque.Status.PENDING
    )
    cheque.save(update_fields=["status", "stop_presented_date"])
    cheque = clear_cheque(
        cheque,
        user=user,
        treasury_account=treasury_account or cheque.treasury_account,
        clear_date=presented_date,
        confirm_negative_treasury=confirm_negative_treasury,
        active_branch=active_branch,
    )
    log_action(
        user=user,
        company=cheque.company,
        action="post",
        resource_type="cheque",
        object_id=cheque.pk,
        label=f"شيك {cheque.cheque_number} — {cheque.amount}",
        details={
            "event": "cheque_paid_despite_stop",
            "presented_date": str(presented_date),
            "stop_date": str(cheque.stop_date) if cheque.stop_date else None,
            "note": note,
        },
    )
    return cheque


def due_cheques(company):
    """الشيكات المستحقة اليوم + المتأخرة (بعد تحديث حالة الاستحقاق)."""
    refresh_due_cheques(company)
    today = clock_today()
    qs = Cheque.objects.filter(
        company=company,
        # بند ٤٩: الجزئي ما زال مستحقًا بباقيه فيدخل «يستحق اليوم».
        status__in=(Cheque.Status.DUE, Cheque.Status.PARTIAL),
    ).select_related("customer", "supplier", "treasury_account")
    # الشيك المودع للتحصيل وتجاوز تاريخ استحقاقه متأخر متابعةً: المال لم
    # يدخل بعد، وغيابه عن «المتأخر» كان يُخفيه عن المتابعة تمامًا (لا هو
    # معلّق ولا محصّل ولا متأخر). «المتأخر» يضم الحالتين، ويبقى الشيك في
    # خانة «مودع للتحصيل» أيضًا (أين الورقة؟ وهل تأخرت؟ سؤالان مختلفان).
    overdue = Cheque.objects.filter(
        company=company,
        status__in=(Cheque.Status.DUE, Cheque.Status.UNDER_COLLECTION, Cheque.Status.PARTIAL),
        due_date__lt=today,
    ).select_related("customer", "supplier", "treasury_account")
    return {
        "due_today": qs.filter(due_date=today),
        "overdue": overdue,
        # «منها»: الجزء المودع للتحصيل من المتأخر نفسه — خانة جزئية لا
        # رابعة، فمجموعها مع متأخرات DUE يساوي المتأخر بلا احتساب مرتين.
        # من يجمع «overdue + under_collection_overdue» يضاعف هذا الجزء.
        "under_collection_overdue": Cheque.objects.filter(
            company=company,
            status=Cheque.Status.UNDER_COLLECTION,
            due_date__lt=today,
        ).select_related("customer", "supplier", "treasury_account"),
        # الشيكات المودعة للتحصيل: لا معلّقة ولا محصّلة — خانة ثالثة.
        "under_collection": Cheque.objects.filter(
            company=company,
            status=Cheque.Status.UNDER_COLLECTION,
        ).select_related("customer", "supplier", "treasury_account"),
        "due_soon": Cheque.objects.filter(
            company=company,
            status__in=(Cheque.Status.PENDING, Cheque.Status.DUE, Cheque.Status.PARTIAL),
            due_date__gt=today,
            due_date__lte=today + datetime.timedelta(days=7),
        ).select_related("customer", "supplier", "treasury_account"),
    }
