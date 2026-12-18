"""خدمات المخازن ومواقع التخزين — حزمة النواقص العشرة (البند 4).

- المخزن الافتراضي: يُنشأ عند الحاجة (كود MAIN) ويُحلّ محل المخزن
  المفقود في كل مسارات المخزون — فالبيانات القديمة تستمر بلا تغيير.
- رصيد الموقع: مشتق من سجل حركات المخزون (StockMovement) الموسوم
  بالمخزن/الموقع — لا جدول رصيد ثانٍ، فلا مسار مخزون موازٍ.
- التحويل بين المخازن يمر عبر محرك التكلفة نفسه (retail.costing)
  داخل معاملة ذرية واحدة.
"""

import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django.db import transaction
from django.db.models import Sum

from retail.costing import resolve_cost_method, transfer_stock

from audit.services import log_action, log_model_change
from core.numbering import assert_not_before_last_numbered, assign_number, display_number

from .models import StorageLocation, Warehouse, WarehouseTransfer

CENT = Decimal("0.01")
DEFAULT_CODE = "MAIN"
DEFAULT_NAME = "المخزن الرئيسي"


def get_default_warehouse(company, branch):
    """المخزن الافتراضي النشط للفرع — أو None إن لم يُنشأ بعد."""
    return Warehouse.objects.filter(
        company=company,
        branch=branch,
        is_default=True,
        is_active=True,
    ).first()


def ensure_default_warehouse(company, branch):
    """إنشاء/إرجاع المخزن الافتراضي للفرع (كود MAIN).

    يُستدعى عند أول حركة مخزون بلا مخزن محدد، وعند ترحيل البيانات
    القديمة — فلا فرع بلا مخزن افتراضي بعد أول استخدام للمخزون.
    """
    existing = get_default_warehouse(company, branch)
    if existing is not None:
        return existing
    warehouse, _ = Warehouse.objects.get_or_create(
        company=company,
        branch=branch,
        code=DEFAULT_CODE,
        defaults={"name": DEFAULT_NAME, "is_default": True, "is_active": True},
    )
    if not warehouse.is_default:
        set_default_warehouse(warehouse)
    else:
        _adopt_legacy_stock(company, branch, warehouse)
    return warehouse


def resolve_warehouse(company, branch, warehouse=None):
    """حلّ المخزن لمسار مخزون: المحدد، وإلا الافتراضي، وإلا None.

    None تعني «لا مخزن بعد» (فرع لم يُنشأ مخزنه الافتراضي ولم تُحدد
    له حركة مخزون) — محرك التكلفة يعاملها كالصف القديم بلا مخزن،
    فيبقى سلوك البيانات والاختبارات القديمة كما هو.
    """
    if warehouse is None:
        default = get_default_warehouse(company, branch)
        if default is not None:
            return default
        active = list(
            Warehouse.objects.filter(company=company, branch=branch, is_active=True, is_transit=False).order_by("pk")[
                :2
            ]
        )
        if len(active) == 1:
            return active[0]
        if len(active) > 1:
            raise ValueError("لا يوجد مخزن افتراضي لهذا الفرع — حدّد مخزنًا افتراضيًا أو حدّد المخزن على المستند.")
        return None
    if isinstance(warehouse, int):
        warehouse = Warehouse.objects.filter(pk=warehouse, company=company).first()
        if warehouse is None:
            raise ValueError("المخزن غير موجود في هذه الشركة.")
    if warehouse.branch_id != branch.pk:
        raise ValueError(f"المخزن {warehouse.code} لا ينتمي إلى الفرع {branch.name}.")
    if not warehouse.is_active:
        raise ValueError(f"المخزن {warehouse.code} غير نشط.")
    return warehouse


def product_availability(*, company, product):
    """كمية صنف في كل مخازن الشركة النشطة — كمية فقط.

    تُستخدم لاختيار وجهة تحويل أو طلب مخزون من فرع آخر: مستخدم محدود
    بفرع يرى كميات مخازن الفروع الأخرى، ولا يُعاد أي رقم مالي — لا تكلفة
    وحدة ولا متوسط تكلفة ولا قيمة مخزون (تلك تبقى في مسار أرصدة المخزن
    المحصور في الفرع).
    """
    from retail.models import Stock

    totals = {
        row["warehouse_id"]: row["total"]
        for row in Stock.objects.filter(company=company, product=product, warehouse__isnull=False)
        .values("warehouse_id")
        .annotate(total=Sum("quantity"))
    }
    rows = []
    for warehouse in (
        Warehouse.objects.filter(company=company, is_active=True)
        .select_related("branch")
        .order_by("branch__name", "name")
    ):
        rows.append(
            {
                "warehouse_id": warehouse.pk,
                "warehouse_code": warehouse.code,
                "warehouse_name": warehouse.name,
                "branch": warehouse.branch_id,
                "branch_name": warehouse.branch.name,
                "quantity": str(totals.get(warehouse.pk) or Decimal("0")),
            }
        )
    return rows


