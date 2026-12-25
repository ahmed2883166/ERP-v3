"""تتبع التشغيلة/السيريال — المنطق الوحيد لخصم/إضافة رصيد التشغيلة
وحالات السيريال. تُستدعى من خدمات الترحيل (بيع/شراء/مرتجع/تحويل/
تسليم/جرد) داخل نفس المعاملة الذرية — فلا مسار مخزون ثانٍ.

القواعد:
- منتج متتبع بالتشغيلة: البيع/التسليم يحتاج تشغيلة محددة، غير منتهية،
  وكميتها كافية. الاستلام ينشئ/يزيد تشغيلة برقمها وتاريخ صلاحيتها.
- منتج متتبع بالسيريال: البيع يحتاج سيريالات محددة متاحة في الفرع
  وبعدد الكمية؛ والاستلام ينشئ سيريالات متاحة بعدد الكمية.
- الصرف التلقائي (مرتجع شراء/تحويل بلا تشغيلة محددة): بأقدم صلاحية أولًا.
"""

import datetime
from decimal import Decimal, ROUND_HALF_UP

from django.db import transaction


from .models import Product, ProductBatch, ProductSerial, StockCostLayer
from core.clock import today as clock_today

CENT = Decimal("0.01")


def _today():
    return clock_today()


def _clean_serials(raw):
    """قائمة أرقام سيريال نظيفة (نصوص مقصوصة، بلا فراغات ولا تكرار)."""
    if raw is None:
        return []
    if isinstance(raw, str):
        raw = [s.strip() for s in raw.replace(",", "\n").splitlines() if s.strip()]
    seen = set()
    out = []
    for item in raw:
        s = str(item).strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def assert_whole_serial_quantity(product, quantity, *, label="الكمية"):
    """الأصناف المتتبعة بالسيريال تُحرَّك بعدد صحيح من الوحدات.

    كمية كسرية (1.500) كانت تمرّ لأن الكود يقارن `int(quantity)` بعدد
    السيريالات، فيخرج 1.5 وحدة من المخزون وسجل السيريالات فيه واحد.
    يُرفض هنا قبل أي حركة، في كل مسارات الصرف والتحويل والجرد والمرتجع
    (محرك التكلفة ينادي هذا الفحص في كل دالة تُحرّك كمية).
    """
    if getattr(product, "tracking_mode", None) != Product.TrackingMode.SERIAL:
        return
    quantity = Decimal(str(quantity))
    if quantity != quantity.to_integral_value():
        raise ValueError(
            f"{label} {quantity} من {product.name} غير صحيحة — المنتج متتبع بالسيريال "
            "وتُحرَّك كميته بعدد صحيح من الوحدات فقط."
        )


def serial_units(product, quantity, *, label="الكمية"):
    """عدد وحدات صحيح بعد التحقق من أن الكمية عدد صحيح (لأصناف السيريال)."""
    assert_whole_serial_quantity(product, quantity, label=label)
    return int(Decimal(str(quantity)))


def get_or_create_batch(*, company, branch, product, batch_number, expiry_date=None):
    """تشغيلة برقمها — القاعدة: رقم التشغيلة + تاريخ الصلاحية هوية واحدة.

    استلام برقم موجود لكن بتاريخ صلاحية مختلف مرفوض (لا تُضاف الكمية
    لتشغيلة قديمة ولا يُستبدل تاريخها) — استخدم رقم تشغيلة مختلفًا
    للكمية بتاريخ الصلاحية الجديد.
    """
    batch, _ = ProductBatch.objects.get_or_create(
        company=company,
        branch=branch,
        product=product,
        batch_number=batch_number,
        defaults={"expiry_date": expiry_date, "quantity": Decimal("0")},
    )
    if expiry_date is not None and batch.expiry_date is not None and batch.expiry_date != expiry_date:
        raise ValueError(
            f"التشغيلة {batch_number} مسجلة بتاريخ صلاحية {batch.expiry_date} "
            f"وليس {expiry_date} — استخدم رقم تشغيلة مختلفًا للكمية الجديدة."
        )
    if expiry_date is not None and batch.expiry_date is None:
        batch.expiry_date = expiry_date
        batch.save(update_fields=["expiry_date"])
    return batch


