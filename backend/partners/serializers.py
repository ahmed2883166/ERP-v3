from decimal import Decimal

from django.db import transaction
from rest_framework import serializers

from core.serializers import CompanyScopedRelatedFieldsMixin

from .models import Customer, PaymentTerm, Supplier


class PaymentTermSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    """شرط سداد — تعيين «الافتراضي» يلغي القديم داخل معاملة مقفولة.

    القيد الفريد (شركة، افتراضي) كان يرمي IntegrityError 500 عند إنشاء
    شرط افتراضي ثانٍ بدل أن يلغي الأول.
    """

    class Meta:
        model = PaymentTerm
        fields = ["id", "company", "name", "days", "is_default", "created_at"]
        read_only_fields = ["company", "created_at"]
        # 100 سنة سقف عملي: قيمة ضخمة كانت تُفجّر due_date_for بـOverflowError.
        extra_kwargs = {"days": {"max_value": 36500}}

    def create(self, validated_data):
        return self._save(validated_data, None, validated_data.get("company"))

    def update(self, instance, validated_data):
        return self._save(validated_data, instance, instance.company)

    def _save(self, validated_data, instance, company):
        if not validated_data.get("is_default") or company is None:
            return super().update(instance, validated_data) if instance is not None else super().create(validated_data)
        with transaction.atomic():
            list(PaymentTerm.objects.select_for_update().filter(company=company).values_list("pk", flat=True))
            PaymentTerm.objects.filter(company=company, is_default=True).exclude(
                pk=getattr(instance, "pk", None)
            ).update(is_default=False)
            if instance is not None:
                return super().update(instance, validated_data)
            return super().create(validated_data)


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


class _OpeningBalanceEchoMixin:
    """شاشة الشركاء ترسل الرصيد الافتتاحي الحالي مع كل تعديل.

    الحقل للقراءة فقط عند التعديل، والمزيج العام يرفض حقول القراءة
    فقط المرسلة — فإرسال القيمة نفسها يُحذف هنا قبل الفحص ويمرّ
    التعديل دون أثر، وأي قيمة مختلفة تبقى مرفوضة (الواجهة ترد
    بخطأ «استخدم إجراء تعديل الرصيد الافتتاحي» قبل المسلسل).
    """

    def to_internal_value(self, data):
        if self.instance is not None and hasattr(data, "get") and data.get("opening_balance") is not None:
            try:
                sent = Decimal(str(data.get("opening_balance")))
            except Exception:
                sent = None
            if sent is not None and sent == Decimal(str(self.instance.opening_balance or "0")):
                data = {k: v for k, v in data.items() if k != "opening_balance"}
        return super().to_internal_value(data)


class CustomerSerializer(
    _OpeningBalanceEchoMixin, _PaymentTermCompanyMixin, CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer
):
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
        # قيود الموديل كانت ترمي IntegrityError 500 على خصم > 100% أو
        # خصم ثابت/حد ائتمان سالب — الآن 400 من المسلسل.
        extra_kwargs = {
            "credit_limit": {"min_value": Decimal("0")},
            "discount_percent": {"min_value": Decimal("0"), "max_value": Decimal("100")},
            "discount_fixed": {"min_value": Decimal("0")},
        }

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


class SupplierSerializer(
    _OpeningBalanceEchoMixin, _PaymentTermCompanyMixin, CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer
):
    # حقل إدخال فقط: تأكيد صريح عند تكرار اسم مورد موجود.
    confirm_duplicate_name = serializers.BooleanField(write_only=True, required=False)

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
            "confirm_duplicate_name",
        ]
        read_only_fields = ["company", "created_at"]

    def validate(self, attrs):
        """تحذير (لا منع) عند تكرار اسم المورد — مع إمكانية التأكيد.

        أسماء الموردين المتشابهة تُنتج موردين منفصلين بأرصدة منفصلة
        فيلتبس الأمر عند الدفع أو الكشف. لا نمنع (قد يكونان موردين
        مختلفين فعلًا) لكن نطلب تأكيدًا صريحًا: `confirm_duplicate_name`.
        """
        attrs = super().validate(attrs)
        if self.instance is not None:
            return attrs
        company = self.context.get("company") or attrs.get("company")
        if company is None:
            request = self.context.get("request")
            company = getattr(getattr(request, "user", None), "company", None)
        name = str(attrs.get("name") or "").strip()
        if not company or not name:
            return attrs
        raw = getattr(self, "initial_data", {}) or {}
        confirmed = bool(attrs.pop("confirm_duplicate_name", False)) or str(
            raw.get("confirm_duplicate_name", "")
        ).lower() in ("1", "true", "yes")
        if confirmed:
            return attrs
        duplicate = Supplier.objects.filter(company=company, name__iexact=name).first()
        if duplicate is not None:
            raise serializers.ValidationError(
                {
                    "name": (
                        f"يوجد مورد بنفس الاسم بالفعل (#{duplicate.pk}). "
                        "إن كان موردًا مختلفًا فأرسل confirm_duplicate_name=true للتأكيد."
                    )
                }
            )
        return attrs
