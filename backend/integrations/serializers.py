from decimal import Decimal

from rest_framework import serializers

from core.serializers import CompanyScopedRelatedFieldsMixin, OptionalTextFieldsMixin

from .models import (
    DeviceToken,
    AttendanceSettings,
    EInvoiceRecord,
    EInvoiceSubmission,
    IntegrationSettings,
    RawPunch,
    ZakatReturn,
    ZakatReturnAdjustment,
)


class IntegrationSettingsSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    # الأسرار للكتابة فقط — لا تُعاد في أي رد، ويُعرف وجودها بعلم فقط.
    client_secret = serializers.CharField(write_only=True, required=False, allow_blank=True)
    certificate = serializers.CharField(write_only=True, required=False, allow_blank=True)
    private_key = serializers.CharField(write_only=True, required=False, allow_blank=True)
    has_client_secret = serializers.SerializerMethodField()
    has_certificate = serializers.SerializerMethodField()
    has_private_key = serializers.SerializerMethodField()
    ready_to_submit = serializers.BooleanField(read_only=True)
    # حالة الإعداد كما يراها المستخدم: خطوات مسمّاة وما أُنجز منها، فلا
    # يظن أن الربط يعمل قبل أن تكتمل خطوات الجهة فعليًا.
    setup_state = serializers.CharField(read_only=True)
    setup_state_display = serializers.SerializerMethodField()
    setup_steps = serializers.SerializerMethodField()

    class Meta:
        model = IntegrationSettings
        fields = [
            "id",
            "company",
            "authority",
            "enabled",
            "environment",
            "tax_registration_number",
            "client_id",
            "client_secret",
            "certificate",
            "private_key",
            "has_client_secret",
            "has_certificate",
            "has_private_key",
            "api_base_url",
            "device_id",
            "ready_to_submit",
            "setup_state",
            "setup_state_display",
            "setup_steps",
            "csid_compliance_issued_at",
            "csid_production_issued_at",
            "compliance_check_status",
            "compliance_checked_at",
            "compliance_check_detail",
            "updated_at",
        ]
        read_only_fields = ["company", "updated_at"]

    def validate_authority(self, value):
        """جهة الربط تتبع بلد الشركة: ETA لمصر وZATCA للسعودية.

        اختيار جهة بلد آخر كان يُقبل ويُحفظ ثم يُرسل مستند شركة مصرية إلى
        بوابة سعودية (أو العكس)؛ الرفض هنا من جدول بنود البلد الواحد
        (core/country_features) لا من شرط محلي.
        """
        from core.country_features import (
            CountryFeatureError,
            EINVOICE_AUTHORITY_FEATURES,
            assert_feature_available,
        )

        feature_code = EINVOICE_AUTHORITY_FEATURES.get(value)
        company = self._company()
        if not feature_code or company is None:
            return value
        try:
            assert_feature_available(company.country, feature_code)
        except CountryFeatureError as exc:
            raise serializers.ValidationError(str(exc)) from None
        return value

    def validate_api_base_url(self, value):
        """العنوان اليدوي يُفحص قبل الحفظ: https فقط ومضيف عام.

        الأسرار تُرسل إلى هذا العنوان، فرابط http أو مضيف داخلي يُرفض
        برسالة واضحة بدل أن يُحفظ ثم يفشل الإرسال (أو يسرّب السر).
        """
        value = (value or "").strip()
        if not value:
            return value
        from .clients import validate_base_url

        try:
            return validate_base_url(value)
        except ValueError as exc:
            raise serializers.ValidationError(str(exc)) from None

    def get_setup_state_display(self, obj):
        return IntegrationSettings.SetupState(obj.setup_state).label

    def get_setup_steps(self, obj):
        """خطوات الإعداد بالترتيب، وكل خطوة «تمّت» بشرطها الحقيقي فقط."""
        authority = obj.authority
        if authority == IntegrationSettings.Authority.ETA:
            steps = [
                ("credentials", "معرّف العميل والسر من مصلحة الضرائب", bool(obj.client_id and obj.client_secret)),
                ("certificate", "شهادة التوقيع الإلكتروني", bool(obj.certificate)),
                ("private_key", "المفتاح الخاص للتوقيع", bool(obj.private_key)),
            ]
        elif authority == IntegrationSettings.Authority.ZATCA:
            address_done = bool(
                obj.seller_building_number and obj.seller_street and obj.seller_district and obj.seller_city
            )
            steps = [
                ("tax_number", "الرقم الضريبي للمنشأة", bool(obj.tax_registration_number)),
                ("seller_address", "عنوان المنشأة (رقم مبنى ٤ أرقام · حي · مدينة)", address_done),
                ("private_key", "المفتاح الخاص (محلي — أساس التوقيع)", bool(obj.private_key)),
                (
                    "csid_compliance",
                    "شهادة الامتثال (CSID) برمز OTP من بوابة فاتورة",
                    bool(obj.csid_compliance_issued_at or obj.certificate),
                ),
                (
                    "compliance_check",
                    "فحص عيّنة فاتورة في بيئة الاختبار",
                    obj.compliance_check_status
                    in (
                        IntegrationSettings.ComplianceCheckStatus.PASSED,
                        IntegrationSettings.ComplianceCheckStatus.WARNINGS,
                    ),
                ),
                ("csid_production", "شهادة الإنتاج (CSID)", bool(obj.csid_production_issued_at)),
            ]
        else:
            return []
        return [{"key": key, "label": label, "done": done} for key, label, done in steps]

    def get_has_client_secret(self, obj):
        return bool(obj.client_secret)

    def get_has_certificate(self, obj):
        return bool(obj.certificate)

    def get_has_private_key(self, obj):
        return bool(obj.private_key)

    def update(self, instance, validated_data):
        # حقل سر فارغ في التعديل = إبقاء القيمة الحالية، لا مسحها بصمت.
        for field in ("client_secret", "certificate", "private_key"):
            if validated_data.get(field) == "":
                validated_data.pop(field)
        updated = super().update(instance, validated_data)
        # توكن ETA المؤقت يخص بيانات الاعتماد والبيئة المحفوظة: تغيّر أيٍّ
        # منها يُسقطه، وإلا أُرسل بتوكن شركة/بيئة سابقة حتى انتهاء مدته.
        if any(field in validated_data for field in ("client_id", "client_secret", "authority", "environment")):
            if updated.eta_access_token or updated.eta_token_expires_at is not None:
                updated.eta_access_token = ""
                updated.eta_token_expires_at = None
                updated.save(update_fields=["eta_access_token", "eta_token_expires_at", "updated_at"])
        return updated


class EInvoiceRecordSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    invoice_number = serializers.CharField(source="sales_invoice.number", read_only=True)
    status_display = serializers.CharField(source="get_status_display", read_only=True)

    class Meta:
        model = EInvoiceRecord
        fields = [
            "id",
            "company",
            "sales_invoice",
            "invoice_number",
            "authority",
            "uuid",
            "seller_tax_number",
            "buyer_tax_number",
            "status",
            "status_display",
            "authority_reference",
            "authority_status",
            "qr_payload",
            "payload_hash",
            "last_error",
            "submitted_at",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields


class EInvoiceSubmissionSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    class Meta:
        model = EInvoiceSubmission
        fields = [
            "id",
            "record",
            "status",
            "attempts",
            "next_retry_at",
            "authority_submission_id",
            "authority_status",
            "status_checked_at",
            "request_payload",
            "response_payload",
            "error",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields


class ZakatReturnAdjustmentSerializer(serializers.ModelSerializer):
    """سطر تعديل على نتيجة النشاط (المادة 23/3) — سبب مكتوب لكل مبلغ."""

    class Meta:
        model = ZakatReturnAdjustment
        fields = ["id", "reason", "amount", "created_at"]
        read_only_fields = ["id", "created_at"]

    def validate_amount(self, value):
        if Decimal(value) == 0:
            raise serializers.ValidationError("مبلغ التعديل لا يكون صفرًا.")
        return value


class ZakatReturnSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    adjustment_lines = ZakatReturnAdjustmentSerializer(many=True, read_only=True)
    paid_total = serializers.SerializerMethodField()
    remaining_amount = serializers.SerializerMethodField()
    payments = serializers.SerializerMethodField()
    # قيد استحقاق الزكاة وقيد السداد: الشاشة كانت بتعرض الحالة بس (٢٨ ديسمبر).
    journal_number = serializers.SerializerMethodField()
    payment_journal_number = serializers.SerializerMethodField()

    def get_journal_number(self, obj):
        return obj.journal_entry.number if obj.journal_entry_id else None

    def get_payment_journal_number(self, obj):
        return obj.payment_entry.number if obj.payment_entry_id else None

    def get_paid_total(self, obj):
        from .services import zakat_paid_total

        return str(zakat_paid_total(obj))

    def get_remaining_amount(self, obj):
        from .services import zakat_paid_total

        remaining = (obj.amount or 0) - zakat_paid_total(obj)
        return str(remaining if remaining > 0 else Decimal("0"))

    def get_payments(self, obj):
        """دفعات السداد الفعّالة والمعكوسة — لشاشة الإلغاء.

        الصف موجود دائمًا (القيد العكسي لا يحذف شيئًا)، والحالة تفرّق بين
        دفعة حيّة وأخرى أُلغيت، فيرى المحاسب ما سُدّد فعلًا وما أُلغي.
        """
        from accounting.models import JournalEntry
        from treasury.models import TreasuryTransaction

        rows = (
            TreasuryTransaction.objects.filter(
                company=obj.company,
                journal_entry__source_type="zakat_payment",
                journal_entry__source_id=str(obj.pk),
            )
            .select_related("journal_entry", "treasury_account")
            .order_by("transaction_date", "pk")
        )
        return [
            {
                "treasury_transaction": txn.pk,
                "amount": str(txn.amount),
                "payment_date": str(txn.transaction_date),
                "treasury_name": txn.treasury_account.name,
                "entry_number": txn.journal_entry.number if txn.journal_entry_id else "",
                "is_cancelled": txn.journal_entry.status != JournalEntry.Status.POSTED,
            }
            for txn in rows
        ]

    class Meta:
        model = ZakatReturn
        fields = [
            "id",
            "company",
            "period_start",
            "period_end",
            "equity",
            "long_term_liabilities",
            "provisions",
            "fixed_assets",
            "long_term_investments",
            "adjustments",
            "total_assets",
            "book_profit",
            "adjusted_profit",
            "raw_base",
            "minimum_applied",
            "current_liability_excess",
            "base",
            "rate",
            "rate_days",
            "amount",
            "adjustment_lines",
            "status",
            "status_display",
            "paid_total",
            "remaining_amount",
            "payments",
            "journal_entry",
            "journal_number",
            "payment_entry",
            "payment_journal_number",
            "notes",
            "created_at",
        ]
        read_only_fields = [
            "company",
            "adjusted_profit",
            "raw_base",
            "minimum_applied",
            "base",
            "rate_days",
            "amount",
            "adjustment_lines",
            "status",
            "journal_entry",
            "payment_entry",
            "created_at",
        ]
        # النسبة السالبة كانت تُنتج زكاة سالبة تُعتمد وتُسدَّد بلا أي قيد.
        # المدخل يُتحقق منه ويُرفض إن كان خارج المدى، لكن **المخزَّن** هو
        # النسبة المحسوبة من أيام الفترة (المادة 15/2): المستخدم لا يحددها.
        extra_kwargs = {"rate": {"min_value": Decimal("0.01"), "max_value": Decimal("100")}}

    def validate(self, attrs):
        """لا إقرارين متداخلين لنفس الشركة: الجزء المشترك كان يُستحق مرتين."""
        attrs = super().validate(attrs)
        start = attrs.get("period_start") or getattr(self.instance, "period_start", None)
        end = attrs.get("period_end") or getattr(self.instance, "period_end", None)
        company = getattr(self.instance, "company", None) or self.context.get("company")
        if company is None:
            request = self.context.get("request")
            company = getattr(getattr(request, "user", None), "company", None)
        if not (start and end and company):
            return attrs
        if end < start:
            raise serializers.ValidationError({"period_end": "نهاية الفترة قبل بدايتها."})
        overlapping = ZakatReturn.objects.filter(
            company=company,
            period_start__lte=end,
            period_end__gte=start,
        ).exclude(pk=getattr(self.instance, "pk", None))
        existing = overlapping.first()
        if existing is not None:
            raise serializers.ValidationError(
                {
                    "period_start": (
                        f"فترة متداخلة مع إقرار قائم (#{existing.pk}: {existing.period_start} → {existing.period_end})."
                    )
                }
            )
        return attrs


class AttendanceSettingsSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    class Meta:
        model = AttendanceSettings
        fields = ["id", "company", "shift_start", "shift_end", "grace_minutes", "early_grace_minutes", "updated_at"]
        read_only_fields = ["company", "updated_at"]


class RawPunchSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    employee_name = serializers.CharField(source="employee.full_name_ar", read_only=True, default=None)
    matched = serializers.BooleanField(read_only=True)

    class Meta:
        model = RawPunch
        fields = [
            "id",
            "company",
            "branch",
            "employee",
            "employee_name",
            "device_code",
            "punched_at",
            "punch_type",
            "source",
            "external_id",
            "matched",
            "created_at",
        ]
        read_only_fields = fields


class DeviceTokenSerializer(OptionalTextFieldsMixin, serializers.ModelSerializer):
    """توكن جهاز: النص الصريح يظهر مرة واحدة عند الإنشاء فقط.

    `serial_number` اختياري في الشاشة، فـnull أو "" منه مقبول.
    """

    token = serializers.CharField(read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)

    class Meta:
        model = DeviceToken
        fields = (
            "id",
            "label",
            "serial_number",
            "branch",
            "branch_name",
            "prefix",
            "active",
            "last_used_at",
            "created_at",
            "token",
        )
        read_only_fields = ("prefix", "active", "last_used_at", "created_at", "token")
