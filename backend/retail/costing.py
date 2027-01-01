"""محرك تكلفة المخزون — جرد مستمر (Perpetual Inventory).

ثلاث طرق تقييم، تُختار لكل منتج (أو طريقة الشركة الافتراضية إن لم يُحدد):
  - FIFO: طبقات تكلفة لكل دفعة استلام؛ الصرف يستهلك الأقدم أولًا.
  - AVG:  متوسط مرجح متحرك لكل (فرع، منتج) يُعاد حسابه عند كل استلام.
  - STD:  تكلفة معيارية ثابتة؛ والفرق عن التكلفة الفعلية فرق تكلفة (حساب 5100).

كل حركة مخزون تحدّث الكمية والتكلفة فورًا، وتُسجَّل في StockMovement.
تكلفة البضاعة المباعة تُحسب دائمًا من الطبقات/المتوسط الفعلي — لا من سعر
شراء ثابت قديم. الاستثناء الوحيد: مخزون أُدخل يدويًا بلا طبقات ولا متوسط
(مثلًا من قبل هذه الميزة) فيُستخدم سعر الشراء كبديل موثّق حتى يُستلم أول
دفعة بطريقة النظام.

المخازن (حزمة النواقص العشرة، البند 4): الأرصدة وطبقات التكلفة مقسّمة
حسب المخزن — صف Stock وطبقة StockCostLayer لكل (فرع، مخزن، منتج).
كل دالة هنا تقبل `warehouse` اختياريًا (كائن أو معرّف أو None):
  - مخزن محدد → النطاق ذلك المخزن فقط (ويُرفض إن لم ينتمِ للفرع).
  - None → المخزن الافتراضي للفرع إن وُجد، وإلا الصف القديم بلا مخزن
    (NULL) — فكل المسارات والاختبارات القديمة تستمر بلا تغيير.
  - `location` (اختياري) يُوسم على حركة المخزون فقط — رصيد الموقع
    مشتق من الحركات، لا من صف رصيد منفصل.
النقل بين مخزنين في نفس الفرع مسموح (مخزنان مختلفان)؛ إجمالي الفرع
لا يتغير، والطبقات تنتقل من مخزن لآخر.

هوية المخزن في تفصيل الشرائح (breakdown): كل شريحة محفوظة تحمل
`warehouse_id` — مخزن الصرف نفسه (None صريحة = الصف القديم بلا
مخزن) — فيعود العكس/المرتجع/عكس الخصم إلى المخزن نفسه حتى بلا
layer_id (AVG/STD/مخزون قديم) أو بعد حذف الطبقة. التفصيلات
القديمة بلا مفتاح warehouse_id تبقى على السلوك الحالي (المخزن
الافتراضي) توافقًا للخلف.
"""

import datetime
import logging
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP

from django.db import IntegrityError, transaction
from django.utils import timezone

from .models import Product, Stock, StockCostLayer, StockLayerConsumption, StockMovement
from core.clock import today as clock_today

logger = logging.getLogger(__name__)

CENT = Decimal("0.01")
COST4 = Decimal("0.0001")

# قيمة حارسة داخلية: «بلا مخزن قصدًا» (الصف القديم NULL) — مختلفة
# عن None التي تعني «المخزن الافتراضي للفرع». تُستخدم عند إعادة
# شريحة breakdown محفوظة warehouse_id=None صراحةً، حتى لا تنحرف
# الكمية إلى المخزن الافتراضي الذي أُنشئ بعد الصرف.
_NO_WAREHOUSE = object()
# قيمة حارسة لمحاذاة الطبقات بالتشغيلة: غياب التشغيلة ≠ «بلا تشغيلة».
_ANY_BATCH = object()


def _movement_date(value):
    """تاريخ الحركة من تاريخ المستند — None تعني «بلا تاريخ مستند».

    الحركة بلا تاريخ مستند تبقى على السلوك القديم: تاريخ الإنشاء، لأن
    الاستعلامات تدمج `movement_date` مع تاريخ `created_at` — فلا تتغير
    أرقام المسارات التي لا تمرر تاريخًا.
    """
    if value is None or value == "":
        return None
    if isinstance(value, datetime.datetime):
        return timezone.localtime(value).date() if timezone.is_aware(value) else value.date()
    if isinstance(value, datetime.date):
        return value
    return datetime.date.fromisoformat(str(value)[:10])


def _movement_date_expr():
    """تعبير تاريخ الحركة: تاريخ المستند، وإلا تاريخ الإنشاء (بتوقيت الشركة)."""
    from django.db.models.functions import Coalesce, TruncDate

    return Coalesce("movement_date", TruncDate("created_at"))


def _layer_date_expr():
    """تعبير تاريخ طبقة التكلفة — ترتيب FIFO يمشي على تاريخ المستند لا الإنشاء."""
    from django.db.models.functions import Coalesce, TruncDate

    return Coalesce("received_date", TruncDate("created_at"))


def _resolve_warehouse(company, branch, warehouse=None, *, allow_inactive=False):
    """حلّ المخزن لمسار مخزون: المحدد، وإلا الافتراضي، وإلا None.

    `_NO_WAREHOUSE` تعني الصف القديم بلا مخزن قصدًا فتُعاد None
    دون الرجوع للافتراضي. `allow_inactive` لعكس حركة سابقة إلى
    مخزنها الأصلي حتى لو عُطِّل بعد الصرف — العكس تصحيح لا حركة
    تشغيلية جديدة، وتعطيل المخزن لا يجب أن يمنعه.
    استيراد كسول لتفادي دورة استيراد مع تطبيق warehouses (خدماته
    تستورد محرك التكلفة هذا).
    """
    from warehouses.models import Warehouse

    if warehouse is _NO_WAREHOUSE:
        return None
    if warehouse is None:
        default = Warehouse.objects.filter(
            company=company,
            branch=branch,
            is_default=True,
            is_active=True,
            is_transit=False,
        ).first()
        if default is not None:
            return default
        # فرع بمخزن نشط وحيد لم يُعلَّم افتراضيًا (أُنشئ من الشاشة):
        # هو مخزن الفرع عمليًا — استعماله بدل قراءة رصيد صف NULL
        # صفرًا ورفض الترحيل برسالة مضللة والمخزون موجود فيه.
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
        resolved = Warehouse.objects.filter(pk=warehouse, company=company).first()
        if resolved is None:
            raise ValueError("المخزن غير موجود في هذه الشركة.")
        warehouse = resolved
    if warehouse.branch_id != branch.pk:
        raise ValueError(f"المخزن {warehouse.code} لا ينتمي إلى الفرع {branch.name}.")
    if not warehouse.is_active and not allow_inactive:
        raise ValueError(f"المخزن {warehouse.code} غير نشط.")
    return warehouse


def _assert_serial_whole(product, quantity, label="الكمية"):
    """حارس الكمية الكسرية للأصناف المتتبعة بالسيريال — كل مسارات المخزون."""
    from .tracking import assert_whole_serial_quantity

    assert_whole_serial_quantity(product, quantity, label=label)


def _layered_quantity(*, company, branch, product, warehouse, layer_model=None) -> Decimal:
    """مجموع كميات طبقات التكلفة لنفس (المخزن، الصنف) في الفرع.

    layer_model: نموذج الطبقات التاريخي عند التشغيل من هجرة بيانات (وإلا الحي).
    """
    from django.db.models import Sum

    layer_model = layer_model or StockCostLayer
    qs = layer_model.objects.filter(company=company, branch=branch, product=product, quantity__gt=0)
    if warehouse is None:
        qs = qs.filter(warehouse__isnull=True)
    else:
        qs = qs.filter(warehouse=warehouse)
    return qs.aggregate(total=Sum("quantity"))["total"] or Decimal("0")


def _guard_legacy_fallback(*, product, stock_quantity, layered_quantity, uncovered):
    """السقوط على سعر الشراء مسموح بمقدار الرصيد القديم بلا طبقات فقط.

    الرصيد القديم = كمية المخزون الفعلية − مجموع كميات الطبقات لنفس
    (المخزن، الصنف). الجزء غير المغطى بالطبقات يُصرَف بسعر الشراء ما
    دام في حدود هذا الرصيد القديم (مخزون أُدخل قبل نظام الطبقات)؛ وما
    زاد عليه يعني صرف كمية لا وجود لها لا طبقات ولا رصيد قديم.
    """
    uncovered = Decimal(str(uncovered))
    if uncovered <= 0:
        return
    layered = Decimal(str(layered_quantity))
    legacy = Decimal(str(stock_quantity)) - layered
    if legacy < 0:
        legacy = Decimal("0")
    if uncovered <= legacy:
        return
    raise ValueError(
        f"الكمية المطلوبة من {product.name} أكبر من الطبقات والرصيد القديم معًا "
        f"(الطبقات {layered}، رصيد قديم بلا طبقات {legacy}، المطلوب {layered + uncovered}) — "
        "راجع طبقات المخزون أو الكمية المطلوبة."
    )


def _post_cost_variance_journal(
    *,
    company,
    branch,
    product,
    amount,
    quantity,
    unit_cost,
    source_type="",
    source_id="",
    created_by=None,
    entry_date=None,
):
    """ترحيل فرق تكلفة الصرف على 5100 فروق تكلفة في فرع المستند.

    يحدث لما تكون تكلفة الصرف المحددة أعلى (أو أقل) من القيمة الفعلية
    للمخزون المصروف — الجزء القديم بلا طبقات مسعّر بسعر الشراء. الفرق
    فرق تكلفة حقيقي: يُرحَّل بسطر صريح على 5100 مقابل 1200 حتى يطابق
    رصيد المخزون قيمة الطبقات الفعلية، ولا تُوقف العملية. ويُسجَّل
    تحذير تدقيق بالفرق لأنه يستحق انتباه المراجع.
    """

    from accounting.services import post_journal, price_variance_account
    from audit.models import AuditLog
    from audit.services import log_action

    amount = Decimal(str(amount)).quantize(CENT, rounding=ROUND_HALF_UP)
    if amount == 0:
        return None
    from .accounts import ProductAccountResolver

    # حساب مخزون الصنف نفسه (منتج > فئة > 1200) حتى يبقى الدفتر والأستاذ
    # متسقين ولو خالف الصنفُ الحسابَ الافتراضي.
    inventory = ProductAccountResolver(company).account(product, "inventory_account")
    variance = price_variance_account(company)
    magnitude = abs(amount)
    if amount > 0:
        # القيد الأساسي دائن 1200 بتكلفة الصرف كاملة، والمخزون نقص فعلًا
        # بأقل: يُعاد الفرق إلى 1200 مقابل 5100.
        lines = [
            {"account": inventory, "branch": branch, "debit": magnitude, "credit": Decimal("0")},
            {"account": variance, "branch": branch, "debit": Decimal("0"), "credit": magnitude},
        ]
    else:
        lines = [
            {"account": variance, "branch": branch, "debit": magnitude, "credit": Decimal("0")},
            {"account": inventory, "branch": branch, "debit": Decimal("0"), "credit": magnitude},
        ]
    from accounting.models import JournalEntry

    # معرّف مميّز لكل قيد فرق: مستند ببندين لنفس الصنف (تحويل متعدد
    # البنود) كان يولّد قيدين بنفس source_id، فيتخطى العكس أحدهما
    # ويفلت فرقه بلا عكس. الأول يبقى بالصيغة القديمة (توافقًا مع
    # القيود القائمة)، والتالي يأخذ لاحقة #2 وهكذا.
    base = f"{source_type}:{source_id}:{product.pk}"
    candidate = base[:64]
    suffix = 1
    while JournalEntry.objects.filter(company=company, source_type="stock_cost_variance", source_id=candidate).exists():
        suffix += 1
        candidate = base[:60] + f"#{suffix}"
    entry = post_journal(
        company=company,
        entry_date=entry_date or clock_today(),
        description=(
            f"فرق تكلفة صرف {product.name}: {quantity} × {unit_cost} مقابل قيمة مخزون فعلية أقل بمقدار {magnitude}"
        ),
        source_type="stock_cost_variance",
        source_id=candidate,
        lines=lines,
        created_by=created_by,
        branch=branch,
    )
    log_action(
        user=created_by,
        company=company,
        branch=branch,
        action=AuditLog.Action.WARN,
        resource_type="stock_cost_variance",
        object_id=entry.pk,
        label=f"فرق تكلفة صرف {product.name}",
        details={
            "product": product.name,
            "quantity": str(quantity),
            "unit_cost": str(unit_cost),
            "cost_variance": str(magnitude),
            "direction": "debit_1200_credit_5100" if amount > 0 else "debit_5100_credit_1200",
            "journal_entry": entry.number or str(entry.pk),
            "source": f"{source_type}:{source_id}",
            "reason": "الجزء غير المغطى بالطبقات من رصيد قديم مسعّر بسعر الشراء",
        },
    )
    return entry


def _layer_filter(*, company, branch, product, warehouse, batch=_ANY_BATCH):
    """مرشّح طبقات التكلفة لنطاق مخزن: مخزن محدد أو NULL (قديم).

    `batch` يضيّق الطبقات إلى تشغيلة بعينها (بند ربط التكلفة بالتشغيلة)؛
    غيابه يعني كل الطبقات كما كان.
    """
    qs = StockCostLayer.objects.filter(company=company, branch=branch, product=product)
    if warehouse is None:
        qs = qs.filter(warehouse__isnull=True)
    else:
        qs = qs.filter(warehouse=warehouse)
    if batch is not _ANY_BATCH:
        qs = qs.filter(batch=batch)
    return qs


def _breakdown_warehouse_arg(chunk):
    """وسيط مخزن إعادة شريحة breakdown: (القيمة، هل هي محفوظة؟).

    مفتاح warehouse_id موجود: مخزن الصرف الأصلي بعينه — معرّفه،
    أو _NO_WAREHOUSE إن كان None صريحة (صف قديم بلا مخزن).
    المفتاح غائب (تفصيل قديم قبل حفظ المخزن): None أي السلوك
    الحالي (المخزن الافتراضي) توافقًا للخلف.
    """
    if "warehouse_id" not in chunk:
        return None, False
    warehouse_id = chunk.get("warehouse_id")
    return (_NO_WAREHOUSE if warehouse_id is None else warehouse_id), True


def _restored_warehouse_id(*, company, branch, warehouse, allow_inactive):
    """مخزن إعادة الشريحة كما استقر عليه الاستلام فعلًا.

    الوسيط قد يكون كائن مخزن أو معرّفه أو `_NO_WAREHOUSE`؛ لذلك يُحلّ
    بنفس دالة الاستلام بدل قراءة `.pk` على ما ليس كائنًا.
    """
    resolved = _resolve_warehouse(company, branch, warehouse, allow_inactive=allow_inactive)
    return resolved.pk if resolved is not None else None


def resolve_cost_method(company, product) -> str:
    """طريقة تقييم المنتج: طريقته الخاصة، وإلا طريقة الشركة الافتراضية."""
    if product.cost_method:
        return product.cost_method
    return company.default_cost_method or "FIFO"


def _standard_or_purchase(product, period_cost=None) -> Decimal:
    """التكلفة المعيارية من فترة مؤرخة إن وُجدت، وإلا حقل الصنف، وإلا سعر الشراء."""
    if period_cost is not None:
        return period_cost
    if product.standard_cost and product.standard_cost > 0:
        return product.standard_cost
    return product.purchase_price


def standard_unit_cost(product: Product, on_date=None) -> Decimal:
    """التكلفة المعيارية للمنتج — صفر تعني سعر الشراء.

    on_date: سعر ذلك التاريخ من فترات التكلفة المعيارية (StandardCostPeriod).
    بلا تاريخ: أحدث فترة (سعر اليوم). الصنف بلا فترات يُقرأ من حقله كما كان
    — توافق للخلف مع بيانات سابقة للترحيل — وإلا فسعر الشراء. التقييم
    التاريخي (دفتر الحركة بتاريخ) يمرّر تاريخه، فلا يقرأ سعر اليوم لتاريخ
    ماضٍ.
    """
    period_cost = standard_cost_map(company=product.company, product_ids=[product.pk], on_date=on_date).get(product.pk)
    return _standard_or_purchase(product, period_cost)


def standard_cost_map(*, company, product_ids, on_date=None) -> dict:
    """التكلفة المعيارية السارية لكل صنف في تاريخ — استعلام واحد.

    يعيد {product_id: unit_cost} للأصناف التي لها فترة سارية في on_date
    فقط؛ الصنف بلا فترة يُقرأ من حقله كما كان (توافق للخلف مع بيانات
    سابقة للترحيل). بلا تاريخ: أحدث فترة مفتوحة أو الأحدث عمومًا.
    """
    from django.db.models import Q

    from .models import StandardCostPeriod

    product_ids = [pk for pk in product_ids if pk is not None]
    if not product_ids:
        return {}
    periods = StandardCostPeriod.objects.filter(company=company, product_id__in=product_ids)
    if on_date is not None:
        periods = periods.filter(effective_from__lte=on_date).filter(
            Q(effective_to__isnull=True) | Q(effective_to__gte=on_date)
        )
    costs = {}
    for row in periods.order_by("product_id", "-effective_from").values("product_id", "unit_cost", "effective_from"):
        # الأحدث السارية في التاريخ أولًا: ما سبق لا يُكتب فوقه.
        costs.setdefault(row["product_id"], row["unit_cost"])
    return costs


def _get_stock(company, branch, product, warehouse=None, lock=True) -> Stock:
    """صف رصيد (فرع، مخزن، منتج) — المخزن هنا محلول سلفًا ودقيق:
    كائن المخزن نفسه أو None للصف القديم بلا مخزن، بلا رجوع
    للافتراضي (وإلا انحرف رصيد طبقة قديمة بلا مخزن إليه).

    قيدا `Stock` الفريدان (بحسب وجود المخزن) يمنعان صفين لنفس
    المفتاح، فسباق get_or_create يرمي IntegrityError بدل تكرار الصف:
    يُعاد قراءة الصف القائم مقفولًا في نفس المعاملة.
    """
    # المنتج من نفس الشركة: بقية المفاتيح متحققة (المخزن يمر على
    # _resolve_warehouse الذي يفحص الشركة والفرع)، والمنتج كان يفلت —
    # استدعاء خدمي مباشر بمنتج شركة أخرى يخلط رصيدين.
    if getattr(product, "company_id", None) != getattr(company, "pk", None):
        raise ValueError("المنتج لا يخص هذه الشركة.")
    qs = Stock.objects
    if lock:
        qs = qs.select_for_update()
    try:
        with transaction.atomic():
            stock, _ = qs.get_or_create(
                company=company,
                branch=branch,
                warehouse=warehouse,
                product=product,
                defaults={"quantity": Decimal("0"), "average_cost": Decimal("0")},
            )
    except IntegrityError:
        # طلب متزامن أنشأ الصف بعد get وقبل create — الصف الموجود هو الصح.
        lookup = Stock.objects
        if lock:
            lookup = lookup.select_for_update()
        stock = lookup.get(company=company, branch=branch, warehouse=warehouse, product=product)
    return stock


