"""واجهات الشركاء: العملاء والموردون (الرصيد الافتتاحي يرحّل قيدًا)."""

from decimal import Decimal, InvalidOperation

from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.filters import SearchFilter
from rest_framework.response import Response

from core.permissions import CompanyScopedMixin

from .models import Customer, PaymentTerm, Supplier
from .serializers import (
    CustomerSerializer,
    PaymentTermSerializer,
    SupplierSerializer,
)
from .services import (
    adjust_customer_opening_balance,
    adjust_supplier_opening_balance,
    create_customer_with_opening,
    create_supplier_with_opening,
    ensure_default_payment_terms,
)


def _opening_balance_change_error(request, partner):
    """رفض تعديل الرصيد الافتتاحي الصامت من PUT/PATCH.

    يعيد Response بخطأ 400 إن أُرسل opening_balance بقيمة تختلف عن
    الحالية؛ إرسال القيمة نفسها (كما تفعل شاشة الشركاء عند التعديل)
    يمرّ دون أثر. التعديل الحقيقي عبر إجراء adjust-opening-balance.
    """
    raw = request.data.get("opening_balance") if hasattr(request.data, "get") else None
    if raw is None:
        return None
    try:
        new_value = Decimal(str(raw))
    except (InvalidOperation, ValueError, TypeError):
        return Response({"detail": "قيمة الرصيد الافتتاحي غير صحيحة."}, status=status.HTTP_400_BAD_REQUEST)
    if new_value != Decimal(str(partner.opening_balance or "0")):
        return Response(
            {
                "detail": "الرصيد الافتتاحي لا يُعدَّل من هنا — استخدم إجراء «تعديل الرصيد الافتتاحي» "
                "مع سبب، ليُرحَّل قيد فرق ويُحفظ في سجل التدقيق."
            },
            status=status.HTTP_400_BAD_REQUEST,
        )
    return None


class PaymentTermViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    pagination_class = None  # قائمة مرجعية صغيرة — بلا تصفح
    queryset = PaymentTerm.objects.all()
    serializer_class = PaymentTermSerializer
    permission_map = {
        "list": ("partners", "view"),
        "retrieve": ("partners", "view"),
        "create": ("partners", "create"),
        "update": ("partners", "edit"),
        "partial_update": ("partners", "edit"),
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
        "list": ("partners", "view"),
        "retrieve": ("partners", "view"),
        "create": ("partners", "create"),
        "update": ("partners", "edit"),
        "partial_update": ("partners", "edit"),
        "adjust_opening_balance": ("partners", "edit"),
    }

    def update(self, request, *args, **kwargs):
        error = _opening_balance_change_error(request, self.get_object())
        if error is not None:
            return error
        return super().update(request, *args, **kwargs)

    @action(detail=True, methods=["post"], url_path="adjust-opening-balance")
    def adjust_opening_balance(self, request, pk=None):
        """تعديل الرصيد الافتتاحي بقيد فرق (1100 مقابل 3100) وسبب موثّق.

        الجسم: {"new_opening_balance": 70000, "reason": "..."}.
        """
        customer = self.get_object()
        try:
            updated = adjust_customer_opening_balance(
                customer=customer,
                new_opening_balance=request.data.get("new_opening_balance"),
                reason=request.data.get("reason") or "",
                actor=request.user,
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(CustomerSerializer(updated).data)

    def create(self, request, *args, **kwargs):
        company = self.get_company()
        if company is None:
            return Response({"detail": "الشركة مطلوبة."}, status=status.HTTP_400_BAD_REQUEST)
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
        return Response(CustomerSerializer(customer).data, status=status.HTTP_201_CREATED)


class SupplierViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = Supplier.objects.select_related("company")
    serializer_class = SupplierSerializer
    filter_backends = [SearchFilter]
    search_fields = ["name", "phone", "tax_number", "email"]
    http_method_names = ["get", "post", "put", "patch", "head", "options"]
    permission_map = {
        "list": ("partners", "view"),
        "retrieve": ("partners", "view"),
        "create": ("partners", "create"),
        "update": ("partners", "edit"),
        "partial_update": ("partners", "edit"),
        "adjust_opening_balance": ("partners", "edit"),
    }

    def update(self, request, *args, **kwargs):
        error = _opening_balance_change_error(request, self.get_object())
        if error is not None:
            return error
        return super().update(request, *args, **kwargs)

    @action(detail=True, methods=["post"], url_path="adjust-opening-balance")
    def adjust_opening_balance(self, request, pk=None):
        """تعديل الرصيد الافتتاحي بقيد فرق (2000 مقابل 3100) وسبب موثّق.

        الجسم: {"new_opening_balance": 70000, "reason": "..."}.
        """
        supplier = self.get_object()
        try:
            updated = adjust_supplier_opening_balance(
                supplier=supplier,
                new_opening_balance=request.data.get("new_opening_balance"),
                reason=request.data.get("reason") or "",
                actor=request.user,
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(SupplierSerializer(updated).data)

    def create(self, request, *args, **kwargs):
        company = self.get_company()
        if company is None:
            return Response({"detail": "الشركة مطلوبة."}, status=status.HTTP_400_BAD_REQUEST)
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
        return Response(SupplierSerializer(supplier).data, status=status.HTTP_201_CREATED)
