from decimal import Decimal

from rest_framework import serializers

from accounting.models import ChartOfAccount
from core.models import Currency
from core.serializers import BlankableDateField, CompanyScopedRelatedFieldsMixin, OptionalTextFieldsMixin

from core.permissions import company_from_request

from .models import (
    TreasuryAccount,
    TreasuryDailyClosing,
    TreasuryFxTransaction,
    TreasuryTransaction,
    TreasuryTransfer,
)
from .services import (
    TreasuryLinkError,
    treasury_balance_as_of,
    validate_treasury_account_links,
    validate_treasury_account_relink,
)


class TreasuryAccountSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    kind_display = serializers.CharField(source="get_kind_display", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    # الحساب في الدليل هو وجه البنك المحاسبي — يظهر في الشاشة حتى يرى
    # المستخدم أن البنك وحسابه شيء واحد لا سجلين متوازيين.
    account_code = serializers.CharField(source="account.code", read_only=True)
    account_name = serializers.CharField(source="account.name_ar", read_only=True)
    # الرصيد المعروض على تاريخ <= اليوم: الحركة المؤرخة في المستقبل لا
    # تنقص رصيد اليوم. الرقم المخزَّن (كل ما رُحّل) يبقى متاحًا في
    # posted_balance لمرجع المطابقة الدفتري.
    current_balance = serializers.SerializerMethodField()
    posted_balance = serializers.SerializerMethodField()
    # تاريخ الرصيد الافتتاحي: الشاشة ترسله في جسم الإنشاء، وtreasury/views
    # يقرأه ويقيّد الرصيد عليه (أو على بداية أقدم سنة مالية). يُقبل هنا
    # ويُسقط قبل الحفظ لأنه ليس حقلًا على الموديل.
    opening_date = BlankableDateField(required=False, allow_null=True, write_only=True)

    class Meta:
        model = TreasuryAccount
        fields = [
            "id",
            "company",
            "name",
            "kind",
            "opening_date",
            "kind_display",
            "account",
            "account_code",
            "account_name",
            "currency",
            "branch",
            "branch_name",
            "opening_balance",
            "opening_amount_fc",
            "opening_rate",
            "current_balance",
            "posted_balance",
            "is_active",
        ]
        read_only_fields = ["company", "current_balance", "posted_balance"]

    def create(self, validated_data):
        # opening_date يقرأه العرض ويقيّد عليه القيد؛ ليس حقلًا على الموديل.
        validated_data.pop("opening_date", None)
        return super().create(validated_data)

    def update(self, instance, validated_data):
        validated_data.pop("opening_date", None)
        return super().update(instance, validated_data)

    def get_current_balance(self, obj):
        # الأرصدة محمّلة مسبقًا للقائمة كلها (قائمة الخزائن) — بلا
        # استعلامات لكل صف، انظر treasury.services._treasury_balance_prefetch.
        return str(treasury_balance_as_of(obj, prefetched=self.context.get("_treasury_balance_prefetch")))

    def get_posted_balance(self, obj):
        return str(obj.current_balance)

    def validate(self, attrs):
        instance = self.instance
        if instance is not None and "opening_balance" in attrs and attrs["opening_balance"] != instance.opening_balance:
            raise serializers.ValidationError(
                {"opening_balance": "الرصيد الافتتاحي مرحّل بقيد ولا يُعدَّل — استخدم حركة خزينة أو قيدًا."}
            )
        # ب-1: المبلغ الأجنبي الفعلي وسعره جزء من قيد الافتتاح وإعادة
        # التقييم — لا يُعدَّلان بعد الإنشاء مثل الافتتاحي نفسه.
        if instance is not None:
            for field in ("opening_amount_fc", "opening_rate"):
                if field in attrs and attrs[field] != getattr(instance, field):
                    raise serializers.ValidationError(
                        {field: "الرصيد الافتتاحي بالعملة الأجنبية وسعره مرحّلان بقيد ولا يُعدَّلان."}
                    )
        company = instance.company if instance is not None else None
        if company is None:
            request = self.context.get("request")
            if request is not None:
                try:
                    company = company_from_request(request)
                except AttributeError:
                    company = getattr(getattr(request, "user", None), "company", None)
        if company is not None:
            kind = attrs.get("kind", instance.kind if instance else TreasuryAccount.Kind.CASH)
            account = attrs.get("account", instance.account if instance else None)
            branch = attrs.get("branch", instance.branch if instance else None)
            try:
                validate_treasury_account_links(
                    company=company, kind=kind, account=account, branch=branch, instance=instance
                )
                if instance is not None and "account" in attrs:
                    validate_treasury_account_relink(instance=instance, account=attrs["account"])
            except TreasuryLinkError as exc:
                raise serializers.ValidationError({exc.field: str(exc)}) from exc
        return attrs


class TreasuryTransactionSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    treasury_account_name = serializers.CharField(source="treasury_account.name", read_only=True)
    counterpart_name = serializers.CharField(source="counterpart_account.name_ar", read_only=True)
    # حالة العكس: تُقرأ من annotation في القائمة (رقم قيد العكس) ومن قيد
    # الحركة نفسه — بلا استعلام لكل صف.
    reversal_journal_number = serializers.SerializerMethodField()
    is_reversed = serializers.SerializerMethodField()
    can_reverse = serializers.SerializerMethodField()

    class Meta:
        model = TreasuryTransaction
        fields = [
            "id",
            "company",
            "treasury_account",
            "treasury_account_name",
            "kind",
            "amount",
            "transaction_date",
            "description",
            "counterpart_account",
            "counterpart_name",
            "cost_center",
            "journal_entry",
            "reversal_journal_number",
            "is_reversed",
            "can_reverse",
            "created_at",
        ]
        read_only_fields = ["company", "journal_entry", "created_at"]

    def get_reversal_journal_number(self, obj):
        """رقم قيد العكس — من annotation القائمة، أو None لحركة سليمة."""
        return getattr(obj, "reversal_journal_number", None)

    def get_is_reversed(self, obj):
        journal = obj.journal_entry
        if getattr(obj, "reversal_journal_number", None):
            return True
        # قيد الحركة المعكوس حالته ما بقتش POSTED — نفس علامة الخدمة.
        return journal is not None and journal.status != "POSTED"

    def get_can_reverse(self, obj):
        """الزرار يظهر للحركة اليدوية المرحّلة غير المعكوسة فقط.

        حركة المستند (تحصيل/عهدة/مرتبات/تسوية…) تُعكس من مستندها: عكسها من
        هنا كان يرد النقد ويترك المستند مدفوعًا (treasury/services.py:1538).
        القيد الموسوم بمصدر مستند يحمل source_type غير الوسم العام، فالفحص
        هنا بلا استعلام إضافي.
        """
        journal = obj.journal_entry
        if journal is None or journal.status != "POSTED" or self.get_is_reversed(obj):
            return False
        return journal.source_type == "treasury_transaction"

    def validate(self, attrs):
        treasury_account = attrs.get("treasury_account", getattr(self.instance, "treasury_account", None))
        counterpart = attrs.get("counterpart_account")
        if treasury_account is not None and counterpart is not None and counterpart.pk == treasury_account.account_id:
            raise serializers.ValidationError(
                {
                    "counterpart_account": "الحساب المقابل لا يكون حساب دليل الخزينة نفسه — "
                    "القيد يطلع مدينًا ودائنًا على الحساب نفسه بينما الرصيد التشغيلي يتحرك."
                }
            )
        return attrs


class TreasuryTransferSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    from_account_name = serializers.CharField(source="from_account.name", read_only=True)
    to_account_name = serializers.CharField(source="to_account.name", read_only=True)
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    # عملة كل طرف (فارغة = عملة الشركة) — الشاشة تُظهر بها سعر الصرف والفرق.
    from_currency_code = serializers.CharField(source="from_account.currency.code", read_only=True)
    to_currency_code = serializers.CharField(source="to_account.currency.code", read_only=True)

    class Meta:
        model = TreasuryTransfer
        fields = [
            "id",
            "company",
            "from_account",
            "from_account_name",
            "to_account",
            "to_account_name",
            "amount",
            "amount_fc",
            "exchange_rate",
            "from_amount",
            "to_amount",
            "to_base_amount",
            "fx_difference",
            "from_currency_code",
            "to_currency_code",
            "transfer_date",
            "description",
            "status",
            "status_display",
            "journal_entry",
            "reversal_entry",
            "created_at",
        ]
        read_only_fields = [
            "company",
            "status",
            "journal_entry",
            "reversal_entry",
            "created_at",
            "to_base_amount",
            "fx_difference",
        ]


class TreasuryFxTransactionSerializer(OptionalTextFieldsMixin, serializers.ModelSerializer):
    kind_display = serializers.CharField(source="get_kind_display", read_only=True)
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    currency_code = serializers.CharField(source="currency.code", read_only=True)
    treasury_account_name = serializers.CharField(source="treasury_account.name", read_only=True)
    counterpart_account_name = serializers.CharField(source="counterpart_account.name_ar", read_only=True)

    class Meta:
        model = TreasuryFxTransaction
        fields = [
            "id",
            "company",
            "treasury_account",
            "treasury_account_name",
            "kind",
            "kind_display",
            "currency",
            "currency_code",
            "amount_fc",
            "exchange_rate",
            "base_amount",
            "transaction_date",
            "description",
            "counterpart_account",
            "counterpart_account_name",
            "counterpart_book_amount",
            "status",
            "status_display",
            "treasury_transaction",
            "reversal_transaction",
        ]
        read_only_fields = [
            "company",
            "base_amount",
            "status",
            "treasury_transaction",
            "reversal_transaction",
        ]


class TreasuryTransactionCreateSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """حركة خزينة: الحمولة تُفحص كمسلسل قبل الخدمة.

    كان الـView يقرأ `request.data` مباشرة: مبلغ نصي أو صفري يصل إلى الخدمة،
    ونوع الحركة (قبض/صرف) غير مقيَّد بقائمة، والحساب المقابل بلا تضييق على
    شركة الطلب. نطاق الفرع وقرار «القبض إيرادًا» يبقيان في الـView.
    """

    company = serializers.PrimaryKeyRelatedField(read_only=True)
    treasury_account = serializers.PrimaryKeyRelatedField(queryset=TreasuryAccount.objects.all())
    kind = serializers.ChoiceField(choices=TreasuryTransaction.Kind.choices)
    amount = serializers.DecimalField(max_digits=18, decimal_places=2, min_value=Decimal("0.01"))
    # اختياري: الخدمة تعتمد تاريخ اليوم عند غيابه (سلوك قائم لا نغيّره).
    transaction_date = BlankableDateField()
    description = serializers.CharField(required=False, allow_blank=True, default="", max_length=500)
    counterpart_account = serializers.PrimaryKeyRelatedField(
        queryset=ChartOfAccount.objects.all(), required=False, allow_null=True
    )
    # تأكيد صريح لاعتبار القبض إيرادًا؛ الواجهة ترسله من نافذة التأكيد فقط.
    confirm_revenue_counterpart = serializers.BooleanField(required=False, default=False)

    def validate(self, attrs):
        # حركة يدوية على خزينة بعملة أجنبية بلا مبلغ أجنبي: القيد بالأساسي
        # وحده لا يمكن تقييمه لاحقًا بسعر الإقفال (IAS 21)، فيبقى خارج
        # إعادة التقييم ويصير الفرق بين الدفاتر والرصيد الأجنبي صامتًا.
        # الحركة اليدوية تحمل مبلغًا أساسيًا فقط، فتُرفض ويُوجَّه المستخدم
        # لمستند العملة الأجنبية الذي يحفظ المبلغ الأجنبي وسعر الصرف.
        # fix3-خ11: مقابل يدوي رقابي مرفوض (مسارات المستندات مستثناة).
        from .services import assert_manual_counterpart_allowed

        try:
            assert_manual_counterpart_allowed(attrs.get("counterpart_account"))
        except ValueError as exc:
            raise serializers.ValidationError({"counterpart_account": str(exc)}) from exc
        account = attrs.get("treasury_account")
        company_currency_id = getattr(account.company, "currency_id", None) if account is not None else None
        if account is not None and account.currency_id and company_currency_id:
            if account.currency_id != company_currency_id:
                raise serializers.ValidationError(
                    {
                        "treasury_account": "هذه الخزينة بعملة أجنبية — الحركة تحتاج المبلغ الأجنبي وسعر الصرف، "
                        "فلا تُسجَّل حركة يدوية بالمبلغ الأساسي وحده. سجّلها من مستند عملة أجنبية."
                    }
                )
        return attrs


class TreasuryTransferCreateSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """تحويل بين حسابي خزينة: المبلغ موجب والحسابان من شركة الطلب."""

    company = serializers.PrimaryKeyRelatedField(read_only=True)
    from_account = serializers.PrimaryKeyRelatedField(queryset=TreasuryAccount.objects.all())
    to_account = serializers.PrimaryKeyRelatedField(queryset=TreasuryAccount.objects.all())
    # بند ٥٠: بعملتين مختلفتين يُرسل مبلغ المصدر بعملته (from_amount)، والمبلغ
    # المستلم عند اختلاف العملتين الأجنبيتين. `amount` (بالعملة الأساسية) يبقى
    # مقبولًا للتوافق وللتحويل بعملة واحدة.
    amount = serializers.DecimalField(
        max_digits=18, decimal_places=2, min_value=Decimal("0.01"), required=False, allow_null=True
    )
    from_amount = serializers.DecimalField(
        max_digits=18, decimal_places=2, min_value=Decimal("0.01"), required=False, allow_null=True
    )
    to_amount = serializers.DecimalField(
        max_digits=18, decimal_places=2, min_value=Decimal("0.01"), required=False, allow_null=True
    )
    # إلزاميان حين يكون أحد الطرفين بعملة أجنبية (يُفحص في الخدمة برسالة
    # عربية واضحة)، ويُرفضان على تحويل بين حسابين بالعملة الأساسية.
    amount_fc = serializers.DecimalField(max_digits=18, decimal_places=2, required=False, allow_null=True)
    exchange_rate = serializers.DecimalField(max_digits=18, decimal_places=6, required=False, allow_null=True)
    transfer_date = serializers.DateField()
    description = serializers.CharField(required=False, allow_blank=True, default="", max_length=500)
    # حفظ كمسودة بدل الترحيل الفوري.
    draft = serializers.BooleanField(required=False, default=False)

    def validate(self, attrs):
        if attrs["from_account"].pk == attrs["to_account"].pk:
            raise serializers.ValidationError({"to_account": "حساب المصدر وحساب الوجهة نفس الحساب."})
        return attrs


class TreasuryFxCreateSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """حركة خزينة بعملة أجنبية: المبلغ الأجنبي وسعر الصرف والحساب المقابل مطلوبة."""

    company = serializers.PrimaryKeyRelatedField(read_only=True)
    treasury_account = serializers.PrimaryKeyRelatedField(queryset=TreasuryAccount.objects.all())
    kind = serializers.ChoiceField(choices=TreasuryTransaction.Kind.choices)
    currency = serializers.PrimaryKeyRelatedField(queryset=Currency.objects.all())
    amount_fc = serializers.DecimalField(max_digits=18, decimal_places=2, min_value=Decimal("0.01"))
    exchange_rate = serializers.DecimalField(max_digits=18, decimal_places=6, min_value=Decimal("0.000001"))
    # اختياري: الخدمة تعتمد تاريخ اليوم عند غيابه.
    transaction_date = BlankableDateField()
    description = serializers.CharField(required=False, allow_blank=True, default="", max_length=500)
    counterpart_account = serializers.PrimaryKeyRelatedField(queryset=ChartOfAccount.objects.all())
    # ب-2: قيمة الذمة الدفترية التي يقفلها القبض (اختيارية).
    counterpart_book_amount = serializers.DecimalField(
        max_digits=18, decimal_places=2, required=False, allow_null=True, min_value=Decimal("0.01")
    )

    def validate(self, attrs):
        # fix3-خ11: حركة أجنبية يدوية مقابل حساب رقابي تفصل دفتره الفرعي.
        from .services import assert_manual_counterpart_allowed

        try:
            assert_manual_counterpart_allowed(attrs.get("counterpart_account"))
        except ValueError as exc:
            raise serializers.ValidationError({"counterpart_account": str(exc)}) from exc
        return attrs


class TreasuryAccountOpeningDateSerializer(serializers.Serializer):
    # مسلسل «حقل إضافي»: يقرأ opening_date من جسم إنشاء الحساب نفسه (فيه
    # name/kind/account...)، فرفض الحقول المجهولة هنا يكسر الإنشاء كله.

    """تاريخ الرصيد الافتتاحي: تاريخ حقيقي أو "" (يُترك للخدمة)."""

    opening_date = BlankableDateField()


class ConfirmNegativeTreasurySerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    # يقرأ علم التأكيد من جسم فيه company — تُقبل كصدى للقراءة فقط.
    company = serializers.PrimaryKeyRelatedField(read_only=True)

    """تأكيد الرصيد السالب Boolean صريح — نص "false" ماكانش يعني رفضًا."""

    confirm_negative_treasury = serializers.BooleanField(required=False, allow_null=True, default=None)


class TreasuryFxPreviewSerializer(TreasuryFxCreateSerializer):
    """معاينة حركة عملة أجنبية: نفس حقول الإنشاء بلا الحساب المقابل الإلزامي."""

    counterpart_account = serializers.PrimaryKeyRelatedField(
        queryset=ChartOfAccount.objects.all(), required=False, allow_null=True
    )


class UnrealizedAsOfSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    # يقرأ التاريخ من جسم فيه company — تُقبل كصدى ويُرفض أي حقل مجهول آخر.
    company = serializers.PrimaryKeyRelatedField(read_only=True)

    """تاريخ الفروق غير المحققة — as_of أو date، يقبل ""."""

    as_of = BlankableDateField()
    date = BlankableDateField()


class TreasuryDailyClosingSerializer(serializers.ModelSerializer):
    """إقفال يوم خزينة — قراءة فقط: الإقفال فعل واحد لا نموذج يُحرَّر."""

    treasury_account_name = serializers.CharField(source="treasury_account.name", read_only=True)
    treasury_account_kind = serializers.CharField(source="treasury_account.kind", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True, default=None)
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    journal_entry_number = serializers.CharField(source="journal_entry.number", read_only=True, default=None)
    reversal_entry_number = serializers.CharField(source="reversal_entry.number", read_only=True, default=None)
    created_by_name = serializers.CharField(source="created_by.username", read_only=True, default=None)

    class Meta:
        model = TreasuryDailyClosing
        fields = [
            "id",
            "company",
            "treasury_account",
            "treasury_account_name",
            "treasury_account_kind",
            "branch",
            "branch_name",
            "closing_date",
            "status",
            "status_display",
            "opening_balance",
            "receipts_total",
            "payments_total",
            "transfers_in_total",
            "transfers_out_total",
            "fx_adjustments_total",
            "other_adjustments",
            "expected_balance",
            "counted_balance",
            "difference",
            "difference_reason",
            "notes",
            "journal_entry",
            "journal_entry_number",
            "reversal_entry",
            "reversal_entry_number",
            "reversed_at",
            "reversal_reason",
            "created_by_name",
            "created_at",
        ]
        read_only_fields = fields


class TreasuryDailyClosingCreateSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """حمولة الإقفال: الخزينة واليوم والمعدود وسبب الفرق.

    المتوقع لا يُرسَل من الشاشة — يُحسب في الخادم من الأستاذ، فإقفال
    بأرقام عميل مُلفَّقة لا يمرّ.
    """

    company = serializers.PrimaryKeyRelatedField(read_only=True)
    treasury_account = serializers.PrimaryKeyRelatedField(queryset=TreasuryAccount.objects.all())
    closing_date = serializers.DateField()
    counted_balance = serializers.DecimalField(max_digits=15, decimal_places=2, min_value=Decimal("0"))
    difference_reason = serializers.CharField(required=False, allow_blank=True, default="", max_length=500)
    notes = serializers.CharField(required=False, allow_blank=True, default="", max_length=500)
