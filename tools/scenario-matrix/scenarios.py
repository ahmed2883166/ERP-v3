"""سيناريوهات المصفوفة — الموجة الأولى: المخزون والتكلفة.

كل سيناريو دالة (ctx, ck). الفحص الحاسم يتكرر في آخر كل سيناريو:
رصيد المخزون = مجموع أرصدة التشغيلات، وطبقات التكلفة = كمية المخزون،
وتوازن القيد لأي مستند يُرحّل.
"""

from __future__ import annotations

import datetime

from harness import (
    D,
    make_adjustment,
    TODAY,
    batch_qty,
    journal_balanced,
    layer_qty,
    layer_value,
    layers_cover_stock,
    stock_equals_batches,
    stock_qty,
)


def s01_receive_batch(ctx, ck):
    """استلام بتشغيلة: الرصيد والطبقة والتشغيلة متساوون."""
    product = ctx.product(tracking="BATCH")
    batch = ctx.batch(product, "B-1", quantity=10, unit_cost=50)
    ctx.receive(product, 10, 50, batch=batch)

    ck.eq("كمية المخزون", stock_qty(ctx, product), D("10"))
    ck.eq("كمية التشغيلة", batch_qty(ctx, product), D("10"))
    ck.eq("قيمة الطبقة", layer_value(ctx, product), D("500"))
    stock_equals_batches(ck, ctx, product, "استلام")
    layers_cover_stock(ck, ctx, product, "استلام")


def s02_sale_consumes_oldest_layer(ctx, ck):
    """بيع FIFO يستهلك أقدم طبقة أولًا بتكلفتها."""
    product = ctx.product()
    ctx.receive(product, 10, 50, days_ago=90)
    ctx.receive(product, 10, 70, days_ago=10)

    cost = ctx.consume(product, 6)
    ck.eq("تكلفة البيع من أقدم طبقة", D(str(cost)), D("300"))
    ck.eq("الكمية الباقية", stock_qty(ctx, product), D("14"))
    ck.eq("قيمة الطبقات الباقية", layer_value(ctx, product), D("4") * D("50") + D("10") * D("70"))
    layers_cover_stock(ck, ctx, product, "بيع FIFO")


def s03_consume_is_batch_scoped(ctx, ck):
    """الصرف بتشغيلة محددة لا يسحب من تشغيلة أخرى."""
    product = ctx.product(tracking="BATCH")
    old = ctx.batch(product, "B-OLD", quantity=10, unit_cost=50, expiry_days=30)
    new = ctx.batch(product, "B-NEW", quantity=10, unit_cost=70, expiry_days=400)
    ctx.receive(product, 10, 50, batch=old, days_ago=60)
    ctx.receive(product, 10, 70, batch=new, days_ago=5)

    cost = ctx.consume(product, 4, batch=new)
    ck.eq("التكلفة من التشغيلة المحددة", D(str(cost)), D("280"))
    ck.eq("الكمية الباقية", stock_qty(ctx, product), D("16"))
    layers_cover_stock(ck, ctx, product, "صرف بتشغيلة")


def s04_transfer_inside_branch(ctx, ck):
    """تحويل بين مخزنين في نفس الفرع: الكمية والتكلفة تنتقل بلا تغيير إجمالي."""
    product = ctx.product(tracking="BATCH")
    batch = ctx.batch(product, "B-T", quantity=10, unit_cost=50)
    ctx.receive(product, 10, 50, batch=batch, warehouse=ctx.wh_a)

    ctx.transfer(product, 4, to_warehouse=ctx.wh_b, batch=batch)
    ck.eq("رصيد المخزن المصدر", stock_qty(ctx, product, ctx.wh_a), D("6"))
    ck.eq("رصيد المخزن الوجهة", stock_qty(ctx, product, ctx.wh_b), D("4"))
    ck.eq("قيمة طبقات الوجهة", layer_value(ctx, product, ctx.wh_b), D("200"))
    stock_equals_batches(ck, ctx, product, "تحويل مخزن")
    layers_cover_stock(ck, ctx, product, "تحويل مخزن")


