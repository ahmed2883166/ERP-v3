"""واجهات قوائم الأسعار."""

from decimal import Decimal

from django.shortcuts import get_object_or_404
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.filters import SearchFilter
from rest_framework.response import Response

from audit.mixins import AuditLogMixin
from core.permissions import CompanyScopedMixin, CompanyWideWriteMixin
from partners.models import Customer, Supplier
from retail.models import Product

from .models import PriceList, PriceListTier
from .serializers import (
    PriceListLineSerializer,
    PriceListSerializer,
    ResolvePriceSerializer,
)
from .services import document_discount, price_list_usage, resolve_line_pricing

READ = ("price_lists", "view")


class PriceListViewSet(AuditLogMixin, CompanyWideWriteMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    """قوائم الأسعار تعمل لكل الفروع (بلا حقل فرع) — الكتابة بصلاحية كل الفروع."""

    settings_action = "تعديل قوائم الأسعار"
    # السعر المعلن للعميل: كل تغيير على القائمة أو سطورها حدث تدقيق (16 ديسمبر، ٦/٩).
    audit_resource_type = "price_list"
    audit_fields = (
        "name",
        "kind",
        "customer",
        "supplier",
        "currency",
        "is_default",
        "is_active",
        "valid_from",
        "valid_to",
        "discount_type",
        "discount_value",
    )
    audit_label_field = "name"
    queryset = (
        PriceList.objects.select_related("customer", "supplier", "currency")
        .prefetch_related("lines__product", "lines__tiers")
        .all()
    )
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
        active = self.request.query_params.get("is_active")
        if active in ("true", "false"):
            qs = qs.filter(is_active=active == "true")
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

    def destroy(self, request, *args, **kwargs):
        """حذف قائمة أسعار مربوطة بمستندات أو شركاء ممنوع.

        كل روابط `price_list` بـ`SET_NULL`: الحذف كان يفكّ الربط بصمت،
        فتعود الفاتورة/العميل للتسعير الافتراضي بلا أي إشعار — تغيير سعر
        مستقبلي لا يراه أحد. القائمة المستخدمة تُعطَّل (is_default=False)
        أو تُفرَّغ بدل حذفها.
        """
        self.assert_company_wide_write("حذف قوائم الأسعار")
        price_list = self.get_object()
        usage = price_list_usage(price_list)
        if usage:
            parts = "، ".join(f"{label} {count}" for label, count in usage.items())
            return Response(
                {
                    "detail": (
                        f"القائمة مستخدمة ({parts}) — حذفها يفكّ الربط بصمت ويغيّر تسعير مستندات قائمة. "
                        "أزل الربط أو أوقف القائمة بدل حذفها."
                    ),
                    "usage": usage,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        return super().destroy(request, *args, **kwargs)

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
        # التكرار يُفحص بنفس مفتاح قيد الموديل: (منتج، حد أدنى، تاريخ سريان).
        # بلا تاريخ السريان كان البند المجدول الثاني لنفس المنتج والحد
        # الأدنى يُرفض رغم أن الموديل يسمح به (سعر لاحق).
        min_quantity = serializer.validated_data.get("min_quantity")
        valid_from = serializer.validated_data.get("valid_from")
        duplicate = price_list.lines.filter(product=product, valid_from=valid_from)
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
                tier_data = serializer.validated_data.pop("tiers", [])
                line = serializer.save(price_list=price_list)
                for tier in tier_data:
                    PriceListTier.objects.create(line=line, **tier)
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
        currency = None
        if data.get("currency"):
            from core.models import Currency

            currency = Currency.objects.filter(pk=data["currency"]).first()
            if currency is None:
                return Response({"detail": "العملة غير موجودة."}, status=400)
        quantity = data.get("quantity") or Decimal("1")
        pricing = resolve_line_pricing(
            company=company,
            kind=data["kind"],
            product=product,
            price_list=price_list,
            partner=partner,
            on_date=data.get("on_date"),
            quantity=quantity,
            currency=currency,
        )
        if pricing.conflict:
            return Response({"detail": pricing.conflict}, status=status.HTTP_400_BAD_REQUEST)
        price = pricing.unit_price
        # تفصيل الخصم لنفس الكمية: الواجهة تعرض الخصم الذي سيُطبَّق على
        # السطر بدل أن تخمّنه من النسبة وحدها.
        gross = (price if price is not None else Decimal("0")) * Decimal(str(quantity))
        line_discount, tier_discount, total_discount = pricing.discounts_for(gross)

        def money(value) -> str:
            """اتفاق واجهات المال في البرنامج: سلسلة عشرية بخانتين."""
            return str(Decimal(str(value or 0)).quantize(Decimal("0.01")))

        tier = pricing.tier
        return Response(
            {
                "product": product.pk,
                "price": str(price) if price is not None else None,
                "fallback_price": str(product.sale_price if data["kind"] == "SALE" else product.purchase_price),
                "price_list": pricing.price_list.pk if pricing.price_list is not None else None,
                "price_list_name": pricing.price_list.name if pricing.price_list is not None else None,
                "line_discount": money(line_discount),
                "tier_discount": money(tier_discount),
                "discount_amount": money(total_discount),
                "gross": money(gross),
                "net": money(gross - total_discount),
                "tier": (
                    {
                        "min_quantity": str(tier.min_quantity),
                        "max_quantity": str(tier.max_quantity) if tier.max_quantity is not None else None,
                        "discount_type": tier.discount_type,
                        "discount_value": str(tier.discount_value),
                    }
                    if tier is not None
                    else None
                ),
                "currency_mismatch": pricing.currency_mismatch,
                "list_discount": (
                    money(document_discount(pricing.price_list, gross)) if pricing.price_list is not None else "0.00"
                ),
            }
        )
