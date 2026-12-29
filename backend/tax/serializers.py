from rest_framework import serializers

from core.serializers import CompanyScopedRelatedFieldsMixin

from .models import (
    TaxCode,
    VatFilingPenaltyPolicy,
    VatReturnAmendment,
    VatReturn,
    VatReturnPayment,
    VatReturnRefund,
    WhtSettlement,
    WhtSettlementLine,
    WhtSettlementPayment,
    WithholdingTaxRate,
)


class TaxCodeSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    class Meta:
        model = TaxCode
        fields = [
            "id",
            "company",
            "code",
            "name",
            "rate",
            "category",
            "is_recoverable",
            "valid_from",
            "valid_to",
            "is_active",
            "created_at",
        ]
        read_only_fields = ["company", "created_at"]

    # الحقول التي تغيّر معالجة ضريبة الفواتير المرحّلة بأثر رجعي.
    TREATMENT_FIELDS = ("category", "is_recoverable")

    def validate(self, attrs):
        if self.instance is not None:
            from .services import assert_tax_code_treatment_editable

            treatment_changed = any(
                field in attrs and attrs[field] != getattr(self.instance, field) for field in self.TREATMENT_FIELDS
            )
            if treatment_changed:
                try:
                    assert_tax_code_treatment_editable(self.instance, changes_treatment=True)
                except ValueError as exc:
                    raise serializers.ValidationError(str(exc)) from None
        # اتساق التصنيف: سعر صفر/معفاة نسبتها صفر حتمًا، والمعفاة
        # وضريبة الجدول ضريبة مدخلاتهما غير قابلة للخصم/الاسترداد —
        # تصنيف متناقض يفسد الإقرار بصمت.
        category = attrs.get("category", getattr(self.instance, "category", TaxCode.Category.GENERAL))
        rate = attrs.get("rate", getattr(self.instance, "rate", None))
        is_recoverable = attrs.get("is_recoverable", getattr(self.instance, "is_recoverable", True))
        if category in (TaxCode.Category.ZERO_RATED, TaxCode.Category.EXEMPT) and rate not in (None, 0):
            raise serializers.ValidationError("الكود الخاضع بسعر صفر أو المعفى يجب أن تكون نسبته صفرًا.")
        if category in (TaxCode.Category.EXEMPT, TaxCode.Category.SCHEDULE) and is_recoverable:
            raise serializers.ValidationError("ضريبة مدخلات الكود المعفى أو ضريبة الجدول غير قابلة للاسترداد.")
        valid_from = attrs.get("valid_from", getattr(self.instance, "valid_from", None))
        valid_to = attrs.get("valid_to", getattr(self.instance, "valid_to", None))
        if valid_from and valid_to and valid_to < valid_from:
            raise serializers.ValidationError("تاريخ نهاية السريان لا يمكن أن يسبق تاريخ بدايته.")
        # الشركة read-only (تُحقن في perform_create) فلا يراها تحقق
        # unique_together — نتحقق هنا من الشركة في الطلب صراحةً.
        code = attrs.get("code", getattr(self.instance, "code", None))
        request = self.context.get("request")
        if code and request is not None:
            from core.permissions import company_from_request

            company = company_from_request(request)
            if company is not None:
                qs = TaxCode.objects.filter(company=company, code=code)
                if self.instance is not None:
                    qs = qs.exclude(pk=self.instance.pk)
                if qs.exists():
                    raise serializers.ValidationError({"code": "يوجد كود ضريبي بهذا الكود للشركة بالفعل."})
        return attrs


class WithholdingTaxRateSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    class Meta:
        model = WithholdingTaxRate
        fields = ["id", "company", "name", "rate", "is_active", "created_at"]
        read_only_fields = ["company", "created_at"]


class VatReturnPaymentSerializer(serializers.ModelSerializer):
    treasury_name = serializers.CharField(source="treasury_account.name", read_only=True)
    entry_number = serializers.CharField(source="treasury_transaction.journal_entry.number", read_only=True)
    reversal_number = serializers.CharField(source="reversal_entry.number", read_only=True)

    class Meta:
        model = VatReturnPayment
        fields = [
            "id",
            "vat_return",
            "amount",
            "payment_date",
            "treasury_account",
            "treasury_name",
            "treasury_transaction",
            "entry_number",
            "reversal_entry",
            "reversal_number",
            "cancelled_at",
            "cancelled_by",
            "cancel_reason",
            "note",
            "created_by",
            "created_at",
        ]
        read_only_fields = fields


class VatReturnRefundSerializer(serializers.ModelSerializer):
    """استرداد رصيد دائن — الصف اللي تقرأه شاشة الاسترداد بعد الموافقة/الإلغاء."""

    treasury_name = serializers.CharField(source="treasury_account.name", read_only=True)
    entry_number = serializers.CharField(source="treasury_transaction.journal_entry.number", read_only=True)
    reversal_number = serializers.CharField(source="reversal_entry.number", read_only=True)
    is_cancelled = serializers.BooleanField(read_only=True)
    cancelled_by_name = serializers.CharField(source="cancelled_by.username", read_only=True)
    created_by_name = serializers.CharField(source="created_by.username", read_only=True)

    class Meta:
        model = VatReturnRefund
        fields = [
            "id",
            "amount",
            "refund_date",
            "treasury_account",
            "treasury_name",
            "treasury_transaction",
            "entry_number",
            "reversal_entry",
            "reversal_number",
            "is_cancelled",
            "cancelled_at",
            "cancelled_by",
            "cancelled_by_name",
            "cancel_reason",
            "note",
            "created_by",
            "created_by_name",
            "created_at",
        ]
        read_only_fields = fields


class VatReturnSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    settlement_number = serializers.CharField(source="settlement_entry.number", read_only=True)
    remaining_amount = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    payment_status = serializers.CharField(read_only=True)
    payments = VatReturnPaymentSerializer(many=True, read_only=True)
    refunds = VatReturnRefundSerializer(many=True, read_only=True)

    class Meta:
        model = VatReturn
        fields = [
            "id",
            "company",
            "period_key",
            "period_start",
            "period_end",
            "status",
            "opening_balance",
            "output_tax",
            "input_tax",
            "other_movements",
            "adjustment",
            "adjustment_reason",
            "net_payable",
            "paid_amount",
            "remaining_amount",
            "payment_status",
            "payments",
            "refunds",
            "settled_at",
            "settlement_entry",
            "settlement_number",
            "offset_reason",
            "offset_settled_at",
            "offset_settled_by",
            "filed_record",
            "submitted_by",
            "submitted_at",
            "code_breakdown_snapshot",
            "late_days",
            "late_penalty",
            "penalty_entry",
            "created_at",
        ]
        read_only_fields = [
            "company",
            "period_key",
            "period_start",
            "period_end",
            "status",
            "opening_balance",
            "output_tax",
            "input_tax",
            "net_payable",
            "paid_amount",
            "settled_at",
            "settlement_entry",
            "offset_reason",
            "offset_settled_at",
            "offset_settled_by",
            "filed_record",
            "submitted_by",
            "submitted_at",
            "code_breakdown_snapshot",
            "late_days",
            "late_penalty",
            "penalty_entry",
            "created_at",
        ]


class WhtSettlementLineSerializer(serializers.ModelSerializer):
    class Meta:
        model = WhtSettlementLine
        fields = ["id", "supplier", "supplier_name", "invoices_count", "base_amount", "wht_amount", "documents"]
        read_only_fields = fields


class WhtSettlementPaymentSerializer(serializers.ModelSerializer):
    treasury_name = serializers.CharField(source="treasury_account.name", read_only=True)
    entry_number = serializers.CharField(source="treasury_transaction.journal_entry.number", read_only=True)
    is_cancelled = serializers.BooleanField(read_only=True)
    cancelled_by_name = serializers.CharField(source="cancelled_by.username", read_only=True)

    class Meta:
        model = WhtSettlementPayment
        fields = [
            "id",
            "amount",
            "payment_date",
            "treasury_account",
            "treasury_name",
            "treasury_transaction",
            "entry_number",
            "note",
            "created_by",
            "created_at",
            "cancelled_at",
            "cancelled_by",
            "cancelled_by_name",
            "cancel_reason",
            "is_cancelled",
        ]
        read_only_fields = fields


class WhtSettlementSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    remaining_amount = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    lines = WhtSettlementLineSerializer(many=True, read_only=True)
    payments = WhtSettlementPaymentSerializer(many=True, read_only=True)

    class Meta:
        model = WhtSettlement
        fields = [
            "id",
            "company",
            "period_key",
            "period_start",
            "period_end",
            "status",
            "total_withheld",
            "paid_amount",
            "remaining_amount",
            "ledger_balance",
            "notes",
            "settled_at",
            "lines",
            "payments",
            "created_by",
            "created_at",
        ]
        read_only_fields = fields


class VatFilingPenaltyPolicySerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    """سياسة غرامة تأخير تقديم الإقرار — ربط حسابات وقيم القانون السارية."""

    expense_account_name = serializers.CharField(source="expense_account.name_ar", read_only=True)
    payable_account_name = serializers.CharField(source="payable_account.name_ar", read_only=True)

    class Meta:
        model = VatFilingPenaltyPolicy
        fields = [
            "id",
            "company",
            "fixed_amount",
            "percent_per_month",
            "expense_account",
            "expense_account_name",
            "payable_account",
            "payable_account_name",
        ]
        read_only_fields = ["company"]


class VatReturnAmendmentSerializer(serializers.ModelSerializer):
    """إقرار معدّل: قراءة كاملة، وكتابة الرقم الصحيح والسبب وحساب الفرق."""

    difference_account_name = serializers.CharField(source="difference_account.name_ar", read_only=True)

    class Meta:
        model = VatReturnAmendment
        fields = [
            "id",
            "original",
            "period_key",
            "reason",
            "declared_net_payable",
            "corrected_net_payable",
            "difference",
            "difference_account",
            "difference_account_name",
            "journal_entry",
            "status",
            "created_by",
            "created_at",
        ]
        read_only_fields = [
            "original",
            "period_key",
            "declared_net_payable",
            "difference",
            "journal_entry",
            "status",
            "created_by",
            "created_at",
        ]
