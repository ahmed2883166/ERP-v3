"""واجهات المخازن ومواقع التخزين."""

from decimal import Decimal, InvalidOperation

from django.db import transaction
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.filters import SearchFilter
from rest_framework.response import Response

from core.numbering import display_number
from core.permissions import (
    BranchScopedMixin,
    CompanyScopedMixin,
    can_view_all_branches,
    fill_branch,
)
from retail.models import Product

from audit.history import DocumentHistoryMixin
from audit.services import log_action, log_model_change

from .models import StorageLocation, Warehouse, WarehouseTransfer
from .serializers import (
    StorageLocationSerializer,
    WarehouseLookupSerializer,
    WarehouseSerializer,
    WarehouseTransferSerializer,
)
from .services import (
    cancel_warehouse_transfer,
    post_warehouse_transfer,
    reverse_warehouse_transfer,
    product_availability,
    set_default_warehouse,
    warehouse_stock_summary,
)

READ = ("warehouses", "view")
EDIT = ("warehouses", "edit")


def _warehouse_has_stock(warehouse) -> bool:
    """هل للمخزن أرصدة أو حركات مخزون؟

    صفوف المخزون والحركات تحمل فرعها الخاص، فنقل المخزن إلى فرع آخر
    بعدها يفصل رصيده عن فرعه — والمنع هنا كمنع إعادة ربط حساب الخزينة
    بعد وجود حركات عليه.
    """
    from retail.models import Stock, StockMovement

    return (
        Stock.objects.filter(warehouse=warehouse).exclude(quantity=0).exists()
        or StockMovement.objects.filter(warehouse=warehouse).exists()
    )


class WarehouseViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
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
        "lookup": READ,
        "availability": READ,
    }

    def get_queryset(self):
        # نطاق الفرع: مستخدم محدود بفرع لا يرى مخازن فرع آخر (وإن عرف رقمها).
        qs = self.apply_branch_filter(super().get_queryset())
        branch = self.request.query_params.get("branch")
        if branch and str(branch).isdigit():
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

    def perform_create(self, serializer):
        # الفرع: النشط إن لم يُرسل، وفرع آخر مرفوض لمستخدم محدود بفرع.
        fill_branch(serializer, self)
        super().perform_create(serializer)

    def perform_update(self, serializer):
        # نقل مخزن قائم إلى فرع آخر لمدير الشركة/صلاحية branch:all وحدهم —        # مستخدم محدود بفرع لا يُخرج مخزنه من نطاقه بتعديل الفرع — وممنوع
        # بعد وجود أرصدة أو حركات مخزون على المخزن.
        new_branch = serializer.validated_data.get("branch")
        instance = serializer.instance
        if new_branch is not None and new_branch.pk != instance.branch_id:
            if not can_view_all_branches(self.request.user, self.get_company()):
                raise PermissionDenied("لا يمكن نقل المخزن إلى فرع آخر.")
            if _warehouse_has_stock(instance):
                raise ValidationError(
                    {
                        "branch": (
                            "لا يمكن تغيير فرع المخزن بعد وجود أرصدة أو حركات مخزون عليه — "
                            "أنشئ مخزنًا في الفرع الآخر وانقل الرصيد بتحويل مخازن."
                        )
                    }
                )
        serializer.save()

    def perform_destroy(self, instance):
        # حذف مخزن له أرصدة أو حركات يمحو صفوف المخزون وطبقات التكلفة
        # والتحويلات (CASCADE) ويترك 1200 بلا مقابل مخزني — يُرفض.
        if _warehouse_has_stock(instance):
            raise ValidationError(
                {"detail": ("لا يمكن حذف مخزن له أرصدة أو حركات مخزون — صفّر رصيده بتحويل أو تسوية مخزون أولًا.")}
            )
        instance.delete()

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

    @action(detail=False, methods=["get"], url_path="lookup")
    def lookup(self, request):
        """قراءة خفيفة لكل مخازن الشركة (كود + اسم + فرع) — لاختيار وجهة
        تحويل بين فرعين دون فتح أرصدة مخازن الفروع الأخرى ولا مواقعها ولا
        تفاصيلها. القائمة الرئيسية تبقى مقتصرة على فرع المستخدم.
        """
        company = self.get_company()
        if company is None:
            return Response([])
        qs = Warehouse.objects.filter(company=company).select_related("branch").order_by("branch__name", "name")
        return Response(WarehouseLookupSerializer(qs, many=True).data)

    @action(detail=False, methods=["get"], url_path="availability")
    def availability(self, request):
        """كمية صنف في كل مخازن الشركة — كمية فقط بلا تكلفة ولا قيمة.

        لاختيار وجهة تحويل أو طلب مخزون من فرع آخر: مستخدم محدود بفرع
        يرى المتاح في مخازن الفروع الأخرى، ولا يُعاد له أي رقم مالي.
        """
        company = self.get_company()
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            product_id = int(self.request.query_params.get("product"))
        except (TypeError, ValueError):
            raise ValidationError({"product": "حدد الصنف المطلوب."}) from None
        product = Product.objects.filter(company=company, pk=product_id).first()
        if product is None:
            raise ValidationError({"product": "الصنف غير موجود في شركتك."})
        return Response(product_availability(company=company, product=product))


class StorageLocationViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    # فرع الموقع هو فرع مخزنه — لا حقل فرع على النموذج نفسه.
    branch_field = "warehouse__branch"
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
        qs = self.apply_branch_filter(super().get_queryset())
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

    def _assert_warehouse_in_branch(self, warehouse):
        """موقع التخزين تابع لفرع مخزنه: مستخدم محدود بفرع لا يكتب في مخزن
        فرع آخر — حتى لو أرسل رقمه. الفرع بلا تحديد (branch:all) يمر."""
        if warehouse is None:
            return
        branch = self.get_active_branch()
        if branch is not None and warehouse.branch_id != branch.pk:
            raise ValidationError({"warehouse": "المخزن لا يتبع الفرع النشط."})

    def _log_location(self, location, action, details=None):
        """موقع تخزين: من أنشأه أو عدّله أو حذفه — المسار لا يمرّ بالخدمة."""
        payload = {
            "warehouse": location.warehouse_id,
            "code": location.code,
            "name": location.name,
            "kind": location.kind,
            "parent": location.parent_id,
        }
        if details:
            payload.update(details)
        log_action(
            user=self.request.user,
            company=location.company,
            action=action,
            resource_type="storage_location",
            object_id=location.pk,
            # فرع الموقع = فرع مخزنه (StorageLocation.audit_branch_field) —
            # بلا تمريره كان الحدث يسقط على فرع الفاعل.
            document=location,
            label=f"{location.warehouse.name} — {location.code}",
            details=payload,
        )

    def perform_create(self, serializer):
        self._assert_warehouse_in_branch(serializer.validated_data.get("warehouse"))
        super().perform_create(serializer)
        self._log_location(serializer.instance, "create")

    def perform_update(self, serializer):
        self._assert_warehouse_in_branch(serializer.validated_data.get("warehouse", serializer.instance.warehouse))
        before = {
            field: getattr(serializer.instance, field)
            for field in ("code", "name", "kind", "parent_id", "warehouse_id")
        }
        serializer.save()
        changes = {
            field: {"old": before[field], "new": getattr(serializer.instance, field)}
            for field in before
            if before[field] != getattr(serializer.instance, field)
        }
        if changes:
            self._log_location(serializer.instance, "update", {"changes": changes})

    def perform_destroy(self, instance):
        # موقع عليه حركة مخزون لا يُحذف: الحركة تشير إليه فتفقد وجهتها.
        from retail.models import StockMovement

        if StockMovement.objects.filter(location=instance).exists():
            raise ValidationError({"detail": "لا يمكن حذف موقع تخزين عليه حركات مخزون — انقل أرصدته أولًا."})
        self._log_location(instance, "delete")
        instance.delete()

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


