from rest_framework import serializers

from core.serializers import CompanyScopedRelatedFieldsMixin

from .models import MenuItem, RestaurantOrder


class MenuItemSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    class Meta:
        model = MenuItem
        fields = ["id", "company", "name", "category", "price", "is_available"]
        read_only_fields = ["company"]


class RestaurantOrderSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    class Meta:
        model = RestaurantOrder
        fields = [
            "id",
            "company",
            "table_number",
            "status",
            "total_amount",
            "notes",
            "created_at",
        ]
        read_only_fields = ["company", "created_at"]
