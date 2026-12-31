"""منطق الخدمات العامة.

قواعد ثابتة:
- فاتورة الخدمة هي فاتورة مبيعات عادية مسودة تُنشأ بمسار retail
  نفسه، وتخضع لاعتمادها وترحيلها المعتادين — لا مسار فوترة ثانٍ.
- الخامة تُصرف من المخزون مرة واحدة عند التنفيذ بقيد تكلفة؛ بند
  الفاتورة بعدها إيراد فقط عبر منتج خدمة غير مخزني، فلا خصم ثانٍ.
- العقد الشهري يغطي قيمة الاشتراك؛ أجرة الساعات الفعلية لأمر بلا مبلغ ثابت تُفوتر في الدورة ولا تسقط صامتًا.
- توليد دورة موجودة يعيدها كما هي ولا ينشئ فاتورة ثانية.
"""

import calendar
import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django.db import transaction
from django.db.models import Count, Q, Sum
from django.utils import timezone

from accounting.services import (
    post_journal,
    reverse_journal,
    services_revenue_account,
    work_in_progress_account,
)
from audit.services import log_action
from core.clock import today as clock_today
from core.permissions import branch_scope_q
from retail.accounts import ProductAccountResolver
from retail.costing import consume_stock, receive_stock
from retail.models import Product, SalesInvoice, StockMovement
from retail.serializers import SalesInvoiceSerializer
from retail.tracking import consume_batch, sell_serials, validate_batch_for_sale, validate_serials_for_sale

from .models import ServiceBillingCycle, ServiceContract, ServiceOrder, ServiceWorkOrderMaterial

CENT = Decimal("0.01")
OPEN_ORDER_STATUSES = (
    ServiceOrder.Status.DRAFT,
    ServiceOrder.Status.ASSIGNED,
    ServiceOrder.Status.IN_PROGRESS,
)


def _money(value) -> Decimal:
    return Decimal(str(value or "0")).quantize(CENT, rounding=ROUND_HALF_UP)


def _log(user, company, action, resource_type, obj, label, details=None):
    details = dict(details or {})
    if action not in {"create", "update", "delete", "post", "reverse", "reopen"}:
        details.setdefault("event", action)
        action = "create" if action.startswith("generate") else "update"
    log_action(
        user=user,
        company=company,
        action=action,
        resource_type=resource_type,
        object_id=obj.pk,
        label=label,
        details=details,
    )


# ---------------------------------------------------------------------------
# العقود
# ---------------------------------------------------------------------------


@transaction.atomic
def activate_contract(contract_id, actor=None) -> ServiceContract:
    contract = ServiceContract.objects.select_for_update().get(pk=contract_id)
    if contract.status != ServiceContract.Status.DRAFT:
        raise ValueError("لا يمكن تفعيل عقد ليس مسودة.")
    if contract.customer_id is None:
        raise ValueError("العقد يحتاج عميلًا قبل التفعيل.")
    if contract.branch_id is None:
        raise ValueError("العقد يحتاج فرعًا قبل التفعيل.")
    if is_subscription(contract):
        if contract.start_date is None:
            raise ValueError("عقد الاشتراك يحتاج تاريخ بدء.")
        if contract.price <= 0:
            monthly = contract.billing_mode == ServiceContract.BillingMode.MONTHLY
            raise ValueError(f"عقد الاشتراك يحتاج قيمة {'شهرية' if monthly else 'سنوية'} أكبر من صفر.")
    contract.status = ServiceContract.Status.ACTIVE
    contract.save(update_fields=["status", "updated_at"])
    _log(actor, contract.company, "activate", "service_contract", contract, contract.title)
    return contract


@transaction.atomic
def complete_contract(contract_id, actor=None) -> ServiceContract:
    contract = ServiceContract.objects.select_for_update().get(pk=contract_id)
    if contract.status != ServiceContract.Status.ACTIVE:
        raise ValueError("لا يمكن إكمال عقد ليس نشطًا.")
    if contract.orders.filter(status__in=OPEN_ORDER_STATUSES).exists():
        raise ValueError("العقد له أوامر شغل مفتوحة — أنهِها أو ألغِها أولًا.")
    # SVC: الإكمال كان يمرّ بأمر «منفذ» غير مفوتر — لا مفتوح فيُمنع، ولا
    # مفوتر فيُحسب. وبعد الإكمال لا دورة جديدة تُولَّد (الدورة القائمة
    # تُرجَع كما هي، والفوترة المنفردة ترفض «مغطى باشتراك شهري»)، فيبقى
    # إيراد أمر الشغل ضائعًا بلا مسار. نفس حارس الإلغاء والإنهاء.
    if contract.orders.filter(status=ServiceOrder.Status.DONE, sales_invoice__isnull=True).exists():
        raise ValueError(
            "العقد له أوامر منفذة غير مفوترة — فوترها (أو ألغِها) قبل إكمال العقد، وإلا بقي إيرادها بلا مسار فوترة."
        )
    if is_subscription(contract) and contract.end_date is None:
        raise ValueError("عقد الاشتراك يحتاج تاريخ انتهاء قبل الإكمال حتى لا تُولَّد فواتير بعده.")
    contract.status = ServiceContract.Status.COMPLETED
    contract.save(update_fields=["status", "updated_at"])
    _log(actor, contract.company, "complete", "service_contract", contract, contract.title)
    return contract


@transaction.atomic
def cancel_contract(contract_id, actor=None) -> ServiceContract:
    contract = ServiceContract.objects.select_for_update().get(pk=contract_id)
    if contract.status not in (ServiceContract.Status.DRAFT, ServiceContract.Status.ACTIVE):
        raise ValueError("لا يمكن إلغاء عقد في هذه الحالة.")
    if contract.billing_cycles.exclude(status=ServiceBillingCycle.Status.CANCELLED).exists():
        raise ValueError("العقد له دورات فوترة مولّدة — لا يمكن إلغاؤه.")
    if contract.orders.filter(status=ServiceOrder.Status.INVOICED).exists():
        raise ValueError("العقد له أوامر مفوترة — لا يمكن إلغاؤه.")
    # أمر «منفذ» غير مفوتر ليس مفتوحًا ولا مفوترًا، فكان الإلغاء يمرّ
    # ويتركه بلا مسار فوترة: توليد الدورة يرفض عقدًا ملغى، فلا يُفوتر أبدًا.
    if contract.orders.filter(status=ServiceOrder.Status.DONE, sales_invoice__isnull=True).exists():
        raise ValueError("العقد له أوامر منفذة غير مفوترة — فوترها (أو ألغِها) قبل إلغاء العقد.")
    if contract.orders.filter(status__in=OPEN_ORDER_STATUSES).exists():
        raise ValueError("العقد له أوامر شغل مفتوحة — ألغِها أولًا.")
    contract.status = ServiceContract.Status.CANCELLED
    contract.save(update_fields=["status", "updated_at"])
    _log(actor, contract.company, "cancel", "service_contract", contract, contract.title)
    return contract


@transaction.atomic
def renew_contract(contract_id, *, start_date=None, price=None, end_date=None, actor=None) -> ServiceContract:
    """تجديد عقد بسعر جديد: عقد جديد يبدأ بعد نهاية القديم، والقديم ينتهي.

    تعديل سعر العقد القائم ممنوع بعد أول دورة فوترة (الفاتورة الصادرة
    تقول 1,000 والعقد يقول 1,200). التجديد الصحيح: عقد جديد بسعر جديد
    وتواريخ جديدة، مربوط بالقديم بـ`renewed_from` — فيبقى تاريخ السعرين
    محفوظًا في التقارير بدل أن يُمحى الأول.
    """
    contract = (
        ServiceContract.objects.select_for_update(of=("self",))
        .select_related("company", "branch", "customer")
        .get(pk=contract_id)
    )
    if contract.status not in (ServiceContract.Status.ACTIVE, ServiceContract.Status.COMPLETED):
        raise ValueError("لا يُجدَّد عقد مسودة أو ملغي أو منتهٍ بتسوية.")
    if contract.renewals.exists():
        raise ValueError("هذا العقد جُدِّد بالفعل — عدّل العقد الجديد بدل تجديد مزدوج.")
    new_start = start_date
    if isinstance(new_start, str):
        new_start = datetime.date.fromisoformat(new_start)
    if new_start is None:
        if contract.end_date is None:
            raise ValueError("العقد بلا تاريخ انتهاء — حدّد تاريخ بداية التجديد.")
        new_start = contract.end_date + datetime.timedelta(days=1)
    if isinstance(end_date, str):
        end_date = datetime.date.fromisoformat(end_date)
    new_price = contract.price if price in (None, "") else Decimal(str(price))
    if not new_price.is_finite() or new_price < 0:
        raise ValueError("سعر التجديد غير صحيح.")
    if new_price <= 0 and is_subscription(contract):
        raise ValueError("تجديد اشتراك دوري يحتاج قيمة أكبر من صفر.")
    # تجديد يبدأ داخل فترة سبق توليد دورتها في العقد الحالي: العقد القديم
    # ينتهي قبل بداية الجديد، لكن دورته المولّدة تغطي الشهر كاملًا — فتُفوتر
    # الأيام المشتركة مرتين (دورة القديم كاملة + دورة الجديد من تاريخ البدء).
    billed = (
        contract.billing_cycles.exclude(status=ServiceBillingCycle.Status.CANCELLED)
        .filter(period_end__gte=new_start)
        .order_by("period_start")
        .first()
    )
    if billed is not None:
        raise ValueError(
            f"التجديد يبدأ {new_start} داخل فترة مولّدة للعقد الحالي "
            f"({billed.period_start} — {billed.period_end}) — الشهر مفوتر بالفعل. "
            f"ابدأ التجديد بعد {billed.period_end} أو ألغِ الدورة أولًا."
        )
    # القديم ينتهي قبل بداية الجديد بيوم: لا فترة مشتركة تُفوتر مرتين.
    old_end = new_start - datetime.timedelta(days=1)
    if contract.start_date is not None and old_end < contract.start_date:
        raise ValueError("تاريخ بداية التجديد يسبق بداية العقد الأصلي.")
    renewed = ServiceContract.objects.create(
        company=contract.company,
        branch=contract.branch,
        customer=contract.customer,
        # عملة العقد تورَّث: تجديد عقد بالدولار كان يولّد عقدًا بلا عملة،
        # فتعود فاتورة الدورة إلى عملة الشركة بسعر يوم الفوترة — نفس العيب
        # الذي أغلقه MH-096 على العقد الأصلي، يعود من باب التجديد.
        currency=contract.currency,
        title=contract.title,
        service_type=contract.service_type,
        category=contract.category,
        description=contract.description,
        start_date=new_start,
        end_date=end_date,
        billing_mode=contract.billing_mode,
        price=new_price,
        hourly_rate=contract.hourly_rate,
        tax_rate=contract.tax_rate,
        billing_day=contract.billing_day,
        status=ServiceContract.Status.DRAFT,
        notes=f"تجديد عن العقد {contract.pk}",
        renewed_from=contract,
        created_by=actor,
    )
    update_fields = ["updated_at"]
    if contract.end_date is None or contract.end_date != old_end:
        contract.end_date = old_end
        update_fields.append("end_date")
    # العقد القديم ينتهي: لا يبقى نشطًا بعد بداية الجديد وفترته انتهت.
    if (
        contract.status == ServiceContract.Status.ACTIVE
        and not contract.orders.filter(status__in=OPEN_ORDER_STATUSES).exists()
    ):
        contract.status = ServiceContract.Status.COMPLETED
        update_fields.append("status")
    contract.save(update_fields=update_fields)
    _log(
        actor,
        contract.company,
        "renew",
        "service_contract",
        renewed,
        renewed.title,
        {"renewed_from": contract.pk, "price": str(new_price), "start_date": str(new_start)},
    )
    return renewed


