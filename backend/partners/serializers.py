from decimal import Decimal

from rest_framework import serializers

from core.serializers import CompanyScopedRelatedFieldsMixin

from .models import Customer, PaymentTerm, Supplier


class PaymentTermSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    class Meta:
        model = PaymentTerm
        fields = ["id", "company", "name", "days", "is_default", "created_at"]
        read_only_fields = ["company", "created_at"]


class _PaymentTermCompanyMixin:
    """شرط السداد يجب أن يكون تابعًا لشركة الشريك نفسها."""

    def validate_payment_term(self, term):
        if term is None:
            return term
        company = None
        if self.instance is not None:
            company = self.instance.company
        else:
            request = self.context.get("request")
            if request is not None:
                from core.permissions import company_from_request

                company = company_from_request(request)
        if company is not None and term.company_id != company.pk:
            raise serializers.ValidationError("شرط السداد تابع لشركة أخرى.")
        return term


class CustomerSerializer(_PaymentTermCompanyMixin, CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    # المستحق الحالي + حالة حد الائتمان — للعرض في قوائم العملاء
    # (حساب لكل عميل؛ القوائم قصيرة عادةً).
    outstanding = serializers.SerializerMethodField()
    credit_status = serializers.SerializerMethodField()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # الرصيد الافتتاحي يُضبط عند الإنشاء فقط؛ تعديله لاحقًا عبر
        # إجراء «تعديل الرصيد الافتتاحي» بقيد فرق (انظر views.py)،
        # وإلا انفصل دفتر العميل عن الأستاذ العام (1100).
        if self.instance is not None:
            self.fields["opening_balance"].read_only = True

    class Meta:
        model = Customer
        fields = [
            "id",
            "company",
            "name",
            "phone",
            "email",
            "address",
            "tax_number",
            "credit_limit",
            "opening_balance",
            "is_active",
            "discount_percent",
            "discount_fixed",
            "payment_term",
            "outstanding",
            "credit_status",
            "created_at",
        ]
        read_only_fields = ["company", "created_at", "outstanding", "credit_status"]

    def get_outstanding(self, obj):
        from retail.services import customer_outstanding

        return str(customer_outstanding(obj.company, obj))

    def get_credit_status(self, obj):
        """ok / near (≥90% من الحد) / over (تجاوز الحد) — بلا حد = ok."""
        from retail.services import customer_outstanding

        limit = obj.credit_limit or Decimal("0")
        if limit <= 0:
            return "ok"
        outstanding = customer_outstanding(obj.company, obj)
        if outstanding >= limit:
            return "over"
        if outstanding >= limit * Decimal("0.90"):
            return "near"
        return "ok"


class SupplierSerializer(_PaymentTermCompanyMixin, CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # الرصيد الافتتاحي يُضبط عند الإنشاء فقط؛ تعديله لاحقًا عبر
        # إجراء «تعديل الرصيد الافتتاحي» بقيد فرق (انظر views.py)،
        # وإلا انفصل دفتر المورّد عن الأستاذ العام (2000).
        if self.instance is not None:
            self.fields["opening_balance"].read_only = True

    class Meta:
        model = Supplier
        fields = [
            "id",
            "company",
            "name",
            "phone",
            "email",
            "address",
            "tax_number",
            "opening_balance",
            "payment_term",
            "is_active",
            "created_at",
        ]
        read_only_fields = ["company", "created_at"]
