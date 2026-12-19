"""خدمات الاستيراد والتصدير: توزيع التكلفة، الاستلام، الجمارك، البيع، والربحية.

كل الترحيل يمر عبر ``accounting.services.post_journal``، وكل حساب يُقرأ
بكوده من دليل الشركة — لا كود حساب محفور ولا إنشاء تلقائي لحساب.
"""

from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.utils import timezone

from accounting.services import get_account, get_or_create_account, journal_entry_is_effective, post_journal
from audit.services import log_action
from core.numbering import assign_number
from retail.accounts import resolve_product_accounts
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, SalesReturn
from retail.serializers import SalesInvoiceSerializer

from .models import (
    UNIT4,
    CustomsDeclaration,
    Shipment,
    ShipmentCost,
    ShipmentLine,
    ShipmentSale,
    ShipmentSaleLine,
    money,
)

# الحسابات المستخدمة — أكواد الدليل الافتراضي، وتُقرأ من دليل الشركة.
SUPPLIER_PAYABLE_CODE = "2000"  # الموردون — ذمم دائنة
VAT_CODE = "2100"  # ضريبة القيمة المضافة (مدخلات على الاستيراد)
ACCRUED_EXPENSE_CODE = "2120"  # مصروفات مستحقة (شحن/تأمين/رسوم/جمارك)
COST_VARIANCE_CODE = "5100"  # فروقات التكلفة المعيارية (طريقة STD فقط)
CUSTOMS_DIFFERENCE_CODE = "5990"  # فروقات تسوية ضريبية — الفرق الجمركي

COUNTER_FIELD = "trade_shipment"
NUMBER_PREFIX = "SHP"


def _log(user, company, action, resource_type, obj, label, details=None):
    details = dict(details or {})
    if action not in {"create", "update", "delete", "post", "reverse", "reopen"}:
        details.setdefault("event", action)
        action = "update"
    log_action(
        user=user,
        company=company,
        action=action,
        resource_type=resource_type,
        object_id=obj.pk,
        label=label,
        details=details,
    )


def _require_company(company, document, label: str) -> None:
    """مستند من شركة أخرى لا يُعالج ولو وصل معرّفه في جسم الطلب."""
    if document.company_id != company.pk:
        # «لا تتبع»: الملصق مؤنث في كل نداءات هذه الدالة (شحنة/فاتورة/تكلفة).
        raise ValueError(f"{label} لا تتبع الشركة النشطة.")


def _require_branch_scope(branch_scope, document, label: str) -> None:
    """نطاق الفرع: مستند فرع آخر خارج نطاق المستخدم يُرفض.

    المستند بلا فرع (قديم) يبقى في نطاق كل الفروع كقاعدة المشروع.
    """
    if branch_scope is None or document.branch_id is None:
        return
    if document.branch_id != branch_scope.pk:
        raise ValueError(f"{label} من فرع آخر خارج نطاقك.")


def _locked_shipment(shipment_id, company) -> Shipment:
    shipment = (
        Shipment.objects.select_for_update(of=("self",))
        .select_related("branch", "supplier", "warehouse", "currency")
        .filter(pk=shipment_id)
        .first()
    )
    if shipment is None:
        raise ValueError("الشحنة غير موجودة.")
    _require_company(company, shipment, "الشحنة")
    return shipment


# ---------------------------------------------------------------- التكلفة


def _assert_single_customs_duty(shipment: Shipment) -> None:
    """الرسم الجمركي مصدره واحد: بند تكلفة أو بيان — لا الاثنان.

    costs_total يجمع بنود التكلفة كلها بما فيها بند CUSTOMS، وcustoms_duty
    يضيف رسم البيان فوقها. وجودهما معًا كان يُرسمل الرسم مرتين في
    المخزون بلا تحذير (M-045).
    """
    duty = shipment.customs_duty
    if duty > 0 and shipment.costs.filter(kind=ShipmentCost.Kind.CUSTOMS).exists():
        raise ValueError(
            "الرسم الجمركي مسجَّل مرتين: بند تكلفة «رسوم جمركية» وبيان جمركي برسم مستحق "
            f"({duty}). احتفظ بواحد: احذف بند التكلفة واترك البيان، أو صفّر رسم البيان."
        )