@transaction.atomic
def terminate_contract(contract_id, *, termination_date, reason="", actor=None) -> dict:
    """إنهاء عقد اشتراك منتصف الفترة بتسوية إشعار دائن على الأيام غير المستخدمة.

    التسوية بالتناسب الزمني بالأيام على قيمة الشهر: (أيام غير مستخدمة ÷
    أيام الفترة) × قيمة الدورة، وتُردّ **بإشعار دائن على فاتورة الدورة
    نفسها** (مرتجع بند خدمة) لا بفاتورة سالبة ولا قيد يدوي — فينخفض إيراد
    الخدمة (4100) وتنخفض ذمة العميل معًا، وتظهر في الأعمار وكشف العميل.
    فاتورة مسدّدة كليًا أو جزئيًا: ما زاد عن الذمة المستحقة يتحول إلى
    مقدمة عميل (2140) بدل قلب 1100 سالبًا — يُخصم من فاتورة لاحقة أو
    يُردّ بمستند رد مقدمة، ولا يخرج نقد صامتًا من خزينة لم يخترها أحد.
    """
    contract = (
        ServiceContract.objects.select_for_update(of=("self",))
        .select_related("company", "branch", "customer")
        .get(pk=contract_id)
    )
    if contract.status != ServiceContract.Status.ACTIVE:
        raise ValueError("لا يُنهى بتسوية إلا عقد نشط.")
    if not is_subscription(contract):
        raise ValueError("التسوية للاشتراك الدوري (شهري أو سنوي) فقط — العقد لمرة واحدة يُكمل أو يُلغى.")
    if isinstance(termination_date, str):
        termination_date = datetime.date.fromisoformat(termination_date)
    if termination_date is None:
        raise ValueError("حدّد تاريخ الإنهاء.")
    if contract.start_date is not None and termination_date < contract.start_date:
        raise ValueError("تاريخ الإنهاء يسبق بداية العقد.")
    if contract.end_date is not None and termination_date > contract.end_date:
        raise ValueError("تاريخ الإنهاء بعد نهاية العقد — العقد منتهٍ أصلًا.")
    # SVC-2: الإنهاء كان يتجاهل ما بعد شهر الإنهاء — دورات مولّدة بعده
    # تُفوتر على عميل أنهى الخدمة، وأوامر مفتوحة/منفذة تبقى بلا مسار.
    if contract.orders.filter(status__in=OPEN_ORDER_STATUSES).exists():
        raise ValueError("العقد له أوامر شغل مفتوحة — أنهِها أو ألغِها قبل الإنهاء.")
    if contract.orders.filter(status=ServiceOrder.Status.DONE, sales_invoice__isnull=True).exists():
        raise ValueError("العقد له أوامر منفذة غير مفوترة — فوترها قبل الإنهاء وإلا بقيت بلا مسار فوترة.")
    future_cycles = list(
        contract.billing_cycles.filter(period_start__gt=termination_date)
        .exclude(status=ServiceBillingCycle.Status.CANCELLED)
        .order_by("period_start")
    )
    if any(cycle.sales_invoice_id is not None for cycle in future_cycles):
        raise ValueError("فيه دورات فوترة بعد تاريخ الإنهاء ولها فاتورة — اعكس أو أشعر دائنًا لها قبل الإنهاء.")
    cycle = (
        ServiceBillingCycle.objects.select_for_update()
        .filter(
            contract=contract,
            period_start__lte=termination_date,
            period_end__gte=termination_date,
        )
        .exclude(status=ServiceBillingCycle.Status.CANCELLED)
        .first()
    )
    if cycle is None:
        raise ValueError("لا دورة فوترة لهذا الشهر — ولّد دورة الشهر أولًا ثم أنهِ العقد بتسوية.")
    invoice = cycle.sales_invoice
    if invoice is None or invoice.status != SalesInvoice.Status.POSTED:
        raise ValueError("فاتورة دورة الإنهاء غير مرحّلة — رحّل الفاتورة أولًا حتى يكون للإشعار الدائن أصل.")
    days_in_period = (cycle.period_end - cycle.period_start).days + 1
    used_days = (termination_date - cycle.period_start).days + 1
    unused_days = max(days_in_period - used_days, 0)
    settlement = _money(cycle.amount * Decimal(unused_days) / Decimal(days_in_period)) if unused_days else Decimal("0")
    credit_note = None
    if settlement > 0:
        credit_note = _credit_note_for_cycle(invoice, settlement, termination_date, actor=actor, reason=reason)
    contract.status = ServiceContract.Status.TERMINATED
    contract.termination_date = termination_date
    if contract.end_date is None or contract.end_date > termination_date:
        contract.end_date = termination_date
    contract.save(update_fields=["status", "termination_date", "end_date", "updated_at"])
    # الدورات المستقبلية المولّدة بلا فاتورة تُلغى مع الإنهاء: بقاؤها
    # «مولّدة» يعني فوترة شهر بعد انتهاء الخدمة.
    for future_cycle in future_cycles:
        future_cycle.status = ServiceBillingCycle.Status.CANCELLED
        future_cycle.save(update_fields=["status"])
    _log(
        actor,
        contract.company,
        "terminate",
        "service_contract",
        contract,
        contract.title,
        {
            "termination_date": str(termination_date),
            "settlement": str(settlement),
            "credit_note": credit_note.pk if credit_note is not None else None,
            "reason": reason or "",
        },
    )
    return {"contract": contract, "settlement": settlement, "credit_note": credit_note}


def _credit_note_for_cycle(invoice, amount, credit_date, *, actor=None, reason=""):
    """إشعار دائن على فاتورة دورة خدمة: مرتجع بند خدمة بقيمة الجزء غير المستخدم."""
    from retail.models import SalesReturn, SalesReturnLine
    from retail.services import compute_return_totals, post_sales_return

    line = invoice.lines.filter(product__is_service=True).first() or invoice.lines.first()
    if line is None:
        raise ValueError("فاتورة الدورة بلا بنود — لا يمكن إصدار إشعار دائن.")
    credit = SalesReturn.objects.create(
        company=invoice.company,
        branch=invoice.branch,
        customer=invoice.customer,
        sales_invoice=invoice,
        return_date=credit_date,
        notes=(f"إشعار دائن — إنهاء عقد خدمة قبل نهاية الفترة: {reason or 'تسوية أيام غير مستخدمة'}")[:500],
        created_by=actor,
    )
    SalesReturnLine.objects.create(
        sales_return=credit,
        product=line.product,
        invoice_line=line,
        quantity=Decimal("1"),
        unit_price=amount,
        tax_rate=line.tax_rate,
        discount_amount=Decimal("0"),
    )
    compute_return_totals(credit)
    credit.save(
        update_fields=[
            "subtotal",
            "discount_total",
            "adjustments_total",
            "adjustments_tax_total",
            "adjustments_detail",
            "tax_total",
            "total",
        ]
    )
    return post_sales_return(credit, created_by=actor, excess_to_customer_advance=True)


# ---------------------------------------------------------------------------
# أوامر الشغل والتنفيذ
# ---------------------------------------------------------------------------


def _locked_order(order_id) -> ServiceOrder:
    return (
        ServiceOrder.objects.select_for_update(of=("self",))
        .select_related("company", "branch", "customer", "contract", "technician")
        .get(pk=order_id)
    )


@transaction.atomic
def assign_order(order_id, technician, actor=None) -> ServiceOrder:
    order = _locked_order(order_id)
    if order.status not in (ServiceOrder.Status.DRAFT, ServiceOrder.Status.ASSIGNED):
        raise ValueError("لا يمكن إسناد أمر شغل في هذه الحالة.")
    if technician is None:
        raise ValueError("اختر الفني.")
    if technician.company_id != order.company_id:
        raise ValueError("الفني يجب أن يتبع نفس الشركة.")
    if order.branch_id and technician.branch_id and technician.branch_id != order.branch_id:
        raise ValueError("الفني يجب أن يتبع نفس فرع أمر الشغل.")
    if technician.status in ("resigned", "retired"):
        raise ValueError("لا يمكن إسناد أمر شغل لموظف مستقيل أو متقاعد.")
    order.technician = technician
    order.status = ServiceOrder.Status.ASSIGNED
    order.save(update_fields=["technician", "status", "updated_at"])
    _log(actor, order.company, "assign", "service_order", order, order.title, {"technician": technician.pk})
    return order


@transaction.atomic
def start_order(order_id, actor=None) -> ServiceOrder:
    order = _locked_order(order_id)
    if order.status != ServiceOrder.Status.ASSIGNED:
        raise ValueError("لا يمكن بدء أمر شغل غير مُسند.")
    if order.technician_id is None:
        raise ValueError("أمر الشغل يحتاج فنيًا قبل البدء.")
    order.status = ServiceOrder.Status.IN_PROGRESS
    order.save(update_fields=["status", "updated_at"])
    _log(actor, order.company, "start", "service_order", order, order.title)
    return order


@transaction.atomic
def consume_order_materials(order_id, actor=None, material_ids=None, issue_date=None) -> list[ServiceWorkOrderMaterial]:
    """صرف الخامات غير المصروفة مرة واحدة بتاريخ الصرف الفعلي؛ إعادة الاستدعاء بلا أثر."""
    issue_date = issue_date or clock_today()
    if isinstance(issue_date, str):
        issue_date = datetime.date.fromisoformat(issue_date)
    order = _locked_order(order_id)
    if order.status in (ServiceOrder.Status.INVOICED, ServiceOrder.Status.CANCELLED):
        raise ValueError("لا يمكن صرف خامات لأمر مفوتر أو ملغي.")
    if order.branch_id is None:
        raise ValueError("أمر الشغل يحتاج فرعًا قبل صرف الخامات.")
    qs = (
        ServiceWorkOrderMaterial.objects.select_for_update(of=("self",))
        .select_related("product", "warehouse", "location", "batch")
        .filter(order=order, consumed=False)
        .order_by("id")
    )
    if material_ids:
        qs = qs.filter(pk__in=material_ids)
    materials = list(qs)
    consumed_now = []
    for material in materials:
        material.full_clean()
        warehouse = material.warehouse
        if warehouse is None and material.location_id:
            warehouse = material.location.warehouse
        serial_rows = []
        tracking = material.product.tracking_mode
        if tracking == Product.TrackingMode.BATCH:
            validate_batch_for_sale(
                material.batch, product=material.product, branch=order.branch, quantity=material.quantity
            )
        elif tracking == Product.TrackingMode.SERIAL:
            serial_rows = validate_serials_for_sale(
                company=order.company,
                branch=order.branch,
                product=material.product,
                serial_numbers=list(material.serial_numbers or []),
            )
            if len(serial_rows) != int(material.quantity) or Decimal(len(serial_rows)) != material.quantity:
                raise ValueError(
                    f"عدد السيريالات للخامة {material.product.name} لا يساوي الكمية ({material.quantity})."
                )
        total_cost = consume_stock(
            company=order.company,
            branch=order.branch,
            product=material.product,
            quantity=material.quantity,
            kind=StockMovement.Kind.SERVICE_ISSUE,
            source_type="service_work_order_material",
            source_id=material.pk,
            created_by=actor,
            warehouse=warehouse,
            location=material.location,
            # تاريخ الحركة = تاريخ قيد الصرف نفسه: بلا ذلك يُصرف بتاريخ اليوم
            # ويُرحّل القيد بتاريخ الصرف المُدخل، فيختلف تاريخ حركة المخزون
            # عن تاريخ القيد ويضيع تقييم المخزون في نهاية الشهر (MH-010).
            movement_date=issue_date,
        )
        if tracking == Product.TrackingMode.BATCH:
            consume_batch(
                material.batch, material.quantity, product=material.product, branch=order.branch, company=order.company
            )
        elif tracking == Product.TrackingMode.SERIAL:
            sell_serials(serial_rows)
        journal = None
        if total_cost > 0:
            # الحساب المدين يتحدد من موضع التكلفة فعلًا وقت الصرف: تكلفة أمر
            # لم يُنجز بعد = أعمال تحت التنفيذ (1240)، لا مصروف فوري (5000)،
            # فصرف خامة في ديسمبر وإيرادها في يناير كان يحمّل ديسمبر تكلفة
            # عمل لم يُسلَّم (M-101). أما خامة تُصرف بعد إنجاز الأمر فتكلفتها
            # مصروف وقته، فتُقيَّد على حساب تكلفة الصنف مباشرة: تحويل
            # الإنجاز وقع قبلها فلن يعود إلى ١٢٤٠ ليُقفلها، وكانت تبقى
            # هناك بلا مصروف ولا قفل.
            cost_account = (
                ProductAccountResolver(order.company).account(material.product, "cogs_account")
                if order.status == ServiceOrder.Status.DONE
                else work_in_progress_account(order.company)
            )
            journal = post_journal(
                company=order.company,
                entry_date=issue_date,
                description=f"صرف خامة لأمر شغل خدمة — {order.title}",
                lines=[
                    {
                        "account": cost_account,
                        "debit": total_cost,
                        "credit": Decimal("0"),
                    },
                    {
                        # خروج الخامة من حساب مخزون صنفها (منتج ← فئة ← ١٢٠٠)
                        # لا من ١٢٠٠ الجذر.
                        "account": ProductAccountResolver(order.company).account(material.product, "inventory_account"),
                        "debit": Decimal("0"),
                        "credit": total_cost,
                    },
                ],
                source_type="service_material_issue",
                source_id=str(material.pk),
                created_by=actor,
                branch=order.branch,
            )
        material.consumed = True
        material.consumed_at = timezone.now()
        material.total_cost = _money(total_cost)
        material.unit_cost = (total_cost / material.quantity).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        material.journal_entry = journal
        material.save(
            update_fields=["consumed", "consumed_at", "total_cost", "unit_cost", "journal_entry", "updated_at"]
        )
        consumed_now.append(material)
    if consumed_now:
        _log(
            actor,
            order.company,
            "consume_materials",
            "service_order",
            order,
            order.title,
            {"materials": [m.pk for m in consumed_now]},
        )
    return consumed_now


def _accounting_completion_date(order):
    """التاريخ المحاسبي لإنجاز الأمر.

    `completed_date` هو المصدر؛ الصفوف القديمة (قبل إدخال الحقل) بلا تاريخ
    محاسبي، فنرجع تاريخ `completed_at` المحلي **كتقريب** لا كحقيقة: وقت
    التسجيل قد يختلف عن يوم التنفيذ، فمن يراجع بيانات قديمة يعرف أن تاريخ
    الإنجاز فيها تقريبي. هذا التعليق هو التوثيق المقصود.
    """
    if order.completed_date is not None:
        return order.completed_date
    if order.completed_at is not None:
        return timezone.localtime(order.completed_at).date()
    return None


