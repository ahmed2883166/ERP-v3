"""مسلسلات العهد."""

from decimal import Decimal

from rest_framework import serializers

from accounting.models import ChartOfAccount
from cost_centers.models import CostCenter
from core.serializers import BlankableDateField, CompanyScopedRelatedFieldsMixin
from hr.models import Employee
from treasury.models import TreasuryAccount

from .models import Custody, CustodySettlement, CustodySettlementLine
from .services import CUSTODY_ROOT, employee_payable_outstanding


class CustodySettlementLineSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    expense_account_code = serializers.CharField(source="expense_account.code", read_only=True)
    expense_account_name = serializers.CharField(source="expense_account.name_ar", read_only=True)

    class Meta:
        model = CustodySettlementLine
        fields = [
            "id",
            "expense_account",
            "expense_account_code",
            "expense_account_name",
            "amount",
            "cost_center",
            "receipt_ref",
        ]


class CustodySettlementSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    lines = CustodySettlementLineSerializer(many=True, read_only=True)
    total_expenses = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    # M-041: مستحق الموظف على هذه التسوية وما سُدّد منه — به يُعرف المتبقي
    # لكل موظف بلا قيد يدوي على 2200.
    payable_paid = serializers.SerializerMethodField()
    payable_outstanding = serializers.SerializerMethodField()

    def get_payable_paid(self, obj):
        return str(Decimal(str(obj.payable_amount)) - employee_payable_outstanding(obj))

    def get_payable_outstanding(self, obj):
        return str(employee_payable_outstanding(obj))

    class Meta:
        model = CustodySettlement
        fields = [
            "id",
            "custody",
            "company",
            "settlement_date",
            "covered_expense",
            "payable_amount",
            "returned_amount",
            "shortage_amount",
            "shortage_reason",
            "treasury_account",
            "expense_journal",
            "return_transaction",
            "reversal_transaction",
            "status",
            "lines",
            "total_expenses",
            "payable_paid",
            "payable_outstanding",
            "created_at",
        ]
        read_only_fields = [
            "company",
            "covered_expense",
            "payable_amount",
            "expense_journal",
            "return_transaction",
            "reversal_transaction",
            "status",
            "created_at",
        ]


class CustodySerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    employee_name = serializers.CharField(source="employee.full_name_ar", read_only=True)
    treasury_account_name = serializers.CharField(source="treasury_account.name", read_only=True)
    remaining_balance = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    covered_amount = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    payable_to_employee = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    settlements = CustodySettlementSerializer(many=True, read_only=True)
    ledger_account_code = serializers.SerializerMethodField()
    ledger_account_name = serializers.SerializerMethodField()

    class Meta:
        model = Custody
        fields = [
            "id",
            "company",
            "employee",
            "employee_name",
            "amount",
            "purpose",
            "issue_date",
            "treasury_account",
            "treasury_account_name",
            "ledger_account",
            "ledger_account_code",
            "ledger_account_name",
            "status",
            "issue_transaction",
            "issue_journal",
            "reversal_transaction",
            "reversal_journal",
            "remaining_balance",
            "covered_amount",
            "payable_to_employee",
            "settlements",
            "created_at",
        ]
        read_only_fields = [
            "company",
            "status",
            "issue_transaction",
            "issue_journal",
            "reversal_transaction",
            "reversal_journal",
            "created_at",
        ]

    def get_ledger_account_code(self, obj):
        return obj.ledger_account.code if obj.ledger_account_id else CUSTODY_ROOT

    def get_ledger_account_name(self, obj):
        return obj.ledger_account.name_ar if obj.ledger_account_id else "عهد الموظفين"


class CustodyCreateSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """صرف عهدة: الحمولة تُفحص كمسلسل قبل الخدمة (مبلغ موجب، موظف وخزينة من شركة الطلب)."""

    company = serializers.PrimaryKeyRelatedField(read_only=True)
    employee = serializers.PrimaryKeyRelatedField(queryset=Employee.objects.all())
    treasury_account = serializers.PrimaryKeyRelatedField(queryset=TreasuryAccount.objects.all())
    amount = serializers.DecimalField(max_digits=18, decimal_places=2, min_value=Decimal("0.01"))
    purpose = serializers.CharField(max_length=500)
    issue_date = serializers.DateField()
    ledger_account = serializers.PrimaryKeyRelatedField(
        queryset=ChartOfAccount.objects.all(), required=False, allow_null=True
    )


class CustodySettlementLineInputSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    expense_account = serializers.PrimaryKeyRelatedField(queryset=ChartOfAccount.objects.all())
    amount = serializers.DecimalField(max_digits=18, decimal_places=2, min_value=Decimal("0.01"))
    receipt_ref = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    # بُعد تحليلي اختياري (16 ديسمبر): يُمرَّر لقيد المصروف. مقيّد بشركة الطلب
    # بالميكسن، ويُفحص مرة أخرى في الخدمة.
    cost_center = serializers.PrimaryKeyRelatedField(queryset=CostCenter.objects.all(), required=False, allow_null=True)
    # لا حقل «ملاحظة» هنا: الموديل بلا عمود لها، وقبولها صامتًا يعني كتابة
    # المستخدم تضيع وهو يظنها محفوظة. الشاشة أُزيل منها الحقل، وأي عميل
    # يرسله يُرفض بحقل مجهول بدل أن يفقده بصمت — ولهذا يرث هذا المسلسل
    # CompanyScopedRelatedFieldsMixin: مسلسل DRF العادي يتجاهل الحقول
    # المجهولة بصمت، فيمرّ «note» بلا رفض. المزيج يرفضها ويضيّق حساب
    # المصروف على شركة الطلب.


class CustodySettleSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """تسوية عهدة: سطور مصروفات موثقة و/أو مرتجع نقدي إلى الخزينة."""

    company = serializers.PrimaryKeyRelatedField(read_only=True)
    lines = CustodySettlementLineInputSerializer(many=True, required=False, default=list)
    # نص لأن الشاشة ترسل "" حين لا مرتجع؛ يُحوَّل إلى رقم في validate.
    returned_amount = serializers.CharField(required=False, allow_blank=True, default="")
    # العجز المحمّل على الموظف على حساب عجز العهدة (1155) — يحتاج سببًا مكتوبًا.
    shortage_amount = serializers.CharField(required=False, allow_blank=True, default="")
    shortage_reason = serializers.CharField(required=False, allow_blank=True, default="", max_length=255)
    treasury_account = serializers.PrimaryKeyRelatedField(
        queryset=TreasuryAccount.objects.all(), required=False, allow_null=True
    )
    settlement_date = serializers.DateField(required=False, allow_null=True)

    def validate_returned_amount(self, value):
        text = (value or "").strip()
        if not text:
            return None
        try:
            amount = Decimal(text)
        except Exception:
            raise serializers.ValidationError("المرتجع النقدي غير صحيح.") from None
        if amount < 0:
            raise serializers.ValidationError("المرتجع النقدي لا يكون سالبًا.")
        return amount

    def validate_shortage_amount(self, value):
        text = (value or "").strip()
        if not text:
            return None
        try:
            amount = Decimal(text)
        except Exception:
            raise serializers.ValidationError("مبلغ العجز غير صحيح.") from None
        if amount < 0:
            raise serializers.ValidationError("مبلغ العجز لا يكون سالبًا.")
        return amount

    def validate(self, attrs):
        returned = attrs.get("returned_amount")
        shortage = attrs.get("shortage_amount")
        reason = (attrs.get("shortage_reason") or "").strip()
        if returned and attrs.get("treasury_account") is None:
            raise serializers.ValidationError({"treasury_account": "المرتجع النقدي يحتاج حساب خزينة."})
        if shortage and not reason:
            raise serializers.ValidationError(
                {"shortage_reason": "سبب العجز مطلوب — العجز يُحمَّل على الموظف ذمةً مدينة على حساب عجز العهدة (1155)."}
            )
        if reason and not shortage:
            raise serializers.ValidationError({"shortage_amount": "سبب العجز مذكور بلا مبلغ عجز."})
        if not attrs.get("lines") and not returned and not shortage:
            raise serializers.ValidationError({"lines": "أضف سطر مصروف واحدًا على الأقل أو مرتجعًا نقديًا أو عجزًا محمّلًا."})
        return attrs


class CustodyReversalDateSerializer(serializers.Serializer):
    """تاريخ عكس اختياري (وإلا تاريخ اليوم) — يقبل "" كما ترسله الشاشة."""

    reversal_date = BlankableDateField()


class CustodyPayablePaymentSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """سداد مستحق الموظف من زيادة مصروفات العهدة (مدين 2200 / دائن الخزينة)."""

    company = serializers.PrimaryKeyRelatedField(read_only=True)
    treasury_account = serializers.PrimaryKeyRelatedField(queryset=TreasuryAccount.objects.all())
    amount = serializers.CharField(required=False, allow_blank=True, default="")
    payment_date = serializers.DateField(required=False, allow_null=True)

    def validate_amount(self, value):
        text = (value or "").strip()
        if not text:
            return None
        try:
            amount = Decimal(text)
        except Exception:
            raise serializers.ValidationError("مبلغ السداد غير صحيح.") from None
        if amount <= 0:
            raise serializers.ValidationError("مبلغ السداد يجب أن يكون أكبر من صفر.")
        return amount
