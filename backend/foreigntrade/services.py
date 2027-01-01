"""خدمات الاستيراد والتصدير: توزيع التكلفة، الاستلام، الجمارك، البيع، والربحية.

كل الترحيل يمر عبر ``accounting.services.post_journal``، وكل حساب يُقرأ
بكوده من دليل الشركة — لا كود حساب محفور ولا إنشاء تلقائي لحساب.
"""

from decimal import ROUND_HALF_UP, Decimal

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.db.models import F, Q, Sum
from django.db.models.fields import DecimalField
from django.utils import timezone

from accounting.services import (
    get_account,
    journal_entry_is_effective,
    linked_account,
    post_journal,
    price_variance_account,
    reverse_journal,
    supplier_control_account,
    vat_account,
)
from audit.services import log_action
from core.numbering import assign_number
from retail.accounts import resolve_product_accounts
from retail.costing import (
    consume_stock,
    consume_stock_at_cost,
    fifo_cost_for_quantity,
    receive_stock,
    resolve_cost_method,
)
from retail.models import Product, SalesInvoice, SalesReturn, StockMovement
from retail.serializers import SalesInvoiceSerializer

from .models import (
    UNIT4,
    AccruedCostSettlement,
    LetterOfCredit,
    CustomsDeclaration,
    Shipment,
    ShipmentCost,
    ShipmentLine,
    ShipmentSale,
    ShipmentSaleLine,
    ShipmentSupplierPayment,
    money,
    qty,
)
from core.clock import today as clock_today
from core.posting_dates import assert_not_future

# الحسابات المستخدمة — أكواد الدليل الافتراضي، وتُقرأ من دليل الشركة.
ACCRUED_EXPENSE_CODE = "2120"  # مصروفات مستحقة (شحن/تأمين/رسوم/جمارك)
FX_GAIN_CODE = "4710"  # أرباح فروق عملة
FX_LOSS_CODE = "5710"  # خسائر فروق عملة
COST_VARIANCE_CODE = "5100"  # فروقات التكلفة المعيارية (طريقة STD فقط)
CUSTOMS_DIFFERENCE_CODE = "5990"  # فروقات تسوية ضريبية — لم يعد يُستخدم في قيد البيان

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


