from decimal import Decimal

from django.db import transaction
from rest_framework import serializers

from core.confirmations import coerce_confirm_flag
from core.serializers import CompanyScopedRelatedFieldsMixin

from .models import Customer, PartnerContact, PaymentTerm, Supplier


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


class _PriceListKindMixin:
    """قائمة أسعار الشريك بنوعها الصحيح: عميل ← قائمة بيع، مورد ← شراء.

    `resolve_price` يتخطى بصمت أي قائمة نوعها لا يطابق نوع التسعير،
    فربط عميل بقائمة شراء كان يبدو مضبوطًا ولا أثر له على السعر.
    """

    price_list_kind = None

    def validate_price_list(self, price_list):
        if price_list is None or self.price_list_kind is None:
            return price_list
        if price_list.kind != self.price_list_kind:
            raise serializers.ValidationError("نوع القائمة لا يطابق الشريك: العميل يأخذ قائمة بيع والمورد قائمة شراء.")
        return price_list


class _OpeningDateField(serializers.DateField):
    """تاريخ الرصيد الافتتاحي: اختياري، وفارغه = اليوم (M-001)."""

    def __init__(self, **kwargs):
        kwargs.setdefault("required", False)
        kwargs.setdefault("allow_null", True)
        super().__init__(**kwargs)