def _legacy_unit_cost(product, *, mark=True) -> Decimal:
    """سعر الشراء بديلًا مؤقتًا لرصيد لم تُهيَّأ تكلفته التاريخية.

    بعد أمر التهيئة (init_stock_costs) لا يُفترض الوصول هنا؛ ولو وصل
    رصيد، يُسجَّل تحذير ويُوسم المنتج ``cost_estimated`` حتى يرى المحاسب
    أن تكلفته مقدَّرة لا فعلية — بدل أن يمر الصرف بسعر الشراء صامتًا.
    """
    logger.warning(
        "تكلفة %s غير مهيأة — استُخدم سعر الشراء %s بديلًا (شغّل init_stock_costs).",
        product.name,
        product.purchase_price,
    )
    if mark and getattr(product, "pk", None) and not getattr(product, "cost_estimated", False):
        Product.objects.filter(pk=product.pk).update(cost_estimated=True)
        product.cost_estimated = True
    return product.purchase_price


def _avg_unit_cost(stock, product) -> Decimal:
    """تكلفة وحدة AVG: المتوسط المحفوظ إن كان مهيأً — وصفره عندها
    صحيح (تخفيض NRV كامل) لا يُستبدل بسعر الشراء — وإلا سعر
    الشراء بديلًا لرصيد قديم لم يُهيأ متوسطه قط."""
    if stock.average_cost_initialized or stock.average_cost > 0:
        return stock.average_cost
    return _legacy_unit_cost(product)


def log_stock_movement(**kwargs):
    """تسجيل حركة مخزون من خارج محرك التكلفة (عكس تقييم NRV مثلًا) —
    نفس المسار الوحيد لسجل الحركة، فلا سجل ثانٍ يفوته التقييم."""
    return _log_movement(**kwargs)


def _log_movement(
    *,
    company,
    branch,
    product,
    kind,
    quantity,
    unit_cost,
    source_type="",
    source_id="",
    created_by=None,
    warehouse=None,
    location=None,
    movement_date=None,
    layer_breakdown=None,
):
    movement = StockMovement.objects.create(
        company=company,
        branch=branch,
        warehouse=warehouse,
        location=location,
        product=product,
        kind=kind,
        quantity=quantity,
        unit_cost=unit_cost,
        source_type=source_type,
        source_id=str(source_id),
        created_by=created_by,
        movement_date=_movement_date(movement_date),
    )
    _record_layer_consumption(
        movement=movement,
        chunks=layer_breakdown,
        source_type=source_type,
        source_id=source_id,
    )
    return movement


def _record_layer_consumption(*, movement, chunks, source_type="", source_id=""):
    """يسجّل صرف الطبقات في جدول مفهرس — نقطة واحدة لكل حركة صرف.

    ``chunks`` هي نفس شرائح محرك التكلفة (layer_id/quantity/unit_cost)؛
    الشريحة بلا طبقة (مخزون قديم بلا طبقات، أو طريقة AVG/STD) لا سطر لها،
    لأن السؤال «أنهي طبقة اتصرفت» بلا جواب فيها.
    """
    if not chunks:
        return
    rows = []
    for chunk in chunks:
        layer_id = chunk.get("layer_id")
        if layer_id is None:
            continue
        rows.append(
            StockLayerConsumption(
                company=movement.company,
                branch=movement.branch,
                movement=movement,
                layer_id=layer_id,
                quantity=Decimal(str(chunk["quantity"])),
                unit_cost=Decimal(str(chunk["unit_cost"])),
                source_type=source_type or movement.source_type,
                source_id=str(source_id or movement.source_id or ""),
            )
        )
    if rows:
        StockLayerConsumption.objects.bulk_create(rows)


def current_unit_cost(company, branch, product, warehouse=None) -> Decimal:
    """أفضل تكلفة وحدة حالية (للتسويات والتقييم الاحتياطي) — في نطاق المخزن."""
    method = resolve_cost_method(company, product)
    if method == "STD":
        return standard_unit_cost(product)
    resolved = _resolve_warehouse(company, branch, warehouse)
    stock = Stock.objects.filter(company=company, branch=branch, warehouse=resolved, product=product).first()
    if method == "AVG":
        if stock:
            return _avg_unit_cost(stock, product)
        return _legacy_unit_cost(product)
    # FIFO: آخر طبقة متبقية في المخزن، وإلا سعر الشراء.
    layer = (
        _layer_filter(
            company=company,
            branch=branch,
            product=product,
            warehouse=resolved,
        )
        .filter(quantity__gt=0)
        .order_by(_layer_date_expr().desc(), "-id")
        .first()
    )
    if layer is not None:
        return layer.unit_cost
    return _legacy_unit_cost(product)


def fifo_cost_for_quantity(*, company, branch, product, quantity, warehouse=None) -> Decimal:
    """تكلفة كمية من طبقات FIFO بترتيب الصرف نفسه — قراءة فقط بلا خصم.

    تُستخدم لتقييم فروق الجرد المعروضة في شاشة المراجعة بنفس تكلفة
    الترحيل: العجز يستهلك أقدم طبقة، فلا يصح عرضه بتكلفة آخر طبقة.
    """
    quantity = Decimal(str(quantity))
    if quantity <= 0:
        return Decimal("0")
    resolved = _resolve_warehouse(company, branch, warehouse)
    remaining = quantity
    total = Decimal("0")
    layers = (
        _layer_filter(company=company, branch=branch, product=product, warehouse=resolved)
        .filter(quantity__gt=0)
        .order_by(_layer_date_expr(), "id")
    )
    for layer in layers:
        if remaining <= 0:
            break
        take = min(layer.quantity, remaining)
        total += take * layer.unit_cost
        remaining -= take
    if remaining > 0:
        total += remaining * _legacy_unit_cost(product, mark=False)
    return total.quantize(CENT, rounding=ROUND_HALF_UP)


def historical_sale_unit_cost(*, company, branch, product, source_type, source_id, warehouse=None) -> Decimal:
    """تكلفة وحدة بيع تاريخية لمستند — من حركته أو من طبقات المخزون القائمة.

    بيع قديم بلا تكلفة محفوظة على سطره (فاتورة رُحّلت قبل تسجيل تكلفة
    البند) لا يُكلَّف بالتكلفة الحالية ولا بسعر الشراء: تُقرأ تكلفة
    الوحدة من حركة الصرف التي سجّلها الترحيل نفسه (source_type/source_id)،
    وإلا من أقدم طبقة قائمة بترتيب FIFO في المخزن، وإلا يُرفض المستند
    برسالة صريحة — التخمين هنا يجعل عكس تكلفة البضاعة المباعة يخالف
    التكلفة الأصلية بصمت.
    """
    movement = (
        StockMovement.objects.filter(
            company=company,
            branch=branch,
            product=product,
            source_type=source_type,
            source_id=str(source_id),
            kind=StockMovement.Kind.SALE,
        )
        .order_by("id")
        .first()
    )
    if movement is not None and movement.unit_cost and movement.unit_cost > 0:
        return movement.unit_cost
    resolved = _resolve_warehouse(company, branch, warehouse)
    layer = (
        _layer_filter(company=company, branch=branch, product=product, warehouse=resolved)
        .filter(quantity__gt=0)
        .order_by(_layer_date_expr(), "id")
        .first()
    )
    if layer is not None and layer.unit_cost > 0:
        return layer.unit_cost
    raise ValueError(
        f"لا يمكن تحديد التكلفة الأصلية لبيع {product.name}: لا حركة مخزون مسجّلة للمستند "
        "ولا طبقة تكلفة قائمة في المخزن — أدخل تكلفة الوحدة على سطر المرتجع أو راجع طبقات المخزون."
    )


def stock_values_for_rows(*, company, stocks, own_scope_ids=None) -> dict:
    """قيمة كل صف مخزون كما يحسبها `stock_value` — باستعلامات مجمّعة.

    `stock_value` تُنادى صفًا صفًا في تقرير المخزون (استعلامان لكل صف:
    رصيد + طبقات)، فالتقرير على ١٢٠٠ صنف كان ٢٤٠١ استعلامًا و~٢ ثانية.
    هنا: صفوف المخزون محمّلة أصلًا، وطبقات التكلفة تُجمَّع باستعلام واحد
    لكل (فرع، مخزن، منتج)، فالحساب كله في الذاكرة بنفس قواعد
    `stock_value` حرفيًا — بما فيها أن صفًا بلا مخزن يُقيَّم على مستوى
    الفرع كله، وصف المخزن على مخزنه وحده.

    يعيد dict: stock.pk → Decimal (مقرَّب لقرشين).
    """
    from collections import defaultdict

    from django.db.models import DecimalField, F, Sum

    stocks = list(stocks)
    if not stocks:
        return {}
    # صفوف تُقيَّم على نطاقها هي لا على إجمالي الفرع: الصف القديم بلا مخزن
    # يُقيَّم عادةً بإجمالي الفرع (فيحمل كمية مخازنه معه)، وهو صحيح كقيمة
    # وحيدة للصنف ومضاعفٌ للرصيد إن وُجد صف مخزن بجانبه. هذه الصفوف
    # تُقيَّم بكميتها وطبقاتها هي، بنفس الاستعلامات المجمّعة (بلا N+1).
    own_scope_ids = set(own_scope_ids or ())
    branch_ids = {stock.branch_id for stock in stocks}
    product_ids = {stock.product_id for stock in stocks}
    branch_qty = defaultdict(Decimal)
    scope_qty = defaultdict(Decimal)
    for stock in stocks:
        branch_qty[(stock.branch_id, stock.product_id)] += stock.quantity
        scope_qty[(stock.branch_id, stock.warehouse_id, stock.product_id)] += stock.quantity

    layer_qty = defaultdict(Decimal)
    layer_value = defaultdict(Decimal)
    # إجمالي الفرع لكل منتج مسبقًا: صف بلا مخزن يُقيَّم على الفرع كله،
    # وجمعه لكل صف داخل الحلقة كان O(صفوف × طبقات).
    branch_layer_qty = defaultdict(Decimal)
    branch_layer_value = defaultdict(Decimal)
    money = DecimalField(max_digits=24, decimal_places=6)
    for row in (
        StockCostLayer.objects.filter(
            company=company,
            branch_id__in=branch_ids,
            product_id__in=product_ids,
            quantity__gt=0,
        )
        .values("branch_id", "product_id", "warehouse_id")
        .annotate(
            qty=Sum("quantity"),
            value=Sum(F("quantity") * F("unit_cost"), output_field=money),
        )
    ):
        key = (row["branch_id"], row["warehouse_id"], row["product_id"])
        layer_qty[key] = row["qty"] or Decimal("0")
        layer_value[key] = row["value"] or Decimal("0")
        branch_key = (row["branch_id"], row["product_id"])
        branch_layer_qty[branch_key] += layer_qty[key]
        branch_layer_value[branch_key] += layer_value[key]

    # التكلفة المعيارية لفتراتها المؤرخة باستعلام واحد لكل الأصناف (لا
    # استعلام لكل صنف معياري داخل الحلقة).
    std_costs = standard_cost_map(company=company, product_ids=product_ids)
    default_method = company.default_cost_method or "FIFO"
    # متوسّط AVG يُحسب لكل صف على حدة؛ وصف بلا مخزن يجمع صفوف فرعه.
    branch_stocks = defaultdict(list)
    for stock in stocks:
        branch_stocks[(stock.branch_id, stock.product_id)].append(stock)

    values = {}
    for stock in stocks:
        product = stock.product
        method = product.cost_method or default_method
        # بند ٣ (٢٦ ديسمبر): القيمة الدفترية المرصودة على الصف هي ما رُحِّل
        # فعلًا على 1200، وهي ما يقرأه كارت الصنف. تقييم التقرير بالكمية ×
        # متوسط مقرَّب كان يترك فرق قرش/قرشين يتراكم ولا يتصفّر، فيقول
        # التقرير رقمًا والدفتر رقمًا آخر. صف بلا قيمة مرحّلة (مخزون قديم
        # لم يُقيَّم) يبقى على حسابه المعتاد أدناه.
        if stock.book_value and stock.book_value > 0:
            values[stock.pk] = stock.book_value.quantize(CENT, rounding=ROUND_HALF_UP)
            continue
        if stock.pk in own_scope_ids:
            own_key = (stock.branch_id, stock.warehouse_id, stock.product_id)
            own_scope = scope_qty.get(own_key, Decimal("0"))
            own_layered = layer_qty.get(own_key, Decimal("0"))
            own_layered_value = layer_value.get(own_key, Decimal("0"))
            if own_scope <= 0:
                values[stock.pk] = Decimal("0")
                continue
            if method == "FIFO":
                total = own_layered_value
                uncovered = own_scope - own_layered
                if uncovered > 0:
                    total += uncovered * (_legacy_unit_cost(product, mark=False) or Decimal("0"))
            elif method == "AVG":
                total = sum((stock.quantity * _avg_unit_cost(stock, product) for _ in (0,)), Decimal("0"))
            else:
                total = own_scope * _standard_or_purchase(product, std_costs.get(product.pk))
            values[stock.pk] = total.quantize(CENT, rounding=ROUND_HALF_UP)
            continue
        if stock.warehouse_id is None:
            branch_key = (stock.branch_id, stock.product_id)
            scope = branch_qty[branch_key]
            layered = branch_layer_qty[branch_key]
            layered_value = branch_layer_value[branch_key]
        else:
            key = (stock.branch_id, stock.warehouse_id, stock.product_id)
            scope = scope_qty[key]
            layered = layer_qty.get(key, Decimal("0"))
            layered_value = layer_value.get(key, Decimal("0"))
        if scope <= 0:
            values[stock.pk] = Decimal("0")
            continue
        if method == "FIFO":
            total = layered_value
            uncovered = scope - layered
            if uncovered > 0:
                # مخزون مختلط (قديم بلا طبقات + طبقات لاحقة): الجزء غير
                # المغطى يُقيَّم بسعر الشراء — سلوك موثّق ومختبَر
                # (StockValueLegacyTests) لا يُغيَّر من مسار التقييم.
                total += uncovered * _legacy_unit_cost(product, mark=False)
        elif method == "AVG":
            peers = branch_stocks[(stock.branch_id, stock.product_id)] if stock.warehouse_id is None else [stock]
            total = sum((peer.quantity * _avg_unit_cost(peer, product) for peer in peers), Decimal("0"))
        else:
            total = scope * _standard_or_purchase(product, std_costs.get(product.pk))
        values[stock.pk] = total.quantize(CENT, rounding=ROUND_HALF_UP)
    return values


def stock_value(company, branch, product, warehouse=None) -> Decimal:
    """قيمة المخزون الحالي للمنتج في الفرع حسب طريقته.

    بمخزن محدد صراحةً: قيمة ذلك المخزن فقط. بلا مخزن محدد: إجمالي
    الفرع (مجموع مخازنه) — ملاحظة: تقرير المخزون (reports) يمرر
    صفًا صفًا، فيجب أن يمرر warehouse=stock.warehouse حتى لا
    تتضاعف القيمة عند تعدد المخازن (متابعة للمنسق).
    """
    stocks = Stock.objects.filter(company=company, branch=branch, product=product)
    if warehouse is not None:
        resolved = _resolve_warehouse(company, branch, warehouse)
        stocks = stocks.filter(warehouse=resolved)
    stocks = list(stocks)
    if not stocks or sum((s.quantity for s in stocks), Decimal("0")) <= 0:
        return Decimal("0")
    method = resolve_cost_method(company, product)
    if method == "FIFO":
        total = Decimal("0")
        if warehouse is not None:
            layers = _layer_filter(company=company, branch=branch, product=product, warehouse=resolved).filter(
                quantity__gt=0
            )
        else:
            # بلا مخزن محدد: كل طبقات الفرع (كل مخازنه + القديمة).
            layers = StockCostLayer.objects.filter(company=company, branch=branch, product=product, quantity__gt=0)
        layered_qty = Decimal("0")
        for layer in layers:
            total += layer.quantity * layer.unit_cost
            layered_qty += layer.quantity
        # مخزون قديم بلا طبقات (legacy): الكمية غير المغطاة تُقيَّم
        # بسعر الشراء — القاعدة الموثقة للبديل — وإلا سقطت من القيمة.
        uncovered = sum((s.quantity for s in stocks), Decimal("0")) - layered_qty
        if uncovered > 0:
            # كما في stock_values_for_rows: الجزء غير المغطى (مخزون قديم)
            # يُقيَّم بسعر الشراء — تقييم لا حركة.
            total += uncovered * _legacy_unit_cost(product, mark=False)
        return total.quantize(CENT, rounding=ROUND_HALF_UP)
    if method == "AVG":
        total = Decimal("0")
        for stock in stocks:
            unit = _avg_unit_cost(stock, product)
            total += stock.quantity * unit
        return total.quantize(CENT, rounding=ROUND_HALF_UP)
    return (sum((s.quantity for s in stocks), Decimal("0")) * standard_unit_cost(product)).quantize(
        CENT, rounding=ROUND_HALF_UP
    )


@transaction.atomic
def _guard_book_value_floor(*, stock, product, new_value, method):
    """قيمة دفترية سالبة تُرفض قبل كتابتها (بند ٢٠٦).

    الصرف بيخصم من ``stock.book_value`` المرصود للصف. لو الرقم المرصود أقل
    من تكلفة الصرف (فرق قديم سابق للحارس، أو إعادة تقييم ناقصة)، كان
    الخصم يترك قيمة سالبة — رقم غلط محاسبيًا لا يُقرأ منه شيء، وبيتراكم
    مع كل حركة بعدها. السالب مرفوض في كل طرق التكلفة، لا FIFO وحده.

    الفرق اللي بينزل بالقيمة تحت الطبقات ولسه فوق الصفر **يمرّ** ويُعلَن
    (``book_value_states``): إيقاف صرف صنف على فرق قديم يمنع بيعه، والضرر
    أكبر من الفرق نفسه.

    وأساس صفري (صنف قديم عمره ما اتقيّم: كمية و``book_value = 0`` وبلا
    طبقات) **يمرّ** كذلك: الناتج السالب هنا مش فرق حصل بعد الحارس، ومنع
    صرفه يوقف بيع صنف قائم على حالة موجودة قبل الإصلاح. يظهر موسومًا
    ``UNVALUED`` في تقرير المخزن بدل ما يوقف الشغل.
    """
    if new_value >= 0 or stock.book_value <= 0:
        return
    raise ValueError(
        f"القيمة الدفترية للصنف {product.name} ({product.sku}) هتنزل تحت الصفر: "
        f"الرصيد الحالي {stock.book_value} وتكلفة الحركة أكبر منه "
        f"(الطريقة {method}). راجع تكلفة الطبقات أو سوِّ الفرق قبل الصرف."
    )


