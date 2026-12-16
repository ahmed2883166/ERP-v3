from decimal import Decimal

from rest_framework import serializers

from core.serializers import CompanyScopedRelatedFieldsMixin

from .models import PriceList, PriceListLine


class PriceListLineSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)
    # سعر سالب أو حد أدنى صفر/سالب كان يمر ويسعّر الفواتير لاحقًا.
    price = serializers.DecimalField(max_digits=14, decimal_places=2, min_value=Decimal("0"))
    # القيمة الافتراضية 1 كما في الموديل: الحقل اختياري في الـAPI،
    # لكن صفرًا أو سالبًا يُرفض بدل أن يمر للفواتير.
    min_quantity = serializers.DecimalField(
        max_digits=14, decimal_places=3, min_value=Decimal("0.001"), required=False, default=Decimal("1")
    )

    class Meta:
        model = PriceListLine
        fields = [
            "id",
            "product",
            "product_name",
            "price",
            "min_quantity",
            "valid_from",
            "valid_to",
        ]

    def validate(self, attrs):
        attrs = super().validate(attrs)
        valid_from = attrs.get("valid_from", getattr(self.instance, "valid_from", None))
        valid_to = attrs.get("valid_to", getattr(self.instance, "valid_to", None))
        if valid_from is not None and valid_to is not None and valid_from > valid_to:
            raise serializers.ValidationError({"valid_to": "تاريخ النهاية قبل البداية — البند لن يُطبَّق أبدًا."})
        return attrs


class PriceListSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    lines = PriceListLineSerializer(many=True, required=False)

    class Meta:
        model = PriceList
        fields = [
            "id",
            "company",
            "name",
            "kind",
            "is_default",
            "valid_from",
            "valid_to",
            "notes",
            "lines",
            "created_at",
        ]
        read_only_fields = ["company", "created_at"]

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

    def validate(self, attrs):
        attrs = super().validate(attrs)
        valid_from = attrs.get("valid_from", getattr(self.instance, "valid_from", None))
        valid_to = attrs.get("valid_to", getattr(self.instance, "valid_to", None))
        if valid_from is not None and valid_to is not None and valid_from > valid_to:
            raise serializers.ValidationError({"valid_to": "تاريخ النهاية قبل البداية — القائمة لن تُطبَّق أبدًا."})
        lines = attrs.get("lines") or []
        if lines:
            company = self._company_from_attrs(attrs)
            if company is not None:
                for line in lines:
                    if line["product"].company_id != company.pk:
                        raise serializers.ValidationError({"lines": "المنتج من شركة أخرى."})
        return attrs

    def _check_lines_company(self, company, lines_data):
        if company is not None:
            for line in lines_data or []:
                if line["product"].company_id != company.pk:
                    raise serializers.ValidationError({"lines": "المنتج من شركة أخرى."})

    def create(self, validated_data):
        from django.db import transaction

        lines_data = validated_data.pop("lines", [])
        self._check_lines_company(validated_data.get("company"), lines_data)
        with transaction.atomic():
            price_list = PriceList.objects.create(**validated_data)
            for line_data in lines_data:
                PriceListLine.objects.create(price_list=price_list, **line_data)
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
                # تحديث بند بند بدل حذف الكل وإعادة إنشائه: الحذف كان
                # يفقد معرّفات البنود ويكسر أي مرجع لها. المفتاح هو مفتاح
                # التفرّد في الموديل نفسه: (المنتج، الحد الأدنى للكمية،
                # تاريخ السريان) — بلا التاريخ كان بندان مجدولان لنفس المنتج
                # والحد الأدنى يجعلان `update_or_create` يرمي
                # MultipleObjectsReturned (خطأ 500 عند حفظ القائمة — بند ٢/١١).
                keep_ids = []
                for line_data in lines_data:
                    line, _ = PriceListLine.objects.update_or_create(
                        price_list=instance,
                        product=line_data["product"],
                        min_quantity=line_data.get("min_quantity", Decimal("1")),
                        valid_from=line_data.get("valid_from"),
                        defaults=line_data,
                    )
                    keep_ids.append(line.pk)
                instance.lines.exclude(pk__in=keep_ids).delete()
        return instance


class ResolvePriceSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    kind = serializers.ChoiceField(choices=["SALE", "PURCHASE"])
    product = serializers.IntegerField()
    price_list = serializers.IntegerField(required=False, allow_null=True)
    partner_kind = serializers.ChoiceField(choices=["customer", "supplier"], required=False, allow_null=True)
    partner = serializers.IntegerField(required=False, allow_null=True)
    quantity = serializers.DecimalField(max_digits=14, decimal_places=3, required=False, default=Decimal("1"))
    on_date = serializers.DateField(required=False, allow_null=True)
