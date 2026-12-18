"""مسلسلات مطابقة البنك — القائمة خفيفة، والتفاصيل تحمل الملخص كاملًا."""

from rest_framework import serializers

from core.serializers import CompanyScopedRelatedFieldsMixin

from .models import (
    BankReconciliation,
    CarriedOutstanding,
    StatementImportMapping,
    StatementLine,
    StatementMatchAllocation,
)
from .services import _summary_for_api, compute_summary, statement_continuity


class BankReconciliationSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    treasury_account_name = serializers.CharField(source="treasury_account.name", read_only=True)
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    period = serializers.SerializerMethodField()

    class Meta:
        model = BankReconciliation
        fields = [
            "id",
            "company",
            "treasury_account",
            "treasury_account_name",
            "year",
            "month",
            "period",
            "statement_balance",
            "opening_statement_balance",
            "status",
            "status_display",
            "book_balance",
            "adjusted_balance",
            "difference",
            "completed_at",
            "created_at",
        ]
        read_only_fields = fields

    def get_period(self, obj):
        return f"{obj.year}/{obj.month:02d}"


class StatementLineSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    matched_entry_number = serializers.CharField(source="matched_entry.number", read_only=True, default=None)

    class Meta:
        model = StatementLine
        fields = [
            "id",
            "reconciliation",
            "line_date",
            "description",
            "amount",
            "matched_entry",
            "matched_entry_number",
            "reference",
            "source",
            "import_batch",
            "created_at",
        ]
        read_only_fields = ["id", "source", "import_batch", "created_at"]


class CarriedOutstandingSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    entry_number = serializers.CharField(source="journal_entry.number", read_only=True)
    kind_display = serializers.CharField(source="get_kind_display", read_only=True)

    class Meta:
        model = CarriedOutstanding
        fields = [
            "id",
            "reconciliation",
            "journal_entry",
            "entry_number",
            "amount",
            "kind",
            "kind_display",
            "created_at",
        ]
        read_only_fields = fields


class BankReconciliationDetailSerializer(BankReconciliationSerializer):
    summary = serializers.SerializerMethodField()
    continuity = serializers.SerializerMethodField()
    carried_items = CarriedOutstandingSerializer(many=True, read_only=True)

    class Meta(BankReconciliationSerializer.Meta):
        fields = BankReconciliationSerializer.Meta.fields + [
            "summary",
            "continuity",
            "carried_items",
        ]

    def get_summary(self, obj):
        return _summary_for_api(compute_summary(obj))

    def get_continuity(self, obj):
        """استمرارية رصيد الكشف — الشاشة تعرض الفجوة وتطلب التجاوز الصريح."""
        return statement_continuity(obj)


class StatementMatchAllocationSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    entry_number = serializers.CharField(source="journal_entry.number", read_only=True)

    class Meta:
        model = StatementMatchAllocation
        fields = ["id", "statement_line", "journal_entry", "entry_number", "amount", "created_at"]
        read_only_fields = fields


class StatementImportMappingSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    class Meta:
        model = StatementImportMapping
        fields = [
            "id",
            "company",
            "treasury_account",
            "name",
            "mapping",
            "delimiter",
            "date_format",
            "has_header",
            "debit_is_negative",
            "created_at",
        ]
        read_only_fields = ["company", "created_at"]
