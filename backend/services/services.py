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

from accounting.services import get_or_create_account, post_journal
from audit.services import log_action
from core.permissions import branch_scope_q
from retail.costing import consume_stock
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
    if contract.billing_mode == ServiceContract.BillingMode.MONTHLY:
        if contract.start_date is None:
            raise ValueError("عقد الاشتراك الشهري يحتاج تاريخ بدء.")
        if contract.price <= 0:
            raise ValueError("عقد الاشتراك الشهري يحتاج قيمة شهرية أكبر من صفر.")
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
    if contract.billing_mode == ServiceContract.BillingMode.MONTHLY and contract.end_date is None:
        raise ValueError("عقد الاشتراك الشهري يحتاج تاريخ انتهاء قبل الإكمال حتى لا تُولَّد فواتير بعده.")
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
    issue_date = issue_date or timezone.localdate()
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
        )
        if tracking == Product.TrackingMode.BATCH:
            consume_batch(
                material.batch, material.quantity, product=material.product, branch=order.branch, company=order.company
            )
        elif tracking == Product.TrackingMode.SERIAL:
            sell_serials(serial_rows)
        journal = None
        if total_cost > 0:
            journal = post_journal(
                company=order.company,
                entry_date=issue_date,
                description=f"صرف خامة لأمر شغل خدمة — {order.title}",
                lines=[
                    {
                        "account": get_or_create_account(order.company, "5000"),
                        "debit": total_cost,
                        "credit": Decimal("0"),
                    },
                    {
                        "account": get_or_create_account(order.company, "1200"),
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


@transaction.atomic
def complete_order(order_id, *, actual_hours=None, completion_notes=None, actor=None) -> ServiceOrder:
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
        order.actual_hours = actual_hours
    if completion_notes is not None:
        order.completion_notes = str(completion_notes)
    consume_order_materials(order.pk, actor=actor)
    order.status = ServiceOrder.Status.DONE
    order.completed_at = timezone.now()
    order.save(update_fields=["actual_hours", "completion_notes", "status", "completed_at", "updated_at"])
    _log(actor, order.company, "complete", "service_order", order, order.title)
    # أمر بمبلغ ثابت تحت اشتراك شهري: يُفوتر مرة واحدة عند التسليم.
    _invoice_fixed_order_at_delivery(order, actor=actor)
    return order


def _invoice_fixed_order_at_delivery(order, actor=None):
    """أمر بمبلغ ثابت تحت اشتراك شهري: يُفوتر **مرة واحدة عند التسليم**.

    دورة العقد تغطي قيمة الاشتراك وحدها، وأمر الاشتراك لا يُفوتر منفردًا
    (`create_invoice_from_orders` يرفضه)، فمبلغ الأمر الثابت كان يبقى خارج
    أي فاتورة للأبد — إيراد خدمة قُدّمت ولم تُعترف بها. الاعتراف بالإيراد
    عند تقديم الخدمة: فاتورة مسودة تُنشأ لحظة الإنجاز.

    الحارس المزدوج ضد التفويت مرتين:
    - علم على الأمر: `sales_invoice` + `invoiced_at` — أمر موسوم مفوتر
      لا يدخل هنا ولا في دورة العقد (الدورة تصفّي `sales_invoice__isnull`).
    - العلاقة نفسها: فاتورة الأمر عمود واحد على صف الأمر، فلا يمكن أن
      يشير أمر إلى فاتورتين مهما أُعيد الإرسال أو تزامن الطلبان.
    """
    if order.sales_invoice_id is not None or order.contract_id is None:
        return None
    if order.contract.billing_mode != ServiceContract.BillingMode.MONTHLY:
        return None
    if (order.amount or Decimal("0")) <= 0:
        return None
    if order.customer_id is None or order.branch_id is None:
        # بلا عميل أو فرع لا فاتورة: يبقى المبلغ ظاهرًا في تقرير المال
        # المعلّق حتى تُستكمل بيانات الأمر.
        return None
    product = _service_product(order.company)
    lines = [
        {
            "product": product,
            "quantity": Decimal("1"),
            "unit_price": _money(order.amount),
            "description": order.title[:255],
            "tax_rate": order.tax_rate,
            "discount_amount": Decimal("0"),
        }
    ]
    lines.extend(_material_invoice_lines(order, product))
    invoice = _create_sales_invoice(
        company=order.company,
        branch=order.branch,
        customer=order.customer,
        invoice_date=timezone.localdate(),
        notes=f"أمر شغل — {order.title} (مبلغ ثابت ضمن اشتراك شهري)",
        lines=lines,
        actor=actor,
    )
    order.status = ServiceOrder.Status.INVOICED
    order.sales_invoice = invoice
    order.billed_amount = order_billable_amount(order)
    order.invoiced_at = timezone.now()
    order.save(update_fields=["status", "sales_invoice", "billed_amount", "invoiced_at", "updated_at"])
    _log(
        actor,
        order.company,
        "invoice",
        "service_order",
        order,
        invoice.number,
        {"invoice": invoice.pk, "at_delivery": True},
    )
    return invoice


@transaction.atomic
def reopen_order(order_id, actor=None) -> ServiceOrder:
    order = _locked_order(order_id)
    if order.status == ServiceOrder.Status.INVOICED or order.sales_invoice_id:
        raise ValueError("لا يمكن إعادة فتح أمر مفوتر — اعكس الفاتورة وحرّر الأمر أولًا.")
    if order.status != ServiceOrder.Status.DONE:
        raise ValueError("لا يمكن إعادة فتح أمر ليس منفذًا.")
    order.status = ServiceOrder.Status.IN_PROGRESS
    order.completed_at = None
    order.save(update_fields=["status", "completed_at", "updated_at"])
    _log(actor, order.company, "reopen", "service_order", order, order.title)
    return order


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
    return product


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


def _create_sales_invoice(*, company, branch, customer, invoice_date, notes, lines, actor):
    """إنشاء فاتورة مبيعات مسودة بمسلسل retail نفسه (ترقيم/استحقاق/إجماليات)."""
    serializer = SalesInvoiceSerializer()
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
            "lines": _aggregate_service_invoice_lines(company, lines),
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
        if order.contract_id and order.contract.billing_mode == ServiceContract.BillingMode.MONTHLY:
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
    invoice = _create_sales_invoice(
        company=company,
        branch=first.branch,
        customer=first.customer,
        invoice_date=invoice_date or timezone.localdate(),
        notes="فاتورة خدمات — أوامر شغل: " + "، ".join(o.title for o in orders),
        lines=lines,
        actor=actor,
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


def _cycle_period(contract, any_day: datetime.date):
    month_start, month_end = _month_bounds(any_day)
    start = max(month_start, contract.start_date or month_start)
    end = min(month_end, contract.end_date or month_end)
    if end < start:
        raise ValueError("الفترة خارج مدة العقد.")
    days_in_month = (month_end - month_start).days + 1
    covered_days = (end - start).days + 1
    amount = _money(contract.price * Decimal(covered_days) / Decimal(days_in_month))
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
def generate_billing_cycle(contract_id, *, period_day=None, invoice_date=None, actor=None):
    """إنشاء دورة شهر واحد + فاتورتها المسودة. يعيد (cycle, created)."""
    contract = (
        ServiceContract.objects.select_for_update(of=("self",))
        .select_related("company", "branch", "customer")
        .get(pk=contract_id)
    )
    if contract.billing_mode != ServiceContract.BillingMode.MONTHLY:
        raise ValueError("العقد ليس اشتراكًا شهريًا.")
    if contract.status not in (ServiceContract.Status.ACTIVE, ServiceContract.Status.COMPLETED):
        raise ValueError("لا يمكن فوترة عقد ليس نشطًا أو مكتملًا.")
    if contract.status == ServiceContract.Status.COMPLETED and contract.end_date is None:
        raise ValueError("عقد مكتمل بلا تاريخ انتهاء — لا تُولَّد له فواتير اشتراك.")
    if contract.customer_id is None or contract.branch_id is None or contract.start_date is None:
        raise ValueError("العقد يحتاج عميلًا وفرعًا وتاريخ بدء قبل الفوترة.")
    period_day = period_day or timezone.localdate()
    if isinstance(period_day, str):
        period_day = datetime.date.fromisoformat(period_day)
    start, end, amount = _cycle_period(contract, period_day)
    # دورة لفترة لم تبدأ بعد: إيراد وذمة قبل الاستحقاق إن رُحّلت المسودة،
    # ودورة تحجز فترة شهرها فلا تُعاد بياناتها عند استحقاقها.
    today = timezone.localdate()
    if start > today:
        raise ValueError(f"فترة الفوترة ({start} — {end}) لم تبدأ بعد — لا تُولَّد دورة لفترة مستقبلية.")
    if isinstance(invoice_date, str):
        invoice_date = datetime.date.fromisoformat(invoice_date)
    if invoice_date is not None and invoice_date > today:
        raise ValueError(f"تاريخ الفاتورة ({invoice_date}) في المستقبل — لا تُفوتر دورة بتاريخ لم يأت بعد.")
    # دورة واحدة لكل شهر: المطابقة بالفترة المتداخلة لا بتطابق (بداية، نهاية)
    # حرفيًا — تعديل تاريخ بدء/انتهاء الاشتراك يغيّر حدود الفترة المحسوبة
    # لنفس الشهر، فكان يولّد دورة ثانية لنفس الشهر (3,100 + 2,000 لشهر واحد).
    existing = (
        ServiceBillingCycle.objects.select_for_update()
        .filter(contract=contract, period_start__lte=end, period_end__gte=start)
        .exclude(status=ServiceBillingCycle.Status.CANCELLED)
        .first()
    )
    if existing is not None:
        return existing, False

    orders = list(
        ServiceOrder.objects.select_for_update(of=("self",))
        .prefetch_related("materials__product")
        .filter(
            contract=contract,
            status=ServiceOrder.Status.DONE,
            sales_invoice__isnull=True,
        )
        .filter(
            Q(completed_at__date__gte=start, completed_at__date__lte=end)
            | Q(completed_at__isnull=True, scheduled_date__gte=start, scheduled_date__lte=end)
        )
        .order_by("id")
    )
    product = _service_product(contract.company)
    lines = []
    if amount > 0:
        lines.append(
            {
                "product": product,
                "quantity": Decimal("1"),
                "unit_price": amount,
                "description": f"اشتراك خدمة — {contract.title} ({start:%Y-%m})"[:255],
                "tax_rate": contract.tax_rate,
                "discount_amount": Decimal("0"),
            }
        )
    billed = {}
    for order in orders:
        order_billed = order_material_charge(order)
        # أجرة الساعات لا تدخل قيمة الاشتراك الثابتة؛ تُفوتر صراحة.
        if order.amount <= 0:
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

    cycle = ServiceBillingCycle.objects.create(
        company=contract.company,
        branch=contract.branch,
        contract=contract,
        period_start=start,
        period_end=end,
        invoice_date=invoice_date or max(start, min(timezone.localdate(), end)),
        amount=amount,
        created_by=actor,
    )
    invoice = _create_sales_invoice(
        company=contract.company,
        branch=contract.branch,
        customer=contract.customer,
        invoice_date=invoice_date or max(start, min(timezone.localdate(), end)),
        notes=f"اشتراك خدمة شهري — {contract.title} ({start} إلى {end})",
        lines=lines,
        actor=actor,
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
    as_of = as_of or timezone.localdate()
    if isinstance(as_of, str):
        as_of = datetime.date.fromisoformat(as_of)
    # as_of مستقبلي يولّد دورات لفترات لم تستحق (سنة قادمة = 12 دورة دفعة
    # واحدة). التوليد يقف عند اليوم دائمًا.
    if as_of > timezone.localdate():
        raise ValueError(f"تاريخ التوليد ({as_of}) في المستقبل — التوليد يقف عند اليوم فقط.")
    qs = (
        ServiceContract.objects.filter(
            billing_mode=ServiceContract.BillingMode.MONTHLY,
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


def service_reports(*, company, branch=None, date_from=None, date_to=None) -> dict:
    """إيراد مرحّل فقط + أوامر مفتوحة + منفذة غير مفوترة."""
    orders = ServiceOrder.objects.filter(company=company)
    cycles = ServiceBillingCycle.objects.filter(company=company)
    if branch is not None:
        orders = orders.filter(Q(branch=branch) | Q(branch__isnull=True))
        cycles = cycles.filter(Q(branch=branch) | Q(branch__isnull=True))

    posted_orders = orders.filter(sales_invoice__status=SalesInvoice.Status.POSTED)
    posted_cycles = cycles.filter(sales_invoice__status=SalesInvoice.Status.POSTED)
    if date_from:
        posted_orders = posted_orders.filter(sales_invoice__invoice_date__gte=date_from)
        posted_cycles = posted_cycles.filter(sales_invoice__invoice_date__gte=date_from)
    if date_to:
        posted_orders = posted_orders.filter(sales_invoice__invoice_date__lte=date_to)
        posted_cycles = posted_cycles.filter(sales_invoice__invoice_date__lte=date_to)

    def grouped(order_qs, cycle_qs, order_key, cycle_key, order_label, cycle_label):
        totals = {}
        for row in order_qs.values(order_key, order_label).annotate(total=Sum("billed_amount")):
            key = row[order_key]
            totals[key] = {
                "id": key,
                "name": row[order_label] or "بدون عقد",
                "revenue": _money(row["total"]),
            }
        for row in cycle_qs.values(cycle_key, cycle_label).annotate(total=Sum("amount")):
            key = row[cycle_key]
            if key not in totals:
                totals[key] = {"id": key, "name": row[cycle_label] or "بدون عقد", "revenue": Decimal("0")}
            totals[key]["revenue"] = _money(totals[key]["revenue"] + (row["total"] or Decimal("0")))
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
    for invoice_date, amount in posted_orders.values_list("sales_invoice__invoice_date", "billed_amount"):
        key = invoice_date.strftime("%Y-%m")
        period_totals[key] = period_totals.get(key, Decimal("0")) + amount
    for invoice_date, amount in posted_cycles.values_list("sales_invoice__invoice_date", "amount"):
        key = invoice_date.strftime("%Y-%m")
        period_totals[key] = period_totals.get(key, Decimal("0")) + amount
    by_period = [{"period": key, "revenue": str(_money(period_totals[key]))} for key in sorted(period_totals)]

    today = timezone.localdate()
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
    for order in (
        orders.filter(status=ServiceOrder.Status.DONE)
        .select_related("customer", "contract", "technician")
        .prefetch_related("materials")
        .order_by("completed_at", "id")
    ):
        monthly = order.contract_id and order.contract.billing_mode == ServiceContract.BillingMode.MONTHLY
        # نفس قاعدة دورة الاشتراك: الأمر بمبلغ ثابت (> 0) تغطيه قيمة
        # الاشتراك، وأمر الاشتراك بلا مبلغ ثابت تُفوتر أجرة ساعاته صراحةً.
        # استثناء الأجرة لكل أوامر الاشتراك كان يعرض 0 بينما الفاتورة
        # تدرج الساعات — تقرير يخالف الفوترة.
        service_charge_billed = (not monthly) or (order.amount or Decimal("0")) <= 0
        estimated = order_billable_amount(order, include_service=service_charge_billed)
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
            }
        )

    # أوامر بمبلغ ثابت (> 0) تحت عقد اشتراك شهري: دورة العقد تغطي الخدمة
    # بالاشتراك، والأمر لا يُفوتر منفردًا — فمبلغه الثابت لا يدخل أي
    # فاتورة. القرار المحاسبي مفتوح (هل يُفوتر فوق الاشتراك؟)، فهذا
    # التقرير يُظهر المال المعلّق بوضوح ولا يغيّر الفوترة نفسها.
    fixed_under_subscription = []
    fixed_under_subscription_total = Decimal("0")
    fixed_orders = (
        orders.filter(
            contract__billing_mode=ServiceContract.BillingMode.MONTHLY,
            amount__gt=0,
            status=ServiceOrder.Status.DONE,
            sales_invoice__isnull=True,
        )
        .select_related("customer", "contract")
        .order_by("completed_at", "id")
    )
    for order in fixed_orders:
        if order.completed_at is not None:
            reference_day = timezone.localtime(order.completed_at).date()
        else:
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

    total_revenue = sum((Decimal(row["revenue"]) for row in by_period), Decimal("0"))
    return {
        "total_revenue": str(_money(total_revenue)),
        "revenue_by_contract": by_contract,
        "revenue_by_customer": by_customer,
        "revenue_by_period": by_period,
        "open_by_technician": open_by_technician,
        "unassigned_open": unassigned_open,
        "unbilled_done": unbilled,
        "unbilled_total": str(_money(unbilled_total)),
        "fixed_under_subscription_label": (
            "أوامر شغل بمبلغ ثابت تحت اشتراك شهري منفذة ولم تُفوتر بعد — تُفوتر عند التسليم، "
            "وما يظهر هنا أمر تعذّرت فوترته (بلا عميل أو فرع مثلًا)"
        ),
        "fixed_under_subscription": fixed_under_subscription,
        "fixed_under_subscription_total": str(_money(fixed_under_subscription_total)),
    }
