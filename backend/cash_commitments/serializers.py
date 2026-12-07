"""مسلسلات الالتزامات النقدية المجدولة."""

from rest_framework import serializers

from core.serializers import CompanyScopedRelatedFieldsMixin

from .models import CashCommitment, CashCommitmentPayment


class CashCommitmentPaymentSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    treasury_account_name = serializers.CharField(source="treasury_account.name", read_only=True)

    class Meta:
        model = CashCommitmentPayment
        fields = [
            "id",
            "commitment",
            "company",
            "treasury_account",
            "treasury_account_name",
            "amount",
            "exchange_rate",
            "amount_base",
            "payment_date",
            "transaction",
            "reversal_transaction",
            "status",
            "created_at",
        ]
        read_only_fields = ["company", "amount_base", "transaction", "reversal_transaction", "status", "created_at"]


class CashCommitmentSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    currency_code = serializers.CharField(source="currency.code", read_only=True)
    payable_account_code = serializers.CharField(source="payable_account.code", read_only=True)
    payable_account_name = serializers.CharField(source="payable_account.name_ar", read_only=True)
    amount_base = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    paid_amount = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    paid_base = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    remaining_amount = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    remaining_base = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    payments = CashCommitmentPaymentSerializer(many=True, read_only=True)

    class Meta:
        model = CashCommitment
        fields = [
            "id",
            "company",
            "type",
            "title",
            "description",
            "amount",
            "currency",
            "currency_code",
            "exchange_rate",
            "due_date",
            "payable_account",
            "payable_account_code",
            "payable_account_name",
            "status",
            "amount_base",
            "paid_amount",
            "paid_base",
            "remaining_amount",
            "remaining_base",
            "payments",
            "created_at",
        ]
        read_only_fields = ["company", "status", "created_at"]
