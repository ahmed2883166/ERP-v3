from rest_framework import serializers

from .models import VatReturn, WithholdingTaxRate


class WithholdingTaxRateSerializer(serializers.ModelSerializer):
    class Meta:
        model = WithholdingTaxRate
        fields = ["id", "company", "name", "rate", "is_active", "created_at"]
        read_only_fields = ["company", "created_at"]


class VatReturnSerializer(serializers.ModelSerializer):
    settlement_number = serializers.CharField(
        source="settlement_entry.number", read_only=True)

    class Meta:
        model = VatReturn
        fields = ["id", "company", "period_key", "period_start", "period_end",
                  "status", "output_tax", "input_tax", "adjustment",
                  "adjustment_reason", "net_payable", "settlement_entry",
                  "settlement_number", "filed_record", "submitted_by",
                  "submitted_at", "created_at"]
        read_only_fields = ["company", "period_key", "period_start",
                            "period_end", "status", "output_tax", "input_tax",
                            "net_payable", "settlement_entry", "filed_record",
                            "submitted_by", "submitted_at", "created_at"]