def allocate_costs(shipment: Shipment, *, save: bool = True) -> dict:
    """توزيع التكاليف على بنود الشحنة وحساب تكلفة الوحدة الواقعة.

    التكلفة الكلية = بنود التكلفة + الرسم الجمركي المستحق من البيان.
    التوزيع بنسبة قيمة البند (أو بالكمية حسب اختيار الشحنة)، والباقي من
    التقريب على آخر بند حتى يساوي مجموع التوزيع التكلفة الكلية بالقرش.
    """
    # شحنة مستلمة: قيمتها الواقعة مُرحّلة في المخزون بقيد الاستلام.
    # إعادة التوزيع بعدها كانت تكتب landed_unit_cost و landed_total من
    # جديد بلا أي قيد، فيصير رقم الشحنة غير رقم دفتر المخزون و1200.
    # التصحيح بعد الاستلام بتسوية قيمة موثقة لا بإعادة توزيع صامتة.
    if shipment.received_at is not None:
        raise ValueError(
            "شحنة مستلمة: لا إعادة توزيع للتكاليف — التكلفة الواقعة مُرحّلة في المخزون بقيد الاستلام. "
            "صحّح القيمة بتسوية قيمة موثقة بدل إعادة التوزيع."
        )
    _assert_single_customs_duty(shipment)
    lines = list(shipment.lines.select_related("product").order_by("id"))
    if not lines:
        raise ValueError("أضف بندًا واحدًا على الأقل للشحنة قبل توزيع التكلفة.")
    total_costs = money(shipment.costs_total + shipment.customs_duty)
    goods = Decimal("0")
    total_quantity = Decimal("0")
    for line in lines:
        line.recalculate(save=False)
        goods += line.line_total_egp
        total_quantity += line.quantity
    if total_quantity <= 0:
        raise ValueError("لا كمية في بنود الشحنة للتوزيع عليها.")

    by_quantity = shipment.allocation_method == Shipment.AllocationMethod.QUANTITY or goods <= 0
    if by_quantity:
        weights = [line.quantity / total_quantity for line in lines]
    else:
        weights = [line.line_total_egp / goods for line in lines]

    remaining = total_costs
    for index, (line, weight) in enumerate(zip(lines, weights, strict=True)):
        share = remaining if index == len(lines) - 1 else money(total_costs * weight)
        remaining -= share
        line.allocated_cost = money(share)
        line.landed_total = money(line.line_total_egp + line.allocated_cost)
        line.landed_unit_cost = (line.landed_total / line.quantity).quantize(UNIT4, rounding=ROUND_HALF_UP)
        if save:
            line.save(
                update_fields=[
                    "line_total_fc",
                    "line_total_egp",
                    "allocated_cost",
                    "landed_total",
                    "landed_unit_cost",
                ]
            )
    return {
        "goods_value": money(goods),
        "costs_total": shipment.costs_total,
        "customs_duty": shipment.customs_duty,
        "landed_total": money(goods + total_costs),
        "lines": len(lines),
    }


# --------------------------------------------------------------- الاستلام