class WarehouseTransferViewSet(
    DocumentHistoryMixin, BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet
):
    history_resource_type = "warehouse_transfer"
    queryset = (
        WarehouseTransfer.objects.select_related("branch", "from_warehouse", "to_warehouse")
        .prefetch_related("lines__product", "reversals")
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
        # العكس ينشئ تحويلًا مرحّلًا — نفس صلاحية الترحيل لا التعديل.
        "reverse": ("warehouses", "post"),
        # سجل التحويل يُقرأ بصلاحية قراءة المستند نفسه.
        "history": READ,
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

    def _assert_transfer_in_scope(self, from_warehouse, branch):
        """عزل الفروع في إنشاء/تعديل التحويل: مستخدم محدود بفرع لا يُخرج
        مخزونًا من مخزن فرع آخر ولا يسجّل التحويل على فرع آخر. الوجهة في
        فرع آخر مشروعة (تحويل بين فرعين) — ومدير الشركة/branch:all يمر.
        """
        if can_view_all_branches(self.request.user, self.get_company()):
            return
        active = self.get_active_branch()
        if active is None:
            return
        if from_warehouse is not None and from_warehouse.branch_id != active.pk:
            raise PermissionDenied("لا يمكن إنشاء تحويل من مخزن فرع آخر.")
        if branch is not None and branch.pk != active.pk:
            raise PermissionDenied("لا يمكن إنشاء تحويل في فرع آخر.")

    def perform_create(self, serializer):
        company = self.get_company()
        from_warehouse = serializer.validated_data.get("from_warehouse")
        branch = serializer.validated_data.get("branch")
        if branch is None and from_warehouse is not None:
            branch = from_warehouse.branch
        self._assert_transfer_in_scope(from_warehouse, branch)
        transfer = serializer.save(company=company, branch=branch)
        log_model_change(
            instance=transfer,
            fields=_WAREHOUSE_TRANSFER_AUDIT_FIELDS,
            action="create",
            resource_type="warehouse_transfer",
            user=self.request.user,
            label=display_number(transfer),
            details={"lines": _warehouse_transfer_snapshot(transfer)["lines"]},
        )

    def perform_update(self, serializer):
        # تعديل المسودة (وغالبًا بنودها) حدث مستقل — اللقطة قبل الحفظ
        # مقابل الحالة بعده.
        before = _warehouse_transfer_snapshot(self.get_object())
        self._assert_transfer_in_scope(
            serializer.validated_data.get("from_warehouse", serializer.instance.from_warehouse),
            serializer.validated_data.get("branch", serializer.instance.branch),
        )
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
                branch=getattr(transfer, "branch", None),
                label=display_number(transfer),
                details={"changes": changes},
            )

    def _assert_transfer_branch_scope(self, transfer):
        """أكشنات الكتابة على تحويل قائم: فرع التحويل (المصدر) هو نطاق
        المستخدم — وجهة في فرع آخر مشروعة للعرض فقط، فلا يُرحَّل تحويل
        مصدره فرع آخر ولا يُلغى ولا يُحذف من فرع الوجهة. مدير الشركة/
        branch:all يمر.
        """
        if can_view_all_branches(self.request.user, self.get_company()):
            return
        active = self.get_active_branch()
        if active is None:
            return
        if transfer.branch_id != active.pk:
            raise PermissionDenied("التحويل تابع لفرع آخر خارج نطاقك.")

    def perform_destroy(self, instance):
        self._assert_transfer_branch_scope(instance)
        # الحذف للمسودة وحدها: المرحّل حرّك كمية وتكلفة (وربما قيدًا بين
        # فرعين)، وحذفه يمحو المستند ويترك أثره في المخزون بلا مرجع.
        if instance.status != WarehouseTransfer.Status.DRAFT:
            raise ValidationError(
                "لا يمكن حذف تحويل ليس مسودة — احذف المسودة وحدها، "
                "والمرحّل يُعالج بتحويل عكسي من مخزن الوجهة إلى مخزن المصدر."
            )
        snapshot = _warehouse_transfer_snapshot(instance)
        transfer_id, company, label = instance.pk, instance.company, display_number(instance)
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
        self._assert_transfer_branch_scope(transfer)
        try:
            post_warehouse_transfer(transfer, created_by=request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(WarehouseTransferSerializer(transfer).data)

    @action(detail=True, methods=["post"], url_path="reverse")
    def reverse(self, request, pk=None):
        """عكس تحويل مرحّل: تحويل عكسي من مخزن الوجهة إلى مخزن المصدر.

        يرجع المستند العكسي (201) بنفس شكل التحويل. الرفض يصل بنصه كما هو
        (مثل «طبقات التحويل الأصلي … غير كافية للعكس» عند صرف جزء من
        الكمية في الوجهة) — تعميمه لرسالة عامة يخفي عن المستخدم السبب.
        """
        transfer = self.get_object()
        self._assert_transfer_branch_scope(transfer)
        reason = str(request.data.get("reason") or "").strip()
        # عكس جزئي: الخدمة تدعم quantities منذ M-091، لكن الأكشن ما كانش
        # يمرّرها فكل عكس من الشاشة/الـAPI كان يعكس البند كله. المفتاح
        # معرّف بند التحويل، والقيمة الكمية المطلوب إرجاعها.
        raw_quantities = request.data.get("quantities")
        quantities = None
        if raw_quantities not in (None, "", {}):
            if not isinstance(raw_quantities, dict):
                return Response(
                    {"detail": "quantities يجب أن تكون خريطة {معرّف البند: الكمية}."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            quantities = {}
            for line_key, line_quantity in raw_quantities.items():
                try:
                    quantities[int(line_key)] = Decimal(str(line_quantity))
                except (TypeError, ValueError, InvalidOperation):
                    return Response(
                        {"detail": f"كمية غير صحيحة لبند التحويل {line_key}."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
        try:
            reversal = reverse_warehouse_transfer(
                transfer, created_by=request.user, reason=reason, quantities=quantities
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(
            WarehouseTransferSerializer(reversal).data,
            status=status.HTTP_201_CREATED,
        )

    @action(detail=True, methods=["post"], url_path="cancel")
    def cancel(self, request, pk=None):
        """إلغاء تحويل مسودة (المرحّل لا يُلغى)."""
        transfer = self.get_object()
        self._assert_transfer_branch_scope(transfer)
        try:
            cancel_warehouse_transfer(transfer, created_by=request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(WarehouseTransferSerializer(transfer).data)
