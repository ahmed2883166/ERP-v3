"""واجهات المشتريات (REST) — كل إجراءات الترحيل محمية بالأذونات."""
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.filters import SearchFilter
from rest_framework.response import Response

from audit.services import log_action
from core.list_filters import filter_by_date_range, filter_by_status
from core.permissions import CompanyScopedMixin

from .models import (
    PurchaseInvoice, PurchaseOrder, PurchaseReturn, SupplierPayment,
)
from .serializers import (
    PurchaseInvoiceSerializer, PurchaseOrderSerializer,
    PurchaseReturnSerializer, SupplierPaymentSerializer,
)
from .services import (
    approve_purchase_order, cancel_purchase_order, create_supplier_payment,
    post_purchase_invoice, post_purchase_return, reverse_purchase_invoice,
    reverse_purchase_return, supplier_outstanding,
)


class PurchaseOrderViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = PurchaseOrder.objects.select_related(
        "supplier", "branch").prefetch_related("lines")
    serializer_class = PurchaseOrderSerializer
    filter_backends = [SearchFilter]
    search_fields = ["number", "supplier__name"]
    permission_map = {
        "list": ("purchasing", "view"), "retrieve": ("purchasing", "view"),
        "create": ("purchasing", "create"), "update": ("purchasing", "edit"),
        "partial_update": ("purchasing", "edit"),
        "destroy": ("purchasing", "delete"),
        "approve": ("purchasing", "approve"),
        "cancel": ("purchasing", "approve"),
    }

    def get_queryset(self):
        qs = super().get_queryset()
        qs = filter_by_status(qs, self.request)
        qs = filter_by_date_range(qs, self.request, "order_date")
        return qs

    def perform_create(self, serializer):
        company = self.get_company()
        order = serializer.save(company=company)
        log_action(user=self.request.user, company=company, action="create",
                   resource_type="purchase_order", object_id=order.pk,
                   label=order.number, details={"total": str(order.total)})

    def perform_destroy(self, instance):
        if instance.status != PurchaseOrder.Status.DRAFT:
            raise ValueError("لا يمكن حذف أمر شراء بعد اعتماده.")
        return super().perform_destroy(instance)

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        try:
            approve_purchase_order(self.get_object(), user=request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)},
                            status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(self.get_object()).data)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        try:
            cancel_purchase_order(self.get_object())
        except ValueError as exc:
            return Response({"detail": str(exc)},
                            status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(self.get_object()).data)


class PurchaseInvoiceViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = PurchaseInvoice.objects.select_related(
        "supplier", "branch", "journal_entry").prefetch_related("lines")
    serializer_class = PurchaseInvoiceSerializer
    filter_backends = [SearchFilter]
    search_fields = ["number", "supplier__name"]
    permission_map = {
        "list": ("purchasing", "view"), "retrieve": ("purchasing", "view"),
        "create": ("purchasing", "create"), "update": ("purchasing", "edit"),
        "partial_update": ("purchasing", "edit"),
        "destroy": ("purchasing", "delete"),
        "post": ("purchasing", "post"), "reverse": ("purchasing", "reverse"),
    }

    def get_queryset(self):
        qs = super().get_queryset()
        qs = filter_by_status(qs, self.request)
        qs = filter_by_date_range(qs, self.request, "invoice_date")
        return qs

    def perform_create(self, serializer):
        company = self.get_company()
        invoice = serializer.save(company=company)
        log_action(user=self.request.user, company=company, action="create",
                   resource_type="purchase_invoice", object_id=invoice.pk,
                   label=invoice.number, details={"total": str(invoice.total)})

    def perform_destroy(self, instance):
        if instance.status != PurchaseInvoice.Status.DRAFT:
            raise ValueError("لا يمكن حذف فاتورة شراء مرحّلة.")
        return super().perform_destroy(instance)

    @action(detail=True, methods=["post"])
    def post(self, request, pk=None):
        try:
            post_purchase_invoice(self.get_object(), user=request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)},
                            status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(self.get_object()).data)

    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        try:
            reverse_purchase_invoice(self.get_object(), user=request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)},
                            status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(self.get_object()).data)


class PurchaseReturnViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = PurchaseReturn.objects.select_related(
        "supplier", "branch", "journal_entry").prefetch_related("lines")
    serializer_class = PurchaseReturnSerializer
    filter_backends = [SearchFilter]
    search_fields = ["number", "supplier__name", "purchase_invoice__number"]
    permission_map = {
        "list": ("purchasing", "view"), "retrieve": ("purchasing", "view"),
        "create": ("purchasing", "create"), "update": ("purchasing", "edit"),
        "partial_update": ("purchasing", "edit"),
        "destroy": ("purchasing", "delete"),
        "post": ("purchasing", "post"), "reverse": ("purchasing", "reverse"),
    }

    def get_queryset(self):
        qs = super().get_queryset()
        qs = filter_by_status(qs, self.request)
        qs = filter_by_date_range(qs, self.request, "return_date")
        return qs

    def perform_destroy(self, instance):
        if instance.status != PurchaseReturn.Status.DRAFT:
            raise ValueError("لا يمكن حذف مرتجع مرحّل.")
        return super().perform_destroy(instance)

    @action(detail=True, methods=["post"])
    def post(self, request, pk=None):
        try:
            post_purchase_return(self.get_object(), user=request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)},
                            status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(self.get_object()).data)

    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        try:
            reverse_purchase_return(self.get_object(), user=request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)},
                            status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(self.get_object()).data)


class SupplierPaymentViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = SupplierPayment.objects.select_related(
        "supplier", "branch", "treasury_account").all()
    serializer_class = SupplierPaymentSerializer
    filter_backends = [SearchFilter]
    search_fields = ["number", "supplier__name"]
    permission_map = {
        "list": ("purchasing", "view"), "retrieve": ("purchasing", "view"),
        "create": ("purchasing", "post"), "update": ("purchasing", "edit"),
        "partial_update": ("purchasing", "edit"),
        "destroy": ("purchasing", "delete"),
        "outstanding": ("purchasing", "view"),
    }
    http_method_names = ["get", "post", "delete", "head", "options"]

    def get_queryset(self):
        qs = super().get_queryset()
        qs = filter_by_date_range(qs, self.request, "payment_date")
        return qs

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            self.perform_create(serializer)
        except ValueError as exc:
            return Response({"detail": str(exc)},
                            status=status.HTTP_400_BAD_REQUEST)
        headers = self.get_success_headers(serializer.data)
        return Response(serializer.data, status=status.HTTP_201_CREATED,
                        headers=headers)

    def perform_create(self, serializer):
        payment = create_supplier_payment(
            company=self.get_company(),
            branch=serializer.validated_data["branch"],
            supplier=serializer.validated_data["supplier"],
            treasury_account=serializer.validated_data["treasury_account"],
            payment_date=serializer.validated_data["payment_date"],
            amount=serializer.validated_data["amount"],
            notes=serializer.validated_data.get("notes", ""),
            user=self.request.user,
        )
        serializer.instance = payment

    def perform_destroy(self, instance):
        raise ValueError("لا يمكن حذف دفعة مورّد مسجلة — سجّل مرتجعًا أو قيدًا عكسيًا.")

    @action(detail=False, methods=["get"])
    def outstanding(self, request):
        supplier_id = request.query_params.get("supplier")
        company_id = request.query_params.get("company")
        if not supplier_id or not company_id:
            return Response(
                {"detail": "حدد المورّد والشركة."},
                status=status.HTTP_400_BAD_REQUEST)
        from core.models import Company
        from partners.models import Supplier

        try:
            company = Company.objects.get(pk=company_id)
            supplier = Supplier.objects.get(pk=supplier_id, company=company)
        except (Company.DoesNotExist, Supplier.DoesNotExist):
            return Response({"detail": "المورّد غير موجود."},
                            status=status.HTTP_404_NOT_FOUND)
        return Response({
            "supplier": supplier.id,
            "outstanding": str(supplier_outstanding(company, supplier)),
        })