@transaction.atomic
def complete_order(
    order_id, *, actual_hours=None, completion_notes=None, completed_date=None, actor=None
) -> ServiceOrder:
    order = _locked_order(order_id)
    if order.status == ServiceOrder.Status.DONE:
        # إعادة إرسال الإنجاز آمنة: تصرف أي خامة متبقية فقط، بلا تكرار.
        consume_order_materials(order.pk, actor=actor)
        return _locked_order(order.pk)
    if order.status != ServiceOrder.Status.IN_PROGRESS:
        raise ValueError("لا يمكن إنجاز أمر شغل ليس قيد التنفيذ.")
    checklist = order.checklist or []
    unfinished = [item.get("title") or "مهمة" for item in checklist if isinstance(item, dict) and not item.get("done")]
    if unfinished:
        raise ValueError(f"قائمة المهام غير مكتملة: {', '.join(unfinished[:5])}.")
    if actual_hours is not None:
        try:
            actual_hours = Decimal(str(actual_hours))
        except (InvalidOperation, ValueError):
            raise ValueError("ساعات التنفيذ غير صحيحة.") from None
        # Decimal يقبل NaN وInfinity: NaN يفجّر المقارنة بـ500،
        # وInfinity يُخزَّن ويفسد تقرير الساعات.
        if not actual_hours.is_finite():
            raise ValueError("ساعات التنفيذ غير صحيحة.")
        if actual_hours < 0:
            raise ValueError("ساعات التنفيذ لا يمكن أن تكون سالبة.")
        # سقف معقول للساعات: ٢٤ ساعة × عدد أيام الأمر حتى اليوم. بلا سقف،
        # خطأ إدخال واحد (١٠٠ ساعة بدل ١٠) يُفوتر بلا تنبيه ويُحمَّل على
        # العميل. السقف سخي (أمر اليوم = ٢٤ ساعة) فلا يمنع عملًا حقيقيًا،
        # ويرفض الواضح فقط (M-106).
        start_day = order.order_date or order.scheduled_date or clock_today()
        elapsed_days = max((clock_today() - start_day).days + 1, 1)
        hours_cap = Decimal(elapsed_days * 24)
        if actual_hours > hours_cap:
            raise ValueError(
                f"ساعات التنفيذ ({actual_hours}) تتجاوز السقف المعقول ({hours_cap} ساعة = "
                f"٢٤ ساعة × {elapsed_days} يوم من تاريخ الأمر) — راجع الرقم."
            )
        order.actual_hours = actual_hours
    if completion_notes is not None:
        order.completion_notes = str(completion_notes)
    # التاريخ المحاسبي: افتراضيًا «النهاردة» من الساعة المركزية، ويُدخَل
    # صراحةً عند التسجيل المتأخر (أمر اتنفّذ ١٠ يناير واتسجّل ٣١ يناير).
    # لا مستقبل ولا تاريخ يسبق اليوم المجدول للأمر؛ والفترة المقفولة
    # يمنعها post_journal عند ترحيل قيد التكلفة.
    accounting_date = completed_date or clock_today()
    if accounting_date > clock_today():
        raise ValueError(f"تاريخ الإنجاز ({accounting_date}) في المستقبل — لا يُسجَّل تنفيذ لم يحدث.")
    earliest = order.order_date or order.scheduled_date
    if earliest is not None and accounting_date < earliest:
        raise ValueError(f"تاريخ الإنجاز ({accounting_date}) يسبق تاريخ الأمر ({earliest}) — راجع التاريخ.")
    consume_order_materials(order.pk, actor=actor)
    order.status = ServiceOrder.Status.DONE
    order.completed_at = timezone.now()
    order.completed_date = accounting_date
    order.save(
        update_fields=["actual_hours", "completion_notes", "status", "completed_at", "completed_date", "updated_at"]
    )
    # الإنجاز هو لحظة الاعتراف بالتكلفة: تُنقل خامات الأمر من أعمال تحت
    # التنفيذ (1240) إلى تكلفة الخدمة (5000) بقيد واحد.
    _transfer_order_wip(order, actor=actor)
    _log(actor, order.company, "complete", "service_order", order, order.title)
    return order


def _transfer_order_wip(order, *, actor=None, to_wip=False):
    """نقل تكلفة خامات الأمر بين 1240 (أعمال تحت التنفيذ) وحساب تكلفة الصنف.

    to_wip=True عند إعادة الفتح (5000 ← 1240)، وإلا عند الإنجاز (1240 ← 5000).
    المبلغ = مجموع تكلفة الخامات المصروفة على الأمر، وقيد واحد بالمبلغ
    كله مربوط بالأمر في وصفه ليُراجَع لاحقًا.
    """
    materials = [
        material
        for material in order.materials.filter(consumed=True).select_related("product")
        if (material.total_cost or Decimal("0")) > 0
    ]
    total = _money(sum((material.total_cost or Decimal("0")) for material in materials))
    if total <= 0:
        return None
    wip = work_in_progress_account(order.company)
    # تكلفة الخامات تُنقل إلى حساب تكلفة كل صنف (منتج ← فئة ← ٥٠٠٠) لا إلى
    # ٥٠٠٠ الجذر: أمر فيه خامة لها حساب تكلفة مخصص كان يجمّع تكلفتها في
    # الجذر، فيظهر ٥٠٠٠ أعلى وحساب الصنف صفرًا.
    cost_entries = [(material.product, material.total_cost or Decimal("0")) for material in materials]
    resolver = ProductAccountResolver(order.company)
    if to_wip:
        lines = [
            {"account": wip, "debit": total, "credit": Decimal("0")},
            *resolver.lines(cost_entries, field="cogs_account", side="credit", branch=order.branch),
        ]
        description = f"إعادة فتح أمر شغل — إرجاع تكلفة الخامات إلى أعمال تحت التنفيذ: {order.title}"
    else:
        lines = [
            *resolver.lines(cost_entries, field="cogs_account", side="debit", branch=order.branch),
            {"account": wip, "debit": Decimal("0"), "credit": total},
        ]
        description = f"إنجاز أمر شغل — تحويل تكلفة الخامات من أعمال تحت التنفيذ: {order.title}"
    entry = post_journal(
        company=order.company,
        # تاريخ القيد = تاريخ الإنجاز المحاسبي لا تاريخ اليوم: تكلفة أمر
        # اتنفّذ في يناير لا تنزل في ديسمبر. (كان clock_today() فتنفصل
        # التكلفة عن الإيراد في التقارير الشهرية.)
        entry_date=_accounting_completion_date(order) or clock_today(),
        description=description,
        lines=lines,
        source_type="service_wip_transfer",
        source_id=str(order.pk),
        created_by=actor,
        branch=order.branch,
    )
    _log(
        actor,
        order.company,
        "transfer_wip",
        "service_order",
        order,
        order.title,
        {"amount": str(total), "to_wip": to_wip, "journal": entry.pk},
    )
    return entry


@transaction.atomic
def reopen_order(order_id, actor=None) -> ServiceOrder:
    order = _locked_order(order_id)
    if order.status == ServiceOrder.Status.INVOICED or order.sales_invoice_id:
        raise ValueError("لا يمكن إعادة فتح أمر مفوتر — اعكس الفاتورة وحرّر الأمر أولًا.")
    if order.status != ServiceOrder.Status.DONE:
        raise ValueError("لا يمكن إعادة فتح أمر ليس منفذًا.")
    order.status = ServiceOrder.Status.IN_PROGRESS
    order.completed_at = None
    order.completed_date = None
    order.save(update_fields=["status", "completed_at", "completed_date", "updated_at"])
    # إعادة الفتح تُرجع التكلفة إلى أعمال تحت التنفيذ: الأمر صار غير منجز
    # فلا تبقى تكلفته مصروفًا في شهر سابق لإنجازه.
    _transfer_order_wip(order, actor=actor, to_wip=True)
    _log(actor, order.company, "reopen", "service_order", order, order.title)
    return order


def _material_cost_account(order, material, *, resolver=None):
    """الحساب الذي يحمل تكلفة الخامة المصروفة الآن.

    التكلفة تتبع حالة الأمر، لأن كل حركة على مسار الأمر تحفظ هذا الترتيب:
    الصرف يُقيَّد على ١٢٤٠ ما دام الأمر غير منجز، والإنجاز ينقل تكلفة كل
    الخامات المصروفة إلى حساب التكلفة، وإعادة الفتح تُرجعها إلى ١٢٤٠.
    فحيث ما وقفت حالة الأمر، تكلفة الخامة معها — والردّ يخرج من هناك.
    """
    resolver = resolver or ProductAccountResolver(order.company)
    if order.status == ServiceOrder.Status.DONE:
        return resolver.account(material.product, "cogs_account")
    return work_in_progress_account(order.company)


@transaction.atomic
def return_order_material(order_id, material_id, *, quantity=None, reason="", actor=None) -> ServiceWorkOrderMaterial:
    """ردّ خامة مصروفة من أمر شغل — تعود للمخزون بتكلفة الصرف ويُعكس قيدها.

    الصرف كان ذا اتجاه واحد: خامة صُرفت بالخطأ أو زادت عن الحاجة لا
    سبيل لردّها من الموديول، فتبقى تكلفتها محمّلة على الأمر وعلى 5000
    ومخزونها ناقصًا بلا مستند. الردّ يعكس القيد (كليًا بعكس قيد الصرف
    قبل الإنجاز، وبقيد تصحيح مخزون/الحساب الذي يحمل التكلفة جزئيًا أو
    بعد الإنجاز) ويعيد الكمية بتكلفة الصرف نفسها لا بتكلفة اليوم.
    """
    order = _locked_order(order_id)
    material = (
        ServiceWorkOrderMaterial.objects.select_for_update(of=("self",))
        .select_related("product", "warehouse", "location", "batch")
        .filter(pk=material_id, order=order)
        .first()
    )
    if material is None:
        raise ValueError("الخامة لا تخص أمر الشغل هذا.")
    if not material.consumed:
        raise ValueError("الخامة غير مصروفة — لا شيء يُردّ.")
    if order.status == ServiceOrder.Status.INVOICED or order.sales_invoice_id:
        raise ValueError("أمر الشغل مفوتر — اعكس الفاتورة وحرّر الأمر قبل ردّ الخامة.")
    if order.status == ServiceOrder.Status.CANCELLED:
        raise ValueError("أمر الشغل ملغي.")
    returned_qty = material.quantity if quantity in (None, "") else Decimal(str(quantity))
    if not returned_qty.is_finite() or returned_qty <= 0:
        raise ValueError("كمية الردّ يجب أن تكون أكبر من صفر.")
    if returned_qty > material.quantity:
        raise ValueError(f"كمية الردّ ({returned_qty}) أكبر من المصروف ({material.quantity}).")
    warehouse = material.warehouse
    if warehouse is None and material.location_id:
        warehouse = material.location.warehouse
    if warehouse is None:
        raise ValueError("الخامة بلا مخزن — لا يمكن إعادة الكمية إليه.")
    unit_cost = material.unit_cost or Decimal("0")
    cost = _money(returned_qty * unit_cost)
    full_return = returned_qty == material.quantity
    # الردّ يخرج من الحساب الذي دخلت منه التكلفة فعلًا. قبل الإصلاح كان
    # يخرج من ٥٠٠٠ دائمًا فيبقى المبلغ كاملًا في ١٢٤٠ ويظهر ٥٠٠٠ دائنًا بلا
    # مصروف في الردّ الجزئي قبل الإنجاز، ويعكس قيد الصرف وحده في الردّ
    # الكامل بعده فيبقى تحويل ١٢٤٠←٥٠٠٠ قائمًا: ١٢٤٠ سالب وتكلفة في ٥٠٠٠
    # والمخزون رجع.
    resolver = ProductAccountResolver(order.company)
    cost_account = _material_cost_account(order, material, resolver=resolver)
    cost_in_expense = cost_account.pk == resolver.account(material.product, "cogs_account").pk
    # إعادة للمخزون بنفس نوع دفتر أوامر الشغل وبإشارة موجبة (الكمية في
    # الحركة موقعة: موجب = دخول)، فالسجل يقول من أين رجعت الكمية.
    receive_stock(
        company=order.company,
        branch=order.branch,
        product=material.product,
        quantity=returned_qty,
        unit_cost=unit_cost,
        kind=StockMovement.Kind.SERVICE_ISSUE,
        source_type="service_material_return",
        source_id=str(material.pk),
        created_by=actor,
        warehouse=warehouse,
        location=material.location,
        batch=material.batch,
        movement_date=clock_today(),
    )
    if cost > 0:
        # الردّ الكامل قبل الإنجاز يعكس قيد الصرف نفسه: المخزون يرجع
        # بالتكلفة نفسها و١٢٤٠ يُقفل، والقيد الأصلي يُعلَّم معكوسًا. أما
        # بعد الإنجاز فلا يُعكس قيد الصرف (تكلفة الخامة لم تعد في ١٢٤٠)،
        # بل قيد تصحيح واحد: مخزون مدين / الحساب الذي يحمل التكلفة دائن —
        # فيرجع المخزون وتخرج التكلفة من المصروف بلا مساس بـ١٢٤٠.
        if full_return and material.journal_entry_id and not cost_in_expense:
            reverse_journal(material.journal_entry, created_by=actor)
        else:
            post_journal(
                company=order.company,
                entry_date=clock_today(),
                description=f"ردّ خامة من أمر شغل خدمة — {order.title}",
                lines=[
                    {
                        # ردّ الخامة إلى حساب مخزون صنفها، والخروج من الحساب
                        # الذي يحمل تكلفتها الآن (١٢٤٠ أو ٥٠٠٠) — لا من
                        # ١٢٠٠ الجذر.
                        "account": resolver.account(material.product, "inventory_account"),
                        "debit": cost,
                        "credit": Decimal("0"),
                    },
                    {
                        "account": cost_account,
                        "debit": Decimal("0"),
                        "credit": cost,
                    },
                ],
                source_type="service_material_return",
                source_id=str(material.pk),
                created_by=actor,
                branch=order.branch,
            )
    if full_return:
        material.consumed = False
        material.consumed_at = None
        material.total_cost = Decimal("0")
        material.unit_cost = Decimal("0")
        material.journal_entry = None
        material.save(
            update_fields=["consumed", "consumed_at", "total_cost", "unit_cost", "journal_entry", "updated_at"]
        )
    else:
        # الكمية المتبقية على البند هي المصروفة فعلًا: الفوترة تقرأها وحدها.
        material.quantity = material.quantity - returned_qty
        material.total_cost = _money(material.total_cost - cost)
        material.save(update_fields=["quantity", "total_cost", "updated_at"])
    _log(
        actor,
        order.company,
        "return_material",
        "service_order",
        order,
        order.title,
        {
            "material": material.pk,
            "quantity": str(returned_qty),
            "cost": str(cost),
            "reason": reason or "",
        },
    )
    return material


@transaction.atomic
def cancel_order(order_id, actor=None) -> ServiceOrder:
    order = _locked_order(order_id)
    if order.status not in OPEN_ORDER_STATUSES:
        raise ValueError("لا يمكن إلغاء أمر شغل في هذه الحالة.")
    if order.materials.filter(consumed=True).exists():
        raise ValueError("الأمر له خامات مصروفة من المخزون — لا إلغاء صامتًا بعد الصرف.")
    order.status = ServiceOrder.Status.CANCELLED
    order.save(update_fields=["status", "updated_at"])
    _log(actor, order.company, "cancel", "service_order", order, order.title)
    return order