def allocate_costs(shipment: Shipment, *, save: bool = True, allow_received: bool = False) -> dict:
    """توزيع التكاليف على بنود الشحنة وحساب تكلفة الوحدة الواقعة.

    التكلفة الكلية = بنود التكلفة + الرسم الجمركي المستحق من البيان.
    التوزيع بنسبة قيمة البند (أو بالكمية حسب اختيار الشحنة)، والباقي من
    التقريب على آخر بند حتى يساوي مجموع التوزيع التكلفة الكلية بالقرش.
    """
    # شحنة مستلمة: قيمتها الواقعة مُرحّلة في المخزون بقيد الاستلام.
    # إعادة التوزيع بعدها كانت تكتب landed_unit_cost و landed_total من
    # جديد بلا أي قيد، فيصير رقم الشحنة غير رقم دفتر المخزون و1200.
    # التصحيح بعد الاستلام بتسوية قيمة موثقة لا بإعادة توزيع صامتة.
    # المسار الموثّق الوحيد بعد الاستلام هو تسوية القيمة (post_value_delta):
    # بيرحّل الفرق بقيد، فبيسمح له بالمرور. أي نداء تاني على شحنة مستلمة
    # كان بيكتب رقم بلا قيد — ده اللي بنمنعه.
    # الحارس على «أي استلام» لا على اكتماله: الاستلام الجزئي يترك
    # `received_at` فارغًا، فكان تعديل بند تكلفة بعده يعيد التوزيع ويكتب
    # `landed_unit_cost` و`landed_total` جديدين بلا أي قيد — رقم على المستند
    # ورقم في الدفاتر. التصحيح بعد أي استلام يمرّ من تسوية القيمة.
    if shipment_has_receipt(shipment) and not allow_received:
        raise ValueError(
            "شحنة مستلمة (كليًا أو جزئيًا): لا إعادة توزيع للتكاليف — التكلفة الواقعة مُرحّلة في المخزون "
            "بقيد الاستلام. صحّح القيمة بتسوية قيمة موثقة بدل إعادة التوزيع."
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


def _require_batch_data(shipment: Shipment) -> None:
    """بيانات التشغيلة لكل بند صنف متتبّع — قبل أي حركة مخزون.

    البند الناقص يُسمّى بصنفه وناقصه في رسالة واحدة تجمع كل البنود، فيُكملها
    المستخدم ويستلم الشحنة. رفض الشحنة كلها لمجرد وجود صنف متتبّع كان يمنع
    استيراد أي صنف بتشغيلة أصلًا.
    """
    problems: list = []
    serial_products: list = []
    for line in shipment.lines.select_related("product").order_by("id"):
        tracking = line.product.tracking_mode
        if tracking == Product.TrackingMode.SERIAL:
            serial_products.append(line.product.name)
            continue
        if tracking != Product.TrackingMode.BATCH:
            continue
        if line.production_date and line.expiry_date and line.production_date > line.expiry_date:
            raise ValueError(
                f"بند «{line.product.name}»: تاريخ الصلاحية {line.expiry_date} قبل تاريخ الإنتاج "
                f"{line.production_date} — صحّح التواريخ قبل الاستلام."
            )
        missing = []
        if not (line.batch_number or "").strip():
            missing.append("رقم التشغيلة")
        if line.expiry_date is None:
            missing.append("تاريخ الصلاحية")
        if missing:
            problems.append(f"بند «{line.product.name}» ناقص: {' و'.join(missing)}")
    if problems:
        raise ValueError(
            "بيانات تشغيلة ناقصة في الشحنة — "
            + "؛ ".join(problems)
            + ". أكمل بيانات التشغيلة في البند ثم استلم الشحنة."
        )
    if serial_products:
        # بند ٣٧: الرفض المطلق صار رفضًا لبيانات ناقصة — البند يحمل أرقام
        # سيريالاته، وعددها يجب أن يساوي الكمية، وإلا فمخزون بلا سجل تتبع.
        problems = []
        for line in shipment.lines.select_related("product"):
            if line.product.tracking_mode != Product.TrackingMode.SERIAL:
                continue
            numbers = [str(number).strip() for number in (line.serial_numbers or []) if str(number).strip()]
            if not numbers:
                problems.append(f"بند «{line.product.name}» بلا أرقام سيريال")
                continue
            duplicates = sorted({number for number in numbers if numbers.count(number) > 1})
            if duplicates:
                problems.append(f"بند «{line.product.name}» فيه سيريال مكرر: {', '.join(duplicates[:3])}")
            elif len(numbers) != line.quantity:
                problems.append(
                    f"بند «{line.product.name}»: عدد السيريالات ({len(numbers)}) لا يساوي الكمية ({line.quantity})"
                )
        if problems:
            raise ValueError(
                "بيانات سيريال ناقصة أو غير مطابقة في الشحنة — "
                + "؛ ".join(problems)
                + ". أدخل أرقام سيريال كل بند في الشحنة ثم استلمها."
            )


def _receipt_quantities(shipment, quantities=None) -> dict:
    """كمية كل بند في هذا الاستلام — ورفض صريح للكمية الأكبر من المتبقي.

    بلا ``quantities`` تُستلم الكمية المتبقية كاملة. المفتاح معرّف البند،
    والقيمة الكمية المستلمة الآن (بند ٣٨).
    """
    requested = {}
    for line in shipment.lines.select_related("product").order_by("id"):
        remaining = qty(line.quantity - (line.received_quantity or Decimal("0")))
        if quantities is None or str(line.pk) not in quantities:
            take = remaining
        else:
            try:
                take = qty(Decimal(str(quantities[str(line.pk)])))
            except (TypeError, ValueError) as exc:
                raise ValueError(f"كمية غير صحيحة لبند «{line.product.name}».") from exc
            if take <= 0:
                raise ValueError(f"كمية الاستلام لبند «{line.product.name}» يجب أن تكون أكبر من صفر.")
            if take > remaining:
                raise ValueError(
                    f"كمية الاستلام لبند «{line.product.name}» ({take}) أكبر من المتبقي ({remaining}) — "
                    "لا تُستلم كمية أكبر من المتبقي في الشحنة."
                )
        if take > 0:
            requested[line.pk] = take
    if not requested:
        raise ValueError("لا كمية متبقية للاستلام في هذه الشحنة.")
    return requested


def receive_shipment(
    shipment_id,
    *,
    company,
    actor=None,
    branch_scope=None,
    warehouse=None,
    movement_date=None,
    quantities=None,
) -> Shipment:
    """استلام الشحنة في المخزون بتكلفتها الواقعة، وقيد استلام واحد متوازن.

    المخزون يُستلم بتكلفة الوحدة الواقعة (فيحمل الشحن والجمارك داخل قيمة
    المخزون)، والمقابل: ذمم المورّد بقيمة البضاعة، ومصروفات مستحقة ببنود
    التكلفة والرسم الجمركي.

    quantities: {معرّف البند: الكمية المستلمة الآن} للاستلام الجزئي (بند ٣٨).
    بلا تمريره تُستلم الكمية المتبقية كاملة. الكمية الأكبر من المتبقي تُرفض
    صراحةً بدل تجاهلها، والشحنة تبقى «وصلت» حتى تُستلم كل بنودها، وكل
    استلام يقيّد نصيبه من البضاعة والتكاليف بنسبة ما استُلم.
    """
    with transaction.atomic():
        shipment = _locked_shipment(shipment_id, company)
        _require_branch_scope(branch_scope, shipment, "الشحنة")
        if shipment.status == Shipment.Status.CANCELLED:
            raise ValueError("الشحنة ملغاة — لا يمكن استلامها.")
        # FT-FT5: مسار الاستلام مسار استيراد (ذمة مورّد أجنبي 2000 والتكلفة
        # الواقعة داخل المخزون). شحنة تصدير كانت تُستلم وتُسدد بالمسار نفسه
        # بلا أي فحص اتجاه، فتخرج أرقام مخزون وذمم لا تخص التصدير.
        if shipment.direction != Shipment.Direction.IMPORT:
            raise ValueError(
                "شحنة تصدير: الاستلام والتكلفة الواقعة مسار استيراد (ذمة مورّد أجنبي). "
                "لا تُستلم شحنة تصدير كاستيراد — استخدم استلام التصدير (تحميل من المخزن بلا شراء ولا ذمة مورّد)."
            )
        if shipment.received_at is not None:
            raise ValueError("هذه الشحنة استُلمت بالفعل — لا استلام ثانٍ لنفس الشحنة.")
        requested = _receipt_quantities(shipment, quantities)
        if shipment.status not in {Shipment.Status.ARRIVED, Shipment.Status.CLEARED}:
            raise ValueError("لا يمكن الاستلام قبل وصول الشحنة — سجّل الوصول أولًا.")
        if shipment.branch_id is None:
            raise ValueError("الشحنة تحتاج فرعًا قبل الاستلام.")
        if shipment.supplier_id is None:
            raise ValueError("الشحنة تحتاج مورّدًا قبل الاستلام.")
        declaration = CustomsDeclaration.objects.filter(shipment=shipment).first()
        if declaration is not None and declaration.status != CustomsDeclaration.Status.POSTED:
            raise ValueError("اعتمد البيان الجمركي أولًا — الرسم الجمركي جزء من تكلفة الشحنة.")

        # مسار الاستلام يعيد التوزيع بنفسه: استلام جزئي تالٍ يوزّع التكاليف
        # على البنود من جديد، والفرق عمّا سُجّل سابقًا يمرّ في تسوية قيمة.
        totals = allocate_costs(shipment, allow_received=True)
        target_warehouse = warehouse if warehouse is not None else shipment.warehouse
        previous_warehouse_id = shipment.warehouse_id
        if target_warehouse is not None and shipment.warehouse_id != target_warehouse.pk:
            # المخزن الذي استُلمت فيه هو مخزن الشحنة: بلا تحديثه كان البيع
            # يصرف من مخزن آخر (أو من مخزون بلا مخزن) ورصيد المخزن يختلف.
            shipment.warehouse = target_warehouse
        if target_warehouse is not None and target_warehouse.branch_id != shipment.branch_id:
            raise ValueError("مخزن الاستلام يجب أن يكون في فرع الشحنة.")

        # تاريخ الترحيل = تاريخ حركة المخزون نفسه. كان تاريخ القيد يأخذ
        # تاريخ الوصول بينما الحركة تأخذ ``movement_date`` الممرّر، فيقع
        # الاستلام بمخزونه في شهر وقيده في شهر آخر — فرق دائم بين المخزون
        # والدفتر في أي تقرير فترة، بلا مستند يفسّره. تاريخ الحركة يمرّ
        # على حارس الفترة المقفلة في ``post_journal`` بدل تخطيه.
        entry_date = movement_date or shipment.arrival_date or clock_today()
        # بيانات التشغيلة: الصنف المتتبّع بالتشغيلة يحتاج رقم تشغيلة وتاريخ
        # صلاحية في بنده، فتتولّد تشغيلته من الشحنة نفسها عند الاستلام.
        _require_batch_data(shipment)
        inventory_by_account: dict = {}
        inventory_total = Decimal("0")
        variance_total = Decimal("0")
        received_value_egp = Decimal("0")
        ordered_value_egp = Decimal("0")
        received_cost_egp = Decimal("0")
        for line in shipment.lines.select_related("product").order_by("id"):
            # بند استُلم بالكامل في استلام سابق لا يظهر في `requested`؛ كان
            # `requested[line.pk]` يرمي KeyError في الاستلام الجزئي التالي
            # (استلام الباقي) فلا تكتمل الشحنة أبدًا.
            take = requested.get(line.pk, Decimal("0"))
            if take <= 0:
                continue
            ordered_value_egp += money(line.line_total_egp)
            goods_share_line = money(line.line_total_egp * (take / line.quantity))
            received_value_egp += goods_share_line
            # التكلفة المحمّلة على الكمية المستلمة فعلًا = ما دخل المخزن لها
            # ناقص قيمة بضاعتها، مقروءة من تكلفة الوحدة الواقعة التي وُزّعت
            # بطريقة الشحنة (قيمة أو كمية) — فلا تفترض طريقة بعينها.
            received_cost_egp += money(money(take * line.landed_unit_cost) - goods_share_line)
            # التشغيلة تُحلّ قبل حركة المخزون حتى تُوسم طبقة التكلفة بها
            # (نفس مسار فاتورة الشراء وإذن الاستلام — لا مسار مخزون ثانٍ).
            receipt_batch = None
            if line.product.tracking_mode == Product.TrackingMode.BATCH:
                from retail.tracking import get_or_create_batch

                receipt_batch = get_or_create_batch(
                    company=shipment.company,
                    branch=shipment.branch,
                    product=line.product,
                    batch_number=line.batch_number.strip(),
                    expiry_date=line.expiry_date,
                )
            result = receive_stock(
                company=shipment.company,
                branch=shipment.branch,
                product=line.product,
                quantity=take,
                unit_cost=line.landed_unit_cost,
                source_type="foreigntrade_shipment",
                source_id=str(shipment.pk),
                created_by=actor,
                warehouse=target_warehouse,
                batch=receipt_batch,
                movement_date=movement_date or shipment.arrival_date,
            )
            if line.product.tracking_mode == Product.TrackingMode.SERIAL:
                # سيريالات البند تُنشأ وتُوسم بها طبقات استلام الشحنة، فتُصرف
                # طبقة كل سيريال بعينه عند بيعه (بند ٣٧).
                from retail.costing import bind_received_layers_to_serials
                from retail.tracking import create_serials

                numbers = [str(number).strip() for number in (line.serial_numbers or []) if str(number).strip()]
                # استلام جزئي متتابع لبند سيريالي: تُستلم السيريالات من حيث
                # انتهى الاستلام السابق، لا من أول القائمة في كل مرة. القطع
                # من أولها كان يعيد نفس السيريالات في الاستلام الثاني فتُرفض
                # كمكررة، ويبقى باقي الشحنة بلا استلام — فجوة في التتبع.
                already_received = int(line.received_quantity or 0)
                numbers = numbers[already_received : already_received + int(take)]
                create_serials(
                    company=shipment.company,
                    branch=shipment.branch,
                    product=line.product,
                    serial_numbers=numbers,
                )
                bind_received_layers_to_serials(
                    company=shipment.company,
                    branch=shipment.branch,
                    product=line.product,
                    serial_numbers=numbers,
                    source_type="foreigntrade_shipment",
                    source_id=str(shipment.pk),
                    warehouse=target_warehouse,
                )
            if receipt_batch is not None:
                from retail.tracking import receive_batch

                # رصيد التشغيلة يزيد في نفس المعاملة وبتكلفة الوحدة الواقعة،
                # فقيمة فرق جردها تعكس تكلفة الاستيراد لا تكلفة الشراء وحدها.
                receive_batch(
                    company=shipment.company,
                    branch=shipment.branch,
                    product=line.product,
                    batch_number=line.batch_number.strip(),
                    expiry_date=line.expiry_date,
                    quantity=take,
                    unit_cost=line.landed_unit_cost,
                )
            account = resolve_product_accounts(shipment.company, product=line.product)["inventory_account"]
            inventory_by_account[account] = inventory_by_account.get(account, Decimal("0")) + money(
                result["inventory_value"]
            )
            inventory_total += money(result["inventory_value"])
            variance_total += money(result.get("variance") or 0)

        # نصيب ما استُلم من البضاعة والتكاليف — الاستلام الجزئي لا يقيّد
        # كامل قيمة الشحنة على المخزون وذمة المورد.
        share = (received_value_egp / ordered_value_egp) if ordered_value_egp else Decimal("1")
        goods_value = money(totals["goods_value"] * share)
        # نصيب التكاليف من الاستلام يُقرأ من التكلفة المحمّلة على الكمية
        # المستلمة نفسها، لا بنسبة قيمة البضاعة: شحنة موزَّعة «بالكمية»
        # (بند رخيص يُستلم نصفه وبند غالٍ يُستلم كله) كان نصيبها بالقيمة
        # أصغر من تكلفتها الفعلية، فيُقيَّد الفرق في 5100 «فروقات تكلفة»
        # ويُبالغ في التزام التكاليف المستحقة رغم أن التكلفة لم تتغيّر.
        cost_pool = money(totals["costs_total"] + totals["customs_duty"])
        costs_total = money(received_cost_egp) if cost_pool else Decimal("0")
        if costs_total < 0:
            costs_total = Decimal("0")
        if cost_pool and costs_total > cost_pool:
            costs_total = cost_pool
        actual_total = money(goods_value + costs_total)
        difference = money(actual_total - inventory_total)

        lines = []
        for account, amount in sorted(inventory_by_account.items(), key=lambda item: item[0].code):
            if amount:
                lines.append({"account": account, "debit": amount, "credit": Decimal("0")})
        if difference > 0:
            lines.append(
                {
                    "account": price_variance_account(shipment.company),
                    "debit": difference,
                    "credit": Decimal("0"),
                }
            )
        elif difference < 0:
            lines.append(
                {
                    "account": price_variance_account(shipment.company),
                    "debit": Decimal("0"),
                    "credit": -difference,
                }
            )
        if goods_value:
            lines.append(
                {
                    "account": supplier_control_account(shipment.company),
                    "debit": Decimal("0"),
                    "credit": goods_value,
                }
            )
        # الرسم الجمركي يُقاصّ حسابه العابر (مدين وقت البيان) — لا يُدائن 2120
        # مرة ثانية، وإلا صار المستحق على المخلص ضعف الرسم.
        # الرسم يُقاصّ بنسبة ما استُلم من التكاليف نفسها، لا بنسبة قيمة
        # البضاعة — وإلا اختلّ نصيب الرسم عن نصيب بقية التكاليف.
        cost_share = (costs_total / cost_pool) if cost_pool else Decimal("0")
        duty_at_receipt = money(shipment.customs_duty * cost_share)
        other_costs = money(costs_total - duty_at_receipt)
        if other_costs:
            lines.append(
                {
                    "account": get_account(shipment.company, ACCRUED_EXPENSE_CODE),
                    "debit": Decimal("0"),
                    "credit": other_costs,
                }
            )
        if duty_at_receipt:
            lines.append(
                {
                    "account": _customs_transit_account(shipment.company),
                    "debit": Decimal("0"),
                    "credit": duty_at_receipt,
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
        for line in shipment.lines.select_related("product"):
            line.received_quantity = qty(
                (line.received_quantity or Decimal("0")) + requested.get(line.pk, Decimal("0"))
            )
            line.save(update_fields=["received_quantity"])
        complete = all(qty(line.received_quantity) >= qty(line.quantity) for line in shipment.lines.all())
        if not complete:
            # استلام جزئي: الشحنة تبقى «وصلت» حتى يكتمل استلام كل بنودها،
            # والقيد المرحّل يخص ما استُلم فقط (بند ٣٨).
            shipment.journal_entry = entry
            shipment.receipt_entry_ids = [*(shipment.receipt_entry_ids or []), entry.pk]
            shipment.save(update_fields=["journal_entry", "receipt_entry_ids", "number", "warehouse", "updated_at"])
            # أساس التكلفة المرحّلة بنصيب المستلم (ب42): بدونه أي تكلفة
            # متأخرة تُحسب على الشحنة كلها لا على ما دخل المخزن.
            _record_partial_baseline(shipment)
            # مقدمة المورّد تُطبَّق على ذمة الحصة المستلمة فورًا (بند ٢٦ ديسمبر
            # العالي ٢): الذمة تُثبت عند الاستلام الجزئي بقدر ما دخل المخزن،
            # فبقاء المتبقي كاملًا هنا يُقبل سدادًا ثانيًا على نفس الحصة.
            _apply_available_supplier_advances(shipment, company=shipment.company, actor=actor)
            _log(
                actor,
                shipment.company,
                "post",
                "trade_shipment",
                shipment,
                f"استلام جزئي لشحنة {shipment.display_number}",
                {
                    "event": "trade_shipment_partially_received",
                    "journal_entry": entry.pk,
                    "received": {str(key): str(value) for key, value in requested.items()},
                },
            )
            return shipment
        shipment.status = Shipment.Status.CLEARED
        shipment.received_at = timezone.now()
        shipment.received_by = actor if getattr(actor, "pk", None) else None
        shipment.journal_entry = entry
        shipment.receipt_entry_ids = [*(shipment.receipt_entry_ids or []), entry.pk]
        shipment.save(
            update_fields=[
                "status",
                "received_at",
                "received_by",
                "journal_entry",
                "receipt_entry_ids",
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
        # أساس التكلفة المرحّلة: أي تعديل بعد كده يُرحّل الفرق عنه (M-043).
        _record_posted_baseline(shipment)
        # مقدمة/شيك مورّد صُرف على الحساب قبل الاستلام يُحتسب سدادًا لهذه
        # الشحنة تلقائيًا — بلا ربط يدوي لا يصل للمدير (بند ١).
        _apply_available_supplier_advances(shipment, company=shipment.company, actor=actor)
        return shipment


def _record_posted_baseline(shipment: Shipment) -> None:
    """تثبيت أساس التكلفة المرحّلة بعد قيد الاستلام أو بعد قيد فرق (M-043)."""
    for line in shipment.lines.all():
        line.posted_landed_total = money(line.landed_total)
        line.save(update_fields=["posted_landed_total"])
    shipment.posted_goods_value = money(shipment.goods_value)
    shipment.posted_costs_total = money(shipment.costs_total)
    shipment.posted_customs_duty = money(shipment.customs_duty)
    shipment.save(
        update_fields=[
            "posted_goods_value",
            "posted_costs_total",
            "posted_customs_duty",
            "updated_at",
        ]
    )


def _record_partial_baseline(shipment: Shipment) -> None:
    """تثبيت أساس التكلفة المرحّلة بعد استلام جزئي — بنصيب ما دخل المخزن فقط.

    ب42: `_record_posted_baseline` يثبّت قيمة البند كاملة، وهو صحيح عند
    اكتمال الاستلام فقط. في الاستلام الجزئي كان الأساس يبقى صفرًا، فأي
    تكلفة وصول متأخرة تحسب فرقًا على الشحنة كلها — بضاعة لم تدخل المخزن
    بعد. الأساس هنا = ما رُحّل فعلًا: قيمة البند × نسبة المستلم من كميته.
    """
    for line in shipment.lines.all():
        quantity = Decimal(str(line.quantity or 0))
        if quantity <= 0:
            line.posted_landed_total = money(line.landed_total)
        else:
            line_share = qty(line.received_quantity or 0) / quantity
            line.posted_landed_total = money(line.landed_total * line_share)
        line.save(update_fields=["posted_landed_total"])
    share = shipment_received_share(shipment)
    shipment.posted_goods_value = money(shipment.goods_value * share)
    # التكاليف المرحّلة تُقرأ من قيمة ما رُحّل فعلًا في المخزون ناقص بضاعته،
    # لا بنسبة قيمة البضاعة: الشحنة الموزَّعة «بالكمية» تحمل على المستلم
    # نصيبًا من التكاليف يخالف نسبة قيمته، وأساس قيمي هنا يجعل أول فرق
    # قيمة بعد الاستلام الجزئي غير متوازن.
    posted_landed = sum((line.posted_landed_total for line in shipment.lines.all()), Decimal("0"))
    posted_costs = money(posted_landed - shipment.posted_goods_value)
    if posted_costs < 0:
        posted_costs = Decimal("0")
    cost_pool = money(shipment.costs_total + shipment.customs_duty)
    if cost_pool and posted_costs > cost_pool:
        posted_costs = cost_pool
    shipment.posted_costs_total = money(posted_costs)
    shipment.posted_customs_duty = money(
        shipment.customs_duty * (posted_costs / cost_pool) if cost_pool else Decimal("0")
    )
    shipment.save(
        update_fields=[
            "posted_goods_value",
            "posted_costs_total",
            "posted_customs_duty",
            "updated_at",
        ]
    )


def post_value_delta(
    shipment_id,
    *,
    company,
    actor=None,
    branch_scope=None,
    entry_date=None,
    reason="",
) -> Shipment:
    """ترحيل فرق تعديل القيمة بعد الاستلام (M-043).

    بعد الاستلام، تعديل بند أو بند تكلفة بيغيّر التكلفة الواقعة، والدفتر
    بيفضل على الرقم القديم — مستند بيقول رقم والدفتر بيقول رقم تاني.
    هنا بيترحّل **الفرق** بس، بتاريخ التعديل، ومربوط بالشحنة؛ والقيد
    السابق ما بيتعدّلش في مكانه: التعديل التالي بيرحّل عكس إشارته
    فتتصحّح السلسلة.

    الفرق بيتوزّع بين المخزون وتكلفة المبيعات بنسبة الكمية المباعة من
    كل بند: الكمية اللي اتباعت كان لازم تتحمّل فرقها في تكلفة المبيعات،
    وإلا يفضل في المخزون قيمة بضاعة مش موجودة. بند اتساب كله في المخزن
    ⇒ كله مخزون، وبند اتباع كله ⇒ كله تكلفة مبيعات.
    """
    with transaction.atomic():
        shipment = _locked_shipment(shipment_id, company)
        _require_branch_scope(branch_scope, shipment, "الشحنة")
        if shipment.status == Shipment.Status.CANCELLED:
            raise ValueError("الشحنة ملغاة — لا تعديل قيمة عليها.")
        if not shipment_has_receipt(shipment):
            raise ValueError("الشحنة لم تُستلم بعد — الاستلام هو اللي بيرحّل التكلفة، فمفيش فرق يُرحّل.")
        allocate_costs(shipment, allow_received=True)

        inventory_by_account: dict = {}
        cogs_by_account: dict = {}
        lines_in_shipment = list(shipment.lines.select_related("product").order_by("id"))
        # المستلَم المسجَّل لكل بند بالكمية كما هي (ثلاث خانات)، لا مقرَّبًا
        # للقرش: بند مستلَمه ٠٫٠٠٤ كان يُقرأ صفرًا فيُعطى حكمًا غلط.
        recorded_received = {line.pk: line.received_quantity or Decimal("0") for line in lines_in_shipment}
        # شحنة قديمة استُلمت قبل تتبع المستلَم لكل بند: كل بنودها صفر وقيد
        # استلامها قائم — نسبتها ١ كما كانت (توافق للخلف).
        legacy_receipt = bool(lines_in_shipment) and not any(quantity > 0 for quantity in recorded_received.values())
        for line in lines_in_shipment:
            # ب42: في الشحنة المستلمة جزئيًا، الفرق يُحسب لما دخل المخزن
            # فعلًا: قيمة البند × نسبة المستلم − الأساس المرحّل. للشحنة
            # المكتملة النسبة ١ فيساوي الفرق القديم بالحرف.
            quantity = Decimal(str(line.quantity or 0))
            # المستلَم المسجَّل لا كمية البند: السقوط على الكمية كان يعطي
            # بندًا لم تدخل منه وحدة نصيبًا كاملًا من فرق تكلفة الشحن، فيرفع
            # المخزون/تكلفة المبيعات بقيمة بضاعة لم تدخل المخزن (نفس عيب
            # عكس الاستلام).
            if legacy_receipt:
                received_quantity = quantity
            else:
                received_quantity = recorded_received[line.pk]
                if received_quantity <= 0:
                    # بند لم يُستلم: لا نصيب له في فرق التكلفة. لا يُصحَّح
                    # هنا أساس بند غير متسق — تُصحَّح الشحنة أولًا.
                    continue
            line_share = (received_quantity / quantity) if quantity else Decimal("1")
            delta = money(line.landed_total * line_share - line.posted_landed_total)
            if not delta:
                continue
            sold = shipment_line_sold_quantity(shipment, line)
            if sold < 0:
                sold = Decimal("0")
            if received_quantity and sold > received_quantity:
                sold = received_quantity
            share_sold = money(delta * sold / received_quantity) if received_quantity else Decimal("0")
            share_stock = money(delta - share_sold)
            accounts = resolve_product_accounts(shipment.company, product=line.product)
            if share_stock:
                account = accounts["inventory_account"]
                inventory_by_account[account] = inventory_by_account.get(account, Decimal("0")) + share_stock
                # بند ٣٩: قيد الفرق وحده كان يرفع 1200 ويترك رصيد المخزون
                # على قيمته القديمة — نفس انفصال بند ٦. الزيادة تُرفع على
                # طبقات استلام الشحنة نفسها فيتساوى الدفتر والمخزون.
                from retail.costing import adjust_stock_value, reduce_stock_value

                if share_stock > 0:
                    applied = adjust_stock_value(
                        company=shipment.company,
                        branch=shipment.branch,
                        product=line.product,
                        amount=share_stock,
                        source_type="foreigntrade_shipment",
                        source_id=str(shipment.pk),
                        warehouse=shipment.warehouse,
                    )
                else:
                    applied = -reduce_stock_value(
                        company=shipment.company,
                        branch=shipment.branch,
                        product=line.product,
                        amount=-share_stock,
                        source_type="foreigntrade_shipment",
                        source_id=str(shipment.pk),
                        warehouse=shipment.warehouse,
                    )
                if applied != share_stock:
                    # ما لا يستوعبه المخزون (بضاعة اتباعت أو تكلفة وحدة
                    # وصلت للصفر) يذهب لتكلفة المبيعات حتى يبقى 1200
                    # مساويًا لقيمة المخزون بالقرش.
                    inventory_by_account[account] = (
                        inventory_by_account.get(account, Decimal("0")) + applied - share_stock
                    )
                    cogs_account = accounts["cogs_account"]
                    cogs_by_account[cogs_account] = cogs_by_account.get(cogs_account, Decimal("0")) + (
                        share_stock - applied
                    )
            if share_sold:
                account = accounts["cogs_account"]
                cogs_by_account[account] = cogs_by_account.get(account, Decimal("0")) + share_sold

        received_share = shipment_received_share(shipment)
        goods_delta = money(shipment.goods_value * received_share - shipment.posted_goods_value)
        # المدين هو الحقيقة: مجموع فروق التكلفة الواقعة للكميات المستلمة.
        # الدائن يُشتق منه (بضاعة + تكاليف) فيتوازن القيد دائمًا، بدل حساب
        # كل جهة بأساس مختلف (قيمة مقابل كمية) فيخرج قيد غير متوازن.
        debit_total = money(
            sum(inventory_by_account.values(), Decimal("0")) + sum(cogs_by_account.values(), Decimal("0"))
        )
        costs_delta = money(debit_total - goods_delta)
        cost_pool = money(shipment.costs_total + shipment.customs_duty)
        duty_delta = money(costs_delta * shipment.customs_duty / cost_pool if cost_pool else Decimal("0"))

        lines: list = []

        def add(account, amount):
            amount = money(amount)
            if not amount:
                return
            if amount > 0:
                lines.append({"account": account, "debit": amount, "credit": Decimal("0")})
            else:
                lines.append({"account": account, "debit": Decimal("0"), "credit": money(-amount)})

        for account, amount in sorted(inventory_by_account.items(), key=lambda item: item[0].code):
            add(account, amount)
        for account, amount in sorted(cogs_by_account.items(), key=lambda item: item[0].code):
            add(account, amount)
        # المقابل بنفس تقسيم قيد الاستلام: فرق قيمة البضاعة على ذمم المورّد،
        # وفرق بنود التكلفة على المصروف المستحق، وفرق الرسم على الحساب العابر
        # (مدين وقت البيان، فلا يُدائن 2120 تاني).
        add(supplier_control_account(shipment.company), -goods_delta)
        add(get_account(shipment.company, ACCRUED_EXPENSE_CODE), -costs_delta)
        if duty_delta:
            # الحساب العابر يُقرأ فقط عند وجود فرق رسم: شركة بلا بيان جمركي
            # مش محتاجة الربط عشان تعدّل بند تكلفة.
            add(_customs_transit_account(shipment.company), -duty_delta)

        if not lines:
            raise ValueError("لا فرق في قيمة الشحنة — مفيش قيد يُرحّل.")
        debits = sum((line["debit"] for line in lines), Decimal("0"))
        credits = sum((line["credit"] for line in lines), Decimal("0"))
        if money(debits) != money(credits):
            raise ValueError(f"قيد فرق القيمة غير متوازن ({money(debits)} مقابل {money(credits)}).")

        posted_date = entry_date or clock_today()
        description = f"تعديل قيمة شحنة {shipment.display_number}"
        if reason:
            description = f"{description} — {reason}"
        entry = post_journal(
            company=shipment.company,
            entry_date=posted_date,
            description=description,
            lines=lines,
            source_type="foreigntrade_shipment",
            source_id=str(shipment.pk),
            created_by=actor,
            branch=shipment.branch,
        )
        if shipment.received_at is None:
            _record_partial_baseline(shipment)
        else:
            _record_posted_baseline(shipment)
        _log(
            actor,
            shipment.company,
            "post",
            "trade_shipment",
            shipment,
            description,
            {
                "event": "trade_shipment_value_delta",
                "journal_entry": entry.pk,
                "goods_delta": str(goods_delta),
                "costs_delta": str(costs_delta),
                "duty_delta": str(duty_delta),
                "inventory_delta": str(sum(inventory_by_account.values(), Decimal("0"))),
                "cogs_delta": str(sum(cogs_by_account.values(), Decimal("0"))),
            },
        )
        return shipment


# ---------------------------------------------------------------- الجمارك


def _customs_transit_account(company):
    """الحساب العابر للرسم الجمركي — أصل مربوط على الشركة، لا كود ثابت.

    بلا ربط، الرسم إما يتضاعف على 2120 أو يمرّ على حساب مصروف فيشوّه قائمة
    الدخل بين البيان والاستلام. الرفض يسمّي الربط الناقص.
    """
    account = getattr(company, "customs_transit_account", None)
    if account is None:
        raise ValueError(
            "حساب الرسوم الجمركية العابر غير مربوط على الشركة. اربطه من إعدادات الشركة "
            "(حساب أصل) قبل ترحيل البيان — بدونه الرسم يمرّ على حساب مصروف ويشوّه قائمة الدخل."
        )
    if account.company_id != company.pk:
        raise ValueError("حساب الرسوم الجمركية العابر يخص شركة أخرى.")
    if account.kind != account.Kind.ASSET:
        raise ValueError("حساب الرسوم الجمركية العابر لازم يكون حساب أصل، مش مصروفًا أو التزامًا.")
    return account


def post_customs_declaration(declaration_id, *, company, actor=None, branch_scope=None) -> CustomsDeclaration:
    """ترحيل البيان الجمركي: النقد المدفوع فعلًا، والالتزام الباقي فقط.

    القيد: مدين 2100 بضريبة الاستيراد المستحقة، ومدين 2120 بالرسم المستحق
    (يُقاصّه الاستلام عند رسملته داخل تكلفة الشحنة)، ودائن النقدية/البنك
    بالمبلغ المدفوع فعلًا (رسم + ضريبة)، ودائن 2100/2120 بالباقي غير المدفوع
    فقط. لا يُرحَّل فرق الرسم مصروفًا: كان ذلك يكرر الرسم فوق رسملته عند
    الاستلام ويترك 2120 دائنًا بمبلغ لا يقابله نقد ولا استحقاق.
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

        duty = money(declaration.duty_amount)
        vat_amount = money(declaration.vat_amount)
        paid_duty = money(declaration.paid_duty)
        paid_vat = money(declaration.paid_vat)
        # سداد أكبر من المستحق مقدمةٌ لا سداد — لا مسار لها بعد، فتُرفض بدل
        # أن تُنتج رصيدًا مدينًا في حساب الالتزام.
        if paid_duty > duty:
            raise ValueError("الرسم المدفوع أكبر من المستحق — الفرق مقدمة لا سداد.")
        if paid_vat > vat_amount:
            raise ValueError("الضريبة المدفوعة أكبر من المستحقة — الفرق مقدمة لا سداد.")

        accrued = get_account(company, ACCRUED_EXPENSE_CODE)
        # ضريبة الاستيراد على حساب الضريبة المربوط (الربط ثم ٢١٠٠)، وإلا
        # غابت ضريبة الاستيراد عن إقرار شركة ربطت ضريبتها على حساب آخر.
        vat = vat_account(company)
        lines = []
        # الضريبة كما هي اليوم بالحرف: مدين 2100 بكاملها (مدخلات)، ودائن 2120
        # بكاملها (مستحقة للجمارك) — ثم يُخصم المدفوع منها نقدًا. لا تغيير في
        # قيد الضريبة ولا في الإقرار؛ التصحيح يخص الرسم والنقد فقط.
        if vat_amount:
            lines.append({"account": vat, "debit": vat_amount, "credit": Decimal("0")})
            lines.append({"account": accrued, "debit": Decimal("0"), "credit": vat_amount})
        # الرسم المستحق: مدين الحساب العابر (يُقاصّه الاستلام عند رسملته).
        # كان مدين 2120، فيلتقي الطرفان على 2120 ثم يعود الاستلام فيدينه أو
        # يدائنه مرة أخرى — فيتضاعف المستحق على المخلص بضعف الرسم.
        if duty:
            lines.append({"account": _customs_transit_account(company), "debit": duty, "credit": Decimal("0")})
        paid_total = money(paid_duty + paid_vat)
        if paid_total:
            # حساب السداد من مستند البيان نفسه — لا حساب مخمَّن: قد يكون
            # صندوقًا أو بنكًا أو حسابًا فرعيًا لكل بيان.
            if declaration.treasury_account_id is None:
                raise ValueError("حدد حساب السداد (خزينة/بنك) على البيان قبل ترحيله — المدفوع يُقيَّد نقدًا.")
            treasury = declaration.treasury_account
            if treasury.company_id != company.pk:
                raise ValueError("حساب السداد لا ينتمي إلى هذه الشركة.")
            if not treasury.is_active:
                raise ValueError("حساب السداد غير نشط.")
            if treasury.branch_id is not None and treasury.branch_id != declaration.shipment.branch_id:
                raise ValueError("حساب السداد في فرع آخر — السداد يُقيَّد على خزينة فرع الشحنة.")
            if treasury.currency_id is not None and treasury.currency_id != company.currency_id:
                raise ValueError("حساب السداد بعملة أجنبية — سداد الجمارك بالعملة المحلية.")
            # المدفوع يُخصم من الالتزام: مدين 2120 / دائن النقدية.
            if paid_vat:
                lines.append({"account": accrued, "debit": paid_vat, "credit": Decimal("0")})
            lines.append({"account": treasury.account, "debit": Decimal("0"), "credit": paid_total})
        # الباقي غير المدفوع (رسم + ضريبة) يبقى التزامًا ظاهرًا على 2120:
        # صافي 2100 يبقى مدينًا بكامل ضريبة المدخلات، ولا تُقاصّ الالتزام
        # غير المدفوع فيختفي من الدفاتر. 2120 بعد الاستلام يحمل: الرسم
        # المتبقي + الضريبة غير المدفوعة (+ مستحقات التكاليف).
        # الباقي غير المدفوع من الرسم يبقى التزامًا ظاهرًا على 2120.
        unpaid_duty = money(duty - paid_duty)
        if unpaid_duty:
            lines.append({"account": accrued, "debit": Decimal("0"), "credit": unpaid_duty})
        # بيان بلا مبالغ (إعفاء كامل): مستند فسح لا مستند مالي — لا شيء
        # يُقيّد، لكنه يُعتمد ويُغلق بلا قيد. رفضُه كان يُبقي الشحنة ببيان
        # مسودة إلى الأبد، واستلامها يرفض بيانًا مسودة.
        entry = None
        if lines:
            description = f"بيان جمركي {declaration.declaration_no or declaration.shipment.display_number}"
            if paid_total:
                # المدفوع للجمارك نقد حقيقي: حركة خزينة لا قيد مباشر — بلا
                # حركة يبقى رصيد الخزينة على حاله بينما الدفتر نقص (بند ٥).
                from treasury.models import TreasuryTransaction
                from treasury.services import post_treasury_transaction

                entry = post_treasury_transaction(
                    company=company,
                    treasury_account=declaration.treasury_account,
                    kind=TreasuryTransaction.Kind.PAYMENT,
                    amount=paid_total,
                    transaction_date=declaration.declaration_date or clock_today(),
                    description=description,
                    counterpart_lines=[
                        line for line in lines if line["account"] != declaration.treasury_account.account
                    ],
                    created_by=actor,
                    branch=declaration.shipment.branch,
                    journal_source_type="foreigntrade_customs",
                    journal_source_id=str(declaration.pk),
                ).journal_entry
            else:
                entry = post_journal(
                    company=company,
                    entry_date=declaration.declaration_date or clock_today(),
                    description=description,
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
                "paid_total": str(paid_total),
                "unpaid_duty": str(unpaid_duty),
            },
        )
        return declaration


# ------------------------------------------------------------------ البيع


def _invoice_serials(line, row, quantity, used: set) -> list[str]:
    """أرقام سيريال بند الشحنة في فاتورة البيع (بند ٥ — ٢٦ ديسمبر).

    `create_invoice_from_shipment` كانت تبني بنود الفاتورة بلا تمرير
    `serial_numbers`، فمنتج متتبع بالسيريال يُستلم من الشحنة ويُباع منها
    بفاتورة يفشل بـ«حدّد أرقام السيريال» ولا طريق لتمريرها. هنا تُقرأ من
    سطر الطلب، ويُتحقق أن عددها = الكمية وأنها من سيريالات بند الشحنة نفسه
    وغير مكررة في الفاتورة؛ التوفر والفرع والصنف يتحقق منها محلل فاتورة
    البيع نفسه (`validate_serials_for_sale`) عند الإنشاء.
    """
    raw = row.get("serial_numbers") or []
    if isinstance(raw, str):
        raw = raw.replace("،", ",").split(",")
    serials = [str(number).strip() for number in raw if str(number).strip()]
    if line.product.tracking_mode != Product.TrackingMode.SERIAL:
        return []
    if not serials:
        raise ValueError(f"الصنف «{line.product.name}» متتبع بالسيريال — حدّد أرقام السيريال في الفاتورة.")
    if Decimal(len(serials)) != quantity:
        raise ValueError(
            f"عدد سيريالات «{line.product.name}» ({len(serials)}) لا يساوي الكمية ({quantity}) — سيريال واحد لكل وحدة."
        )
    planned = {str(number).strip() for number in (line.serial_numbers or []) if str(number).strip()}
    for number in serials:
        if number not in planned:
            raise ValueError(f"السيريال {number} ليس من سيريالات بند الشحنة «{line.product.name}».")
        if number in used:
            raise ValueError(f"السيريال {number} مكرر في الفاتورة.")
        used.add(number)
    return serials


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
    # FT-3: كميات بند الشحنة نفسه تُجمَع قبل فحص المتبقي — صفان 60+60
    # على شحنة 100 كان كلٌّ منهما ≤ المتبقي فيمرّان، والفاتورة 120
    # تُباع 20 منها من مخزون خارج الشحنة ومتبقي الشحنة يصير سالبًا.
    requested_by_shipment_line: dict[int, Decimal] = {}
    invoice_serials: set = set()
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
        requested_by_shipment_line[line.pk] = requested_by_shipment_line.get(line.pk, Decimal("0")) + quantity
        if requested_by_shipment_line[line.pk] > line.remaining_quantity:
            raise ValueError(
                f"الكمية المطلوبة من «{line.product.name}» ({requested_by_shipment_line[line.pk]}) "
                f"أكبر من المتبقي ({line.remaining_quantity})."
            )
        serials = _invoice_serials(line, row, quantity, invoice_serials)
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
            existing[2]["serial_numbers"].extend(serials)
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
                        "serial_numbers": list(serials),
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
        "invoice_date": invoice_date or clock_today(),
        "payment_method": SalesInvoice.PaymentMethod.CREDIT,
        "discount_total": money(discount_total) if discount_total is not None else Decimal("0"),
        "notes": notes or f"بيع من شحنة {shipment.display_number}",
        "created_by": actor,
        "lines": [row for _product_id, _key, row in invoice_lines],
    }
    # سعر بيع الشحنة ليس تخفيضًا يدويًا من شاشة الفواتير، لكن قاعدة الفاتورة
    # تطلب سببًا مكتوبًا لأي فرق عن قائمة الأسعار. السبب هنا هو البيع من
    # الشحنة نفسه، مع أسباب السعر الصفري (عينة/هدية) الموثّقة في سطورها.
    reason_parts = [f"بيع من شحنة {shipment.display_number} بسعر الشحنة"]
    reason_parts += [f"{item['product']}: {item['reason']}" for item in zero_price_reasons]
    payload["manual_price_discount_reason"] = "; ".join(reason_parts)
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


def stock_sales_from_shipment(shipment: Shipment, *, as_of=None) -> dict:
    """بيع عادي (فاتورة بيع ليست من مستندات الشحنة) اتصرف من طبقاتها.

    التقرير كان يقرأ الإيراد والتكلفة من مستندات الشحنة وحدها: فاتورة بيع
    عادية من مخزون الشحنة كانت تظهر في الكمية المباعة (من حركة المخزون)
    بلا إيراد ولا تكلفة — الشحنة تقرأ ربحًا أعلى من الدفتر، أو ربحًا صفريًا
    على بضاعة بيعت فعلًا.

    التكلفة هنا **بالقرش من السجل** لا بتقدير: كل صرف يسجّل سطرًا في
    ``StockLayerConsumption`` بالطبقة والكمية وتكلفة الوحدة وقت الصرف،
    فتُجمع سطور الشحنة نفسها. الإيراد نصيب السطر من إيراد فاتورته:
    إيراد الوحدة الصافي × الكمية التي خرجت من هذه الشحنة (سطر فاتورة سحب
    من شحنتين ينقسم بعدد الوحدات، والتكلفة تبقى بالقرش لكل شحنة).

    المرتجع يُخصم من نفس الفاتورة بندًا بندًا (إيراد المرتجع الصافي وتكلفته
    المسجَّلة ``cogs_amount``) كما في مسار مستندات الشحنة.
    """
    from retail.models import StockLayerConsumption

    own_invoice_numbers = list(shipment.sales.values_list("invoice__number", flat=True))
    amount_field = DecimalField(max_digits=20, decimal_places=6)
    rows = (
        StockLayerConsumption.objects.filter(
            company=shipment.company,
            layer__source_type="foreigntrade_shipment",
            layer__source_id=str(shipment.pk),
            source_type="sales_invoice",
        )
        .exclude(source_id__in=own_invoice_numbers)
        .values("source_id", "layer__product_id")
        .annotate(
            consumed_qty=Sum("quantity"), consumed_cost=Sum(F("quantity") * F("unit_cost"), output_field=amount_field)
        )
    )

    revenue = Decimal("0")
    cogs = Decimal("0")
    returns_total = Decimal("0")
    returned_cogs = Decimal("0")
    quantity_total = Decimal("0")
    invoices: dict = {}
    for row in rows:
        number = row["source_id"]
        product_id = row["layer__product_id"]
        invoice = invoices.get(number)
        if invoice is None:
            invoice = (
                SalesInvoice.objects.filter(company=shipment.company, number=number)
                .prefetch_related("lines", "returns__lines")
                .first()
            )
            invoices[number] = invoice if invoice is not None else False
        if not invoice:
            continue
        if invoice.status != SalesInvoice.Status.POSTED:
            continue
        if as_of is not None and invoice.invoice_date > as_of:
            continue
        line = next((item for item in invoice.lines.all() if item.product_id == product_id), None)
        if line is None or not line.quantity:
            continue
        quantity = min(Decimal(str(row["consumed_qty"] or 0)), line.quantity)
        if quantity <= 0:
            continue
        unit_revenue = money(line.line_total) / line.quantity
        revenue += money(unit_revenue * quantity)
        cogs += money(row["consumed_cost"] or 0)
        quantity_total += quantity
        for ret in invoice.returns.all():
            if ret.status != SalesReturn.Status.POSTED:
                continue
            if not journal_entry_is_effective(ret.journal_entry):
                continue
            if as_of is not None and ret.return_date > as_of:
                continue
            for return_line in ret.lines.all():
                if return_line.product_id != product_id:
                    continue
                returns_total += money(return_line.line_total)
                returned_cogs += money(return_line.cogs_amount)

    return {
        "revenue": money(revenue - returns_total),
        "cogs": money(cogs - returned_cogs),
        "returns": money(returns_total),
        "returned_cogs": money(returned_cogs),
        "quantity": quantity_total,
        "invoices": len([invoice for invoice in invoices.values() if invoice]),
    }


def shipment_profitability(shipment: Shipment, *, as_of=None) -> dict:
    """ربحية شحنة: إيراد الفواتير المرحّلة صافي الخصم والمرتجعات − تكلفة المباع.

    الإيراد كان ``invoice.subtotal`` وحده، فيتجاهل خصم الفاتورة والمرتجعات
    المرحّلة ويُظهر ربحًا أعلى من الدفتر: فاتورة ٢٨٬٠٠٠ بخصم ٢٬٠٠٠ تُقرأ
    ٢٨٬٠٠٠، ومرتجع مرحّل لا يُنقص الإيراد ولا التكلفة. الإيراد هنا صافي
    (قبل الضريبة) كما في تقارير المبيعات.

    تكلفة المرتجع تُقرأ من بنود المرتجع نفسها (``SalesReturnLine.cogs_amount``
    المحفوظة وقت الترحيل) لا بنسبة من الإيراد: النسبة تفترض أن كل بنود
    الفاتورة بنفس هامشها، فمرتجع البند الرخيص كان يُنقص التكلفة بنسبة البند
    الغالي — فاتورة بندين (A سعر ٥٠٠ تكلفة ١٠٠، B سعر ٥٠٠ تكلفة ٤٠٠) ومرتجع
    A وحده كان يعطي تكلفة ٢٥٠ بدل ٤٠٠، فيُبالغ في الربح ١٥٠.

    FT-10 — تاريخ قطع ``as_of`` اختياري: الفواتير المرحّلة تُحسب
    بتاريخ فاتورتها والمرتجعات بتاريخ مرتجعها حتى ذلك اليوم، فربحية
    نهاية شهر لا تتغير ببيع الشهر التالي. بنود تكلفة الشحنة بلا
    تاريخ على المستند، فقيمة البضاعة/التكاليف/الواقعة أرقام حالية
    دائمًا ويُعلن ذلك في المخرج بدل ادعاء لقطة تاريخية كاملة.
    وتكلفة المباع لقطة وقت البيع؛ فرقها عن التكلفة الواقعة الحالية
    لنفس الكمية يُعرض صريحًا (``cogs_snapshot_difference``).
    """
    if isinstance(as_of, str):
        import datetime

        as_of = datetime.date.fromisoformat(as_of)
    sales = list(
        shipment.sales.select_related("invoice").prefetch_related("invoice__returns__lines", "lines__shipment_line")
    )
    if as_of is not None:
        sales = [sale for sale in sales if sale.invoice.invoice_date <= as_of]
    posted = [sale for sale in sales if sale.invoice.status == SalesInvoice.Status.POSTED]

    def _posted_returns(invoice):
        return [
            ret
            for ret in invoice.returns.all()
            if ret.status == SalesReturn.Status.POSTED
            and journal_entry_is_effective(ret.journal_entry)
            and (as_of is None or ret.return_date <= as_of)
        ]

    revenue = Decimal("0")
    returns_total = Decimal("0")
    cogs = Decimal("0")
    for sale in posted:
        invoice = sale.invoice
        gross = money(invoice.subtotal - invoice.discount_total)
        posted_returns = _posted_returns(invoice)
        sale_returns = money(sum((money(ret.subtotal - ret.discount_total) for ret in posted_returns), Decimal("0")))
        sale_cogs = money(sum((line.cost_total for line in sale.lines.all()), Decimal("0")))
        # التكلفة المستردة الفعلية — كما سُجّلت على بنود المرتجع وقت الترحيل.
        returned_cogs = money(
            sum((line.cogs_amount for ret in posted_returns for line in ret.lines.all()), Decimal("0"))
        )
        revenue += money(gross - sale_returns)
        returns_total += sale_returns
        cogs += money(sale_cogs - returned_cogs)
    cogs = money(cogs)
    # الكمية المباعة صافية المرتجعات (بند ١٩٥): مرتجع ٢٠ من ١٠٠ مباع كان
    # يُقرأ ١٠٠ مباع، فتظهر الشحنة وكأن بضاعتها كلها خرجت للعميل بينما
    # جزء منها رجع للمخزن. المرتجع غير الفعّال (معكوس القيد) لا يُخصم.
    returned_quantity = sum(
        (line.quantity for sale in posted for ret in _posted_returns(sale.invoice) for line in ret.lines.all()),
        Decimal("0"),
    )
    # FT-10: لقطة تكلفة البيع مقابل الواقعة الحالية لنفس الكمية
    # المباعة إجمالًا — فرق غير صفر يعني قيمة الشحنة عُدّلت بعد
    # البيع وفرقها لم ينعكس على تكلفة مباع هذه الفواتير بعد.
    snapshot_cogs_gross = money(sum((line.cost_total for sale in posted for line in sale.lines.all()), Decimal("0")))
    current_cogs_gross = money(
        sum(
            (
                money(line.quantity * line.shipment_line.landed_unit_cost)
                for sale in posted
                for line in sale.lines.all()
            ),
            Decimal("0"),
        )
    )
    document_sold_quantity = (
        sum((line.quantity for sale in posted for line in sale.lines.all()), Decimal("0")) - returned_quantity
    )
    # المباع الفعلي: أقصى (مستندات الشحنة، حركة المخزون). فاتورة بيع عادية من
    # مخزون الشحنة كانت لا تُحتسب هنا، فتظهر الشحنة وكأن بضاعتها كلها باقية.
    stock_sold_quantity = sum(
        (sold for _received, sold in shipment_stock_sold_by_product(shipment).values()), Decimal("0")
    )
    # المرتجع ليس بيعًا: مرتجع مسجَّل مستندًا قد لا يرجع للمخزن كطبقة (أو يرجع
    # بطبقة جديدة)، فحركة المخزون تفضل تقول إن البضاعة خرجت. تُخصم الكمية
    # المرتجعة من رقم الحركة قبل المقارنة، وإلا صار max() يعدّ الراجع مباعًا
    # بينما الفواتير نفسها تقول إنه رجع.
    stock_sold_quantity = max(stock_sold_quantity - returned_quantity, Decimal("0"))
    sold_quantity = max(document_sold_quantity, stock_sold_quantity)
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
    # بند ٢٣٦: بنود التكلفة (شحن/تأمين/رسوم جمركية/ميناء/نقل داخلي/أخرى) لها
    # تصنيف على المستند، لكن التقرير كان يعرض مجموعها رقمًا واحدًا
    # (``costs_total``) بلا تفصيل — فلا يُقرأ من أين جاءت الزيادة ولا تُقارن
    # شحنة بأخرى. التفصيل هنا **بنود التكلفة وحدها** ومجموعه يساوي
    # ``costs_total`` بالقرش؛ الرسم الجمركي المستحق ليس بند تكلفة، له حقله
    # المستقل ``customs_duty`` ولا يُضمّ إلى التفصيل حتى لا يُحسب مرتين.
    costs_by_kind = {kind: Decimal("0") for kind in ShipmentCost.Kind.values}
    for cost in shipment.costs.all():
        costs_by_kind[cost.kind] = costs_by_kind.get(cost.kind, Decimal("0")) + cost.amount
    declaration = getattr(shipment, "customs_declaration", None)
    # بيع عادي من مخزون الشحنة: إيراد وتكلفة من سجل صرف الطبقات، منسوبين
    # للشحنة نفسها — بدونهما كانت الشحنة تقرأ ربحًا على بضاعة خرجت بفواتير
    # ليست من مستنداتها.
    stock_sales = stock_sales_from_shipment(shipment, as_of=as_of)
    total_revenue = money(revenue + stock_sales["revenue"])
    total_cogs = money(cogs + stock_sales["cogs"])
    return {
        "shipment": shipment.pk,
        "number": shipment.display_number,
        "status": shipment.status,
        "goods_value": str(shipment.goods_value),
        "costs_total": str(shipment.costs_total),
        "costs_by_kind": {kind: str(money(amount)) for kind, amount in costs_by_kind.items()},
        "customs_duty": str(shipment.customs_duty),
        "landed_total": str(shipment.landed_total),
        "revenue": str(total_revenue),
        "returns": str(money(returns_total)),
        "cogs": str(total_cogs),
        "gross_profit": str(money(total_revenue - total_cogs)),
        "document_revenue": str(money(revenue)),
        "document_cogs": str(cogs),
        "stock_sales_revenue": str(stock_sales["revenue"]),
        "stock_sales_cogs": str(stock_sales["cogs"]),
        "stock_sales_returns": str(stock_sales["returns"]),
        "stock_sales_quantity": str(stock_sales["quantity"]),
        "stock_sales_invoices": stock_sales["invoices"],
        "posted_invoices": len(posted),
        "draft_invoices": len(sales) - len(posted),
        "sold_quantity": str(sold_quantity),
        "reserved_quantity": str(reserved_quantity),
        "remaining_quantity": str(shipment.total_quantity - sold_quantity - reserved_quantity),
        "customs_difference": str(declaration.duty_difference) if declaration is not None else "0.00",
        "as_of": str(as_of) if as_of is not None else None,
        "cogs_snapshot_difference": str(money(current_cogs_gross - snapshot_cogs_gross)),
        "cost_basis_ar": (
            "الإيراد والتكلفة = مستندات الشحنة + البيع العادي من طبقاتها "
            "(stock_sales_*)؛ تكلفة البيع العادي من سجل صرف الطبقات بالقرش، "
            "وإيراده نصيب الوحدة من فاتورته. "
            "تكلفة المباع لقطة التكلفة الواقعة وقت البيع؛ "
            "cogs_snapshot_difference هو فرقها عن الواقعة الحالية لنفس الكمية. "
            "قيمة البضاعة وبنود التكلفة والواقعة أرقام حالية (بنود التكلفة بلا تاريخ)، "
            "وتاريخ القطع as_of يقطع الفواتير والمرتجعات فقط."
        ),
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
            shipment.arrival_date = clock_today()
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


ZERO = Decimal("0")


def shipment_stock_sold_by_product(shipment: Shipment) -> dict:
    """المباع الفعلي من كل صنف في الشحنة، من حركة المخزون لا من مستنداتها وحدها.

    الشحنة المستلمة تُرحّل طبقات تكلفة موسومة بها (`source_type` =
    `foreigntrade_shipment` و`source_id` = رقم الشحنة). أي خروج للبضاعة —
    بيع من داخل الشحنة أو فاتورة بيع عادية أو صرف — يستهلك الطبقة، فالباقي
    في الطبقات هو البضاعة اللي لسه في المخزن، والفرق عن المستلَم هو المباع.

    قبل كده كان المباع يُقرأ من `ShipmentLine.sold_quantity` وحدها، وهي
    بتتحرك بمستندات الشحنة فقط: بيع عادي من مخزون الشحنة كان يخلّي الشحنة
    شايفة بضاعتها كاملة (متبقي ١٠ من ١٠ بعد بيع ٤)، وتقرير الربحية يقول
    مفيش مبيعات، وفرق التكلفة اللاحق (M-043) يتحمّل كله على مخزون مش
    موجود بدل ما يتقسم بين المخزون وتكلفة المبيعات.

    يرجع {product_id: (المستلَم, المباع)}.
    """
    from retail.models import StockCostLayer

    received_by_product: dict = {}
    document_sold_by_product: dict = {}
    for line in shipment.lines.all():
        quantity = Decimal(str(line.received_quantity or line.quantity or 0))
        received_by_product[line.product_id] = received_by_product.get(line.product_id, ZERO) + quantity
        document_sold_by_product[line.product_id] = document_sold_by_product.get(line.product_id, ZERO) + Decimal(
            str(line.sold_quantity or 0)
        )

    result: dict = {}
    for product_id, received in received_by_product.items():
        if not shipment_has_receipt(shipment) or received <= 0:
            result[product_id] = (received, document_sold_by_product.get(product_id, ZERO))
            continue
        remaining = sum(
            (
                row.quantity
                for row in StockCostLayer.objects.filter(
                    company=shipment.company,
                    branch=shipment.branch,
                    product_id=product_id,
                    source_type="foreigntrade_shipment",
                    source_id=str(shipment.pk),
                    quantity__gt=0,
                )
            ),
            ZERO,
        )
        stock_sold = received - remaining
        if stock_sold < 0:
            stock_sold = ZERO
        if stock_sold > received:
            stock_sold = received
        # أقصى الرقمين: مستند الشحنة قد يسبق حركة المخزون (بيع مسجّل على
        # الشحنة قبل الصرف)، وحركة المخزون قد تسبق المستند (بيع عادي).
        sold = max(document_sold_by_product.get(product_id, ZERO), stock_sold)
        result[product_id] = (received, sold)
    return result


def shipment_line_sold_quantity(shipment: Shipment, line) -> Decimal:
    """المباع الفعلي لبند واحد، موزَّعًا على بنود الصنف الواحد بنسبة المستلَم."""
    by_product = shipment_stock_sold_by_product(shipment)
    received, sold = by_product.get(line.product_id, (ZERO, ZERO))
    line_received = Decimal(str(line.received_quantity or line.quantity or 0))
    if received <= 0 or line_received <= 0:
        return Decimal(str(line.sold_quantity or 0))
    if received == line_received:
        return sold
    share = sold * line_received / received
    return share.quantize(Decimal("0.001"))


def shipment_goods_value_fc(shipment: Shipment) -> Decimal:
    """قيمة بضاعة الشحنة بالعملة الأجنبية — أساس ذمة المورد الأجنبي."""
    return money(sum((line.line_total_fc for line in shipment.lines.all()), Decimal("0")))


def shipment_received_share(shipment: Shipment) -> Decimal:
    """نسبة ما استُلم فعلًا من قيمة بنود الشحنة (٠ = لم يُستلم، ١ = مكتمل).

    ب42: الاستلام الجزئي يفتح ذمة بقدر المستلم فقط — قيد الاستلام يقيّد
    نصيب ما دخل المخزن (`share` في `receive_shipment`)، فكل ما يُبنى على
    الذمة (سداد المورد، تصفية الاعتماد، سداد التكاليف، فرق القيمة) لازم
    يقرأ نفس النصيب، وإلا صار المستند يقول مبلغًا والدفتر مبلغًا آخر.

    النسبة تُحسب بالقيمة المحلية للبنود (نفس أساس `share` عند الاستلام)
    لا بالكمية: بند أغلى مستلم بالكامل وبند رخيص لم يُستلم ليس نصف شحنة.
    """
    ordered = Decimal("0")
    received = Decimal("0")
    for line in shipment.lines.all():
        line_quantity = Decimal(str(line.quantity or 0))
        line_total = money(line.line_total_egp)
        ordered += line_total
        if line_quantity > 0:
            # الكمية بثلاث خانات كما هي: تقريبها للقرش كان يجعل ٠٫٠٠٤ صفرًا.
            received_quantity = line.received_quantity or Decimal("0")
            received += money(line_total * (received_quantity / line_quantity))
    if ordered <= 0:
        return Decimal("1") if shipment.received_at is not None else Decimal("0")
    if received == 0 and shipment.received_at is not None:
        # شحنة قديمة استُلمت قبل تتبع المستلَم لكل بند: خُتم استلامها وقيدها
        # قائم وكل بنودها صفر — نسبتها ١. بلا هذا يُحسب فرق قيمتها صفرًا
        # بينما بنودها تُرحّل نصيبها كاملًا، فيُرفض القيد «غير متوازن».
        return Decimal("1")
    share = received / ordered
    if share >= 1:
        return Decimal("1")
    if share < 0:
        return Decimal("0")
    return share


def shipment_has_receipt(shipment: Shipment) -> bool:
    """هل دخل أي جزء من الشحنة المخزن فعلًا (استلام كامل أو جزئي)؟

    `received_at` يُختم عند اكتمال الاستلام وحده، فلا يصلح حارسًا للمال في
    شحنة استُلم جزء منها: الذمة قائمة في الدفتر بقيد الاستلام الجزئي
    (بند ٧٢). الحرّاس المالية تسأل هذا السؤال، وحرّاس «ممنوع التعديل»
    تسأل `received_at` كما هي.
    """
    if shipment.received_at is not None:
        return True
    if any(pk for pk in (shipment.receipt_entry_ids or [])):
        return True
    return shipment.lines.filter(received_quantity__gt=0).exists()


def _effective_supplier_payments(shipment: Shipment, *, as_of_date=None):
    """سدادات المورد الفعّالة محاسبيًا (قيدها مرحّل غير معكوس)."""
    payments = [
        payment
        for payment in shipment.supplier_payments.select_related("journal_entry").order_by("payment_date", "id")
        if journal_entry_is_effective(payment.journal_entry)
    ]
    if as_of_date is not None:
        payments = [payment for payment in payments if payment.payment_date <= as_of_date]
    return payments


def shipment_supplier_carrying(shipment: Shipment, *, as_of_date=None) -> dict:
    """حالة ذمة مورد الشحنة: متبقٍ أجنبي وقيمته الدفترية بالأساسي.

    القيمة الدفترية = المتبقي الأصلي بسعر الشحنة (قيمة البضاعة
    المرحّلة − نصيب السدادات منها) + فروق إعادة التقييم التراكمية
    − نصيب السدادات السابقة من تلك الفروق. بلا إعادة تقييم تساوي
    المتبقي × سعر الشحنة كما كانت.
    """
    goods_fc = shipment_goods_value_fc(shipment)
    # ب42: شحنة استُلم جزء منها لم تُثبت ذمتها إلا بنصيب المستلم —
    # السداد والتصفية يقفان على المستلم لا على الشحنة كلها.
    received_share = shipment_received_share(shipment)
    if received_share < 1:
        goods_fc = money(goods_fc * received_share)
    payments = _effective_supplier_payments(shipment, as_of_date=as_of_date)
    settled_fc = money(sum((payment.amount_fc for payment in payments), Decimal("0")))
    remaining_fc = money(goods_fc - settled_fc)
    rate = Decimal(str(shipment.exchange_rate or "1"))
    # الأساس المرحّل فعليًا لقيمة البضاعة (يشمل فروق القيمة المرحّلة)؛
    # شحنة لم تُستلم بعد أساسها صفر فيُقرأ من بنودها الحالية.
    posted_goods = money(shipment.posted_goods_value) if shipment.received_at is not None else money(goods_fc * rate)
    if posted_goods == 0 and goods_fc > 0:
        # شحنة قديمة استُلمت قبل تثبيت الأساس المرحّل: قيمتها من بنودها.
        posted_goods = money(goods_fc * rate)
    settled_original = money(
        sum(
            (
                payment.settled_base_original
                if payment.settled_base_original is not None
                else money(payment.amount_fc * rate)
                for payment in payments
            ),
            Decimal("0"),
        )
    )
    remaining_original = money(posted_goods - settled_original)
    from currency.models import FxInvoiceRevaluation
    from accounting.models import JournalEntry

    revaluations = FxInvoiceRevaluation.objects.filter(
        shipment=shipment,
        status=FxInvoiceRevaluation.Status.POSTED,
        journal_entry__status=JournalEntry.Status.POSTED,
    )
    if as_of_date is not None:
        revaluations = revaluations.filter(as_of_date__lte=as_of_date)
    cumulative = money(sum((row.difference for row in revaluations), Decimal("0")))
    settled_portion = money(
        sum(
            (
                (payment.carrying_settled - payment.settled_base_original)
                for payment in payments
                if payment.carrying_settled is not None and payment.settled_base_original is not None
            ),
            Decimal("0"),
        )
    )
    return {
        "goods_fc": goods_fc,
        "settled_fc": settled_fc,
        "remaining_fc": remaining_fc,
        "remaining_original_base": remaining_original,
        "cumulative_difference": cumulative,
        "settled_revaluation_portion": settled_portion,
        "carrying_base": money(remaining_original + cumulative - settled_portion),
    }


def shipment_supplier_balance(shipment: Shipment, *, as_of_date=None) -> dict:
    """المتبقي على المورد الأجنبي: بالعملة الأجنبية وبالعملة المحلية.

    remaining_base هي القيمة الدفترية (بعد إعادة التقييم إن وُجدت)،
    لا المتبقي بسعر الشحنة الأصلي — وإلا قال المستند رقمًا والدفتر
    رقمًا آخر بعد إعادة تقييم آخر السنة.

    as_of_date: تقرير تاريخي. كانت الدالة تقرأ كل السدادات بلا حدود
    زمنية، فأعمار موردين لتاريخ سابق تُخصم منها سدادات لاحقة له —
    شحنات ٢٠٢٥ سُدّدت في ٢٠٢٦ ظهرت صفرًا في أعمار ٣١/١٢/٢٠٢٥
    (بند ١٧ في إعادة فحص ٢٤ ديسمبر).
    """
    carrying = shipment_supplier_carrying(shipment, as_of_date=as_of_date)
    return {
        "goods_fc": carrying["goods_fc"],
        "settled_fc": carrying["settled_fc"],
        "remaining_fc": carrying["remaining_fc"],
        "remaining_base": carrying["carrying_base"],
    }


def shipment_receipt_documents(shipment: Shipment) -> list[dict]:
    """مستندات استلام الشحنة: تاريخ كل استلام ونصيبه من قيمة البضاعة المدينة.

    بند ٤ (٢٦ ديسمبر): عمر الذمة كان يُقرأ من `received_at` — وهو طابع وقت
    التنفيذ لا تاريخ المستند. استلام بحركة مؤرخة ٢٠٢٥-٠٣-١٠ نُفِّذ بعدها
    يغيب عن أعمار ٣١/٠٣/٢٠٢٥ رغم أن الذمة قائمة في الدفتر بتاريخ الحركة.
    الأساس هنا تاريخ قيد الاستلام نفسه (وهو تاريخ الحركة، انظر
    `receive_shipment`)، ونصيب كل استلام من 2000 هو ما يوزَّع عليه المتبقي.

    بند ٣: الشحنة المستلمة جزئيًا لها أكثر من مستند (`receipt_entry_ids`)،
    وكل مستند له تاريخه؛ شحنة قديمة بلا قيود مسجّلة ترجع مستندًا واحدًا
    بتاريخ `received_at` ونصيبًا `None` (يُؤخذ المتبقي كله).
    """
    from accounting.models import JournalLine

    entry_ids = [pk for pk in (shipment.receipt_entry_ids or []) if pk]
    documents = []
    if entry_ids:
        lines = (
            JournalLine.objects.filter(entry_id__in=entry_ids, account=supplier_control_account(shipment.company))
            .select_related("entry")
            .order_by("entry__entry_date", "entry_id")
        )
        for line in lines:
            amount = money((line.credit or Decimal("0")) - (line.debit or Decimal("0")))
            if amount <= 0:
                continue
            documents.append({"date": line.entry.entry_date, "amount": amount})
    if not documents and shipment.received_at is not None:
        received = shipment.received_at
        documents.append(
            {
                "date": timezone.localtime(received).date() if timezone.is_aware(received) else received.date(),
                "amount": None,
            }
        )
    return documents


def shipment_supplier_liabilities(company, *, branch=None, as_of_date=None) -> list[dict]:
    """ذمم الموردين عن شحنات مستلمة لم تُسدد — مصدر واحد للمستحق والأعمار.

    الشحنة ليست فاتورة شراء، فقيد استلامها يفتح 2000 دائنًا بقيمة البضاعة
    بينما `supplier_outstanding` وأعمار الموردين يُبنيان من فواتير الشراء
    والافتتاحي والمرتجعات فقط — فذمة أكبر التزام في شركة استيراد (107,527.20
    في سيناريو الست سنوات) كانت صفرًا في كشف المورد. هنا تُقرأ من مستند
    الشحنة نفسه: المتبقي بالقيمة الدفترية (`shipment_supplier_balance`)
    وعمره من تاريخ مستند الاستلام.

    تُستثنى الشحنات الملغاة وغير المستلمة (لا ذمة على 2000 قبل الاستلام)،
    والشحنة المسددة كاملًا (متبقٍ صفر).

    بند ٣ (٢٦ ديسمبر): كانت تُرشَّح بـ`received_at__isnull=False`، فالاستلام
    الجزئي — الذي لا يختم `received_at` — دينه 16,000 على 2000 يغيب تمامًا
    عن أعمار ومستحق المورد. الآن تدخل أي شحنة دخل منها أي قدر المخزن، ويُوزَّع
    متبقيها على مستندات استلامها بتاريخ كل مستند (بند ٤) — فالمجموع نفسه،
    لكن بلا اختفاء وبعمر صحيح.
    """
    queryset = (
        Shipment.objects.filter(company=company)
        .filter(Q(received_at__isnull=False) | Q(lines__received_quantity__gt=0))
        .exclude(status=Shipment.Status.CANCELLED)
        .distinct()
        .select_related("supplier", "branch")
        .order_by("id")
    )
    if branch is not None:
        queryset = queryset.filter(branch=branch)
    rows = []
    for shipment in queryset:
        if shipment.supplier_id is None:
            continue
        remaining = shipment_supplier_balance(shipment, as_of_date=as_of_date)["remaining_base"]
        if remaining <= 0:
            continue
        documents = shipment_receipt_documents(shipment)
        if as_of_date is not None:
            documents = [document for document in documents if document["date"] <= as_of_date]
        if not documents:
            continue
        total = sum((document["amount"] or Decimal("0")) for document in documents)
        if len(documents) == 1 or total <= 0:
            shares = [(documents[-1]["date"], money(remaining))]
        else:
            shares = []
            allocated = Decimal("0")
            for document in documents[:-1]:
                share = money(remaining * (document["amount"] / total))
                allocated += share
                shares.append((document["date"], share))
            # الباقي (تقريبًا كان أو نصيبًا) على آخر مستند حتى يجمع الصفوف المتبقي.
            shares.append((documents[-1]["date"], money(remaining - allocated)))
        for document_date, amount in shares:
            if amount <= 0:
                continue
            rows.append(
                {
                    "supplier_id": shipment.supplier_id,
                    "supplier_name": shipment.supplier.name if shipment.supplier_id else "",
                    "shipment_id": shipment.pk,
                    "number": shipment.number,
                    "document_date": document_date,
                    "remaining": amount,
                }
            )
    return rows


def _apply_available_supplier_advances(shipment: Shipment, *, company, actor=None) -> list:
    """مقدمات/شيكات المورّد غير المخصَّصة تُطبَّق على الشحنة تلقائيًا (بند ١).

    شيك مقدمة 40,000 صُرف للمورّد قبل الاستلام، ثم استُلمت شحنة 40,000: كان
    المتبقي على **الشحنة** يبقى كاملًا لأن سداداتها تُقرأ من جدول الشحنة وحده،
    فيُقبل سداد ثانٍ 42,000 — مدفوع 82,000 مقابل بضاعة 40,000. الربط اليدوي
    كان يعالجها لكنه يحتاج مستخدمًا خارقًا (بند ٣) فلا يصل للمدير.

    الربط هنا تلقائي بأقدم دفعة أولًا (FIFO) بلا قيد جديد — إسناد مستندي
    فقط. ما لا يدخل في المتبقي يُترك كما هو، ولا يُفشل الاستلام/السداد.

    بندَا ٢٦ ديسمبر العاليان (١ و٢):
    * الحرّاس هنا تسأل `shipment_has_receipt` لا `received_at`، فالاستلام
      الجزئي يفتح ذمة بقدر الحصة المستلمة ويجب أن تُطبَّق عليها المقدمة في
      وقته — لا بعد اكتمال الشحنة.
    * المقدمة الأكبر من الذمة تُطبَّق جزئيًا بقدر المتبقي ويبقى الفائض مقدمة
      (`allow_partial`)، بدل أن يُرفض التطبيق كله فيبقى المتبقي كاملًا.
    * المقدمة المطبَّقة جزئيًا لا تُستبعد من المرشّحين: فائضها يُطبَّق على شحنة
      تالية، والمتبقي منها يُحسب في `apply_supplier_payment_to_shipment`.
    """
    from purchasing.models import PaymentAllocation, SupplierPayment

    if shipment.supplier_id is None or not shipment_has_receipt(shipment):
        return []
    if shipment_supplier_carrying(shipment)["remaining_fc"] <= 0:
        return []
    # ما استُهلك من كل دفعة على شحنات سابقة — الفائض وحده يظل مرشحًا.
    consumed: dict = {}
    for row in ShipmentSupplierPayment.objects.filter(supplier_payment__isnull=False).values(
        "supplier_payment_id", "amount_base"
    ):
        key = row["supplier_payment_id"]
        consumed[key] = consumed.get(key, Decimal("0")) + money(row["amount_base"] or 0)
    candidates = (
        SupplierPayment.objects.filter(
            company=company,
            supplier_id=shipment.supplier_id,
            status=SupplierPayment.Status.POSTED,
        )
        .exclude(pk__in=PaymentAllocation.objects.values("payment_id"))
        .order_by("payment_date", "id")
    )
    applied = []
    for payment in candidates:
        if shipment.branch_id and payment.branch_id and payment.branch_id != shipment.branch_id:
            continue
        paid_base = money(payment.settled_carrying or payment.settled_base or payment.amount)
        if money(paid_base - consumed.get(payment.pk, Decimal("0"))) <= 0:
            # الدفعة استُهلكت بالكامل على شحنات سابقة.
            continue
        if shipment_supplier_carrying(shipment)["remaining_fc"] <= 0:
            break
        try:
            applied.append(
                apply_supplier_payment_to_shipment(
                    shipment.pk,
                    company=company,
                    payment_id=payment.pk,
                    actor=actor,
                    notes=f"تطبيق تلقائي لمقدمة مورّد {payment.number or payment.pk} على الشحنة",
                    allow_partial=True,
                )
            )
        except (ValueError, DjangoValidationError):
            # قيد معكوس أو دفعة مخصَّصة على فواتير: تبقى غير مربوطة.
            continue
    return applied


def _link_cheque_shipment(payment, shipment) -> None:
    """بند ٤١: شيك صادر سدّد شحنة يحمل رقمها على مستنده (ربط موثّق).

    ربط دفعة المورّد بالشحنة كان يعمل، لكن الشيك نفسه — المستند الذي
    بيد المحاسب — لا يعرف الشحنة. هنا يُقرأ الشيك من دفعة المورّد نفسها
    ويُختم برقم الشحنة؛ بلا قيد جديد وبلا ربط يدوي.

    بند ٧ (٢٦ ديسمبر): كان الربط يُخمَّن من نوع مصدر قيد الخزينة
    (`startswith("cheque")`)، وقيد صرف الشيك نوعه `treasury_transaction`
    فيفشل الربط صامتًا ويبقى الشيك بلا رقم شحنة. العلاقة الحقيقية موجودة
    على الشيك نفسه (`clearance_payment_id` عند التحصيل و
    `post_dated_issue_payment_id` عند إصدار المؤجل)، فيُقرأ منها أولًا،
    ويبقى مسار نوع المصدر احتياطًا للشيكات المرتبطة بقيدها وحده.
    """
    from cheques.models import Cheque

    linked = Cheque.objects.filter(company=shipment.company).filter(
        Q(clearance_payment_id=payment.pk) | Q(post_dated_issue_payment_id=payment.pk)
    )
    if linked.exists():
        linked.update(
            related_shipment_id=shipment.pk,
            related_shipment_number=shipment.display_number,
        )
        return
    entry = payment.treasury_transaction.journal_entry if payment.treasury_transaction_id else None
    source_type = getattr(entry, "source_type", "") or ""
    if not source_type.startswith("cheque") or not getattr(entry, "source_id", None):
        return
    try:
        cheque_id = int(entry.source_id)
    except (TypeError, ValueError):
        return
    Cheque.objects.filter(pk=cheque_id, company=shipment.company).update(
        related_shipment_id=shipment.pk,
        related_shipment_number=shipment.display_number,
    )


def apply_supplier_payment_to_shipment(
    shipment_id, *, company, payment_id, actor=None, branch_scope=None, notes="", allow_partial=False
):
    """مقدمة/شيك مورّد صُرف على الحساب يُحتسب سدادًا لشحنة استيراد — بلا قيد جديد.

    السيناريو (بند ١ حرج في تقرير الخارجي 2026-12-22): شيك مقدمة 40,000
    صُرف للمورّد قبل الاستلام (دفعة مورّد بلا تخصيص فواتير = على الحساب)،
    ثم استُلمت شحنة 40,000 فأقفل الدفتر 2000 (مدين المقدمة + دائن الاستلام)،
    لكن متبقي **الشحنة** ظل كاملًا لأن `_effective_supplier_payments` تقرأ
    سدادات الشحنة وحدها — فقُبل سداد ثانٍ 42,000: مدفوع 82,000 مقابل بضاعة
    40,000. الربط هنا يربط دفعة المورّد القائمة بالشحنة فيُخصم مبلغها من
    متبقّيها، ويرفضه حارس السداد القائم بعدها («أكبر من المتبقي»).

    لا يُنشئ قيدًا: دفعة المورّد رحّلت قيدها (مدين 2000 / دائن الخزينة)،
    وهذا السطر إسناد مستندي فقط. ولذلك يُشترط أن تكون الدفعة على الحساب
    (بلا تخصيص فواتير) ومرحّلة وقيدها فعّال — وإلا فهي سداد فواتير لا مقدمة.

    المقدمة قد تزيد على الذمة (بند ٢٦ ديسمبر العالي ١): مع `allow_partial`
    (المسار التلقائي) تُطبَّق بقدر متبقي الشحنة ويبقى الفائض مقدمةً على حساب
    المورّد، ويُطبَّق لاحقًا على شحنة تالية لأن ما استُهلك يُقرأ من مجموع
    `amount_base` لا من وجود سطر واحد. الربط اليدوي (بلا `allow_partial`)
    يبقى يرفض مقدارًا أكبر من الذمة برسالة صريحة للمستخدم.
    """
    from decimal import Decimal as _Decimal

    from purchasing.models import PaymentAllocation, SupplierPayment

    with transaction.atomic():
        shipment = _locked_shipment(shipment_id, company)
        _require_branch_scope(branch_scope, shipment, "الشحنة")
        if shipment.direction != Shipment.Direction.IMPORT:
            raise ValueError("شحنة تصدير: مقدمة المورّد الأجنبي مسار استيراد.")
        if shipment.received_at is None and not shipment_has_receipt(shipment):
            raise ValueError("لا ربط مقدمة قبل استلام الشحنة — الذمة تُثبت عند الاستلام.")
        if shipment.status == Shipment.Status.CANCELLED:
            raise ValueError("الشحنة ملغاة — لا ربط مقدمة بها.")
        payment = SupplierPayment.objects.select_for_update().filter(pk=payment_id, company=company).first()
        if payment is None:
            raise ValueError("دفعة المورّد غير موجودة في هذه الشركة.")
        if payment.status != SupplierPayment.Status.POSTED:
            raise ValueError("دفعة المورّد غير مرحّلة — لا تُحتسب سدادًا.")
        # دفعة المورّد لا تحمل قيدًا مباشرًا: قيدها على حركة الخزينة.
        entry = payment.treasury_transaction.journal_entry if payment.treasury_transaction_id else None
        if not journal_entry_is_effective(entry):
            raise ValueError("قيد دفعة المورّد معكوس — لا تُحتسب سدادًا.")
        if payment.supplier_id != shipment.supplier_id:
            raise ValueError("دفعة المورّد لمورّد آخر — لا تُسدّد شحنة غيره.")
        if shipment.branch_id and payment.branch_id and payment.branch_id != shipment.branch_id:
            raise ValueError("دفعة المورّد في فرع آخر — سداد الشحنة يُقيَّد على فرعها.")
        if PaymentAllocation.objects.filter(payment=payment).exists():
            raise ValueError("دفعة المورّد مخصَّصة على فواتير شراء — تخصيصها لشحنة استيراد يسدد الدين مرتين.")
        if ShipmentSupplierPayment.objects.filter(supplier_payment=payment, shipment=shipment).exists():
            raise ValueError("دفعة المورّد مطبَّقة على شحنة بالفعل.")
        rate = _Decimal(str(shipment.exchange_rate or "1"))
        if rate <= 0:
            raise ValueError("سعر صرف الشحنة غير صحيح.")
        paid_base = money(payment.settled_carrying or payment.settled_base or payment.amount)
        # المتاح من الدفعة = مبلغها ناقص ما استُهلك منها على شحنات سابقة
        # (تطبيق جزئي سابق) — لا وجود السطر من عدمه.
        already_base = money(
            sum(
                (row.amount_base for row in ShipmentSupplierPayment.objects.filter(supplier_payment=payment)),
                _Decimal("0"),
            )
        )
        available_base = money(paid_base - already_base)
        if available_base <= 0:
            raise ValueError("دفعة المورّد مطبَّقة على شحنة بالفعل.")
        amount_fc = money(available_base / rate)
        if amount_fc <= 0:
            raise ValueError("مبلغ دفعة المورّد صفر — لا شيء يُطبَّق.")
        carrying = shipment_supplier_carrying(shipment)
        if amount_fc > carrying["remaining_fc"]:
            if not allow_partial:
                raise ValueError(
                    f"مبلغ المقدمة ({amount_fc}) أكبر من المتبقي على الشحنة ({carrying['remaining_fc']}) — "
                    "لا تُطبَّق مقدمة أكبر من الذمة."
                )
            # تطبيق جزئي: بقدر المتبقي على الشحنة، والفائض يبقى مقدمة.
            amount_fc = money(carrying["remaining_fc"])
            available_base = money(min(available_base, money(amount_fc * rate)))
        applied = ShipmentSupplierPayment.objects.create(
            shipment=shipment,
            amount_fc=amount_fc,
            rate=rate,
            amount_base=available_base,
            carrying_settled=available_base,
            settled_base_original=available_base,
            payment_date=payment.payment_date,
            treasury_account=payment.treasury_account,
            journal_entry=entry,
            supplier_payment=payment,
            notes=notes or f"تطبيق مقدمة/شيك مورّد {payment.number or payment.pk} على الشحنة",
            created_by=actor if getattr(actor, "pk", None) else None,
        )
        _link_cheque_shipment(payment, shipment)
        _close_settled_letters_of_credit(shipment, actor=actor)
        _log(
            actor,
            company,
            "apply_advance",
            "foreigntrade_shipment",
            shipment,
            f"تطبيق مقدمة مورّد {payment.number or payment.pk} على شحنة {shipment.display_number}",
            {"payment": payment.pk, "amount_fc": str(amount_fc), "amount_base": str(available_base)},
        )
        return applied


def _close_settled_letters_of_credit(shipment: Shipment, *, actor=None) -> list:
    """يقفل اعتمادات الشحنة المفتوحة لما تُقفل ذمة مورّدها (٢٧ ديسمبر).

    الاعتماد كان يُغلق من `settle_letter_of_credit` وحده، فلو سُدّدت ذمة
    الشحنة من مسار آخر (سداد مورّد مباشر/مقدمة مطبَّقة) يبقى الاعتماد
    OPEN بلا مستحق — تسهيل مصرفي «مستخدم» لا وجود له، وهامشه محجوز بلا
    سبب. القفل هنا تابع للذمة لا لمصدر السداد: الذمة صفر ⇒ لا سحب.
    """
    if shipment_supplier_carrying(shipment)["remaining_fc"] > 0:
        return []
    open_credits = LetterOfCredit.objects.filter(
        company=shipment.company,
        shipment=shipment,
        status__in=(LetterOfCredit.Status.OPEN, LetterOfCredit.Status.AMENDED),
    )
    closed = []
    for lc in open_credits:
        lc.status = LetterOfCredit.Status.SETTLED
        lc.settled_at = timezone.now()
        lc.save(update_fields=["status", "settled_at", "updated_at"])
        _log(
            actor,
            shipment.company,
            "update",
            "trade_letter_of_credit",
            lc,
            f"إقفال اعتماد {lc.number} — ذمة الشحنة {shipment.display_number} سُدّدت",
            {"event": "trade_lc_auto_settled", "shipment": shipment.pk},
        )
        closed.append(lc)
    return closed


def settle_foreign_supplier(
    shipment_id,
    *,
    company,
    amount_fc,
    rate,
    payment_date,
    treasury_account,
    actor=None,
    branch_scope=None,
    notes="",
    entry_date=None,
):
    """سداد لمورّد شحنة استيراد: تقفيل الذمة (2000) وفرق العملة المحقق."""
    amount_fc = Decimal(str(amount_fc))
    rate = Decimal(str(rate))
    if amount_fc <= 0:
        raise ValueError("مبلغ السداد يجب أن يكون أكبر من صفر.")
    if rate <= 0:
        raise ValueError("سعر الصرف عند السداد يجب أن يكون أكبر من صفر.")
    with transaction.atomic():
        shipment = _locked_shipment(shipment_id, company)
        _require_branch_scope(branch_scope, shipment, "الشحنة")
        # FT-FT5: السداد يقفل ذمة المورّد الأجنبي التي يفتحها الاستلام —
        # شحنة تصدير لا ذمة مورّد لها في هذا المسار.
        if shipment.direction != Shipment.Direction.IMPORT:
            raise ValueError("شحنة تصدير: سداد المورّد الأجنبي مسار استيراد — لا سداد لشحنة تصدير.")
        if not shipment_has_receipt(shipment):
            raise ValueError("لا سداد قبل استلام الشحنة — الذمة تُثبت عند الاستلام.")
        if treasury_account.company_id != company.pk:
            raise ValueError("حساب السداد لا ينتمي إلى هذه الشركة.")
        if not treasury_account.is_active:
            raise ValueError("حساب السداد غير نشط.")
        if treasury_account.branch_id is not None and treasury_account.branch_id != shipment.branch_id:
            raise ValueError("حساب السداد في فرع آخر — السداد يُقيَّد على خزينة فرع الشحنة.")
        if treasury_account.currency_id is not None and treasury_account.currency_id != company.currency_id:
            raise ValueError("حساب السداد بعملة أجنبية — السداد يُقيَّد بالعملة المحلية.")
        # مقدمة مورّد غير مربوطة تغطي الشحنة تُطبَّق أولًا، فيقلّ المتبقي
        # ويُرفض السداد الزائد بالحارس القائم — منع السداد المزدوج تلقائيًا
        # بدل انتظار ربط يدوي (بند ١).
        _apply_available_supplier_advances(shipment, company=company, actor=actor)
        carrying = shipment_supplier_carrying(shipment)
        balance = {
            "remaining_fc": carrying["remaining_fc"],
            "remaining_base": carrying["carrying_base"],
        }
        if amount_fc > balance["remaining_fc"]:
            raise ValueError(
                f"مبلغ السداد ({amount_fc}) أكبر من المتبقي على المورد ({balance['remaining_fc']}) — "
                "سداد أكبر من الذمة مقدمة لا سداد."
            )
        # FT-2: السداد يقفل القيمة الدفترية للجزء المسدد — الذمة قد
        # تكون أُعيد تقييمها بسعر إقفال (2000 زادت/نقصت بفرق غير
        # محقق على 5720/4720). إقفالها بسعر الشحنة الأصلي كان يترك
        # فرق إعادة التقييم معلّقًا على 2000 و5720 بعد سداد كامل.
        # السداد الكلي يقفل القيمة الدفترية كلها بالقرش، والجزئي
        # بنسبته من المتبقي الأجنبي.
        if amount_fc == carrying["remaining_fc"]:
            booked = carrying["carrying_base"]
            settled_original = carrying["remaining_original_base"]
        else:
            ratio = amount_fc / carrying["remaining_fc"]
            booked = money(carrying["carrying_base"] * ratio)
            settled_original = money(carrying["remaining_original_base"] * ratio)
        paid = money(amount_fc * rate)
        fx_difference = money(paid - booked)
        # نصيب الجزء المسدد من فرق إعادة التقييم غير المحقق: موجب =
        # الالتزام زاد (خسارة غير محققة على 5720) فيُنقل لمحقق بعد
        # قيد السداد، وإلا بقي في حساب غير محقق بعد تحققه.
        unrealized_portion = money(booked - settled_original)
        lines = []
        if booked > 0:
            lines.append({"account": supplier_control_account(company), "debit": booked, "credit": Decimal("0")})
        elif booked < 0:
            lines.append({"account": supplier_control_account(company), "debit": Decimal("0"), "credit": -booked})
        lines.append({"account": treasury_account.account, "debit": Decimal("0"), "credit": paid})
        if fx_difference > 0:
            lines.append(
                {
                    "account": linked_account(company, "realized_fx_loss_account"),
                    "debit": fx_difference,
                    "credit": Decimal("0"),
                }
            )
        elif fx_difference < 0:
            lines.append(
                {
                    "account": linked_account(company, "realized_fx_gain_account"),
                    "debit": Decimal("0"),
                    "credit": -fx_difference,
                }
            )
        # السداد حركة نقد حقيقية: يُمرَّر على الخزينة لا على قيد مباشر —
        # القيد المباشر كان يُنقص حساب الدليل ويترك رصيد الخزينة ومطابقة
        # البنك كما هي (فرق 105,000 بين دفتر البنك والتشغيلي في سيناريو
        # الست سنوات). counterpart_lines = كل أسطر القيد عدا النقد.
        from treasury.models import TreasuryTransaction
        from treasury.services import post_treasury_transaction

        entry = post_treasury_transaction(
            company=company,
            treasury_account=treasury_account,
            kind=TreasuryTransaction.Kind.PAYMENT,
            amount=paid,
            transaction_date=entry_date or payment_date,
            description=f"سداد مورد أجنبي — شحنة {shipment.display_number}",
            counterpart_lines=[line for line in lines if line["account"] != treasury_account.account],
            created_by=actor,
            branch=shipment.branch,
            journal_source_type="trade_supplier_settlement",
            journal_source_id=str(shipment.pk),
        ).journal_entry
        payment = ShipmentSupplierPayment.objects.create(
            shipment=shipment,
            amount_fc=money(amount_fc),
            rate=rate,
            amount_base=paid,
            carrying_settled=booked,
            settled_base_original=settled_original,
            payment_date=payment_date,
            treasury_account=treasury_account,
            journal_entry=entry,
            notes=notes or "",
            created_by=actor if getattr(actor, "pk", None) else None,
        )
        if unrealized_portion:
            # نقل نصيب السداد من غير المحقق إلى المحقق: خسارة غير
            # محققة (التزام زاد) مدين 5710/دائن 5720، وربح غير محقق
            # مدين 4720/دائن 4710 — نفس آلية سداد الفواتير الأجنبية.
            # reclassify تتوقع موجبًا = ربح غير محقق، ونصيب الالتزام
            # موجب = خسارة، فتُمرَّر الإشارة معكوسة.
            from currency.services import reclassify_settled_unrealized_fx

            reclassify_settled_unrealized_fx(
                company=company,
                unrealized=-unrealized_portion,
                entry_date=entry_date or payment_date,
                settlement_entry=entry,
                user=actor,
                branch=shipment.branch,
                label=f"سداد مورد شحنة {shipment.display_number}",
            )
        _close_settled_letters_of_credit(shipment, actor=actor)
        _log(
            actor,
            company,
            "create",
            "trade_supplier_payment",
            shipment,
            f"سداد مورد أجنبي — شحنة {shipment.display_number}",
            {
                "event": "trade_supplier_settled",
                "amount_fc": str(money(amount_fc)),
                "rate": str(rate),
                "amount_base": str(paid),
                "booked": str(booked),
                "fx_difference": str(fx_difference),
                "journal_entry": entry.pk,
                "remaining_fc": str(money(balance["remaining_fc"] - amount_fc)),
            },
        )
        return payment


def reverse_shipment_receipt(
    shipment_id, *, company, actor=None, branch_scope=None, reason="", entry_date=None
) -> Shipment:
    """عكس استلام شحنة: إرجاع المخزون، عكس قيد الاستلام، وإعادة الشحنة إلى «وصلت».

    الاستلام كان بلا عكس: ``cancel_shipment`` يرفض الشحنة المستلمة ويقول
    «صحّح بالعكس أو بتسوية مخزون»، ولا دالة عكس في الموديول. فالخطأ في شحنة
    مستلمة (كمية أو سعر أو تكلفة) كان يُصحَّح بتسوية مخزون يدوية تترك قيد
    الاستلام وذمة المورد الأجنبي (2000) قائمين — مخزون ناقص والتزام باقٍ.

    العكس مش حذف: حركة مخزون عكسية، وقيد عكس مربوط بالأصل، وسطر تدقيق.
    ولا يُعكس استلام بضاعة خرجت من المخزن (بيع أو صرف) — الصرف يسبق العكس.
    """
    with transaction.atomic():
        shipment = _locked_shipment(shipment_id, company)
        _require_branch_scope(branch_scope, shipment, "الشحنة")
        receipt_entry_ids = [pk for pk in (shipment.receipt_entry_ids or []) if pk]
        if not receipt_entry_ids and shipment.journal_entry_id:
            # شحنة قديمة (قبل تسجيل قيود الاستلام) — قيدها الواحد هو استلامها.
            receipt_entry_ids = [shipment.journal_entry_id]
        if not receipt_entry_ids:
            raise ValueError("الشحنة لم تُستلم بعد — لا يوجد استلام يُعكس.")
        if shipment.status not in {Shipment.Status.CLEARED, Shipment.Status.ARRIVED}:
            raise ValueError("لا يُعكس استلام شحنة في حالتها الحالية.")
        if shipment.sales.exists():
            raise ValueError("صدرت من الشحنة فاتورة بيع — اعكس البيع أولًا ثم اعكس الاستلام.")
        # FT-4: سداد قائم للمورد الأجنبي أقفل الذمة (2000) بقيد سداد —
        # عكس الاستلام فوقه يدين 2000 مرة ثانية فيصير مدينًا بمبلغ
        # السداد معلّقًا بلا مستند رد من المورد. عكس المدفوعات وحدها
        # لا يكفي ولا يوجد مسار له هنا: يُرفض العكس حتى تُسوّى الذمة
        # بمستند رد/تسوية موثق، فلا تُمحى حركة نقد حقيقية بالعكس.
        settled_fc = money(
            sum(
                (
                    payment.amount_fc
                    for payment in shipment.supplier_payments.select_related("journal_entry")
                    if journal_entry_is_effective(payment.journal_entry)
                ),
                Decimal("0"),
            )
        )
        if settled_fc > 0:
            raise ValueError(
                f"سُدّد للمورد الأجنبي {settled_fc} من ذمة هذه الشحنة — لا يُعكس الاستلام فوق سداد قائم "
                "وإلا بقيت ذمة مدينة معلّقة على 2000 بلا مستند رد. سوِّ السداد بمستند رد من المورد أولًا."
            )
        # إعادة تقييم مرحّلة على ذمة الشحنة قيّدت فرقًا على 2000/5720 —
        # عكس الاستلام وحده يتركها معلّقة. تُعكس إعادة التقييم أولًا
        # من سجل إعادة تقييم العملات ثم يُعكس الاستلام.
        from currency.models import FxInvoiceRevaluation

        if FxInvoiceRevaluation.objects.filter(
            shipment=shipment,
            status=FxInvoiceRevaluation.Status.POSTED,
            journal_entry__status="POSTED",
        ).exists():
            raise ValueError(
                "على ذمة هذه الشحنة إعادة تقييم عملة مرحّلة — اعكسها من سجل إعادة تقييم العملات أولًا "
                "ثم اعكس الاستلام، وإلا بقي فرقها معلّقًا على 2000."
            )
        # فرق قيمة مرحّل بعد الاستلام قيدُه مستقل عن قيد الاستلام —
        # عكس الاستلام وحده يترك فرقه على المخزون/2000/2120.
        from accounting.models import JournalEntry

        if (
            JournalEntry.objects.filter(
                company=company,
                source_type="foreigntrade_shipment",
                source_id=str(shipment.pk),
                status=JournalEntry.Status.POSTED,
                reversal_of__isnull=True,
            )
            .exclude(pk__in=receipt_entry_ids)
            .exists()
        ):
            raise ValueError(
                "على هذه الشحنة قيد فرق قيمة مرحّل بعد الاستلام — لا يُعكس الاستلام وحده "
                "وإلا بقي فرق القيمة معلّقًا في الدفاتر. صحّح القيمة بتسوية قيمة موثقة بدل عكس الاستلام."
            )
        movement_date = entry_date or clock_today()
        reversed_quantities = []
        unreceived_lines = []
        lines = list(shipment.lines.select_related("product").order_by("id"))
        # مرجع العكس هو المستلَم المسجَّل لكل بند، لا كمية البند في الشحنة.
        recorded_received = {line.pk: line.received_quantity or Decimal("0") for line in lines}
        # شحنة قديمة استُلمت قبل تتبع المستلَم لكل بند: كل بنودها صفر وقيد
        # استلامها قائم — تُعكس بكامل كمياتها كما كانت (توافق للخلف).
        # «قديمة» تعني كل البنود مسجّلة صفرًا بالضبط. أي كمية سالبة ليست
        # شحنة قديمة بل بيانات غير متسقة، ولازم تمرّ على حارس السالب أدناه
        # بدل ما تُستبدل بكمية البند وتتفلّت من الحارس.
        legacy_receipt = bool(lines) and all(quantity == 0 for quantity in recorded_received.values())
        for line in lines:
            # المستلَم فعلًا من البند: شحنة استُلمت جزئيًا لا يُرجع منها إلا
            # ما دخل المخزون فعلًا (بند ٣٨). السقوط على كمية البند عند صفر
            # مستلَم كان يعكس بندًا لم تدخل بضاعته المخزن: يصرف من رصيد
            # الصنف كله (طريقة STD بلا حارس طبقات) أو يفشل العكس برسالة
            # طبقات مضللة. لا صرف إلا بقدر ما سُجّل استلامه.
            line_received = line.quantity if legacy_receipt else recorded_received[line.pk]
            if line_received < 0:
                raise ValueError(
                    f"المستلَم المسجَّل من بند «{line.product.name}» سالب ({line_received}) — "
                    "بيانات الشحنة غير متسقة؛ صحّح البند قبل عكس الاستلام."
                )
            if line_received > line.quantity:
                raise ValueError(
                    f"المستلَم المسجَّل من بند «{line.product.name}» ({line_received}) أكبر من كميته "
                    f"في الشحنة ({line.quantity}) — بيانات غير متسقة؛ صحّح البند قبل عكس الاستلام."
                )
            if line_received == 0:
                # بند لم تدخل منه وحدة واحدة: لا شيء يُرجع منه، ولا يُصرف
                # بدلًا منه من رصيد الصنف الداخل من شحنة أو استلام آخر.
                unreceived_lines.append(line.product_id)
                continue
            # تشغيلة البند تُخفَّض مع المخزون: عكس الاستلام كان يرجع الكمية
            # والطبقات ويترك رصيد التشغيلة قائمًا، فيظهر مخزون تشغيلة لم يعد
            # موجودًا ويُباع منه لاحقًا. الطبقات تُصرف من طبقات هذه التشغيلة
            # بعينها (لا FEFO على الصنف كله).
            batch = None
            if line.product.tracking_mode == Product.TrackingMode.BATCH and (line.batch_number or "").strip():
                from retail.models import ProductBatch

                batch = (
                    ProductBatch.objects.select_for_update()
                    .filter(
                        company=company,
                        branch=shipment.branch,
                        product=line.product,
                        batch_number=line.batch_number.strip(),
                    )
                    .first()
                )
                if batch is not None and batch.quantity < line_received:
                    raise ValueError(
                        f"صُرف من تشغيلة {batch.batch_number} للصنف «{line.product.name}» — "
                        f"لا يُعكس استلام الشحنة وهي ناقصة (المتاح {batch.quantity}، المطلوب {line_received})."
                    )
            # الصرف يرفض من نفسه إن لم يكفِ الرصيد — لا نسمح بعكس يترك مخزونًا سالبًا.
            # صرف طبقات الشحنة **بعينها**: الصرف العام (FIFO) كان يستهلك
            # أقدم طبقات الصنف — طبقات شحنة أخرى أرخص أو أغلى — فقيد العكس
            # يعيد قيمة الاستلام بينما المخزون يفقد قيمة أخرى: شحنات عكس
            # صغيرة بـ2,310 خرجت بـ3,562.70 فصار رصيد المخزون أقل من 1200
            # بـ1,252.70 (بند ٦). strict: لا سقوط على سعر الشراء.
            if resolve_cost_method(company, line.product) == "AVG":
                # متوسط مرجح: الاستلام أضاف للمخزون قيمة محددة (الكمية ×
                # تكلفة الاستلام المسجلة على البند)، والعكس يشيل نفس القيمة
                # بالضبط فيرجع متوسط الرصيد الباقي كما كان. والاستلام المتوسط
                # لا ينشئ طبقات تكلفة أصلًا، فمسار consume_stock بطبقات
                # المستند كان يرفض كل عكس لصنف متوسط («طبقات المستند الأصلي
                # لم تعد تكفي»). السحب بمتوسط المخزون الحالي كان يغيّر
                # متوسط الباقي الذي لم يتغير أصلًا — فتُسحب بتكلفة الاستلام.
                consume_stock_at_cost(
                    company=company,
                    branch=shipment.branch,
                    product=line.product,
                    quantity=line_received,
                    unit_cost=line.landed_unit_cost,
                    kind=StockMovement.Kind.PURCHASE_RETURN,
                    source_type="foreigntrade_shipment_reversal",
                    source_id=str(shipment.pk),
                    created_by=actor,
                    warehouse=shipment.warehouse,
                    batch=batch,
                    movement_date=movement_date,
                )
            else:
                consume_stock(
                    company=company,
                    branch=shipment.branch,
                    product=line.product,
                    quantity=line_received,
                    kind=StockMovement.Kind.PURCHASE_RETURN,
                    source_type="foreigntrade_shipment_reversal",
                    source_id=str(shipment.pk),
                    created_by=actor,
                    warehouse=shipment.warehouse,
                    batch=batch,
                    layer_source=("foreigntrade_shipment", shipment.pk),
                    strict_layers=True,
                    movement_date=movement_date,
                )
            if batch is not None:
                batch.quantity -= line_received
                batch.save(update_fields=["quantity"])
            reversed_quantities.append({"product": line.product_id, "quantity": str(line_received)})
        original_entry_id = shipment.journal_entry_id
        # كل قيود الاستلام تُعكس — الشحنة قد تكون استُلمت على دفعات.
        reversal_entry = None
        for receipt_entry in JournalEntry.objects.select_for_update().filter(pk__in=receipt_entry_ids).order_by("pk"):
            reversal_entry = reverse_journal(
                receipt_entry,
                created_by=actor,
                entry_date=movement_date,
            )
        # أساس التكلفة المرحّلة يُصفَّر: الاستلام التالي يبدأ من جديد لا من
        # أساس شحنة أُلغيت.
        for line in shipment.lines.all():
            line.posted_landed_total = money(0)
            line.received_quantity = money(0)
            line.save(update_fields=["posted_landed_total", "received_quantity"])
        shipment.posted_goods_value = money(0)
        shipment.posted_costs_total = money(0)
        shipment.posted_customs_duty = money(0)
        shipment.status = Shipment.Status.ARRIVED
        shipment.received_at = None
        shipment.received_by = None
        shipment.journal_entry = None
        shipment.receipt_entry_ids = []
        shipment.save(
            update_fields=[
                "status",
                "received_at",
                "received_by",
                "journal_entry",
                "receipt_entry_ids",
                "posted_goods_value",
                "posted_costs_total",
                "posted_customs_duty",
                "updated_at",
            ]
        )
        _log(
            actor,
            company,
            "reverse",
            "trade_shipment",
            shipment,
            f"عكس استلام شحنة {shipment.display_number}",
            {
                "event": "trade_shipment_receipt_reversed",
                "reason": reason,
                "original_journal_entry": original_entry_id,
                "reversal_journal_entry": reversal_entry.pk,
                "lines": reversed_quantities,
                # بنود لم تُستلم: عُدّت بلا صرف حتى يظهر في سجل التدقيق أن
                # الشحنة كانت ببيانات غير متسقة لا أن العكس نسيها.
                "unreceived_lines": unreceived_lines,
            },
        )
        return shipment


def profitability_report(company, *, shipment_ids=None, date_from=None, date_to=None, as_of=None) -> list:
    """ربحية كل شحنة (أو شحنات محددة) — صفوف جاهزة للتقرير.

    الفترة (بند ٢٣٦): التقرير كان بلا مدة، فكان يعطي ربحية كل شحنات الشركة
    من أول يوم في رقم واحد — لا يُقرأ منه ربح الشهر ولا يُقارن بفترة سابقة.
    الفترة تُقصّ على ``shipping_date``، وهو نفس الحقل الذي تُفلتر به قائمة
    الشحنات (``ShipmentViewSet``)، فلا يختلف نطاق التقرير عن نطاق القائمة.
    بلا ``date_from``/``date_to`` النتيجة كما كانت بالحرف: كل الشحنات.

    الشحنة بلا تاريخ شحن لا تدخل تقريرًا بفترة — لا تاريخ لها يوضع في مدة،
    وفلترة ``__gte`` تُسقطها. إسقاطها مقصود ومعلن هنا لا صامت.
    """
    if date_from is not None and date_to is not None and date_from > date_to:
        raise ValueError("فترة التقرير معكوسة: تاريخ البداية بعد تاريخ النهاية.")
    queryset = Shipment.objects.filter(company=company).prefetch_related(
        "lines", "costs", "sales__invoice", "sales__lines"
    )
    # قائمة فارغة تعني «لا شحنة في النطاق» لا «كل الشحنات»: مسار مقيّد
    # بفرع بلا شحنات كان يرجع كل شحنات الشركة.
    if shipment_ids is not None:
        queryset = queryset.filter(pk__in=shipment_ids)
    if date_from is not None:
        queryset = queryset.filter(shipping_date__gte=date_from)
    if date_to is not None:
        queryset = queryset.filter(shipping_date__lte=date_to)
    return [shipment_profitability(shipment, as_of=as_of) for shipment in queryset.order_by("-id")]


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


# ============================================================ مسار التصدير (بند ٣٥)
#
# شحنة التصدير تبيع لعميل خارجي، فمسارها مستقل عن مسار الاستيراد:
#   استلام التصدير: تحميل بضاعة **موجودة أصلًا** في مخزننا على الشحنة —
#     لا شراء ولا ذمة مورّد، فالقيد الوحيد هنا فحص المتاح ورقم المستند.
#   التسليم/الصرف: اللحظة الاقتصادية — البضاعة تخرج من المخزن بتكلفتها
#     الفعلية (طبقات المخزون) إلى تكلفة المبيعات، وتكاليف التصدير
#     (شحن/ميناء/تأمين) تُحمَّل مصروفًا على 2120 لتُسدَّد بمستند السداد.
#   الفاتورة: إيراد بعملة الشحنة وسعر صرفها، وذمة على العميل في 1100
#     تظهر في مستحق وأعمار العملاء، ويُخصَّص عليها شيك العميل.


def _assert_export_direction(shipment: Shipment, action: str) -> None:
    if shipment.direction != Shipment.Direction.EXPORT:
        raise ValueError(f"{action} يخص شحنة تصدير — شحنة الاستيراد مسارها الاستلام والتكلفة الواقعة.")


def _export_available_quantity(shipment: Shipment, warehouse, product) -> Decimal:
    """المتاح فعلًا في مخزن الشحنة من هذا الصنف."""
    from retail.models import Stock

    row = (
        Stock.objects.filter(
            company_id=shipment.company_id,
            branch_id=shipment.branch_id,
            warehouse=warehouse,
            product=product,
        )
        .values_list("quantity", flat=True)
        .first()
    )
    return Decimal(row or 0)


def receive_export_shipment(
    shipment_id,
    *,
    company,
    actor=None,
    branch_scope=None,
    warehouse=None,
) -> Shipment:
    """استلام شحنة تصدير: تحميل بضاعة موجودة في المخزون على الشحنة.

    لا قيد محاسبي هنا: البضاعة داخل مخزننا قبل التحميل وبعده — لا شراء
    جديد ولا التزام. القيد يقع عند التسليم (خروج البضاعة) والفاتورة
    (الإيراد والذمة). الفحص هنا أن الكمية المتاحة تكفي، فلا يُسلَّم ما
    لا نملكه ويكتشف المستخدم النقص بعد الشحن.
    """
    with transaction.atomic():
        shipment = _locked_shipment(shipment_id, company)
        _require_branch_scope(branch_scope, shipment, "الشحنة")
        _assert_export_direction(shipment, "استلام التصدير")
        if shipment.status == Shipment.Status.CANCELLED:
            raise ValueError("الشحنة ملغاة — لا يمكن استلامها.")
        if shipment.received_at is not None:
            raise ValueError("هذه الشحنة استُلمت بالفعل — لا استلام ثانٍ لنفس الشحنة.")
        if shipment.status not in {Shipment.Status.DRAFT, Shipment.Status.IN_TRANSIT, Shipment.Status.ARRIVED}:
            raise ValueError("الشحنة مغلقة أو مسلَّمة بالفعل — لا استلام جديد.")
        if shipment.branch_id is None:
            raise ValueError("الشحنة تحتاج فرعًا قبل الاستلام.")
        if shipment.customer_id is None:
            raise ValueError("شحنة التصدير تحتاج عميل تصدير قبل الاستلام.")
        target_warehouse = warehouse if warehouse is not None else shipment.warehouse
        if target_warehouse is None:
            raise ValueError("حدد مخزن التحميل قبل استلام شحنة التصدير.")
        if target_warehouse.company_id != company.pk:
            raise ValueError("مخزن التحميل لا ينتمي إلى هذه الشركة.")
        if target_warehouse.branch_id != shipment.branch_id:
            raise ValueError("مخزن التحميل يجب أن يكون في فرع الشحنة.")
        if not shipment.lines.exists():
            raise ValueError("الشحنة بلا بنود — أضف الأصناف والكميات قبل الاستلام.")

        for line in shipment.lines.select_related("product").order_by("id"):
            available = _export_available_quantity(shipment, target_warehouse, line.product)
            if line.quantity > available:
                raise ValueError(
                    f"الكمية المطلوبة من «{line.product.name}» ({line.quantity}) أكبر من المتاح في المخزن "
                    f"({available}) — لا يُحمَّل ما لا نملكه."
                )

        assign_number(shipment, COUNTER_FIELD, NUMBER_PREFIX)
        shipment.warehouse = target_warehouse
        shipment.status = Shipment.Status.IN_TRANSIT
        shipment.received_at = timezone.now()
        shipment.received_by = actor if getattr(actor, "pk", None) else None
        shipment.save(
            update_fields=[
                "status",
                "received_at",
                "received_by",
                "number",
                "warehouse",
                "updated_at",
            ]
        )
        _log(
            actor,
            company,
            "post",
            "trade_shipment",
            shipment,
            f"استلام شحنة تصدير {shipment.display_number}",
            {
                "event": "trade_export_shipment_loaded",
                "warehouse": shipment.warehouse_id,
                "customer": shipment.customer_id,
            },
        )
        return shipment


def deliver_export_shipment(
    shipment_id,
    *,
    company,
    actor=None,
    branch_scope=None,
    delivery_date=None,
    notes="",
) -> Shipment:
    """تسليم/صرف شحنة تصدير: خروج البضاعة للعميل واستحقاق تكاليف التصدير.

    المخزون يخرج **بترحيل فاتورة التصدير** لا هنا: في هذا البرنامج ترحيل
    فاتورة البيع هو حركة الصرف الوحيدة للبيع (تكلفة مبيعات / مخزون)، فخصم
    المخزون هنا ثم في الفاتورة كان يخصمه مرتين ويُخرج تكلفة مبيعات مضاعفة.
    التسليم يثبّت التكلفة الفعلية لكل بند من طبقات المخزون (بلا خصم) لتُبنى
    عليها ربحية الشحنة، ويحمّل تكاليف التصدير مصروفًا على 2120 لتُسدَّد
    بمستند السداد.
    """
    with transaction.atomic():
        shipment = _locked_shipment(shipment_id, company)
        _require_branch_scope(branch_scope, shipment, "الشحنة")
        _assert_export_direction(shipment, "تسليم التصدير")
        if shipment.status == Shipment.Status.CANCELLED:
            raise ValueError("الشحنة ملغاة — لا تسليم منها.")
        if shipment.received_at is None:
            raise ValueError("لا تسليم قبل استلام (تحميل) شحنة التصدير.")
        if shipment.delivered_at is not None:
            raise ValueError("هذه الشحنة سُلّمت بالفعل — لا تسليم ثانٍ لنفس الشحنة.")
        if shipment.warehouse_id is None:
            raise ValueError("الشحنة بلا مخزن تحميل — استلمها أولًا.")

        entry_date = delivery_date or clock_today()
        delivered_total = Decimal("0")
        for line in shipment.lines.select_related("product").order_by("id"):
            available = _export_available_quantity(shipment, shipment.warehouse, line.product)
            if line.quantity > available:
                raise ValueError(
                    f"الكمية المطلوبة من «{line.product.name}» ({line.quantity}) أكبر من المتاح في المخزن "
                    f"({available}) — لا يُسلَّم ما لا نملكه."
                )
            cost = money(
                fifo_cost_for_quantity(
                    company=shipment.company,
                    branch=shipment.branch,
                    product=line.product,
                    quantity=line.quantity,
                    warehouse=shipment.warehouse,
                )
            )
            line.delivered_quantity = line.quantity
            line.delivered_cost_total = cost
            line.landed_unit_cost = (cost / line.quantity).quantize(UNIT4, rounding=ROUND_HALF_UP)
            line.save(update_fields=["delivered_quantity", "delivered_cost_total", "landed_unit_cost"])
            delivered_total += cost

        # تكاليف التصدير مصروف بيع وقت التسليم لا تكلفة مخزون: البضاعة
        # خرجت لعميل، والقيمة المضافة على المخزون تنتهي عند خروجه.
        export_costs = money(shipment.costs_total)
        entry = None
        if export_costs:
            export_account = linked_account(shipment.company, "export_cost_account")
            entry = post_journal(
                company=shipment.company,
                entry_date=entry_date,
                description=f"تكاليف تصدير شحنة {shipment.display_number}",
                lines=[
                    {"account": export_account, "debit": export_costs, "credit": Decimal("0")},
                    {
                        "account": get_account(shipment.company, ACCRUED_EXPENSE_CODE),
                        "debit": Decimal("0"),
                        "credit": export_costs,
                    },
                ],
                source_type="foreigntrade_export_delivery",
                source_id=str(shipment.pk),
                created_by=actor,
                branch=shipment.branch,
            )
        shipment.status = Shipment.Status.CLOSED
        shipment.delivered_at = timezone.now()
        shipment.delivered_by = actor if getattr(actor, "pk", None) else None
        shipment.delivery_journal_entry = entry
        if notes:
            shipment.notes = (shipment.notes + "\n" + notes).strip() if shipment.notes else notes
        shipment.save(
            update_fields=["status", "delivered_at", "delivered_by", "delivery_journal_entry", "notes", "updated_at"]
        )
        _log(
            actor,
            company,
            "post",
            "trade_shipment",
            shipment,
            f"تسليم شحنة تصدير {shipment.display_number}",
            {
                "event": "trade_export_shipment_delivered",
                "journal_entry": entry.pk if entry is not None else None,
                "delivered_cost": str(delivered_total),
                "export_costs": str(export_costs),
            },
        )
        return shipment


def create_export_invoice(
    shipment_id,
    *,
    company,
    lines=None,
    actor=None,
    invoice_date=None,
    branch_scope=None,
    notes="",
    discount_total=None,
) -> SalesInvoice:
    """فاتورة تصدير من شحنة مسلَّمة: إيراد بعملة الشحنة وسعر صرفها وذمة على العميل.

    السعر الافتراضي لكل بند هو سعر بند الشحنة (سعر البيع بالعملة الأجنبية)،
    والعملة وسعر الصرف يُؤخذان من الشحنة — لا إدخال مزدوج يفتح باب
    اختلاف سعر الفاتورة عن سعر الشحنة. ترحيل الفاتورة هو حركة الصرف:
    تكلفة المبيعات بالتكلفة الفعلية المثبتة عند التسليم.
    """
    shipment = _locked_shipment(shipment_id, company)
    _assert_export_direction(shipment, "فاتورة التصدير")
    if shipment.delivered_at is None:
        raise ValueError("لا فاتورة تصدير قبل تسليم الشحنة — سجّل التسليم أولًا.")
    if shipment.customer_id is None:
        raise ValueError("شحنة التصدير بلا عميل — الذمة لا تُفتح على لا أحد.")
    if lines is None:
        lines = [
            {
                "shipment_line": line.pk,
                "quantity": line.delivered_quantity or line.quantity,
                "unit_price": line.unit_price,
            }
            for line in shipment.lines.order_by("id")
        ]
    return create_invoice_from_shipment(
        shipment_id,
        company=company,
        lines=lines,
        actor=actor,
        customer=shipment.customer,
        invoice_date=invoice_date,
        branch_scope=branch_scope,
        notes=notes or f"فاتورة تصدير — شحنة {shipment.display_number}",
        discount_total=discount_total,
        currency=shipment.currency,
        exchange_rate=shipment.exchange_rate,
    )


# ============================================================ الاعتماد المستندي (بند ٣٦)


def _locked_letter_of_credit(lc_id, company) -> LetterOfCredit:
    lc = (
        LetterOfCredit.objects.select_for_update(of=("self",))
        .select_related("branch", "supplier", "shipment", "treasury_account", "currency")
        .filter(pk=lc_id)
        .first()
    )
    if lc is None:
        raise ValueError("الاعتماد المستندي غير موجود.")
    _require_company(company, lc, "الاعتماد المستندي")
    return lc


def _assert_bank_account(company, treasury_account, shipment_branch_id, label="حساب البنك"):
    from treasury.models import TreasuryAccount

    if treasury_account is None:
        raise ValueError(f"حدد {label} — الهامش والتصفية نقد حقيقي لا بند نصي.")
    if treasury_account.company_id != company.pk:
        raise ValueError(f"{label} لا ينتمي إلى هذه الشركة.")
    if not treasury_account.is_active:
        raise ValueError(f"{label} غير نشط.")
    if treasury_account.kind != TreasuryAccount.Kind.BANK:
        raise ValueError(f"{label} يجب أن يكون حساب بنك لا صندوق نقدية.")
    if shipment_branch_id is not None and treasury_account.branch_id is not None:
        if treasury_account.branch_id != shipment_branch_id:
            raise ValueError(f"{label} في فرع آخر — الحركة تُقيَّد على بنك فرع الشحنة.")


def _assert_bank_account_or_cash(company, treasury_account, branch_id):
    if treasury_account is None:
        raise ValueError("حدد حساب السداد — سداد بلا خزينة لا يحرّك نقدًا.")
    if treasury_account.company_id != company.pk:
        raise ValueError("حساب السداد لا ينتمي إلى هذه الشركة.")
    if not treasury_account.is_active:
        raise ValueError("حساب السداد غير نشط.")
    if branch_id is not None and treasury_account.branch_id is not None:
        if treasury_account.branch_id != branch_id:
            raise ValueError("حساب السداد في فرع آخر — السداد يُقيَّد على خزينة فرع الشحنة.")


def _treasury_payment_or_journal(
    *,
    company,
    treasury_account,
    amount,
    entry_date,
    description,
    counterpart_lines,
    actor,
    branch,
    source_type,
    source_id,
):
    """صرف من خزينة حقيقية، أو قيد مباشر إن كان المبلغ صفرًا (هامش يغطي كله)."""
    from treasury.models import TreasuryTransaction
    from treasury.services import post_treasury_transaction

    amount = money(amount)
    if amount > 0:
        txn = post_treasury_transaction(
            company=company,
            treasury_account=treasury_account,
            kind=TreasuryTransaction.Kind.PAYMENT,
            amount=amount,
            transaction_date=entry_date,
            description=description,
            counterpart_lines=counterpart_lines,
            created_by=actor,
            branch=branch,
            journal_source_type=source_type,
            journal_source_id=source_id,
        )
        return txn.journal_entry
    return post_journal(
        company=company,
        entry_date=entry_date,
        description=description,
        lines=counterpart_lines,
        source_type=source_type,
        source_id=source_id,
        created_by=actor,
        branch=branch,
    )


def open_letter_of_credit(
    lc_id,
    *,
    company,
    treasury_account,
    margin_amount,
    open_date=None,
    actor=None,
    branch_scope=None,
) -> LetterOfCredit:
    """فتح اعتماد: نقل الهامش من البنك إلى حساب الهامش بقيد حقيقي.

    الهامش نقد محجوز لدى البنك لصالح الاعتماد، فهو أصل (حساب الهامش من
    ربط الحسابات) لا مصروف؛ ويُقفل عند التصفية أو يُرد عند الإلغاء.
    """
    margin_amount = money(margin_amount)
    if margin_amount <= 0:
        raise ValueError("الهامش يجب أن يكون أكبر من صفر — فتح اعتماد بلا هامش بلا قيد.")
    with transaction.atomic():
        lc = _locked_letter_of_credit(lc_id, company)
        _require_branch_scope(branch_scope, lc, "الاعتماد المستندي")
        if lc.status != LetterOfCredit.Status.DRAFT:
            raise ValueError(f"لا فتح لاعتماد حالته {lc.get_status_display()} — الفتح للمسودة فقط.")
        if lc.branch_id is None:
            raise ValueError("الاعتماد يحتاج فرعًا قبل الفتح.")
        _assert_bank_account(company, treasury_account, lc.branch_id)
        margin_account = linked_account(company, "lc_margin_account")
        entry_date = assert_not_future(open_date or clock_today(), label="تاريخ فتح الاعتماد")
        entry = _treasury_payment_or_journal(
            company=company,
            treasury_account=treasury_account,
            amount=margin_amount,
            entry_date=entry_date,
            description=f"فتح اعتماد مستندي {lc.number} — هامش",
            counterpart_lines=[{"account": margin_account, "debit": margin_amount, "credit": Decimal("0")}],
            actor=actor,
            branch=lc.branch,
            source_type="trade_lc_margin",
            source_id=str(lc.pk),
        )
        lc.treasury_account = treasury_account
        lc.margin_amount = margin_amount
        lc.margin_used = Decimal("0")
        lc.status = LetterOfCredit.Status.OPEN
        lc.opened_at = timezone.now()
        lc.open_date = lc.open_date or entry_date
        lc.open_entry = entry
        lc.save(
            update_fields=[
                "treasury_account",
                "margin_amount",
                "margin_used",
                "status",
                "opened_at",
                "open_date",
                "open_entry",
                "updated_at",
            ]
        )
        _log(
            actor,
            company,
            "post",
            "trade_letter_of_credit",
            lc,
            f"فتح اعتماد مستندي {lc.number}",
            {
                "event": "trade_lc_opened",
                "margin_amount": str(margin_amount),
                "journal_entry": entry.pk,
                "bank": treasury_account.pk,
            },
        )
        return lc


def settle_letter_of_credit(
    lc_id,
    *,
    company,
    amount_fc,
    rate,
    settlement_date,
    actor=None,
    branch_scope=None,
    treasury_account=None,
    notes="",
    entry_date=None,
) -> ShipmentSupplierPayment:
    """تصفية اعتماد: سداد المورّد من الهامش ثم من البنك، مع فرق العملة المحقق.

    القيد: مدين ذمة المورّد (بقيمتها الدفترية) + فرق عملة محقق عند وجوده /
    دائن حساب الهامش بالجزء المحجوز + دائن البنك بالباقي. الاعتماد يُقفل
    (SETTLED) عند سداد كامل ذمة الشحنة.
    """
    amount_fc = Decimal(str(amount_fc))
    rate = Decimal(str(rate))
    settlement_date = assert_not_future(settlement_date, label="تاريخ تصفية الاعتماد")
    if amount_fc <= 0:
        raise ValueError("مبلغ التصفية يجب أن يكون أكبر من صفر.")
    if rate <= 0:
        raise ValueError("سعر الصرف عند التصفية يجب أن يكون أكبر من صفر.")
    with transaction.atomic():
        lc = _locked_letter_of_credit(lc_id, company)
        _require_branch_scope(branch_scope, lc, "الاعتماد المستندي")
        if lc.status not in {LetterOfCredit.Status.OPEN, LetterOfCredit.Status.AMENDED}:
            raise ValueError(f"لا تصفية لاعتماد حالته {lc.get_status_display()} — التصفية للاعتماد المفتوح.")
        # انتهاء الأجل: الاعتماد لا يُسحب بعده (٢٧ ديسمبر). السداد نفسه لا
        # يتوقف — يمرّ من مسار سداد المورّد العادي، فلا يُقفل على المحاسب
        # باب دفع مستحق قائم.
        if lc.expiry_date is not None and settlement_date > lc.expiry_date:
            raise ValueError(
                f"انتهاء أجل الاعتماد ({lc.expiry_date}) — لا تصفية بعده. "
                "سدّد المورّد من مسار السداد العادي أو مدّد الأجل أولًا."
            )
        shipment = lc.shipment
        if shipment is None:
            raise ValueError("الاعتماد غير مربوط بشحنة — لا ذمة مورّد تُقفل. اربط الاعتماد بالشحنة أولًا.")
        if shipment.direction != Shipment.Direction.IMPORT:
            raise ValueError("تصفية الاعتماد تسدد مورّد شحنة استيراد — شحنة التصدير مسارها البيع.")
        if not shipment_has_receipt(shipment):
            raise ValueError("لا سداد قبل استلام الشحنة — الذمة تُثبت عند الاستلام.")
        bank = treasury_account if treasury_account is not None else lc.treasury_account
        _assert_bank_account(company, bank, shipment.branch_id)
        carrying = shipment_supplier_carrying(shipment)
        if amount_fc > carrying["remaining_fc"]:
            raise ValueError(f"مبلغ التصفية ({amount_fc}) أكبر من المتبقي على المورد ({carrying['remaining_fc']}).")
        if amount_fc == carrying["remaining_fc"]:
            booked = carrying["carrying_base"]
            settled_original = carrying["remaining_original_base"]
        else:
            ratio = amount_fc / carrying["remaining_fc"]
            booked = money(carrying["carrying_base"] * ratio)
            settled_original = money(carrying["remaining_original_base"] * ratio)
        paid = money(amount_fc * rate)
        fx_difference = money(paid - booked)
        unrealized_portion = money(booked - settled_original)
        margin_portion = min(money(lc.margin_balance), paid)
        bank_portion = money(paid - margin_portion)
        margin_account = linked_account(company, "lc_margin_account")
        lines = []
        if booked > 0:
            lines.append({"account": supplier_control_account(company), "debit": booked, "credit": Decimal("0")})
        elif booked < 0:
            lines.append({"account": supplier_control_account(company), "debit": Decimal("0"), "credit": -booked})
        if fx_difference > 0:
            lines.append(
                {
                    "account": linked_account(company, "realized_fx_loss_account"),
                    "debit": fx_difference,
                    "credit": Decimal("0"),
                }
            )
        elif fx_difference < 0:
            lines.append(
                {
                    "account": linked_account(company, "realized_fx_gain_account"),
                    "debit": Decimal("0"),
                    "credit": -fx_difference,
                }
            )
        if margin_portion:
            lines.append({"account": margin_account, "debit": Decimal("0"), "credit": margin_portion})
        entry = _treasury_payment_or_journal(
            company=company,
            treasury_account=bank,
            amount=bank_portion,
            entry_date=entry_date or settlement_date,
            description=f"تصفية اعتماد مستندي {lc.number} — شحنة {shipment.display_number}",
            counterpart_lines=lines,
            actor=actor,
            branch=shipment.branch,
            source_type="trade_lc_settlement",
            source_id=str(lc.pk),
        )
        payment = ShipmentSupplierPayment.objects.create(
            shipment=shipment,
            letter_of_credit=lc,
            amount_fc=money(amount_fc),
            rate=rate,
            amount_base=paid,
            carrying_settled=booked,
            settled_base_original=settled_original,
            payment_date=settlement_date,
            treasury_account=bank,
            journal_entry=entry,
            notes=notes or "",
            created_by=actor if getattr(actor, "pk", None) else None,
        )
        if unrealized_portion:
            from currency.services import reclassify_settled_unrealized_fx

            reclassify_settled_unrealized_fx(
                company=company,
                unrealized=-unrealized_portion,
                entry_date=entry_date or settlement_date,
                settlement_entry=entry,
                user=actor,
                branch=shipment.branch,
                label=f"تصفية اعتماد {lc.number}",
            )
        lc.margin_used = money(lc.margin_used + margin_portion)
        remaining_after = money(carrying["remaining_fc"] - amount_fc)
        update_fields = ["margin_used", "updated_at"]
        if remaining_after <= 0:
            lc.status = LetterOfCredit.Status.SETTLED
            lc.settled_at = timezone.now()
            update_fields += ["status", "settled_at"]
        lc.save(update_fields=update_fields)
        _log(
            actor,
            company,
            "create",
            "trade_lc_settlement",
            payment,
            f"تصفية اعتماد {lc.number}",
            {
                "event": "trade_lc_settled",
                "amount_fc": str(money(amount_fc)),
                "paid": str(paid),
                "margin_used": str(margin_portion),
                "bank_paid": str(bank_portion),
                "journal_entry": entry.pk,
                "remaining_fc": str(remaining_after),
                "status": lc.status,
            },
        )
        return payment


def close_letter_of_credit(
    lc_id,
    *,
    company,
    actor=None,
    branch_scope=None,
    close_date=None,
    reason="",
) -> LetterOfCredit:
    """إلغاء/إقفال اعتماد: رد الهامش المتبقي إلى البنك وإغلاق الاعتماد.

    اعتماد مسودة يُلغى بلا قيد (لا نقد تحرّك)، واعتماد مفتوح يُرد هامشه
    المتبقي إلى بنكه بقيد قبض — بلا هذا الرد يبقى الهامش أصلًا معلّقًا
    للأبد في الميزانية.
    """
    from treasury.models import TreasuryTransaction
    from treasury.services import post_treasury_transaction

    close_date = assert_not_future(close_date or clock_today(), label="تاريخ إقفال الاعتماد")
    with transaction.atomic():
        lc = _locked_letter_of_credit(lc_id, company)
        _require_branch_scope(branch_scope, lc, "الاعتماد المستندي")
        if lc.status in {LetterOfCredit.Status.CANCELLED, LetterOfCredit.Status.SETTLED}:
            raise ValueError(f"الاعتماد حالته {lc.get_status_display()} — لا إلغاء.")
        entry = None
        refund = money(lc.margin_balance)
        if refund > 0:
            _assert_bank_account(company, lc.treasury_account, lc.branch_id)
            margin_account = linked_account(company, "lc_margin_account")
            txn = post_treasury_transaction(
                company=company,
                treasury_account=lc.treasury_account,
                kind=TreasuryTransaction.Kind.RECEIPT,
                amount=refund,
                transaction_date=close_date or clock_today(),
                description=f"رد هامش اعتماد مستندي {lc.number}",
                counterpart_lines=[{"account": margin_account, "debit": Decimal("0"), "credit": refund}],
                created_by=actor,
                branch=lc.branch,
                journal_source_type="trade_lc_margin_refund",
                journal_source_id=str(lc.pk),
            )
            entry = txn.journal_entry
        lc.status = LetterOfCredit.Status.CANCELLED
        lc.closed_at = timezone.now()
        lc.close_entry = entry
        if reason:
            lc.notes = (lc.notes + "\n" + reason).strip() if lc.notes else reason
        lc.save(update_fields=["status", "closed_at", "close_entry", "notes", "updated_at"])
        _log(
            actor,
            company,
            "update",
            "trade_letter_of_credit",
            lc,
            f"إلغاء اعتماد {lc.number}",
            {"event": "trade_lc_closed", "margin_refunded": str(refund), "journal_entry": entry.pk if entry else None},
        )
        return lc


# ================================================== سداد مستحقات التكاليف 2120 (بند ٤٠)


def shipment_accrued_total(shipment: Shipment) -> Decimal:
    """ما استحق فعلًا على 2120 من هذه الشحنة.

    = بنود التكلفة المرحّلة عند الاستلام + الرسم غير المدفوع من البيان +
    الضريبة غير المدفوعة من البيان (المدفوع منها خُصم وقت اعتماد البيان).
    """
    total = money(shipment.costs_total)
    # ب42: شحنة استُلم جزء منها استحق عليها نصيب المستلم من التكاليف فقط —
    # قيد الاستلام الجزئي قيّد ذلك النصيب على 2120، والمستحق الكامل كان
    # يفتح ذمة أكبر من المرحّل ويسمح بسداد لم يُثبت له مقابل.
    received_share = shipment_received_share(shipment)
    if received_share < 1:
        total = money(total * received_share)
    declaration = getattr(shipment, "customs_declaration", None)
    if declaration is not None and declaration.status == CustomsDeclaration.Status.POSTED:
        total += money(declaration.duty_amount - declaration.paid_duty)
        total += money(declaration.vat_amount - declaration.paid_vat)
    return money(total)


def shipment_accrued_settled(shipment: Shipment) -> Decimal:
    return money(sum((row.amount for row in shipment.accrued_settlements.all()), Decimal("0")))


def shipment_accrued_outstanding(shipment: Shipment) -> Decimal:
    return money(shipment_accrued_total(shipment) - shipment_accrued_settled(shipment))


def settle_accrued_costs(
    *,
    company,
    treasury_account,
    amount,
    settlement_date,
    shipment=None,
    customs_declaration=None,
    supplier=None,
    cost_kind="",
    notes="",
    actor=None,
    branch_scope=None,
    entry_date=None,
) -> AccruedCostSettlement:
    """مستند سداد مستحقات التكاليف (2120) من خزينة حقيقية.

    استلام الشحنة يقيّد تكاليف الشحن والجمارك على 2120، وكان الرصيد يبقى
    بلا مستند يقفله: لا نقد خرج ولا سداد أُثبت. هذا المستند يصرف من خزينة
    حقيقية (حركة خزينة + قيد) مدينًا 2120 ودائنًا الخزينة، مربوطًا بالشحنة
    و/أو البيان الجمركي و/أو شركة الشحن المسدَّد لها.
    """
    amount = money(amount)
    settlement_date = assert_not_future(settlement_date, label="تاريخ سداد المستحقات")
    if amount <= 0:
        raise ValueError("مبلغ السداد يجب أن يكون أكبر من صفر.")
    if shipment is None and customs_declaration is None and supplier is None:
        raise ValueError("اربط السداد بشحنة أو بيان جمركي أو شركة شحن — سداد بلا مستند لا يُقفل 2120.")
    with transaction.atomic():
        if shipment is not None:
            shipment = _locked_shipment(shipment.pk, company)
            _require_branch_scope(branch_scope, shipment, "الشحنة")
        if customs_declaration is not None:
            declaration = (
                CustomsDeclaration.objects.select_related("shipment").filter(pk=customs_declaration.pk).first()
            )
            if declaration is None:
                raise ValueError("البيان الجمركي غير موجود.")
            _require_company(company, declaration.shipment, "الشحنة")
            _require_branch_scope(branch_scope, declaration.shipment, "الشحنة")
            if declaration.status != CustomsDeclaration.Status.POSTED:
                raise ValueError("البيان الجمركي غير معتمد — لا سداد على بيان مسودة.")
            if shipment is not None and declaration.shipment_id != shipment.pk:
                raise ValueError("البيان الجمركي لا يخص هذه الشحنة.")
            if shipment is None:
                shipment = declaration.shipment
            customs_declaration = declaration
        if supplier is not None and supplier.company_id != company.pk:
            raise ValueError("شركة الشحن لا تنتمي إلى هذه الشركة.")
        branch = shipment.branch if shipment is not None else None
        _assert_bank_account_or_cash(company, treasury_account, branch.pk if branch else None)
        if shipment is not None:
            if not shipment_has_receipt(shipment):
                raise ValueError("لا سداد لتكاليف شحنة لم تُستلم — التكلفة تُستحق عند الاستلام.")
            outstanding = shipment_accrued_outstanding(shipment)
            if amount > outstanding:
                raise ValueError(f"مبلغ السداد ({amount}) أكبر من المستحق على 2120 لهذه الشحنة ({outstanding}).")
        entry = _treasury_payment_or_journal(
            company=company,
            treasury_account=treasury_account,
            amount=amount,
            entry_date=entry_date or settlement_date,
            description=(
                f"سداد مستحقات تكاليف — شحنة {shipment.display_number}"
                if shipment is not None
                else "سداد مستحقات تكاليف"
            ),
            counterpart_lines=[
                {"account": get_account(company, ACCRUED_EXPENSE_CODE), "debit": amount, "credit": Decimal("0")}
            ],
            actor=actor,
            branch=branch,
            source_type="trade_accrued_settlement",
            source_id=str(shipment.pk) if shipment is not None else "",
        )
        settlement = AccruedCostSettlement.objects.create(
            company=company,
            branch=branch,
            settlement_date=settlement_date,
            amount=amount,
            treasury_account=treasury_account,
            shipment=shipment,
            customs_declaration=customs_declaration,
            supplier=supplier,
            cost_kind=cost_kind or "",
            notes=notes or "",
            journal_entry=entry,
            created_by=actor if getattr(actor, "pk", None) else None,
        )
        assign_number(settlement, "trade_accrued_settlement", "ACS")
        settlement.save(update_fields=["number"])
        _log(
            actor,
            company,
            "post",
            "trade_accrued_settlement",
            settlement,
            f"سداد مستحقات تكاليف {settlement.display_number}",
            {
                "event": "trade_accrued_settled",
                "amount": str(amount),
                "shipment": shipment.pk if shipment is not None else None,
                "customs_declaration": customs_declaration.pk if customs_declaration is not None else None,
                "supplier": supplier.pk if supplier is not None else None,
                "treasury": treasury_account.pk,
                "journal_entry": entry.pk,
            },
        )
        return settlement
