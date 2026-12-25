"""تهيئة تكلفة المخزون لمرة واحدة — بناء المتوسط والطبقات من الحركات التاريخية.

أرصدة أُدخلت قبل نظام الطبقات (أو رُحّلت قبل تسجيل التكلفة) كانت تُكلَّف
بسعر الشراء الحالي عند كل صرف، فيختلف COGS عن التكلفة الفعلية. هذه
التهيئة تبني لمرة واحدة:

- AVG: متوسط تكلفة من طبقات قائمة، وإلا من حركات الاستلام التاريخية.
- FIFO: طبقات تكلفة للكمية غير المغطاة من حركات الاستلام بترتيبها.
- STD: لا شيء (التكلفة معيارية على مستوى المنتج).

الرصيد الذي لا حركات استلام له يبقى بلا تهيئة، والجزء الذي لا تغطيه
الحركات يُسعّر بتكلفة آخر استلام كتقدير تاريخي — ويُوسم المنتج في
الحالتين ``cost_estimated`` حتى يعرف المحاسب أن تكلفته مقدَّرة لا فعلية.
"""

import logging
from decimal import Decimal

from django.db import transaction

from .costing import COST4, _layered_quantity, resolve_cost_method

logger = logging.getLogger(__name__)

# أنواع الحركات التي تمثل دخولًا بتكلفة معروفة — مصدر بناء الطبقات.
RECEIPT_KINDS = (
    "PURCHASE_RECEIPT",
    "OPENING",
    "SALES_RETURN",
    "TRANSFER_IN",
    "ADJUSTMENT_GAIN",
)


def _receipt_movements(company, stock, StockMovement):
    qs = StockMovement.objects.filter(
        company=company,
        branch=stock.branch,
        product=stock.product,
        quantity__gt=0,
        unit_cost__gt=0,
        kind__in=RECEIPT_KINDS,
    )
    if stock.warehouse_id is None:
        qs = qs.filter(warehouse__isnull=True)
    else:
        qs = qs.filter(warehouse=stock.warehouse)
    return qs.order_by("movement_date", "id")


def _layers_value(stock, StockCostLayer):
    qs = StockCostLayer.objects.filter(
        company=stock.company, branch=stock.branch, product=stock.product, quantity__gt=0
    )
    if stock.warehouse_id is None:
        qs = qs.filter(warehouse__isnull=True)
    else:
        qs = qs.filter(warehouse=stock.warehouse)
    return sum((layer.quantity * layer.unit_cost for layer in qs), Decimal("0"))


def _models_for(apps):
    """أصناف النماذج المستخدمة: الحيّة، أو التاريخية عند التشغيل من هجرة.

    هجرة بيانات تُشغَّل وصف الجداول عند نقطتها، لا وصف اليوم: قراءة نموذج
    حيّ هناك تختار أعمدة أُضيفت لاحقًا فتفشل بـ«column ... does not exist»
    على أي قاعدة فيها بيانات. `apps` يعطي النسخة التاريخية الصحيحة.
    """
    if apps is None:
        from core.models import Company

        from .models import Product, Stock, StockCostLayer, StockMovement

        return Company, Product, Stock, StockCostLayer, StockMovement
    return (
        apps.get_model("core", "Company"),
        apps.get_model("retail", "Product"),
        apps.get_model("retail", "Stock"),
        apps.get_model("retail", "StockCostLayer"),
        apps.get_model("retail", "StockMovement"),
    )


@transaction.atomic
def initialize_stock_costs(*, company=None, dry_run=False, apps=None) -> dict:
    """تهيئة متوسط/طبقات كل رصيد غير مهيأ. يعيد ملخصًا بالأرقام."""
    Company, Product, Stock, StockCostLayer, StockMovement = _models_for(apps)

    companies = [company] if company is not None else list(Company.objects.all())
    summary = {"stocks": 0, "averages": 0, "layers": 0, "unresolved": 0, "skipped": 0}
    for comp in companies:
        stocks = Stock.objects.filter(company=comp).select_related("branch", "product").order_by("pk")
        for stock in stocks:
            summary["stocks"] += 1
            product = stock.product
            method = resolve_cost_method(comp, product)
            if method == "STD":
                summary["skipped"] += 1
                continue
            layered = _layered_quantity(
                company=comp,
                branch=stock.branch,
                product=product,
                warehouse=stock.warehouse,
                layer_model=StockCostLayer,
            )
            uncovered = stock.quantity - layered
            if method == "AVG" and not stock.average_cost_initialized and stock.quantity > 0:
                if layered > 0:
                    average = (_layers_value(stock, StockCostLayer) / layered).quantize(COST4)
                else:
                    receipts = list(_receipt_movements(comp, stock, StockMovement))
                    total_qty = sum((row.quantity for row in receipts), Decimal("0"))
                    total_value = sum((row.quantity * row.unit_cost for row in receipts), Decimal("0"))
                    average = (total_value / total_qty).quantize(COST4) if total_qty > 0 else None
                if average is None:
                    summary["unresolved"] += 1
                    if not dry_run and not product.cost_estimated:
                        Product.objects.filter(pk=product.pk).update(cost_estimated=True)
                    continue
                summary["averages"] += 1
                if not dry_run:
                    stock.average_cost = average
                    stock.average_cost_initialized = True
                    stock.save(update_fields=["average_cost", "average_cost_initialized"])
            if uncovered <= 0:
                continue
            receipts = list(_receipt_movements(comp, stock, StockMovement))
            if not receipts:
                summary["unresolved"] += 1
                if not dry_run and not product.cost_estimated:
                    Product.objects.filter(pk=product.pk).update(cost_estimated=True)
                continue
            remaining = uncovered
            for row in receipts:
                if remaining <= 0:
                    break
                take = min(row.quantity, remaining)
                summary["layers"] += 1
                if not dry_run:
                    StockCostLayer.objects.create(
                        company=comp,
                        branch=stock.branch,
                        warehouse=stock.warehouse,
                        product=product,
                        quantity=take,
                        unit_cost=row.unit_cost,
                        source_type="cost_initialization",
                        source_id=str(stock.pk),
                        received_date=row.movement_date,
                    )
                remaining -= take
            if remaining > 0:
                # الحركات لا تغطي الرصيد كله: الجزء الباقي بتكلفة آخر استلام
                # (أفضل تقدير تاريخي متاح) بدل تركه بلا طبقة تُكلَّف بسعر
                # الشراء الحالي عند أول صرف.
                # الجزء الذي لا تغطيه الحركات مسعّر بتكلفة آخر استلام —
                # تقدير تاريخي لا طبقة حقيقية، فيُوسم المنتج مثل حالة
                # انعدام الحركات تمامًا.
                summary["layers"] += 1
                if not dry_run:
                    Product.objects.filter(pk=product.pk).update(cost_estimated=True)
                    StockCostLayer.objects.create(
                        company=comp,
                        branch=stock.branch,
                        warehouse=stock.warehouse,
                        product=product,
                        quantity=remaining,
                        unit_cost=receipts[-1].unit_cost,
                        source_type="cost_initialization",
                        source_id=str(stock.pk),
                        received_date=receipts[-1].movement_date,
                    )
    if summary["unresolved"]:
        logger.warning(
            "تهيئة تكلفة المخزون: %s رصيدًا بلا حركات استلام تاريخية — تكلفته بسعر الشراء موسومة cost_estimated.",
            summary["unresolved"],
        )
    return summary
