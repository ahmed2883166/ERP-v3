from decimal import Decimal

from rest_framework import serializers

from .models import PriceList, PriceListLine


class PriceListLineSerializer(serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)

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


class PriceListSerializer(serializers.ModelSerializer):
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

    def create(self, validated_data):
        from django.db import transaction

        lines_data = validated_data.pop("lines", [])
        with transaction.atomic():
            price_list = PriceList.objects.create(**validated_data)
            for line_data in lines_data:
                PriceListLine.objects.create(price_list=price_list, **line_data)
        return price_list

    def update(self, instance, validated_data):
        from django.db import transaction

        lines_data = validated_data.pop("lines", None)
        with transaction.atomic():
            for attr, value in validated_data.items():
                setattr(instance, attr, value)
            instance.save()
            if lines_data is not None:
                instance.lines.all().delete()
                for line_data in lines_data:
                    PriceListLine.objects.create(price_list=instance, **line_data)
        return instance


class ResolvePriceSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=["SALE", "PURCHASE"])
    product = serializers.IntegerField()
    price_list = serializers.IntegerField(required=False, allow_null=True)
    partner_kind = serializers.ChoiceField(choices=["customer", "supplier"], required=False, allow_null=True)
    partner = serializers.IntegerField(required=False, allow_null=True)
    quantity = serializers.DecimalField(max_digits=14, decimal_places=3, required=False, default=Decimal("1"))
    on_date = serializers.DateField(required=False, allow_null=True)