def book_value_states(*, company, stocks) -> dict:
    """حالة القيمة الدفترية لكل صف مقابل قيمة طبقاته (بند ٢٠٦).

    ``book_value`` رقم مرصود يُخصم منه عند كل صرف، وطبقات التكلفة هي مصدر
    التقييم. الفرق بينهما لا يُصلَح بإعادة كتابة ماضٍ (فترة مقفولة رقمها
    اتقفل) ولا يُسكت عنه: يُعلَن بحالة لكل صف في تقرير المخزن.

    الحالات:
    - ``OK``: القيمة مساوية للطبقات أو فوقها.
    - ``BELOW_LAYERS``: قيمة موجبة أقل من الطبقات — فرق قديم حقيقي.
    - ``UNVALUED``: كمية بلا قيمة دفترية وبلا طبقات (صنف قديم لم يُقيَّم،
      وقد تصل قيمته لسالب بعد صرف) — لا يُعدّ سالبًا حقيقيًا.
    - ``NEGATIVE``: قيمة سالبة **مع** طبقات — سالب متراكم حقيقي.
    """
    from collections import defaultdict

    from django.db.models import DecimalField, F, Sum

    from .models import StockCostLayer

    stocks = list(stocks)
    if not stocks:
        return {}
    money = DecimalField(max_digits=24, decimal_places=6)
    layer_value = defaultdict(Decimal)
    for row in (
        StockCostLayer.objects.filter(
            company=company,
            branch_id__in={stock.branch_id for stock in stocks},
            product_id__in={stock.product_id for stock in stocks},
            quantity__gt=0,
        )
        .values("branch_id", "product_id", "warehouse_id")
        .annotate(value=Sum(F("quantity") * F("unit_cost"), output_field=money))
    ):
        layer_value[(row["branch_id"], row["warehouse_id"], row["product_id"])] = row["value"] or Decimal("0")

    states = {}
    for stock in stocks:
        if stock.warehouse_id is None:
            # صف بلا مخزن يُقيَّم على الفرع كله، فيُقارن بطبقات فرعه.
            layered = sum(
                (
                    value
                    for (branch_id, _warehouse_id, product_id), value in layer_value.items()
                    if branch_id == stock.branch_id and product_id == stock.product_id
                ),
                Decimal("0"),
            )
        else:
            layered = layer_value.get((stock.branch_id, stock.warehouse_id, stock.product_id), Decimal("0"))
        layered = layered.quantize(CENT, rounding=ROUND_HALF_UP)
        book_value = (stock.book_value or Decimal("0")).quantize(CENT, rounding=ROUND_HALF_UP)
        if book_value < 0 and layered > 0:
            state = "NEGATIVE"
        elif book_value <= 0 and layered == 0 and stock.quantity > 0:
            state = "UNVALUED"
        elif book_value < layered:
            state = "BELOW_LAYERS"
        else:
            state = "OK"
        states[stock.pk] = {
            "layers_value": layered,
            "book_value": book_value,
            "gap": (book_value - layered).quantize(CENT, rounding=ROUND_HALF_UP),
            "state": state,
        }
    return states


def receive_stock(
    *,
    company,
    branch,
    product,
    quantity,
    unit_cost,
    kind=StockMovement.Kind.PURCHASE_RECEIPT,
    source_type="",
    source_id="",
    created_by=None,
    warehouse=None,
    location=None,
    allow_inactive_warehouse=False,
    batch=None,
    serial=None,
    movement_date=None,
) -> dict:
    """استلام كمية بتكلفة وحدة معروفة.

    يحدّث الكمية والطبقات/المتوسط فورًا. يعيد:
      {"variance": فرق التكلفة المعيارية (STD فقط، وإلا صفر),
       "unit_cost": تكلفة الوحدة الفعلية للاستلام,
       "inventory_value": القيمة المضافة للمخزون
        (لـ STD: الكمية × التكلفة المعيارية، وإلا الكمية × تكلفة الاستلام)}
    """
    quantity = Decimal(str(quantity))
    unit_cost = Decimal(str(unit_cost))
    if quantity <= 0:
        raise ValueError("كمية الاستلام يجب أن تكون أكبر من صفر.")
    if unit_cost < 0:
        raise ValueError("تكلفة الاستلام لا يمكن أن تكون سالبة.")
    _assert_serial_whole(product, quantity)

    resolved = _resolve_warehouse(company, branch, warehouse, allow_inactive=allow_inactive_warehouse)
    if location is not None and location.warehouse_id != (resolved.pk if resolved else None):
        raise ValueError("موقع التخزين لا ينتمي إلى مخزن الاستلام.")
    stock = _get_stock(company, branch, product, warehouse=resolved)
    method = resolve_cost_method(company, product)
    variance = Decimal("0")

    if method == "FIFO":
        # PP-06: تكلفة الوحدة 4 منازل قد تجعل قيمة الطبقة تختلف
        # عن قيمة الاستلام بالقرش (3 × 37.9967 = 113.9901 مقابل
        # 113.99 في 1200). تُفصل وحدة أخيرة بتكلفة الباقي فيساوي
        # مجموع الطبقات قيمة الاستلام بالقرش تمامًا.
        unit_q = unit_cost.quantize(COST4, rounding=ROUND_HALF_UP)
        total_cent = (quantity * unit_cost).quantize(CENT, rounding=ROUND_HALF_UP)
        residual_qty = min(Decimal("1"), quantity)
        main_qty = quantity - residual_qty
        residual_unit = ((total_cent - main_qty * unit_q) / residual_qty).quantize(COST4, rounding=ROUND_HALF_UP)
        if main_qty > 0 and residual_unit >= 0 and residual_unit != unit_q:
            StockCostLayer.objects.create(
                company=company,
                branch=branch,
                warehouse=resolved,
                product=product,
                quantity=main_qty,
                unit_cost=unit_q,
                source_type=source_type,
                source_id=str(source_id),
                batch=batch,
                serial=serial,
                received_date=_movement_date(movement_date),
            )
            StockCostLayer.objects.create(
                company=company,
                branch=branch,
                warehouse=resolved,
                product=product,
                quantity=residual_qty,
                unit_cost=residual_unit,
                source_type=source_type,
                source_id=str(source_id),
                batch=batch,
                serial=serial,
                received_date=_movement_date(movement_date),
            )
        else:
            # طبقة واحدة: تكلفة الوحدة تُشتق من قيمة الاستلام بالقرش مقسومة
            # على الكمية بدل تخزين unit_cost الخام — كميـة <= ١ (نصف قرش
            # مثلًا) كانت تُخزَّن بتكلفة غير مقرّبة فيختلف مجموع الطبقات عن
            # قيمة الاستلام المرحّلة على 1200، وكذلك حالة تساوي الباقي مع
            # تكلفة الوحدة المقرّبة.
            single_unit = (total_cent / quantity).quantize(COST4, rounding=ROUND_HALF_UP)
            StockCostLayer.objects.create(
                company=company,
                branch=branch,
                warehouse=resolved,
                product=product,
                quantity=quantity,
                unit_cost=single_unit,
                source_type=source_type,
                source_id=str(source_id),
                batch=batch,
                serial=serial,
                received_date=_movement_date(movement_date),
            )
    elif method == "AVG":
        old_qty = stock.quantity
        old_avg = _avg_unit_cost(stock, product) if old_qty > 0 else Decimal("0")
        if old_qty + quantity > 0:
            stock.average_cost = ((old_qty * old_avg + quantity * unit_cost) / (old_qty + quantity)).quantize(
                COST4, rounding=ROUND_HALF_UP
            )
        stock.average_cost_initialized = True
    elif method == "STD":
        # سعر المعيار الساري في تاريخ الاستلام لا سعر اليوم: استلام مؤرخ
        # في الماضي كان يحسب فرق التكلفة بسعر لم يكن ساريًا حينها.
        variance = (
            (unit_cost - standard_unit_cost(product, on_date=_movement_date(movement_date))) * quantity
        ).quantize(CENT, rounding=ROUND_HALF_UP)

    # L-040: القيمة الدفترية تزيد بالمبلغ المرحّل فعلًا على حساب المخزون
    # (لا بالكمية × المتوسط المقرَّب)، فهي المرجع الذي يُصفّي فرق التقريب.
    inventory_value = (quantity * unit_cost - variance).quantize(CENT, rounding=ROUND_HALF_UP)
    stock.quantity += quantity
    stock.book_value = (stock.book_value + inventory_value).quantize(CENT, rounding=ROUND_HALF_UP)
    stock.save(update_fields=["quantity", "average_cost", "average_cost_initialized", "book_value"])
    _log_movement(
        company=company,
        branch=branch,
        product=product,
        kind=kind,
        quantity=quantity,
        unit_cost=unit_cost,
        source_type=source_type,
        source_id=source_id,
        created_by=created_by,
        warehouse=resolved,
        location=location,
        movement_date=movement_date,
    )
    return {"variance": variance, "unit_cost": unit_cost, "inventory_value": inventory_value}


@transaction.atomic
def bind_received_layers_to_serials(
    *, company, branch, product, serial_numbers, source_type, source_id, warehouse=None
) -> int:
    """توسيم طبقات استلام المنتج المتتبع بالسيريال بسيريالاتها (تكلفة بعينها).

    استلام وحدة متتبعة بالسيريال يُنشئ طبقة بكمية الاستلام كلها؛ هنا تُقسَّم
    الطبقات إلى طبقة لكل سيريال (كمية ١) موسومة بسيريالها، فتُصرف الطبقة
    عند بيع ذلك السيريال وحده لا بترتيب FIFO على مستوى الصنف (CAR-1).

    يُستدعى داخل معاملة ترحيل الاستلام نفسها بعد إنشاء السيريالات، فحذف
    الطبقات وإعادة إنشائها لا يمسّ شريحة صُرفت بعد (لا صرف قبل انتهاء
    الاستلام). مجموع قيم الطبقات يبقى كما هو بالقرش: فرق تقريب تكلفة
    الوحدة يُحمَّل على الوحدة الأخيرة.

    يعيد عدد الطبقات الموسومة. لا يفعل شيئًا (يعيد صفرًا) إذا لم تطابق
    كمية الطبقات عدد السيريالات — بيانات قديمة أو مسار غير سيريالي.
    """
    from .models import ProductSerial, StockCostLayer

    numbers = [str(number).strip() for number in (serial_numbers or []) if str(number).strip()]
    if not numbers:
        return 0
    layers = list(
        StockCostLayer.objects.select_for_update()
        .filter(
            company=company,
            branch=branch,
            product=product,
            source_type=source_type,
            source_id=str(source_id),
            quantity__gt=0,
        )
        .order_by(_layer_date_expr(), "id")
    )
    if not layers:
        return 0
    total_quantity = sum((layer.quantity for layer in layers), Decimal("0"))
    if total_quantity != Decimal(len(numbers)):
        return 0
    total_value = sum((layer.quantity * layer.unit_cost for layer in layers), Decimal("0")).quantize(
        CENT, rounding=ROUND_HALF_UP
    )
    # ترتيب الوحدات على السيريالات بترتيب الاستلام نفسه.
    units = []
    for layer in layers:
        left = layer.quantity
        while left > 0:
            take = min(Decimal("1"), left)
            units.append({"quantity": take, "unit_cost": layer.unit_cost, "layer": layer})
            left -= take
    if len(units) != len(numbers):
        return 0
    serials = {
        row.serial_number: row
        for row in ProductSerial.objects.select_for_update().filter(
            company=company, branch=branch, product=product, serial_number__in=numbers
        )
    }
    template = layers[0]
    StockCostLayer.objects.filter(pk__in=[layer.pk for layer in layers]).delete()
    running = Decimal("0")
    bound = 0
    for index, unit in enumerate(units):
        unit_cost = unit["unit_cost"]
        if index == len(units) - 1:
            # الوحدة الأخيرة تحمل فرق التقريب فيبقى المجموع بالقرش.
            unit_cost = ((total_value - running) / unit["quantity"]).quantize(COST4, rounding=ROUND_HALF_UP)
        running += unit["quantity"] * unit_cost
        serial = serials.get(numbers[index])
        StockCostLayer.objects.create(
            company=company,
            branch=branch,
            warehouse=template.warehouse,
            product=product,
            quantity=unit["quantity"],
            unit_cost=unit_cost,
            source_type=source_type,
            source_id=str(source_id),
            batch=template.batch,
            serial=serial,
            received_date=template.received_date,
        )
        if serial is not None:
            bound += 1
    return bound


def _consume_detail(
    *,
    company,
    branch,
    product,
    quantity,
    kind,
    source_type="",
    source_id="",
    created_by=None,
    warehouse=None,
    location=None,
    allow_inactive_warehouse=False,
    batch=None,
    serials=None,
    layer_source=None,
    layer_ids=None,
    strict_layers=False,
    entry_date=None,
    movement_date=None,
):
    """الاستهلاك الداخلي: يعيد (الإجمالي، قائمة شرائح).

    strict_layers: مسار عكس مستند — لا سقوط على سعر الشراء: طبقات
    المستند الأصلي يجب أن تغطي الكمية، وإلا فالتكلفة غير معروفة بدقة.
    entry_date: تاريخ المستند (يُستخدم في أي قيد ينشأ عن المسار).

    الشريحة {layer_id, warehouse_id, quantity, unit_cost} —
    layer_id لطبقة FIFO المستهلَكة بعينها (None للمخزون القديم
    بلا طبقات ولطريقتي AVG/STD)، وwarehouse_id مخزن الصرف نفسه
    (None للصف القديم بلا مخزن)، حتى يستطيع العكس إعادة الطبقات
    نفسها إلى مخزنها لا متوسطًا مخلوطًا في مخزن آخر يغيّر ترتيب
    FIFO وتكلفة الصرف اللاحق.
    """
    movement_date = movement_date or entry_date
    quantity = Decimal(str(quantity))
    if quantity <= 0:
        raise ValueError("كمية الصرف يجب أن تكون أكبر من صفر.")
    _assert_serial_whole(product, quantity)

    resolved = _resolve_warehouse(company, branch, warehouse, allow_inactive=allow_inactive_warehouse)
    if location is not None and location.warehouse_id != (resolved.pk if resolved else None):
        raise ValueError("موقع التخزين لا ينتمي إلى مخزن الصرف.")
    stock = _get_stock(company, branch, product, warehouse=resolved)
    if stock.quantity < quantity:
        layered_total = _layered_quantity(company=company, branch=branch, product=product, warehouse=resolved)
        legacy_total = stock.quantity - layered_total
        if legacy_total < 0:
            legacy_total = Decimal("0")
        raise ValueError(
            f"الكمية المتاحة من {product.name} غير كافية (الطبقات {layered_total}، "
            f"رصيد قديم بلا طبقات {legacy_total}، المتاح {stock.quantity}، المطلوب {quantity})."
        )
    method = resolve_cost_method(company, product)
    chunks = []
    total = Decimal("0")

    if method == "FIFO" or (method == "AVG" and layer_source is not None):
        # AVG مع مصدر مستند (استلام تحويل/عكس): البضاعة القابلة للتبادل
        # تُصرف بتكلفتها الدفترية المختلطة، لكن شحنةً بعينها تكلفتها
        # معروفة في طبقاتها — صرفها بمتوسط المخزن العابر كان يحمّل تكلفة
        # شحنة على أخرى (شحنتان ١٠٠ و٥٠٠ → الثانية تستلم بـ٣٠٠).
        remaining = quantity
        layers_qs = _layer_filter(
            company=company,
            branch=branch,
            product=product,
            warehouse=resolved,
            **({} if batch is None else {"batch": batch}),
        )
        if layer_source is not None:
            # عكس مستند: الطبقات المقصودة هي طبقات المستند الأصلي
            # (source_type/source_id) لا أقدم طبقة في المخزن.
            layers_qs = layers_qs.filter(source_type=layer_source[0], source_id=str(layer_source[1]))
        if layer_ids is not None:
            layers_qs = layers_qs.filter(pk__in=layer_ids)
        layers = list(layers_qs.select_for_update().filter(quantity__gt=0).order_by(_layer_date_expr(), "id"))

        def _take(layer, take, *, counts_towards_quantity=True):
            """صرف جزء من طبقة وتسجيل شريحته (مع تشغيلتها وسيريالها)."""
            nonlocal total, remaining
            chunk = {
                "layer_id": layer.pk,
                "warehouse_id": layer.warehouse_id,
                "quantity": take,
                "unit_cost": layer.unit_cost,
            }
            if layer.batch_id is not None:
                chunk["batch_id"] = layer.batch_id
            if layer.serial_id is not None:
                chunk["serial_id"] = layer.serial_id
            chunks.append(chunk)
            total += take * layer.unit_cost
            layer.quantity -= take
            layer.save(update_fields=["quantity"])
            if counts_towards_quantity:
                remaining -= take

        # تكلفة بعينها للمنتج المتتبع بالسيريال: طبقة كل سيريال تُصرف عند
        # بيع سيريالها هو — لا أقدم طبقة في الصنف. بدونها كان بيع سيارة
        # مستلمة بـ٧٠٠ ألف يستهلك طبقة سيارة أخرى بـ٥٠٠ ألف، فتقل 5000
        # ويعلو المخزون بالفارق (CAR-1).
        serial_ids = [row.pk for row in (serials or [])]
        if serial_ids:
            # سيريال واحد قد يحمل أكثر من طبقة (شراء + تكاليف واقعة عليه):
            # كانت الخريطة تحتفظ بطبقة واحدة لكل سيريال فتُصرف واحدة وتبقى
            # الأخرى بكمية على سيريال مباع. تُصرف طبقاته كلها لحد وحدة.
            by_serial = {}
            for layer in layers:
                if layer.serial_id is not None:
                    by_serial.setdefault(layer.serial_id, []).append(layer)
            for serial_id in serial_ids:
                if remaining <= 0:
                    break
                serial_layers = [layer for layer in by_serial.get(serial_id, []) if layer.quantity > 0]
                if not serial_layers:
                    continue
                # طبقات السيريال تُصرف كاملة: طبقة الشراء وطبقة التكلفة الواقعة
                # على نفس الوحدة ليستا وحدتين، بل تكلفتان لوحدة واحدة.
                for layer in serial_layers:
                    _take(layer, layer.quantity, counts_towards_quantity=False)
                remaining -= Decimal("1")
            # سيريال بلا طبقة موسومة (رصيد قديم قبل ربط الطبقة بالسيريال):
            # يُصرف من الطبقات غير الموسومة وحدها، فلا يأخذ تكلفة سيريال آخر.
            layers = [layer for layer in layers if layer.serial_id is None]
        for layer in layers:
            if remaining <= 0:
                break
            _take(layer, min(layer.quantity, remaining))
        if remaining > 0 and strict_layers:
            # مسار عكس مستند: لا سقوط على سعر الشراء — طبقات المستند
            # الأصلي لم تعد تغطي الكمية، فالتكلفة غير معروفة بدقة.
            raise ValueError(
                f"طبقات المستند الأصلي من {product.name} لم تعد تكفي "
                f"(المتاح {quantity - remaining}، المطلوب {quantity}) — "
                "صُرف جزء منها بعد المستند؛ اعكس الحركات اللاحقة أولًا."
            )
        if remaining > 0 and batch is not None:
            # طبقات التشغيلة وحدها لا تكفي: لا يُستهلك من طبقات تشغيلة
            # أخرى ولا يُستخدم البديل القديم — الطلب نفسه غير سليم.
            raise ValueError(
                f"طبقات تكلفة التشغيلة {batch.batch_number} من {product.name} غير كافية "
                f"(المتاح {quantity - remaining}، المطلوب {quantity})."
            )
        if remaining > 0 and method == "AVG":
            # AVG: الباقي بلا طبقة موسومة للمستند يُصرف بمتوسط المخزن —
            # لا بسعر الشراء (البديل القديم خاص بالمخزون الذي لا طبقات له).
            unit = _avg_unit_cost(stock, product)
            chunks.append(
                {
                    "layer_id": None,
                    "warehouse_id": resolved.pk if resolved else None,
                    "quantity": remaining,
                    "unit_cost": unit,
                }
            )
            total += remaining * unit
            remaining = Decimal("0")
        if remaining > 0:
            # مخزون قديم بلا طبقات (أُدخل يدويًا قبل نظام الطبقات):
            # يُصرَف بسعر الشراء في حدود الرصيد القديم فقط.
            layered_before = _layered_quantity(company=company, branch=branch, product=product, warehouse=resolved) + (
                quantity - remaining
            )
            _guard_legacy_fallback(
                product=product,
                stock_quantity=stock.quantity,
                layered_quantity=layered_before,
                uncovered=remaining,
            )
            chunks.append(
                {
                    "layer_id": None,
                    "warehouse_id": resolved.pk if resolved else None,
                    "quantity": remaining,
                    "unit_cost": _legacy_unit_cost(product),
                }
            )
            total += remaining * _legacy_unit_cost(product)
    elif method == "AVG":
        unit = _avg_unit_cost(stock, product)
        chunks.append(
            {
                "layer_id": None,
                "warehouse_id": resolved.pk if resolved else None,
                "quantity": quantity,
                "unit_cost": unit,
            }
        )
        total = quantity * unit
    else:  # STD
        unit = standard_unit_cost(product)
        chunks.append(
            {
                "layer_id": None,
                "warehouse_id": resolved.pk if resolved else None,
                "quantity": quantity,
                "unit_cost": unit,
            }
        )
        total = quantity * unit

    total = total.quantize(CENT, rounding=ROUND_HALF_UP)
    if method == "AVG" and stock.quantity == quantity and stock.book_value != total:
        # L-040: نفاد الرصيد — يُصرف ما تبقّى في القيمة الدفترية بالضبط
        # فيُصفّى فرق تقريب المتوسط بدل أن يبقى قرشًا معلّقًا.
        total = stock.book_value
        if chunks:
            chunks[-1]["unit_cost"] = (
                (total / quantity).quantize(COST4, rounding=ROUND_HALF_UP) if quantity else Decimal("0")
            )
    elif (
        method in ("FIFO", "STD")
        and stock.quantity == quantity
        and stock.book_value
        and stock.book_value != total
        # امتصاص فرق تقريب فقط: قرش واحد لكل طبقة مستهلكة كحد أقصى.
        # أي فرق أكبر مبلغ حقيقي (قيمة دفترية متأخرة أو طبقة ناقصة)
        # فلا يُحمَّل على القيمة الدفترية ولا يغيّر تكلفة الصرف.
        and abs(stock.book_value - total) <= CENT * max(1, len(chunks))
    ):
        # FIFO/STD: نفاد الرصيد — يُصفّى فرق التقريب المتراكم بين القيمة
        # الدفترية (تقريب لكل استلام) ومجموع الطبقات (أربع خانات).
        # الفرق يُحمَّل على الشريحة الأخيرة في تكلفتها وحدها حتى يبقى مجموع
        # الشرائح مساويًا للمبلغ المصروف فعلًا.
        diff = stock.book_value - total
        total = stock.book_value
        if chunks:
            last = chunks[-1]
            last_quantity = Decimal(str(last["quantity"]))
            if last_quantity:
                last_amount = last_quantity * Decimal(str(last["unit_cost"])) + diff
                last["unit_cost"] = (last_amount / last_quantity).quantize(COST4, rounding=ROUND_HALF_UP)
    stock.quantity -= quantity
    new_book_value = (
        Decimal("0") if stock.quantity == 0 else (stock.book_value - total).quantize(CENT, rounding=ROUND_HALF_UP)
    )
    _guard_book_value_floor(stock=stock, product=product, new_value=new_book_value, method=method)
    stock.book_value = new_book_value
    update_fields = ["quantity", "book_value"]
    if method == "AVG" and stock.quantity == 0:
        # L-040: مسار الصرف التفصيلي كان يُصفّر القيمة الدفترية عند النفاد
        # ويترك متوسط التكلفة على آخر رقم (١٠٧ لرصيد صفري)، بخلاف مسار
        # الصرف المجمّع الذي يُصفّره. رصيد صفري بمتوسط ١٠٧ يقرأه أي تقرير
        # أو تخفيض NRV لاحق كأن للصف قيمة — يُصفَّر هنا كذلك.
        stock.average_cost = Decimal("0")
        update_fields.append("average_cost")
    stock.save(update_fields=update_fields)
    avg_unit = (total / quantity).quantize(COST4, rounding=ROUND_HALF_UP) if quantity else Decimal("0")
    _log_movement(
        company=company,
        branch=branch,
        product=product,
        kind=kind,
        quantity=-quantity,
        unit_cost=avg_unit,
        source_type=source_type,
        source_id=source_id,
        created_by=created_by,
        warehouse=resolved,
        location=location,
        movement_date=movement_date,
        layer_breakdown=chunks,
    )
    return total, chunks


