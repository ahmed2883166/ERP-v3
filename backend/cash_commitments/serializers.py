"""مسلسلات الالتزامات النقدية المجدولة."""

from decimal import Decimal

from rest_framework import serializers

from accounting.models import ChartOfAccount
from core.models import Currency
from core.serializers import CompanyScopedRelatedFieldsMixin
from treasury.models import TreasuryAccount

from .models import CashCommitment, CashCommitmentPayment


class CashCommitmentPaymentSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    treasury_account_name = serializers.CharField(source="treasury_account.name", read_only=True)

    class Meta:
        model = CashCommitmentPayment
        fields = [
            "id",
            "commitment",
            "company",
            "treasury_account",
            "treasury_account_name",
            "amount",
            "exchange_rate",
            "amount_base",
            "payment_date",
            "transaction",
            "reversal_transaction",
            "status",
            "created_at",
        ]
        read_only_fields = ["company", "amount_base", "transaction", "reversal_transaction", "status", "created_at"]


class CashCommitmentSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    currency_code = serializers.CharField(source="currency.code", read_only=True)
    payable_account_code = serializers.CharField(source="payable_account.code", read_only=True)
    payable_account_name = serializers.CharField(source="payable_account.name_ar", read_only=True)
    amount_base = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    paid_amount = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    paid_base = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    remaining_amount = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    remaining_base = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    payments = CashCommitmentPaymentSerializer(many=True, read_only=True)

    class Meta:
        model = CashCommitment
        fields = [
            "id",
            "company",
            "type",
            "title",
            "description",
            "amount",
            "currency",
            "currency_code",
            "exchange_rate",
            "due_date",
            "payable_account",
            "payable_account_code",
            "payable_account_name",
            "status",
            "amount_base",
            "paid_amount",
            "paid_base",
            "remaining_amount",
            "remaining_base",
            "payments",
            "created_at",
        ]
        read_only_fields = ["company", "status", "created_at"]


class CashCommitmentCreateSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """إنشاء التزام نقدي مجدول: الحمولة تُفحص كمسلسل قبل الخدمة.

    كان الـView يقرأ `request.data` مباشرة: مبلغ نصي أو صفري يصل إلى الخدمة،
    وحقل مجهول يمرّ صامتًا، والعملة والحساب المستحق بلا تضييق على شركة الطلب
    (التضييق هنا من CompanyScopedRelatedFieldsMixin).
    """

    company = serializers.PrimaryKeyRelatedField(read_only=True)
    type = serializers.ChoiceField(
        choices=CashCommitment.Type.choices, required=False, default=CashCommitment.Type.OTHER
    )
    title = serializers.CharField(max_length=500)
    description = serializers.CharField(required=False, allow_blank=True, default="")
    amount = serializers.DecimalField(max_digits=18, decimal_places=2, min_value=Decimal("0.01"))
    currency = serializers.PrimaryKeyRelatedField(queryset=Currency.objects.all())
    # سعر الصرف بمنزلتين عشريتين لأن خدمة الالتزامات ترفض أكثر منهما
    # («المبلغ بمنزلتين عشريتين على الأكبر»)؛ ست منازل كانت تُقنِّي القيمة
    # إلى 50.000000 فيرفضها `_money` بعد أن كان النص الخام يمرّ سليمًا.
    exchange_rate = serializers.DecimalField(
        max_digits=18, decimal_places=2, required=False, allow_null=True, min_value=Decimal("0.01")
    )
    due_date = serializers.DateField()
    payable_account = serializers.PrimaryKeyRelatedField(queryset=ChartOfAccount.objects.all())


class CashCommitmentPaySerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """دفعة على التزام نقدي — المبلغ موجب وحساب الخزينة من شركة الطلب."""

    company = serializers.PrimaryKeyRelatedField(read_only=True)
    amount = serializers.DecimalField(max_digits=18, decimal_places=2, min_value=Decimal("0.01"))
    treasury_account = serializers.PrimaryKeyRelatedField(queryset=TreasuryAccount.objects.all())
    payment_date = serializers.DateField(required=False, allow_null=True)
    # سعر الصرف بمنزلتين عشريتين لأن خدمة الالتزامات ترفض أكثر منهما
    # («المبلغ بمنزلتين عشريتين على الأكبر»)؛ ست منازل كانت تُقنِّي القيمة
    # إلى 50.000000 فيرفضها `_money` بعد أن كان النص الخام يمرّ سليمًا.
    exchange_rate = serializers.DecimalField(
        max_digits=18, decimal_places=2, required=False, allow_null=True, min_value=Decimal("0.01")
    )


class CashCommitmentCancelSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """إلغاء التزام قائم — سبب اختياري بطول محدود.

    يرث المزيج لرفض الحقول المجهولة: مسلسل DRF العادي يتجاهلها بصمت.
    """

    reason = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")
