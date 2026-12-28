"""واجهات المشتريات الداخلية (REST) — كل إجراءات الترحيل محمية بالأذونات."""

from core.document_guards import assert_not_treasury_linked
from rest_framework import status, viewsets
from rest_framework.exceptions import ValidationError
from rest_framework.decorators import action
from rest_framework.filters import SearchFilter
from rest_framework.response import Response

from audit.mixins import AuditLogMixin
from audit.services import log_action
from core.list_filters import filter_by_date_range, filter_by_status
from core.permissions import BranchScopedMixin, CompanyScopedMixin, fill_branch

from .models import (
    CustomerRefund,
    LandedCostDocument,
    PurchaseRequisition,
    PurchaseServiceAcceptance,
    SupplierRefund,
)
from .serializers import (
    CustomerRefundSerializer,
    LandedCostDocumentSerializer,
    PurchaseRequisitionSerializer,
    PurchaseServiceAcceptanceSerializer,
    SupplierRefundSerializer,
)
from .services import (
    accept_service_acceptance,
    cancel_requisition,
    cancel_service_acceptance,
    convert_requisition_to_order,
    convert_requisition_to_rfq,
    post_customer_refund,
    post_landed_cost,
    post_supplier_refund,
    reverse_customer_refund,
    reverse_landed_cost,
    reverse_supplier_refund,
    review_requisition,
    submit_requisition,
)


class _ProcurementViewSet(AuditLogMixin, BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    """أساس مشترك: حذف مسودة فقط + ترجمة ValueError إلى 400."""

    @property
    def audit_fields(self):
        """حقول المُسلسل القابلة للكتابة — لا قائمة يدوية تصدأ مع كل حقل جديد."""
        serializer = self.get_serializer()
        return tuple(name for name, field in serializer.fields.items() if not field.read_only)

    def audit_label(self, instance):
        """وسم المستند: رقمه إن وُجد، وإلا «مسودة #<المعرّف>»."""
        number = getattr(instance, "number", "") or ""
        return number or f"مسودة #{instance.pk}"

    def perform_destroy(self, instance):
        if getattr(instance, "status", None) != "DRAFT":
            raise ValidationError({"detail": "لا يمكن حذف مستند بعد ترحيله أو اعتماده."})
        return super().perform_destroy(instance)

    def _act(self, fn, *args, **kwargs):
        try:
            fn(*args, **kwargs)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(self.get_object()).data)


class PurchaseRequisitionViewSet(_ProcurementViewSet):
    def perform_destroy(self, instance):
        assert_not_treasury_linked(instance)
        return super().perform_destroy(instance)

    audit_resource_type = "purchase_requisition"
    queryset = PurchaseRequisition.objects.select_related("branch", "requester", "reviewer").prefetch_related(
        "lines__product"
    )
    serializer_class = PurchaseRequisitionSerializer
    filter_backends = [SearchFilter]
    search_fields = ["number", "department", "purpose"]
    permission_map = {
        "list": ("procurement", "view"),
        "retrieve": ("procurement", "view"),
        "create": ("procurement", "create"),
        "update": ("procurement", "edit"),
        "partial_update": ("procurement", "edit"),
        "destroy": ("procurement", "delete"),
        "submit": ("procurement", "approve"),
        "review": ("procurement", "approve"),
        "cancel": ("procurement", "edit"),
        "convert_rfq": ("procurement", "create"),
        "convert_order": ("procurement", "create"),
    }

    def get_queryset(self):
        qs = super().get_queryset()
        qs = filter_by_status(qs, self.request)
        qs = filter_by_date_range(qs, self.request, "requisition_date")
        return self.apply_branch_filter(qs)

    def perform_create(self, serializer):
        fill_branch(serializer, self)
        company = self.get_company()
        req = serializer.save(company=company)
        log_action(
            user=self.request.user,
            company=company,
            action="create",
            resource_type="purchase_requisition",
            object_id=req.pk,
            branch=getattr(req, "branch", None),
            label=req.display_number,
            details={"department": req.department},
        )

    @action(detail=True, methods=["post"])
    def submit(self, request, pk=None):
        return self._act(submit_requisition, self.get_object(), user=request.user)

    @action(detail=True, methods=["post"])
    def review(self, request, pk=None):
        return self._act(review_requisition, self.get_object(), user=request.user)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        return self._act(cancel_requisition, self.get_object(), user=request.user)

    @action(detail=True, methods=["post"])
    def convert_rfq(self, request, pk=None):
        req = self.get_object()
        try:
            convert_requisition_to_rfq(req, user=request.user, title=request.data.get("title", ""))
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(self.get_object()).data)

    @action(detail=True, methods=["post"])
    def convert_order(self, request, pk=None):
        req = self.get_object()
        supplier_id = request.data.get("supplier")
        if not supplier_id:
            return Response({"detail": "حدد المورّد لأمر الشراء."}, status=status.HTTP_400_BAD_REQUEST)
        from partners.models import Supplier

        try:
            supplier = Supplier.objects.get(pk=supplier_id, company=req.company)
        except Supplier.DoesNotExist:
            return Response({"detail": "المورّد غير موجود."}, status=status.HTTP_404_NOT_FOUND)
        try:
            convert_requisition_to_order(req, supplier, user=request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(self.get_object()).data)