@transaction.atomic
def consume_stock(
    *,
    company,
    branch,
    product,
    quantity,
    kind=StockMovement.Kind.SALE,
    source_type="",
    source_id="",
    created_by=None,
    warehouse=None,
    location=None,
    allow_inactive_warehouse=False,
    batch=None,
    serials=None,
    movement_date=None,
    layer_source=None,
    strict_layers=False,
) -> Decimal:
    """صرف كمية — يعيد إجمالي التكلفة (COGS) حسب طريقة المنتج.

    layer_source=(source_type, source_id): صرف من طبقات مستند بعينه لا من
    أقدم طبقة في المخزن — مسار عكس الاستلام/المرتجع. strict_layers: بلا
    سقوط على سعر الشراء إن لم تكفِ طبقات المستند.
    """
    total, _ = _consume_detail(
        company=company,
        branch=branch,
        product=product,
        quantity=quantity,
        kind=kind,
        source_type=source_type,
        source_id=source_id,
        created_by=created_by,
        warehouse=warehouse,
        location=location,
        allow_inactive_warehouse=allow_inactive_warehouse,
        batch=batch,
        serials=serials,
        layer_source=layer_source,
        strict_layers=strict_layers,
        movement_date=movement_date,
    )
    return total


@transaction.atomic
def consume_stock_detail(
    *,
    company,
    branch,
    product,
    quantity,
    kind=StockMovement.Kind.SALE,
    source_type="",
    source_id="",
    created_by=None,
    warehouse=None,
    location=None,
    allow_inactive_warehouse=False,
    batch=None,
    serials=None,
    movement_date=None,
):
    """صرف كمية مع تفصيل الشرائح المستهلَكة — للعكس الدقيق لاحقًا.

    يعيد (الإجمالي، breakdown) حيث breakdown قائمة قابلة للحفظ
    JSON: [{layer_id, warehouse_id, quantity (نص), unit_cost (نص)}]
    — warehouse_id مخزن الصرف (None للصف القديم بلا مخزن) حتى
    يعود العكس إليه بعينه حتى بلا طبقة.
    """
    total, chunks = _consume_detail(
        company=company,
        branch=branch,
        product=product,
        quantity=quantity,
        kind=kind,
        source_type=source_type,
        source_id=source_id,
        created_by=created_by,
        warehouse=warehouse,
        location=location,
        allow_inactive_warehouse=allow_inactive_warehouse,
        batch=batch,
        serials=serials,
        movement_date=movement_date,
    )
    breakdown = []
    for chunk in chunks:
        row = {
            "layer_id": chunk["layer_id"],
            "warehouse_id": chunk["warehouse_id"],
            "quantity": str(chunk["quantity"]),
            "unit_cost": str(chunk["unit_cost"]),
        }
        if chunk.get("batch_id") is not None:
            row["batch_id"] = chunk["batch_id"]
        if chunk.get("serial_id") is not None:
            row["serial_id"] = chunk["serial_id"]
        breakdown.append(row)
    return total, breakdown


@transaction.atomic
def consume_stock_at_cost(
    *,
    company,
    branch,
    product,
    quantity,
    unit_cost,
    kind=StockMovement.Kind.ADJUSTMENT_LOSS,
    source_type="",
    source_id="",
    created_by=None,
    warehouse=None,
    location=None,
    allow_inactive_warehouse=False,
    batch=None,
    entry_date=None,
    layer_source=None,
    movement_date=None,
    return_breakdown=False,
) -> Decimal:
    """صرف كمية بتكلفة وحدة محددة (عجز تشغيلة بعينها) — يعيد الإجمالي.

    السياسة: عجز تشغيلة محددة يُكلَّف بتكلفة وحدة التشغيلة نفسها لا
    بأقدم طبقة، وتبقى قيمة الطبقات/المتوسط مساوية لقيمة الأستاذ:
    - FIFO: تُستهلك طبقات بنفس تكلفة الوحدة أولًا (تحديد بعينه)؛
      وأي فرق بين تكلفة الصرف والقيمة الدفترية للطبقات المصروفة
      يُرحَّل على 5100 فروق تكلفة — ولا تُعدَّل تكلفة طبقات استلامات
      أخرى لا علاقة لها بالمستند.
    layer_source: (source_type, source_id) لتقييد الاستهلاك بطبقات
      مستند بعينه (عكس مستند) لا أقدم/أرخص طبقة في المخزن.
    - AVG: يُعاد حساب المتوسط بحيث تنقص قيمة الرصيد بمقدار الصرف.
    - STD: القيمة الدفترية للمخزون هي المعيارية، فيُصرف بها (فرق
      تكلفة التشغيلة عن المعيارية لا يدخل قيمة المخزون أصلًا).
    """
    movement_date = movement_date or entry_date
    quantity = Decimal(str(quantity))
    unit_cost = Decimal(str(unit_cost))
    # تفصيل الشرائح بنفس شكل ``consume_stock_detail`` بالحرف
    # ({layer_id, warehouse_id, quantity, unit_cost[, batch_id]}) حتى يقرأ
    # العكس شكلًا واحدًا مهما كان مسار الصرف. بلا هذا التفصيل كان عجز
    # التشغيلة يُصرف بلا أثر قابل للعكس، فيُرفض عكس التسوية نهائيًا.
    chunks: list = []
    if quantity <= 0:
        raise ValueError("كمية الصرف يجب أن تكون أكبر من صفر.")
    if unit_cost < 0:
        raise ValueError("تكلفة الصرف لا يمكن أن تكون سالبة.")
    _assert_serial_whole(product, quantity)
    resolved = _resolve_warehouse(company, branch, warehouse, allow_inactive=allow_inactive_warehouse)
    if location is not None and location.warehouse_id != (resolved.pk if resolved else None):
        raise ValueError("موقع التخزين لا ينتمي إلى مخزن الصرف.")
    stock = _get_stock(company, branch, product, warehouse=resolved)
    if stock.quantity < quantity:
        layered_total = _layered_quantity(company=company, branch=branch, product=product, warehouse=resolved)
        legacy_total = stock.quantity - layered_total
        if legacy_total < 0:
            legacy_total = Decimal("0")
        raise ValueError(
            f"الكمية المتاحة من {product.name} غير كافية (الطبقات {layered_total}، "
            f"رصيد قديم بلا طبقات {legacy_total}، المتاح {stock.quantity}، المطلوب {quantity})."
        )
    method = resolve_cost_method(company, product)
    if method == "STD":
        unit_cost = standard_unit_cost(product)
    total = (quantity * unit_cost).quantize(CENT, rounding=ROUND_HALF_UP)
    cost_variance = Decimal("0")

    if method == "FIFO":
        layers_qs = _layer_filter(
            company=company,
            branch=branch,
            product=product,
            warehouse=resolved,
            **({} if batch is None else {"batch": batch}),
        )
        if layer_source is not None:
            layers_qs = layers_qs.filter(source_type=layer_source[0], source_id=str(layer_source[1]))
        layers = list(layers_qs.select_for_update().filter(quantity__gt=0).order_by(_layer_date_expr(), "id"))
        # طبقات بنفس تكلفة التشغيلة أولًا، ثم الأقدم.
        layers.sort(key=lambda layer: layer.unit_cost != unit_cost)
        remaining = quantity
        removed_value = Decimal("0")
        Decimal("0")
        for layer in layers:
            if remaining <= 0:
                break
            take = min(layer.quantity, remaining)
            removed_value += take * layer.unit_cost
            chunk = {
                "layer_id": layer.pk,
                "warehouse_id": layer.warehouse_id,
                "quantity": take,
                "unit_cost": layer.unit_cost,
            }
            if layer.batch_id is not None:
                chunk["batch_id"] = layer.batch_id
            chunks.append(chunk)
            layer.quantity -= take
            layer.save(update_fields=["quantity"])
            remaining -= take
        if remaining > 0:
            # مخزون قديم بلا طبقات: قيمته الدفترية بسعر الشراء في حدود
            # الرصيد القديم فقط.
            layered_before = _layered_quantity(company=company, branch=branch, product=product, warehouse=resolved) + (
                quantity - remaining
            )
            _guard_legacy_fallback(
                product=product,
                stock_quantity=stock.quantity,
                layered_quantity=layered_before,
                uncovered=remaining,
            )
            chunks.append(
                {
                    "layer_id": None,
                    "warehouse_id": resolved.pk if resolved else None,
                    "quantity": remaining,
                    "unit_cost": _legacy_unit_cost(product),
                }
            )
            removed_value += remaining * _legacy_unit_cost(product)
        diff = total - removed_value.quantize(CENT, rounding=ROUND_HALF_UP)
        if diff != 0:
            # فرق بين تكلفة الصرف والقيمة الدفترية المصروفة فعليًا:
            # فرق تكلفة حقيقي يُرحَّل على 5100 بعد حفظ الحركة، سواء
            # بقيت طبقات أو لأ — ولا تُعدَّل تكلفة طبقات استلامات أخرى.
            cost_variance = diff
    elif method == "AVG":
        remaining_qty = stock.quantity - quantity
        remaining_value = stock.book_value - total
        if remaining_qty > 0:
            if remaining_value < 0:
                raise ValueError(f"تكلفة تشغيلة {product.name} ({unit_cost}) تتجاوز قيمة رصيده — راجع بيانات التشغيلة.")
            stock.average_cost = (remaining_value / remaining_qty).quantize(COST4, rounding=ROUND_HALF_UP)
        elif remaining_qty == 0:
            # L-040: عند النفاد يُصرف ما تبقّى في القيمة الدفترية بالضبط،
            # فيُصفّى فرق تقريب المتوسط ولا يبقى قرش معلّق بين 1200 والمخزون.
            total = stock.book_value
            stock.average_cost = Decimal("0")
        else:
            raise ValueError(f"الكمية المتاحة من {product.name} غير كافية.")

    stock.quantity -= quantity
    # L-040: القيمة الدفترية تنقص بالمبلغ المرحّل على 1200 في كل الطرق —
    # كانت تنقص للمتوسط وحده، فيبقى book_value أعلى من رصيد 1200 بعد أي
    # عجز/تسوية FIFO ويظهر فرق دائم في تقرير المطابقة.
    new_book_value = (
        Decimal("0") if stock.quantity == 0 else (stock.book_value - total).quantize(CENT, rounding=ROUND_HALF_UP)
    )
    _guard_book_value_floor(stock=stock, product=product, new_value=new_book_value, method=method)
    stock.book_value = new_book_value
    stock.save(update_fields=["quantity", "average_cost", "average_cost_initialized", "book_value"])
    _log_movement(
        company=company,
        branch=branch,
        product=product,
        kind=kind,
        quantity=-quantity,
        unit_cost=unit_cost,
        source_type=source_type,
        source_id=source_id,
        created_by=created_by,
        warehouse=resolved,
        location=location,
        movement_date=movement_date,
        layer_breakdown=chunks,
    )
    if cost_variance != 0:
        _post_cost_variance_journal(
            company=company,
            branch=branch,
            product=product,
            amount=cost_variance,
            quantity=quantity,
            unit_cost=unit_cost,
            source_type=source_type,
            source_id=source_id,
            created_by=created_by,
            entry_date=entry_date,
        )
    if not chunks:
        # AVG/STD: لا طبقات تُفكَّك، فالشريحة الواحدة تكفي للعكس (الكمية
        # والمخزن وتكلفة الوحدة الفعلية المصروفة).
        chunks.append(
            {
                "layer_id": None,
                "warehouse_id": resolved.pk if resolved else None,
                "quantity": quantity,
                "unit_cost": (total / quantity).quantize(COST4, rounding=ROUND_HALF_UP),
            }
        )
    if return_breakdown:
        return total, [
            {
                "layer_id": chunk["layer_id"],
                "warehouse_id": chunk["warehouse_id"],
                "quantity": str(chunk["quantity"]),
                "unit_cost": str(chunk["unit_cost"]),
                **({"batch_id": chunk["batch_id"]} if chunk.get("batch_id") is not None else {}),
            }
            for chunk in chunks
        ]
    return total


def reverse_cost_variance_journals(*, company, source_type, source_id, created_by=None, entry_date=None, reason=""):
    """عكس قيود فرق التكلفة (5100) الخاصة بمستند بعينه — بنفس فروعه.

    العكس يقيد العكس المعاكس لكل سطر (مدين/دائن متبادلان) بنفس الحساب
    والفرع، فتُصفَّر فروق المستند في 5100 وتعود 1200 لقيمتها الدفترية.
    يُستدعى من مسارات عكس المستندات التي قد تكون أنشأت فرق تكلفة.
    """

    from accounting.models import JournalEntry
    from accounting.services import post_journal
    from audit.models import AuditLog
    from audit.services import log_action

    if not source_type or source_id in (None, ""):
        return []
    prefix = f"{source_type}:{source_id}:"
    originals = list(
        JournalEntry.objects.filter(
            company=company, source_type="stock_cost_variance", source_id__startswith=prefix
        ).order_by("id")
    )
    if not originals:
        return []
    already = set(
        JournalEntry.objects.filter(
            company=company,
            source_type="stock_cost_variance_reversal",
            source_id__in=[entry.source_id for entry in originals],
        ).values_list("source_id", flat=True)
    )
    created = []
    for entry in originals:
        if entry.source_id in already:
            continue
        lines = [
            {
                "account": line.account,
                "branch": line.branch,
                "debit": line.credit,
                "credit": line.debit,
            }
            for line in entry.lines.select_related("account", "branch").all()
        ]
        reversal = post_journal(
            company=company,
            entry_date=entry_date or clock_today(),
            description=f"عكس فرق تكلفة صرف — {entry.description}",
            source_type="stock_cost_variance_reversal",
            source_id=entry.source_id,
            lines=lines,
            created_by=created_by,
            branch=entry.branch,
        )
        log_action(
            user=created_by,
            company=company,
            branch=entry.branch,
            action=AuditLog.Action.REVERSE,
            resource_type="stock_cost_variance",
            object_id=reversal.pk,
            label=f"عكس فرق تكلفة صرف {entry.source_id}",
            details={
                "reason": reason,
                "original_entry": entry.number or str(entry.pk),
                "reversal_entry": reversal.number or str(reversal.pk),
            },
        )
        created.append(reversal)
    return created