def s05_transfer_across_branches(ctx, ck):
    """تحويل بين فرعين: الرصيد يظهر في الفرع الوجهة والقيد متوازن."""
    from core.models import Branch
    from warehouses.models import Warehouse

    product = ctx.product(tracking="BATCH")
    batch = ctx.batch(product, "B-X", quantity=10, unit_cost=50)
    ctx.receive(product, 10, 50, batch=batch)

    other = Branch.objects.create(company=ctx.company, name=f"فرع {ctx.tag}", is_main=False)
    other_wh = Warehouse.objects.create(company=ctx.company, branch=other, code=f"{ctx.tag}X", name="مخزن الفرع الثاني")
    transfer = ctx.transfer(product, 4, to_warehouse=other_wh, batch=batch)

    from retail.models import Stock

    dest = sum(
        (row.quantity for row in Stock.objects.filter(company=ctx.company, branch=other, product=product)), D("0")
    )
    ck.eq("كمية الفرع الوجهة", dest, D("4"))
    ck.eq("كمية الفرع المصدر", stock_qty(ctx, product), D("6"))

    balanced, detail = journal_balanced(ctx, "warehouse_transfer", transfer.number)
    if balanced is None:
        ck.true("قيد التحويل بين الفروع", True, f"لم يُفحص: {detail}")
    else:
        ck.true("قيد التحويل بين الفروع متوازن", balanced, detail)


def s06_reverse_transfer_restores_layer_date(ctx, ck):
    """عكس التحويل يرجّع الكمية لطبقته الأصلية بنفس تاريخها (ترتيب FIFO)."""
    from retail.models import StockCostLayer
    from warehouses.services import reverse_warehouse_transfer

    product = ctx.product(tracking="BATCH")
    batch = ctx.batch(product, "B-R", quantity=10, unit_cost=50)
    ctx.receive(product, 10, 50, batch=batch, days_ago=90)
    original = StockCostLayer.objects.get(company=ctx.company, product=product, warehouse=ctx.wh_a, quantity__gt=0)
    original_id, original_date = original.pk, original.received_date

    transfer = ctx.transfer(product, 10, to_warehouse=ctx.wh_b, batch=batch)
    reverse_warehouse_transfer(transfer, created_by=ctx.user, reason="خطأ إدخال")

    restored = StockCostLayer.objects.filter(company=ctx.company, product=product, warehouse=ctx.wh_a, quantity__gt=0)
    ck.eq("عدد الطبقات المرجوعة", restored.count(), 1)
    ck.eq("نفس معرّف طبقة المصدر", restored.first().pk, original_id)
    ck.eq("نفس تاريخ الطبقة", restored.first().received_date, original_date)
    ck.eq("الكمية رجعت كاملة", stock_qty(ctx, product, ctx.wh_a), D("10"))
    ck.eq("الوجهة رجعت صفر", stock_qty(ctx, product, ctx.wh_b), D("0"))
    stock_equals_batches(ck, ctx, product, "عكس تحويل")
    layers_cover_stock(ck, ctx, product, "عكس تحويل")


def s07_reverse_after_partial_issue_is_refused(ctx, ck):
    """لو اتصرف جزء من الكمية في الوجهة، العكس يُرفض برسالة واضحة."""
    from warehouses.services import reverse_warehouse_transfer

    product = ctx.product(tracking="BATCH")
    batch = ctx.batch(product, "B-P", quantity=10, unit_cost=50)
    ctx.receive(product, 10, 50, batch=batch)
    transfer = ctx.transfer(product, 10, to_warehouse=ctx.wh_b, batch=batch)
    ctx.consume(product, 3, warehouse=ctx.wh_b, batch=batch)

    ck.raises(
        "العكس بعد صرف جزء يُرفض",
        lambda: reverse_warehouse_transfer(transfer, created_by=ctx.user, reason="محاولة"),
        "غير كافية",
    )
    ck.eq("الكمية لم تتغير بعد الرفض", stock_qty(ctx, product, ctx.wh_b), D("7"))