# ---------------------------------------------------------------------------
# التسعير والفوترة
# ---------------------------------------------------------------------------


def order_service_charge(order: ServiceOrder) -> Decimal:
    """أجرة الخدمة: مبلغ متفق عليه، وإلا ساعات فعلية × سعر الساعة."""
    if order.amount > 0:
        return _money(order.amount)
    rate = order.hourly_rate or (order.contract.hourly_rate if order.contract_id else Decimal("0"))
    return _money((order.actual_hours or Decimal("0")) * rate)


def order_material_charge(order: ServiceOrder) -> Decimal:
    total = Decimal("0")
    for material in order.materials.all():
        if material.consumed:
            total += material.charge_amount
    return _money(total)


def order_billable_amount(order: ServiceOrder, *, include_service=True) -> Decimal:
    total = order_material_charge(order)
    if include_service:
        total += order_service_charge(order)
    return _money(total)


def _service_product(company, tax_rate=Decimal("0")) -> Product:
    # بند فاتورة البيع فريد على (فاتورة، منتج): فاتورة تجمع أجرة
    # وخامات بنسب ضريبة مختلفة تحتاج بندًا لكل نسبة، وكل بند بمنتج
    # خدمة خاص بنسبته حتى لا يصطدم البندان بالقيد ولا تختلط الضريبة.
    rate = Decimal(tax_rate or 0).normalize()
    sku = "__SERVICE__" if rate == 0 else f"__SERVICE_{str(rate).replace('.', '_')}__"
    product, _ = Product.objects.get_or_create(
        company=company,
        sku=sku,
        defaults={
            "name": "خدمة",
            "unit": "خدمة",
            "is_service": True,
            "is_active": True,
        },
    )
    if not product.is_service:
        raise ValueError(f"كود الصنف {sku} مستخدم لمنتج مخزني — غيّره قبل فوترة الخدمات.")
    # إيراد الخدمة على 4100 «إيرادات الخدمات» لا 4000 «إيرادات المبيعات»:
    # منتج الخدمة كان بلا حساب إيراد صريح فيرث افتراضي الشركة (4000)،
    # فتختلط إيرادات الخدمات بإيرادات المبيعات في قائمة الدخل وفي
    # تقارير الإيراد — والمحاسب لا يستطيع فصل نشاط الخدمة عن التجارة.
    services_revenue = services_revenue_account(company)
    if product.revenue_account_id != services_revenue.pk:
        product.revenue_account = services_revenue
        product.save(update_fields=["revenue_account"])
    return product


def _service_tax_code(company, tax_rate, on_date):
    """الكود الضريبي لبند خدمة بنسبة معيّنة — لتفصيلة الإقرار حسب الكود.

    بنود الخدمة كانت تُنشأ بلا كود ضريبي، فتُرحَّل بنسبتها الصحيحة
    وتظهر في تفصيلة الإقرار تحت «بدون كود ضريبي» — رقم صحيح في صف
    لا يقول نوع الضريبة، ولا يصلح لإقرار يُطابق أكواد مصلحة الضرائب.
    يُختار كود ساري في تاريخ الفاتورة بنفس النسبة؛ وعند تعدّد الأكواد
    بنفس النسبة تُفضَّل الفئة العامة؛ وبلا كود مطابق يبقى البند بلا
    كود بدل كود بنسبة مخالفة (لا اختراع تصنيف).
    """
    rate = Decimal(str(tax_rate or 0))
    if rate <= 0:
        return None
    from tax.models import TaxCode

    candidates = [
        code
        for code in TaxCode.objects.filter(company=company, rate=rate, is_active=True)
        if code.is_effective_on(on_date)
    ]
    if not candidates:
        return None
    candidates.sort(key=lambda code: (code.category != TaxCode.Category.GENERAL, code.code))
    return candidates[0]


def _aggregate_service_invoice_lines(company, lines):
    """تجميع بنود الخدمة حسب نسبة الضريبة قبل إنشاء الفاتورة.

    كل البنود (أجرة/اشتراك/ساعات/خامات) على منتج الخدمة نفسه،
    والقيد الفريد (فاتورة، منتج) يرفض أكثر من بند له. التجميع
    بالمبلغ الكلي (كمية 1) لكل نسبة يحفظ الإجمالي والضريبة،
    والأوصاف تبقى مجمعة في وصف البند. مجموعة من بند واحد تبقى
    كما هي بكمية وسعرها الأصليين.
    """
    grouped = {}
    for line in lines:
        rate = Decimal(str(line.get("tax_rate") or 0)).normalize()
        grouped.setdefault(rate, []).append(line)
    aggregated = []
    for rate, group in grouped.items():
        product = _service_product(company, rate)
        if len(group) == 1:
            aggregated.append({**group[0], "product": product, "tax_rate": rate})
            continue
        amount = sum(
            (
                (
                    Decimal(str(line["quantity"])) * Decimal(str(line["unit_price"]))
                    - Decimal(str(line.get("discount_amount") or 0))
                ).quantize(CENT, rounding=ROUND_HALF_UP)
                for line in group
            ),
            Decimal("0"),
        )
        aggregated.append(
            {
                "product": product,
                "quantity": Decimal("1"),
                "unit_price": amount,
                "description": "؛ ".join(line.get("description", "") for line in group if line.get("description"))[
                    :255
                ],
                "tax_rate": rate,
                "discount_amount": Decimal("0"),
            }
        )
    return aggregated


def _create_sales_invoice(
    *, company, branch, customer, invoice_date, notes, lines, actor, currency=None, wht_rate=None
):
    """إنشاء فاتورة مبيعات مسودة بمسلسل retail نفسه (ترقيم/استحقاق/إجماليات)."""
    serializer = SalesInvoiceSerializer()
    invoice_lines = _aggregate_service_invoice_lines(company, lines)
    # كود الضريبة على كل بند خدمة: بلا كود تظهر بنود الخدمة في تفصيلة
    # الإقرار تحت «بدون كود ضريبي» وإن كانت النسبة صحيحة (M-097).
    for line in invoice_lines:
        if line.get("tax_code") is None:
            code = _service_tax_code(company, line.get("tax_rate"), invoice_date)
            if code is not None:
                line["tax_code"] = code
    return serializer.create(
        {
            "company": company,
            "branch": branch,
            "customer": customer,
            "invoice_date": invoice_date,
            "payment_method": SalesInvoice.PaymentMethod.CREDIT,
            "discount_total": Decimal("0"),
            "notes": notes,
            "created_by": actor,
            "lines": invoice_lines,
            # عملة العقد: الفاتورة ترثها، وسعر الصرف الفعّال في تاريخها
            # يُحلّ في مسلسل البيع نفسه (يرفض عملة بلا سعر بدل سعر خاطئ).
            **({"currency": currency} if currency is not None else {}),
            **({"wht_rate": wht_rate} if wht_rate else {}),
        }
    )


def _material_invoice_lines(order, product):
    lines = []
    for material in order.materials.select_related("product").order_by("id"):
        if not material.consumed:
            raise ValueError(f"الخامة {material.product.name} لم تُصرف بعد — أكمل التنفيذ أولًا.")
        if not material.is_billable or material.unit_price <= 0:
            continue
        lines.append(
            {
                "product": product,
                "quantity": material.quantity,
                "unit_price": material.unit_price,
                "description": f"خامة: {material.product.name} — {order.title}"[:255],
                "tax_rate": material.tax_rate,
                "discount_amount": Decimal("0"),
            }
        )
    return lines


@transaction.atomic
def create_invoice_from_orders(*, company, order_ids, invoice_date=None, actor=None, branch=None) -> SalesInvoice:
    """فاتورة مسودة من أوامر منفذة (غير شهرية) — بلا فوترة مزدوجة."""
    ids = sorted({int(i) for i in (order_ids or [])})
    if not ids:
        raise ValueError("اختر أمر شغل واحدًا على الأقل.")
    orders = list(
        ServiceOrder.objects.select_for_update(of=("self",))
        .select_related("branch", "customer", "contract")
        .prefetch_related("materials__product")
        .filter(pk__in=ids, company=company)
        .order_by("id")
    )
    if len(orders) != len(ids):
        raise ValueError("أحد أوامر الشغل غير موجود في هذه الشركة.")
    # نطاق الفرع: الإجراء يقبل أرقام الأوامر من جسم الطلب، فلا يمر على
    # get_queryset المفلتر بالفرع — أمر فرع آخر كان يُفوتر من خارجه.
    if branch is not None:
        # الأمر بلا فرع (قديم) يبقى في نطاق كل الفروع كقاعدة المشروع،
        # فلا يُعدّ أمرًا أجنبيًا — انظر branch_scope_q.
        foreign = [order.title for order in orders if order.branch_id is not None and order.branch_id != branch.pk]
        if foreign:
            raise ValueError("أوامر شغل من فرع آخر خارج نطاقك: " + "، ".join(foreign[:3]))
    first = orders[0]
    if first.customer_id is None or first.branch_id is None:
        raise ValueError("أمر الشغل يحتاج عميلًا وفرعًا قبل الفوترة.")
    product = _service_product(company)
    lines = []
    billed = {}
    for order in orders:
        if order.customer_id != first.customer_id or order.branch_id != first.branch_id:
            raise ValueError("كل أوامر الفاتورة يجب أن تكون لنفس العميل والفرع.")
        if order.status != ServiceOrder.Status.DONE or order.sales_invoice_id:
            raise ValueError(f"أمر الشغل «{order.title}» ليس منفذًا غير مفوتر.")
        # أمر بمبلغ ثابت تحت اشتراك شهري: قرار ٣/١٠ — يُفوتر مرة واحدة،
        # إما مع دورة العقد أو كمستند منفرد. الفوترة المنفردة هنا لا تكرر
        # الفوترة: الأمر يصبح INVOICED فيخرج من دورة العقد (sales_invoice
        # ليس null). أمر الساعات يبقى على الدورة لأن الدورة تجمعه بأجرة
        # الساعات مع قيمة الاشتراك في فاتورة واحدة.
        if order.contract_id and is_subscription(order.contract) and order.amount <= 0:
            raise ValueError(f"أمر الشغل «{order.title}» مغطى باشتراك شهري — يُفوتر من دورة العقد لا منفردًا.")
        service_charge = order_service_charge(order)
        if service_charge > 0:
            if order.amount > 0:
                quantity, unit_price = Decimal("1"), order.amount
                description = order.title
            else:
                rate = order.hourly_rate or (order.contract.hourly_rate if order.contract_id else Decimal("0"))
                quantity, unit_price = order.actual_hours, rate
                description = f"{order.title} — {order.actual_hours} ساعة"
            lines.append(
                {
                    "product": product,
                    "quantity": quantity,
                    "unit_price": unit_price,
                    "description": description[:255],
                    "tax_rate": order.tax_rate,
                    "discount_amount": Decimal("0"),
                }
            )
        lines.extend(_material_invoice_lines(order, product))
        billed[order.pk] = order_billable_amount(order)
        if billed[order.pk] <= 0:
            raise ValueError(f"أمر الشغل «{order.title}» بلا مبلغ قابل للفوترة.")
    if not lines:
        raise ValueError("لا توجد بنود قابلة للفوترة.")
    # سياسة تاريخ فاتورة الخدمة: لا تاريخ في المستقبل (إيراد وذمة قبل
    # الاستحقاق) ولا تاريخ يسبق إنجاز الأمر (إيراد قبل التنفيذ). نفس
    # القاعدة على دورة الاشتراك أدناه، فلا تاريخان لفاتورتين من موديول واحد.
    invoice_date = invoice_date or clock_today()
    today = clock_today()
    if invoice_date > today:
        raise ValueError(f"تاريخ الفاتورة ({invoice_date}) في المستقبل — لا تُفوتر خدمة بتاريخ لم يأت بعد.")
    # الحارس يقارن بالتاريخ المحاسبي للإنجاز لا بلحظة التسجيل.
    completion_days = [day for day in (_accounting_completion_date(order) for order in orders) if day is not None]
    if completion_days and invoice_date < min(completion_days):
        raise ValueError(
            f"تاريخ الفاتورة ({invoice_date}) يسبق تاريخ إنجاز أمر الشغل ({min(completion_days)}) — "
            "لا إيراد خدمة قبل تنفيذها."
        )
    invoice = _create_sales_invoice(
        company=company,
        branch=first.branch,
        customer=first.customer,
        invoice_date=invoice_date,
        notes="فاتورة خدمات — أوامر شغل: " + "، ".join(o.title for o in orders),
        lines=lines,
        actor=actor,
        currency=first.contract.currency if first.contract_id else None,
        wht_rate=first.contract.wht_rate if first.contract_id else None,
    )
    now = timezone.now()
    for order in orders:
        order.status = ServiceOrder.Status.INVOICED
        order.sales_invoice = invoice
        order.billed_amount = billed[order.pk]
        order.invoiced_at = now
        order.save(update_fields=["status", "sales_invoice", "billed_amount", "invoiced_at", "updated_at"])
    _log(
        actor,
        company,
        "invoice",
        "service_order",
        orders[0],
        invoice.number,
        {"invoice": invoice.pk, "orders": ids},
    )
    return invoice


def _month_bounds(day: datetime.date):
    last = calendar.monthrange(day.year, day.month)[1]
    return datetime.date(day.year, day.month, 1), datetime.date(day.year, day.month, last)


def is_subscription(contract) -> bool:
    """عقد اشتراك (شهري أو سنوي) — تُولَّد له دورات فوترة دورية."""
    return contract.billing_mode in (
        ServiceContract.BillingMode.MONTHLY,
        ServiceContract.BillingMode.ANNUAL,
    )