@transaction.atomic
def receive_batch(*, company, branch, product, batch_number, expiry_date, quantity, unit_cost=None, created_by=None):
    """إضافة كمية مستلمة إلى تشغيلة (تنشئها إن لم توجد).

    unit_cost: تكلفة وحدة الاستلام الفعلية؛ تُدمج بمتوسط مرجح مع
    رصيد التشغيلة القائم حتى تعكس قيمة فرق جردها تكلفتها هي.
    """
    quantity = Decimal(str(quantity))
    if quantity <= 0:
        raise ValueError("كمية التشغيلة يجب أن تكون أكبر من صفر.")
    batch = get_or_create_batch(
        company=company, branch=branch, product=product, batch_number=batch_number, expiry_date=expiry_date
    )
    # قفل صف التشغيلة قبل قراءة الكمية/التكلفة: استلامان متزامنان
    # يتسلسلان فلا يضيع تحديث أحدهما.
    batch = ProductBatch.objects.select_for_update().get(pk=batch.pk)
    if expiry_date is not None and batch.expiry_date is None:
        batch.expiry_date = expiry_date
    if unit_cost is not None:
        unit_cost = Decimal(str(unit_cost))
        new_quantity = batch.quantity + quantity
        if new_quantity > 0:
            batch.unit_cost = ((batch.quantity * batch.unit_cost + quantity * unit_cost) / new_quantity).quantize(
                Decimal("0.0001")
            )
    batch.quantity += quantity
    batch.save(update_fields=["quantity", "expiry_date", "unit_cost"])
    return batch


def adjust_batch_unit_cost(*, company, branch, product, batch_number, unit_delta):
    """رفع تكلفة وحدة تشغيلة بمقدار للوحدة (ضريبة غير قابلة رُسملت
    بفاتورة لاحقة للاستلام) حتى تعكس قيمة فرق جردها التكلفة بعد
    التعديل لا تكلفة الاستلام القديمة.

    تشغيلة قديمة بلا تكلفة محفوظة (صفر) تبقى صفرًا: رفعها بالمقدار
    وحده يجعلها «تكلفة» ناقصة تُستخدم في الجرد بدل البديل الموثق
    (تكلفة المنتج الحالية). يعيد True إن عُدّلت تشغيلة فعلًا.
    """
    unit_delta = Decimal(str(unit_delta))
    if not unit_delta.is_finite():
        # تأكيد على مستوى الدالة: قسمة على كمية توزيع صفرية تُنتج NaN/Infinity
        # فتُحفظ تكلفة وحدة تالفة في التشغيلة بدل رفض واضح.
        raise ValueError("مقدار تعديل تكلفة وحدة التشغيلة غير صالح (ليس رقمًا منتهيًا).")
    if not batch_number or unit_delta == 0:
        return False
    batch = (
        ProductBatch.objects.select_for_update()
        .filter(company=company, branch=branch, product=product, batch_number=batch_number)
        .first()
    )
    if batch is None or batch.quantity <= 0 or batch.unit_cost <= 0:
        return False
    batch.unit_cost = (batch.unit_cost + unit_delta).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
    batch.save(update_fields=["unit_cost"])
    return True


def validate_batch_for_sale(batch, *, product, branch, quantity, on_date=None):
    """تحقق من تشغيلة قبل بيع/تسليم كمية منها — يرفع ValueError عند الرفض.

    ``on_date`` تاريخ المستند: الصلاحية تُحاكم به لا بتاريخ اليوم، فمستند
    بأثر رجعي قبل الانتهاء يُقبل ومستند مستقبلي بعد الانتهاء يُرفض.
    """
    if batch is None:
        raise ValueError(f"المنتج {product.name} متتبع بالتشغيلة — حدّد التشغيلة.")
    if (
        batch.product_id != product.pk
        or batch.branch_id != branch.pk
        or batch.company_id != product.company_id
        or batch.company_id != branch.company_id
    ):
        raise ValueError(f"التشغيلة {batch.batch_number} لا تخص {product.name} في هذا الفرع.")
    if batch.is_expired_on(on_date):
        raise ValueError(
            f"التشغيلة {batch.batch_number} منتهية الصلاحية ({batch.expiry_date}) بتاريخ المستند "
            f"({on_date or clock_today()}) — لا يمكن البيع منها."
        )
    if batch.quantity < Decimal(str(quantity)):
        raise ValueError(f"كمية التشغيلة {batch.batch_number} غير كافية (المتاح {batch.quantity}، المطلوب {quantity}).")