class LandedCostViewSet(_ProcurementViewSet):
    def perform_destroy(self, instance):
        assert_not_treasury_linked(instance)
        return super().perform_destroy(instance)

    audit_resource_type = "landed_cost"
    queryset = LandedCostDocument.objects.select_related(
        "branch",
        "purchase_invoice",
        "supplier",
        "journal_entry",
    ).prefetch_related("cost_lines", "allocations__product")
    serializer_class = LandedCostDocumentSerializer
    filter_backends = [SearchFilter]
    search_fields = ["number", "purchase_invoice__number", "supplier__name"]
    permission_map = {
        "list": ("procurement", "view"),
        "retrieve": ("procurement", "view"),
        "create": ("procurement", "create"),
        "update": ("procurement", "edit"),
        "partial_update": ("procurement", "edit"),
        "destroy": ("procurement", "delete"),
        "post": ("procurement", "post"),
        "reverse": ("procurement", "reverse"),
    }

    def get_queryset(self):
        qs = super().get_queryset()
        qs = filter_by_status(qs, self.request)
        qs = filter_by_date_range(qs, self.request, "document_date")
        return self.apply_branch_filter(qs)

    def perform_create(self, serializer):
        fill_branch(serializer, self)
        company = self.get_company()
        doc = serializer.save(company=company)
        log_action(
            user=self.request.user,
            company=company,
            action="create",
            resource_type="landed_cost",
            object_id=doc.pk,
            branch=getattr(doc, "branch", None),
            label=doc.display_number,
            details={"total": str(doc.total_amount)},
        )

    @action(detail=True, methods=["post"])
    def post(self, request, pk=None):
        return self._act(post_landed_cost, self.get_object(), user=request.user)

    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        return self._act(reverse_landed_cost, self.get_object(), user=request.user)


class CustomerRefundViewSet(_ProcurementViewSet):
    def perform_destroy(self, instance):
        assert_not_treasury_linked(instance)
        return super().perform_destroy(instance)

    audit_resource_type = "customer_refund"
    queryset = CustomerRefund.objects.select_related(
        "branch", "customer", "receipt", "treasury_account", "treasury_transaction__journal_entry"
    )
    serializer_class = CustomerRefundSerializer
    filter_backends = [SearchFilter]
    search_fields = ["number", "customer__name", "receipt__number"]
    permission_map = {
        "list": ("procurement", "view"),
        "retrieve": ("procurement", "view"),
        "create": ("procurement", "create"),
        "update": ("procurement", "edit"),
        "partial_update": ("procurement", "edit"),
        "destroy": ("procurement", "delete"),
        "post": ("procurement", "post"),
        "reverse": ("procurement", "reverse"),
    }

    def get_queryset(self):
        qs = super().get_queryset()
        qs = filter_by_status(qs, self.request)
        qs = filter_by_date_range(qs, self.request, "refund_date")
        return self.apply_branch_filter(qs)

    def perform_create(self, serializer):
        fill_branch(serializer, self)
        company = self.get_company()
        ref = serializer.save(company=company)
        log_action(
            user=self.request.user,
            company=company,
            action="create",
            resource_type="customer_refund",
            object_id=ref.pk,
            branch=getattr(ref, "branch", None),
            label=ref.display_number,
            details={"amount": str(ref.amount)},
        )

    @action(detail=True, methods=["post"])
    def post(self, request, pk=None):
        return self._act(post_customer_refund, self.get_object(), user=request.user)

    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        return self._act(reverse_customer_refund, self.get_object(), user=request.user)