def receive_shipment(
    shipment_id,
    *,
    company,
    actor=None,
    branch_scope=None,
    warehouse=None,
    movement_date=None,
) -> Shipment:
    """استلام الشحنة في المخزون بتكلفتها الواقعة، وقيد استلام واحد متوازن.

    المخزون يُستلم بتكلفة الوحدة الواقعة (فيحمل الشحن والجمارك داخل قيمة
    المخزون)، والمقابل: ذمم المورّد بقيمة البضاعة، ومصروفات مستحقة ببنود
    التكلفة والرسم الجمركي.
    """
    with transaction.atomic():
        shipment = _locked_shipment(shipment_id, company)
        _require_branch_scope(branch_scope, shipment, "الشحنة")
        if shipment.status == Shipment.Status.CANCELLED:
            raise ValueError("الشحنة ملغاة — لا يمكن استلامها.")
        if shipment.received_at is not None:
            raise ValueError("هذه الشحنة استُلمت بالفعل — لا استلام ثانٍ لنفس الشحنة.")
        if shipment.status not in {Shipment.Status.ARRIVED, Shipment.Status.CLEARED}:
            raise ValueError("لا يمكن الاستلام قبل وصول الشحنة — سجّل الوصول أولًا.")
        if shipment.branch_id is None:
            raise ValueError("الشحنة تحتاج فرعًا قبل الاستلام.")
        if shipment.supplier_id is None:
            raise ValueError("الشحنة تحتاج مورّدًا قبل الاستلام.")
        declaration = CustomsDeclaration.objects.filter(shipment=shipment).first()
        if declaration is not None and declaration.status != CustomsDeclaration.Status.POSTED:
            raise ValueError("اعتمد البيان الجمركي أولًا — الرسم الجمركي جزء من تكلفة الشحنة.")

        totals = allocate_costs(shipment)
        target_warehouse = warehouse if warehouse is not None else shipment.warehouse
        previous_warehouse_id = shipment.warehouse_id
        if target_warehouse is not None and shipment.warehouse_id != target_warehouse.pk:
            # المخزن الذي استُلمت فيه هو مخزن الشحنة: بلا تحديثه كان البيع
            # يصرف من مخزن آخر (أو من مخزون بلا مخزن) ورصيد المخزن يختلف.
            shipment.warehouse = target_warehouse
        if target_warehouse is not None and target_warehouse.branch_id != shipment.branch_id:
            raise ValueError("مخزن الاستلام يجب أن يكون في فرع الشحنة.")

        entry_date = shipment.arrival_date or timezone.localdate()
        # صنف متتبع بالتشغيلة: بند الشحنة لا يحمل رقم تشغيلة ولا تاريخ
        # صلاحية، فالاستلام كان يزيد المخزون العام والطبقات ويترك رصيد
        # التشغيلات صفرًا — مخزون فعلي بلا تتبع. يُرفض الاستلام كله قبل
        # أي حركة بدل تسجيل رصيدين مختلفين.
        tracked_lines = [
            line.product.name
            for line in shipment.lines.select_related("product").order_by("id")
            if line.product.tracking_mode == Product.TrackingMode.BATCH
        ]
        if tracked_lines:
            raise ValueError(
                "أصناف متتبعة بالتشغيلة في الشحنة ("
                + "، ".join(tracked_lines[:5])
                + "): بند الشحنة لا يحمل رقم تشغيلة وتاريخ صلاحية، فالاستلام يزيد المخزون العام "
                "ويترك رصيد التشغيلات صفرًا. استلمها بإذن استلام يحمل التشغيلة، أو أضف رقم التشغيلة "
                "وتاريخ الصلاحية لبند الشحنة قبل الاستلام."
            )
        inventory_by_account: dict = {}
        inventory_total = Decimal("0")
        variance_total = Decimal("0")
        for line in shipment.lines.select_related("product").order_by("id"):
            result = receive_stock(
                company=shipment.company,
                branch=shipment.branch,
                product=line.product,
                quantity=line.quantity,
                unit_cost=line.landed_unit_cost,
                source_type="foreigntrade_shipment",
                source_id=str(shipment.pk),
                created_by=actor,
                warehouse=target_warehouse,
                movement_date=movement_date or shipment.arrival_date,
            )
            account = resolve_product_accounts(shipment.company, product=line.product)["inventory_account"]
            inventory_by_account[account] = inventory_by_account.get(account, Decimal("0")) + money(
                result["inventory_value"]
            )
            inventory_total += money(result["inventory_value"])
            variance_total += money(result.get("variance") or 0)

        goods_value = totals["goods_value"]
        costs_total = money(totals["costs_total"] + totals["customs_duty"])
        actual_total = money(goods_value + costs_total)
        difference = money(actual_total - inventory_total)

        lines = []
        for account, amount in sorted(inventory_by_account.items(), key=lambda item: item[0].code):
            if amount:
                lines.append({"account": account, "debit": amount, "credit": Decimal("0")})
        if difference > 0:
            lines.append(
                {
                    "account": get_account(shipment.company, COST_VARIANCE_CODE),
                    "debit": difference,
                    "credit": Decimal("0"),
                }
            )
        elif difference < 0:
            lines.append(
                {
                    "account": get_account(shipment.company, COST_VARIANCE_CODE),
                    "debit": Decimal("0"),
                    "credit": -difference,
                }
            )
        if goods_value:
            lines.append(
                {
                    "account": get_account(shipment.company, SUPPLIER_PAYABLE_CODE),
                    "debit": Decimal("0"),
                    "credit": goods_value,
                }
            )
        if costs_total:
            lines.append(
                {
                    "account": get_account(shipment.company, ACCRUED_EXPENSE_CODE),
                    "debit": Decimal("0"),
                    "credit": costs_total,
                }
            )
        debits = sum((line["debit"] for line in lines), Decimal("0"))
        credits = sum((line["credit"] for line in lines), Decimal("0"))
        if money(debits) != money(credits):
            raise ValueError(f"قيد الاستلام غير متوازن ({money(debits)} مقابل {money(credits)}) — راجع بنود الشحنة.")

        assign_number(shipment, COUNTER_FIELD, NUMBER_PREFIX)
        entry = post_journal(
            company=shipment.company,
            entry_date=entry_date,
            description=f"استلام شحنة {shipment.display_number}",
            lines=lines,
            source_type="foreigntrade_shipment",
            source_id=str(shipment.pk),
            created_by=actor,
            branch=shipment.branch,
        )
        shipment.status = Shipment.Status.CLEARED
        shipment.received_at = timezone.now()
        shipment.received_by = actor if getattr(actor, "pk", None) else None
        shipment.journal_entry = entry
        shipment.save(
            update_fields=[
                "status",
                "received_at",
                "received_by",
                "journal_entry",
                "number",
                "warehouse",
                "updated_at",
            ]
        )
        _log(
            actor,
            shipment.company,
            "post",
            "trade_shipment",
            shipment,
            f"استلام شحنة {shipment.display_number}",
            {
                "event": "trade_shipment_received",
                "journal_entry": entry.pk,
                "landed_total": str(totals["landed_total"]),
                "variance": str(variance_total),
                "warehouse_from": previous_warehouse_id,
                "warehouse_to": shipment.warehouse_id,
            },
        )
        return shipment


