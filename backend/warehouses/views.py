"""واجهات المخازن ومواقع التخزين."""

from django.db import transaction
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.filters import SearchFilter
from rest_framework.response import Response

from core.permissions import BranchScopedMixin, CompanyScopedMixin
from retail.models import Product

from audit.services import log_action, log_model_change

from .models import StorageLocation, Warehouse, WarehouseTransfer
from .serializers import (
    StorageLocationSerializer,
    WarehouseSerializer,
    WarehouseTransferSerializer,
)
from .services import (
    cancel_warehouse_transfer,
    post_warehouse_transfer,
    set_default_warehouse,
    warehouse_stock_summary,
)

READ = ("warehouses", "view")
EDIT = ("warehouses", "edit")


class WarehouseViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = Warehouse.objects.select_related("branch").all()
    serializer_class = WarehouseSerializer
    filter_backends = [SearchFilter]
    search_fields = ["code", "name"]
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "create": ("warehouses", "create"),
        "update": EDIT,
        "partial_update": EDIT,
        "destroy": ("warehouses", "delete"),
        "set_default": EDIT,
        "stock": READ,
    }

    def get_queryset(self):
        qs = super().get_queryset()
        branch = self.request.query_params.get("branch")
        if branch:
            qs = qs.filter(branch_id=branch)
        is_transit = self.request.query_params.get("is_transit")
        if is_transit in ("0", "1"):
            qs = qs.filter(is_transit=(is_transit == "1"))
        is_default = self.request.query_params.get("is_default")
        if is_default in ("0", "1"):
            qs = qs.filter(is_default=(is_default == "1"))
        return qs

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        ctx["company"] = self.get_company()
        return ctx

    @action(detail=True, methods=["post"], url_path="set-default")
    def set_default(self, request, pk=None):
        """تعيين هذا المخزن افتراضيًا لفرعه (يلغي افتراضية غيره)."""
        warehouse = self.get_object()
        with transaction.atomic():
            set_default_warehouse(warehouse)
        return Response(WarehouseSerializer(warehouse).data)

    @action(detail=True, methods=["get"], url_path="stock")
    def stock(self, request, pk=None):
        """أرصدة هذا المخزن: منتج + كمية + قيمة."""
        warehouse = self.get_object()
        return Response(warehouse_stock_summary(company=self.get_company(), warehouse=warehouse))


class StorageLocationViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = StorageLocation.objects.select_related("warehouse", "parent").all()
    serializer_class = StorageLocationSerializer
    filter_backends = [SearchFilter]
    search_fields = ["code", "name"]
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "create": ("warehouses", "create"),
        "update": EDIT,
        "partial_update": EDIT,
        "destroy": ("warehouses", "delete"),
        "balances": READ,
    }

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        ctx["company"] = self.get_company()
        return ctx

    def get_queryset(self):
        qs = super().get_queryset()
        warehouse = self.request.query_params.get("warehouse")
        if warehouse:
            qs = qs.filter(warehouse_id=warehouse)
        parent = self.request.query_params.get("parent")
        if parent == "null":
            qs = qs.filter(parent__isnull=True)
        elif parent:
            qs = qs.filter(parent_id=parent)
        kind = self.request.query_params.get("kind")
        if kind:
            qs = qs.filter(kind=kind)
        return qs

    @action(detail=True, methods=["get"], url_path="balances")
    def balances(self, request, pk=None):
        """أرصدة المنتجات في هذا الموقع (من سجل الحركات)."""
        from .services import location_balance

        location = self.get_object()
        company = self.get_company()
        rows = []
        for product in Product.objects.filter(company=company).order_by("name"):
            qty = location_balance(company=company, warehouse=location.warehouse, location=location, product=product)
            if qty != 0:
                rows.append(
                    {
                        "product_id": product.pk,
                        "product_name": product.name,
                        "product_sku": product.sku,
                        "quantity": str(qty),
                    }
                )
        return Response(rows)


# ---------------------------------------------------------------------------
# سجل تدقيق تحويلات المخازن: لقطة (رأس + بنود) لمقارنة قديم ← جديد.
# ---------------------------------------------------------------------------
_WAREHOUSE_TRANSFER_AUDIT_FIELDS = (
    "branch",
    "from_warehouse",
    "to_warehouse",
    "transfer_date",
    "notes",
)
_WAREHOUSE_TRANSFER_HEADER_LABELS = {
    "branch": "الفرع",
    "from_warehouse": "من مخزن",
    "to_warehouse": "إلى مخزن",
    "transfer_date": "التاريخ",
    "notes": "الملاحظات",
}


def _warehouse_transfer_snapshot(transfer) -> dict:
    """لقطة تحويل مخازن (رأس + بنود) لمقارنة قديم ← جديد في سجل التدقيق."""
    return {
        "branch": transfer.branch_id,
        "from_warehouse": transfer.from_warehouse_id,
        "to_warehouse": transfer.to_warehouse_id,
        "transfer_date": str(transfer.transfer_date),
        "notes": transfer.notes or "",
        "lines": [
            {
                "product": line.product_id,
                "product_name": line.product.name,
                "batch": line.batch_id,
                "quantity": str(line.quantity),
            }
            for line in transfer.lines.select_related("product").all()
        ],
    }