def _log_legacy_adoption(*, company, branch, stock, source_stock, product, warehouse, quantity, unit_cost, details):
    """أثر تبنّي رصيد قديم: حركتا خروج من «بلا مخزن» ودخول للمخزن + حدث تدقيق.

    تعديل الكمية أو حذف الصف بلا أثر يترك سجل الحركات لا يفسر فرق
    الرصيد — فالحركتان تُسجّلان بمصدر الصف القديم (source_id) فيمكن
    تتبعهما معًا، والحدث يُنسب للصف الباقي (object_id) ويوثّق ماذا تغيّر.
    """
    from retail.models import StockMovement

    # حركة واحدة: دخول الكمية للمخزن الافتراضي من رصيد قديم بلا مخزن.
    # لا حركة خروج بمخزن NULL: قاعدة المخزون أن كل الحركات القديمة
    # تُنسب للمخزن الافتراضي، وحركة بمخزن فارغ تبقى معلّقة بلا مخزن.
    # مصدر الصف القديم في source_id والتفاصيل، والحدث التدقيقي يوثّق
    # من أين جاءت الكمية.
    StockMovement.objects.create(
        company=company,
        branch=branch,
        warehouse=warehouse,
        product=product,
        kind=StockMovement.Kind.TRANSFER_IN,
        quantity=quantity,
        unit_cost=unit_cost,
        source_type="legacy_adoption",
        source_id=f"legacy-stock-{source_stock.pk}",
    )
    log_action(
        user=None,
        company=company,
        # "update" ضمن إجراءات السجل، ونوع التغيير (adopt/merge) في التفاصيل.
        action="update",
        resource_type="stock",
        object_id=stock.pk,
        branch=branch,
        label=f"{product.name} — تبنّي رصيد قديم"[:120],
        details=details,
    )


def _adopt_legacy_stock(company, branch, warehouse):
    """نقل صفوف المخزون القديمة بلا مخزن (NULL) إلى هذا المخزن الافتراضي.

    تُستدعى عند تعيين مخزن افتراضيًا: الأرصدة والطبقات والحركات
    القديمة بلا مخزن تصبح في المخزن الافتراضي، فلا يبقى رصيد
    «بلا مخزن» بعد وجود افتراضي — ويبقى إجمالي الفرع كما هو.

    كل صف يُنقل أو يُدمج يُسجّل له حركتا خروج/دخول وحدث تدقيق: لا
    تعديل كمية ولا حذف صف بلا أثر في سجل الحركات وسجل التدقيق.
    """
    from retail.models import Stock, StockCostLayer, StockMovement

    for legacy in Stock.objects.filter(company=company, branch=branch, warehouse__isnull=True):
        target = Stock.objects.filter(
            company=company, branch=branch, warehouse=warehouse, product=legacy.product
        ).first()
        if target is None:
            # الصف نفسه ينتقل للمخزن الافتراضي — بلا تغيير كمية.
            before_quantity = legacy.quantity
            legacy.warehouse = warehouse
            legacy.save(update_fields=["warehouse"])
            _log_legacy_adoption(
                company=company,
                branch=branch,
                stock=legacy,
                source_stock=legacy,
                product=legacy.product,
                warehouse=warehouse,
                quantity=before_quantity,
                unit_cost=legacy.average_cost,
                details={
                    "action": "adopt",
                    "product": legacy.product_id,
                    "warehouse": warehouse.pk,
                    "from_warehouse": None,
                    "quantity": str(before_quantity),
                    "average_cost": str(legacy.average_cost),
                },
            )
            continue
        before_quantity = legacy.quantity
        before_average = target.average_cost
        total_qty = target.quantity + legacy.quantity
        if total_qty > 0:
            target.average_cost = (
                (target.quantity * target.average_cost + legacy.quantity * legacy.average_cost) / total_qty
            ).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        target.quantity = total_qty
        # علامة «المتوسط مهيأ» تنتقل مع الدمج: صفر مهيأ (مخزون خُفّض إلى
        # الصفر) ليس «غير مهيأ» — بلا نقلها يعود _avg_unit_cost() لسعر
        # الشراء بدل الصفر فتُقرأ تكلفة مخزون غير صحيحة. نفس أسلوب مسار
        # الدمج في هجرة 0028: any(row.average_cost_initialized ...).
        target.average_cost_initialized = target.average_cost_initialized or legacy.average_cost_initialized
        target.save(update_fields=["quantity", "average_cost", "average_cost_initialized"])
        _log_legacy_adoption(
            company=company,
            branch=branch,
            stock=target,
            source_stock=legacy,
            product=legacy.product,
            warehouse=warehouse,
            quantity=before_quantity,
            unit_cost=legacy.average_cost,
            details={
                "action": "merge",
                "product": legacy.product_id,
                "warehouse": warehouse.pk,
                "merged_ids": [legacy.pk],
                "moved_quantity": str(before_quantity),
                "quantity_before": str(target.quantity - legacy.quantity),
                "quantity_after": str(total_qty),
                "average_cost_before": str(before_average),
                "average_cost_after": str(target.average_cost),
            },
        )
        legacy.delete()
    StockCostLayer.objects.filter(
        company=company,
        branch=branch,
        warehouse__isnull=True,
    ).update(warehouse=warehouse)
    # الحركات القديمة بلا مخزن تنتقل للمخزن الافتراضي — عدا حركات
    # التبنّي نفسها: خروجها من «بلا مخزن» هو معناها.
    StockMovement.objects.filter(
        company=company,
        branch=branch,
        warehouse__isnull=True,
    ).exclude(source_type="legacy_adoption").update(warehouse=warehouse)