def consume_batch(batch, quantity, *, product=None, branch=None, company=None):
    """خصم كمية من تشغيلة محددة — يعيد التشغيلة.

    عند تمرير سياق المستند (منتج/فرع/شركة) يُتحقق منه على الصف
    المقفول قبل أي خصم: تشغيلة منتج آخر أو فرع آخر أو شركة أخرى
    مرفوضة ولا يتغير رصيدها.
    """
    quantity = Decimal(str(quantity))
    locked = ProductBatch.objects.select_for_update().get(pk=batch.pk)
    if (
        (product is not None and locked.product_id != product.pk)
        or (branch is not None and locked.branch_id != branch.pk)
        or (company is not None and locked.company_id != company.pk)
        or (product is not None and locked.company_id != product.company_id)
        or (branch is not None and locked.company_id != branch.company_id)
    ):
        name = product.name if product is not None else locked.product.name
        raise ValueError(f"التشغيلة {locked.batch_number} لا تخص {name} في هذا الفرع.")
    if locked.quantity < quantity:
        raise ValueError(
            f"كمية التشغيلة {locked.batch_number} غير كافية (المتاح {locked.quantity}، المطلوب {quantity})."
        )
    locked.quantity -= quantity
    locked.save(update_fields=["quantity"])
    return locked


def consume_batch_fifo(*, company, branch, product, quantity, skip_expired=False, on_date=None, warehouse=None):
    """خصم كمية من تشغيلات المنتج بأقدم صلاحية أولًا (لمرتجع شراء/
    تحويل بلا تشغيلة محددة) — يعيد [(batch, qty)] المستهلكة.

    ``warehouse`` مخزن الصرف: رصيد التشغيلة محفوظ على مستوى الفرع، أما
    الطبقات (الكمية المخزنية والتكلفة) فمقيَّدة بالمخزن. بلا هذا الفلتر
    تختار الدالة تشغيلة من مخزن آخر ثم تُطلب طبقتها من مخزن الصرف فتُوقف
    الصرفية — أو تُصرف من مخزن غير المحدد. التشغيلة القديمة بلا أي طبقة
    (بيانات ما قبل الطبقات) تبقى مؤهلة، فحارس المخزن لا يعطّل بيانات قديمة.

    الصلاحية لا تُستبعد افتراضيًا: مرتجع المورد والتحويل الداخلي ليسا بيعًا،
    ولازم يقدروا يخرجوا بضاعة منتهية من المخزن (رد للمورد أو نقل بين
    مخزنين). ``skip_expired=True`` لمسارات الصرف/البيع (صرف دواء من روشتة،
    صرف مواد لمشروع) فلا تُصرف منتهية أبدًا.

    ``on_date`` تاريخ المستند الذي يُحاكم به انتهاء الصلاحية (لا تاريخ
    اليوم): صرف بأثر رجعي في يوم كان فيه الدواء ساريًا يُقبل، وصرف بتاريخ
    لاحق بعد الانتهاء يُرفض — نفس قاعدة ``validate_batch_for_sale``.
    """
    quantity = Decimal(str(quantity))
    remaining = quantity
    consumed = []
    batches = list(
        ProductBatch.objects.select_for_update()
        .filter(
            company=company,
            branch=branch,
            product=product,
            quantity__gt=0,
        )
        .order_by("expiry_date", "id")
    )
    if warehouse is not None:
        layers = StockCostLayer.objects.filter(company=company, branch=branch, product=product, batch__isnull=False)
        in_warehouse = set(layers.filter(warehouse=warehouse, quantity__gt=0).values_list("batch_id", flat=True))
        with_layers = set(layers.values_list("batch_id", flat=True))
        batches = [b for b in batches if b.pk in in_warehouse or b.pk not in with_layers]
    # فحص الكفاية قبل أي خصم: الرفض لا يغيّر رصيد أي تشغيلة
    # حتى لو استُدعي خارج معاملة ذرية.
    if skip_expired:
        batches = [b for b in batches if not b.is_expired_on(on_date)]
    available = sum((b.quantity for b in batches), Decimal("0"))
    if available < quantity:
        raise ValueError(f"رصيد تشغيلات {product.name} غير كافٍ (المطلوب {quantity}، المتاح {available}).")
    for batch in batches:
        if remaining <= 0:
            break
        take = min(batch.quantity, remaining)
        batch.quantity -= take
        batch.save(update_fields=["quantity"])
        consumed.append((batch, take))
        remaining -= take
    if remaining > 0:
        raise ValueError(f"رصيد تشغيلات {product.name} غير كافٍ (المطلوب {quantity}، المتاح {quantity - remaining}).")
    return consumed


