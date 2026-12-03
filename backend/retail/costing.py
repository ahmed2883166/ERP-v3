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
"""
from decimal import Decimal

from django.db import transaction

from .models import Product, Stock, StockCostLayer, StockMovement

CENT = Decimal("0.01")
COST4 = Decimal("0.0001")


def resolve_cost_method(company, product) -> str:
    """طريقة تقييم المنتج: طريقته الخاصة، وإلا طريقة الشركة الافتراضية."""
    if product.cost_method:
        return product.cost_method
    return company.default_cost_method or "FIFO"


def standard_unit_cost(product: Product) -> Decimal:
    """التكلفة المعيارية للمنتج — صفر تعني سعر الشراء."""
    if product.standard_cost and product.standard_cost > 0:
        return product.standard_cost
    return product.purchase_price


def _get_stock(company, branch, product, lock=True) -> Stock:
    qs = Stock.objects
    if lock:
        qs = qs.select_for_update()
    stock, _ = qs.get_or_create(
        company=company, branch=branch, product=product,
        defaults={"quantity": Decimal("0"), "average_cost": Decimal("0")},
    )
    return stock


def _log_movement(*, company, branch, product, kind, quantity, unit_cost,
                  source_type="", source_id="", created_by=None):
    return StockMovement.objects.create(
        company=company, branch=branch, product=product, kind=kind,
        quantity=quantity, unit_cost=unit_cost,
        source_type=source_type, source_id=str(source_id),
        created_by=created_by,
    )


def current_unit_cost(company, branch, product) -> Decimal:
    """أفضل تكلفة وحدة حالية (للتسويات والتقييم الاحتياطي)."""
    method = resolve_cost_method(company, product)
    if method == "STD":
        return standard_unit_cost(product)
    stock = Stock.objects.filter(
        company=company, branch=branch, product=product
    ).first()
    if method == "AVG":
        if stock and stock.average_cost > 0:
            return stock.average_cost
        return product.purchase_price
    # FIFO: آخر طبقة متبقية، وإلا سعر الشراء.
    layer = StockCostLayer.objects.filter(
        company=company, branch=branch, product=product, quantity__gt=0
    ).order_by("-created_at", "-id").first()
    if layer is not None:
        return layer.unit_cost
    return product.purchase_price


def stock_value(company, branch, product) -> Decimal:
    """قيمة المخزون الحالي للمنتج في الفرع حسب طريقته."""
    stock = Stock.objects.filter(
        company=company, branch=branch, product=product
    ).first()
    if stock is None or stock.quantity <= 0:
        return Decimal("0")
    method = resolve_cost_method(company, product)
    if method == "FIFO":
        total = Decimal("0")
        for layer in StockCostLayer.objects.filter(
            company=company, branch=branch, product=product, quantity__gt=0
        ):
            total += layer.quantity * layer.unit_cost
        if total == 0:
            total = stock.quantity * product.purchase_price
        return total.quantize(CENT)
    if method == "AVG":
        unit = stock.average_cost if stock.average_cost > 0 else product.purchase_price
        return (stock.quantity * unit).quantize(CENT)
    return (stock.quantity * standard_unit_cost(product)).quantize(CENT)


@transaction.atomic
def receive_stock(*, company, branch, product, quantity, unit_cost,
                  kind=StockMovement.Kind.PURCHASE_RECEIPT,
                  source_type="", source_id="", created_by=None) -> dict:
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

    stock = _get_stock(company, branch, product)
    method = resolve_cost_method(company, product)
    variance = Decimal("0")

    if method == "FIFO":
        StockCostLayer.objects.create(
            company=company, branch=branch, product=product,
            quantity=quantity, unit_cost=unit_cost,
            source_type=source_type, source_id=str(source_id),
        )
    elif method == "AVG":
        old_qty = stock.quantity
        old_avg = stock.average_cost
        if old_qty + quantity > 0:
            stock.average_cost = (
                (old_qty * old_avg + quantity * unit_cost) / (old_qty + quantity)
            ).quantize(COST4)
    elif method == "STD":
        variance = ((unit_cost - standard_unit_cost(product)) * quantity).quantize(CENT)

    stock.quantity += quantity
    stock.save(update_fields=["quantity", "average_cost"])
    _log_movement(
        company=company, branch=branch, product=product, kind=kind,
        quantity=quantity, unit_cost=unit_cost,
        source_type=source_type, source_id=source_id, created_by=created_by,
    )
    inventory_value = (quantity * unit_cost - variance).quantize(CENT)
    return {"variance": variance, "unit_cost": unit_cost,
            "inventory_value": inventory_value}


def _consume_detail(*, company, branch, product, quantity, kind,
                    source_type="", source_id="", created_by=None):
    """الاستهلاك الداخلي: يعيد (الإجمالي، قائمة [(كمية، تكلفة وحدة)])."""
    quantity = Decimal(str(quantity))
    if quantity <= 0:
        raise ValueError("كمية الصرف يجب أن تكون أكبر من صفر.")

    stock = _get_stock(company, branch, product)
    if stock.quantity < quantity:
        raise ValueError(
            f"الكمية المتاحة من {product.name} غير كافية "
            f"(المتاح {stock.quantity}، المطلوب {quantity})."
        )
    method = resolve_cost_method(company, product)
    chunks = []
    total = Decimal("0")

    if method == "FIFO":
        remaining = quantity
        layers = list(
            StockCostLayer.objects.select_for_update().filter(
                company=company, branch=branch, product=product, quantity__gt=0
            ).order_by("created_at", "id")
        )
        for layer in layers:
            if remaining <= 0:
                break
            take = min(layer.quantity, remaining)
            chunks.append((take, layer.unit_cost))
            total += take * layer.unit_cost
            layer.quantity -= take
            layer.save(update_fields=["quantity"])
            remaining -= take
        if remaining > 0:
            # مخزون بلا طبقات (أُدخل يدويًا قبل نظام الطبقات) — بديل موثّق.
            chunks.append((remaining, product.purchase_price))
            total += remaining * product.purchase_price
    elif method == "AVG":
        unit = stock.average_cost if stock.average_cost > 0 else product.purchase_price
        chunks.append((quantity, unit))
        total = quantity * unit
    else:  # STD
        unit = standard_unit_cost(product)
        chunks.append((quantity, unit))
        total = quantity * unit

    total = total.quantize(CENT)
    stock.quantity -= quantity
    stock.save(update_fields=["quantity"])
    avg_unit = (total / quantity).quantize(COST4) if quantity else Decimal("0")
    _log_movement(
        company=company, branch=branch, product=product, kind=kind,
        quantity=-quantity, unit_cost=avg_unit,
        source_type=source_type, source_id=source_id, created_by=created_by,
    )
    return total, chunks


@transaction.atomic
def consume_stock(*, company, branch, product, quantity,
                  kind=StockMovement.Kind.SALE,
                  source_type="", source_id="", created_by=None) -> Decimal:
    """صرف كمية — يعيد إجمالي التكلفة (COGS) حسب طريقة المنتج."""
    total, _ = _consume_detail(
        company=company, branch=branch, product=product, quantity=quantity,
        kind=kind, source_type=source_type, source_id=source_id,
        created_by=created_by,
    )
    return total


@transaction.atomic
def restore_stock(*, company, branch, product, quantity, unit_cost,
                  kind=StockMovement.Kind.SALES_RETURN,
                  source_type="", source_id="", created_by=None) -> dict:
    """إعادة كمية للمخزون بتكلفة وحدة معروفة (مرتجع/عكس) — كاستلام موثّق."""
    return receive_stock(
        company=company, branch=branch, product=product, quantity=quantity,
        unit_cost=unit_cost, kind=kind,
        source_type=source_type, source_id=source_id, created_by=created_by,
    )


@transaction.atomic
def transfer_stock(*, company, from_branch, to_branch, product, quantity,
                   source_type="", source_id="", created_by=None) -> Decimal:
    """نقل كمية + تكلفتها بين فرعين. يعيد إجمالي التكلفة المنقولة."""
    if from_branch.pk == to_branch.pk:
        raise ValueError("فرع المصدر والوجهة هما نفس الفرع.")
    total, chunks = _consume_detail(
        company=company, branch=from_branch, product=product, quantity=quantity,
        kind=StockMovement.Kind.TRANSFER_OUT,
        source_type=source_type, source_id=source_id, created_by=created_by,
    )
    method = resolve_cost_method(company, product)
    dest_stock = _get_stock(company, to_branch, product)
    if method == "FIFO":
        for qty, unit_cost in chunks:
            StockCostLayer.objects.create(
                company=company, branch=to_branch, product=product,
                quantity=qty, unit_cost=unit_cost,
                source_type=source_type, source_id=str(source_id),
            )
    elif method == "AVG":
        avg_unit = (total / Decimal(str(quantity))).quantize(COST4)
        old_qty = dest_stock.quantity
        old_avg = dest_stock.average_cost
        qty = Decimal(str(quantity))
        if old_qty + qty > 0:
            dest_stock.average_cost = (
                (old_qty * old_avg + qty * avg_unit) / (old_qty + qty)
            ).quantize(COST4)
    dest_stock.quantity += Decimal(str(quantity))
    dest_stock.save(update_fields=["quantity", "average_cost"])
    _log_movement(
        company=company, branch=to_branch, product=product,
        kind=StockMovement.Kind.TRANSFER_IN,
        quantity=Decimal(str(quantity)),
        unit_cost=(total / Decimal(str(quantity))).quantize(COST4),
        source_type=source_type, source_id=source_id, created_by=created_by,
    )
    return total


@transaction.atomic
def remove_receipt_layers(*, company, branch, product, quantity, unit_cost,
                           source_type, source_id, created_by=None) -> Decimal:
    """إلغاء استلام: سحب الكمية المستلمة من المخزون.

    - FIFO: تُحذف طبقات ذلك الاستلام بعينها، ويُرفض إن كان جزء منها
      قد صُرف بالفعل (بِيع مثلًا).
    - AVG/STD: البضاعة قابلة للتبادل — يُسحب المبلغ بتكلفة الاستلام الأصلية
      ويُعاد حساب المتوسط (AVG) وفقًا لذلك.
    يعيد إجمالي قيمة الكمية المسحوبة.
    """
    quantity = Decimal(str(quantity))
    unit_cost = Decimal(str(unit_cost))
    if quantity <= 0:
        raise ValueError("الكمية يجب أن تكون أكبر من صفر.")
    stock = _get_stock(company, branch, product)
    if stock.quantity < quantity:
        raise ValueError(
            f"الكمية المتاحة من {product.name} غير كافية لإلغاء الاستلام "
            f"(المتاح {stock.quantity}، المطلوب {quantity})."
        )
    method = resolve_cost_method(company, product)
    total = Decimal("0")
    if method == "FIFO":
        layers = list(
            StockCostLayer.objects.select_for_update().filter(
                company=company, branch=branch, product=product,
                source_type=source_type, source_id=str(source_id), quantity__gt=0,
            ).order_by("created_at", "id")
        )
        remaining_in_layers = sum((l.quantity for l in layers), Decimal("0"))
        if remaining_in_layers < quantity:
            raise ValueError(
                f"تم صرف جزء من الكمية المستلمة من {product.name} — "
                "لا يمكن إلغاء الاستلام."
            )
        remaining = quantity
        for layer in layers:
            if remaining <= 0:
                break
            take = min(layer.quantity, remaining)
            total += take * layer.unit_cost
            layer.quantity -= take
            layer.save(update_fields=["quantity"])
            remaining -= take
        total = total.quantize(CENT)
    else:
        total = (quantity * unit_cost).quantize(CENT)
        if method == "AVG":
            old_qty = stock.quantity
            old_avg = stock.average_cost
            new_qty = old_qty - quantity
            if new_qty > 0 and old_qty > 0:
                stock.average_cost = (
                    (old_qty * old_avg - total) / new_qty
                ).quantize(COST4)
                if stock.average_cost < 0:
                    stock.average_cost = Decimal("0")
    stock.quantity -= quantity
    stock.save(update_fields=["quantity", "average_cost"])
    _log_movement(
        company=company, branch=branch, product=product,
        kind=StockMovement.Kind.PURCHASE_RETURN,
        quantity=-quantity,
        unit_cost=(total / quantity).quantize(COST4) if quantity else Decimal("0"),
        source_type=source_type, source_id=source_id, created_by=created_by,
    )
    return total