def set_default_warehouse(warehouse: Warehouse) -> Warehouse:
    """تعيين مخزن افتراضيًا للفرع (يلغي افتراضية غيره)."""
    with transaction.atomic():
        Warehouse.objects.filter(
            branch=warehouse.branch,
            is_default=True,
        ).exclude(pk=warehouse.pk).update(is_default=False)
        warehouse.is_default = True
        warehouse.save(update_fields=["is_default"])
        _adopt_legacy_stock(warehouse.company, warehouse.branch, warehouse)
    return warehouse


def create_location(*, company, warehouse, code, name, kind="SHELF", parent=None, user=None):
    """إنشاء موقع تخزين — شركة الموقع = شركة المخزن، والأب في نفس المخزن."""
    if warehouse.company_id != company.pk:
        raise ValueError("المخزن ينتمي إلى شركة أخرى.")
    if parent is not None and parent.company_id != company.pk:
        raise ValueError("الموقع الأب ينتمي إلى شركة أخرى.")
    if parent is not None and parent.warehouse_id != warehouse.pk:
        raise ValueError("الموقع الأب ينتمي إلى مخزن آخر.")
    location = StorageLocation.objects.create(
        company=company,
        warehouse=warehouse,
        parent=parent,
        code=code,
        name=name,
        kind=kind,
    )
    log_action(
        user=user,
        company=company,
        action="create",
        resource_type="storage_location",
        object_id=location.pk,
        # فرع الموقع = فرع مخزنه (StorageLocation.audit_branch_field).
        document=location,
        label=f"{warehouse.name} — {location.code}",
        details={
            "warehouse": warehouse.pk,
            "code": location.code,
            "name": location.name,
            "kind": location.kind,
            "parent": location.parent_id,
        },
    )
    return location


def location_balance(*, company, warehouse, location, product) -> Decimal:
    """رصيد منتج في موقع محدد — مجموع حركاته الموسومة بذلك الموقع.

    الحركات بلا موقع (القديمة أو غير المحددة) لا تُحتسب هنا؛ رصيد
    المخزن الكلي من جدول Stock (مصدر الأرصدة)، ورصيد المواقع تفصيل
    منه — فمجموع مواقع المخزن قد يقل عن رصيده إن وُجدت حركات بلا موقع.
    """
    from retail.models import StockMovement

    total = StockMovement.objects.filter(
        company=company,
        warehouse=warehouse,
        location=location,
        product=product,
    ).aggregate(total=Sum("quantity"))["total"]
    return total or Decimal("0")


def warehouse_stock_summary(*, company, warehouse):
    """أرصدة مخزن: منتج + كمية + متوسط تكلفة + قيمة (من محرك التكلفة)."""
    from retail.costing import stock_value
    from retail.models import Stock

    rows = []
    for stock in (
        Stock.objects.filter(
            company=company,
            warehouse=warehouse,
        )
        .select_related("product")
        .order_by("product__name")
    ):
        rows.append(
            {
                "product_id": stock.product_id,
                "product_name": stock.product.name,
                "product_sku": stock.product.sku,
                "warehouse_id": warehouse.pk,
                "warehouse_code": warehouse.code,
                "quantity": str(stock.quantity),
                "average_cost": str(stock.average_cost),
                "value": str(stock_value(company, warehouse.branch, stock.product, warehouse=warehouse)),
            }
        )
    return rows


def _add_batch_quantity(batch, quantity, unit_cost):
    """إضافة كمية لتشغيلة وجهة مع حمل تكلفة تشغيلة المصدر (مرجحة)."""
    quantity = Decimal(str(quantity))
    unit_cost = Decimal(str(unit_cost or "0"))
    new_quantity = batch.quantity + quantity
    if unit_cost > 0 and new_quantity > 0:
        batch.unit_cost = ((batch.quantity * batch.unit_cost + quantity * unit_cost) / new_quantity).quantize(
            Decimal("0.0001")
        )
    batch.quantity = new_quantity
    batch.save(update_fields=["quantity", "unit_cost"])


def _batch_in_branch(*, company, branch, product, batch):
    """تشغيلة الفرع المقابلة لنفس رقم التشغيلة — أو رفض صريح.

    التحويل بين فرعين ينقل الكمية إلى تشغيلة مستقلة في فرع الوجهة
    (معرّف مختلف، نفس الرقم). فبند يحمل تشغيلة فرع آخر لا تُستهلك
    طبقاتها: تُحلّ تشغيلة الفرع نفسه برقم التشغيلة، وإن لم توجد فالكمية
    غير موجودة في هذا الفرع فعلًا.
    """
    from retail.models import ProductBatch

    counterpart = (
        ProductBatch.objects.filter(
            company=company,
            branch=branch,
            product=product,
            batch_number=batch.batch_number,
        )
        .order_by("id")
        .first()
    )
    if counterpart is None:
        raise ValueError(
            f"التشغيلة {batch.batch_number} من {product.name} غير موجودة في فرع مخزن المصدر — "
            "لا يمكن تحريك كمية من تشغيلة تخص فرعًا آخر."
        )
    return counterpart


