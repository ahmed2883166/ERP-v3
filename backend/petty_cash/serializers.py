"""مسلسلات صندوق النثريات."""

from django.core.exceptions import ValidationError as DjangoValidationError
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
    # رقم القيد معرّفه: الشاشة تعرضه وتفتح القيد بسطوره (قاعدة ٢٧ ديسمبر).
    journal_number = serializers.SerializerMethodField()

    def get_journal_number(self, obj):
        return obj.journal.number if obj.journal_id else None

    class Meta:
        model = PettyCashExpense
        fields = [
            "id",
            "fund",
            "company",
            "expense_date",
            "description",
            "expense_account",
            "cost_center",
            "expense_account_code",
            "expense_account_name",
            "amount",
            "receipt_ref",
            "journal",
            "journal_number",
            "status",
            "created_at",
        ]
        read_only_fields = ["company", "journal", "journal_number", "status", "created_at"]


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
    adjustment_journal_number = serializers.SerializerMethodField()

    def get_adjustment_journal_number(self, obj):
        return obj.adjustment_journal.number if obj.adjustment_journal_id else None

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
            "adjustment_journal_number",
            "created_at",
        ]
        read_only_fields = [
            "company",
            "expected_amount",
            "difference",
            "adjustment_journal",
            "adjustment_journal_number",
            "created_at",
        ]


class PettyCashCustodianHandoverSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    from_employee_name = serializers.CharField(source="from_employee.full_name_ar", read_only=True)
    to_employee_name = serializers.CharField(source="to_employee.full_name_ar", read_only=True)
    adjustment_journal_number = serializers.SerializerMethodField()

    def get_adjustment_journal_number(self, obj):
        return obj.adjustment_journal.number if obj.adjustment_journal_id else None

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
            "adjustment_journal",
            "adjustment_journal_number",
            "notes",
            "created_at",
        ]
        read_only_fields = [
            "company",
            "from_employee",
            "expected_amount",
            "difference",
            "adjustment_journal",
            "adjustment_journal_number",
            "created_at",
        ]


class PettyCashFundCreateSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    """إنشاء صندوق نثريات: الحقول تُفحص كمسلسل قبل الخدمة.

    كان الـView يقرأ `request.data` مباشرة ويمرّر القيم كما هي إلى
    `create_fund` — فلا تحقق على مستوى الحقل، ولا رفض لحقل مجهول، وأي
    عميل يرسل نصًا في مبلغ يصل إلى الخدمة. الآن الشاشة والـAPI يمران بنفس
    المسلسل: الحقول المطلوبة صريحة، `funding_date` حقل كتابة (تاريخ
    التمويل في الخدمة، لا عمود في الموديل)، وكل ما لا يعرفه المسلسل يُرفض.
    """

    # تاريخ التمويل يُمرَّر للخدمة (حركة الخزينة) وليس عمودًا في الصندوق.
    funding_date = serializers.DateField(required=False, allow_null=True)

    class Meta:
        model = PettyCashFund
        fields = [
            "name",
            "code",
            "custodian",
            "approved_amount",
            "initial_funding_amount",
            "funding_treasury_account",
            "funding_date",
        ]

    def create(self, validated_data):
        from core.permissions import branch_from_request, company_from_request

        from .services import create_fund

        request = self.context.get("request")
        company = company_from_request(request)
        branch = branch_from_request(request)
        funding_date = validated_data.pop("funding_date", None)
        try:
            return create_fund(
                company=company,
                name=validated_data["name"],
                code=validated_data["code"],
                custodian=validated_data["custodian"],
                approved_amount=validated_data["approved_amount"],
                initial_funding_amount=validated_data["initial_funding_amount"],
                funding_treasury_account=validated_data["funding_treasury_account"],
                funding_date=funding_date,
                created_by=getattr(request, "user", None),
                branch=branch,
            )
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.messages) from None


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