# ---------------------------------------------------------------- الجمارك


def post_customs_declaration(declaration_id, *, company, actor=None, branch_scope=None) -> CustomsDeclaration:
    """ترحيل البيان الجمركي: ضريبة الاستيراد على 2100، والفرق الجمركي على 5990.

    الرسم المستحق نفسه ليس هنا: يُرسمل داخل تكلفة الشحنة عند الاستلام.
    هنا الفرق بين المستحق والمدفوع فعليًا فقط — موجب يُثقل المصروفات
    المستحقة، وسالب يخفّضها.
    """
    with transaction.atomic():
        declaration = (
            CustomsDeclaration.objects.select_for_update(of=("self",))
            .select_related("shipment")
            .filter(pk=declaration_id)
            .first()
        )
        if declaration is None:
            raise ValueError("البيان الجمركي غير موجود.")
        _require_company(company, declaration.shipment, "الشحنة")
        _require_branch_scope(branch_scope, declaration.shipment, "الشحنة")
        if declaration.status == CustomsDeclaration.Status.POSTED:
            raise ValueError("البيان الجمركي مرحّل بالفعل — لا ترحيل مرتين.")
        if declaration.shipment.received_at is not None:
            raise ValueError("البيان الجمركي يُعتمد قبل استلام الشحنة — الشحنة استُلمت بالفعل.")
        if declaration.vat_amount < 0 or declaration.duty_amount < 0:
            raise ValueError("مبالغ البيان الجمركي لا تكون سالبة.")
        # رسم البيان مع بند تكلفة CUSTOMS = الرسم مرتين في التكلفة الواقعة.
        _assert_single_customs_duty(declaration.shipment)

        accrued = get_account(company, ACCRUED_EXPENSE_CODE)
        vat = get_account(company, VAT_CODE)
        lines = []
        if declaration.vat_amount:
            lines.append({"account": vat, "debit": declaration.vat_amount, "credit": Decimal("0")})
        difference = declaration.duty_difference
        if difference > 0:
            lines.append(
                {
                    "account": get_or_create_account(company, CUSTOMS_DIFFERENCE_CODE),
                    "debit": difference,
                    "credit": Decimal("0"),
                }
            )
        elif difference < 0:
            lines.append(
                {
                    "account": get_or_create_account(company, CUSTOMS_DIFFERENCE_CODE),
                    "debit": Decimal("0"),
                    "credit": -difference,
                }
            )
        credit_accrued = money(declaration.vat_amount + max(difference, Decimal("0")))
        debit_accrued = -difference if difference < 0 else Decimal("0")
        if debit_accrued:
            lines.append({"account": accrued, "debit": debit_accrued, "credit": Decimal("0")})
        if credit_accrued:
            lines.append({"account": accrued, "debit": Decimal("0"), "credit": credit_accrued})
        # بيان بلا مبالغ (إعفاء كامل): مستند فسح لا مستند مالي — لا شيء
        # يُقيّد، لكنه يُعتمد ويُغلق بلا قيد. رفضُه كان يُبقي الشحنة ببيان
        # مسودة إلى الأبد، واستلامها يرفض بيانًا مسودة.
        entry = None
        if lines:
            entry = post_journal(
                company=company,
                entry_date=declaration.declaration_date or timezone.localdate(),
                description=f"بيان جمركي {declaration.declaration_no or declaration.shipment.display_number}",
                lines=lines,
                source_type="foreigntrade_customs",
                source_id=str(declaration.pk),
                created_by=actor,
                branch=declaration.shipment.branch,
            )
        declaration.status = CustomsDeclaration.Status.POSTED
        declaration.journal_entry = entry
        declaration.posted_at = timezone.now()
        declaration.posted_by = actor if getattr(actor, "pk", None) else None
        declaration.save(update_fields=["status", "journal_entry", "posted_at", "posted_by", "updated_at"])
        _log(
            actor,
            company,
            "post",
            "trade_customs_declaration",
            declaration,
            f"بيان جمركي {declaration.declaration_no or declaration.shipment.display_number}",
            {
                "event": "trade_customs_posted",
                "journal_entry": entry.pk if entry is not None else None,
                "difference": str(difference),
            },
        )
        return declaration