def _year_bounds(contract, any_day: datetime.date):
    """سنة الفوترة التي يقع فيها يوم — من ذكرى تاريخ بدء العقد.

    العقد بلا تاريخ بدء يُحسب على السنة الميلادية. ٢٩ فبراير يصير ٢٨ في
    السنوات غير الكبيسة بدل رفع استثناء يمنع الفوترة.
    """

    def _anniversary(year):
        try:
            return (contract.start_date or datetime.date(year, 1, 1)).replace(year=year)
        except ValueError:
            return datetime.date(year, 2, 28)

    year_start = _anniversary(any_day.year)
    if year_start > any_day:
        year_start = _anniversary(any_day.year - 1)
    year_end = _anniversary(year_start.year + 1) - datetime.timedelta(days=1)
    return year_start, year_end


def _cycle_period(contract, any_day: datetime.date):
    if contract.billing_mode == ServiceContract.BillingMode.ANNUAL:
        period_start, period_end = _year_bounds(contract, any_day)
    else:
        period_start, period_end = _month_bounds(any_day)
    start = max(period_start, contract.start_date or period_start)
    end = min(period_end, contract.end_date or period_end)
    if end < start:
        raise ValueError("الفترة خارج مدة العقد.")
    days_in_period = (period_end - period_start).days + 1
    covered_days = (end - start).days + 1
    amount = _money(contract.price * Decimal(covered_days) / Decimal(days_in_period))
    return start, end, amount


def _period_for(contract, day: datetime.date):
    """فترة الفوترة التي يقع فيها يوم معيّن — حتى لو خرج عن مدة العقد.

    يوم خارج العقد (أمر منفذ قبل بدايته أو بعد نهايته) لا تُحسب له
    فترة عقد، فيُعاد شهره الميلادي بدل رفض التقرير كله.
    """
    try:
        start, end, _ = _cycle_period(contract, day)
    except ValueError:
        start, end = _month_bounds(day)
    return start, end


@transaction.atomic
def generate_billing_cycle(contract_id, *, period_day=None, invoice_date=None, actor=None, through_date=None):
    """إنشاء دورة شهر واحد + فاتورتها المسودة. يعيد (cycle, created).

    خدمي 12 — فوترة جزئية اختيارية بـ``through_date``: تُفوتر الفترة
    من أول يوم غير مفوتر في الشهر حتى ذلك التاريخ فقط (لا إيراد شهر
    كامل من أوله)، والمتبقي يُفوتر لاحقًا بنفس الآلية. السقف صارم:
    مجموع أجزاء الشهر لا يتجاوز قيمة الشهر الكاملة أبدًا — الحساب
    تراكمي بالتقريب، والجزء الأخير يأخذ الباقي بالقرش. بلا
    ``through_date`` السلوك القديم حرفيًا (شهر كامل، ودورة قائمة
    تُعاد كما هي ولو كانت جزئية — المتبقي لا يُولَّد تلقائيًا).
    """
    contract = (
        ServiceContract.objects.select_for_update(of=("self",))
        .select_related("company", "branch", "customer")
        .get(pk=contract_id)
    )
    if not is_subscription(contract):
        raise ValueError("العقد ليس اشتراكًا دوريًا (شهري أو سنوي).")
    if contract.status not in (ServiceContract.Status.ACTIVE, ServiceContract.Status.COMPLETED):
        raise ValueError("لا يمكن فوترة عقد ليس نشطًا أو مكتملًا.")
    if contract.status == ServiceContract.Status.COMPLETED and contract.end_date is None:
        raise ValueError("عقد مكتمل بلا تاريخ انتهاء — لا تُولَّد له فواتير اشتراك.")
    if contract.customer_id is None or contract.branch_id is None or contract.start_date is None:
        raise ValueError("العقد يحتاج عميلًا وفرعًا وتاريخ بدء قبل الفوترة.")
    period_day = period_day or clock_today()
    if isinstance(period_day, str):
        period_day = datetime.date.fromisoformat(period_day)
    full_start, full_end, full_amount = _cycle_period(contract, period_day)
    start, end, amount = full_start, full_end, full_amount
    # دورة لفترة لم تبدأ بعد: إيراد وذمة قبل الاستحقاق إن رُحّلت المسودة،
    # ودورة تحجز فترة شهرها فلا تُعاد بياناتها عند استحقاقها.
    today = clock_today()
    if start > today:
        raise ValueError(f"فترة الفوترة ({start} — {end}) لم تبدأ بعد — لا تُولَّد دورة لفترة مستقبلية.")
    if isinstance(invoice_date, str):
        invoice_date = datetime.date.fromisoformat(invoice_date)
    if invoice_date is not None and invoice_date > today:
        raise ValueError(f"تاريخ الفاتورة ({invoice_date}) في المستقبل — لا تُفوتر دورة بتاريخ لم يأت بعد.")
    # تاريخ قبل بداية الفترة المرتبطة: إيراد الشهر يقع في شهر سابق له
    # وتقرير الإيراد بالفترة يقول غير ذلك.
    if invoice_date is not None and invoice_date < start:
        raise ValueError(f"تاريخ الفاتورة ({invoice_date}) يسبق بداية فترة الاشتراك ({start}).")
    # دورة واحدة لكل شهر: المطابقة بالفترة المتداخلة لا بتطابق (بداية، نهاية)
    # حرفيًا — تعديل تاريخ بدء/انتهاء الاشتراك يغيّر حدود الفترة المحسوبة
    # لنفس الشهر، فكان يولّد دورة ثانية لنفس الشهر (3,100 + 2,000 لشهر واحد).
    # الاستثناء الوحيد المعلن: فوترة جزئية صريحة بـthrough_date تضيف
    # جزءًا غير متداخل بعد آخر يوم مفوتر، بسقف قيمة الشهر الكاملة.
    existing_cycles = list(
        ServiceBillingCycle.objects.select_for_update()
        .filter(contract=contract, period_start__lte=full_end, period_end__gte=full_start)
        .exclude(status=ServiceBillingCycle.Status.CANCELLED)
        .order_by("period_start", "id")
    )
    if through_date is None:
        if existing_cycles:
            return existing_cycles[0], False
    else:
        if isinstance(through_date, str):
            through_date = datetime.date.fromisoformat(through_date)
        if through_date > today:
            raise ValueError(f"الفوترة الجزئية حتى {through_date} في المستقبل — لا يُفوتر جزء لم تنقضِ أيامه بعد.")
        if through_date < full_start or through_date > full_end:
            raise ValueError(f"تاريخ الفوترة الجزئية ({through_date}) خارج فترة الشهر ({full_start} — {full_end}).")
        billed_until = max((cycle.period_end for cycle in existing_cycles), default=None)
        start = full_start if billed_until is None else billed_until + datetime.timedelta(days=1)
        if start > through_date:
            raise ValueError(f"الفترة حتى {through_date} مفوترة أصلًا — المتبقي من الشهر يبدأ {start}.")
        end = through_date
        if invoice_date is not None and invoice_date < end:
            raise ValueError(
                f"تاريخ الفاتورة ({invoice_date}) يسبق نهاية الجزء المفوتر ({end}) — لا إيراد قبل انقضاء أيامه."
            )
        # سقف المتبقي بالتقريب التراكمي: مجموع الأجزاء = قيمة الشهر
        # الكاملة بالقرش، لا قرش فوقها مهما تعددت الأجزاء.
        total_days = (full_end - full_start).days + 1
        covered_days = (end - full_start).days + 1
        already_billed = sum((cycle.amount for cycle in existing_cycles), Decimal("0"))
        amount = _money(full_amount * Decimal(covered_days) / Decimal(total_days)) - already_billed
        if amount < 0:
            raise ValueError("المفوتر أصلًا من هذا الشهر يتجاوز قيمة الشهر الكاملة — راجع دورات الشهر.")
        if already_billed + amount > full_amount:
            raise ValueError("الفوترة الجزئية تتجاوز متبقي قيمة الشهر — السقف هو قيمة الشهر الكاملة.")

    orders = list(
        ServiceOrder.objects.select_for_update(of=("self",))
        .prefetch_related("materials__product")
        .filter(
            contract=contract,
            status=ServiceOrder.Status.DONE,
            sales_invoice__isnull=True,
        )
        .filter(
            # الاختيار بالتاريخ المحاسبي للإنجاز، ومعه completed_at للصفوف
            # القديمة التي لم يُسجَّل لها تاريخ محاسبي بعد.
            Q(completed_date__gte=start, completed_date__lte=end)
            | Q(
                completed_date__isnull=True,
                completed_at__date__gte=start,
                completed_at__date__lte=end,
            )
            | Q(
                completed_date__isnull=True,
                completed_at__isnull=True,
                scheduled_date__gte=start,
                scheduled_date__lte=end,
            )
            # أمر فاتته دورته (اكتمل بعد توليد دورة شهره): يستدركه أول
            # دورة تالية فيُفوتر مرة واحدة ولا يضيع أبدًا. N1 (دفعة ٣):
            # الاستدراك كان للمبلغ الثابت فقط، فأمر ساعات منفذ متأخر
            # لا تلتقطه دورة ولا يُفوتر منفردًا تحت اشتراك فيحبس الإنهاء.
            | Q(completed_date__lt=start)
            | Q(completed_date__isnull=True, completed_at__date__lt=start)
        )
        .order_by("id")
    )
    if through_date is not None and existing_cycles:
        # جزء متبقٍ: أمر ساعات اكتمل أثناء الجزء الأول بعد توليده
        # كان سيضيع (لا دورة شهر ثانية في المسار القديم). يُستدرك
        # هنا مرة واحدة لأنه ما زال DONE بلا فاتورة.
        seen_ids = {order.pk for order in orders}
        orders.extend(
            order
            for order in ServiceOrder.objects.select_for_update(of=("self",))
            .prefetch_related("materials__product")
            .filter(
                contract=contract,
                status=ServiceOrder.Status.DONE,
                sales_invoice__isnull=True,
                amount__lte=0,
                completed_date__gte=full_start,
                completed_date__lt=start,
            )
            .order_by("id")
            if order.pk not in seen_ids
        )
    product = _service_product(contract.company)
    lines = []
    if amount > 0:
        lines.append(
            {
                "product": product,
                "quantity": Decimal("1"),
                "unit_price": amount,
                "description": (
                    f"اشتراك خدمة سنوي — {contract.title} ({start:%Y-%m-%d} — {end:%Y-%m-%d})"
                    if contract.billing_mode == ServiceContract.BillingMode.ANNUAL
                    else f"اشتراك خدمة — {contract.title} ({start:%Y-%m})"
                )[:255],
                "tax_rate": contract.tax_rate,
                "discount_amount": Decimal("0"),
            }
        )
    billed = {}
    for order in orders:
        order_billed = order_material_charge(order)
        # أمر بمبلغ ثابت: قرار ٣/١٠ — يُفوتر مرة واحدة بقيمته مع أول دورة
        # (أو كمستند منفرد عبر create-invoice). كان يُشترط له وسم «خارج نطاق
        # الاشتراك» فيبقى بلا فوترة أبدًا إن لم يُوسم.
        if order.amount > 0:
            lines.append(
                {
                    "product": product,
                    "quantity": Decimal("1"),
                    "unit_price": order.amount,
                    "description": f"أمر شغل بمبلغ ثابت — {order.title}"[:255],
                    "tax_rate": order.tax_rate,
                    "discount_amount": Decimal("0"),
                }
            )
            order_billed += order.amount
        # أجرة الساعات لا تدخل قيمة الاشتراك الثابتة؛ تُفوتر صراحة.
        elif order.amount <= 0:
            hourly_charge = order_service_charge(order)
            if hourly_charge > 0:
                lines.append(
                    {
                        "product": product,
                        "quantity": Decimal("1"),
                        "unit_price": hourly_charge,
                        "description": f"أجرة ساعات — {order.title}"[:255],
                        # ضريبة الساعات بنسبة أمر الشغل نفسه لا نسبة
                        # العقد: أمر بنسبة 7% داخل عقد 14% كان يُفوتر
                        # بضريبة العقد (400 ساعة/ساعات × 7% فرق 28).
                        "tax_rate": order.tax_rate,
                        "discount_amount": Decimal("0"),
                    }
                )
                order_billed += hourly_charge
        lines.extend(_material_invoice_lines(order, product))
        billed[order.pk] = _money(order_billed)
    if not lines:
        raise ValueError("دورة بلا قيمة اشتراك ولا أجرة ساعات ولا خامات قابلة للفوترة.")

    # خدمي ٧ (دفعة ٣): استدراك دورة ديسمبر في يناير بعد الإقفال كان
    # يؤرخ المسودة 31/12 داخل سنة مقفلة فلا تُرحَّل. الافتراضي الآن
    # أول يوم مفتوح (اليوم) مع بقاء الفترة مرجعًا في البيان/الدورة.
    effective_invoice_date = invoice_date or max(start, min(clock_today(), end))
    if invoice_date is None:
        from accounting.services import period_open_for

        if not period_open_for(contract.company, effective_invoice_date):
            effective_invoice_date = clock_today()
    cycle = ServiceBillingCycle.objects.create(
        company=contract.company,
        branch=contract.branch,
        contract=contract,
        period_start=start,
        period_end=end,
        invoice_date=effective_invoice_date,
        amount=amount,
        created_by=actor,
    )
    invoice = _create_sales_invoice(
        company=contract.company,
        branch=contract.branch,
        customer=contract.customer,
        invoice_date=effective_invoice_date,
        notes=f"اشتراك خدمة شهري — {contract.title} ({start} إلى {end})",
        lines=lines,
        actor=actor,
        currency=contract.currency,
        wht_rate=contract.wht_rate,
    )
    cycle.sales_invoice = invoice
    cycle.save(update_fields=["sales_invoice", "updated_at"])
    now = timezone.now()
    for order in orders:
        order.status = ServiceOrder.Status.INVOICED
        order.sales_invoice = invoice
        order.billing_cycle = cycle
        order.billed_amount = billed[order.pk]
        order.invoiced_at = now
        order.save(
            update_fields=[
                "status",
                "sales_invoice",
                "billing_cycle",
                "billed_amount",
                "invoiced_at",
                "updated_at",
            ]
        )
    _log(
        actor,
        contract.company,
        "generate_cycle",
        "service_contract",
        contract,
        invoice.number,
        {"cycle": cycle.pk, "invoice": invoice.pk, "period": str(start)},
    )
    return cycle, True


