"""واجهات الشركاء: العملاء والموردون (الرصيد الافتتاحي يرحّل قيدًا)."""
from rest_framework import status, viewsets
from rest_framework.response import Response

from core.permissions import CompanyScopedMixin

from .models import Customer, Supplier
from .serializers import CustomerSerializer, SupplierSerializer
from .services import create_customer_with_opening, create_supplier_with_opening


class CustomerViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = Customer.objects.select_related("company")
    serializer_class = CustomerSerializer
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
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(
            CustomerSerializer(customer).data, status=status.HTTP_201_CREATED
        )


class SupplierViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = Supplier.objects.select_related("company")
    serializer_class = SupplierSerializer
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
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(
            SupplierSerializer(supplier).data, status=status.HTTP_201_CREATED
        )