# ------------------------------------------------------------------ البيع


@transaction.atomic
def create_invoice_from_shipment(
    shipment_id,
    *,
    company,
    lines,
    actor=None,
    customer=None,
    invoice_date=None,
    branch_scope=None,
    notes="",
    discount_total=None,
    currency=None,
    exchange_rate=None,
) -> SalesInvoice:
    """فاتورة بيع من شحنة مستلمة — بلا بيع أكثر من الكمية المتبقية.

    lines: [{"shipment_line": معرّف, "quantity": كمية, "unit_price": سعر بيع,
             "tax_rate": نسبة اختيارية}]
    الفاتورة تُنشأ مسودة بمسلسل retail نفسه (ترقيم/استحقاق/إجماليات)،
    وتُعتمد وتُرحَّل من شاشة فواتير المبيعات كالمعتاد.
    """
    shipment = _locked_shipment(shipment_id, company)
    _require_branch_scope(branch_scope, shipment, "الشحنة")
    if shipment.received_at is None:
        raise ValueError("لا بيع من شحنة لم تُستلم بعد — استلم الشحنة أولًا.")
    if shipment.status == Shipment.Status.CANCELLED:
        raise ValueError("الشحنة ملغاة — لا بيع منها.")
    if not lines:
        raise ValueError("حدد بندًا واحدًا على الأقل للفاتورة.")

    shipment_lines = {line.pk: line for line in shipment.lines.select_related("product")}
    invoice_lines = []
    zero_price_reasons: list[dict] = []
    sale_snapshots = []
    for row in lines:
        line_id = row.get("shipment_line") or row.get("line")
        try:
            line_id = int(line_id)
        except (TypeError, ValueError) as exc:
            raise ValueError("معرّف بند الشحنة غير صحيح.") from exc
        line = shipment_lines.get(line_id)
        if line is None:
            raise ValueError("بند الشحنة غير موجود في هذه الشحنة.")
        quantity = Decimal(str(row.get("quantity") or 0))
        if quantity <= 0:
            raise ValueError("كمية البيع يجب أن تكون أكبر من صفر.")
        if quantity > line.remaining_quantity:
            raise ValueError(f"الكمية المطلوبة من «{line.product.name}» أكبر من المتبقي ({line.remaining_quantity}).")
        unit_price = row.get("unit_price")
        # سعر صفر مسموح **موثّقًا** (عينة/هدية): يُشترط سبب في سطر البند،
        # والسعر السالب مرفوض دائمًا. الصفر بلا سبب يبقى مرفوضًا.
        zero_reason = str(row.get("zero_price_reason") or "").strip()
        if unit_price is None or Decimal(str(unit_price)) < 0:
            raise ValueError(f"حدد سعر بيع صحيحًا للصنف «{line.product.name}».")
        if Decimal(str(unit_price)) == 0 and len(zero_reason) < 3:
            raise ValueError(f"سعر الصنف «{line.product.name}» صفر — اكتب سبب البيع بسعر صفر (عينة/هدية) في البند.")
        # الشحنة قد تحمل الصنف نفسه في أكثر من سطر (تشغيلتان بسعر شراء أو
        # رسوم مختلفة)، والفاتورة تحمل كل صنف مرة واحدة (قيد
        # uniq_invoice_product): سطور الصنف الواحد بالسعر ونسبة الضريبة
        # نفسيهما تُجمع كمياتها في سطر واحد، وسعران مختلفان لصنف واحد في
        # فاتورة واحدة يُرفضان برسالة مفهومة لا بانفجار قيد التفرّد.
        key = (line.product_id, Decimal(str(unit_price)), Decimal(str(row.get("tax_rate") or 0)))
        # سبب السعر الصفري يُحفظ مع البند نفسه (وصفًا) فلا يضيع بعد الرد.
        zero_note = f"سعر صفر: {zero_reason}" if Decimal(str(unit_price)) == 0 else ""
        if zero_note:
            zero_price_reasons.append({"product": line.product.name, "reason": zero_reason})
        existing = next((item for item in invoice_lines if item[0] == line.product_id), None)
        if existing is not None and existing[1] != key:
            raise ValueError(
                f"الصنف «{line.product.name}» مطلوب بسعرين مختلفين في فاتورة واحدة — "
                "اجمع الكمية بسعر واحد أو أصدر فاتورتين."
            )
        if existing is not None:
            existing[2]["quantity"] += quantity
        else:
            invoice_lines.append(
                (
                    line.product_id,
                    key,
                    {
                        "product": line.product,
                        "quantity": quantity,
                        "unit_price": Decimal(str(unit_price)),
                        "description": (
                            f"{(line.description or line.product.name)[:200]} — {zero_note}"[:255]
                            if zero_note
                            else (line.description or line.product.name)[:255]
                        ),
                        "tax_rate": Decimal(str(row.get("tax_rate") or 0)),
                        "discount_amount": Decimal("0"),
                    },
                )
            )
        sale_snapshots.append(
            {
                "shipment_line": line,
                "quantity": quantity,
                "landed_unit_cost": line.landed_unit_cost,
                "cost_total": money(quantity * line.landed_unit_cost),
            }
        )

    payload = {
        "company": shipment.company,
        "branch": shipment.branch,
        "customer": customer,
        "invoice_date": invoice_date or timezone.localdate(),
        "payment_method": SalesInvoice.PaymentMethod.CREDIT,
        "discount_total": money(discount_total) if discount_total is not None else Decimal("0"),
        "notes": notes or f"بيع من شحنة {shipment.display_number}",
        "created_by": actor,
        "lines": [row for _product_id, _key, row in invoice_lines],
    }
    # عملة أجنبية بلا سعر صرف صريح = تقييم ١:١ بصمت — يُرفض بدل الافتراض.
    currency_obj = None
    if currency is not None:
        from core.models import Currency

        # يقبل معرّف عملة (من الـAPI) أو كائن عملة: المحلل يحتاج الكائن.
        currency_obj = currency if isinstance(currency, Currency) else Currency.objects.get(pk=currency)
        company_currency_id = getattr(shipment.company, "currency_id", None)
        if exchange_rate is None and company_currency_id is not None and currency_obj.pk != company_currency_id:
            raise ValueError(
                f"الفاتورة بعملة {currency_obj.code} وسعر الصرف غير محدد — مرّر سعر الصرف صراحةً "
                "(لا يُفترض ١:١ لعملة أجنبية)."
            )
        payload["currency"] = currency_obj
    if exchange_rate is not None:
        payload["exchange_rate"] = exchange_rate
    invoice = SalesInvoiceSerializer().create(payload)
    sale = ShipmentSale.objects.create(
        shipment=shipment, invoice=invoice, created_by=actor, warehouse=shipment.warehouse
    )
    for snapshot in sale_snapshots:
        ShipmentSaleLine.objects.create(sale=sale, **snapshot)
    _log(
        actor,
        shipment.company,
        "create",
        "trade_shipment_sale",
        sale,
        f"فاتورة من شحنة {shipment.display_number}",
        {
            "event": "trade_shipment_invoiced",
            "invoice": invoice.pk,
            "shipment": shipment.pk,
            "warehouse": shipment.warehouse_id,
            "zero_price_lines": zero_price_reasons,
        },
    )
    return invoice