def set_batch_quantity(batch, quantity):
    """ضبط رصيد تشغيلة على قيمة معدودة (جرد على مستوى التشغيلة)."""
    locked = ProductBatch.objects.select_for_update().get(pk=batch.pk)
    locked.quantity = Decimal(str(quantity))
    locked.save(update_fields=["quantity"])
    return locked


# ------------------------------------------------------------------ سيريال
def create_serials(*, company, branch, product, serial_numbers, batch=None):
    """إنشاء سيريالات متاحة — يرفض التكرار (داخل الشركة) أو العدد صفر."""
    serials = _clean_serials(serial_numbers)
    if not serials:
        raise ValueError(f"المنتج {product.name} متتبع بالسيريال — أدخل أرقام السيريال.")
    existing = set(
        ProductSerial.objects.filter(
            company=company,
            serial_number__in=serials,
        ).values_list("serial_number", flat=True)
    )
    if existing:
        raise ValueError(f"أرقام سيريال مكررة/موجودة بالفعل: {', '.join(sorted(existing)[:5])}.")
    created = []
    for number in serials:
        created.append(
            ProductSerial.objects.create(
                company=company,
                branch=branch,
                product=product,
                batch=batch,
                serial_number=number,
                status=ProductSerial.Status.AVAILABLE,
            )
        )
    return created


def validate_serials_for_sale(*, company, branch, product, serial_numbers):
    """تحقق من سيريالات قبل البيع — يعيد صفوف السيريال المقفلة."""
    serials = _clean_serials(serial_numbers)
    if not serials:
        raise ValueError(f"المنتج {product.name} متتبع بالسيريال — حدّد أرقام السيريال.")
    rows = list(ProductSerial.objects.select_for_update().filter(company=company, serial_number__in=serials))
    by_number = {r.serial_number: r for r in rows}
    missing = [s for s in serials if s not in by_number]
    if missing:
        raise ValueError(f"أرقام سيريال غير موجودة: {', '.join(missing[:5])}.")
    for number in serials:
        row = by_number[number]
        if row.product_id != product.pk:
            raise ValueError(f"السيريال {number} لا يخص المنتج {product.name}.")
        if row.branch_id != branch.pk:
            raise ValueError(f"السيريال {number} ليس في هذا الفرع.")
        if row.status != ProductSerial.Status.AVAILABLE:
            raise ValueError(f"السيريال {number} ليس متاحًا (حالته: {row.get_status_display()}).")
    return [by_number[s] for s in serials]


def sell_serials(rows):
    """تعليم سيريالات كمباعة."""
    for row in rows:
        row.status = ProductSerial.Status.SOLD
        row.save(update_fields=["status"])
    return rows


def return_serials(*, company, branch, product, serial_numbers):
    """إعادة سيريالات مباعة إلى متاحة (مرتجع مبيعات)."""
    serials = _clean_serials(serial_numbers)
    if not serials:
        raise ValueError(f"المنتج {product.name} متتبع بالسيريال — حدّد أرقام السيريال المُعادة.")
    rows = list(ProductSerial.objects.select_for_update().filter(company=company, serial_number__in=serials))
    by_number = {r.serial_number: r for r in rows}
    missing = [s for s in serials if s not in by_number]
    if missing:
        raise ValueError(f"أرقام سيريال غير موجودة: {', '.join(missing[:5])}.")
    for number in serials:
        row = by_number[number]
        if row.product_id != product.pk:
            raise ValueError(f"السيريال {number} لا يخص المنتج {product.name}.")
        if row.branch_id != branch.pk:
            raise ValueError(f"السيريال {number} ليس في فرع المرتجع.")
        if row.status != ProductSerial.Status.SOLD:
            raise ValueError(f"السيريال {number} ليس مباعًا — لا يمكن إعادته (حالته: {row.get_status_display()}).")
    for row in rows:
        row.status = ProductSerial.Status.AVAILABLE
        row.branch = branch
        row.save(update_fields=["status", "branch"])
    return rows


