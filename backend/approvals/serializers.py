from rest_framework import serializers

from core.serializers import CompanyScopedRelatedFieldsMixin

from .models import DiscountApprovalPolicy, FinancialApprovalRequest


class DiscountApprovalPolicySerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    class Meta:
        model = DiscountApprovalPolicy
        fields = [
            "id",
            "company",
            "sales_max_discount_pct",
            "sales_max_discount_amount",
            "purchase_max_discount_pct",
            "purchase_max_discount_amount",
            "order_max_discount_pct",
            "order_max_discount_amount",
            "payment_max_discount_pct",
            "payment_max_discount_amount",
            "sales_manager_discount_pct",
            "sales_manager_discount_amount",
            "line_max_discount_pct",
            "approval_validity_mode",
            "approval_validity_hours",
            "is_active",
            "updated_at",
            "created_at",
        ]
        read_only_fields = ["company", "updated_at", "created_at"]

    def validate(self, attrs):
        def current(field):
            if field in attrs:
                return attrs.get(field)
            return getattr(self.instance, field, None) if self.instance is not None else None

        for field in (
            "sales_max_discount_pct",
            "purchase_max_discount_pct",
            "order_max_discount_pct",
            "payment_max_discount_pct",
        ):
            value = attrs.get(field)
            if value is not None and (value < 0 or value > 100):
                raise serializers.ValidationError({field: "حد النسبة بين 0 و 100."})
        for field in (
            "sales_max_discount_amount",
            "purchase_max_discount_amount",
            "order_max_discount_amount",
            "payment_max_discount_amount",
        ):
            value = attrs.get(field)
            if value is not None and value < 0:
                raise serializers.ValidationError({field: "حد المبلغ لا يمكن أن يكون سالبًا."})
        # حدود فاتورة/أمر الشراء ودفعة المورّد كانت «ميتة»: المستندات دي
        # مالهاش حقل خصم في النظام، فالمقياس يرجع صفرًا دايمًا والحد ما
        # بيحظرش حاجة (بند ٨٦). نرفض ضبط حد إيجابي عليها بدل ما نسلّم
        # المستخدم مفتاحًا بلا أثر؛ صفر أو فراغ = بلا حد.
        dead_caps = {
            "purchase_max_discount_pct": "فاتورة الشراء",
            "purchase_max_discount_amount": "فاتورة الشراء",
            "order_max_discount_pct": "أمر الشراء",
            "order_max_discount_amount": "أمر الشراء",
            "payment_max_discount_pct": "دفعة المورّد",
            "payment_max_discount_amount": "دفعة المورّد",
        }
        dead_errors = {}
        for field, label in dead_caps.items():
            value = attrs.get(field)
            if value is not None and value > 0:
                dead_errors[field] = f"{label} بلا حقل خصم في النظام — حد الخصم عليها لن يعمل أبدًا؛ اتركه صفرًا."
        if dead_errors:
            raise serializers.ValidationError(dead_errors)
        # حد السطر بين 0 و100.
        line_cap = attrs.get("line_max_discount_pct")
        if line_cap is not None and (line_cap < 0 or line_cap > 100):
            raise serializers.ValidationError({"line_max_discount_pct": "حد نسبة خصم السطر بين 0 و 100."})
        # طبقة المدير لا تكون أدنى من حد الاعتماد العادي: وإلا صار الخصم
        # فوق حد المدير داخل الحد العادي أصلًا، والطبقة الثانية بلا معنى.
        for manager_field, cap_field, label in (
            ("sales_manager_discount_pct", "sales_max_discount_pct", "نسبة"),
            ("sales_manager_discount_amount", "sales_max_discount_amount", "مبلغ"),
        ):
            manager_value = attrs.get(manager_field)
            cap_value = current(cap_field)
            if manager_value is not None and cap_value is not None and manager_value < cap_value:
                raise serializers.ValidationError(
                    {manager_field: f"حد المدير ({label}) لا يكون أقل من حد الاعتماد العادي {cap_value}."}
                )
        # صلاحية الاعتماد: «عدد ساعات» تحتاج عددًا بين 1 و168.
        mode = attrs.get("approval_validity_mode", current("approval_validity_mode"))
        hours = attrs.get("approval_validity_hours", current("approval_validity_hours"))
        if mode == DiscountApprovalPolicy.ValidityMode.HOURS:
            if hours in (None, 0):
                raise serializers.ValidationError(
                    {"approval_validity_hours": "اختر عدد ساعات صلاحية الاعتماد (1 إلى 168)."}
                )
            if hours < 1 or hours > 168:
                raise serializers.ValidationError({"approval_validity_hours": "عدد ساعات الصلاحية بين 1 و 168."})
        return attrs


class FinancialApprovalRequestSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    requested_by_name = serializers.SerializerMethodField()
    approved_by_name = serializers.SerializerMethodField()
    # انتهاء الصلاحية يُحسب عند القراءة: الاعتماد المنتهي يظهر «منتهي»
    # بلا حاجة لمهمة دورية تغيّر حالته.
    is_expired = serializers.BooleanField(read_only=True)

    class Meta:
        model = FinancialApprovalRequest
        fields = [
            "id",
            "company",
            "doc_type",
            "document_id",
            "document_number",
            "requested_amount",
            "discount_pct",
            "discount_amount",
            "reason",
            "snapshot",
            "status",
            "rejection_reason",
            "requested_by",
            "requested_by_name",
            "approved_by",
            "approved_by_name",
            "approved_at",
            "valid_until",
            "is_expired",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "company",
            "document_number",
            "discount_pct",
            "discount_amount",
            "snapshot",
            "status",
            "rejection_reason",
            "requested_by",
            "requested_by_name",
            "approved_by",
            "approved_by_name",
            "approved_at",
            "valid_until",
            "is_expired",
            "created_at",
            "updated_at",
        ]

    def validate_requested_amount(self, value):
        # نفس شرط الإنشاء في services.create_approval_request — يغطي
        # تعديل المسودة (PATCH/PUT) الذي يمر بالسيريالايزر.
        if value is not None and value < 0:
            raise serializers.ValidationError("المبلغ المطلوب لا يمكن أن يكون سالبًا.")
        return value

    def _name(self, user):
        if user is None:
            return None
        name = (user.get_full_name() or "").strip()
        return name or user.username

    def get_requested_by_name(self, obj):
        return self._name(obj.requested_by)

    def get_approved_by_name(self, obj):
        return self._name(obj.approved_by)