def _reversal_unit_cost(*, transfer, line, reversal_source, reversal_line_costs, reversal_variance):
    """تكلفة وحدة بند التحويل العكسي.

    - AVG/STD: القيمة المحفوظة في مستند التحويل الأصلي (لا متوسط الوجهة
      الحالي بعد استلامات لاحقة).
    - FIFO: لا تدخّل إلا لو كان التحويل الأصلي رحّل فرق تكلفة على 5100؛
      حينها تُقيَّم الكمية الراجعة بقيمتها الدفترية (قيمة المستند − الفرق)
      فيُقيَّد الفرق المعاكس تلقائيًا في 5100، وتعود الطبقات و1200
      متطابقين كما كانا قبل التحويل.
    """

    if reversal_source is None:
        return None
    saved_cost = reversal_line_costs.get((line.product_id, line.batch_id))
    if saved_cost is None:
        return None
    if resolve_cost_method(transfer.company, line.product) != "FIFO":
        return saved_cost
    variance = reversal_variance.get(line.product_id, Decimal("0"))
    if variance == 0 or not line.quantity:
        return None
    return ((Decimal(str(saved_cost)) * line.quantity) - variance) / line.quantity


@transaction.atomic
def post_warehouse_transfer(transfer: WarehouseTransfer, *, created_by=None) -> WarehouseTransfer:
    """ترحيل تحويل مخازن: نقل الكمية والتكلفة بين المخزنين.

    - مخزنان في نفس الفرع: إجمالي الفرع لا يتغير؛ الطبقات والأرصدة
      تنتقل من مخزن لآخر، والتشغيلات/السيريالات (على مستوى الفرع)
      لا تتغير.
    - مخزنان في فرعين مختلفين: كتحويل الفرع القائم — مع نقل
      التشغيلة/السيريال إلى فرع الوجهة.
    """
    # قفل صف التحويل قبل فحص الحالة: طلب ثانٍ متزامن يرى الحالة
    # بعد الأول فيُرفض بدل نقل الكمية مرتين.
    locked = WarehouseTransfer.objects.select_for_update().get(pk=transfer.pk)
    transfer.__dict__.update(locked.__dict__)
    transfer._state.fields_cache.clear()
    if transfer.status != WarehouseTransfer.Status.DRAFT:
        raise ValueError("لا يمكن ترحيل تحويل ليس مسودة.")
    if transfer.from_warehouse_id == transfer.to_warehouse_id:
        raise ValueError("مخزن المصدر والوجهة هما نفس المخزن.")
    # المخزن العابر مخصص للبضاعة في الطريق بين مخزنين (تحويل شحن/استلام)؛
    # تحويل مخازن إليه أو منه يحبس الكمية في العابر بلا مسار استلام.
    if transfer.from_warehouse.is_transit or transfer.to_warehouse.is_transit:
        raise ValueError(
            "المخزن العابر مخصص للبضاعة في الطريق — لا يُستخدم مصدرًا ولا وجهة في تحويل المخازن. "
            "استخدم مسار الشحن والاستلام بين المخازن."
        )
    # المخزن العابر مخصص للبضاعة في الطريق بين مخزنين (تحويل شحن/استلام)؛
    # تحويل مخازن إليه أو منه يحبس الكمية في العابر بلا مسار استلام.
    if transfer.from_warehouse.is_transit or transfer.to_warehouse.is_transit:
        raise ValueError(
            "المخزن العابر مخصص للبضاعة في الطريق — لا يُستخدم مصدرًا ولا وجهة في تحويل المخازن. "
            "استخدم مسار الشحن والاستلام بين المخازن."
        )
    if transfer.from_warehouse.branch_id != transfer.branch_id:
        raise ValueError("مخزن المصدر لا ينتمي إلى فرع التحويل.")
    lines = list(transfer.lines.select_related("product").all())
    if not lines:
        raise ValueError("التحويل بلا بنود.")
    for line in lines:
        if line.product.company_id != transfer.company_id:
            raise ValueError(f"المنتج {line.product.name} لا ينتمي إلى شركة التحويل.")
    # الترقيم والتحقق من التاريخ قبل تحريك أي كمية: مسودة بتاريخ أقدم
    # من آخر تحويل مرحّل تُرفض قبل أن تلمس المخزون.
    assert_not_before_last_numbered(
        transfer.company,
        WarehouseTransfer,
        "transfer_date",
        transfer.transfer_date,
        label="تحويل مخازن",
        exclude_pk=transfer.pk,
    )
    assign_number(transfer, "warehouse_transfer_counter", "WT")
    transfer.save(update_fields=["number"])
    cross_branch = transfer.to_warehouse.branch_id != transfer.from_warehouse.branch_id
    from retail.models import Product
    from retail.tracking import (
        consume_batch,
        consume_batch_fifo,
        get_or_create_batch,
        move_serials,
    )

    total_all = Decimal("0")
    reversal_source = None
    reversal_line_costs = {}
    reversal_variance = {}
    if transfer.reverses_id:
        # تحويل عكسي: الكمية تعود من طبقات التحويل الأصلي نفسها
        # (source_type/source_id) لا من أقدم طبقة في مخزن الوجهة —
        # فرق التكلفة بين 700 (طبقة قديمة في الوجهة) و400 (المنقول)
        # لا يُحمَّل على غير مستنده.
        reversal_source = ("warehouse_transfer", transfer.reverses.number)
        # تكلفة كل بند كما حُفظت في مستند التحويل الأصلي — أساس عكس
        # أصناف المتوسط/المعياري بدل متوسط الوجهة الحالي. المفتاح
        # (الصنف، التشغيلة) لا الصنف وحده: بندان لنفس الصنف بتشغيلتين
        # مختلفتين كانا يأخذان آخر تكلفة.
        reversal_line_costs = {(row.product_id, row.batch_id): row.unit_cost for row in transfer.reverses.lines.all()}
    # فروق التكلفة التي رحّلتها حركة التحويل الأصلي على 5100 (لكل صنف):
    # العكس يقيّم الكمية الراجعة بقيمتها الدفترية الأصلية = قيمة المستند
    # ناقص الفرق، فيُقيَّد الفرق المعاكس تلقائيًا في 5100 ويطابق 1200
    # قيمة الطبقات بدل أن يبقى المخزون أعلى من الأصل بفرق غير معكوس.
    if transfer.reverses_id:
        from accounting.models import JournalEntry

        prefix = f"warehouse_transfer:{transfer.reverses.number}:"
        for entry in JournalEntry.objects.filter(
            company=transfer.company, source_type="stock_cost_variance", source_id__startswith=prefix
        ):
            try:
                product_id = int(entry.source_id.rsplit(":", 1)[-1])
            except (TypeError, ValueError):
                continue
            net = sum(
                (line.credit - line.debit for line in entry.lines.filter(account__code="5100")),
                Decimal("0"),
            )
            reversal_variance[product_id] = reversal_variance.get(product_id, Decimal("0")) + net

    for line in lines:
        # تشغيلة البند: طبقات التحويل تُستهلك من طبقات التشغيلة نفسها
        # (تكلفتها لا أقدم طبقة في المخزن) وتُوسم طبقات الوجهة بها.
        batch_arg = None
        dest_batch = None
        if line.product.tracking_mode == Product.TrackingMode.BATCH and line.batch_id:
            batch_arg = line.batch
            if cross_branch:
                # تشغيلة الفرع المستلم نسخة أخرى (معرّف مختلف) عن تشغيلة
                # فرع المصدر ولو حملت رقم التشغيلة نفسه. بند عكسي بُني من
                # تشغيلة الأصل لازم يستهلك تشغيلة فرع المصدر المقابلة —
                # وإلا فُتّش عن طبقات في تشغيلة لا تخص الفرع فرُفض العكس
                # بـ«عدم كفاية طبقات تكلفة التشغيلة» رغم وجود الكمية.
                if batch_arg.branch_id != transfer.from_warehouse.branch_id:
                    batch_arg = _batch_in_branch(
                        company=transfer.company,
                        branch=transfer.from_warehouse.branch,
                        product=line.product,
                        batch=batch_arg,
                    )
                dest_batch = get_or_create_batch(
                    company=transfer.company,
                    branch=transfer.to_warehouse.branch,
                    product=line.product,
                    batch_number=batch_arg.batch_number,
                    expiry_date=batch_arg.expiry_date,
                )
            else:
                dest_batch = line.batch
        # تواريخ طبقات المصدر التي سيستهلكها هذا البند (FIFO) تُحفظ على
        # البند ليُرجعها العكس إلى مخزن المصدر بتاريخها الأصلي (M-092).
        layer_plan = [] if reversal_source else _source_layer_plan(transfer, line, batch_arg)
        total = transfer_stock(
            company=transfer.company,
            from_branch=transfer.from_warehouse.branch,
            to_branch=transfer.to_warehouse.branch,
            product=line.product,
            quantity=line.quantity,
            from_warehouse=transfer.from_warehouse,
            to_warehouse=transfer.to_warehouse,
            source_type="warehouse_transfer",
            source_id=transfer.number,
            created_by=created_by,
            batch=batch_arg,
            to_batch=dest_batch,
            from_source_type=(reversal_source[0] if reversal_source else None),
            from_source_id=(reversal_source[1] if reversal_source else None),
            strict_layers=reversal_source is not None,
            unit_cost_override=_reversal_unit_cost(
                transfer=transfer,
                line=line,
                reversal_source=reversal_source,
                reversal_line_costs=reversal_line_costs,
                reversal_variance=reversal_variance,
            ),
            entry_date=transfer.transfer_date,
        )
        if cross_branch:
            tracking = line.product.tracking_mode
            if tracking == Product.TrackingMode.BATCH:
                if line.batch_id:
                    # batch_arg: تشغيلة فرع المصدر فعلًا (قد تكون المقابلة
                    # لتشغيلة البند عند تحويل عكسي بين فرعين).
                    consume_batch(
                        batch_arg,
                        line.quantity,
                        product=line.product,
                        branch=transfer.from_warehouse.branch,
                        company=transfer.company,
                    )
                    _add_batch_quantity(dest_batch, line.quantity, batch_arg.unit_cost)
                else:
                    consumed = consume_batch_fifo(
                        company=transfer.company,
                        branch=transfer.from_warehouse.branch,
                        product=line.product,
                        quantity=line.quantity,
                    )
                    for batch, qty in consumed:
                        dest = get_or_create_batch(
                            company=transfer.company,
                            branch=transfer.to_warehouse.branch,
                            product=line.product,
                            batch_number=batch.batch_number,
                            expiry_date=batch.expiry_date,
                        )
                        _add_batch_quantity(dest, qty, batch.unit_cost)
            elif tracking == Product.TrackingMode.SERIAL:
                # عدد السيريال لازم يساوي كمية البند: المسلسل يحرسه، لكن
                # المسار الخدمي المباشر (استدعاء post_warehouse_transfer)
                # كان يمرّر أي عدد فينقل سيريالات أكثر أو أقل من الكمية
                # الدفترية. الفحص هنا يغلق المسارين (بند محتمل في مراجعة ١٦/١٢).
                serials = [str(number).strip() for number in (line.serial_numbers or []) if str(number).strip()]
                if len(set(serials)) != len(serials) or Decimal(len(serials)) != Decimal(str(line.quantity)):
                    raise ValueError(
                        f"عدد السيريال ({len(serials)}) لا يساوي كمية البند ({line.quantity}) "
                        f"من {line.product.name} — صحّح العدد أو الكمية قبل الترحيل."
                    )
                move_serials(
                    to_branch=transfer.to_warehouse.branch,
                    from_branch=transfer.from_warehouse.branch,
                    serial_numbers=serials,
                    company=transfer.company,
                    product=line.product,
                )
        line.unit_cost = (
            (total / line.quantity).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
            if line.quantity
            else Decimal("0")
        )
        if layer_plan:
            line.source_layer_dates = layer_plan
            line.save(update_fields=["unit_cost", "source_layer_dates"])
        else:
            line.save(update_fields=["unit_cost"])
        total_all += total
    if cross_branch and total_all > 0:
        from accounting.services import get_account, get_or_create_account, post_journal

        account = get_account(transfer.company, "1200")
        # جاري بين الفروع (1900): بلا هذا الحساب كان الفرع المرسل يفقد
        # أصلًا بلا مقابل (ميزانيته غير متوازنة) والمستلم يكتسب أصلًا
        # بلا مقابل — نفس قيد تحويل المخزون بين الفرعين (A10).
        clearing = get_or_create_account(transfer.company, "1900")
        amount = total_all.quantize(CENT, rounding=ROUND_HALF_UP)
        post_journal(
            company=transfer.company,
            entry_date=transfer.transfer_date,
            description=f"تحويل مخازن {display_number(transfer)}",
            source_type="warehouse_transfer",
            source_id=transfer.number,
            created_by=created_by,
            lines=[
                {
                    "account": account,
                    "branch": transfer.to_warehouse.branch,
                    "debit": amount,
                    "credit": Decimal("0"),
                },
                {
                    "account": clearing,
                    "branch": transfer.to_warehouse.branch,
                    "debit": Decimal("0"),
                    "credit": amount,
                },
                {
                    "account": clearing,
                    "branch": transfer.from_warehouse.branch,
                    "debit": amount,
                    "credit": Decimal("0"),
                },
                {
                    "account": account,
                    "branch": transfer.from_warehouse.branch,
                    "debit": Decimal("0"),
                    "credit": amount,
                },
            ],
        )
    if transfer.reverses_id:
        _restore_reversed_layer_dates(transfer)
    transfer.status = WarehouseTransfer.Status.POSTED
    transfer.save(update_fields=["status"])
    # أثر الترحيل: نقل المخزون بين مخزنين لا يمرّ بلا سجل — من رحّل،
    # وكل بند بكميته وتكلفته المنقولة.
    log_model_change(
        instance=transfer,
        fields=("branch", "from_warehouse", "to_warehouse", "number", "transfer_date", "status"),
        action="post",
        resource_type="warehouse_transfer",
        user=created_by,
        label=display_number(transfer),
        details={
            "total_value": str(total_all),
            "lines": [
                {
                    "product": line.product.name,
                    "batch": line.batch.batch_number if line.batch_id else "",
                    "quantity": str(line.quantity),
                    "unit_cost": str(line.unit_cost),
                }
                for line in lines
            ],
        },
    )
    return transfer


