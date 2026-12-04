from rest_framework import serializers

from core.models import Currency

from .models import ExchangeRate


class CurrencySerializer(serializers.ModelSerializer):
    class Meta:
        model = Currency
        fields = ["id", "code", "name_ar", "name_en", "symbol"]


class ExchangeRateSerializer(serializers.ModelSerializer):
    currency_code = serializers.CharField(source="currency.code", read_only=True)
    currency_name = serializers.CharField(source="currency.name_ar", read_only=True)

    class Meta:
        model = ExchangeRate
        fields = ["id", "company", "currency", "currency_code", "currency_name",
                  "rate_date", "rate", "created_at"]
        read_only_fields = ["company", "created_at"]