def return_serials_to_supplier(*, company, branch, product, serial_numbers):
    """تعليم سيريالات كمرتجعة للمورّد (مرتجع شراء)."""
    serials = _clean_serials(serial_numbers)
    if not serials:
        raise ValueError(f"المنتج {product.name} متتبع بالسيريال — حدّد أرقام السيريال المرتجعة.")
    rows = list(ProductSerial.objects.select_for_update().filter(company=company, serial_number__in=serials))
    by_number = {r.serial_number: r for r in rows}
    missing = [s for s in serials if s not in by_number]
    if missing:
        raise ValueError(f"أرقام سيريال غير موجودة: {', '.join(missing[:5])}.")
    for number in serials:
        row = by_number[number]
        if row.product_id != product.pk:
            raise ValueError(f"السيريال {number} لا يخص المنتج {product.name}.")
        if row.branch_id != branch.pk:
            raise ValueError(f"السيريال {number} ليس في هذا الفرع.")
        if row.status != ProductSerial.Status.AVAILABLE:
            raise ValueError(f"السيريال {number} ليس متاحًا للارتجاع (حالته: {row.get_status_display()}).")
    for row in rows:
        row.status = ProductSerial.Status.RETURNED
        row.save(update_fields=["status"])
    return rows


def sync_vehicle_branch(*, company, product, serial_numbers, to_branch):
    """سيارات 11 / NCAR-2: فرع سجل السيارة يتبع سيريالها عند التحويل.

    السيريال كان ينتقل لفرع الوجهة و``Vehicle.branch`` يبقى في فرع
    المصدر، فيرفض حارس البيع بيعها من فاتورة الوجهة «مسجلة في فرع
    آخر». المطابقة بالشركة والصنف ورقم الشاسيه (= السيريال)،
    والمباعة/الملغاة/التالفة لا تُنقل: سجلها تاريخي لا مخزون قائم.
    استيراد كسول عبر apps حتى لا تدور retail على cartrade.
    """
    serials = _clean_serials(serial_numbers)
    if not serials:
        return 0
    from django.apps import apps

    vehicle_model = apps.get_model("cartrade", "Vehicle")
    if vehicle_model is None:
        return 0
    return (
        vehicle_model.objects.filter(
            company=company,
            product=product,
            chassis_number__in=serials,
            status__in=("AVAILABLE", "RESERVED"),
        )
        .exclude(branch=to_branch)
        .update(branch=to_branch)
    )


def move_serials(*, to_branch, serial_numbers, company, product, from_branch=None):
    """نقل سيريالات متاحة إلى فرع آخر (تحويل مخزون).

    from_branch فرع التحويل المصدر: سيريال في فرع ثالث كان يُنقل
    بمعرفة رقمه وحده، فيخرج من فرع لم يشحنه شيء ويظهر في الوجهة.
    """
    serials = _clean_serials(serial_numbers)
    if not serials:
        raise ValueError(f"المنتج {product.name} متتبع بالسيريال — حدّد أرقام السيريال المنقولة.")
    rows = list(ProductSerial.objects.select_for_update().filter(company=company, serial_number__in=serials))
    by_number = {r.serial_number: r for r in rows}
    missing = [s for s in serials if s not in by_number]
    if missing:
        raise ValueError(f"أرقام سيريال غير موجودة: {', '.join(missing[:5])}.")
    for number in serials:
        row = by_number[number]
        if row.product_id != product.pk:
            raise ValueError(f"السيريال {number} لا يخص المنتج {product.name}.")
        if from_branch is not None and row.branch_id != from_branch.pk:
            raise ValueError(f"السيريال {number} ليس في فرع التحويل المصدر — لا يُنقل من فرع آخر.")
        if row.status != ProductSerial.Status.AVAILABLE:
            raise ValueError(f"السيريال {number} ليس متاحًا للنقل (حالته: {row.get_status_display()}).")
    for row in rows:
        row.branch = to_branch
        row.save(update_fields=["branch"])
    sync_vehicle_branch(company=company, product=product, serial_numbers=serials, to_branch=to_branch)
    return rows


