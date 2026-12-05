from rest_framework import serializers

from .models import ServiceContract, ServiceOrder


class ServiceContractSerializer(serializers.ModelSerializer):
    customer_name = serializers.CharField(source="customer.name", read_only=True)

    class Meta:
        model = ServiceContract
        fields = [
            "id",
            "company",
            "customer",
            "customer_name",
            "title",
            "start_date",
            "end_date",
            "total_amount",
            "status",
            "created_at",
        ]
        read_only_fields = ["company", "created_at"]


class ServiceOrderSerializer(serializers.ModelSerializer):
    customer_name = serializers.CharField(source="customer.name", read_only=True)

    class Meta:
        model = ServiceOrder
        fields = [
            "id",
            "company",
            "contract",
            "customer",
            "customer_name",
            "title",
            "description",
            "status",
            "amount",
            "order_date",
            "created_at",
        ]
        read_only_fields = ["company", "created_at"]