class CustomerSerializer(
    _PriceListKindMixin, _PaymentTermCompanyMixin, CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer
):
    # المستحق الحالي + حالة حد الائتمان — للعرض في قوائم العملاء
    # (حساب لكل عميل؛ القوائم قصيرة عادةً).
    outstanding = serializers.SerializerMethodField()
    credit_status = serializers.SerializerMethodField()
    # جهات الاتصال (ه١٥): تُقرأ مع الشريك للاختيار في الفاتورة/الكشف.
    contacts = serializers.SerializerMethodField()
    # حقل إدخال فقط: تأكيد صريح عند تكرار اسم عميل موجود (كالمورد).
    confirm_duplicate_name = serializers.BooleanField(write_only=True, required=False)
    # تاريخ قيد الرصيد الافتتاحي (M-001) — حقل إدخال فقط، لا عمود على الشريك.
    opening_date = _OpeningDateField(write_only=True)
    price_list_kind = "SALE"

    def validate(self, attrs):
        """تحذير (لا منع) عند تكرار اسم العميل — بلا هذا كان عميلان
        بنفس الاسم ينشئان برصيدين منفصلين بلا أي تنبيه."""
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
        confirmed = coerce_confirm_flag(attrs.pop("confirm_duplicate_name", None)) is True or str(
            raw.get("confirm_duplicate_name", "")
        ).lower() in ("1", "true", "yes")
        if confirmed:
            return attrs
        duplicate = Customer.objects.filter(company=company, name__iexact=name).first()
        if duplicate is not None:
            raise serializers.ValidationError(
                {
                    "name": (
                        f"يوجد عميل بنفس الاسم بالفعل (#{duplicate.pk}). "
                        "إن كان عميلًا مختلفًا فأرسل confirm_duplicate_name=true للتأكيد."
                    )
                }
            )
        return attrs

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
            "opening_date",
            "is_active",
            "discount_percent",
            "discount_fixed",
            "payment_term",
            "payment_terms_days",
            "price_list",
            "outstanding",
            "credit_status",
            "contacts",
            "created_at",
            "confirm_duplicate_name",
        ]
        read_only_fields = ["company", "created_at", "outstanding", "credit_status", "contacts"]
        # قيود الموديل كانت ترمي IntegrityError 500 على خصم > 100% أو
        # خصم ثابت/حد ائتمان سالب — الآن 400 من المسلسل.
        extra_kwargs = {
            "credit_limit": {"min_value": Decimal("0")},
            "discount_percent": {"min_value": Decimal("0"), "max_value": Decimal("100")},
            "discount_fixed": {"min_value": Decimal("0")},
        }

    def get_contacts(self, obj):
        """جهات اتصال الشريك — الأساسية أولًا (ه١٥)."""
        # فلترة في بايثون لا في الاستعلام: `filter` على علاقة مُجهَّزة مسبقًا
        # تتجاوز الكاش فتُعيد استعلامًا لكل شريك (N+1)، أما `.all()` فيقرأ
        # الكاش. الترتيب من Meta الموديل يبقى كما هو.
        contacts = [
            contact for contact in obj.contacts.all() if contact.company_id == obj.company_id and contact.is_active
        ]
        return PartnerContactSerializer(contacts, many=True).data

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
    _PriceListKindMixin, _PaymentTermCompanyMixin, CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer
):
    # حقل إدخال فقط: تأكيد صريح عند تكرار اسم مورد موجود.
    confirm_duplicate_name = serializers.BooleanField(write_only=True, required=False)
    # جهات الاتصال (ه١٥) — تُقرأ مع المورّد للاختيار في الفاتورة/الكشف.
    contacts = serializers.SerializerMethodField()
    # تاريخ قيد الرصيد الافتتاحي (M-001) — حقل إدخال فقط، لا عمود على المورّد.
    opening_date = _OpeningDateField(write_only=True)
    price_list_kind = "PURCHASE"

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
            "opening_date",
            "payment_term",
            "payment_terms_days",
            "price_list",
            "is_active",
            "contacts",
            "created_at",
            "confirm_duplicate_name",
        ]
        read_only_fields = ["company", "created_at", "contacts"]

    def get_contacts(self, obj):
        """جهات اتصال المورّد — الأساسية أولًا (ه١٥)."""
        # فلترة في بايثون لا في الاستعلام: `filter` على علاقة مُجهَّزة مسبقًا
        # تتجاوز الكاش فتُعيد استعلامًا لكل شريك (N+1)، أما `.all()` فيقرأ
        # الكاش. الترتيب من Meta الموديل يبقى كما هو.
        contacts = [
            contact for contact in obj.contacts.all() if contact.company_id == obj.company_id and contact.is_active
        ]
        return PartnerContactSerializer(contacts, many=True).data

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
        confirmed = coerce_confirm_flag(attrs.pop("confirm_duplicate_name", None)) is True or str(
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


class OpeningBalanceAdjustSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """تعديل الرصيد الافتتاحي لشريك: مبلغ غير سالب وسبب موثّق.

    كان الـView يمرّر `request.data.get("new_opening_balance")` كما وصل،
    فمبلغ نصي أو سالب يصل إلى الخدمة ويُرفض برسالة عامة.
    """

    # بلا حد أدنى: الرصيد الافتتاحي السالب مشروع (عميل له رصيد دائن/
    # دفعة مقدمة، أو مورد عليه دفعة لنا)، والإنشاء والخدمة يدعمونه.
    new_opening_balance = serializers.DecimalField(max_digits=18, decimal_places=2)
    reason = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")


class PartnerContactSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    """جهة اتصال شريك (ه١٥) — عميل أو مورّد، وأساسية واحدة لكل شريك."""

    class Meta:
        model = PartnerContact
        fields = [
            "id",
            "company",
            "customer",
            "supplier",
            "name",
            "job_title",
            "phone",
            "mobile",
            "email",
            "notes",
            "is_primary",
            "is_active",
            "created_at",
        ]
        read_only_fields = ["company", "created_at"]

    def validate(self, attrs):
        attrs = super().validate(attrs)
        customer = attrs.get("customer", getattr(self.instance, "customer", None))
        supplier = attrs.get("supplier", getattr(self.instance, "supplier", None))
        if (customer is None) == (supplier is None):
            raise serializers.ValidationError({"customer": "جهة الاتصال تخص عميلًا أو مورّدًا — حدّد واحدًا فقط."})
        owner = customer or supplier
        company = self.context.get("company")
        if company is not None and owner.company_id != company.pk:
            raise serializers.ValidationError({"customer": "الشريك لا ينتمي إلى هذه الشركة."})
        return attrs