def assert_stock_not_restored(*, company, source_type, source_id, kind):
    """حارس مستوى المستند: يرفع ValueError لو الحركة أُعيدت للمخزون قبل كده.

    يُستدعى مرة واحدة قبل حلقة أسطر المستند (عكس فاتورة، مرتجع، إلغاء
    تسليم، عكس صرفية مواد). الاستدعاء داخل الحلقة كان يمنع أي مستند بأكثر
    من سطر: السطر الأول يُنشئ حركة الاستعادة، والثاني يجدها بنفس المصدر
    فيرفع — فالمستند كله يتراجع.
    """
    if not source_type or source_id in (None, ""):
        return
    if StockMovement.objects.filter(
        company=company, source_type=source_type, source_id=str(source_id), kind=kind
    ).exists():
        raise ValueError("هذه الحركة أُعيدت إلى المخزون بالفعل — لا تُعاد مرتين.")


@transaction.atomic
def restore_stock_layers(
    *,
    company,
    branch,
    product,
    breakdown,
    kind=StockMovement.Kind.SALES_RETURN,
    source_type="",
    source_id="",
    created_by=None,
    warehouse=None,
    movement_date=None,
) -> list[dict]:
    """إعادة شرائح مستهلَكة بعينها (عكس صرف): طبقة FIFO المستهلَكة
    تُزاد كميتها كما كانت فيبقى ترتيبها وتكلفتها، لا طبقة جديدة
    بمتوسط مخلوط. شريحة بلا layer_id (مخزون قديم/AVG/STD) أو
    طبقتها حُذفت تعود كاستلام بتكلفتها الأصلية عبر receive_stock
    إلى مخزنها المحفوظ warehouse_id بعينه (لا الافتراضي)؛
    والتفصيل القديم بلا warehouse_id يبقى على السلوك الحالي.

    حارس التكرار ليس هنا: يُستدعى `assert_stock_not_restored` مرة واحدة
    قبل حلقة أسطر المستند، لأن الدالة تُنادى لكل سطر — والحارس بمفتاح
    المصدر وحده كان يرفع على السطر الثاني بعد أن رجّع الأول مخزونه.

    `warehouse`: المخزن المستلم عند إرجاع كمية إلى مخزن غير مخزن الصرف
    الأصلي (مرتجع صرفية مواد مشروع مثلًا). عند تمريره تُستلم كل شريحة
    كطبقة في ذلك المخزن بتكلفتها المحفوظة، لا تُضاف لطبقة أصلية في
    مخزن آخر — فطبقة بمخزنين تكسر رصيد كل مخزن وترتيب FIFO.
    تُعيد الشرائح كما استُعيدت فعلًا (layer_id الفعلي أو None لمسار
    AVG/STD، والكمية والتكلفة والمخزن) — يُحفظ هذا التفصيل في مستند
    الإرجاع ليعكس نفسه لاحقًا بخصم الطبقات نفسها لا بـFIFO عام.
    movement_date: تاريخ المستند/العكس تُسجَّل به حركة المخزون — طبقة
    تعود لطبقتها أو كطبقة جديدة على السواء؛ فارغ = تاريخ الإنشاء.
    """
    restored: list[dict] = []
    for chunk in breakdown:
        quantity = Decimal(str(chunk["quantity"]))
        unit_cost = Decimal(str(chunk["unit_cost"]))
        _assert_serial_whole(product, quantity)
        layer_id = chunk.get("layer_id")
        # سيريال الشريحة (إن كانت موسومة): طبقة تُعاد إنشاؤها تحمل سيريالها
        # فتُصرف وحدها في البيع التالي (تكلفة بعينها).
        serial_arg = None
        if chunk.get("serial_id") is not None:
            from .models import ProductSerial

            serial_arg = ProductSerial.objects.filter(pk=chunk["serial_id"], company=company).first()
        warehouse_arg, warehouse_stored = _breakdown_warehouse_arg(chunk)
        if warehouse is not None:
            # مخزن مستلم محدد: الاستلام فيه دائمًا، لا في مخزن الشريحة.
            original_batch_id = None
            if chunk.get("batch_id") is not None:
                original_batch_id = chunk["batch_id"]
            elif chunk.get("layer_id"):
                original_batch_id = (
                    StockCostLayer.objects.filter(pk=chunk["layer_id"]).values_list("batch_id", flat=True).first()
                )
            from .models import ProductBatch

            receive_stock(
                company=company,
                branch=branch,
                product=product,
                quantity=quantity,
                unit_cost=unit_cost,
                kind=kind,
                source_type=source_type,
                source_id=source_id,
                created_by=created_by,
                warehouse=warehouse,
                batch=(ProductBatch.objects.filter(pk=original_batch_id).first() if original_batch_id else None),
                # سيريال الشريحة يُمرَّر هنا أيضًا كما في فرعي الإرجاع الآخرين:
                # إسقاطه كان يُنشئ طبقة بلا سيريال في المخزن المستلم، فتُصرف
                # بترتيب FIFO لا بالتكلفة بعينها عند إعادة بيع نفس السيريال.
                serial=serial_arg,
                movement_date=movement_date,
            )
            # الطبقة أُنشئت في المخزن المستلم — تُحفظ الشريحة بلا معرّف طبقة
            # أصلي (الطبقة الأصلية في مخزن آخر) وبمخزنها الصحيح، فيخصمها
            # العكس بتكلفتها من المخزن نفسه.
            restored.append(
                {
                    "layer_id": None,
                    "quantity": str(quantity),
                    "unit_cost": str(unit_cost),
                    "warehouse_id": _restored_warehouse_id(
                        company=company,
                        branch=branch,
                        warehouse=warehouse,
                        allow_inactive=False,
                    ),
                }
            )
            continue
        if layer_id is None:
            receive_stock(
                company=company,
                branch=branch,
                product=product,
                quantity=quantity,
                unit_cost=unit_cost,
                kind=kind,
                source_type=source_type,
                source_id=source_id,
                created_by=created_by,
                warehouse=warehouse or warehouse_arg,
                allow_inactive_warehouse=warehouse_stored,
                serial=serial_arg,
                movement_date=movement_date,
            )
            restored.append(
                {
                    "layer_id": None,
                    "quantity": str(quantity),
                    "unit_cost": str(unit_cost),
                    "warehouse_id": _restored_warehouse_id(
                        company=company,
                        branch=branch,
                        warehouse=warehouse or warehouse_arg,
                        allow_inactive=warehouse_stored,
                    ),
                }
            )
            continue
        layer = (
            StockCostLayer.objects.select_for_update()
            .filter(pk=layer_id, company=company, branch=branch, product=product)
            .first()
        )
        if layer is None:
            # الطبقة حُذفت بعد الصرف — إعادة كطبقة جديدة بتكلفتها
            # الأصلية في مخزنها المحفوظ خير من فقدان الكمية أو
            # خلطها بمتوسط أو إيداعها في المخزن الافتراضي.
            receive_stock(
                company=company,
                branch=branch,
                product=product,
                quantity=quantity,
                unit_cost=unit_cost,
                kind=kind,
                source_type=source_type,
                source_id=source_id,
                created_by=created_by,
                warehouse=warehouse_arg,
                allow_inactive_warehouse=warehouse_stored,
                serial=serial_arg,
                movement_date=movement_date,
            )
            restored.append(
                {
                    "layer_id": None,
                    "quantity": str(quantity),
                    "unit_cost": str(unit_cost),
                    "warehouse_id": _restored_warehouse_id(
                        company=company,
                        branch=branch,
                        warehouse=warehouse_arg,
                        allow_inactive=warehouse_stored,
                    ),
                }
            )
            continue
        layer.quantity += quantity
        if warehouse is not None and layer.warehouse_id != warehouse.pk:
            layer.warehouse = warehouse
            layer.save(update_fields=["quantity", "warehouse"])
        else:
            layer.save(update_fields=["quantity"])
        stock = _get_stock(company, branch, product, warehouse=warehouse or layer.warehouse)
        # L-040: القيمة الدفترية تعود بمقدار قيمة القيد المعكوس نفسه.
        restored_value = (quantity * unit_cost).quantize(CENT, rounding=ROUND_HALF_UP)
        stock.book_value = (stock.book_value + restored_value).quantize(CENT, rounding=ROUND_HALF_UP)
        stock.quantity += quantity
        stock.save(update_fields=["quantity", "book_value"])
        _log_movement(
            company=company,
            branch=branch,
            product=product,
            kind=kind,
            quantity=quantity,
            unit_cost=unit_cost,
            source_type=source_type,
            source_id=source_id,
            created_by=created_by,
            warehouse=layer.warehouse,
            movement_date=movement_date,
        )
        restored.append(
            {
                "layer_id": layer.pk,
                "quantity": str(quantity),
                "unit_cost": str(unit_cost),
                "warehouse_id": layer.warehouse_id,
            }
        )
    return restored


@transaction.atomic
def restore_stock(
    *,
    company,
    branch,
    product,
    quantity,
    unit_cost,
    kind=StockMovement.Kind.SALES_RETURN,
    source_type="",
    source_id="",
    created_by=None,
    warehouse=None,
    location=None,
    movement_date=None,
) -> dict:
    """إعادة كمية للمخزون بتكلفة وحدة معروفة (مرتجع/عكس) — كاستلام موثّق.

    movement_date: تاريخ المستند/العكس تُسجَّل به حركة المخزون؛
    فارغ = تاريخ الإنشاء (السلوك القديم).
    """
    return receive_stock(
        company=company,
        branch=branch,
        product=product,
        quantity=quantity,
        unit_cost=unit_cost,
        kind=kind,
        source_type=source_type,
        source_id=source_id,
        created_by=created_by,
        warehouse=warehouse,
        location=location,
        movement_date=movement_date,
    )


@transaction.atomic
def transfer_stock(
    *,
    company,
    from_branch,
    to_branch,
    product,
    quantity,
    source_type="",
    source_id="",
    created_by=None,
    from_warehouse=None,
    to_warehouse=None,
    batch=None,
    to_batch=None,
    from_source_type=None,
    from_source_id=None,
    detail=False,
    strict_layers=False,
    unit_cost_override=None,
    entry_date=None,
    movement_date=None,
    trace_fifo=False,
    fifo_reverse_trace=None,
    partial_reverse_trace=False,
    from_layer_ids=None,
) -> Decimal:
    """نقل كمية + تكلفتها بين فرعين — أو بين مخزنين في نفس الفرع.

    نفس الفرع يتطلب مخزنين مختلفين (وإلا فلا نقل)؛ إجمالي الفرع
    لا يتغير، والطبقات تنتقل من مخزن لآخر.
    from_layer_ids: طبقات المصدر المقصودة بعينها (عكس مستند): تُستهلك
    هي وحدها بترتيبها وبـstrict_layers — لا أقدم طبقة في المخزن.
    يعيد إجمالي التكلفة المنقولة.
    """
    movement_date = movement_date or entry_date
    _assert_serial_whole(product, quantity, label="كمية التحويل")
    resolved_from = _resolve_warehouse(company, from_branch, from_warehouse)
    resolved_to = _resolve_warehouse(company, to_branch, to_warehouse)
    if from_branch.pk == to_branch.pk:
        if (resolved_from is None and resolved_to is None) or (
            resolved_from is not None and resolved_from.pk == (resolved_to.pk if resolved_to else None)
        ):
            raise ValueError("مخزن المصدر والوجهة هما نفس المخزن.")
    method = resolve_cost_method(company, product)
    fifo_trace = trace_fifo and method == "FIFO"
    if fifo_reverse_trace and not fifo_trace:
        raise ValueError("لا يمكن عكس التحويل بعد تغيير طريقة تقييم المخزون.")
    restore_by_id = {row["destination_layer_id"]: row for row in fifo_reverse_trace or []}
    if unit_cost_override is not None and not restore_by_id:
        # عكس تحويل: القيمة المحفوظة في مستند التحويل (أو القيمة الدفترية
        # الأصلية عند وجود فرق تكلفة سابق) هي التكلفة، لا متوسط الوجهة
        # الحالي ولا أقدم طبقة فيها.
        override_unit = Decimal(str(unit_cost_override))
        total = consume_stock_at_cost(
            company=company,
            branch=from_branch,
            product=product,
            quantity=Decimal(str(quantity)),
            unit_cost=override_unit,
            kind=StockMovement.Kind.TRANSFER_OUT,
            source_type=source_type,
            source_id=source_id,
            created_by=created_by,
            warehouse=resolved_from,
            entry_date=entry_date,
            layer_source=((from_source_type, from_source_id) if from_source_type else None),
        )
        chunks = [
            {
                "layer_id": None,
                "warehouse_id": resolved_from.pk if resolved_from else None,
                "quantity": Decimal(str(quantity)),
                "unit_cost": override_unit,
            }
        ]
    else:
        total, chunks = _consume_detail(
            company=company,
            branch=from_branch,
            product=product,
            quantity=quantity,
            kind=StockMovement.Kind.TRANSFER_OUT,
            source_type=source_type,
            source_id=source_id,
            created_by=created_by,
            warehouse=resolved_from,
            batch=batch,
            layer_source=((from_source_type, from_source_id) if from_source_type else None),
            layer_ids=(restore_by_id.keys() if restore_by_id else from_layer_ids),
            strict_layers=strict_layers or bool(restore_by_id) or bool(from_layer_ids),
            # تاريخ الحركة لكل طريقة تكلفة: كان يُمرَّر لـFIFO وحده، فحركة
            # الخروج في المتوسط المرجّح تبقى بلا تاريخ وتُقرأ بتاريخ إنشائها
            # — تقرير مخزن تاريخي يرى الداخل بلا خارجه (بند ٢، ٢٦ ديسمبر).
            movement_date=movement_date,
        )
    if restore_by_id and partial_reverse_trace:
        # إرجاع جزئي: الشرائح مجموعة فرعية من الدليل، كل واحدة بكمية لا
        # تتجاوز كميتها في الدليل وبنفس التكلفة، والمجموع = الكمية المطلوبة.
        used = {chunk["layer_id"] for chunk in chunks}
        if (
            not used
            or not used <= restore_by_id.keys()
            or any(
                chunk["quantity"] > Decimal(restore_by_id[chunk["layer_id"]]["quantity"])
                or chunk["unit_cost"] != Decimal(restore_by_id[chunk["layer_id"]]["unit_cost"])
                for chunk in chunks
            )
        ):
            raise ValueError("كمية أو تكلفة طبقات التحويل الأصلية تغيّرت — راجع الحركات اللاحقة قبل العكس.")
        if sum((Decimal(str(chunk["quantity"])) for chunk in chunks), Decimal("0")) != Decimal(str(quantity)):
            raise ValueError("إرجاع جزئي لا يغطي الكمية المطلوبة من طبقات التحويل الأصلية.")
    elif restore_by_id:
        # لا يكفي أن تتطابق الكمية الإجمالية: كل شريحة تعود بتكلفتها الأصلية.
        used = {chunk["layer_id"] for chunk in chunks}
        if used != restore_by_id.keys() or any(
            chunk["quantity"] != Decimal(restore_by_id[chunk["layer_id"]]["quantity"])
            or chunk["unit_cost"] != Decimal(restore_by_id[chunk["layer_id"]]["unit_cost"])
            for chunk in chunks
        ):
            raise ValueError("كمية أو تكلفة طبقات التحويل الأصلية تغيّرت — راجع الحركات اللاحقة قبل العكس.")
    source_layers = (
        StockCostLayer.objects.in_bulk(chunk["layer_id"] for chunk in chunks if chunk["layer_id"] is not None)
        if fifo_trace and not restore_by_id
        else {}
    )
    exact_total = sum(
        (Decimal(str(chunk["quantity"])) * Decimal(str(chunk["unit_cost"])) for chunk in chunks), Decimal("0")
    )
    dest_stock = _get_stock(company, to_branch, product, warehouse=resolved_to)
    # طبقة وجهة لكل شريحة دائمًا وبفرع/مخزن الوجهة — أيًا كانت
    # الطريقة، حتى لا يصل المخزون بلا طبقات تكلفة (ملحق 4.2).
    layers_moved = []
    for chunk in chunks:
        original = restore_by_id.get(chunk["layer_id"])
        if original is not None and original["source_layer_id"] is not None:
            # الاحتفاظ بمعرّف طبقة المصدر يعيد ترتيب الطبقات في اليوم نفسه أيضًا.
            layer = (
                StockCostLayer.objects.select_for_update()
                .filter(
                    pk=original["source_layer_id"],
                    company=company,
                    branch=to_branch,
                    warehouse=resolved_to,
                    product=product,
                    batch_id=original["source_batch_id"],
                    unit_cost=chunk["unit_cost"],
                )
                .first()
            )
            if (
                layer is None
                or (layer.received_date or timezone.localdate(layer.created_at)).isoformat()
                != original["received_date"]
            ):
                raise ValueError("طبقة المصدر الأصلية تغيّرت أو لم تعد موجودة — لا يمكن عكس التحويل بدقة.")
            layer.quantity += chunk["quantity"]
            layer.save(update_fields=["quantity"])
            continue
        received_date = original["received_date"] if original is not None else movement_date
        layer = StockCostLayer.objects.create(
            company=company,
            branch=to_branch,
            warehouse=resolved_to,
            product=product,
            quantity=chunk["quantity"],
            unit_cost=chunk["unit_cost"],
            source_type=source_type,
            source_id=str(source_id),
            batch=to_batch,
            received_date=_movement_date(received_date),
        )
        if fifo_trace and not restore_by_id:
            source = source_layers.get(chunk["layer_id"])
            effective = (source.received_date or timezone.localdate(source.created_at)) if source else None
            layers_moved.append(
                {
                    "source_layer_id": chunk["layer_id"],
                    "destination_layer_id": layer.pk,
                    "source_batch_id": source.batch_id if source else None,
                    "quantity": str(chunk["quantity"]),
                    "unit_cost": str(chunk["unit_cost"]),
                    "received_date": effective.isoformat() if effective else None,
                }
            )
    if not fifo_trace:
        _align_layer_values(
            StockCostLayer.objects.filter(
                company=company,
                branch=to_branch,
                warehouse=resolved_to,
                product=product,
                source_type=source_type,
                source_id=str(source_id),
            ).order_by(_layer_date_expr(), "id"),
            exact_total,
        )
    if method == "AVG":
        avg_unit = (total / Decimal(str(quantity))).quantize(COST4, rounding=ROUND_HALF_UP)
        old_qty = dest_stock.quantity
        old_avg = _avg_unit_cost(dest_stock, product) if old_qty > 0 else Decimal("0")
        qty = Decimal(str(quantity))
        if old_qty + qty > 0:
            dest_stock.average_cost = ((old_qty * old_avg + qty * avg_unit) / (old_qty + qty)).quantize(
                COST4, rounding=ROUND_HALF_UP
            )
        dest_stock.average_cost_initialized = True
    # L-040: النقل ينقل القيمة الدفترية مع الكمية — المصدر خُصم بالفعل
    # داخل consume_stock_at_cost، والوجهة تزيد بالمبلغ المرحَّل نفسه.
    dest_stock.book_value = (dest_stock.book_value + total).quantize(CENT, rounding=ROUND_HALF_UP)
    dest_stock.quantity += Decimal(str(quantity))
    dest_stock.save(update_fields=["quantity", "average_cost", "average_cost_initialized", "book_value"])
    _log_movement(
        company=company,
        branch=to_branch,
        product=product,
        kind=StockMovement.Kind.TRANSFER_IN,
        quantity=Decimal(str(quantity)),
        unit_cost=(total / Decimal(str(quantity))).quantize(COST4, rounding=ROUND_HALF_UP),
        source_type=source_type,
        source_id=source_id,
        created_by=created_by,
        warehouse=resolved_to,
        movement_date=movement_date,
    )
    if detail:
        return {
            "total": total,
            "exact_total": exact_total,
            "rounding_difference": exact_total - total,
            "fifo_trace": layers_moved,
        }
    return total


