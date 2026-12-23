"""مسلسلات المصروفات المستحقة والمقدمة."""

from decimal import Decimal

from rest_framework import serializers

from accounting.models import ChartOfAccount
from core.models import Currency
from cost_centers.models import CostCenter
from core.serializers import BlankableDateField, CompanyScopedRelatedFieldsMixin
from partners.models import Supplier
from treasury.models import TreasuryAccount

from .models import Accrual, AccrualInstallment, AccrualPayment, Amortization, Prepayment
from .services import ACCRUED_EXPENSE_ROOT, PREPAID_ROOT


class AccrualPaymentSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    class Meta:
        model = AccrualPayment
        fields = [
            "id",
            "accrual",
            "company",
            "treasury_account",
            "amount",
            "payment_date",
            "transaction",
            "reversal_transaction",
            "status",
            "created_at",
        ]
        read_only_fields = [
            "company",
            "transaction",
            "reversal_transaction",
            "status",
            "created_at",
        ]


class AccrualInstallmentSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    paid_amount = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    remaining_balance = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    status = serializers.CharField(read_only=True)

    class Meta:
        model = AccrualInstallment
        fields = [
            "id",
            "accrual",
            "company",
            "sequence",
            "due_date",
            "amount",
            "paid_amount",
            "remaining_balance",
            "status",
            "created_at",
        ]
        read_only_fields = fields


class AccrualSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    expense_account_code = serializers.CharField(source="expense_account.code", read_only=True)
    expense_account_name = serializers.CharField(source="expense_account.name_ar", read_only=True)
    ledger_account_code = serializers.SerializerMethodField()
    ledger_account_name = serializers.SerializerMethodField()
    paid_amount = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    remaining_balance = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    payments = AccrualPaymentSerializer(many=True, read_only=True)
    installments = AccrualInstallmentSerializer(many=True, read_only=True)

    class Meta:
        model = Accrual
        fields = [
            "id",
            "company",
            "branch",
            "description",
            "expense_account",
            "cost_center",
            "expense_account_code",
            "expense_account_name",
            "ledger_account",
            "ledger_account_code",
            "ledger_account_name",
            "amount",
            "due_date",
            "record_date",
            "status",
            "record_journal",
            "paid_amount",
            "remaining_balance",
            "payments",
            "installments",
            "created_at",
        ]
        read_only_fields = ["company", "branch", "status", "record_journal", "created_at"]

    def get_ledger_account_code(self, obj):
        # فارغ = السجل القديم على جذر الشجرة 2120.
        return obj.ledger_account.code if obj.ledger_account_id else ACCRUED_EXPENSE_ROOT

    def get_ledger_account_name(self, obj):
        return obj.ledger_account.name_ar if obj.ledger_account_id else "مصروفات مستحقة"


class AmortizationSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    class Meta:
        model = Amortization
        fields = [
            "id",
            "prepayment",
            "company",
            "year",
            "month",
            "amount",
            "period_date",
            "journal_entry",
            "status",
            "created_at",
        ]
        read_only_fields = ["company", "journal_entry", "status", "created_at"]


class PrepaymentSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    expense_account_code = serializers.CharField(source="expense_account.code", read_only=True)
    expense_account_name = serializers.CharField(source="expense_account.name_ar", read_only=True)
    monthly_amount = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    first_amount = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    amortized_amount = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    remaining_balance = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    months_amortized = serializers.IntegerField(read_only=True)
    amortizations = AmortizationSerializer(many=True, read_only=True)
    ledger_account_code = serializers.SerializerMethodField()
    ledger_account_name = serializers.SerializerMethodField()
    supplier_name = serializers.CharField(source="supplier.name", read_only=True, default=None)
    # الصفوف القديمة (قبل الهجرة) بلا عملة: تُعرض بعملة الشركة بدل حقل فاضٍ.
    currency_code = serializers.SerializerMethodField()

    class Meta:
        model = Prepayment
        fields = [
            "id",
            "company",
            "branch",
            "description",
            "expense_account",
            "expense_account_code",
            "expense_account_name",
            "ledger_account",
            "ledger_account_code",
            "ledger_account_name",
            "total_amount",
            "tax_amount",
            "tax_account",
            "cost_center",
            "months",
            "start_month",
            "proration_start_date",
            "record_date",
            "treasury_account",
            "supplier",
            "supplier_name",
            "currency",
            "currency_code",
            "record_transaction",
            "status",
            "monthly_amount",
            "first_amount",
            "amortized_amount",
            "remaining_balance",
            "months_amortized",
            "amortizations",
            "created_at",
        ]
        read_only_fields = ["company", "branch", "status", "record_transaction", "created_at"]

    def get_ledger_account_code(self, obj):
        return obj.ledger_account.code if obj.ledger_account_id else PREPAID_ROOT

    def get_currency_code(self, obj):
        # الصفوف القديمة (قبل الهجرة) بلا عملة: تُعرض بعملة الشركة.
        if obj.currency_id:
            return obj.currency.code
        return obj.company.currency.code if obj.company_id else None

    def get_ledger_account_name(self, obj):
        return obj.ledger_account.name_ar if obj.ledger_account_id else "مصروفات مدفوعة مقدمًا"


class AccrualCreateSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """تسجيل مصروف مستحق: الحمولة تُفحص كمسلسل قبل الخدمة.

    كان الـView يقرأ `request.data` مباشرة: مبلغ نصي أو سالب يصل إلى الخدمة،
    وحساب المصروف يُقرأ بـget بلا تضييق على الشركة، والحقول المجهولة تُسقَط
    بصمت. الفرع إلزامي ويُحسب من الطلب في الـView.
    """

    company = serializers.PrimaryKeyRelatedField(read_only=True)
    expense_account = serializers.PrimaryKeyRelatedField(queryset=ChartOfAccount.objects.all())
    ledger_account = serializers.PrimaryKeyRelatedField(
        queryset=ChartOfAccount.objects.all(), required=False, allow_null=True
    )
    amount = serializers.DecimalField(max_digits=18, decimal_places=2, min_value=Decimal("0.01"))
    # بُعد تحليلي اختياري (16 ديسمبر): يُمرَّر لقيد المصروف. الشركة تُقيَّد
    # بالميكسن (CompanyScopedRelatedFieldsMixin).
    cost_center = serializers.PrimaryKeyRelatedField(queryset=CostCenter.objects.all(), required=False, allow_null=True)
    description = serializers.CharField(required=False, allow_blank=True, allow_null=True, default="", max_length=1000)
    due_date = BlankableDateField()
    record_date = BlankableDateField()
    # مفتاح من الواجهة يمنع التسجيل المكرر (ضغطتان أو إعادة إرسال).
    idempotency_key = serializers.CharField(required=False, allow_blank=True, allow_null=True, max_length=64)

    def validate(self, attrs):
        if attrs.get("due_date") is None:
            raise serializers.ValidationError({"due_date": "تاريخ الاستحقاق مطلوب."})
        return attrs


class AccrualPaySerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """دفعة على استحقاق: مبلغ موجب وحساب خزينة من شركة الطلب."""

    company = serializers.PrimaryKeyRelatedField(read_only=True)
    treasury_account = serializers.PrimaryKeyRelatedField(queryset=TreasuryAccount.objects.all())
    amount = serializers.DecimalField(max_digits=18, decimal_places=2, min_value=Decimal("0.01"))
    payment_date = BlankableDateField()
    idempotency_key = serializers.CharField(required=False, allow_blank=True, allow_null=True, max_length=64)


class AccrualReverseSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """عكس استحقاق أو قسط: تاريخ العكس اختياري (وإلا تاريخ اليوم)."""

    reversal_date = BlankableDateField()
    # الشاشات القديمة ترسل entry_date؛ يُقبل كبديل صريح لا كحقل مجهول.
    entry_date = BlankableDateField()


class AccrualInstallmentInputSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """قسط واحد في جدول أقساط الاستحقاق."""

    due_date = serializers.DateField()
    amount = serializers.DecimalField(max_digits=18, decimal_places=2, min_value=Decimal("0.01"))


class AccrualInstallmentsSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """ضبط جدول أقساط استحقاق — مجموعه يساوي مبلغ الاستحقاق (قاعدة الخدمة)."""

    installments = AccrualInstallmentInputSerializer(many=True)

    def validate_installments(self, value):
        if not value:
            raise serializers.ValidationError("أدخل قسطًا واحدًا على الأقل.")
        return value


class PrepaymentCreateSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """تسجيل مصروف مقدم: المبلغ والمدة والشهر الأول وحسابا المصروف والخزينة."""

    company = serializers.PrimaryKeyRelatedField(read_only=True)
    expense_account = serializers.PrimaryKeyRelatedField(queryset=ChartOfAccount.objects.all())
    ledger_account = serializers.PrimaryKeyRelatedField(
        queryset=ChartOfAccount.objects.all(), required=False, allow_null=True
    )
    treasury_account = serializers.PrimaryKeyRelatedField(queryset=TreasuryAccount.objects.all())
    # المورّد والعملة اختياريان: بلا عملة = عملة الشركة.
    supplier = serializers.PrimaryKeyRelatedField(queryset=Supplier.objects.all(), required=False, allow_null=True)
    currency = serializers.PrimaryKeyRelatedField(queryset=Currency.objects.all(), required=False, allow_null=True)
    # مركز التكلفة (M-007): بُعد تحليلي على سطر المصروف في الاستهلاك والشطب.
    cost_center = serializers.PrimaryKeyRelatedField(queryset=CostCenter.objects.all(), required=False, allow_null=True)
    # ضريبة المدخلات المدفوعة مع المقدم: تُقيَّد على حساب الضريبة لا على 1300.
    tax_amount = serializers.DecimalField(
        max_digits=15, decimal_places=2, min_value=Decimal("0"), required=False, default=Decimal("0")
    )
    tax_account = serializers.PrimaryKeyRelatedField(
        queryset=ChartOfAccount.objects.all(), required=False, allow_null=True
    )
    # العمود decimal(15,2): max_digits=18 كان يمرّر مبالغ تتجاوز سعة العمود
    # فتصل لقاعدة البيانات وتخرج 500 بدل رسالة تحقق.
    total_amount = serializers.DecimalField(
        max_digits=15, decimal_places=2, min_value=Decimal("0.01"), max_value=Decimal("9999999999999.99")
    )
    months = serializers.IntegerField(min_value=1, max_value=120)
    # مفتاح يمنع التسجيل المكرر عند ضغط الزر مرتين أو إعادة الطلب: نفس
    # المفتاح يعيد السجل القائم بدل مصروف مقدم ثانٍ وحركة خزينة ثانية.
    idempotency_key = serializers.CharField(required=False, allow_blank=True, allow_null=True, max_length=64)
    start_month = serializers.DateField()
    proration_start_date = serializers.DateField(required=False, allow_null=True)
    description = serializers.CharField(required=False, allow_blank=True, allow_null=True, default="", max_length=1000)
    record_date = BlankableDateField()


class PrepaymentTerminateSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """إنهاء مبكر لمقدم: تاريخ الإنهاء + ما ردّه المورّد (اختياري) + شطب المتبقي."""

    termination_date = serializers.DateField()
    refund_amount = serializers.DecimalField(
        max_digits=15, decimal_places=2, min_value=Decimal("0"), required=False, default=Decimal("0")
    )
    treasury_account = serializers.PrimaryKeyRelatedField(
        queryset=TreasuryAccount.objects.all(), required=False, allow_null=True
    )
    write_off = serializers.BooleanField(required=False, default=True)
    reason = serializers.CharField(required=False, allow_blank=True, allow_null=True, default="", max_length=500)


class AmortizeMonthSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """شهر الاستهلاك: سنة وشهر صحيحان (1-12)."""

    year = serializers.IntegerField(min_value=2000, max_value=2200)
    month = serializers.IntegerField(min_value=1, max_value=12)