def _source_layer_plan(transfer, line, batch_arg):
    """تواريخ طبقات المصدر المتوقع استهلاكها بالترتيب (FIFO) وكمياتها."""
    from retail.models import StockCostLayer

    if resolve_cost_method(transfer.company, line.product) != "FIFO":
        return []
    layers = StockCostLayer.objects.filter(
        company=transfer.company,
        branch=transfer.from_warehouse.branch,
        warehouse=transfer.from_warehouse,
        product=line.product,
        quantity__gt=0,
    )
    if batch_arg is not None:
        layers = layers.filter(batch=batch_arg)
    remaining = Decimal(str(line.quantity))
    plan = []
    for layer in layers.order_by("received_date", "id"):
        if remaining <= 0:
            break
        take = min(layer.quantity, remaining)
        if take <= 0:
            continue
        # طبقة قديمة بلا تاريخ مستند: تاريخ إنشائها هو تاريخ ترتيبها نفسه
        # في FIFO، فيُحفظ ليعود العكس إلى الموضع ذاته.
        received = layer.received_date or layer.created_at.date()
        plan.append({"quantity": str(take), "received_date": received.isoformat()})
        remaining -= take
    return plan


def _restore_reversed_layer_dates(transfer) -> None:
    """طبقات التحويل العكسي ترجع بتاريخ استلامها الأصلي لا بتاريخ العكس.

    العكس كان يُنشئ طبقات في مخزن المصدر بتاريخ اليوم، فتعود الكمية
    كأحدث طبقة: صرف لاحق يستهلك الطبقات الأقدم الباقية قبلها، وترتيب
    FIFO في المخزن لا يعود كما كان قبل التحويل.

    الخطة محفوظة على بند التحويل الأصلي (source_layer_dates) وتُنسخ على
    طبقات العكس **بند بند**: المطابقة بالصنف ورقم التشغيلة، لا بالصنف
    وحده — تحويل ببندين لنفس الصنف في تشغيلتين مختلفتين كان بند ثانٍ
    يأخذ تواريخ الأول فتتكرر التواريخ على الطبقات ويبوظ ترتيب FIFO.
    """
    from retail.models import StockCostLayer

    original_lines = list(transfer.reverses.lines.select_related("batch", "product").all())
    matched = set()
    for reversal_line in transfer.lines.select_related("batch", "product").all():
        batch_number = reversal_line.batch.batch_number if reversal_line.batch_id else None
        original_line = None
        for candidate in original_lines:
            if candidate.pk in matched:
                continue
            candidate_number = candidate.batch.batch_number if candidate.batch_id else None
            if candidate.product_id == reversal_line.product_id and candidate_number == batch_number:
                original_line = candidate
                break
        if original_line is None:
            continue
        matched.add(original_line.pk)
        plan = [dict(row) for row in (original_line.source_layer_dates or []) if row.get("received_date")]
        if not plan:
            continue
        new_layers = StockCostLayer.objects.filter(
            company=transfer.company,
            branch=transfer.to_warehouse.branch,
            warehouse=transfer.to_warehouse,
            product=reversal_line.product,
            source_type="warehouse_transfer",
            source_id=transfer.number,
        )
        # طبقات البند وحده: بنفس التشغيلة إن حُددت، وبلا تشغيلة إن لم تُحدد.
        if batch_number is None:
            new_layers = new_layers.filter(batch__isnull=True)
        else:
            new_layers = new_layers.filter(batch__batch_number=batch_number)
        for new_layer in new_layers.order_by("id"):
            needed = new_layer.quantity
            applied = False
            while needed > 0 and plan:
                try:
                    quantity = Decimal(str(plan[0]["quantity"]))
                except (KeyError, InvalidOperation):
                    plan.pop(0)
                    continue
                if quantity <= 0:
                    plan.pop(0)
                    continue
                if not applied:
                    new_layer.received_date = datetime.date.fromisoformat(plan[0]["received_date"])
                    new_layer.save(update_fields=["received_date"])
                    applied = True
                if quantity >= needed:
                    plan[0]["quantity"] = str(quantity - needed)
                    needed = Decimal("0")
                else:
                    needed -= quantity
                    plan.pop(0)


