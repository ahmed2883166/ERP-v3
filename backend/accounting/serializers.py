from rest_framework import serializers

from .models import ChartOfAccount, JournalEntry, JournalLine


class ChartOfAccountSerializer(serializers.ModelSerializer):
    class Meta:
        model = ChartOfAccount
        fields = ["id", "company", "code", "name_ar", "name_en", "kind", "parent", "is_active"]
        read_only_fields = ["company"]


class JournalLineSerializer(serializers.ModelSerializer):
    account_code = serializers.CharField(source="account.code", read_only=True)
    account_name = serializers.CharField(source="account.name_ar", read_only=True)
    cost_center_code = serializers.CharField(source="cost_center.code", read_only=True)
    cost_center_name = serializers.CharField(source="cost_center.name", read_only=True)

    class Meta:
        model = JournalLine
        fields = [
            "id",
            "account",
            "account_code",
            "account_name",
            "debit",
            "credit",
            "debit_fc",
            "credit_fc",
            "description",
            "cost_center",
            "cost_center_code",
            "cost_center_name",
        ]


class JournalEntrySerializer(serializers.ModelSerializer):
    lines = JournalLineSerializer(many=True, read_only=True)
    total_debit = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    total_credit = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    currency_code = serializers.CharField(source="currency.code", read_only=True)

    class Meta:
        model = JournalEntry
        fields = [
            "id",
            "company",
            "number",
            "entry_date",
            "status",
            "description",
            "source_type",
            "source_id",
            "reversal_of",
            "created_by",
            "created_at",
            "lines",
            "total_debit",
            "total_credit",
            "currency",
            "currency_code",
            "exchange_rate",
        ]
        read_only_fields = ["id", "company", "number", "status", "created_at"]


class JournalLineInputSerializer(serializers.Serializer):
    account = serializers.IntegerField()
    debit = serializers.DecimalField(max_digits=15, decimal_places=2, default=0)
    credit = serializers.DecimalField(max_digits=15, decimal_places=2, default=0)
    description = serializers.CharField(required=False, allow_blank=True, default="")
    # مركز التكلفة اختياري — يُعرض في نموذج القيد اليدوي لخطوط المصروفات.
    cost_center = serializers.IntegerField(required=False, allow_null=True, default=None)


class JournalCreateSerializer(serializers.Serializer):
    company = serializers.IntegerField()
    entry_date = serializers.DateField()
    description = serializers.CharField(required=False, allow_blank=True, default="")
    source_type = serializers.CharField(required=False, allow_blank=True, default="")
    source_id = serializers.CharField(required=False, allow_blank=True, default="")
    lines = JournalLineInputSerializer(many=True)