def pick_batch_fefo(*, company, branch, product, quantity, on_date=None):
    """تشغيلة واحدة تكفي الكمية، بأقدم صلاحية أولًا (FEFO) — للبيع.

    البيع يخصّ بندًا واحدًا بتشغيلة واحدة (البند يحمل مفتاح تشغيلة واحدًا)،
    فالتوزيع التلقائي على أكثر من تشغيلة يعني شقّ البند — لا يُفعل صامتًا.
    ترجع التشغيلة أو ترفع ValueError يسمّي التشغيلات المتاحة بترتيب FEFO
    حتى يختار المستخدم ويشقّ البند بنفسه.
    """
    quantity = Decimal(str(quantity))
    if quantity <= 0:
        raise ValueError("كمية الصرف يجب أن تكون أكبر من صفر.")
    batches = list(
        ProductBatch.objects.filter(company=company, branch=branch, product=product, quantity__gt=0).order_by(
            "expiry_date", "id"
        )
    )
    usable = [b for b in batches if not b.is_expired_on(on_date)]
    for batch in usable:
        if batch.quantity >= quantity:
            return batch
    available = sum((b.quantity for b in usable), Decimal("0"))
    detail = "، ".join(f"{b.batch_number}: {b.quantity}" for b in usable) or "لا تشغيلة سارية"
    if available < quantity:
        raise ValueError(
            f"رصيد تشغيلات {product.name} غير كافٍ (المطلوب {quantity}، المتاح {available}) — "
            f"المتاح بترتيب أقدم صلاحية: {detail}."
        )
    raise ValueError(
        f"لا تشغيلة واحدة من {product.name} تكفي الكمية {quantity} (المتاح بترتيب أقدم صلاحية: {detail}) — "
        "اقسم البند على تشغيلتين أو أكثر ثم رحّل."
    )


def consume_tracked_stock(*, company, branch, product, quantity, on_date=None, warehouse=None):
    """صرف داخلي لكمية من منتج متتبع (صرف دواء من روشتة، صرف مواد لمشروع).

    المنتج المتتبع بالتشغيلة يُصرف من تشغيلات الفرع بأقدم صلاحية أولًا
    وبلا تشغيلة منتهية (المسار التلقائي نفسه في consume_batch_fifo)،
    والمنتج المتتبع بالسيريال يُصرف من السيريالات المتاحة في الفرع
    بأقدم إدخال وتُعلَّم مباعة — فلا يبقى سيريال «متاحًا» بعد خروجه
    ولا يُصرف سيريال من فرع آخر. يعيد أرقام السيريالات المصروفة
    (قائمة فارغة للمنتج غير المتتبع أو المتتبع بالتشغيلة).
    """
    quantity = Decimal(str(quantity))
    if quantity <= 0:
        raise ValueError("كمية الصرف يجب أن تكون أكبر من صفر.")
    mode = getattr(product, "tracking_mode", None)
    if mode == Product.TrackingMode.BATCH:
        # صرف داخلي (دواء من روشتة، مواد لمشروع) ليس نقلًا ولا ردًّا للمورد:
        # لا يُصرف من تشغيلة منتهية.
        consume_batch_fifo(
            company=company,
            branch=branch,
            product=product,
            quantity=quantity,
            skip_expired=True,
            on_date=on_date,
            warehouse=warehouse,
        )
        return []
    if mode == Product.TrackingMode.SERIAL:
        if quantity != quantity.to_integral_value():
            raise ValueError(f"كمية {product.name} المتتبع بالسيريال يجب أن تكون عددًا صحيحًا.")
        needed = int(quantity)
        rows = list(
            ProductSerial.objects.select_for_update()
            .filter(
                company=company,
                branch=branch,
                product=product,
                status=ProductSerial.Status.AVAILABLE,
            )
            .order_by("id")
        )
        if len(rows) < needed:
            raise ValueError(
                f"السيريالات المتاحة من {product.name} في هذا الفرع {len(rows)} والمطلوب {needed} — لم يُصرف شيء."
            )
        chosen = rows[:needed]
        sell_serials(chosen)
        return [row.serial_number for row in chosen]
    return []


def near_expiry_batches(company, days=30):
    """تشغيلات بكميات موجبة تنتهي خلال N يومًا (أو منتهية) — للتنبيهات."""
    today = _today()
    soon = today + datetime.timedelta(days=days)
    return (
        ProductBatch.objects.filter(
            company=company,
            quantity__gt=0,
            expiry_date__isnull=False,
            expiry_date__lte=soon,
        )
        .select_related("product", "branch")
        .order_by("expiry_date")
    )