def _due_periods(contract, as_of: datetime.date):
    start = contract.start_date
    if start is None or start > as_of:
        return
    cursor = datetime.date(start.year, start.month, 1)
    last_day = min(as_of, contract.end_date or as_of)
    while cursor <= last_day:
        month_start, month_end = _month_bounds(cursor)
        period_start = max(month_start, start)
        due = datetime.date(cursor.year, cursor.month, min(contract.billing_day, month_end.day))
        if due < period_start:
            due = period_start
        if due <= as_of:
            yield cursor
        if cursor.month == 12:
            cursor = datetime.date(cursor.year + 1, 1, 1)
        else:
            cursor = datetime.date(cursor.year, cursor.month + 1, 1)


def generate_due_invoices(*, company=None, as_of=None, actor=None, branch=None) -> dict:
    """توليد كل دورات الاشتراك المستحقة حتى as_of — مسودات فقط."""
    as_of = as_of or clock_today()
    if isinstance(as_of, str):
        as_of = datetime.date.fromisoformat(as_of)
    # as_of مستقبلي يولّد دورات لفترات لم تستحق (سنة قادمة = 12 دورة دفعة
    # واحدة). التوليد يقف عند اليوم دائمًا.
    if as_of > clock_today():
        raise ValueError(f"تاريخ التوليد ({as_of}) في المستقبل — التوليد يقف عند اليوم فقط.")
    qs = (
        ServiceContract.objects.filter(
            billing_mode__in=[
                ServiceContract.BillingMode.MONTHLY,
                ServiceContract.BillingMode.ANNUAL,
            ],
            start_date__isnull=False,
            start_date__lte=as_of,
        )
        .filter(
            Q(status=ServiceContract.Status.ACTIVE) | Q(status=ServiceContract.Status.COMPLETED, end_date__isnull=False)
        )
        .order_by("id")
    )
    if company is not None:
        qs = qs.filter(company=company)
    # نطاق الفرع: التوليد ينشئ دورات وفواتير مسودة، فلا يولّد لفروع أخرى
    # لمستخدم محدود بفرع.
    if branch is not None:
        # الصفوف القديمة بلا فرع تظهر في كل الفروع (branch_scope_q)، فلا
        # يخفيها نطاق الفرع عن مستخدم محدود بفرع.
        qs = qs.filter(branch_scope_q(branch))
    created, existing, needs_release, errors = [], 0, [], []
    for contract in qs:
        for period_day in _due_periods(contract, as_of):
            try:
                cycle, was_created = generate_billing_cycle(
                    contract.pk, period_day=period_day, invoice_date=None, actor=actor
                )
            except ValueError as exc:
                errors.append({"contract": contract.pk, "period": str(period_day), "error": str(exc)})
                continue
            if was_created:
                created.append(
                    {
                        "cycle": cycle.pk,
                        "contract": contract.pk,
                        "invoice": cycle.sales_invoice_id,
                        "invoice_number": cycle.sales_invoice.number if cycle.sales_invoice_id else None,
                        "period_start": str(cycle.period_start),
                        "amount": str(cycle.amount),
                    }
                )
                continue
            # دورة قائمة فاتورتها لم تعد سارية (عُكست، أو حُذفت مسودتها):
            # لا تُعدّ «موجودة» كأن الشهر مفوتر — تُعرض صراحةً لأنها
            # تحتاج تحريرًا قبل أن يعيد التوليد فوترتها.
            invoice = cycle.sales_invoice
            if invoice is None:
                needs_release.append(
                    {
                        "cycle": cycle.pk,
                        "contract": contract.pk,
                        "contract_title": contract.title,
                        "period_start": str(cycle.period_start),
                        "period_end": str(cycle.period_end),
                        "invoice": None,
                        "invoice_number": None,
                        "reason": "invoice_missing",
                        "message": "الدورة بلا فاتورة (حُذفت مسودتها) — حرّر الدورة ثم أعد التوليد.",
                    }
                )
                continue
            if invoice.status == SalesInvoice.Status.REVERSED:
                needs_release.append(
                    {
                        "cycle": cycle.pk,
                        "contract": contract.pk,
                        "contract_title": contract.title,
                        "period_start": str(cycle.period_start),
                        "period_end": str(cycle.period_end),
                        "invoice": invoice.pk,
                        "invoice_number": invoice.number,
                        "reason": "invoice_reversed",
                        "message": "فاتورة الدورة معكوسة — حرّر الدورة ثم أعد التوليد.",
                    }
                )
                continue
            existing += 1
    return {
        "as_of": str(as_of),
        "created": created,
        "existing": existing,
        "needs_release": needs_release,
        "errors": errors,
    }


@transaction.atomic
def release_invoiced_order(order_id, actor=None, *, draft_invoice=False) -> ServiceOrder:
    """تحرير أمر بعد حذف فاتورته المسودة أو عكس فاتورته المرحّلة.

    draft_invoice=True لحظة حذف المسودة نفسها: الفاتورة ما زالت قائمة
    بالحالة لكنها تُحذف في المعاملة نفسها، فتُحرَّر الأوامر قبل الحذف
    بدل أن تبقى «مفوترة» بفاتورة لم تعد موجودة.
    """
    order = _locked_order(order_id)
    if order.status != ServiceOrder.Status.INVOICED:
        raise ValueError("الأمر ليس مفوترًا.")
    invoice = order.sales_invoice
    if invoice is not None and invoice.status != SalesInvoice.Status.REVERSED and not draft_invoice:
        raise ValueError("لا يمكن تحرير أمر وفاتورته قائمة — احذف المسودة أو اعكس المرحّلة أولًا.")
    cycle = order.billing_cycle
    order.status = ServiceOrder.Status.DONE
    order.sales_invoice = None
    order.billing_cycle = None
    order.billed_amount = Decimal("0")
    order.invoiced_at = None
    order.save(update_fields=["status", "sales_invoice", "billing_cycle", "billed_amount", "invoiced_at", "updated_at"])
    if cycle is not None and not cycle.work_orders.exists():
        cycle.status = ServiceBillingCycle.Status.CANCELLED
        cycle.sales_invoice = None
        cycle.save(update_fields=["status", "sales_invoice", "updated_at"])
    _log(actor, order.company, "release_invoice", "service_order", order, order.title)
    return order


@transaction.atomic
def release_billing_cycle(cycle_id, actor=None, *, draft_invoice=False) -> ServiceBillingCycle:
    cycle = ServiceBillingCycle.objects.select_for_update().get(pk=cycle_id)
    if cycle.status == ServiceBillingCycle.Status.CANCELLED:
        return cycle
    invoice = cycle.sales_invoice
    if invoice is not None and invoice.status != SalesInvoice.Status.REVERSED and not draft_invoice:
        raise ValueError("لا يمكن تحرير دورة وفاتورتها قائمة — احذف المسودة أو اعكس المرحّلة أولًا.")
    for order in list(cycle.work_orders.select_for_update(of=("self",))):
        order.status = ServiceOrder.Status.DONE
        order.sales_invoice = None
        order.billing_cycle = None
        order.billed_amount = Decimal("0")
        order.invoiced_at = None
        order.save(
            update_fields=[
                "status",
                "sales_invoice",
                "billing_cycle",
                "billed_amount",
                "invoiced_at",
                "updated_at",
            ]
        )
    cycle.status = ServiceBillingCycle.Status.CANCELLED
    cycle.sales_invoice = None
    cycle.save(update_fields=["status", "sales_invoice", "updated_at"])
    _log(actor, cycle.company, "release_cycle", "service_contract", cycle.contract, str(cycle))
    return cycle


@transaction.atomic
def release_services_for_invoice(invoice, actor=None, *, draft_invoice=False) -> dict:
    """تحرير أوامر الشغل ودورات الفوترة المرتبطة بفاتورة عُكست أو مسودة تُحذف.

    عكس فاتورة خدمة كان يترك أمر الشغل «مفوترًا» بفاتورة معكوسة والدورة
    «منشأة»، فلا يعيد التوليد فوترتها ولا يراها تقرير «منفذ غير مفوتر» —
    يختفي الشهر من الفوترة بلا إشعار. نفس الأثر يحدث عند حذف مسودة
    فاتورة الخدمة (draft_invoice=True): تُحرَّر الأوامر والدورة قبل
    الحذف. يُستدعى من مساري العكس والحذف في retail، ويعيد استخدام
    release_invoiced_order و release_billing_cycle نفسيهما بدل تكرار
    منطقهما. أي أمر مرتبط بالفاتورة لا يمكن تحريره يوقف العملية كلها
    (معاملة واحدة) بدل ترك نصف حالة.
    """
    expected = SalesInvoice.Status.DRAFT if draft_invoice else SalesInvoice.Status.REVERSED
    if invoice.status != expected:
        raise ValueError("تحرير مستندات الخدمة بعد عكس الفاتورة أو أثناء حذف مسودتها فقط.")
    released_cycles = []
    for cycle in list(ServiceBillingCycle.objects.select_for_update().filter(sales_invoice=invoice).order_by("id")):
        if cycle.status == ServiceBillingCycle.Status.CANCELLED:
            continue
        release_billing_cycle(cycle.pk, actor=actor, draft_invoice=draft_invoice)
        released_cycles.append(cycle.pk)
    released_orders = []
    for order in list(
        ServiceOrder.objects.select_for_update(of=("self",)).filter(sales_invoice=invoice).order_by("id")
    ):
        if order.status != ServiceOrder.Status.INVOICED:
            raise ValueError(
                f"أمر الشغل «{order.title}» مرتبط بالفاتورة لكن حالته «{order.get_status_display()}» "
                "لا تسمح بتحريره — راجع الأمر قبل عكس الفاتورة أو حذف مسودتها."
            )
        release_invoiced_order(order.pk, actor=actor, draft_invoice=draft_invoice)
        released_orders.append(order.pk)
    return {"orders": released_orders, "cycles": released_cycles}


# ---------------------------------------------------------------------------
# التقارير
# ---------------------------------------------------------------------------


def _service_report_company_amount(invoice, amount, company=None):
    """مبلغ بند خدمي بالعملة الأساسية بسعر ترحيل فاتورته.

    company: شركة التقرير — تُمرَّر لتوفير استعلام `invoice.company` لكل
    فاتورة (كان ثلاثة استعلامات لكل صف في التقرير الكبير).
    """
    from currency.services import posted_invoice_exchange_rate

    if amount is None:
        return Decimal("0")
    if invoice is None:
        return Decimal(str(amount))
    company = company or invoice.company
    if invoice.currency_id is None or invoice.currency_id == company.currency_id:
        return Decimal(str(amount))
    return (Decimal(str(amount)) * posted_invoice_exchange_rate(invoice)).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )


def service_reports(*, company, branch=None, date_from=None, date_to=None) -> dict:
    """إيراد مرحّل فقط + أوامر مفتوحة + منفذة غير مفوترة."""
    if date_from and date_to and date_from > date_to:
        from django.core.exceptions import ValidationError

        raise ValidationError(f"الفترة معكوسة: تاريخ البداية {date_from} بعد تاريخ النهاية {date_to}.")
    orders = ServiceOrder.objects.filter(company=company)
    cycles = ServiceBillingCycle.objects.filter(company=company)
    if branch is not None:
        orders = orders.filter(Q(branch=branch) | Q(branch__isnull=True))
        cycles = cycles.filter(Q(branch=branch) | Q(branch__isnull=True))

    posted_orders = orders.filter(sales_invoice__status=SalesInvoice.Status.POSTED)
    posted_cycles = cycles.filter(sales_invoice__status=SalesInvoice.Status.POSTED)
    if branch is not None:
        # إيراد الفرع بفرع فاتورته صراحة: أمر/دورة بلا فرع كان يُعدّ
        # في كل فرع فيتضاعف الإيراد بين فرعين. ظهور الصفوف القديمة
        # بلا فرع في قوائم المتابعة قاعدة قائمة، أما جمع الإيراد
        # فلا يحتمل العدّ مرتين.
        posted_orders = posted_orders.filter(sales_invoice__branch=branch)
        posted_cycles = posted_cycles.filter(sales_invoice__branch=branch)
    if date_from:
        posted_orders = posted_orders.filter(sales_invoice__invoice_date__gte=date_from)
        posted_cycles = posted_cycles.filter(sales_invoice__invoice_date__gte=date_from)
    if date_to:
        posted_orders = posted_orders.filter(sales_invoice__invoice_date__lte=date_to)
        posted_cycles = posted_cycles.filter(sales_invoice__invoice_date__lte=date_to)

    def grouped(order_qs, cycle_qs, order_key, cycle_key, order_label, cycle_label):
        totals = {}

        def label(obj, path):
            value = obj
            for part in path.split("__"):
                value = getattr(value, part, None)
                if value is None:
                    return None
            return value

        def bucket(key, name):
            if key not in totals:
                totals[key] = {"id": key, "name": name or "بدون عقد", "revenue": Decimal("0"), "invoices": set()}
            return totals[key]

        # بند ٢٣٢: `billed_amount` و`amount` بعملة الفاتورة، فتُحوَّل كل
        # فاتورة بسعر ترحيلها قبل الجمع — وإلا خرج إيراد بعملة أجنبية خامًا
        # (١٬٠٠٠ بدل ٥٠٬٠٠٠). التحويل لكل صف يمنع جمع عملتين بلا تحويل.
        # علاقات التسمية تُحمَّل مع الصف: `label` كان يقرأ العقد/العميل
        # باستعلام لكل صف (N+1) — والتقرير يمرّ مرتين على المجموعة نفسها.
        for order in order_qs.select_related("sales_invoice", "contract", "customer", "contract__customer"):
            row = bucket(label(order, order_key), label(order, order_label))
            row["revenue"] += _service_report_company_amount(order.sales_invoice, order.billed_amount, company)
            if order.sales_invoice_id:
                row["invoices"].add(order.sales_invoice_id)
        for cycle in cycle_qs.select_related("sales_invoice", "contract", "contract__customer"):
            row = bucket(label(cycle, cycle_key), label(cycle, cycle_label))
            row["revenue"] += _service_report_company_amount(cycle.sales_invoice, cycle.amount, company)
            if cycle.sales_invoice_id:
                row["invoices"].add(cycle.sales_invoice_id)
        # عدد الفواتير لا يُجمع ساذجًا: أمر ودورته قد يشتركان في الفاتورة
        # نفسها، فمجموعة المعرّفات تعدّها مرة واحدة.
        for row in totals.values():
            row["invoices"] = len(row["invoices"])
            row["revenue"] = _money(row["revenue"])
        return [
            {**row, "revenue": str(row["revenue"])}
            for row in sorted(totals.values(), key=lambda r: r["revenue"], reverse=True)
        ]

    by_contract = grouped(
        posted_orders,
        posted_cycles,
        "contract_id",
        "contract_id",
        "contract__title",
        "contract__title",
    )
    by_customer = grouped(
        posted_orders,
        posted_cycles,
        "customer_id",
        "contract__customer_id",
        "customer__name",
        "contract__customer__name",
    )
    # تسمية العميل في الدورات تأتي من عقدها؛ أعد بناءها صراحة لسلامة الاسم.
    customer_names = {}
    for row in posted_orders.values("customer_id", "customer__name"):
        customer_names[row["customer_id"]] = row["customer__name"]
    for row in posted_cycles.values("contract__customer_id", "contract__customer__name"):
        customer_names[row["contract__customer_id"]] = row["contract__customer__name"]
    for row in by_customer:
        row["name"] = customer_names.get(row["id"]) or "بدون عميل"

    period_totals = {}
    for order in posted_orders.select_related("sales_invoice"):
        key = order.sales_invoice.invoice_date.strftime("%Y-%m")
        period_totals[key] = period_totals.get(key, Decimal("0")) + _service_report_company_amount(
            order.sales_invoice, order.billed_amount, company
        )
    for cycle in posted_cycles.select_related("sales_invoice"):
        key = cycle.sales_invoice.invoice_date.strftime("%Y-%m")
        period_totals[key] = period_totals.get(key, Decimal("0")) + _service_report_company_amount(
            cycle.sales_invoice, cycle.amount, company
        )
    # بنود الإضافة/الخصم المرنة على فاتورة الخدمة (الافتراضية للعميل أو
    # المختارة) تدخل إجمالي الفاتورة ولا تدخل الإيراد المحسوب من
    # billed_amount — فيقول التقرير 500 والفاتورة 600، وأي مطابقة إيراد
    # مع دفتر الأستاذ تختلف. تُجمع صراحةً في سطر مستقل وتدخل إجمالي
    # الإيراد وفترة الفاتورة (M-098).
    adjustment_invoices = SalesInvoice.objects.filter(company=company, status=SalesInvoice.Status.POSTED).filter(
        Q(service_orders__isnull=False) | Q(service_billing_cycle__isnull=False)
    )
    if branch is not None:
        adjustment_invoices = adjustment_invoices.filter(branch=branch)
    if date_from:
        adjustment_invoices = adjustment_invoices.filter(invoice_date__gte=date_from)
    if date_to:
        adjustment_invoices = adjustment_invoices.filter(invoice_date__lte=date_to)
    invoice_adjustments = []
    invoice_adjustments_total = Decimal("0")
    invoice_discounts = []
    invoice_discounts_total = Decimal("0")
    for invoice in adjustment_invoices.distinct().prefetch_related("adjustments").order_by("invoice_date", "id"):
        # البنود بعملة الفاتورة (SalesInvoiceAdjustment.amount)، والتقرير
        # بالعملة الأساسية: جمعها خامًا كان يُدخل بند 100 دولار كأنه 100
        # جنيه. التحويل بسعر ترحيل الفاتورة نفسها، صفًا بصف كما في الإيراد.
        net = sum(
            (
                _service_report_company_amount(invoice, adjustment.signed_amount, company)
                for adjustment in invoice.adjustments.all()
            ),
            Decimal("0"),
        )
        # خصم رأس الفاتورة: `discount_total` مخزَّن بالعملة الأساسية
        # (compute_invoice_totals يحوّله قبل الحفظ)، فلا يُضرب في سعر الصرف
        # مرة ثانية. التقرير مكانش بيقراه أصلًا ففاتورة إجماليها 100,000
        # عليها خصم 10,000 كانت تظهر 100,000.
        discount = invoice.discount_total or Decimal("0")
        if net == 0 and discount == 0:
            continue
        key = invoice.invoice_date.strftime("%Y-%m")
        if discount != 0:
            invoice_discounts_total -= discount
            period_totals[key] = period_totals.get(key, Decimal("0")) - discount
            invoice_discounts.append(
                {
                    "invoice": invoice.pk,
                    "number": invoice.number,
                    "invoice_date": str(invoice.invoice_date),
                    "discount": str(_money(-discount)),
                }
            )
        if net == 0:
            continue
        invoice_adjustments_total += net
        period_totals[key] = period_totals.get(key, Decimal("0")) + net
        invoice_adjustments.append(
            {
                "invoice": invoice.pk,
                "number": invoice.number,
                "invoice_date": str(invoice.invoice_date),
                "net": str(_money(net)),
            }
        )
    by_period = [{"period": key, "revenue": str(_money(period_totals[key]))} for key in sorted(period_totals)]

    today = clock_today()
    open_rows = (
        orders.filter(status__in=(ServiceOrder.Status.ASSIGNED, ServiceOrder.Status.IN_PROGRESS))
        .values("technician_id", "technician__full_name_ar")
        .annotate(
            open_count=Count("id"),
            overdue_count=Count("id", filter=Q(scheduled_date__lt=today)),
        )
        .order_by("-open_count")
    )
    open_by_technician = [
        {
            "technician": row["technician_id"],
            "technician_name": row["technician__full_name_ar"] or "غير مُسند",
            "open_count": row["open_count"],
            "overdue_count": row["overdue_count"],
        }
        for row in open_rows
    ]
    unassigned_open = orders.filter(status=ServiceOrder.Status.DRAFT).count()

    unbilled = []
    unbilled_total = Decimal("0")
    # الأمر يبقى في «غير المفوتر» حتى تُرحَّل فاتورته، لا حتى تُنشأ مسودتها:
    # مسودة الفاتورة ليست إيرادًا (الإيراد يُحسب من المرحّل فقط)، فكان الأمر
    # يختفي من إقفال الشهر بين إنشاء المسودة وترحيلها — لا في الإيراد ولا
    # في غير المفوتر (M-105). السطر يقول صراحةً إن فاتورته مسودة.
    unbilled_orders = (
        orders.filter(
            Q(status=ServiceOrder.Status.DONE)
            | Q(status=ServiceOrder.Status.INVOICED, sales_invoice__status=SalesInvoice.Status.DRAFT)
        )
        .select_related("customer", "contract", "technician", "sales_invoice")
        .prefetch_related("materials")
        .order_by("completed_at", "id")
    )
    for order in unbilled_orders:
        # فلتر الفترة كان على الإيراد وحده؛ أمر منفّذ في فبراير كان يظهر
        # في «غير المفوتر» داخل تقرير يناير. الفلتر هنا على تاريخ الإنجاز
        # (ومعه تاريخ الأمر لو الأمر قديم بلا وقت إنجاز مسجّل) — M-104.
        if date_from or date_to:
            done_day = _accounting_completion_date(order)
            done_day = done_day or order.scheduled_date or order.order_date
            if done_day is None:
                continue
            if date_from and done_day < date_from:
                continue
            if date_to and done_day > date_to:
                continue
        monthly = order.contract_id and is_subscription(order.contract)
        # قرار ٣/١٠: أمر الاشتراك يُفوتر مرة واحدة — المبلغ الثابت بقيمته
        # وأمر الساعات بأجرته — فالتقدير يشمل الخدمة دائمًا ويطابق الفاتورة.
        estimated = order_billable_amount(order, include_service=True)
        # مسودة الفاتورة ليست إيرادًا: الأمر يبقى في «غير المفوتر» حتى
        # الترحيل، والمبلغ المفوتر (المسودة) هو الحقيقة لا تقدير الأمر (M-105).
        if order.sales_invoice_id is not None and order.sales_invoice.status == SalesInvoice.Status.DRAFT:
            estimated = order.billed_amount or estimated
        unbilled_total += estimated
        unbilled.append(
            {
                "id": order.pk,
                "title": order.title,
                "customer_name": order.customer.name if order.customer_id else None,
                "contract_title": order.contract.title if order.contract_id else None,
                "technician_name": order.technician.full_name_ar if order.technician_id else None,
                "completed_at": order.completed_at.isoformat() if order.completed_at else None,
                "estimated_amount": str(estimated),
                "covered_by_subscription": bool(monthly),
                "invoice_status": order.sales_invoice.status if order.sales_invoice_id else None,
                "invoice_number": order.sales_invoice.number if order.sales_invoice_id else None,
            }
        )

    # أوامر بمبلغ ثابت (> 0) تحت عقد اشتراك شهري لم تُفوتر بعد: قرار ٣/١٠
    # أنها تُفوتر مرة واحدة — مع أول دورة تالية أو كمستند منفرد. القائمة
    # تبقى للمتابعة: كل صف هنا مستحق لم تُصدر فاتورته بعد.
    fixed_under_subscription = []
    fixed_under_subscription_total = Decimal("0")
    fixed_orders = (
        orders.filter(
            contract__billing_mode__in=[
                ServiceContract.BillingMode.MONTHLY,
                ServiceContract.BillingMode.ANNUAL,
            ],
            amount__gt=0,
            status=ServiceOrder.Status.DONE,
            sales_invoice__isnull=True,
        )
        .select_related("customer", "contract")
        .order_by("completed_at", "id")
    )
    for order in fixed_orders:
        reference_day = _accounting_completion_date(order)
        if reference_day is None:
            reference_day = order.scheduled_date or order.order_date or today
        period_start, period_end = _period_for(order.contract, reference_day)
        fixed_under_subscription_total += order.amount
        fixed_under_subscription.append(
            {
                "id": order.pk,
                "title": order.title,
                "customer_name": order.customer.name if order.customer_id else None,
                "contract": order.contract_id,
                "contract_title": order.contract.title,
                "amount": str(_money(order.amount)),
                "completed_at": order.completed_at.isoformat() if order.completed_at else None,
                "period": f"{period_start:%Y-%m}",
                "period_start": str(period_start),
                "period_end": str(period_end),
            }
        )

    # أعمار ذمم الخدمة: تقرير الإيراد يقول كم كسبنا ولا يقول من دفع
    # ومن تأخر. الأعمار هنا على فواتير الخدمة المرحّلة وحدها (المبنية من
    # أمر شغل أو دورة اشتراك)، بالمتبقي الفعلي بعد الإيصالات والمرتجعات
    # وتخصيصات الدفعات المقدمة — نفس دالة المتبقي التي تستخدمها بقية
    # التقارير، فلا رقم خاص بالخدمة يخالف كشف العميل (M-104).
    from retail.services import invoice_remaining_for_allocation, invoice_remaining_precompute

    aging_invoices = (
        SalesInvoice.objects.filter(company=company, status=SalesInvoice.Status.POSTED)
        .filter(Q(service_orders__isnull=False) | Q(service_billing_cycle__isnull=False))
        .select_related("customer")
        .distinct()
    )
    if branch is not None:
        aging_invoices = aging_invoices.filter(Q(branch=branch) | Q(branch__isnull=True))
    aging_buckets = {
        "current": Decimal("0"),
        "1-30": Decimal("0"),
        "31-60": Decimal("0"),
        "61-90": Decimal("0"),
        "90+": Decimal("0"),
    }
    aging_rows = []
    aging_list = list(aging_invoices.order_by("due_date", "invoice_date", "id"))
    # المتبقي يُحسب بخريطة مجمّعة واحدة (نفس أرقام `invoice_remaining_for_allocation`)
    # بدل ستة استعلامات لكل فاتورة — تقرير الخدمات كان يمرّ على كل فواتير
    # الخدمة المرحّلة فكانت الشاشة تتباطأ خطيًا مع عدد الفواتير (بند ٣٩).
    aging_precomputed = invoice_remaining_precompute(company, aging_list)
    for invoice in aging_list:
        try:
            remaining = invoice_remaining_for_allocation(company, invoice, precomputed=aging_precomputed)
        except ValueError:
            continue
        if remaining <= 0:
            continue
        due = invoice.due_date or invoice.invoice_date
        days_overdue = (today - due).days
        if days_overdue <= 0:
            bucket = "current"
        elif days_overdue <= 30:
            bucket = "1-30"
        elif days_overdue <= 60:
            bucket = "31-60"
        elif days_overdue <= 90:
            bucket = "61-90"
        else:
            bucket = "90+"
        aging_buckets[bucket] += remaining
        aging_rows.append(
            {
                "invoice": invoice.pk,
                "number": invoice.number,
                "customer": invoice.customer.name if invoice.customer_id else None,
                "invoice_date": str(invoice.invoice_date),
                "due_date": str(due),
                "days_overdue": days_overdue,
                "bucket": bucket,
                "remaining": str(_money(remaining)),
            }
        )
    aging_total = sum(aging_buckets.values(), Decimal("0"))
    aging = {
        "as_of": str(today),
        "buckets": [{"bucket": key, "amount": str(_money(value))} for key, value in aging_buckets.items()],
        "total": str(_money(aging_total)),
        "invoices": aging_rows,
    }

    # أعمال تحت التنفيذ: تكلفة خامات الأوامر غير المنجزة المحتجزة في 1240
    # (أصل متداول) — تُقرأ من قيود الصرف نفسها لا من تقدير، وتفصيلها بالأمر
    # حتى يرى المالك رأس ماله العالق في شغل لم يُسلَّم (M-101).
    wip_rows = []
    wip_total = Decimal("0")
    open_orders = orders.exclude(status__in=(ServiceOrder.Status.DONE, ServiceOrder.Status.INVOICED))
    for order in open_orders.select_related("customer").prefetch_related("materials"):
        cost = sum((material.total_cost or Decimal("0")) for material in order.materials.all() if material.consumed)
        cost = _money(cost)
        if cost <= 0:
            continue
        wip_total += cost
        wip_rows.append(
            {
                "id": order.pk,
                "title": order.title,
                "customer_name": order.customer.name if order.customer_id else None,
                "status": order.status,
                "status_display": order.get_status_display(),
                "material_cost": str(cost),
            }
        )
    wip = {
        "total": str(_money(wip_total)),
        "account_code": "1240",
        "label": "أعمال تحت التنفيذ — تكلفة خامات أوامر لم تُنجز (أصل متداول، لا تدخل قائمة الدخل بعد)",
        "orders": wip_rows,
    }

    total_revenue = sum((Decimal(row["revenue"]) for row in by_period), Decimal("0"))
    return {
        "total_revenue": str(_money(total_revenue)),
        "revenue_by_contract": by_contract,
        "revenue_by_customer": by_customer,
        "revenue_by_period": by_period,
        "wip": wip,
        "aging": aging,
        "invoice_adjustments": invoice_adjustments,
        "invoice_adjustments_total": str(_money(invoice_adjustments_total)),
        "invoice_discounts": invoice_discounts,
        "invoice_discounts_total": str(_money(invoice_discounts_total)),
        "open_by_technician": open_by_technician,
        "unassigned_open": unassigned_open,
        "unbilled_done": unbilled,
        "unbilled_total": str(_money(unbilled_total)),
        "fixed_under_subscription_label": (
            "أوامر شغل بمبلغ ثابت تحت اشتراك شهري منفذة ولم تُفوتر بعد — تُفوتر مرة واحدة بقيمتها "
            "مع أول دورة تالية أو كمستند منفرد"
        ),
        "fixed_under_subscription": fixed_under_subscription,
        "fixed_under_subscription_total": str(_money(fixed_under_subscription_total)),
    }