class SupplierRefundViewSet(_ProcurementViewSet):
    def perform_destroy(self, instance):
        assert_not_treasury_linked(instance)
        return super().perform_destroy(instance)

    audit_resource_type = "supplier_refund"
    queryset = SupplierRefund.objects.select_related(
        "branch", "supplier", "purchase_return", "treasury_account", "treasury_transaction__journal_entry"
    )
    serializer_class = SupplierRefundSerializer
    filter_backends = [SearchFilter]
    search_fields = ["number", "supplier__name", "purchase_return__number"]
    permission_map = {
        "list": ("procurement", "view"),
        "retrieve": ("procurement", "view"),
        "create": ("procurement", "create"),
        "update": ("procurement", "edit"),
        "partial_update": ("procurement", "edit"),
        "destroy": ("procurement", "delete"),
        "post": ("procurement", "post"),
        "reverse": ("procurement", "reverse"),
    }

    def get_queryset(self):
        qs = super().get_queryset()
        qs = filter_by_status(qs, self.request)
        qs = filter_by_date_range(qs, self.request, "refund_date")
        return self.apply_branch_filter(qs)

    def perform_create(self, serializer):
        fill_branch(serializer, self)
        company = self.get_company()
        ref = serializer.save(company=company)
        log_action(
            user=self.request.user,
            company=company,
            action="create",
            resource_type="supplier_refund",
            object_id=ref.pk,
            branch=getattr(ref, "branch", None),
            label=ref.display_number,
            details={"amount": str(ref.amount)},
        )

    @action(detail=True, methods=["post"])
    def post(self, request, pk=None):
        return self._act(post_supplier_refund, self.get_object(), user=request.user)

    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        return self._act(reverse_supplier_refund, self.get_object(), user=request.user)


class PurchaseServiceAcceptanceViewSet(_ProcurementViewSet):
    def perform_destroy(self, instance):
        assert_not_treasury_linked(instance)
        return super().perform_destroy(instance)

    audit_resource_type = "service_acceptance"
    queryset = PurchaseServiceAcceptance.objects.select_related(
        "branch",
        "supplier",
        "purchase_order",
        "received_by",
    ).prefetch_related("lines__purchase_order_line__product")
    serializer_class = PurchaseServiceAcceptanceSerializer
    filter_backends = [SearchFilter]
    search_fields = ["number", "purchase_order__number", "supplier__name"]
    permission_map = {
        "list": ("procurement", "view"),
        "retrieve": ("procurement", "view"),
        "create": ("procurement", "create"),
        "update": ("procurement", "edit"),
        "partial_update": ("procurement", "edit"),
        "destroy": ("procurement", "delete"),
        "accept": ("procurement", "approve"),
        "cancel": ("procurement", "edit"),
    }

    def get_queryset(self):
        qs = super().get_queryset()
        qs = filter_by_status(qs, self.request)
        qs = filter_by_date_range(qs, self.request, "acceptance_date")
        return self.apply_branch_filter(qs)

    def perform_create(self, serializer):
        fill_branch(serializer, self)
        company = self.get_company()
        acc = serializer.save(company=company)
        log_action(
            user=self.request.user,
            company=company,
            action="create",
            resource_type="service_acceptance",
            object_id=acc.pk,
            branch=getattr(acc, "branch", None),
            label=acc.display_number,
            details={"order": acc.purchase_order.number},
        )

    @action(detail=True, methods=["post"])
    def accept(self, request, pk=None):
        return self._act(accept_service_acceptance, self.get_object(), user=request.user)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        # عكس استلام معتمد يحتاج سببًا — يُقرأ من جسم الطلب.
        return self._act(
            cancel_service_acceptance,
            self.get_object(),
            user=request.user,
            reason=request.data.get("reason", ""),
        )