def _warehouse_transfer_changes(old, new) -> list:
    """قائمة تغييرات قديم ← جديد (رأس + بنود) بأسماء عربية للعرض في السجل."""
    changes = []
    for field, label in _WAREHOUSE_TRANSFER_HEADER_LABELS.items():
        if str(old.get(field)) != str(new.get(field)):
            changes.append(
                {
                    "field": label,
                    "old": "" if old.get(field) is None else str(old.get(field)),
                    "new": "" if new.get(field) is None else str(new.get(field)),
                }
            )
    old_lines = {(line["product"], line["batch"]): line for line in old.get("lines", [])}
    new_lines = {(line["product"], line["batch"]): line for line in new.get("lines", [])}
    for key in sorted(set(old_lines) | set(new_lines), key=str):
        before = old_lines.get(key)
        after = new_lines.get(key)
        name = (after or before or {}).get("product_name", "")
        if before is None:
            changes.append({"field": f"بند «{name}»", "old": "", "new": f"الكمية {after['quantity']}"})
        elif after is None:
            changes.append({"field": f"بند «{name}»", "old": f"الكمية {before['quantity']}", "new": ""})
        elif before["quantity"] != after["quantity"]:
            changes.append(
                {
                    "field": f"بند «{name}» — الكمية",
                    "old": before["quantity"],
                    "new": after["quantity"],
                }
            )
    return changes


class WarehouseTransferViewSet(BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = (
        WarehouseTransfer.objects.select_related("branch", "from_warehouse", "to_warehouse")
        .prefetch_related("lines__product")
        .all()
    )
    serializer_class = WarehouseTransferSerializer
    filter_backends = [SearchFilter]
    search_fields = ["number"]
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "create": ("warehouses", "create"),
        "update": EDIT,
        "partial_update": EDIT,
        "destroy": ("warehouses", "delete"),
        "post": ("warehouses", "post"),
        "cancel": EDIT,
    }

    def get_queryset(self):
        qs = super().get_queryset()
        branch = self.get_active_branch()
        if branch is not None:
            from django.db.models import Q

            qs = qs.filter(Q(branch=branch) | Q(to_warehouse__branch=branch) | Q(branch__isnull=True))
        warehouse = self.request.query_params.get("warehouse")
        if warehouse:
            from django.db.models import Q

            qs = qs.filter(Q(from_warehouse_id=warehouse) | Q(to_warehouse_id=warehouse))
        status_param = self.request.query_params.get("status")
        if status_param:
            qs = qs.filter(status=status_param)
        return qs

    def perform_create(self, serializer):
        company = self.get_company()
        from_warehouse = serializer.validated_data.get("from_warehouse")
        branch = serializer.validated_data.get("branch")
        if branch is None and from_warehouse is not None:
            branch = from_warehouse.branch
        transfer = serializer.save(company=company, branch=branch)
        log_model_change(
            instance=transfer,
            fields=_WAREHOUSE_TRANSFER_AUDIT_FIELDS,
            action="create",
            resource_type="warehouse_transfer",
            user=self.request.user,
            label=transfer.number,
            details={"lines": _warehouse_transfer_snapshot(transfer)["lines"]},
        )

    def perform_update(self, serializer):
        # تعديل المسودة (وغالبًا بنودها) حدث مستقل — اللقطة قبل الحفظ
        # مقابل الحالة بعده.
        before = _warehouse_transfer_snapshot(self.get_object())
        transfer = serializer.save()
        fresh = WarehouseTransfer.objects.prefetch_related("lines__product").get(pk=transfer.pk)
        changes = _warehouse_transfer_changes(before, _warehouse_transfer_snapshot(fresh))
        if changes:
            log_action(
                user=self.request.user,
                company=transfer.company,
                action="update",
                resource_type="warehouse_transfer",
                object_id=transfer.pk,
                label=transfer.number,
                details={"changes": changes},
            )

    def perform_destroy(self, instance):
        snapshot = _warehouse_transfer_snapshot(instance)
        transfer_id, company, label = instance.pk, instance.company, instance.number
        result = super().perform_destroy(instance)
        log_action(
            user=self.request.user,
            company=company,
            action="delete",
            resource_type="warehouse_transfer",
            object_id=transfer_id,
            label=label,
            details={"snapshot": snapshot},
        )
        return result

    @action(detail=True, methods=["post"], url_path="post")
    def post(self, request, pk=None):
        """ترحيل التحويل: نقل الكمية والتكلفة بين المخزنين."""
        transfer = self.get_object()
        try:
            post_warehouse_transfer(transfer, created_by=request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(WarehouseTransferSerializer(transfer).data)

    @action(detail=True, methods=["post"], url_path="cancel")
    def cancel(self, request, pk=None):
        """إلغاء تحويل مسودة (المرحّل لا يُلغى)."""
        transfer = self.get_object()
        try:
            cancel_warehouse_transfer(transfer, created_by=request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(WarehouseTransferSerializer(transfer).data)
