from rest_framework import serializers

from .models import Customer, Supplier


class CustomerSerializer(serializers.ModelSerializer):
    class Meta:
        model = Customer
        fields = [
            "id", "company", "name", "phone", "email", "address",
            "tax_number", "credit_limit", "opening_balance", "is_active",
            "created_at",
        ]
        read_only_fields = ["company", "created_at"]


class SupplierSerializer(serializers.ModelSerializer):
    class Meta:
        model = Supplier
        fields = [
            "id", "company", "name", "phone", "email", "address",
            "tax_number", "opening_balance", "is_active", "created_at",
        ]
        read_only_fields = ["company", "created_at"]
