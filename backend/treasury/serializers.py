from rest_framework import serializers

from .models import TreasuryAccount, TreasuryTransaction


class TreasuryAccountSerializer(serializers.ModelSerializer):
    kind_display = serializers.CharField(source="get_kind_display", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)

    class Meta:
        model = TreasuryAccount
        fields = [
            "id",
            "company",
            "name",
            "kind",
            "kind_display",
            "account",
            "currency",
            "branch",
            "branch_name",
            "opening_balance",
            "current_balance",
            "is_active",
        ]
        read_only_fields = ["company", "current_balance"]


class TreasuryTransactionSerializer(serializers.ModelSerializer):
    treasury_account_name = serializers.CharField(source="treasury_account.name", read_only=True)
    counterpart_name = serializers.CharField(source="counterpart_account.name_ar", read_only=True)

    class Meta:
        model = TreasuryTransaction
        fields = [
            "id",
            "company",
            "treasury_account",
            "treasury_account_name",
            "kind",
            "amount",
            "transaction_date",
            "description",
            "counterpart_account",
            "counterpart_name",
            "journal_entry",
            "created_at",
        ]
        read_only_fields = ["company", "journal_entry", "created_at"]