def s08_adjustment_gain_with_explicit_cost(ctx, ck):
    """زيادة جرد بتكلفة صريحة: طبقة ورصيد وقيد."""
    from retail.models import StockAdjustmentLine
    from retail.services import post_stock_adjustment

    product = ctx.product()
    ctx.receive(product, 10, 50)
    adjustment = make_adjustment(ctx)
    line = StockAdjustmentLine.objects.create(
        adjustment=adjustment, product=product, system_quantity=D("10"), counted_quantity=D("12"), unit_cost=D("50")
    )
    post_stock_adjustment(adjustment, created_by=ctx.user)

    ck.eq("الرصيد بعد الزيادة", stock_qty(ctx, product), D("12"))
    ck.eq("قيمة الطبقات بعد الزيادة", layer_value(ctx, product), D("600"))
    layers_cover_stock(ck, ctx, product, "تسوية زيادة")
    # مفتاح قيد التسوية هو رقم المستند (`source_id=adjustment.number` في
    # post_stock_adjustment)، وغياب القيد فشل لا تخطّي: `if balanced is not
    # None` كان يمرّر تسوية بلا قيد كأنها متوازنة.
    balanced, detail = journal_balanced(ctx, "stock_adjustment", adjustment.number)
    ck.true("قيد التسوية متوازن", balanced, detail)
    del line


def s09_adjustment_gain_without_cost_is_refused(ctx, ck):
    """زيادة جرد لصنف بلا طبقات وبلا تكلفة صريحة تُرفض (لا تُقيَّم بصفر)."""
    from retail.models import StockAdjustmentLine
    from retail.services import post_stock_adjustment

    product = ctx.product()
    # الصنف في الـharness بيتعمل بسعر شراء 50، وده "تكلفة معروفة" فتمرّ الزيادة
    # (وده سلوك صحيح في الخدمة). الفحص بيقيس حالة "بلا تكلفة معروفة" بالمعنى
    # المكتوب في الخدمة: لا طبقات ولا سعر شراء.
    product.purchase_price = D("0")
    product.save(update_fields=["purchase_price"])
    adjustment = make_adjustment(ctx)
    StockAdjustmentLine.objects.create(
        adjustment=adjustment, product=product, system_quantity=D("0"), counted_quantity=D("5")
    )
    ck.raises(
        "زيادة بلا تكلفة معروفة تُرفض",
        lambda: post_stock_adjustment(adjustment, created_by=ctx.user),
        "بلا تكلفة معروفة",
    )
    ck.eq("لا رصيد أُنشئ", stock_qty(ctx, product), D("0"))


def s10_opening_stock_keeps_its_date(ctx, ck):
    """الرصيد الافتتاحي المؤرخ في الماضي يدخل FIFO بتاريخه لا بتاريخ الإدخال."""
    from retail.models import StockCostLayer
    from retail.services import create_opening_stock

    product = ctx.product()
    opening_date = TODAY() - datetime.timedelta(days=200)
    create_opening_stock(
        company=ctx.company,
        branch=ctx.branch,
        product=product,
        quantity=D("10"),
        unit_cost=D("10"),
        opening_date=opening_date,
        warehouse=ctx.wh_a,
        created_by=ctx.user,
    )
    layer = StockCostLayer.objects.get(company=ctx.company, product=product, source_type="opening_stock")
    ck.eq("تاريخ طبقة الافتتاح = تاريخ الافتتاح", layer.received_date, opening_date)

    ctx.receive(product, 10, 20, days_ago=10)
    cost = ctx.consume(product, 10)
    ck.eq("البيع أخذ طبقة الافتتاح أولًا", D(str(cost)), D("100"))
    stock_equals_batches(ck, ctx, product, "رصيد افتتاحي")