def shipment_profitability(shipment: Shipment) -> dict:
    """ربحية شحنة: إيراد الفواتير المرحّلة صافي الخصم والمرتجعات − تكلفة المباع.

    الإيراد كان ``invoice.subtotal`` وحده، فيتجاهل خصم الفاتورة والمرتجعات
    المرحّلة ويُظهر ربحًا أعلى من الدفتر: فاتورة ٢٨٬٠٠٠ بخصم ٢٬٠٠٠ تُقرأ
    ٢٨٬٠٠٠، ومرتجع مرحّل لا يُنقص الإيراد ولا التكلفة. الإيراد هنا صافي
    (قبل الضريبة) كما في تقارير المبيعات، والتكلفة تُنقص بنفس نسبة المرتجع
    لأن المرتجع يعيد البضاعة للمخزون بتكلفتها.
    """
    sales = list(shipment.sales.select_related("invoice").prefetch_related("invoice__returns", "lines"))
    posted = [sale for sale in sales if sale.invoice.status == SalesInvoice.Status.POSTED]
    revenue = Decimal("0")
    returns_total = Decimal("0")
    cogs = Decimal("0")
    for sale in posted:
        invoice = sale.invoice
        gross = money(invoice.subtotal - invoice.discount_total)
        sale_returns = money(
            sum(
                (
                    money(ret.subtotal - ret.discount_total)
                    for ret in invoice.returns.all()
                    if ret.status == SalesReturn.Status.POSTED and journal_entry_is_effective(ret.journal_entry)
                ),
                Decimal("0"),
            )
        )
        sale_cogs = money(sum((line.cost_total for line in sale.lines.all()), Decimal("0")))
        revenue += money(gross - sale_returns)
        returns_total += sale_returns
        if sale_returns > 0 and gross > 0:
            cogs += money(sale_cogs * (gross - sale_returns) / gross)
        else:
            cogs += sale_cogs
    cogs = money(cogs)
    sold_quantity = sum((line.quantity for sale in posted for line in sale.lines.all()), Decimal("0"))
    reserved_quantity = sum(
        (
            line.quantity
            for sale in sales
            if sale.invoice.status not in ShipmentLine.DEAD_SALE_INVOICE_STATUSES
            and sale.invoice.status != SalesInvoice.Status.POSTED
            for line in sale.lines.all()
        ),
        Decimal("0"),
    )
    declaration = getattr(shipment, "customs_declaration", None)
    return {
        "shipment": shipment.pk,
        "number": shipment.display_number,
        "status": shipment.status,
        "goods_value": str(shipment.goods_value),
        "costs_total": str(shipment.costs_total),
        "customs_duty": str(shipment.customs_duty),
        "landed_total": str(shipment.landed_total),
        "revenue": str(money(revenue)),
        "returns": str(money(returns_total)),
        "cogs": str(cogs),
        "gross_profit": str(money(revenue - cogs)),
        "posted_invoices": len(posted),
        "draft_invoices": len(sales) - len(posted),
        "sold_quantity": str(sold_quantity),
        "reserved_quantity": str(reserved_quantity),
        "remaining_quantity": str(shipment.total_quantity - sold_quantity - reserved_quantity),
        "customs_difference": str(declaration.duty_difference) if declaration is not None else "0.00",
    }


