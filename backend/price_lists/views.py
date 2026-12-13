"""واجهات قوائم الأسعار."""

from decimal import Decimal

from django.shortcuts import get_object_or_404
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.filters import SearchFilter
from rest_framework.response import Response

from core.permissions import CompanyScopedMixin, CompanyWideWriteMixin
from partners.models import Customer, Supplier
from retail.models import Product

from .models import PriceList
from .serializers import (
    PriceListLineSerializer,
    PriceListSerializer,
    ResolvePriceSerializer,
)
from .services import resolve_price

READ = ("price_lists", "view")


class PriceListViewSet(CompanyWideWriteMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    """قوائم الأسعار تعمل لكل الفروع (بلا حقل فرع) — الكتابة بصلاحية كل الفروع."""

    settings_action = "تعديل قوائم الأسعار"
    queryset = PriceList.objects.prefetch_related("lines__product").all()
    serializer_class = PriceListSerializer
    filter_backends = [SearchFilter]
    search_fields = ["name"]
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "create": ("price_lists", "create"),
        "update": ("price_lists", "edit"),
        "partial_update": ("price_lists", "edit"),
        "destroy": ("price_lists", "delete"),
        "set_default": ("price_lists", "edit"),
        "resolve": READ,
        "add_line": ("price_lists", "edit"),
        "delete_line": ("price_lists", "delete"),
    }

    def get_queryset(self):
        qs = super().get_queryset()
        kind = self.request.query_params.get("kind")
        if kind:
            qs = qs.filter(kind=kind)
        return qs

    @action(detail=True, methods=["post"], url_path="set-default")
    def set_default(self, request, pk=None):
        """تعيين قائمة افتراضية (تلغي افتراضية الأخريات من نفس النوع)."""
        from django.db import transaction

        self.assert_company_wide_write("تعديل قوائم الأسعار")
        price_list = self.get_object()
        with transaction.atomic():
            # قفل صفوف نفس النوع: تعيينان متزامنان كانا يتركان صفين
            # افتراضيين فيرمي القيد الفريد IntegrityError (500).
            list(
                PriceList.objects.select_for_update()
                .filter(company=self.get_company(), kind=price_list.kind)
                .values_list("pk", flat=True)
            )
            PriceList.objects.filter(
                company=self.get_company(),
                kind=price_list.kind,
            ).update(is_default=False)
            price_list.is_default = True
            price_list.save(update_fields=["is_default"])
        return Response(PriceListSerializer(price_list).data)

    @action(detail=True, methods=["post"], url_path="lines")
    def add_line(self, request, pk=None):
        """إضافة بند واحد لقائمة (منتج + سعر + حد أدنى + صلاحية)."""
        self.assert_company_wide_write("تعديل قوائم الأسعار")
        price_list = self.get_object()
        serializer = PriceListLineSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        product = serializer.validated_data["product"]
        if product.company_id != self.get_company().pk:
            return Response({"detail": "المنتج من شركة أخرى."}, status=status.HTTP_400_BAD_REQUEST)
        # نفس المنتج بنفس الحد الأدنى مكرر في القائمة نفسها: قيد فريد في
        # الموديل كان يرد IntegrityError (500). هنا 400 برسالة واضحة.
        min_quantity = serializer.validated_data.get("min_quantity")
        duplicate = price_list.lines.filter(product=product)
        if min_quantity is not None:
            duplicate = duplicate.filter(min_quantity=min_quantity)
        if duplicate.exists():
            return Response(
                {"detail": "هذا المنتج مسجل في القائمة بنفس الحد الأدنى للكمية — عدّل البند القائم بدل تكراره."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        from django.db import IntegrityError, transaction

        try:
            with transaction.atomic():
                line = serializer.save(price_list=price_list)
        except IntegrityError:
            return Response(
                {"detail": "هذا المنتج مسجل في القائمة بنفس الحد الأدنى للكمية — عدّل البند القائم بدل تكراره."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(PriceListLineSerializer(line).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["delete"], url_path="lines/(?P<line_id>[^/.]+)")
    def delete_line(self, request, pk=None, line_id=None):
        """حذف بند واحد من قائمة."""
        self.assert_company_wide_write("تعديل قوائم الأسعار")
        price_list = self.get_object()
        line = get_object_or_404(price_list.lines, pk=line_id)
        line.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=False, methods=["get"])
    def resolve(self, request):
        """حلّ سعر منتج: ?kind=SALE|PURCHASE&product=<id>&price_list=<id?>
        &partner_kind=customer|supplier&partner=<id?>&quantity=<n>&on_date=<date>"""
        serializer = ResolvePriceSerializer(data=request.query_params)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        company = self.get_company()
        try:
            product = Product.objects.get(pk=data["product"], company=company)
        except Product.DoesNotExist:
            return Response({"detail": "المنتج غير موجود."}, status=400)
        price_list = None
        if data.get("price_list"):
            price_list = PriceList.objects.filter(pk=data["price_list"], company=company).first()
            if price_list is None:
                return Response({"detail": "قائمة الأسعار غير موجودة."}, status=400)
        partner = None
        if data.get("partner"):
            model = Customer if data.get("partner_kind") == "customer" else Supplier
            partner = model.objects.filter(pk=data["partner"], company=company).first()
            if partner is None:
                return Response({"detail": "الشريك غير موجود."}, status=400)
        price = resolve_price(
            company=company,
            kind=data["kind"],
            product=product,
            price_list=price_list,
            partner=partner,
            on_date=data.get("on_date"),
            quantity=data.get("quantity") or Decimal("1"),
        )
        return Response(
            {
                "product": product.pk,
                "price": str(price) if price is not None else None,
                "fallback_price": str(product.sale_price if data["kind"] == "SALE" else product.purchase_price),
            }
        )