def _align_layer_values(layers, target_total):
    """ضبط مجموع قيمة طبقات الوجهة على القيمة المرحّلة بالقرش.

    الفرق (كسر قرش من تكلفة الوحدة بأربع منازل) يُحمَّل على وحدة
    واحدة تُفصل من أكبر طبقة — نفس أسلوب فصل الوحدة الأخيرة عند
    الاستلام — فيساوي مجموع الطبقات الهدف بالقرش تمامًا.
    """
    rows = list(layers)
    if not rows:
        return
    current = sum((row.quantity * row.unit_cost for row in rows), Decimal("0"))
    difference = (Decimal(str(target_total)) - current).quantize(CENT, rounding=ROUND_HALF_UP)
    if difference == 0:
        return
    largest = max(rows, key=lambda row: (row.quantity, -row.pk))
    if largest.quantity > 1:
        largest.quantity -= 1
        largest.save(update_fields=["quantity"])
        StockCostLayer.objects.create(
            company=largest.company,
            branch=largest.branch,
            warehouse=largest.warehouse,
            product=largest.product,
            quantity=Decimal("1"),
            unit_cost=(largest.unit_cost + difference).quantize(COST4, rounding=ROUND_HALF_UP),
            source_type=largest.source_type,
            source_id=largest.source_id,
            batch=largest.batch,
            received_date=largest.received_date,
        )
    else:
        largest.unit_cost = (largest.unit_cost + difference).quantize(COST4, rounding=ROUND_HALF_UP)
        largest.save(update_fields=["unit_cost"])


@transaction.atomic
def remove_receipt_layers(
    *,
    company,
    branch,
    product,
    quantity,
    unit_cost,
    source_type,
    source_id,
    created_by=None,
    warehouse=None,
    insufficient_layer_message=None,
    removed_layers=None,
    movement_date=None,
    at_average=False,
    price_difference_out=None,
) -> Decimal:
    """إلغاء استلام: سحب الكمية المستلمة من المخزون.

    - FIFO: تُحذف طبقات ذلك الاستلام بعينها، ويُرفض إن كان جزء منها
      قد صُرف بالفعل (بِيع مثلًا).
    - AVG/STD: البضاعة قابلة للتبادل — يُسحب المبلغ بتكلفة الاستلام الأصلية
      ويُعاد حساب المتوسط (AVG) وفقًا لذلك.
    - at_average (AVG فقط): تُسحب الكمية بمتوسط المخزون الحالي، فيبقى
      المتوسط كما هو. مرتجع بضاعة قابلة للتبادل ليس إلغاءً للاستلام بل
      إخراج بضاعة بتكلفتها الدفترية؛ السحب بتكلفة الاستلام القديمة كان
      يحرّف المتوسط (١٠×١٠٠ + ١٠٠ تكلفة إضافية → متوسط ١١٠، ومرتجع
      وحدة بتكلفة ١٠٠ كان يجعل المتوسط ١١١.١١ والمخزون ١٠٠٠ بدل ٩٩٠).
      الفرق بين القيمة المسحوبة وتكلفة الاستلام لنفس الكمية يُعاد في
      price_difference_out (قائمة، موجب = خرجت بأعلى من سعر المورد)
      ليُرحَّل على 5100 فرق سعر — لا يُحمَّل على المخزون ولا على هامش
      البيع. عكس الاستلام (إلغاء فاتورة/إذن) يبقى بلا at_average لأنه
      يلغي ما أُضيف بالضبط.
    يعيد إجمالي قيمة الكمية المسحوبة. ويمكن للمرتجع حفظ شرائح FIFO
    بإرسال قائمة removed_layers لاستعادتها بعينها لاحقًا.
    """
    quantity = Decimal(str(quantity))
    unit_cost = Decimal(str(unit_cost))
    if quantity <= 0:
        raise ValueError("الكمية يجب أن تكون أكبر من صفر.")
    _assert_serial_whole(product, quantity)
    resolved = _resolve_warehouse(company, branch, warehouse)
    stock = _get_stock(company, branch, product, warehouse=resolved)
    if stock.quantity < quantity:
        raise ValueError(
            f"الكمية المتاحة من {product.name} غير كافية لإلغاء الاستلام (المتاح {stock.quantity}، المطلوب {quantity})."
        )
    method = resolve_cost_method(company, product)
    total = Decimal("0")
    if method == "FIFO":
        layers = list(
            _layer_filter(
                company=company,
                branch=branch,
                product=product,
                warehouse=resolved,
            )
            .select_for_update()
            .filter(
                source_type=source_type,
                source_id=str(source_id),
                quantity__gt=0,
            )
            .order_by(_layer_date_expr(), "id")
        )
        remaining_in_layers = sum((l.quantity for l in layers), Decimal("0"))
        if remaining_in_layers < quantity:
            raise ValueError(
                insufficient_layer_message
                or f"تم صرف جزء من الكمية المستلمة من {product.name} — لا يمكن إلغاء الاستلام."
            )
        remaining = quantity
        for layer in layers:
            if remaining <= 0:
                break
            take = min(layer.quantity, remaining)
            total += take * layer.unit_cost
            if removed_layers is not None:
                removed_layers.append({"layer_id": layer.pk, "quantity": str(take), "unit_cost": str(layer.unit_cost)})
            layer.quantity -= take
            layer.save(update_fields=["quantity"])
            remaining -= take
        total = total.quantize(CENT, rounding=ROUND_HALF_UP)
    elif method == "AVG" and at_average:
        # السحب بمتوسط المخزون الحالي: المتوسط لا يتغيّر، والفرق عن تكلفة
        # الاستلام فرق سعر يُرحَّل على 5100.
        old_qty = stock.quantity
        old_avg = _avg_unit_cost(stock, product)
        total = (quantity * old_avg).quantize(CENT, rounding=ROUND_HALF_UP)
        # الفرق = القيمة المسحوبة − تكلفة الاستلام لنفس الكمية. موجب يعني أن
        # البضاعة خرجت من المخزون بأعلى من سعر المورد (فرق يُحمَّل على 5100
        # مدينًا)، وسالب يعني أنها خرجت بأقل منه (5100 دائنًا).
        difference = ((old_avg - unit_cost) * quantity).quantize(CENT, rounding=ROUND_HALF_UP)
        if price_difference_out is not None and difference != 0:
            price_difference_out.append(
                {
                    "amount": difference,
                    "quantity": str(quantity),
                    "receipt_unit_cost": str(unit_cost),
                    "average_unit_cost": str(old_avg),
                }
            )
    else:
        total = (quantity * unit_cost).quantize(CENT, rounding=ROUND_HALF_UP)
        if method == "AVG":
            old_qty = stock.quantity
            old_avg = _avg_unit_cost(stock, product)
            new_qty = old_qty - quantity
            if total > (old_qty * old_avg).quantize(CENT, rounding=ROUND_HALF_UP) + CENT:
                raise ValueError(
                    f"قيمة الكمية المسحوبة من {product.name} ({total}) تتجاوز قيمة المخزون "
                    f"الحالية ({(old_qty * old_avg).quantize(CENT, rounding=ROUND_HALF_UP)}) — لا يمكن السحب بتكلفة الاستلام الأصلية."
                )
            if new_qty > 0 and old_qty > 0:
                stock.average_cost = ((old_qty * old_avg - total) / new_qty).quantize(COST4, rounding=ROUND_HALF_UP)
                if stock.average_cost < 0:
                    stock.average_cost = Decimal("0")
    # L-040: القيمة تخرج بمبلغ القيد نفسه، وتُصفّى عند نفاد الرصيد.
    new_book_value = (
        Decimal("0")
        if stock.quantity == quantity
        else (stock.book_value - total).quantize(CENT, rounding=ROUND_HALF_UP)
    )
    _guard_book_value_floor(stock=stock, product=product, new_value=new_book_value, method=method)
    stock.book_value = new_book_value
    stock.quantity -= quantity
    stock.save(update_fields=["quantity", "average_cost", "average_cost_initialized", "book_value"])
    _log_movement(
        company=company,
        branch=branch,
        product=product,
        kind=StockMovement.Kind.PURCHASE_RETURN,
        quantity=-quantity,
        unit_cost=(total / quantity).quantize(COST4, rounding=ROUND_HALF_UP) if quantity else Decimal("0"),
        source_type=source_type,
        source_id=source_id,
        created_by=created_by,
        warehouse=resolved,
        movement_date=movement_date,
    )
    return total


@transaction.atomic
def restore_receipt_layers(
    *,
    company,
    branch,
    product,
    quantity,
    unit_cost,
    source_type,
    source_id,
    created_by=None,
    warehouse=None,
    removed_layers=None,
    movement_date=None,
) -> Decimal:
    """عكس إزالة استلام بعينه: الكمية تعود لطبقتها الأصلية (FIFO)
    أو بتكلفتها الأصلية مع إعادة حساب المتوسط (AVG) — استعادة دقيقة
    لما أزاله remove_receipt_layers، لا طبقة جديدة بتاريخ اليوم."""
    quantity = Decimal(str(quantity))
    unit_cost = Decimal(str(unit_cost))
    if quantity <= 0:
        raise ValueError("الكمية يجب أن تكون أكبر من صفر.")
    _assert_serial_whole(product, quantity)
    method = resolve_cost_method(company, product)
    if method != "FIFO":
        restore_stock(
            company=company,
            branch=branch,
            product=product,
            quantity=quantity,
            unit_cost=unit_cost,
            kind=StockMovement.Kind.PURCHASE_RETURN,
            source_type=source_type,
            source_id=source_id,
            created_by=created_by,
            warehouse=warehouse,
            movement_date=movement_date,
        )
        return (quantity * unit_cost).quantize(CENT, rounding=ROUND_HALF_UP)
    resolved = _resolve_warehouse(company, branch, warehouse)
    stock = _get_stock(company, branch, product, warehouse=resolved)
    layers = list(
        _layer_filter(company=company, branch=branch, product=product, warehouse=resolved)
        .select_for_update()
        .filter(source_type=source_type, source_id=str(source_id))
        .order_by(_layer_date_expr(), "id")
    )
    if removed_layers:
        by_id = {layer.pk: layer for layer in layers}
        restored = []
        restored_qty = Decimal("0")
        created_total = Decimal("0")
        for part in removed_layers:
            chunk_qty = Decimal(part["quantity"])
            chunk_cost = Decimal(part["unit_cost"])
            if chunk_qty <= 0:
                raise ValueError("كمية غير صحيحة في طبقات المستند المحفوظة — راجع المستند قبل العكس.")
            layer = by_id.get(part.get("layer_id"))
            if layer is None:
                # الطبقة الأصلية اختفت (أو المستند قديم بلا معرّف طبقة):
                # تعود الكمية كطبقة جديدة بتكلفة المستند المحفوظة، بدل
                # مطابقة طبقة أخرى بالتكلفة والترتيب — المطابقة بالتكلفة
                # تختار طبقة قد تكون لمستند آخر بعد أي تعديل قيمة.
                receive_stock(
                    company=company,
                    branch=branch,
                    product=product,
                    quantity=chunk_qty,
                    unit_cost=chunk_cost,
                    kind=StockMovement.Kind.PURCHASE_RETURN,
                    source_type=source_type,
                    source_id=source_id,
                    created_by=created_by,
                    warehouse=warehouse,
                    movement_date=movement_date,
                )
                restored_qty += chunk_qty
                created_total += chunk_qty * chunk_cost
                continue
            # الطبقة تُطابق بهويتها (المعرّف) لا بتكلفتها: تعديل قيمة
            # المخزون على الطبقة نفسها لا يجعل عكس المستند يتعذّر.
            restored.append((layer, chunk_qty, chunk_cost))
            restored_qty += chunk_qty
        if restored_qty != quantity:
            raise ValueError("كميات طبقات المرتجع المحفوظة لا تطابق كمية بند المرتجع.")
    else:
        if len(layers) > 1:
            raise ValueError(
                "المرتجع القديم لا يحفظ توزيع الكمية على طبقات الاستلام المتعددة — راجع المخزون قبل العكس."
            )
        layer = (
            layers[0]
            if layers
            else StockCostLayer.objects.create(
                company=company,
                branch=branch,
                warehouse=resolved,
                product=product,
                quantity=Decimal("0"),
                unit_cost=unit_cost,
                source_type=source_type,
                source_id=str(source_id),
            )
        )
        restored = [(layer, quantity, unit_cost)]
    total = created_total
    layer_restored_qty = Decimal("0")
    layer_restored_value = Decimal("0")
    for layer, take, take_cost in restored:
        # الكمية تعود للطبقة نفسها بقيمة المستند المحفوظة، وتُعاد تكلفة
        # وحدتها كمتوسط داخل الطبقة (قيمتها القائمة + قيمة المستند):
        # فتزيد قيمة المخزون بمقدار القيد المعكوس بالضبط حتى لو رُفعت
        # تكلفة الطبقة بتعديل قيمة لاحق.
        new_quantity = layer.quantity + take
        if new_quantity > 0:
            layer.unit_cost = ((layer.quantity * layer.unit_cost + take * take_cost) / new_quantity).quantize(
                COST4, rounding=ROUND_HALF_UP
            )
        layer.quantity = new_quantity
        layer.save(update_fields=["quantity", "unit_cost"])
        total += take * take_cost
        layer_restored_qty += take
        layer_restored_value += take * take_cost
    # الكميات التي عادت كطبقات جديدة رفعها receive_stock بنفسه (كمية وقيمة)؛
    # تُضاف هنا الكميات التي عادت لطبقات قائمة فقط، وإلا تضاعف الرصيد.
    # والقيمة الدفترية تزيد بنفس قيمة الطبقة المستعادة: إسقاطها كان يرفع
    # الكمية والطبقة و1200 (بقيد العكس) ويترك book_value ناقصًا بمقدار
    # المستند المعكوس — فرق دائم بين الرقم المرصود والطبقات.
    if layer_restored_qty:
        stock.quantity += layer_restored_qty
        stock.book_value = (stock.book_value + layer_restored_value).quantize(CENT, rounding=ROUND_HALF_UP)
        stock.save(update_fields=["quantity", "book_value"])
    movement_unit_cost = (total / quantity).quantize(COST4, rounding=ROUND_HALF_UP)
    total = total.quantize(CENT, rounding=ROUND_HALF_UP)
    _log_movement(
        company=company,
        branch=branch,
        product=product,
        kind=StockMovement.Kind.PURCHASE_RETURN,
        quantity=quantity,
        unit_cost=movement_unit_cost,
        source_type=source_type,
        source_id=source_id,
        created_by=created_by,
        warehouse=resolved,
        movement_date=movement_date,
    )
    return total


# ---------------------------------------------------------------------------
# تخفيض قيمة المخزون لصافي القيمة البيعية (NRV)
# ---------------------------------------------------------------------------