# ------------------------------------------------------- حالة الشحنة وإلغاؤها


def dispatch_shipment(shipment_id, *, company, actor=None, branch_scope=None) -> Shipment:
    """تحويل المسودة إلى «في الطريق» بعد اكتمال بيانات الشحن."""
    with transaction.atomic():
        shipment = _locked_shipment(shipment_id, company)
        _require_branch_scope(branch_scope, shipment, "الشحنة")
        if shipment.status != Shipment.Status.DRAFT:
            raise ValueError("الشحنة ليست مسودة — لا يمكن شحنها.")
        if not shipment.lines.exists():
            raise ValueError("أضف بنود الشحنة قبل شحنها.")
        if shipment.shipping_date is None:
            raise ValueError("تاريخ الشحن مطلوب قبل تحويل الشحنة إلى «في الطريق».")
        shipment.status = Shipment.Status.IN_TRANSIT
        shipment.save(update_fields=["status", "updated_at"])
        _log(
            actor,
            company,
            "update",
            "trade_shipment",
            shipment,
            f"شحن {shipment.display_number}",
            {"event": "trade_shipment_dispatched"},
        )
        return shipment


def arrive_shipment(shipment_id, *, company, actor=None, branch_scope=None, arrival_date=None) -> Shipment:
    """تسجيل وصول الشحنة — شرط الاستلام."""
    with transaction.atomic():
        shipment = _locked_shipment(shipment_id, company)
        _require_branch_scope(branch_scope, shipment, "الشحنة")
        if shipment.status not in {Shipment.Status.DRAFT, Shipment.Status.IN_TRANSIT}:
            raise ValueError("لا يمكن تسجيل وصول شحنة في حالتها الحالية.")
        if arrival_date is not None:
            if shipment.shipping_date is not None and arrival_date < shipment.shipping_date:
                raise ValueError("تاريخ الوصول لا يسبق تاريخ الشحن.")
            shipment.arrival_date = arrival_date
        if shipment.arrival_date is None:
            shipment.arrival_date = timezone.localdate()
        shipment.status = Shipment.Status.ARRIVED
        shipment.save(update_fields=["status", "arrival_date", "updated_at"])
        _log(
            actor,
            company,
            "update",
            "trade_shipment",
            shipment,
            f"وصول {shipment.display_number}",
            {"event": "trade_shipment_arrived"},
        )
        return shipment


