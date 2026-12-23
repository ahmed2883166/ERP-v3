from decimal import Decimal

from rest_framework import serializers

from core.serializers import CompanyScopedRelatedFieldsMixin

from .models import DiscountType, PriceList, PriceListLine, PriceListTier
from .services import discount_amount_for


def _decimal(value, default=Decimal("0")) -> Decimal:
    try:
        return Decimal(str(value if value is not None else default))
    except (TypeError, ValueError, ArithmeticError):
        return default


def _percent_error(discount_type, value, label):
    """نسبة الخصم بين 0 و100 — 150% تعني بيعًا بأقل من صفر."""
    if discount_type == DiscountType.PERCENT and value is not None:
        percent = _decimal(value)
        if percent > 100:
            return f"{label} نسبة لا تزيد على 100%."
    return None


def tiers_overlap_error(tiers):
    """رسالة تداخل شرائح الكمية — أو None.

    الشرائح مرتبة بالكمية ولا تتداخل: كمية واحدة لا تأخذ خصمين. الشريحة
    بلا حد أعلى (max_quantity فارغة) آخر شريحة فقط.
    """
    ordered = sorted(tiers, key=lambda tier: _decimal(tier.get("min_quantity")))
    for index, tier in enumerate(ordered):
        if index == 0:
            continue
        previous = ordered[index - 1]
        previous_max = previous.get("max_quantity")
        if previous_max is None:
            return (
                f"شريحة الكمية من {previous.get('min_quantity')} بلا حد أعلى — لا تُضاف شريحة بعدها. "
                "اجعل لها حدًا أعلى أو احذف الشريحة التالية."
            )
        if _decimal(tier.get("min_quantity")) < _decimal(previous_max):
            return (
                f"شريحة الكمية من {tier.get('min_quantity')} تتداخل مع الشريحة من "
                f"{previous.get('min_quantity')} إلى {previous_max} — عدّل الحدود حتى لا تتقاطع."
            )
    return None


class PriceListTierSerializer(serializers.ModelSerializer):
    min_quantity = serializers.DecimalField(max_digits=14, decimal_places=3, min_value=Decimal("0.001"))
    max_quantity = serializers.DecimalField(
        max_digits=14, decimal_places=3, min_value=Decimal("0.001"), required=False, allow_null=True
    )
    discount_value = serializers.DecimalField(max_digits=14, decimal_places=2, min_value=Decimal("0"))

    class Meta:
        model = PriceListTier
        fields = ["id", "min_quantity", "max_quantity", "discount_type", "discount_value"]

    def validate(self, attrs):
        attrs = super().validate(attrs)
        min_quantity = attrs.get("min_quantity", getattr(self.instance, "min_quantity", None))
        max_quantity = attrs.get("max_quantity", getattr(self.instance, "max_quantity", None))
        if min_quantity is not None and max_quantity is not None and max_quantity <= min_quantity:
            raise serializers.ValidationError(
                {"max_quantity": "«إلى كمية» يجب أن تكون أكبر من «من كمية» — النطاق فارغ."}
            )
        discount_type = attrs.get("discount_type", getattr(self.instance, "discount_type", None))
        value = attrs.get("discount_value", getattr(self.instance, "discount_value", None))
        error = _percent_error(discount_type, value, "خصم الشريحة")
        if error:
            raise serializers.ValidationError({"discount_value": error})
        return attrs


class PriceListLineSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)
    product_sku = serializers.CharField(source="product.sku", read_only=True)
    tiers = PriceListTierSerializer(many=True, required=False)
    # سعر سالب أو حد أدنى صفر/سالب كان يمر ويسعّر الفواتير لاحقًا.
    price = serializers.DecimalField(max_digits=14, decimal_places=2, min_value=Decimal("0"))
    # القيمة الافتراضية 1 كما في الموديل: الحقل اختياري في الـAPI،
    # لكن صفرًا أو سالبًا يُرفض بدل أن يمر للفواتير.
    min_quantity = serializers.DecimalField(
        max_digits=14, decimal_places=3, min_value=Decimal("0.001"), required=False, default=Decimal("1")
    )
    discount_value = serializers.DecimalField(
        max_digits=14, decimal_places=2, min_value=Decimal("0"), required=False, default=Decimal("0")
    )

    class Meta:
        model = PriceListLine
        fields = [
            "id",
            "product",
            "product_name",
            "product_sku",
            "price",
            "min_quantity",
            "discount_type",
            "discount_value",
            "valid_from",
            "valid_to",
            "tiers",
        ]

    def validate(self, attrs):
        attrs = super().validate(attrs)
        valid_from = attrs.get("valid_from", getattr(self.instance, "valid_from", None))
        valid_to = attrs.get("valid_to", getattr(self.instance, "valid_to", None))
        if valid_from is not None and valid_to is not None and valid_from > valid_to:
            raise serializers.ValidationError({"valid_to": "تاريخ النهاية قبل البداية — البند لن يُطبَّق أبدًا."})
        discount_type = attrs.get("discount_type", getattr(self.instance, "discount_type", None))
        discount_value = attrs.get("discount_value", getattr(self.instance, "discount_value", None))
        if discount_value is not None and _decimal(discount_value) > 0 and not discount_type:
            raise serializers.ValidationError({"discount_type": "اختر نوع خصم البند: نسبة أو مبلغ مقطوع."})
        error = _percent_error(discount_type, discount_value, "خصم البند")
        if error:
            raise serializers.ValidationError({"discount_value": error})
        tiers = attrs.get("tiers")
        if tiers:
            overlap = tiers_overlap_error(tiers)
            if overlap:
                raise serializers.ValidationError({"tiers": overlap})
        return attrs


class PriceListSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    lines = PriceListLineSerializer(many=True, required=False)
    customer_name = serializers.CharField(source="customer.name", read_only=True)
    supplier_name = serializers.CharField(source="supplier.name", read_only=True)
    currency_code = serializers.CharField(source="currency.code", read_only=True)
    lines_count = serializers.SerializerMethodField()
    target_display = serializers.SerializerMethodField()
    discount_display = serializers.SerializerMethodField()
    discount_value = serializers.DecimalField(
        max_digits=14, decimal_places=2, min_value=Decimal("0"), required=False, default=Decimal("0")
    )

    class Meta:
        model = PriceList
        fields = [
            "id",
            "company",
            "name",
            "kind",
            "currency",
            "currency_code",
            "customer",
            "customer_name",
            "supplier",
            "supplier_name",
            "target_display",
            "is_default",
            "is_active",
            "valid_from",
            "valid_to",
            "discount_type",
            "discount_value",
            "discount_display",
            "notes",
            "lines",
            "lines_count",
            "created_at",
        ]
        read_only_fields = ["company", "created_at"]

    def get_lines_count(self, obj) -> int:
        return obj.lines.count()

    def get_target_display(self, obj):
        if obj.customer_id is not None:
            return obj.customer.name
        if obj.supplier_id is not None:
            return obj.supplier.name
        return None

    def get_discount_display(self, obj):
        """وصف الخصم للشاشة: «10%» أو «150.00 ج.م» أو None."""
        if not obj.has_list_discount:
            return None
        value = Decimal(obj.discount_value or 0)
        if obj.discount_type == DiscountType.PERCENT:
            return f"{value.normalize():f}%"
        return str(value)

    def _company_from_attrs(self, attrs):
        company = attrs.get("company")
        if company is not None:
            return company
        if self.instance is not None:
            return self.instance.company
        request = self.context.get("request")
        if request is not None:
            from core.permissions import company_from_request

            return company_from_request(request)
        return None

    def _check_lines_company(self, company, lines_data):
        if company is not None:
            for line in lines_data or []:
                if line["product"].company_id != company.pk:
                    raise serializers.ValidationError({"lines": "المنتج من شركة أخرى."})

    def _check_duplicate_lines(self, lines_data):
        """سطران لنفس (المنتج، الحد الأدنى، تاريخ السريان) في الطلب نفسه."""
        seen = set()
        for line in lines_data or []:
            key = (line["product"].pk, _decimal(line.get("min_quantity"), Decimal("1")), line.get("valid_from"))
            if key in seen:
                raise serializers.ValidationError(
                    {"lines": "الصنف مكرر في القائمة بنفس الحد الأدنى وتاريخ السريان — عدّل السطر القائم بدل تكراره."}
                )
            seen.add(key)

    def validate(self, attrs):
        attrs = super().validate(attrs)
        valid_from = attrs.get("valid_from", getattr(self.instance, "valid_from", None))
        valid_to = attrs.get("valid_to", getattr(self.instance, "valid_to", None))
        if valid_from is not None and valid_to is not None and valid_from > valid_to:
            raise serializers.ValidationError({"valid_to": "تاريخ النهاية قبل البداية — القائمة لن تُطبَّق أبدًا."})
        kind = attrs.get("kind", getattr(self.instance, "kind", PriceList.Kind.SALE))
        customer = attrs.get("customer", getattr(self.instance, "customer", None))
        supplier = attrs.get("supplier", getattr(self.instance, "supplier", None))
        if customer is not None and supplier is not None:
            raise serializers.ValidationError({"supplier": "القائمة تخصّ عميلًا أو مورّدًا — لا الاثنين."})
        if kind == PriceList.Kind.SALE and supplier is not None:
            raise serializers.ValidationError({"supplier": "قائمة البيع تخصّ عميلًا أو تكون عامة — لا تُربط بمورّد."})
        if kind == PriceList.Kind.PURCHASE and customer is not None:
            raise serializers.ValidationError({"customer": "قائمة الشراء تخصّ مورّدًا أو تكون عامة — لا تُربط بعميل."})
        discount_type = attrs.get("discount_type", getattr(self.instance, "discount_type", ""))
        discount_value = attrs.get("discount_value", getattr(self.instance, "discount_value", Decimal("0")))
        if _decimal(discount_value) > 0 and not discount_type:
            raise serializers.ValidationError({"discount_type": "اختر نوع خصم القائمة: نسبة أو مبلغ مقطوع."})
        error = _percent_error(discount_type, discount_value, "خصم القائمة")
        if error:
            raise serializers.ValidationError({"discount_value": error})
        lines = attrs.get("lines") or []
        if lines:
            company = self._company_from_attrs(attrs)
            self._check_lines_company(company, lines)
            self._check_duplicate_lines(lines)
        return attrs

    @staticmethod
    def _write_lines(price_list, lines_data):
        """حفظ البنود بندًا بندًا (تحديث لا حذف وإعادة إنشاء) + شرائحها.

        تحديث بند بند بدل حذف الكل وإعادة إنشائه: الحذف كان يفقد معرّفات
        البنود ويكسر أي مرجع لها. المفتاح هو مفتاح التفرّد في الموديل
        نفسه: (المنتج، الحد الأدنى للكمية، تاريخ السريان) — بلا التاريخ
        كان بندان مجدولان لنفس المنتج والحد الأدنى يجعلان `update_or_create`
        يرمي MultipleObjectsReturned (خطأ 500 عند حفظ القائمة — بند ٢/١١).
        الشرائح تُستبدل كاملة لكل بند: لا مرجع خارجي لها.
        """
        keep_ids = []
        for line_data in lines_data:
            line_data = dict(line_data)
            tiers = line_data.pop("tiers", [])
            line, _ = PriceListLine.objects.update_or_create(
                price_list=price_list,
                product=line_data["product"],
                min_quantity=line_data.get("min_quantity", Decimal("1")),
                valid_from=line_data.get("valid_from"),
                defaults=line_data,
            )
            line.tiers.all().delete()
            for tier_data in tiers:
                PriceListTier.objects.create(line=line, **tier_data)
            keep_ids.append(line.pk)
        price_list.lines.exclude(pk__in=keep_ids).delete()

    def create(self, validated_data):
        from django.db import transaction

        lines_data = validated_data.pop("lines", [])
        self._check_lines_company(validated_data.get("company"), lines_data)
        with transaction.atomic():
            price_list = PriceList.objects.create(**validated_data)
            self._write_lines(price_list, lines_data)
        return price_list

    def update(self, instance, validated_data):
        from django.db import transaction

        lines_data = validated_data.pop("lines", None)
        self._check_lines_company(instance.company, lines_data)
        with transaction.atomic():
            for attr, value in validated_data.items():
                setattr(instance, attr, value)
            instance.save()
            if lines_data is not None:
                self._write_lines(instance, lines_data)
        return instance


class ResolvePriceSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    kind = serializers.ChoiceField(choices=["SALE", "PURCHASE"])
    product = serializers.IntegerField()
    price_list = serializers.IntegerField(required=False, allow_null=True)
    partner_kind = serializers.ChoiceField(choices=["customer", "supplier"], required=False, allow_null=True)
    partner = serializers.IntegerField(required=False, allow_null=True)
    currency = serializers.IntegerField(required=False, allow_null=True)
    quantity = serializers.DecimalField(max_digits=14, decimal_places=3, required=False, default=Decimal("1"))
    on_date = serializers.DateField(required=False, allow_null=True)


def line_discount_preview(pricing, gross):
    """(خصم البند، خصم الشريحة، الإجمالي) لحساب معروض في الواجهة."""
    return pricing.discounts_for(gross) if pricing is not None else (Decimal("0"),) * 3


__all__ = [
    "PriceListLineSerializer",
    "PriceListSerializer",
    "PriceListTierSerializer",
    "ResolvePriceSerializer",
    "discount_amount_for",
    "line_discount_preview",
    "tiers_overlap_error",
]
