from decimal import Decimal

from rest_framework import serializers

from .models import Customer, PaymentTerm, Supplier


class PaymentTermSerializer(serializers.ModelSerializer):
    class Meta:
        model = PaymentTerm
        fields = ["id", "company", "name", "days", "is_default", "created_at"]
        read_only_fields = ["company", "created_at"]


class CustomerSerializer(serializers.ModelSerializer):
    # المستحق الحالي + حالة حد الائتمان — للعرض في قوائم العملاء
    # (حساب لكل عميل؛ القوائم قصيرة عادةً).
    outstanding = serializers.SerializerMethodField()
    credit_status = serializers.SerializerMethodField()

    class Meta:
        model = Customer
        fields = [
            "id",
            "company",
            "name",
            "phone",
            "email",
            "address",
            "tax_number",
            "credit_limit",
            "opening_balance",
            "is_active",
            "discount_percent",
            "discount_fixed",
            "payment_term",
            "outstanding",
            "credit_status",
            "created_at",
        ]
        read_only_fields = ["company", "created_at", "outstanding", "credit_status"]

    def get_outstanding(self, obj):
        from retail.services import customer_outstanding

        return str(customer_outstanding(obj.company, obj))

    def get_credit_status(self, obj):
        """ok / near (≥90% من الحد) / over (تجاوز الحد) — بلا حد = ok."""
        from retail.services import customer_outstanding

        limit = obj.credit_limit or Decimal("0")
        if limit <= 0:
            return "ok"
        outstanding = customer_outstanding(obj.company, obj)
        if outstanding >= limit:
            return "over"
        if outstanding >= limit * Decimal("0.90"):
            return "near"
        return "ok"


class SupplierSerializer(serializers.ModelSerializer):
    class Meta:
        model = Supplier
        fields = [
            "id",
            "company",
            "name",
            "phone",
            "email",
            "address",
            "tax_number",
            "opening_balance",
            "payment_term",
            "is_active",
            "created_at",
        ]
        read_only_fields = ["company", "created_at"]