@transaction.atomic
def apply_nrv_write_down(
    *,
    company,
    branch,
    product,
    nrv_per_unit,
    warehouse=None,
    serial=None,
    source_type="nrv_assessment",
    source_id="",
    created_by=None,
    movement_date=None,
) -> dict:
    """تخفيض تكلفة مخزون منتج إلى صافي القيمة البيعية للوحدة.

    النطاق: مخزن محدد، أو كل مخازن الفرع عند warehouse=None.
    - FIFO: كل طبقة متبقية تكلفتها أعلى من NRV تُخفَّض إلى NRV؛
      وكمية بلا طبقات (رصيد قديم) تُنشأ لها طبقة بسعر الشراء أولًا
      ثم تُخفَّض — فتُحسب تكلفتها لاحقًا من الطبقة لا من البديل.
    - AVG: متوسط كل رصيد أعلى من NRV يُخفَّض إلى NRV (ومتوسط صفر
      قديم يُضبط على NRV إن كان سعر الشراء أعلى منها).
    - STD: يُرفض — التكلفة المعيارية على مستوى المنتج لا الفرع.
    يُرفض بلا مخزون، وبقيمة بيعية سالبة، وإن لم يوجد ما يُخفَّض.
    يعيد الكمية والقيمة قبل/بعد ومبلغ التخفيض ولقطة ما قبل
    التخفيض (snapshot) لعكس دقيق عبر restore_nrv_write_down.
    """
    nrv = Decimal(str(nrv_per_unit))
    if nrv < 0:
        raise ValueError("صافي القيمة البيعية للوحدة لا يمكن أن يكون سالبًا.")
    method = resolve_cost_method(company, product)
    if method == "STD":
        raise ValueError(
            f"المنتج {product.name} بالتكلفة المعيارية — تخفيض NRV غير مدعوم له "
            "لأن تكلفته المعيارية ثابتة على مستوى المنتج في كل الفروع؛ "
            "عدّل التكلفة المعيارية للمنتج بدلًا من ذلك."
        )
    if serial is not None and (serial.company_id != company.pk or serial.product_id != product.pk):
        raise ValueError("سيريال التقييم لا ينتمي إلى هذا المنتج/الشركة.")
    resolved = _resolve_warehouse(company, branch, warehouse) if warehouse is not None else None
    stocks_qs = Stock.objects.select_for_update().filter(company=company, branch=branch, product=product)
    if warehouse is not None:
        stocks_qs = stocks_qs.filter(warehouse=resolved)
    stocks = [s for s in stocks_qs if s.quantity > 0]
    total_qty = sum((s.quantity for s in stocks), Decimal("0"))
    if total_qty <= 0:
        raise ValueError(f"لا يوجد مخزون من {product.name} في هذا النطاق — لا شيء لتقييمه أو تخفيضه.")

    snapshot = {"method": method, "nrv_per_unit": str(nrv), "layers": [], "stocks": []}
    book_before = Decimal("0")
    book_after = Decimal("0")

    if method == "FIFO":
        layers_qs = StockCostLayer.objects.select_for_update().filter(
            company=company, branch=branch, product=product, quantity__gt=0
        )
        if serial is not None:
            # نطاق الوحدة بعينها: طبقة سيريالها فقط، ولا طبقة مخترعة
            # لكمية غير موسومة تخص وحدات أخرى.
            layers_qs = layers_qs.filter(serial=serial)
        if warehouse is not None:
            layers_qs = layers_qs.filter(warehouse=resolved)
        layers = list(layers_qs.order_by(_layer_date_expr(), "id"))
        layer_qty = sum((layer.quantity for layer in layers), Decimal("0"))
        if serial is not None:
            if layer_qty <= 0:
                raise ValueError("السيريال بلا طبقة تكلفة موسومة — لا تقييم لوحدة بعينها بلا طبقتها.")
            total_qty = layer_qty
        if serial is None and layer_qty < total_qty:
            # رصيد قديم بلا طبقات كافية: طبقة بسعر الشراء للجزء غير
            # المغطى (في مخزن الرصيد نفسه) حتى يشمله التخفيض وتُحسب
            # تكلفته لاحقًا من طبقة حقيقية. تُسجَّل في اللقطة لحذفها
            # عند العكس فتعود الحالة كما كانت بالضبط.
            uncovered = total_qty - layer_qty
            for stock in stocks:
                if uncovered <= 0:
                    break
                in_warehouse = sum(
                    (layer.quantity for layer in layers if layer.warehouse_id == stock.warehouse_id),
                    Decimal("0"),
                )
                missing_here = stock.quantity - in_warehouse
                if missing_here <= 0:
                    continue
                take = min(missing_here, uncovered)
                if product.purchase_price <= nrv:
                    # لا تخفيض على هذا الجزء (سعر الشراء لا يزيد على
                    # صافي القيمة البيعية): لا طبقة تُنشأ ولا تُسجَّل في
                    # اللقطة. تسجيلها كان يجعل عكس التخفيض يرفض لأن
                    # تكلفتها لا تساوي NRV بعد التقييم، فيستحيل العكس.
                    uncovered -= take
                    continue
                created = StockCostLayer.objects.create(
                    company=company,
                    branch=branch,
                    warehouse_id=stock.warehouse_id,
                    product=product,
                    quantity=take,
                    unit_cost=product.purchase_price,
                    source_type=source_type,
                    source_id=str(source_id),
                )
                layers.append(created)
                uncovered -= take
                snapshot["layers"].append(
                    {
                        "layer_id": created.pk,
                        "quantity": str(created.quantity),
                        "old_unit_cost": str(product.purchase_price),
                        "created_by_assessment": True,
                    }
                )
        stock_by_warehouse = {row.warehouse_id: row for row in stocks}
        for layer in layers:
            book_before += layer.quantity * layer.unit_cost
            old_cost = layer.unit_cost
            if layer.unit_cost > nrv:
                if not any(entry["layer_id"] == layer.pk for entry in snapshot["layers"]):
                    snapshot["layers"].append(
                        {
                            "layer_id": layer.pk,
                            "quantity": str(layer.quantity),
                            "old_unit_cost": str(layer.unit_cost),
                            "created_by_assessment": False,
                        }
                    )
                # L-040: تخفيض القيمة الدفترية لصف المخزن الذي تحمله الطبقة
                # بمقدار التخفيض نفسه، لا بالمتوسط وحده.
                row = stock_by_warehouse.get(layer.warehouse_id)
                if row is not None:
                    written_down = (layer.quantity * (old_cost - nrv)).quantize(CENT, rounding=ROUND_HALF_UP)
                    row.book_value = max(
                        Decimal("0"), (row.book_value - written_down).quantize(CENT, rounding=ROUND_HALF_UP)
                    )
                    row.save(update_fields=["book_value"])
                layer.unit_cost = nrv
                layer.save(update_fields=["unit_cost"])
            book_after += layer.quantity * layer.unit_cost
    else:  # AVG
        if serial is not None:
            raise ValueError(
                "تقييم وحدة بسيريال بعينها يحتاج تكلفة FIFO بطبقة موسومة — "
                "المتوسط على مستوى المخزن لا يفصل وحدة عن أخواتها."
            )
        for stock in stocks:
            effective_avg = _avg_unit_cost(stock, product)
            book_before += stock.quantity * effective_avg
            if effective_avg > nrv:
                snapshot["stocks"].append(
                    {
                        "stock_id": stock.pk,
                        "quantity": str(stock.quantity),
                        "old_average_cost": str(stock.average_cost),
                        "old_average_cost_initialized": stock.average_cost_initialized,
                    }
                )
                stock.average_cost = nrv
                stock.average_cost_initialized = True
                # L-040: قيمة الصف بعد التخفيض = الكمية × صافي القيمة البيعية.
                stock.book_value = (stock.quantity * nrv).quantize(CENT, rounding=ROUND_HALF_UP)
                stock.save(update_fields=["average_cost", "average_cost_initialized", "book_value"])
                book_after += stock.quantity * nrv
            else:
                book_after += stock.quantity * effective_avg

    book_before = book_before.quantize(CENT, rounding=ROUND_HALF_UP)
    book_after = book_after.quantize(CENT, rounding=ROUND_HALF_UP)
    adjustment = (book_before - book_after).quantize(CENT, rounding=ROUND_HALF_UP)
    if adjustment <= 0:
        # داخل معاملة ذرية: الرفض يلغي أي طبقة أُنشئت للرصيد القديم.
        raise ValueError(
            f"صافي القيمة البيعية ({nrv}) لا يقل عن تكلفة مخزون {product.name} الحالية — لا يوجد تخفيض لتسجيله."
        )
    # تكلفة التشغيلة تُخفَّض مع الطبقات/المتوسط: تسوية الزيادة اللاحقة على
    # نفس التشغيلة تُقيَّم بـProductBatch.unit_cost، فبقاؤه على تكلفة ما قبل
    # التخفيض يعيد قيمة مخزون أعلى من صافي القيمة البيعية (وبعكس قيد NRV).
    from .models import ProductBatch

    snapshot["batches"] = []
    batch_qs = (
        ProductBatch.objects.none()
        if serial is not None
        else ProductBatch.objects.select_for_update().filter(
            company=company, branch=branch, product=product, quantity__gt=0
        )
    )
    for batch in batch_qs:
        if batch.unit_cost <= nrv:
            continue
        if resolved is not None:
            # تقييم مخزن بعينه لا يعيد تسعير بضاعة مخزن آخر: التشغيلة التي
            # لها رصيد في مخزن غير المُقيَّم (أو موزّعة بين مخزنين) تبقى
            # بتكلفتها. تخفيضها كانت تُنزل تكلفة مخزون لم يُقيَّم، فتظهر
            # قيمته أقل من حقيقتها وتُقيَّم تسويات الزيادة عليه بالتكلفة
            # المخفَّضة، ويختلف تقييم المخزون عن حساب 1200.
            batch_warehouses = set(
                StockCostLayer.objects.filter(
                    company=company,
                    branch=branch,
                    product=product,
                    batch=batch,
                    quantity__gt=0,
                ).values_list("warehouse_id", flat=True)
            )
            if batch_warehouses - {resolved.pk}:
                continue
        snapshot["batches"].append({"batch_id": batch.pk, "old_unit_cost": str(batch.unit_cost)})
        batch.unit_cost = nrv
        batch.save(update_fields=["unit_cost"])
    _log_movement(
        company=company,
        branch=branch,
        product=product,
        kind=StockMovement.Kind.NRV_WRITE_DOWN,
        quantity=Decimal("0"),
        unit_cost=nrv,
        source_type=source_type,
        source_id=source_id,
        created_by=created_by,
        warehouse=resolved,
        movement_date=movement_date,
    )
    return {
        "quantity": total_qty,
        "book_value_before": book_before,
        "book_value_after": book_after,
        "adjustment_amount": adjustment,
        "snapshot": snapshot,
    }


@transaction.atomic
def restore_nrv_write_down(*, company, branch, product, snapshot, nrv_per_unit) -> None:
    """عكس تخفيض NRV: إعادة تكلفة الطبقات/المتوسطات كما كانت بالضبط.

    يُرفض العكس إن تغيّر شيء منذ التخفيض — صُرف جزء من كمية
    مخفَّضة، أو تغيّرت تكلفة طبقة/متوسط بتقييم أو استلام لاحق —
    لأن العكس عندها لن يعيد القيمة الأصلية بدقة (الجزء المباع
    حُسبت تكلفته بالقيمة المخفَّضة أصلًا).
    """
    nrv = Decimal(str(nrv_per_unit))
    snapshot = snapshot or {}
    method = snapshot.get("method")
    if method == "FIFO":
        for entry in snapshot.get("layers", []):
            layer = (
                StockCostLayer.objects.select_for_update()
                .filter(pk=entry["layer_id"], company=company, branch=branch, product=product)
                .first()
            )
            if layer is None:
                raise ValueError("طبقة تكلفة من لقطة التقييم لم تعد موجودة — لا يمكن عكس التخفيض بدقة.")
            if layer.quantity != Decimal(str(entry["quantity"])):
                raise ValueError(
                    f"صُرف جزء من كمية {product.name} المخفَّضة بعد التقييم — "
                    "لا يمكن عكس التخفيض بدقة؛ سجّل تقييمًا جديدًا بدلًا من العكس."
                )
            if layer.unit_cost != nrv:
                raise ValueError(f"تغيّرت تكلفة طبقة من {product.name} بعد التقييم — لا يمكن عكس التخفيض بدقة.")
            if entry.get("created_by_assessment"):
                # طبقة أنشأها التقييم لرصيد قديم بلا طبقات: حذفها
                # يعيد الحالة الأصلية (رصيد بلا طبقة) بالضبط.
                layer.delete()
            else:
                old_cost = Decimal(str(entry["old_unit_cost"]))
                # L-040: القيمة الدفترية ترجع بمقدار التخفيض نفسه.
                row = Stock.objects.filter(
                    company=company, branch=branch, product=product, warehouse_id=layer.warehouse_id
                ).first()
                if row is not None:
                    restored = (layer.quantity * (old_cost - nrv)).quantize(CENT, rounding=ROUND_HALF_UP)
                    row.book_value = (row.book_value + restored).quantize(CENT, rounding=ROUND_HALF_UP)
                    row.save(update_fields=["book_value"])
                layer.unit_cost = old_cost
                layer.save(update_fields=["unit_cost"])
    elif method == "AVG":
        for entry in snapshot.get("stocks", []):
            stock = (
                Stock.objects.select_for_update()
                .filter(pk=entry["stock_id"], company=company, branch=branch, product=product)
                .first()
            )
            if stock is None:
                raise ValueError("رصيد مخزون من لقطة التقييم لم يعد موجودًا — لا يمكن عكس التخفيض بدقة.")
            if stock.quantity != Decimal(str(entry["quantity"])) or stock.average_cost != nrv:
                raise ValueError(
                    f"تغيّرت كمية أو متوسط تكلفة {product.name} بعد التقييم — "
                    "لا يمكن عكس التخفيض بدقة؛ سجّل تقييمًا جديدًا بدلًا من العكس."
                )
            # L-040: القيمة الدفترية ترجع للكمية × المتوسط القديم.
            old_avg = Decimal(str(entry["old_average_cost"]))
            stock.book_value = (stock.quantity * old_avg).quantize(CENT, rounding=ROUND_HALF_UP)
            stock.save(update_fields=["book_value"])
            stock.average_cost = Decimal(str(entry["old_average_cost"]))
            stock.average_cost_initialized = bool(entry.get("old_average_cost_initialized", stock.average_cost > 0))
            stock.save(update_fields=["average_cost", "average_cost_initialized"])
    else:
        raise ValueError("لقطة التقييم غير صالحة — لا يمكن عكس التخفيض.")
    # إعادة تكلفة التشغيلات كما كانت قبل التخفيض: تخفيض NRV خفّض
    # ProductBatch.unit_cost أيضًا، فبقاؤه على NRV بعد العكس يعيد قيمة
    # مخزون أقل من الحقيقية في تسويات الزيادة اللاحقة.
    from .models import ProductBatch

    for entry in snapshot.get("batches", []):
        batch = (
            ProductBatch.objects.select_for_update()
            .filter(pk=entry["batch_id"], company=company, branch=branch, product=product)
            .first()
        )
        if batch is None:
            raise ValueError("تشغيلة من لقطة التقييم لم تعد موجودة — لا يمكن عكس التخفيض بدقة.")
        if batch.unit_cost != nrv:
            raise ValueError(f"تغيّرت تكلفة تشغيلة من {product.name} بعد التقييم — لا يمكن عكس التخفيض بدقة.")
        batch.unit_cost = Decimal(str(entry["old_unit_cost"]))
        batch.save(update_fields=["unit_cost"])


def _distribute_amount_over_layers(layers, amount):
    """توزيع مبلغ على طبقات بنسبة كمياتها — بالقرش وبأكبر البواقي.

    يعيد [{layer, quantity, amount, unit_cost}] بحيث مجموع amount
    يساوي المبلغ المطلوب بالضبط، وتكلفة الوحدة الجديدة لكل طبقة
    مقرّبة لأربع منازل، وفرق التقريب مستوعب في أكبر طبقة فلا يبقى
    قرش معلّق بلا حساب.
    """
    amount = Decimal(str(amount)).quantize(CENT, rounding=ROUND_HALF_UP)
    rows = [layer for layer in layers if layer.quantity > 0]
    if not rows or amount <= 0:
        return []
    shares = allocate_by_ratio(amount, [(layer.pk, layer.quantity) for layer in rows])
    by_id = {layer.pk: layer for layer in rows}
    distribution = []
    for layer_id, share in shares:
        layer = by_id[layer_id]
        unit_delta = (share / layer.quantity).quantize(COST4, rounding=ROUND_HALF_UP)
        distribution.append(
            {
                "layer": layer,
                "quantity": layer.quantity,
                "amount": share,
                "unit_cost": (layer.unit_cost + unit_delta).quantize(COST4, rounding=ROUND_HALF_UP),
            }
        )
    added = sum(
        (entry["quantity"] * (entry["unit_cost"] - entry["layer"].unit_cost) for entry in distribution), Decimal("0")
    )
    residual = (amount - added).quantize(CENT, rounding=ROUND_HALF_UP)
    if residual != 0:
        target = max(distribution, key=lambda entry: (entry["quantity"], entry["layer"].pk))
        adjusted_unit = ((target["quantity"] * target["unit_cost"] + residual) / target["quantity"]).quantize(
            COST4, rounding=ROUND_HALF_UP
        )
        if adjusted_unit < 0:
            adjusted_unit = Decimal("0")
        target["unit_cost"] = adjusted_unit
    for entry in distribution:
        entry["amount"] = (entry["quantity"] * (entry["unit_cost"] - entry["layer"].unit_cost)).quantize(
            CENT, rounding=ROUND_HALF_UP
        )
    return distribution


@transaction.atomic
def adjust_stock_value(
    *, company, branch, product, amount, source_type="", source_id="", warehouse=None, detail=False, batch_number=None
):
    """رفع قيمة مخزون قائم بمبلغ (ضريبة غير قابلة للاسترداد أُضيفت
    بفاتورة لاحقة للاستلام) حتى يساوي دفترُ المخزون حسابَ 1200.

    FIFO: تُرفع تكلفة وحدة طبقة الاستلام الأصلية (source) بالمبلغ
    على كميتها المتبقية؛ AVG: يُرفع المتوسط على الكمية الحالية؛
    STD: لا تعديل (الفرق فرق تكلفة على 5100 عند المستدعي).
    يعيد المبلغ المطبَّق فعلًا؛ الباقي (لا مخزون متبقٍ) على
    المستدعي ترحيله مصروفًا لا مخزونًا. مع detail=True يعيد
    {"applied", "quantity"} — الكمية التي وُزّع عليها المبلغ
    وقت التعديل، حتى يحسب المرتجع نصيبه الفعلي لا الأصلي.
    `batch_number`: تشغيلة الاستلام إن وُجدت — تُرفع تكلفة وحدتها
    بنفس مقدار الوحدة المطبَّق حتى لا يبقى فرق جردها على التكلفة
    القديمة قبل الضريبة.
    """
    amount = Decimal(str(amount)).quantize(CENT, rounding=ROUND_HALF_UP)

    def _result(applied, quantity=Decimal("0")):
        return {"applied": applied, "quantity": quantity} if detail else applied

    if amount <= 0:
        return _result(Decimal("0"))
    method = resolve_cost_method(company, product)
    if method == "STD":
        return _result(Decimal("0"))
    resolved = _resolve_warehouse(company, branch, warehouse)
    stock = _get_stock(company, branch, product, warehouse=resolved)
    if stock.quantity <= 0:
        return _result(Decimal("0"))

    def _raise_batch_cost(distributed_over):
        if batch_number and distributed_over > 0:
            from .tracking import adjust_batch_unit_cost

            adjust_batch_unit_cost(
                company=company,
                branch=branch,
                product=product,
                batch_number=batch_number,
                unit_delta=amount / distributed_over,
            )

    if method == "AVG":
        distributed_over = stock.quantity
        stock.average_cost = (_avg_unit_cost(stock, product) + amount / stock.quantity).quantize(
            COST4, rounding=ROUND_HALF_UP
        )
        stock.average_cost_initialized = True
        stock.save(update_fields=["average_cost", "average_cost_initialized"])
        _raise_batch_cost(distributed_over)
        return _result(amount, distributed_over)
    layers = list(
        _layer_filter(company=company, branch=branch, product=product, warehouse=resolved)
        .select_for_update()
        .filter(source_type=source_type, source_id=str(source_id), quantity__gt=0)
        .order_by(_layer_date_expr(), "id")
    )
    if not layers:
        # لا رجوع لطبقة أخرى: تعديل قيمة استلام بلا طبقته كان يرفع
        # تكلفة طبقة لا علاقة لها بالاستلام، ثم يستحيل عكسه لأن
        # reverse_stock_value_adjustment تبحث عن طبقة الاستلام نفسها
        # (فتبقى قيمة مرفوعة بلا مسار عكس). لا طبقة = لا مبلغ
        # مرسمل على المخزون، ويُرحَّل الفرق على حسابه العادي.
        return _result(Decimal("0"))
    # التوزيع على كل طبقات الاستلام المتبقية بنسبة كمياتها (لا الطبقة
    # الأولى وحدها): الاستلام الواحد قد يُقسَّم طبقتين (وحدة أخيرة
    # بتكلفة الباقي لضبط القرش)، ورفع الأولى وحدها يترك الثانية على
    # تكلفتها القديمة فتختلف قيمة الطبقات عن قيمة الاستلام.
    distribution = _distribute_amount_over_layers(layers, amount)
    distributed_over = sum((entry["quantity"] for entry in distribution), Decimal("0"))
    applied = Decimal("0")
    for entry in distribution:
        layer = entry["layer"]
        layer.unit_cost = entry["unit_cost"]
        layer.save(update_fields=["unit_cost"])
        applied += entry["amount"]
    _raise_batch_cost(distributed_over)
    result = _result(applied, distributed_over)
    if detail:
        result["distribution"] = [
            {
                "layer_id": entry["layer"].pk,
                "quantity": str(entry["quantity"]),
                "amount": str(entry["amount"]),
            }
            for entry in distribution
        ]
    return result