def cancel_shipment(shipment_id, *, company, actor=None, branch_scope=None) -> Shipment:
    """إلغاء شحنة لم تُستلم ولم يُبع منها شيء."""
    with transaction.atomic():
        shipment = _locked_shipment(shipment_id, company)
        _require_branch_scope(branch_scope, shipment, "الشحنة")
        if shipment.received_at is not None:
            raise ValueError("شحنة مستلمة لا تُلغى — صحّح بالعكس أو بتسوية مخزون.")
        if shipment.sales.exists():
            raise ValueError("شحنة صدرت منها فاتورة لا تُلغى.")
        if shipment.status == Shipment.Status.CANCELLED:
            raise ValueError("الشحنة ملغاة بالفعل.")
        shipment.status = Shipment.Status.CANCELLED
        shipment.save(update_fields=["status", "updated_at"])
        _log(
            actor,
            company,
            "update",
            "trade_shipment",
            shipment,
            f"إلغاء {shipment.display_number}",
            {"event": "trade_shipment_cancelled"},
        )
        return shipment


def profitability_report(company, *, shipment_ids=None) -> list:
    """ربحية كل شحنة (أو شحنات محددة) — صفوف جاهزة للتقرير."""
    queryset = Shipment.objects.filter(company=company).prefetch_related(
        "lines", "costs", "sales__invoice", "sales__lines"
    )
    if shipment_ids:
        queryset = queryset.filter(pk__in=shipment_ids)
    return [shipment_profitability(shipment) for shipment in queryset.order_by("-id")]


__all__ = [
    "allocate_costs",
    "arrive_shipment",
    "cancel_shipment",
    "create_invoice_from_shipment",
    "dispatch_shipment",
    "post_customs_declaration",
    "profitability_report",
    "receive_shipment",
    "shipment_profitability",
    "ShipmentLine",
]
