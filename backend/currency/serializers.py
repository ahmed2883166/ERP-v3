from rest_framework import serializers

from core.serializers import CompanyScopedRelatedFieldsMixin

from core.models import Currency

from .models import ExchangeRate, FxInvoiceRevaluation


class CurrencySerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    class Meta:
        model = Currency
        fields = ["id", "code", "name_ar", "name_en", "symbol"]


class ExchangeRateSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    currency_code = serializers.CharField(source="currency.code", read_only=True)
    currency_name = serializers.CharField(source="currency.name_ar", read_only=True)

    class Meta:
        model = ExchangeRate
        fields = ["id", "company", "currency", "currency_code", "currency_name", "rate_date", "rate", "created_at"]
        read_only_fields = ["company", "created_at"]


class FxInvoiceRevaluationSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    currency_code = serializers.CharField(source="currency.code", read_only=True)
    invoice_number = serializers.SerializerMethodField()
    journal_number = serializers.CharField(source="journal_entry.number", read_only=True, default=None)
    reversal_journal_number = serializers.CharField(source="reversal_journal.number", read_only=True, default=None)

    class Meta:
        model = FxInvoiceRevaluation
        fields = [
            "id",
            "company",
            "currency",
            "currency_code",
            "invoice_kind",
            "sales_invoice",
            "purchase_invoice",
            "invoice_number",
            "as_of_date",
            "rate",
            "remaining_fc",
            "carrying_base_before",
            "target_base",
            "difference",
            "cumulative_difference",
            "journal_entry",
            "journal_number",
            "reversal_journal",
            "reversal_journal_number",
            "status",
            "created_at",
        ]
        read_only_fields = fields

    def get_invoice_number(self, obj):
        inv = obj.sales_invoice or obj.purchase_invoice
        return inv.number if inv else None
