from rest_framework import serializers

from .models import Branch, Company, Currency, FiscalYear, Period, User


class CurrencySerializer(serializers.ModelSerializer):
    class Meta:
        model = Currency
        fields = ["id", "code", "name_ar", "name_en", "symbol"]


class CompanySerializer(serializers.ModelSerializer):
    currency_code = serializers.CharField(source="currency.code", read_only=True)

    class Meta:
        model = Company
        fields = [
            "id",
            "name",
            "name_en",
            "tax_number",
            "phone",
            "email",
            "address",
            "currency",
            "currency_code",
            "country",
            "activities",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]


class BranchSerializer(serializers.ModelSerializer):
    class Meta:
        model = Branch
        fields = ["id", "company", "name", "address", "phone", "is_main"]
        read_only_fields = ["company"]


class UserSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source="company.name", read_only=True)

    class Meta:
        model = User
        fields = [
            "id",
            "username",
            "first_name",
            "last_name",
            "email",
            "phone",
            "role",
            "company",
            "company_name",
            "branch",
            "theme",
            "is_active",
        ]
        read_only_fields = ["id", "company"]


class UserCreateSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, min_length=6)

    class Meta:
        model = User
        fields = [
            "id",
            "username",
            "first_name",
            "last_name",
            "email",
            "phone",
            "role",
            "company",
            "branch",
            "password",
        ]
        read_only_fields = ["company"]

    def create(self, validated_data):
        password = validated_data.pop("password")
        user = User(**validated_data)
        user.set_password(password)
        user.save()
        return user


class FiscalYearSerializer(serializers.ModelSerializer):
    closing_entry_number = serializers.CharField(source="closing_entry.number", read_only=True)

    class Meta:
        model = FiscalYear
        fields = [
            "id",
            "company",
            "name",
            "start_date",
            "end_date",
            "is_closed",
            "closing_entry",
            "closing_entry_number",
        ]
        read_only_fields = ["company", "closing_entry", "closing_entry_number"]


class PeriodSerializer(serializers.ModelSerializer):
    class Meta:
        model = Period
        fields = ["id", "fiscal_year", "name", "start_date", "end_date", "is_closed"]
