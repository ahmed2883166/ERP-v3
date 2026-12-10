"""مسلسلات المصروفات المستحقة والمقدمة."""

from rest_framework import serializers

from core.serializers import CompanyScopedRelatedFieldsMixin

from .models import Accrual, AccrualInstallment, AccrualPayment, Amortization, Prepayment


class AccrualPaymentSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    class Meta:
        model = AccrualPayment
        fields = [
            "id",
            "accrual",
            "company",
            "treasury_account",
            "amount",
            "payment_date",
            "transaction",
            "reversal_transaction",
            "status",
            "created_at",
        ]
        read_only_fields = [
            "company",
            "transaction",
            "reversal_transaction",
            "status",
            "created_at",
        ]


class AccrualInstallmentSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    paid_amount = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    remaining_balance = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    status = serializers.CharField(read_only=True)

    class Meta:
        model = AccrualInstallment
        fields = [
            "id",
            "accrual",
            "company",
            "sequence",
            "due_date",
            "amount",
            "paid_amount",
            "remaining_balance",
            "status",
            "created_at",
        ]
        read_only_fields = fields


class AccrualSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    expense_account_code = serializers.CharField(source="expense_account.code", read_only=True)
    expense_account_name = serializers.CharField(source="expense_account.name_ar", read_only=True)
    paid_amount = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    remaining_balance = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    payments = AccrualPaymentSerializer(many=True, read_only=True)
    installments = AccrualInstallmentSerializer(many=True, read_only=True)

    class Meta:
        model = Accrual
        fields = [
            "id",
            "company",
            "branch",
            "description",
            "expense_account",
            "expense_account_code",
            "expense_account_name",
            "amount",
            "due_date",
            "record_date",
            "status",
            "record_journal",
            "paid_amount",
            "remaining_balance",
            "payments",
            "installments",
            "created_at",
        ]
        read_only_fields = ["company", "branch", "status", "record_journal", "created_at"]


class AmortizationSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    class Meta:
        model = Amortization
        fields = [
            "id",
            "prepayment",
            "company",
            "year",
            "month",
            "amount",
            "period_date",
            "journal_entry",
            "status",
            "created_at",
        ]
        read_only_fields = ["company", "journal_entry", "status", "created_at"]


class PrepaymentSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    expense_account_code = serializers.CharField(source="expense_account.code", read_only=True)
    expense_account_name = serializers.CharField(source="expense_account.name_ar", read_only=True)
    monthly_amount = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    amortized_amount = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    remaining_balance = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    months_amortized = serializers.IntegerField(read_only=True)
    amortizations = AmortizationSerializer(many=True, read_only=True)

    class Meta:
        model = Prepayment
        fields = [
            "id",
            "company",
            "branch",
            "description",
            "expense_account",
            "expense_account_code",
            "expense_account_name",
            "total_amount",
            "months",
            "start_month",
            "record_date",
            "treasury_account",
            "record_transaction",
            "status",
            "monthly_amount",
            "amortized_amount",
            "remaining_balance",
            "months_amortized",
            "amortizations",
            "created_at",
        ]
        read_only_fields = ["company", "branch", "status", "record_transaction", "created_at"]
