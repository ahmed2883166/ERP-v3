"""واجهات الشركاء: العملاء والموردون (الرصيد الافتتاحي يرحّل قيدًا)."""
from rest_framework import status, viewsets
from rest_framework.filters import SearchFilter
from rest_framework.response import Response

from core.permissions import CompanyScopedMixin

from .models import Customer, PaymentTerm, Supplier
from .serializers import (
    CustomerSerializer, PaymentTermSerializer, SupplierSerializer,
)
from .services import (
    create_customer_with_opening, create_supplier_with_opening,
    ensure_default_payment_terms,
)


class PaymentTermViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = PaymentTerm.objects.all()
    serializer_class = PaymentTermSerializer
    permission_map = {
        "list": ("partners", "view"), "retrieve": ("partners", "view"),
        "create": ("partners", "create"),
        "update": ("partners", "edit"), "partial_update": ("partners", "edit"),
        "destroy": ("partners", "edit"),
    }

    def get_queryset(self):
        # الشروط الافتراضية تُنشأ عند أول قراءة إن لم توجد.
        company = self.get_company()
        if company is not None:
            ensure_default_payment_terms(company)
        return super().get_queryset()


class CustomerViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = Customer.objects.select_related("company")
    serializer_class = CustomerSerializer
    filter_backends = [SearchFilter]
    search_fields = ["name", "phone", "tax_number", "email"]
    http_method_names = ["get", "post", "put", "patch", "head", "options"]
    permission_map = {
        "list": ("partners", "view"), "retrieve": ("partners", "view"),
        "create": ("partners", "create"),
        "update": ("partners", "edit"), "partial_update": ("partners", "edit"),
    }

    def create(self, request, *args, **kwargs):
        company = self.get_company()
        if company is None:
            return Response(
                {"detail": "الشركة مطلوبة."}, status=status.HTTP_400_BAD_REQUEST
            )
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        try:
            customer = create_customer_with_opening(
                company=company,
                name=data["name"],
                opening_balance=data.get("opening_balance") or 0,
                phone=data.get("phone") or "",
                email=data.get("email") or "",
                address=data.get("address") or "",
                tax_number=data.get("tax_number") or "",
                credit_limit=data.get("credit_limit") or 0,
                discount_percent=data.get("discount_percent") or 0,
                discount_fixed=data.get("discount_fixed") or 0,
                payment_term=data.get("payment_term"),
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(
            CustomerSerializer(customer).data, status=status.HTTP_201_CREATED
        )


class SupplierViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = Supplier.objects.select_related("company")
    serializer_class = SupplierSerializer
    filter_backends = [SearchFilter]
    search_fields = ["name", "phone", "tax_number", "email"]
    http_method_names = ["get", "post", "put", "patch", "head", "options"]
    permission_map = {
        "list": ("partners", "view"), "retrieve": ("partners", "view"),
        "create": ("partners", "create"),
        "update": ("partners", "edit"), "partial_update": ("partners", "edit"),
    }

    def create(self, request, *args, **kwargs):
        company = self.get_company()
        if company is None:
            return Response(
                {"detail": "الشركة مطلوبة."}, status=status.HTTP_400_BAD_REQUEST
            )
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        try:
            supplier = create_supplier_with_opening(
                company=company,
                name=data["name"],
                opening_balance=data.get("opening_balance") or 0,
                phone=data.get("phone") or "",
                email=data.get("email") or "",
                address=data.get("address") or "",
                tax_number=data.get("tax_number") or "",
                payment_term=data.get("payment_term"),
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(
            SupplierSerializer(supplier).data, status=status.HTTP_201_CREATED
        )
