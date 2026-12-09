from rest_framework import serializers

from core.serializers import CompanyScopedRelatedFieldsMixin

from .models import ChartOfAccount, JournalEntry, JournalLine


class ChartOfAccountSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    def _company(self):
        # عند many=True يمرر DRF QuerySet لا عنصرًا واحدًا، وقراءة
        # .company منه كانت تُسقط الطلب بـ 500. نقرأ الشركة من العنصر
        # إن وُجد، وإلا من الطلب.
        company = getattr(self.instance, "company", None)
        if company is not None:
            return company
        request = self.context.get("request")
        user = getattr(request, "user", None)
        if user is not None and getattr(user, "is_superuser", False):
            params = getattr(request, "query_params", None) or {}
            data = getattr(request, "data", None) or {}
            cid = params.get("company") or data.get("company")
            if cid:
                from core.models import Company

                return Company.objects.filter(pk=cid).first()
        return getattr(user, "company", None)

    def validate(self, attrs):
        attrs = super().validate(attrs)
        if self.instance is not None and self.instance.journal_lines.exists():
            code = attrs.get("code", self.instance.code)
            kind = attrs.get("kind", self.instance.kind)
            if code != self.instance.code or kind != self.instance.kind:
                raise serializers.ValidationError("لا يمكن تغيير كود أو نوع حساب عليه قيود مرحّلة.")
        return attrs

    def validate_parent(self, value):
        company = self._company()
        if value is not None and company is not None and value.company_id != company.pk:
            raise serializers.ValidationError("الحساب الأب من شركة أخرى.")
        return value

    class Meta:
        model = ChartOfAccount
        fields = ["id", "company", "code", "name_ar", "name_en", "kind", "parent", "is_active"]
        read_only_fields = ["company"]


class JournalLineSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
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


class JournalEntrySerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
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


class JournalLineInputSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    account = serializers.IntegerField()
    debit = serializers.DecimalField(max_digits=15, decimal_places=2, default=0)
    credit = serializers.DecimalField(max_digits=15, decimal_places=2, default=0)
    description = serializers.CharField(required=False, allow_blank=True, default="")
    # مركز التكلفة اختياري — يُعرض في نموذج القيد اليدوي لخطوط المصروفات.
    cost_center = serializers.IntegerField(required=False, allow_null=True, default=None)


class JournalCreateSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    company = serializers.IntegerField()
    entry_date = serializers.DateField()
    description = serializers.CharField(required=False, allow_blank=True, default="")
    # لا source_type/source_id من العميل: القيد اليدوي لا ينتحل
    # مصدرًا نظاميًا (closing/revaluation/...) فيتجاوز قفل الإقرار
    # أو يُستبعد من قائمة الدخل (CF-01).
    lines = JournalLineInputSerializer(many=True)
