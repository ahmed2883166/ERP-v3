"""مسلسلات صندوق النثريات."""

from rest_framework import serializers

from core.serializers import CompanyScopedRelatedFieldsMixin

from .models import (
    PettyCashCount,
    PettyCashCustodianHandover,
    PettyCashExpense,
    PettyCashFund,
    PettyCashSettlement,
)


class PettyCashExpenseSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    expense_account_code = serializers.CharField(source="expense_account.code", read_only=True)
    expense_account_name = serializers.CharField(source="expense_account.name_ar", read_only=True)

    class Meta:
        model = PettyCashExpense
        fields = [
            "id",
            "fund",
            "company",
            "expense_date",
            "description",
            "expense_account",
            "expense_account_code",
            "expense_account_name",
            "amount",
            "receipt_ref",
            "journal",
            "status",
            "created_at",
        ]
        read_only_fields = ["company", "journal", "status", "created_at"]


class PettyCashSettlementSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    treasury_account_name = serializers.CharField(source="treasury_account.name", read_only=True)

    class Meta:
        model = PettyCashSettlement
        fields = [
            "id",
            "fund",
            "company",
            "settlement_date",
            "replenishment_amount",
            "treasury_account",
            "treasury_account_name",
            "transaction",
            "reversal_transaction",
            "status",
            "created_at",
        ]
        read_only_fields = ["company", "transaction", "reversal_transaction", "status", "created_at"]


class PettyCashCountSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    class Meta:
        model = PettyCashCount
        fields = [
            "id",
            "fund",
            "company",
            "count_date",
            "counted_amount",
            "expected_amount",
            "difference",
            "notes",
            "adjustment_journal",
            "created_at",
        ]
        read_only_fields = ["company", "expected_amount", "difference", "adjustment_journal", "created_at"]


class PettyCashCustodianHandoverSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    from_employee_name = serializers.CharField(source="from_employee.full_name_ar", read_only=True)
    to_employee_name = serializers.CharField(source="to_employee.full_name_ar", read_only=True)

    class Meta:
        model = PettyCashCustodianHandover
        fields = [
            "id",
            "fund",
            "company",
            "from_employee",
            "from_employee_name",
            "to_employee",
            "to_employee_name",
            "handover_date",
            "counted_amount",
            "expected_amount",
            "difference",
            "notes",
            "created_at",
        ]
        read_only_fields = ["company", "from_employee", "expected_amount", "difference", "created_at"]


class PettyCashFundSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    custodian_name = serializers.CharField(source="custodian.full_name_ar", read_only=True)
    funding_treasury_account_name = serializers.CharField(source="funding_treasury_account.name", read_only=True)
    current_balance = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    funded_total = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    spent_total = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    replenished_total = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    adjustments_total = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    replenishment_needed = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    expenses = PettyCashExpenseSerializer(many=True, read_only=True)
    settlements = PettyCashSettlementSerializer(many=True, read_only=True)
    counts = PettyCashCountSerializer(many=True, read_only=True)
    handovers = PettyCashCustodianHandoverSerializer(many=True, read_only=True)

    class Meta:
        model = PettyCashFund
        fields = [
            "id",
            "company",
            "name",
            "code",
            "custodian",
            "custodian_name",
            "approved_amount",
            "initial_funding_amount",
            "funding_treasury_account",
            "funding_treasury_account_name",
            "status",
            "funding_transaction",
            "funding_journal",
            "current_balance",
            "funded_total",
            "spent_total",
            "replenished_total",
            "adjustments_total",
            "replenishment_needed",
            "expenses",
            "settlements",
            "counts",
            "handovers",
            "created_at",
        ]
        read_only_fields = ["company", "status", "funding_transaction", "funding_journal", "created_at"]