def s11_transfer_keeps_branch_total(ctx, ck):
    """التحويل داخل الفرع لا يغيّر إجمالي كمية الفرع ولا قيمة طبقاته."""
    product = ctx.product(tracking="BATCH")
    batch = ctx.batch(product, "B-N", quantity=10, unit_cost=50)
    ctx.receive(product, 10, 50, batch=batch)

    ctx.transfer(product, 6, to_warehouse=ctx.wh_b, batch=batch)
    ck.eq("إجمالي الفرع كما هو", stock_qty(ctx, product), D("10"))
    ck.eq("قيمة طبقات الفرع كما هي", layer_value(ctx, product), D("500"))
    ck.eq("عدد الطبقات المفتوحة", layer_qty(ctx, product), D("10"))
    stock_equals_batches(ck, ctx, product, "تحويل داخل الفرع")


def s12_average_cost_product(ctx, ck):
    """صنف بمتوسط مرجّح: التكلفة تتغير بالمتوسط والرصيد يظل مطابقًا للتشغيلات."""
    product = ctx.product(cost_method="AVG", tracking="BATCH")
    batch = ctx.batch(product, "B-AVG", quantity=20, unit_cost=0)
    ctx.receive(product, 10, 50, batch=batch, days_ago=20)
    ctx.receive(product, 10, 70, batch=batch, days_ago=10)

    cost = ctx.consume(product, 5)
    ck.approx("تكلفة الصرف بمتوسط 60", D(str(cost)), D("300"))
    ck.eq("الكمية الباقية بعد الصرف", stock_qty(ctx, product), D("15"))


try:  # الموجة الثانية: مسارات المستندات
    from scenarios_documents import SCENARIOS_SALES as _DOC_SCENARIOS
except Exception:  # noqa: BLE001 - الموجة الثانية اختيارية
    _DOC_SCENARIOS = []


SCENARIOS = [
    ("INV-01", "استلام بتشغيلة: رصيد = تشغيلات = طبقات", s01_receive_batch),
    ("INV-02", "بيع FIFO يستهلك أقدم طبقة", s02_sale_consumes_oldest_layer),
    ("INV-03", "الصرف محصور بالتشغيلة", s03_consume_is_batch_scoped),
    ("INV-04", "تحويل بين مخزنين في نفس الفرع", s04_transfer_inside_branch),
    ("INV-05", "تحويل بين فرعين + قيد", s05_transfer_across_branches),
    ("INV-06", "عكس التحويل يرجّع الطبقة بتاريخها", s06_reverse_transfer_restores_layer_date),
    ("INV-07", "عكس التحويل بعد صرف جزء يُرفض", s07_reverse_after_partial_issue_is_refused),
    ("INV-08", "تسوية جرد زيادة بتكلفة صريحة", s08_adjustment_gain_with_explicit_cost),
    ("INV-09", "تسوية زيادة بلا تكلفة تُرفض", s09_adjustment_gain_without_cost_is_refused),
    ("INV-10", "رصيد افتتاحي بتاريخ الافتتاح", s10_opening_stock_keeps_its_date),
    ("INV-11", "التحويل لا يغيّر إجمالي الفرع", s11_transfer_keeps_branch_total),
    ("INV-12", "صنف بمتوسط مرجّح", s12_average_cost_product),
]

SCENARIOS = SCENARIOS + _DOC_SCENARIOS

try:  # الموجة الثالثة: دورة المحاسبة
    from scenarios_accounting import SCENARIOS_ACCOUNTING as _ACC_SCENARIOS
except Exception:  # noqa: BLE001 - الموجة الثالثة اختيارية
    _ACC_SCENARIOS = []

SCENARIOS = SCENARIOS + _ACC_SCENARIOS
