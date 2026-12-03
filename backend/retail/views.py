from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from core.permissions import CompanyScopedMixin

from .models import Category, Product, SalesInvoice, Stock
from .serializers import (
    CategorySerializer,
    ProductSerializer,
    SalesInvoiceSerializer,
    StockSerializer,
)
from .services import pos_sale, post_sales_invoice, reverse_sales_invoice

RETAIL_READ = ("retail", "view")


class CategoryViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = Category.objects.all()
    serializer_class = CategorySerializer
    permission_map = {
        "list": RETAIL_READ, "retrieve": RETAIL_READ,
        "create": ("retail", "create"),
        "update": ("retail", "edit"), "partial_update": ("retail", "edit"),
        "destroy": ("retail", "delete"),
    }


class ProductViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = Product.objects.all()
    serializer_class = ProductSerializer
    permission_map = {
        "list": RETAIL_READ, "retrieve": RETAIL_READ,
        "create": ("retail", "create"),
        "update": ("retail", "edit"), "partial_update": ("retail", "edit"),
        "destroy": ("retail", "delete"),
    }


class StockViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = Stock.objects.select_related("product", "branch").all()
    serializer_class = StockSerializer
    permission_map = {
        "list": RETAIL_READ, "retrieve": RETAIL_READ,
        "create": ("retail", "create"),
        "update": ("retail", "edit"), "partial_update": ("retail", "edit"),
        "destroy": ("retail", "delete"),
    }


class SalesInvoiceViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = SalesInvoice.objects.select_related(
        "customer", "branch", "journal_entry"
    ).prefetch_related("lines__product").all()
    serializer_class = SalesInvoiceSerializer
    permission_map = {
        "list": RETAIL_READ, "retrieve": RETAIL_READ,
        "create": ("retail", "create"),
        "update": ("retail", "edit"), "partial_update": ("retail", "edit"),
        "destroy": ("retail", "delete"),
        "post": ("retail", "post"),
        "reverse": ("retail", "reverse"),
    }

    @action(detail=True, methods=["post"])
    def post(self, request, pk=None):
        invoice = self.get_object()
        try:
            post_sales_invoice(invoice, created_by=request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(invoice).data)

    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        invoice = self.get_object()
        try:
            reverse_sales_invoice(invoice, created_by=request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(invoice).data)


class PosSaleView(APIView):
    """بيع سريع: {company, branch, payment_method, treasury_account, items:[{product, quantity}]}."""

    required_permission = ("retail", "post")

    def post(self, request):
        from core.permissions import company_from_request
        from partners.models import Customer
        from treasury.models import TreasuryAccount

        company = company_from_request(request)
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            from core.models import Branch

            branch = Branch.objects.get(pk=request.data.get("branch"), company=company)
        except Exception:
            return Response({"detail": "الفرع غير صحيح."}, status=status.HTTP_400_BAD_REQUEST)
        treasury_account = None
        if request.data.get("treasury_account"):
            try:
                treasury_account = TreasuryAccount.objects.get(
                    pk=request.data["treasury_account"], company=company
                )
            except TreasuryAccount.DoesNotExist:
                return Response({"detail": "حساب الخزينة غير صحيح."}, status=status.HTTP_400_BAD_REQUEST)
        customer = None
        if request.data.get("customer"):
            customer = Customer.objects.filter(
                pk=request.data["customer"], company=company
            ).first()
        items = request.data.get("items") or []
        if not items:
            return Response({"detail": "لا توجد أصناف للبيع."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            invoice = pos_sale(
                company=company,
                branch=branch,
                payment_method=request.data.get("payment_method", "CASH"),
                treasury_account=treasury_account,
                items=items,
                customer=customer,
                created_by=request.user,
            )
        except (ValueError, Product.DoesNotExist) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(SalesInvoiceSerializer(invoice).data, status=status.HTTP_201_CREATED)
