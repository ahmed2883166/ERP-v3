"""التقاط دليل شريحة الاستلام كتابةً — مرحلة 1ب من M-083.

يُستدعى من مسار تسجيل حركة المخزون الوحيد لأصناف المتوسط المرجح فقط.
لا يمسّ الكمية ولا التكلفة ولا القيود: يضيف سطر دليل داخل نفس معاملة
الحركة. غياب الدليل لا يمنع الحركة؛ الذي يُمنع لاحقًا هو ترحيل تكلفة
إضافية على كمية غير مثبتة.
"""

from decimal import Decimal

from django.db.models import Sum

_RECEIPT_SOURCES = ("purchase_invoice_line", "goods_receipt_line")


def _origin_key(movement) -> str:
    return f"{movement.source_type}:{movement.source_id}"


def _open_origins(evidence_model, movement):
    """أصول مثبتة لها رصيد موجب في مخزن الحركة نفسه."""
    rows = (
        evidence_model.objects.filter(
            company_id=movement.company_id,
            branch_id=movement.branch_id,
            product_id=movement.product_id,
            warehouse_id=movement.warehouse_id,
            kind__in=[evidence_model.Kind.RECEIPT, evidence_model.Kind.SALE],
        )
        .values("origin_key")
        .annotate(balance=Sum("quantity"))
    )
    return [(row["origin_key"], row["balance"]) for row in rows if row["balance"] > 0]


def _poison(evidence_model, movement, reason):
    """أي حركة غير بيع تُفقد نسبة الكمية إلى أصل بعينه في هذا المخزن."""
    origins = evidence_model.objects.filter(
        company_id=movement.company_id,
        branch_id=movement.branch_id,
        product_id=movement.product_id,
        warehouse_id=movement.warehouse_id,
        kind=evidence_model.Kind.RECEIPT,
    ).values_list("origin_key", flat=True)
    created = 0
    for origin in set(origins):
        _, made = evidence_model.objects.get_or_create(
            movement=movement,
            origin_key=origin,
            defaults={
                "company_id": movement.company_id,
                "branch_id": movement.branch_id,
                "warehouse_id": movement.warehouse_id,
                "product_id": movement.product_id,
                "kind": evidence_model.Kind.UNPROVEN,
                "quantity": Decimal("0"),
                "reason": reason,
            },
        )
        created += int(made)
    return created


def record_movement_evidence(movement) -> None:
    """يسجّل حدث الدليل لحركة مخزون واحدة. يُنادى داخل معاملة الحركة."""
    from retail.models import StockMovement

    from .models import StockLotEvidence as Evidence

    if movement.quantity == 0:
        return
    if movement.kind == StockMovement.Kind.PURCHASE_RECEIPT and movement.source_type in _RECEIPT_SOURCES:
        Evidence.objects.get_or_create(
            movement=movement,
            origin_key=_origin_key(movement),
            defaults={
                "company_id": movement.company_id,
                "branch_id": movement.branch_id,
                "warehouse_id": movement.warehouse_id,
                "product_id": movement.product_id,
                "kind": Evidence.Kind.RECEIPT,
                "quantity": movement.quantity,
            },
        )
        return
    if movement.kind == StockMovement.Kind.SALE and movement.quantity < 0:
        taken = -movement.quantity
        origins = _open_origins(Evidence, movement)
        if len(origins) == 1 and origins[0][1] >= taken:
            Evidence.objects.get_or_create(
                movement=movement,
                origin_key=origins[0][0],
                defaults={
                    "company_id": movement.company_id,
                    "branch_id": movement.branch_id,
                    "warehouse_id": movement.warehouse_id,
                    "product_id": movement.product_id,
                    "kind": Evidence.Kind.SALE,
                    "quantity": -taken,
                },
            )
            return
        Evidence.objects.get_or_create(
            movement=movement,
            origin_key="",
            defaults={
                "company_id": movement.company_id,
                "branch_id": movement.branch_id,
                "warehouse_id": movement.warehouse_id,
                "product_id": movement.product_id,
                "kind": Evidence.Kind.AMBIGUOUS_SALE,
                "quantity": -taken,
                "reason": "بيع من مخزن فيه أكثر من أصل أو بلا أصل مثبت كافٍ.",
            },
        )
        return
    _poison(Evidence, movement, f"حركة {movement.get_kind_display()} بلا ربط بأصل استلام.")


def origin_is_proven(*, company, branch, product, origin_key) -> bool:
    """أصل لم تُفقد نسبته بأي حركة غامضة في أي مخزن بالفرع."""
    from .models import StockLotEvidence as Evidence

    return not Evidence.objects.filter(
        company=company,
        branch=branch,
        product=product,
        origin_key=origin_key,
        kind=Evidence.Kind.UNPROVEN,
    ).exists()


def proven_balance(*, company, branch, product, origin_key) -> Decimal:
    from .models import StockLotEvidence as Evidence

    total = Evidence.objects.filter(
        company=company,
        branch=branch,
        product=product,
        origin_key=origin_key,
        kind__in=[Evidence.Kind.RECEIPT, Evidence.Kind.SALE],
    ).aggregate(total=Sum("quantity"))["total"]
    return total or Decimal("0")
