"""مسلسلات العهد."""

from rest_framework import serializers

from core.serializers import CompanyScopedRelatedFieldsMixin

from .models import Custody, CustodySettlement, CustodySettlementLine


class CustodySettlementLineSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    expense_account_code = serializers.CharField(source="expense_account.code", read_only=True)
    expense_account_name = serializers.CharField(source="expense_account.name_ar", read_only=True)

    class Meta:
        model = CustodySettlementLine
        fields = ["id", "expense_account", "expense_account_code", "expense_account_name", "amount", "receipt_ref"]


class CustodySettlementSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    lines = CustodySettlementLineSerializer(many=True, read_only=True)
    total_expenses = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)

    class Meta:
        model = CustodySettlement
        fields = [
            "id",
            "custody",
            "company",
            "settlement_date",
            "covered_expense",
            "payable_amount",
            "returned_amount",
            "treasury_account",
            "expense_journal",
            "return_transaction",
            "reversal_transaction",
            "status",
            "lines",
            "total_expenses",
            "created_at",
        ]
        read_only_fields = [
            "company",
            "covered_expense",
            "payable_amount",
            "expense_journal",
            "return_transaction",
            "reversal_transaction",
            "status",
            "created_at",
        ]


class CustodySerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    employee_name = serializers.CharField(source="employee.full_name_ar", read_only=True)
    treasury_account_name = serializers.CharField(source="treasury_account.name", read_only=True)
    remaining_balance = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    covered_amount = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    payable_to_employee = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    settlements = CustodySettlementSerializer(many=True, read_only=True)

    class Meta:
        model = Custody
        fields = [
            "id",
            "company",
            "employee",
            "employee_name",
            "amount",
            "purpose",
            "issue_date",
            "treasury_account",
            "treasury_account_name",
            "status",
            "issue_transaction",
            "issue_journal",
            "reversal_transaction",
            "reversal_journal",
            "remaining_balance",
            "covered_amount",
            "payable_to_employee",
            "settlements",
            "created_at",
        ]
        read_only_fields = [
            "company",
            "status",
            "issue_transaction",
            "issue_journal",
            "reversal_transaction",
            "reversal_journal",
            "created_at",
        ]
