from rest_framework import serializers

from core.serializers import CompanyScopedRelatedFieldsMixin

from .models import BudgetLine


class BudgetLineSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    account_code = serializers.CharField(source="account.code", read_only=True)
    account_name = serializers.CharField(source="account.name_ar", read_only=True)
    fiscal_year_name = serializers.CharField(source="fiscal_year.name", read_only=True)

    class Meta:
        model = BudgetLine
        fields = [
            "id",
            "company",
            "fiscal_year",
            "fiscal_year_name",
            "account",
            "account_code",
            "account_name",
            "month",
            "amount",
        ]
        read_only_fields = ["company"]