@transaction.atomic
def reduce_stock_value(*, company, branch, product, amount, source_type="", source_id="", warehouse=None):
    """تخفيض قيمة مخزون قائم بمبلغ (تكلفة وصول نقصت بعد الاستلام).

    مقابل adjust_stock_value الذي يرفع فقط: تصحيح قيمة شحنة مستلمة بالنقص
    كان يخفض 1200 ويترك رصيد المخزون على قيمته القديمة. التخفيض يوزَّع على
    طبقات المصدر بنسبة كمياتها (FIFO) أو على المتوسط (AVG)، ولا ينزل
    بتكلفة وحدة تحت الصفر ولا بقيمة دفترية تحت الصفر: ما لا يستوعبه
    المخزون يعيده المستدعي ويُرحَّل على تكلفة المبيعات.

    يعيد المبلغ المطبَّق فعلًا (موجب).
    """
    amount = Decimal(str(amount)).quantize(CENT, rounding=ROUND_HALF_UP)
    if amount <= 0:
        return Decimal("0")
    method = resolve_cost_method(company, product)
    if method == "STD":
        return Decimal("0")
    resolved = _resolve_warehouse(company, branch, warehouse)
    stock = _get_stock(company, branch, product, warehouse=resolved)
    if stock.quantity <= 0:
        return Decimal("0")
    target = min(amount, max(Decimal("0"), stock.book_value))
    if target <= 0:
        return Decimal("0")
    if method == "AVG":
        current = _avg_unit_cost(stock, product)
        new_unit = current - (target / stock.quantity)
        if new_unit < 0:
            new_unit = Decimal("0")
        applied = ((current - new_unit) * stock.quantity).quantize(CENT, rounding=ROUND_HALF_UP)
        stock.average_cost = new_unit.quantize(COST4, rounding=ROUND_HALF_UP)
        stock.average_cost_initialized = True
        stock.save(update_fields=["average_cost", "average_cost_initialized"])
        return applied
    layers = list(
        _layer_filter(company=company, branch=branch, product=product, warehouse=resolved)
        .select_for_update()
        .filter(source_type=source_type, source_id=str(source_id), quantity__gt=0)
        .order_by(_layer_date_expr(), "id")
    )
    if not layers:
        return Decimal("0")
    total_qty = sum((layer.quantity for layer in layers), Decimal("0"))
    applied = Decimal("0")
    for layer in layers:
        share = (target * layer.quantity / total_qty).quantize(CENT, rounding=ROUND_HALF_UP)
        unit_delta = (share / layer.quantity).quantize(COST4, rounding=ROUND_HALF_UP)
        new_unit = layer.unit_cost - unit_delta
        if new_unit < 0:
            new_unit = Decimal("0")
        applied += ((layer.unit_cost - new_unit) * layer.quantity).quantize(CENT, rounding=ROUND_HALF_UP)
        layer.unit_cost = new_unit
        layer.save(update_fields=["unit_cost"])
    return min(applied, target)


@transaction.atomic
def reverse_stock_value_adjustment(
    *, company, branch, product, amount, quantity, source_type="", source_id="", warehouse=None, distribution=None
):
    """عكس تعديل قيمة مخزون سابق (ضريبة غير قابلة رُسملت بفاتورة
    إذن استلام) بالمبلغ المحفوظ وكمية توزيعه وقت التعديل.

    يُطرح نصيب الوحدة نفسه من طبقة الاستلام (FIFO) أو المتوسط
    (AVG) في المخزن نفسه، فيعود دفتر المخزون كما كان قبل التعديل
    ويطابق عكسُ القيد حسابَ 1200. إن تغيّرت الكمية منذ التعديل
    (بيع/مرتجع/استلام لاحق) يُرفض العكس بدل تخمين قيمة غير
    دقيقة: الجزء المصروف دخل تكلفة المبيعات أصلًا، وطرح المبلغ
    كاملًا من المتبقي يفسد تكلفة الوحدة ويخفي فرقًا حقيقيًا.
    """
    amount = Decimal(str(amount)).quantize(CENT, rounding=ROUND_HALF_UP)
    quantity = Decimal(str(quantity))
    if amount <= 0:
        return Decimal("0")
    if quantity <= 0:
        raise ValueError("كمية توزيع تعديل قيمة المخزون غير محفوظة — لا يمكن عكسه بدقة.")
    method = resolve_cost_method(company, product)
    if method == "STD":
        raise ValueError("تعديل قيمة مخزون محفوظ لمنتج بالتكلفة المعيارية — لا يمكن عكسه بدقة.")
    per_unit = amount / quantity
    resolved = _resolve_warehouse(company, branch, warehouse)
    if method == "AVG":
        stock = _get_stock(company, branch, product, warehouse=resolved)
        if stock.quantity != quantity:
            raise ValueError(
                f"تغيّرت كمية {product.name} منذ رسملة الضريبة على المخزون "
                f"({quantity} وقت التعديل، {stock.quantity} الآن) — "
                "لا يمكن عكس فاتورة إذن الاستلام بدقة؛ اعكس الحركات اللاحقة أولًا."
            )
        if stock.average_cost < per_unit:
            raise ValueError(f"متوسط تكلفة {product.name} أقل من نصيب الضريبة المرسملة — لا يمكن العكس بدقة.")
        stock.average_cost = (stock.average_cost - per_unit).quantize(COST4, rounding=ROUND_HALF_UP)
        stock.average_cost_initialized = True
        stock.save(update_fields=["average_cost", "average_cost_initialized"])
        return amount
    layers = list(
        _layer_filter(company=company, branch=branch, product=product, warehouse=resolved)
        .select_for_update()
        .filter(source_type=source_type, source_id=str(source_id), quantity__gt=0)
        .order_by(_layer_date_expr(), "id")
    )
    if not layers:
        raise ValueError(
            f"طبقة استلام {product.name} التي رُسملت عليها الضريبة لم تعد موجودة — لا يمكن عكس الفاتورة بدقة."
        )
    layers_total = sum((layer.quantity for layer in layers), Decimal("0"))
    if layers_total != quantity:
        raise ValueError(
            f"تغيّرت كمية طبقات استلام {product.name} منذ رسملة الضريبة "
            f"({quantity} وقت التعديل، {layers_total} الآن) — "
            "لا يمكن عكس فاتورة إذن الاستلام بدقة؛ اعكس الحركات اللاحقة أولًا."
        )
    # العكس يوزّع المبلغ على طبقات الاستلام نفسها بنفس نسبة التوزيع
    # (أو بتفاصيل التوزيع المحفوظة إن أُرسلت)، فيعود كل قرش لطبقته.
    if distribution:
        by_id = {layer.pk: layer for layer in layers}
        reversed_total = Decimal("0")
        for entry in distribution:
            layer = by_id.get(entry.get("layer_id"))
            entry_amount = Decimal(str(entry["amount"]))
            entry_quantity = Decimal(str(entry["quantity"]))
            if layer is None or entry_quantity <= 0:
                raise ValueError("تفاصيل توزيع تعديل القيمة لا تطابق طبقات الاستلام الحالية — راجع المخزون.")
            unit_delta = (entry_amount / entry_quantity).quantize(COST4, rounding=ROUND_HALF_UP)
            if layer.unit_cost < unit_delta:
                raise ValueError(f"تكلفة طبقة {product.name} أقل من نصيب الضريبة المرسملة — لا يمكن العكس بدقة.")
            layer.unit_cost = (layer.unit_cost - unit_delta).quantize(COST4, rounding=ROUND_HALF_UP)
            layer.save(update_fields=["unit_cost"])
            reversed_total += (entry_quantity * unit_delta).quantize(CENT, rounding=ROUND_HALF_UP)
        return reversed_total.quantize(CENT, rounding=ROUND_HALF_UP)
    distribution = _distribute_amount_over_layers(layers, amount)
    reversed_total = Decimal("0")
    for entry in distribution:
        layer = entry["layer"]
        unit_delta = entry["unit_cost"] - layer.unit_cost
        if layer.unit_cost < unit_delta:
            raise ValueError(f"تكلفة طبقة {product.name} أقل من نصيب الضريبة المرسملة — لا يمكن العكس بدقة.")
        layer.unit_cost = (layer.unit_cost - unit_delta).quantize(COST4, rounding=ROUND_HALF_UP)
        layer.save(update_fields=["unit_cost"])
        reversed_total += (entry["quantity"] * unit_delta).quantize(CENT, rounding=ROUND_HALF_UP)
    # نصيب طبقة قرّب لصفر لا يُترك معلّقًا: الباقي يُتحمّل على أكبر طبقة
    # كما يستوعب التوزيع الأصلي فرق التقريب.
    remainder = (amount - reversed_total).quantize(CENT, rounding=ROUND_HALF_UP)
    if remainder != 0 and distribution:
        target = max(distribution, key=lambda entry: (entry["quantity"], entry["layer"].pk))
        layer = target["layer"]
        extra = (remainder / target["quantity"]).quantize(COST4, rounding=ROUND_HALF_UP)
        new_cost = (layer.unit_cost - extra).quantize(COST4, rounding=ROUND_HALF_UP)
        if new_cost < 0:
            raise ValueError(f"تكلفة طبقة {product.name} أقل من نصيب الضريبة المرسملة — لا يمكن العكس بدقة.")
        layer.unit_cost = new_cost
        layer.save(update_fields=["unit_cost"])
        reversed_total = (reversed_total + target["quantity"] * extra).quantize(CENT, rounding=ROUND_HALF_UP)
    return reversed_total.quantize(CENT, rounding=ROUND_HALF_UP)


def _chunk_row(chunk):
    """شريحة breakdown كصف داخلي — warehouse_id يُحمل كما هو إن
    وُجد مفتاحه (حتى لو None)، ويبقى غائبًا في التفصيلات القديمة
    حتى لا يتغير معناها عند الإعادة."""
    row = {
        "layer_id": chunk.get("layer_id"),
        "quantity": Decimal(str(chunk["quantity"])),
        "unit_cost": Decimal(str(chunk["unit_cost"])),
    }
    if "warehouse_id" in chunk:
        row["warehouse_id"] = chunk.get("warehouse_id")
    return row


def _fmt_chunk(row):
    out = {"layer_id": row["layer_id"], "quantity": str(row["quantity"]), "unit_cost": str(row["unit_cost"])}
    if "warehouse_id" in row:
        out["warehouse_id"] = row["warehouse_id"]
    return out


def allocate_breakdown(breakdown, quantity):
    """تقسيم breakdown مستهلَك: (المأخوذ، المتبقي) — الأخذ من آخر
    الشرائح (أحدث طبقة بِيعت تعود أولًا في المرتجع الجزئي).
    warehouse_id ينتقل مع كل جزء كما كان في الشريحة الأصلية."""
    quantity = Decimal(str(quantity))
    chunks = [_chunk_row(c) for c in (breakdown or [])]
    taken = []
    remaining_qty = quantity
    for chunk in reversed(chunks):
        if remaining_qty <= 0:
            break
        take = min(chunk["quantity"], remaining_qty)
        if take > 0:
            taken_row = {"layer_id": chunk["layer_id"], "quantity": take, "unit_cost": chunk["unit_cost"]}
            if "warehouse_id" in chunk:
                taken_row["warehouse_id"] = chunk["warehouse_id"]
            taken.append(taken_row)
            chunk["quantity"] -= take
            remaining_qty -= take
    if remaining_qty > 0:
        raise ValueError("كمية أكبر من تفصيل الطبقات المستهلَكة.")
    taken.reverse()
    remaining = [c for c in chunks if c["quantity"] > 0]

    return [_fmt_chunk(r) for r in taken], [_fmt_chunk(r) for r in remaining]


def subtract_breakdowns(breakdown, subtractions):
    """breakdown بعد طرح تخصيصات مرتجعات سابقة (بنفس
    layer_id/التكلفة/المخزن — مخزن غائب في أي طرف يعني تفصيلًا
    قديمًا فيطابق كما كان، ومخزنان محفوظان مختلفان لا يتطابقان
    حتى لا يأكل مرتجع مخزنٍ شريحةَ مخزن آخر)."""
    chunks = [_chunk_row(c) for c in (breakdown or [])]
    for sub in subtractions or []:
        qty = Decimal(str(sub["quantity"]))
        for chunk in chunks:
            if qty <= 0:
                break
            same_warehouse = (
                "warehouse_id" not in chunk
                or "warehouse_id" not in sub
                or chunk["warehouse_id"] == sub.get("warehouse_id")
            )
            if chunk["layer_id"] == sub.get("layer_id") and same_warehouse:
                take = min(chunk["quantity"], qty)
                chunk["quantity"] -= take
                qty -= take
    return [_fmt_chunk(c) for c in chunks if c["quantity"] > 0]


@transaction.atomic
def consume_stock_layers(
    *,
    company,
    branch,
    product,
    breakdown,
    kind=StockMovement.Kind.SALES_RETURN,
    source_type="",
    source_id="",
    created_by=None,
    warehouse=None,
    entry_date=None,
    movement_date=None,
):
    """خصم شرائح طبقات بعينها (عكس مرتجع أعادها) — لا FIFO عام قد
    يسحب طبقة أخرى أقدم. شريحة بلا layer_id أو طبقتها حُذفت
    تُخصم صرفًا عاديًا من مخزنها المحفوظ warehouse_id بعينه
    (والتفصيل القديم بلا warehouse_id على السلوك الحالي).

    `warehouse`: المخزن الذي تخرج منه الكمية فعليًا. يُمرَّر عند عكس مستند
    أُرجع إلى مخزن غير مخزن الصرف: تُخصم الطبقة الأصلية من مخزنها فقط لو
    كانت فيه، وإلا تُخصم الكمية بتكلفة الشريحة من المخزن الممرَّر (فالشريحة
    عادت هناك كطبقة مستقلة، والطبقة الأصلية في مخزن آخر لها رصيده)."""
    movement_date = movement_date or entry_date
    total = Decimal("0")
    for chunk in breakdown or []:
        quantity = Decimal(str(chunk["quantity"]))
        unit_cost = Decimal(str(chunk["unit_cost"]))
        _assert_serial_whole(product, quantity)
        layer_id = chunk.get("layer_id")
        warehouse_arg, warehouse_stored = _breakdown_warehouse_arg(chunk)
        layer = None
        if layer_id is not None:
            layer = (
                StockCostLayer.objects.select_for_update()
                .filter(pk=layer_id, company=company, branch=branch, product=product)
                .first()
            )
        if layer is not None and warehouse is not None and layer.warehouse_id != warehouse.pk:
            # الطبقة الأصلية في مخزن آخر: الكمية عادت للمخزن الممرَّر
            # كطبقة مستقلة، فتُخصم منه بتكلفتها لا من مخزن الطبقة الأصلية.
            layer = None
        if layer is None:
            # شريحة AVG/STD أو طبقة محذوفة: الخصم بتكلفة الشريحة
            # الأصلية لا بالمتوسط الحالي بعد حركات لاحقة، وإلا نقصت
            # قيمة المخزون بمقدار يختلف عن عكس القيد (1200).
            # consume_stock_at_cost يعيد حساب متوسط AVG بحيث تنقص
            # قيمة الرصيد بمقدار الشريحة نفسه.
            total += consume_stock_at_cost(
                company=company,
                branch=branch,
                product=product,
                quantity=quantity,
                unit_cost=unit_cost,
                kind=kind,
                source_type=source_type,
                source_id=source_id,
                created_by=created_by,
                warehouse=warehouse if warehouse is not None else warehouse_arg,
                allow_inactive_warehouse=warehouse_stored,
                entry_date=entry_date,
                movement_date=movement_date,
            )
            continue
        if layer.quantity < quantity:
            raise ValueError(f"طبقة التكلفة الأصلية لـ {product.name} لا تكفي للخصم الدقيق.")
        layer.quantity -= quantity
        layer.save(update_fields=["quantity"])
        stock = _get_stock(company, branch, product, warehouse=layer.warehouse)
        # L-040: قيمة الشريحة تخرج معها، وتُصفّى عند نفاد الرصيد.
        layer_value = (quantity * layer.unit_cost).quantize(CENT, rounding=ROUND_HALF_UP)
        stock.book_value = (
            Decimal("0")
            if stock.quantity == quantity
            else (stock.book_value - layer_value).quantize(CENT, rounding=ROUND_HALF_UP)
        )
        stock.quantity -= quantity
        stock.save(update_fields=["quantity", "book_value"])
        _log_movement(
            company=company,
            branch=branch,
            product=product,
            kind=kind,
            quantity=-quantity,
            unit_cost=unit_cost,
            source_type=source_type,
            source_id=source_id,
            created_by=created_by,
            warehouse=layer.warehouse,
            movement_date=movement_date,
            layer_breakdown=[{"layer_id": layer.pk, "quantity": quantity, "unit_cost": layer.unit_cost}],
        )
        total += quantity * unit_cost
    return total.quantize(CENT, rounding=ROUND_HALF_UP)


def allocate_by_ratio(amount, parts):
    """توزيع كمية على أجزاء بنسبة كمياتها — أكبر البواقي بثلاث منازل.

    `parts`: [(مفتاح, كمية)] — يعيد [(مفتاح, نصيب)] بلا أجزاء صفرية.
    القاعدة: نصيب_i = floor(amount × qty_i / Σqty, 3)، والباقي يُوزَّع
    وحدةَ 0.001 على أكبر الكسور، وعند التساوي الأسبق في الترتيب —
    فمجموع الأنصبة يساوي `amount` بالضبط ونتيجة التوزيع حتمية.
    """
    amount = Decimal(str(amount))
    rows = [(key, Decimal(str(qty))) for key, qty in parts if Decimal(str(qty)) > 0]
    total = sum((qty for _, qty in rows), Decimal("0"))
    if total <= 0:
        raise ValueError("لا كميات للتوزيع عليها.")
    step = Decimal("0.001")
    allocations = []
    assigned = Decimal("0")
    for key, qty in rows:
        exact = amount * qty / total
        base = exact.quantize(step, rounding=ROUND_DOWN)
        allocations.append([key, base, exact - base])
        assigned += base
    remainder = amount - assigned
    order = sorted(range(len(allocations)), key=lambda i: (-allocations[i][2], i))
    index = 0
    while remainder >= step and order:
        allocations[order[index % len(order)]][1] += step
        remainder -= step
        index += 1
    return [(key, qty) for key, qty, _ in allocations if qty > 0]
