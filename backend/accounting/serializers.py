from decimal import Decimal

from rest_framework import serializers

from core.serializers import CompanyScopedRelatedFieldsMixin, DisplayNumberMixin

from .journal_sources import document_type, resolve_source_numbers, resolve_source_partners, source_label
from .models import (
    AccountingSettings,
    ChartOfAccount,
    JournalEntry,
    JournalLine,
    RecurringJournalTemplate,
    RecurringJournalTemplateLine,
)


class ChartOfAccountSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    # مقترح التأكيد الجماعي (ق-5): ما سيصير إليه التصنيف إن أكّد
    # المستخدم قاعدة الاسم — معروض بجانب العلامة التقديرية، لا مطبَّق.
    suggested_statement_class = serializers.SerializerMethodField()

    def get_suggested_statement_class(self, obj):
        if not obj.statement_class_estimated:
            return obj.statement_class
        return obj.suggested_statement_class()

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
            # تعطيل حساب عليه قيود أو تغيير أبيه يمر كان بلا فحص: التعطيل
            # يمنع الترحيل عليه من الآن، وتغيير الأب يغيّر شجرة التقارير
            # لحساب له أرصدة مرحّلة.
            new_active = attrs.get("is_active", self.instance.is_active)
            if new_active != self.instance.is_active:
                raise serializers.ValidationError(
                    {"is_active": "لا يمكن تعطيل حساب عليه قيود مرحّلة — أنشئ حسابًا بديلًا وارحّل عليه."}
                )
            new_parent = attrs.get("parent", self.instance.parent)
            if getattr(new_parent, "pk", None) != self.instance.parent_id:
                raise serializers.ValidationError({"parent": "لا يمكن تغيير الحساب الأب لحساب عليه قيود مرحّلة."})
        # كود الحساب فريد داخل الشركة — رسالة عربية بدل خطأ قاعدة البيانات.
        company = self._company()
        code = attrs.get("code", getattr(self.instance, "code", None))
        if company is not None and code:
            clash = ChartOfAccount.objects.filter(company=company, code=code)
            if self.instance is not None:
                clash = clash.exclude(pk=self.instance.pk)
            if clash.exists():
                raise serializers.ValidationError({"code": "الكود مستخدم بالفعل في دليل حسابات هذه الشركة."})
        # الحساب الفرعي يأخذ نوع أبيه: حساب أصول لا يُدرج تحت خصوم.
        # الفحص عند تغيير الأب أو النوع فقط، فلا يعطّل تعديل اسم حساب قديم.
        if "parent" in attrs or "kind" in attrs or self.instance is None:
            parent = attrs.get("parent", getattr(self.instance, "parent", None))
            kind = attrs.get("kind", getattr(self.instance, "kind", None))
            if parent is not None and kind and parent.kind != kind:
                raise serializers.ValidationError({"kind": "نوع الحساب الفرعي لازم يطابق نوع الحساب الأب."})
        # تصنيف اختاره المستخدم بنفسه: يمسح علامة «تقديري»، فالقاعدة
        # المستنتجة من الاسم لم تعد هي المصدر.
        if "statement_class" in attrs:
            attrs["statement_class_estimated"] = False
        return attrs

    def validate_parent(self, value):
        company = self._company()
        if value is not None and company is not None and value.company_id != company.pk:
            raise serializers.ValidationError("الحساب الأب من شركة أخرى.")
        if value is not None and self.instance is not None:
            # لا دوران: الحساب لا يصبح ابنًا لنفسه ولا لأحد أبنائه.
            if value.pk == self.instance.pk:
                raise serializers.ValidationError("لا يمكن أن يكون الحساب أبًا لنفسه.")
            if value.pk in self.instance.descendant_ids():
                raise serializers.ValidationError(
                    "لا يمكن أن يصبح الحساب الفرعي أبًا لحسابه الأعلى — هذا يُنشئ دورانًا في الشجرة."
                )
        return value

    class Meta:
        model = ChartOfAccount
        fields = [
            "id",
            "company",
            "code",
            "name_ar",
            "name_en",
            "kind",
            "parent",
            "is_active",
            "statement_class",
            "statement_class_estimated",
            "suggested_statement_class",
            "control_role",
        ]
        read_only_fields = ["company", "statement_class_estimated", "suggested_statement_class", "control_role"]


class AccountingSettingsSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    """ربط حسابات الشركة — الحقول الثلاثة هي ما تعتمده خدمات النقل."""

    unbilled_revenue_account_code = serializers.CharField(
        source="unbilled_revenue_account.code", read_only=True, default=None
    )
    unbilled_revenue_account_name = serializers.CharField(
        source="unbilled_revenue_account.name_ar", read_only=True, default=None
    )
    unbilled_receivable_account_code = serializers.CharField(
        source="unbilled_receivable_account.code", read_only=True, default=None
    )
    unbilled_receivable_account_name = serializers.CharField(
        source="unbilled_receivable_account.name_ar", read_only=True, default=None
    )
    transport_cost_account_code = serializers.CharField(
        source="transport_cost_account.code", read_only=True, default=None
    )
    transport_cost_account_name = serializers.CharField(
        source="transport_cost_account.name_ar", read_only=True, default=None
    )
    expired_package_revenue_account_code = serializers.CharField(
        source="expired_package_revenue_account.code", read_only=True, default=None
    )
    expired_package_revenue_account_name = serializers.CharField(
        source="expired_package_revenue_account.name_ar", read_only=True, default=None
    )
    owner_payable_account_code = serializers.CharField(
        source="owner_payable_account.code", read_only=True, default=None
    )
    owner_payable_account_name = serializers.CharField(
        source="owner_payable_account.name_ar", read_only=True, default=None
    )
    owner_wht_account_code = serializers.CharField(source="owner_wht_account.code", read_only=True, default=None)
    owner_wht_account_name = serializers.CharField(source="owner_wht_account.name_ar", read_only=True, default=None)
    owner_insurance_account_code = serializers.CharField(
        source="owner_insurance_account.code", read_only=True, default=None
    )
    owner_insurance_account_name = serializers.CharField(
        source="owner_insurance_account.name_ar", read_only=True, default=None
    )
    owner_savings_account_code = serializers.CharField(
        source="owner_savings_account.code", read_only=True, default=None
    )
    owner_savings_account_name = serializers.CharField(
        source="owner_savings_account.name_ar", read_only=True, default=None
    )
    accrued_expense_account_code = serializers.CharField(
        source="accrued_expense_account.code", read_only=True, default=None
    )
    accrued_expense_account_name = serializers.CharField(
        source="accrued_expense_account.name_ar", read_only=True, default=None
    )
    lc_margin_account_code = serializers.CharField(source="lc_margin_account.code", read_only=True, default=None)
    lc_margin_account_name = serializers.CharField(source="lc_margin_account.name_ar", read_only=True, default=None)
    medical_claims_provision_account_code = serializers.CharField(
        source="medical_claims_provision_account.code", read_only=True, default=None
    )
    medical_claims_provision_account_name = serializers.CharField(
        source="medical_claims_provision_account.name_ar", read_only=True, default=None
    )
    export_cost_account_code = serializers.CharField(source="export_cost_account.code", read_only=True, default=None)
    export_cost_account_name = serializers.CharField(source="export_cost_account.name_ar", read_only=True, default=None)
    trip_expense_account_code = serializers.CharField(source="trip_expense_account.code", read_only=True, default=None)
    trip_expense_account_name = serializers.CharField(
        source="trip_expense_account.name_ar", read_only=True, default=None
    )
    cheques_under_collection_account_code = serializers.CharField(
        source="cheques_under_collection_account.code", read_only=True, default=None
    )
    cheques_under_collection_account_name = serializers.CharField(
        source="cheques_under_collection_account.name_ar", read_only=True, default=None
    )
    interest_expense_accounts = serializers.PrimaryKeyRelatedField(
        many=True, required=False, queryset=ChartOfAccount.objects.all()
    )
    # حسابا المراقبة (بند ٤): العملاء والموردون. فارغان = 1100/2000، فلا
    # يتغير شيء على الشركات القائمة.
    customer_control_account_code = serializers.CharField(
        source="customer_control_account.code", read_only=True, default=None
    )
    customer_control_account_name = serializers.CharField(
        source="customer_control_account.name_ar", read_only=True, default=None
    )
    supplier_control_account_code = serializers.CharField(
        source="supplier_control_account.code", read_only=True, default=None
    )
    supplier_control_account_name = serializers.CharField(
        source="supplier_control_account.name_ar", read_only=True, default=None
    )

    class Meta:
        model = AccountingSettings
        fields = [
            "id",
            "company",
            "unbilled_revenue_account",
            "unbilled_revenue_account_code",
            "unbilled_revenue_account_name",
            "unbilled_receivable_account",
            "unbilled_receivable_account_code",
            "unbilled_receivable_account_name",
            "transport_cost_account",
            "transport_cost_account_code",
            "transport_cost_account_name",
            "expired_package_revenue_account",
            "expired_package_revenue_account_code",
            "expired_package_revenue_account_name",
            "cheques_under_collection_account",
            "cheques_under_collection_account_code",
            "cheques_under_collection_account_name",
            "owner_payable_account",
            "owner_payable_account_code",
            "owner_payable_account_name",
            "owner_wht_account",
            "owner_wht_account_code",
            "owner_wht_account_name",
            "owner_insurance_account",
            "owner_insurance_account_code",
            "owner_insurance_account_name",
            "owner_savings_account",
            "owner_savings_account_code",
            "owner_savings_account_name",
            "accrued_expense_account",
            "accrued_expense_account_code",
            "accrued_expense_account_name",
            "lc_margin_account",
            "lc_margin_account_code",
            "lc_margin_account_name",
            "medical_claims_provision_account",
            "medical_claims_provision_account_code",
            "medical_claims_provision_account_name",
            "export_cost_account",
            "export_cost_account_code",
            "export_cost_account_name",
            "trip_expense_account",
            "trip_expense_account_code",
            "trip_expense_account_name",
            # حسابات مصروف الفائدة لتغطية الفائدة (مفتاح interest_expense_accounts):
            # فارغة = مطابقة بالاسم في التقارير.
            "interest_expense_accounts",
            "leave_provision_account",
            "leave_provision_expense_account",
            "shortage_receivable_account",
            # حسابا المراقبة الأساسيان — إعداد على مستوى الشركة مع fallback.
            "customer_control_account",
            "customer_control_account_code",
            "customer_control_account_name",
            "supplier_control_account",
            "supplier_control_account_code",
            "supplier_control_account_name",
            # مكافآت · علاوات · بدل عطلات: مصروف ومستحق لكل نوع (٢٨/١٢/٢٠٢٦).
            "bonus_expense_account",
            "bonus_payable_account",
            "salary_increase_expense_account",
            "salary_increase_payable_account",
            "holiday_allowance_expense_account",
            "holiday_allowance_payable_account",
            "default_payment_terms_days",
            "max_line_discount_pct",
            "logistics_payout_approval_threshold",
            "owner_wht_rate",
            "updated_at",
        ]
        read_only_fields = ["company", "updated_at"]

    def validate(self, attrs):
        company = self._company() or getattr(self.instance, "company", None)
        for field, kind in AccountingSettings.EXPECTED_KINDS.items():
            account = attrs.get(field, getattr(self.instance, field, None))
            if account is None:
                continue
            if company is not None and account.company_id != company.pk:
                raise serializers.ValidationError({field: "الحساب المحاسبي يجب أن يتبع نفس الشركة."})
            if account.kind != kind:
                label = ChartOfAccount.Kind(kind).label
                raise serializers.ValidationError(
                    {field: f"الحساب {account.code} نوعه {account.get_kind_display()} — المطلوب حساب {label}."}
                )
        # حسابات مصروف الفائدة: كلها مصروفات من نفس الشركة. الربط هو مصدر
        # المقام في تغطية الفائدة، فحساب إيراد أو أصل هنا يقلب النسبة.
        for account in attrs.get("interest_expense_accounts", []):
            if company is not None and account.company_id != company.pk:
                raise serializers.ValidationError(
                    {"interest_expense_accounts": "الحساب المحاسبي يجب أن يتبع نفس الشركة."}
                )
            if account.kind != ChartOfAccount.Kind.EXPENSE:
                raise serializers.ValidationError(
                    {
                        "interest_expense_accounts": (
                            f"الحساب {account.code} نوعه {account.get_kind_display()} — "
                            "مصروف الفائدة يُربط بحسابات المصروفات فقط."
                        )
                    }
                )
        return attrs


class JournalLineSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    account_code = serializers.CharField(source="account.code", read_only=True)
    account_name = serializers.CharField(source="account.name_ar", read_only=True)
    cost_center_code = serializers.CharField(source="cost_center.code", read_only=True)
    cost_center_name = serializers.CharField(source="cost_center.name", read_only=True)
    # طرف السطر: عمودان في القاعدة (عميل/مورّد) وثلاثة حقول للقراءة —
    # الشاشة تحتاج نوع الطرف ومعرّفه واسمه معًا بلا معرفة الجدول.
    partner_kind = serializers.CharField(read_only=True)
    partner_id = serializers.IntegerField(read_only=True, allow_null=True)
    partner_name = serializers.CharField(read_only=True)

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
            "customer",
            "supplier",
            "partner_kind",
            "partner_id",
            "partner_name",
        ]


class JournalEntrySerializer(DisplayNumberMixin, CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    lines = JournalLineSerializer(many=True, read_only=True)
    total_debit = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    total_credit = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    currency_code = serializers.CharField(source="currency.code", read_only=True)
    # عمود «المصدر» في شاشة القيود: التسمية العربية لنوع المصدر (لا الكود
    # الخام)، ونوع المستند الأصلي، ورقمه ليُفتح برابط. الأنواع بلا مستند
    # (قيد يدوي/إقفال/إعادة تقييم) ترجع تسميتها بلا رقم ولا نوع مستند.
    source_label = serializers.SerializerMethodField()
    source_document_type = serializers.SerializerMethodField()
    source_number = serializers.SerializerMethodField()
    # طرف القيد (عميل/مورّد) من مستنده الأصلي: السطر لا يحمل طرفًا،
    # والمستند هو مصدر النسبة. None حين لا مستند أو لا طرف له.
    partner_name = serializers.SerializerMethodField()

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
            "source_label",
            "source_document_type",
            "source_number",
            "partner_name",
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
        # العملة وسعر الصرف لا يُعدّلان بعد الإنشاء: تعديلهما يغيّر أساس
        # كل سطور القيد بلا إعادة فحص اتساق المدين/الدائن بالعملة الأجنبية
        # (M-035). القيد المسودة يُرحَّل بأسعاره التي أُنشئ بها.
        read_only_fields = ["id", "company", "number", "status", "created_at", "currency", "exchange_rate"]

    def get_source_label(self, obj):
        return source_label(obj.source_type)

    def get_source_document_type(self, obj):
        return document_type(obj.source_type)

    def get_source_number(self, obj):
        """رقم المستند الأصلي: من دفعة الصفحة إن حُسبت، وإلا لقيد واحد."""
        numbers = self.context.get("source_numbers")
        if numbers is None:
            numbers = resolve_source_numbers([obj])
        return numbers.get((obj.source_type, obj.source_id), "")

    def get_partner_name(self, obj):
        """طرف القيد: من مستنده الأصلي، أو من سطوره حين لا مستند.

        تُقرأ أطراف الصفحة كلها باستعلام واحد لكل نوع مصدر (نمط
        `resolve_source_numbers`) وتُحفظ على المُسلسِل، فلا استعلام لكل صف.
        وإن لم يكن للمستند طرف (قيد يدوي، أو مصدر بلا طرف) يُعرض طرف
        السطور إن كان واحدًا لا لبس فيه.
        """
        cache = getattr(self, "_partner_names", None)
        if cache is None:
            parent = getattr(self, "parent", None)
            page = parent.instance if parent is not None and getattr(parent, "many", False) else None
            cache = resolve_source_partners(page if page is not None else [obj])
            self._partner_names = cache
        key = ((obj.source_type or "").strip(), (obj.source_id or "").strip())
        return cache.get(key) or self._line_partner_name(obj)

    @staticmethod
    def _line_partner_name(obj):
        """اسم طرف السطور إن كان طرفًا واحدًا فقط؛ تعدد الأطراف يرجع None
        (الشاشة تعرض طرف كل سطر بنفسه، فلا يُختار اسم من بينها)."""
        names = {(line.partner_name or "").strip() for line in obj.lines.all()}
        names.discard("")
        return names.pop() if len(names) == 1 else None


class JournalLineInputSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    account = serializers.IntegerField()
    debit = serializers.DecimalField(max_digits=15, decimal_places=2, default=0)
    credit = serializers.DecimalField(max_digits=15, decimal_places=2, default=0)
    description = serializers.CharField(required=False, allow_blank=True, default="", max_length=500)
    # مركز التكلفة اختياري — يُعرض في نموذج القيد اليدوي لخطوط المصروفات.
    cost_center = serializers.IntegerField(required=False, allow_null=True, default=None)
    # طرف السطر (اختياري): عميل أو مورّد من دليل الأطراف — طرف واحد لا اثنان.
    customer = serializers.IntegerField(required=False, allow_null=True, default=None)
    supplier = serializers.IntegerField(required=False, allow_null=True, default=None)

    def validate(self, attrs):
        attrs = super().validate(attrs)
        if attrs.get("customer") and attrs.get("supplier"):
            raise serializers.ValidationError("السطر يحمل عميلًا ومورّدًا معًا — طرف واحد لكل سطر.")
        return attrs


class JournalCreateSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    company = serializers.IntegerField()
    entry_date = serializers.DateField()
    description = serializers.CharField(required=False, allow_blank=True, default="", max_length=500)
    # لا source_type/source_id من العميل: القيد اليدوي لا ينتحل
    # مصدرًا نظاميًا (closing/revaluation/...) فيتجاوز قفل الإقرار
    # أو يُستبعد من قائمة الدخل (CF-01).
    lines = JournalLineInputSerializer(many=True)


class RecurringJournalTemplateLineSerializer(serializers.ModelSerializer):
    account_code = serializers.CharField(source="account.code", read_only=True)

    class Meta:
        model = RecurringJournalTemplateLine
        fields = ["id", "account", "account_code", "side", "amount", "note"]


class RecurringJournalTemplateSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    """قالب قيد متكرر ببنوده — البنود تُكتب مع القالب في طلب واحد."""

    lines = RecurringJournalTemplateLineSerializer(many=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)

    class Meta:
        model = RecurringJournalTemplate
        fields = [
            "id",
            "company",
            "branch",
            "branch_name",
            "name",
            "description",
            "frequency",
            "start_date",
            "end_date",
            "day_of_month",
            "weekday",
            "auto_post",
            "is_active",
            "last_generated_on",
            "lines",
        ]
        read_only_fields = ["last_generated_on"]

    def validate_lines(self, lines):
        debit = sum((line["amount"] for line in lines if line.get("side") == "debit"), Decimal("0"))
        credit = sum((line["amount"] for line in lines if line.get("side") == "credit"), Decimal("0"))
        if not lines:
            raise serializers.ValidationError("القالب بلا بنود — أضف سطرًا مدينًا وآخر دائنًا.")
        if debit != credit or debit <= 0:
            raise serializers.ValidationError(
                f"البنود غير متوازنة: مدين {debit} مقابل دائن {credit} — القيد المتكرر يُولَّد متوازنًا فقط."
            )
        return lines

    def create(self, validated_data):
        lines = validated_data.pop("lines", [])
        template = RecurringJournalTemplate.objects.create(**validated_data)
        RecurringJournalTemplateLine.objects.bulk_create(
            [RecurringJournalTemplateLine(template=template, **line) for line in lines]
        )
        return template

    def update(self, instance, validated_data):
        lines = validated_data.pop("lines", None)
        for field, value in validated_data.items():
            setattr(instance, field, value)
        instance.save()
        if lines is not None:
            instance.lines.all().delete()
            RecurringJournalTemplateLine.objects.bulk_create(
                [RecurringJournalTemplateLine(template=instance, **line) for line in lines]
            )
        return instance