@transaction.atomic
def cancel_warehouse_transfer(transfer: WarehouseTransfer, *, created_by=None) -> WarehouseTransfer:
    """إلغاء تحويل مخازن — المسودة فقط.

    المرحّل لا يُلغى: طبقات التكلفة المنقولة قد تكون صُرفت جزئيًا
    بعد النقل، فعكسها الدقيق غير مضمون — أنشئ تحويلًا عكسيًا بدلًا منه.
    """
    # قفل صف التحويل قبل فحص الحالة كما في الترحيل: إلغاء متزامن مع
    # ترحيل (أو ترحيلان) يرى الحالة بعد الأول فيُرفض بدل إلغاء تحويل
    # رُحّل للتو — والفحص على نسخة قديمة يمرّ على حالة لم تعد قائمة.
    locked = WarehouseTransfer.objects.select_for_update().get(pk=transfer.pk)
    transfer.__dict__.update(locked.__dict__)
    transfer._state.fields_cache.clear()
    if transfer.status == WarehouseTransfer.Status.CANCELLED:
        raise ValueError("التحويل ملغي بالفعل.")
    if transfer.status == WarehouseTransfer.Status.POSTED:
        raise ValueError("التحويل المرحّل لا يُلغى — أنشئ تحويلًا عكسيًا من مخزن الوجهة إلى مخزن المصدر بنفس الكميات.")
    transfer.status = WarehouseTransfer.Status.CANCELLED
    transfer.save(update_fields=["status"])
    log_model_change(
        instance=transfer,
        fields=("branch", "from_warehouse", "to_warehouse", "number", "transfer_date", "status"),
        action="cancel",
        resource_type="warehouse_transfer",
        user=created_by,
        label=display_number(transfer),
        details={"from_status": WarehouseTransfer.Status.DRAFT},
    )
    return transfer