# ---------------------------------------------------------------------------
# MH-011: توزيع تكلفة عمالة الفنيين على أوامر الشغل والعقود بالساعات
# ---------------------------------------------------------------------------


def technician_labor_allocation(cycle, *, branch=None) -> dict:
    """توزيع تكلفة عمالة الفنيين في دورة رواتب على أوامر الشغل والعقود بالساعات.

    تحليل ربحية **فقط**: لا قيد ولا ترحيل، ولا تغيير في تكلفة الشركة المسجلة
    على مركز الموظف — التكلفة تبقى حيث رحّلتها الرواتب، والتوزيع تحليلي.

    القاعدة (قرارات موثقة):
    - أساس التكلفة = ``PayrollResult.company_cost`` (الأجر + حصة صاحب العمل).
    - مقام الساعات = ``worked_hours + overtime_hours`` من سجل الحضور في فترة
      الدورة نفسها، فالوقت غير المفوتَر (إداري/سفر) يُستوعب في المعدل ويظهر
      «غير موزّع» بدل أن يختفي.
    - أمر شغل بلا ساعات (``actual_hours`` صفر) لا يأخذ تكلفة، ويُعدّ ويُعلن.
    - المعدل يُشتق من الدورة ويُعاد حسابه في كل قراءة، وتُعاد معه **بصمة**
      من مدخلاته: لو تغيّرت الدورة بعد توزيع محفوظ تغيّرت البصمة فيُعرف أن
      الرقم قديم، ولا يُخلط رقمان.
    """
    from hr.models import AttendanceRecord, PayrollCycle, PayrollResult

    if cycle is None:
        raise ValueError("دورة الرواتب مطلوبة لتوزيع تكلفة العمالة.")
    # القيم في النموذج صغيرة ("posted"/"paid")، والمقارنة كانت بنصوص كبيرة
    # فلا تمرّ أي دورة أبدًا — الحارس كان يمنع التقرير كله لا المسودة وحدها.
    if cycle.status not in (PayrollCycle.Status.POSTED, PayrollCycle.Status.PAID):
        raise ValueError("توزيع عمالة الفنيين من دورة مرتبات مرحّلة فقط — الدورة غير المرحّلة أرقامها قد تتغير.")
    period_start, period_end = cycle.period_start, cycle.period_end
    if period_start is None or period_end is None:
        raise ValueError("فترة الدورة غير محددة — لا توزيع بلا فترة.")

    results = list(PayrollResult.objects.filter(cycle=cycle).select_related("employee"))
    cost_by_employee: dict = {}
    employee_by_id: dict = {}
    for result in results:
        employee_by_id[result.employee_id] = result.employee
        cost_by_employee[result.employee_id] = cost_by_employee.get(result.employee_id, Decimal("0")) + _money(
            result.company_cost
        )

    if not cost_by_employee:
        return {
            "cycle": {
                "id": cycle.pk,
                "period_start": str(period_start),
                "period_end": str(period_end),
                "status": cycle.status,
            },
            "technicians": [],
            "contracts": [],
            "orders": [],
            "totals": {"cost": "0.00", "allocated": "0.00", "unallocated": "0.00", "orders_without_hours": 0},
            "basis": {
                "total_cost": "0.00",
                "total_hours": "0.00",
                "weighted_rate": None,
                "allocation_rate": "معدل كل فني على حدة: تكلفته ÷ ساعات حضوره",
            },
            "fingerprint": _labor_fingerprint(cycle, Decimal("0"), Decimal("0"), []),
            "note_ar": "لا نتائج رواتب في هذه الدورة — لا توزيع.",
        }

    # أساس تاريخ الإنجاز المحاسبي لا تاريخ الأمر: أمر فُتح في دورة وأُنجز
    # في التالية كان يأخذ عمالة دورة لم يعمل فيها. القديم بلا completed_date
    # يرجع لتاريخ completed_at ثم تاريخ الأمر حتى لا يختفي.
    from django.db.models.functions import Coalesce, TruncDate

    orders_qs = (
        ServiceOrder.objects.filter(
            company_id=cycle.company_id,
            technician_id__in=list(cost_by_employee),
            status__in=(ServiceOrder.Status.DONE, ServiceOrder.Status.INVOICED),
        )
        .annotate(completion_day=Coalesce("completed_date", TruncDate("completed_at"), "order_date"))
        .filter(completion_day__gte=period_start, completion_day__lte=period_end)
        .select_related("contract")
    )
    if branch is not None:
        orders_qs = orders_qs.filter(branch_scope_q(branch))
    orders = list(orders_qs)

    attendance_rows = (
        AttendanceRecord.objects.filter(
            employee_id__in=list(cost_by_employee),
            work_date__gte=period_start,
            work_date__lte=period_end,
        )
        .values("employee_id")
        .annotate(worked=Sum("worked_hours"), overtime=Sum("overtime_hours"))
    )
    attended_hours: dict = {
        row["employee_id"]: (row["worked"] or Decimal("0")) + (row["overtime"] or Decimal("0"))
        for row in attendance_rows
    }

    orders_by_employee: dict = {}
    for order in orders:
        orders_by_employee.setdefault(order.technician_id, []).append(order)

    technicians, order_rows, contracts = [], [], {}
    total_cost = Decimal("0")
    total_allocated = Decimal("0")
    total_hours = Decimal("0")
    without_hours_count = 0

    for employee_id, cost in sorted(cost_by_employee.items(), key=lambda item: str(employee_by_id[item[0]].code)):
        employee = employee_by_id[employee_id]
        hours = attended_hours.get(employee_id, Decimal("0"))
        total_cost += cost
        total_hours += hours
        rate = None
        if hours > 0:
            rate = (cost / hours).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)

        allocated = Decimal("0")
        employee_orders = orders_by_employee.get(employee_id, [])
        order_hours = Decimal("0")
        reason = ""
        if rate is None:
            reason = "لا ساعات حضور مسجلة في فترة الدورة — التكلفة غير موزّعة."
        elif not any(Decimal(str(row.actual_hours or "0")) > 0 for row in employee_orders):
            reason = "ساعات حضور مسجلة بلا أوامر شغل مكتملة بساعات في الفترة — التكلفة كلها غير موزّعة."
        for order in sorted(employee_orders, key=lambda row: (row.order_date or datetime.date.min, row.pk)):
            hours_on_order = Decimal(str(order.actual_hours or "0"))
            order_hours += hours_on_order
            if hours_on_order <= 0:
                without_hours_count += 1
                continue
            share = _money(rate * hours_on_order) if rate is not None else Decimal("0")
            allocated += share
            order_rows.append(
                {
                    "order_id": order.pk,
                    "title": order.title,
                    "contract_id": order.contract_id,
                    "contract_name": order.contract.title if order.contract_id else "",
                    "technician_id": employee_id,
                    "order_date": str(order.order_date) if order.order_date else "",
                    "actual_hours": str(_hours(hours_on_order)),
                    "allocated_cost": str(share),
                }
            )
            contract = contracts.setdefault(
                order.contract_id,
                {
                    "contract_id": order.contract_id,
                    "contract_name": order.contract.title if order.contract_id else "",
                    "hours": Decimal("0"),
                    "allocated_cost": Decimal("0"),
                },
            )
            contract["hours"] += hours_on_order
            contract["allocated_cost"] += share

        total_allocated += allocated
        technicians.append(
            {
                "employee_id": employee_id,
                "employee_code": employee.code,
                "employee_name": employee.full_name_ar,
                "cost": str(_money(cost)),
                "attended_hours": str(_hours(hours)),
                "order_hours": str(_hours(order_hours)),
                "rate_per_hour": str(rate) if rate is not None else None,
                "allocated_cost": str(_money(allocated)),
                "unallocated_cost": str(_money(cost - allocated)),
                "orders_count": len([row for row in employee_orders if Decimal(str(row.actual_hours or "0")) > 0]),
                "orders_without_hours": len(
                    [row for row in employee_orders if Decimal(str(row.actual_hours or "0")) <= 0]
                ),
                "reason": reason,
            }
        )

    unallocated = total_cost - total_allocated
    note = ""
    if unallocated < 0:
        note = (
            "ساعات الأوامر أكبر من ساعات الحضور المسجلة لبعض الفنيين — الجزء السالب يعني توزيعًا "
            "يفوق التكلفة، راجع سجلات الحضور."
        )
    return {
        "cycle": {
            "id": cycle.pk,
            "period_start": str(period_start),
            "period_end": str(period_end),
            "status": cycle.status,
        },
        "technicians": technicians,
        "contracts": sorted(
            (
                {
                    "contract_id": row["contract_id"],
                    "contract_name": row["contract_name"],
                    "hours": str(_hours(row["hours"])),
                    "allocated_cost": str(_money(row["allocated_cost"])),
                }
                for row in contracts.values()
            ),
            key=lambda item: (item["contract_name"] or "", item["contract_id"] or 0),
        ),
        "orders": order_rows,
        "totals": {
            "cost": str(_money(total_cost)),
            "allocated": str(_money(total_allocated)),
            "unallocated": str(_money(unallocated)),
            "orders_without_hours": without_hours_count,
        },
        # المعدل المجمّع مرجّح وليس المعدل المستخدم: التوزيع يستخدم معدل كل فني
        # على حدة (تكلفته ÷ ساعاته)، والمجموع هنا معلومة إجمالية فقط.
        "basis": {
            "total_cost": str(_money(total_cost)),
            "total_hours": str(_hours(total_hours)),
            "weighted_rate": str((total_cost / total_hours).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP))
            if total_hours > 0
            else None,
            "allocation_rate": "معدل كل فني على حدة: تكلفته ÷ ساعات حضوره",
        },
        "fingerprint": _labor_fingerprint(cycle, total_cost, total_hours, orders),
        "note_ar": " ".join(
            part
            for part in (
                note,
                "تحليل ربحية: لا قيد ولا ترحيل. الوقت غير المفوتَر يظهر داخل «غير موزّع» لا مخفيًا في الأمر.",
                "التكلفة والمعدل على مستوى الشركة؛ الفرع يضيّق الأوامر فقط." if branch is not None else "",
            )
            if part
        ),
    }


def _hours(value) -> Decimal:
    return Decimal(str(value or "0")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _labor_fingerprint(cycle, total_cost, total_hours, orders) -> str:
    """بصمة مدخلات التوزيع: تغيّر الدورة أو الأوامر يعني أن توزيعًا محفوظًا قديم.

    ساعات الأوامر أساس التوزيع نفسه، فلا بد أن تدخل البصمة: تعديل
    ``actual_hours`` لأمر بعد حفظ توزيع يغيّر نصيبه، ولو غابت من البصمة
    لظهر التوزيع المحفوظ «حاليًا» وهو قديم. تدخل معرّفات الأوامر والعقد
    كذلك، فتغيير العقد أو إضافة أمر يغيّر البصمة.
    """
    import hashlib

    order_digest = hashlib.sha1(
        "|".join(
            f"{order.pk}:{_hours(order.actual_hours)}:{order.contract_id or 0}"
            for order in sorted(orders, key=lambda row: row.pk)
        ).encode("utf-8")
    ).hexdigest()
    raw = "|".join(
        [
            str(cycle.pk),
            str(cycle.status),
            str(getattr(cycle, "updated_at", "") or ""),
            str(_money(total_cost)),
            str(_hours(total_hours)),
            order_digest,
        ]
    )
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]