@transaction.atomic
def reverse_warehouse_transfer(transfer: WarehouseTransfer, *, created_by=None, reason="") -> WarehouseTransfer:
    """عكس تحويل مخازن مرحّل بمستند عكسي مربوط بالأصل.

    المستند العكسي بنودُه معكوسة الاتجاه (من مخزن الوجهة إلى مخزن
    المصدر)، ويرتبط بالأصل بحقل `reverses`. ترحيله يخصم من طبقات
    التحويل الأصلي بعينها (source_type/source_id) لا من أقدم طبقة
    في الوجهة، فتعود الكمية بتكلفتها المنقولة نفسها.

    يُرفض: تحويل غير مرحّل، تحويل معكوس من قبل، عكس بلا سبب، أو
    تحويل صُرف جزء من كميته في الوجهة (الطبقات الأصلية لم تعد كافية).
    """
    locked = WarehouseTransfer.objects.select_for_update().get(pk=transfer.pk)
    transfer.__dict__.update(locked.__dict__)
    transfer._state.fields_cache.clear()
    if locked.status == WarehouseTransfer.Status.CANCELLED:
        raise ValueError("التحويل ملغي — لا شيء يُعكس.")
    if locked.status != WarehouseTransfer.Status.POSTED:
        raise ValueError("لا يُعكس إلا تحويل مرحّل.")
    if WarehouseTransfer.objects.filter(reverses=locked).exists():
        raise ValueError("هذا التحويل معكوس بالفعل — لا يُعكس مرتين.")
    if not (reason or "").strip():
        raise ValueError("سبب عكس التحويل مطلوب.")
    lines = list(locked.lines.select_related("product").all())
    if not lines:
        raise ValueError("التحويل بلا بنود.")
    # طبقات التحويل الأصلي في مخزن الوجهة يجب أن تغطي كل بند بالكامل:
    # صرف جزء من الكمية المنقولة يجعل العكس بلا تكلفة معروفة، والسقوط
    # على سعر الشراء القديم يفسد تقييم الوجهة والتسوية بين الفرعين.
    from retail.models import StockCostLayer

    for line in lines:
        if resolve_cost_method(locked.company, line.product) != "FIFO":
            continue
        available = sum(
            (
                layer.quantity
                for layer in StockCostLayer.objects.filter(
                    company=locked.company,
                    branch=locked.to_warehouse.branch,
                    warehouse=locked.to_warehouse,
                    product=line.product,
                    source_type="warehouse_transfer",
                    source_id=locked.number,
                    quantity__gt=0,
                )
            ),
            Decimal("0"),
        )
        if available < line.quantity:
            raise ValueError(
                f"طبقات التحويل الأصلي من {line.product.name} غير كافية للعكس "
                f"(المتاح {available}، المطلوب {line.quantity}) — صُرف جزء من الكمية في مخزن الوجهة؛ "
                "اعكس الحركات اللاحقة أولًا أو أنشئ تحويلًا عكسيًا يدويًا بالكمية المتاحة."
            )
    from django.utils import timezone

    from .models import WarehouseTransferLine

    reversal = WarehouseTransfer.objects.create(
        company=locked.company,
        # فرع التحويل العكسي هو فرع مخزن مصدره (مخزن وجهة الأصل) — لا
        # فرع الأصل: التحويل العكسي يخرج من مخزن الوجهة، وفرع التحويل
        # يجب أن يطابق فرع مخزن مصدره وإلا رُفض الترحيل.
        branch=locked.to_warehouse.branch,
        from_warehouse=locked.to_warehouse,
        to_warehouse=locked.from_warehouse,
        transfer_date=timezone.localdate(),
        notes=reason.strip(),
        reverses=locked,
        created_by=created_by,
    )
    for line in lines:
        WarehouseTransferLine.objects.create(
            transfer=reversal,
            product=line.product,
            quantity=line.quantity,
            batch=line.batch,
            serial_numbers=list(line.serial_numbers or []),
        )
    log_action(
        user=created_by,
        company=locked.company,
        action="reverse",
        resource_type="warehouse_transfer",
        object_id=locked.pk,
        branch=getattr(locked, "branch", None),
        label=display_number(locked),
        details={"reason": reason.strip(), "reversal_id": reversal.pk},
    )
    return post_warehouse_transfer(reversal, created_by=created_by)
