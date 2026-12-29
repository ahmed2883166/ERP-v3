from decimal import Decimal, InvalidOperation

from django.db.models import Sum

from rest_framework import serializers

from core.numbering import number_on_draft_exit
from core.serializers import CompanyScopedRelatedFieldsMixin, DisplayNumberMixin, NonNegativeLineMixin
from warehouses.models import Warehouse

from .models import (
    BillingCollection,
    BillingLine,
    BOQItem,
    Contract,
    ContractAdvance,
    ContractAdvanceRecovery,
    ContractAdvanceRefund,
    ContractPenaltySettlement,
    ContractingInvoiceAdjustment,
    ContractingInvoiceAdjustmentItem,
    DirectExpense,
    MaterialIssue,
    MaterialIssueReturn,
    MaterialLoss,
    ProjectResourceCost,
    ProgressBilling,
    Project,
    RetentionRelease,
    Subcontractor,
    SubcontractorCertificate,
    SubcontractorCertificateLine,
    SubcontractorContract,
    SubcontractorContractLine,
    SubcontractorPayment,
    SubcontractorRetentionRelease,
)


def assert_company_currency(serializer, data=None):
    """المقاولات بعملة الشركة فقط — لا multi-currency في هذا الموديول.

    الحقول المالية في المشاريع/العقود/المستخلصات/مستخلصات مقاولي الباطن
    بلا حقل عملة، فأي طلب يرسل عملة أخرى (أو سعر صرف غير 1) كان يُهمَل
    ويُسجَّل المبلغ بعملة الشركة كأنه هو — رقم صحيح الشكل وخاطئ المعنى.
    """
    if data is None:
        request = serializer.context.get("request")
        data = getattr(request, "data", None)
        if data is None:
            data = getattr(serializer, "initial_data", None)
    if not isinstance(data, dict):
        return data
    raw_currency = data.get("currency")
    raw_rate = data.get("exchange_rate")
    request = serializer.context.get("request")
    company = None
    if request is not None:
        from core.permissions import company_from_request

        company = company_from_request(request)
    if company is None:
        return data
    company_currency = company.currency_id
    if raw_currency not in (None, ""):
        try:
            same = int(raw_currency) == int(company_currency)
        except (TypeError, ValueError):
            same = str(raw_currency).strip() == str(getattr(company.currency, "code", "")).strip()
        if not same:
            raise serializers.ValidationError(
                {
                    "currency": "المقاولات تُسجَّل بعملة الشركة فقط — لا تدعم عملة أخرى. "
                    "حوّل المبلغ إلى عملة الشركة قبل الإدخال."
                }
            )
    if raw_rate not in (None, ""):
        # مقارنة رقمية لا نصية: "1" و"1.0" و"1.00" و"1.000" كلها سعر صرف 1.
        try:
            rate = Decimal(str(raw_rate).strip())
        except (InvalidOperation, ValueError):
            raise serializers.ValidationError({"exchange_rate": "سعر الصرف غير صالح."})
        if not rate.is_finite() or rate != 1:
            raise serializers.ValidationError(
                {"exchange_rate": "سعر الصرف غير مدعوم في المقاولات — المبالغ بعملة الشركة فقط."}
            )
    # الحقلان مقبولان بالقيمة المسموحة لكن المسلسل قد لا يعرّفهما، فيرفضهما
    # فحص «حقل غير معروف». نشيلهما من نسخة الحمولة بعد التحقق منهما.
    accepted = [
        key for key, value in (("currency", raw_currency), ("exchange_rate", raw_rate)) if value not in (None, "")
    ]
    return _without_passthrough_keys(serializer, data, accepted)


def _without_passthrough_keys(serializer, data, keys):
    """نسخة من الحمولة بلا المفاتيح المقبولة غير المعرَّفة في المسلسل."""
    fields = getattr(serializer, "fields", None) or {}
    removable = [key for key in keys if key in data and key not in fields]
    if not removable:
        return data
    if hasattr(data, "copy"):
        data = data.copy()
    else:
        data = dict(data)
    for key in removable:
        data.pop(key, None)
    return data


# حالات المستخلص التي تعني أن أرقامها رُحّلت فعلًا (أو صارت مستحقة):
# بعدها لا يُعدَّل ما يغيّر أساسها (عميل المشروع، فرعه، ميزانيته، قيمة
# العقد، كمية/سعر بند المقايسة). المسودة والمعكوس لا تُجمّدان شيئًا.
_POSTED_BILLING_STATUSES = ("SUBMITTED", "APPROVED", "PAID")


def _has_posted_billings(**filters):
    from .models import ProgressBilling

    return ProgressBilling.objects.filter(**filters).exclude(status__in=("DRAFT", "REVERSED")).exists()


def _project_is_frozen(project):
    """مشروع فيه مستندات مرحّلة: هويته وميزانيته لا تتغير بعدها."""
    from .models import SubcontractorCertificate

    if _has_posted_billings(project=project):
        return True
    return SubcontractorCertificate.objects.filter(contract__project=project, status="APPROVED").exists()


class CompanyCurrencyGuardMixin:
    """فحص العملة على الطلب الخام قبل أن يرفض DRF الحقل كغير معروف."""

    def to_internal_value(self, data):
        data = assert_company_currency(self, data)
        return super().to_internal_value(data)


class ProjectSerializer(CompanyCurrencyGuardMixin, CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    # الميزانية لا تكون سالبة، والمشروع لا ينتهي قبل أن يبدأ — الرفض
    # 400 برسالة عربية وقت الحفظ، لا قبولًا صامتًا لقيمة مستحيلة.
    budget = serializers.DecimalField(
        max_digits=15,
        decimal_places=2,
        required=False,
        min_value=Decimal("0"),
        error_messages={"min_value": "ميزانية المشروع لا تكون سالبة."},
    )
    client_name = serializers.CharField(source="client.name", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True, default=None)

    class Meta:
        model = Project
        fields = [
            "id",
            "company",
            "branch",
            "branch_name",
            "name",
            "client",
            "client_name",
            "location",
            "start_date",
            "end_date",
            "budget",
            "budget_enforcement",
            "status",
        ]
        read_only_fields = ["company"]

    # انتقالات حالة المشروع المسموحة: لا قفز من تخطيط إلى مكتمل ولا
    # عودة من حالة نهائية.
    STATUS_TRANSITIONS = {
        "PLANNING": {"ACTIVE", "CANCELLED"},
        "ACTIVE": {"ON_HOLD", "COMPLETED", "CANCELLED"},
        "ON_HOLD": {"ACTIVE", "CANCELLED"},
        "COMPLETED": set(),
        "CANCELLED": set(),
    }

    def validate(self, attrs):
        status = attrs.get("status")
        if status is not None and self.instance is not None and status != self.instance.status:
            allowed = self.STATUS_TRANSITIONS.get(self.instance.status, set())
            if status not in allowed:
                raise serializers.ValidationError(
                    {"status": f"لا يمكن الانتقال من حالة «{self.instance.get_status_display()}» إلى «{status}»."}
                )
        # مشروع بدأ ترحيل مستنداته: العميل والفرع والميزانية أساس ما
        # رُحّل عليه (ذمم العميل، فرع القيود، حارس تجاوز الموازنة)،
        # فتغييرها بأثر رجعي يجعل التقارير تخالف قيودها.
        if self.instance is not None and _project_is_frozen(self.instance):
            frozen = {"client", "branch", "budget"}.intersection(attrs)
            if frozen:
                raise serializers.ValidationError(
                    "المشروع عليه مستندات مرحّلة — لا يمكن تعديل العميل أو الفرع أو الميزانية بعدها."
                )
        branch = attrs.get("branch", getattr(self.instance, "branch", None))
        if branch is not None:
            company = getattr(self.instance, "company", None)
            if company is None:
                request = self.context.get("request")
                company = getattr(getattr(request, "user", None), "company", None)
            if company is not None and branch.company_id != company.pk:
                raise serializers.ValidationError({"branch": "الفرع يجب أن يتبع نفس الشركة."})
        start = attrs.get("start_date", getattr(self.instance, "start_date", None))
        end = attrs.get("end_date", getattr(self.instance, "end_date", None))
        if start and end and end < start:
            raise serializers.ValidationError({"end_date": "تاريخ النهاية لا يسبق تاريخ البداية."})
        return attrs


class ContractSerializer(
    DisplayNumberMixin, CompanyCurrencyGuardMixin, CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer
):
    project_name = serializers.CharField(source="project.name", read_only=True)
    # قيمة العقد ومحجوز الضمان: لا سالب ولا نسبة فوق 100%.
    amount = serializers.DecimalField(
        max_digits=15,
        decimal_places=2,
        required=False,
        min_value=Decimal("0"),
        error_messages={"min_value": "قيمة العقد لا تكون سالبة."},
    )
    retention_rate = serializers.DecimalField(
        max_digits=5,
        decimal_places=2,
        required=False,
        min_value=Decimal("0"),
        max_value=Decimal("100"),
        error_messages={
            "min_value": "نسبة محجوز الضمان لا تكون سالبة.",
            "max_value": "نسبة محجوز الضمان لا تتجاوز مئة بالمئة.",
        },
    )

    class Meta:
        model = Contract
        fields = [
            "id",
            "company",
            "project",
            "project_name",
            "number",
            "title",
            "amount",
            "retention_rate",
            "late_penalty_rate",
            "late_penalty_cap_pct",
            "actual_delivery_date",
            "retention_due_date",
            "start_date",
            "end_date",
            "status",
        ]
        read_only_fields = ["company", "number"]

    STATUS_TRANSITIONS = {
        "DRAFT": {"ACTIVE", "CANCELLED"},
        "ACTIVE": {"COMPLETED", "CANCELLED"},
        "COMPLETED": set(),
        "CANCELLED": set(),
    }

    def validate(self, attrs):
        """لا عقد ينتهي قبل أن يبدأ — الحقول اختيارية ولا خدمة تتحقق من الترتيب."""
        status = attrs.get("status")
        if status is not None and self.instance is not None and status != self.instance.status:
            allowed = self.STATUS_TRANSITIONS.get(self.instance.status, set())
            if status not in allowed:
                raise serializers.ValidationError(
                    {"status": f"لا يمكن الانتقال من حالة «{self.instance.get_status_display()}» إلى «{status}»."}
                )
            # بوابة إغلاق العقد: لا إنهاء ولا إلغاء وعليه دفعة مقدمة غير
            # مسوّاة في 2140 — عقد يُنهى بمنفَّذ أقل من قيمته لا يبلغ
            # المستخلص الختامي، فيبقى الفرق عالقًا في 2140 بلا مستند.
            if status in (Contract.Status.COMPLETED, Contract.Status.CANCELLED):
                from .services import assert_contract_advances_settled, assert_contract_finally_billed

                label = "إنهاء العقد" if status == Contract.Status.COMPLETED else "إلغاء العقد"
                try:
                    assert_contract_advances_settled(self.instance, label=label)
                    if status == Contract.Status.COMPLETED:
                        assert_contract_finally_billed(self.instance, label=label)
                except ValueError as exc:
                    raise serializers.ValidationError({"status": str(exc)}) from exc
        start = attrs.get("start_date") or getattr(self.instance, "start_date", None)
        end = attrs.get("end_date") or getattr(self.instance, "end_date", None)
        if start and end and end < start:
            raise serializers.ValidationError({"end_date": "تاريخ النهاية لا يسبق تاريخ البداية."})
        # قيمة العقد ومحجوز الضمان هما سقف المستخلصات ومحجوزها؛ تغييرهما
        # بعد ترحيل مستخلص يغيّر أساس أرقام رُحّلت (سقف ومحجوز محسوبان).
        if self.instance is not None and _has_posted_billings(contract=self.instance):
            frozen = {"amount", "retention_rate", "project"}.intersection(attrs)
            if frozen:
                raise serializers.ValidationError("العقد عليه مستخلصات مرحّلة — لا يمكن تعديل قيمته أو نسبته أو مشروعه.")
        return attrs

    def create(self, validated_data):
        contract = super().create(validated_data)
        number_on_draft_exit(contract, "contract_counter", "CT")
        return contract

    def update(self, instance, validated_data):
        # قيمة العقد لا تنزل تحت ما اعتُمد من مستخلصات: تخفيض عقد 100,000
        # إلى 30,000 بعد اعتماد مستخلص 40,000 يجعل المعتمد يتجاوز قيمة
        # العقد ويفصل المستندات المرحّلة عن سندها بلا أثر.
        if "amount" in validated_data and validated_data["amount"] != instance.amount:
            approved = ProgressBilling.objects.filter(contract=instance).exclude(
                status__in=(ProgressBilling.Status.DRAFT, ProgressBilling.Status.REVERSED)
            ).aggregate(total=Sum("amount"))["total"] or Decimal("0")
            if validated_data["amount"] < approved:
                raise serializers.ValidationError(
                    {
                        "amount": (
                            f"قيمة العقد لا تنزل تحت المعتمد من المستخلصات ({approved}) — اعكس المستخلص أو ارفع القيمة."
                        )
                    }
                )
        previous_rate = instance.retention_rate
        contract = super().update(instance, validated_data)
        number_on_draft_exit(contract, "contract_counter", "CT")
        # نسبة المحجوز الجديدة تسري على المستخلصات المسودة: المرحّل محمي
        # بقفل ``validate`` أعلاه، أما المسودة فلم تُرحَّل ولم تلتزم بشيء —
        # لو بقيت على النسبة القديمة لرفضها حارس الاعتماد (نسبة أقل من نسبة
        # العقد) وبقيت محبوسة يحتاج المستخدم لتعديلها بيده.
        if contract.retention_rate != previous_rate:
            ProgressBilling.objects.filter(contract=contract, status=ProgressBilling.Status.DRAFT).update(
                retention_rate=contract.retention_rate
            )
        return contract


class BOQItemSerializer(
    NonNegativeLineMixin, CompanyCurrencyGuardMixin, CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer
):
    total = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)

    def validate(self, attrs):
        attrs = super().validate(attrs)
        # كمية البند وسعره أساس كميات المستخلصات المنفَّذة وأسعار سطورها،
        # وأساس سطور عقود مقاولي الباطن. تغييرهما بعد ترحيل مستخلص (أو
        # بعد سريان عقد باطن) يغيّر أرقامًا رُحّلت.
        # الكمية ليست هنا: رفعها لا يبطل أرقامًا رُحّلت، وتخفيضها تحت
        # المنفَّذ يمنعه BOQItemViewSet.perform_update (دفعة 7) برسالة أدق.
        item = self.instance
        if item is not None and {"unit_price", "project"}.intersection(attrs):
            from .models import BillingLine, SubcontractorContractLine

            posted_billing_line = (
                BillingLine.objects.filter(boq_item=item).exclude(billing__status__in=("DRAFT", "REVERSED")).exists()
            )
            live_sub_line = (
                SubcontractorContractLine.objects.filter(boq_item=item)
                .exclude(contract__status__in=("DRAFT", "CANCELLED"))
                .exists()
            )
            if posted_billing_line or live_sub_line:
                raise serializers.ValidationError(
                    "بند المقايسة مستخدم في مستخلص مرحّل أو عقد مقاول باطن ساري — لا يمكن تعديل سعره أو مشروعه."
                )
        # مقاولات ١٠ (دفعة ٣): مجموع المقايسة لا يتجاوز قيمة عقود
        # المشروع غير الملغاة إن وُجدت — مقايسة 2,000,000 على عقد
        # 1,000,000 كانت تُحفظ صامتة. بلا عقد بعد لا سقف (مقايسة أولى).
        project = attrs.get("project", getattr(item, "project", None))
        if project is not None:
            from decimal import Decimal as _D

            from django.db.models import Sum as _Sum

            from .models import BOQItem as _BOQ
            from .models import Contract as _Contract

            contract_total = _Contract.objects.filter(project=project).exclude(
                status=_Contract.Status.CANCELLED
            ).aggregate(total=_Sum("amount"))["total"] or _D("0")
            if contract_total > 0:
                quantity = attrs.get("quantity", getattr(item, "quantity", _D("0")))
                unit_price = attrs.get("unit_price", getattr(item, "unit_price", _D("0")))
                others = _BOQ.objects.filter(project=project)
                if item is not None:
                    others = others.exclude(pk=item.pk)
                others_total = sum((row.quantity * row.unit_price for row in others), _D("0"))
                if others_total + quantity * unit_price > contract_total:
                    raise serializers.ValidationError(
                        f"مجموع المقايسة ({others_total + quantity * unit_price}) يتجاوز قيمة عقود المشروع "
                        f"({contract_total}) — راجع كمية/سعر البند أو قيمة العقد."
                    )
        return attrs

    class Meta:
        model = BOQItem
        fields = [
            "id",
            "company",
            "project",
            "code",
            "description",
            "unit",
            "quantity",
            "unit_price",
            "total",
        ]
        read_only_fields = ["company"]


class SubcontractorSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    supplier_name = serializers.CharField(source="supplier.name", read_only=True)

    class Meta:
        model = Subcontractor
        fields = [
            "id",
            "company",
            "supplier",
            "supplier_name",
            "name",
            "phone",
            "specialty",
            "tax_number",
            "is_active",
        ]
        read_only_fields = ["company"]


class SubcontractorContractLineSerializer(
    NonNegativeLineMixin, CompanyCurrencyGuardMixin, CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer
):
    total = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    boq_code = serializers.CharField(source="boq_item.code", read_only=True)

    class Meta:
        model = SubcontractorContractLine
        fields = [
            "id",
            "contract",
            "boq_item",
            "boq_code",
            "description",
            "unit",
            "quantity",
            "unit_price",
            "total",
        ]
        extra_kwargs = {"contract": {"required": False}}

    def validate(self, attrs):
        # بند المقايسة تابع للمشروع نفسه: بند من مشروع آخر كان يمرّ
        # بالمعرّف ويُحسب ضمن عقد مشروع لا يخصه (والفرع يتبع المشروع).
        contract = attrs.get("contract", getattr(self.instance, "contract", None))
        boq_item = attrs.get("boq_item", getattr(self.instance, "boq_item", None))
        if contract is not None and boq_item is not None and boq_item.project_id != contract.project_id:
            raise serializers.ValidationError({"boq_item": "بند المقايسة يخص مشروعًا آخر غير مشروع العقد."})
        return attrs


class SubcontractorContractSerializer(
    DisplayNumberMixin,
    CompanyCurrencyGuardMixin,
    CompanyScopedRelatedFieldsMixin,
    serializers.ModelSerializer,
):
    subcontractor_name = serializers.CharField(source="subcontractor.name", read_only=True)
    project_name = serializers.CharField(source="project.name", read_only=True)
    lines = SubcontractorContractLineSerializer(many=True, required=False)
    outstanding = serializers.SerializerMethodField()

    class Meta:
        model = SubcontractorContract
        fields = [
            "id",
            "company",
            "subcontractor",
            "subcontractor_name",
            "project",
            "project_name",
            "number",
            "title",
            "amount",
            "retention_rate",
            "start_date",
            "end_date",
            "status",
            "lines",
            "outstanding",
        ]
        read_only_fields = ["company", "outstanding", "number"]

    def validate(self, attrs):
        # عقد خرج من المسودة لا يعود إليها: العودة تجعل حذفه مسموحًا
        # (الحذف للمسودة وحدها) فيُمسح شهاداته ودفعاته بقاعدة CASCADE
        # وتبقى قيودها في الدفتر بلا مستند.
        new_status = attrs.get("status")
        if (
            self.instance is not None
            and self.instance.status != SubcontractorContract.Status.DRAFT
            and new_status == SubcontractorContract.Status.DRAFT
        ):
            raise serializers.ValidationError(
                {"status": "لا يمكن إرجاع عقد خرج من المسودة إلى مسودة — ألغِه أو أنهه بدلًا من ذلك."}
            )
        # مجموع بنود عقد مقاول الباطن يجب أن يطابق قيمة العقد:
        # عند إرسال البنود مع العقد، أو عند تغيير القيمة وبنود
        # قائمة، أو عند خروج العقد من المسودة ببنود قائمة.
        lines = attrs.get("lines")
        amount = attrs.get("amount", getattr(self.instance, "amount", None))
        status = attrs.get("status", getattr(self.instance, "status", SubcontractorContract.Status.DRAFT))
        if lines is not None:
            total = sum(
                (Decimal(str(line.get("quantity", 0))) * Decimal(str(line.get("unit_price", 0))) for line in lines),
                Decimal("0"),
            )
            if amount is not None and total != amount:
                raise serializers.ValidationError(f"مجموع بنود العقد ({total}) لا يطابق قيمة العقد ({amount}).")
            # بند المقايسة تابع لمشروع العقد نفسه — والفرع يتبع المشروع،
            # فبند من مشروع آخر يخلط بنود مشروعين في عقد واحد.
            project = attrs.get("project", getattr(self.instance, "project", None))
            if project is not None:
                for line in lines:
                    boq_item = line.get("boq_item") if isinstance(line, dict) else None
                    if boq_item is not None and boq_item.project_id != project.pk:
                        raise serializers.ValidationError({"lines": "بند مقايسة يخص مشروعًا آخر غير مشروع العقد."})
        elif self.instance is not None and self.instance.lines.exists():
            if "amount" in attrs or status != SubcontractorContract.Status.DRAFT:
                total = sum((line.total for line in self.instance.lines.all()), Decimal("0"))
                if amount is not None and total != amount:
                    raise serializers.ValidationError(f"مجموع بنود العقد ({total}) لا يطابق قيمة العقد ({amount}).")
        # قيمة العقد لا تنزل تحت الأعمال المعتمدة فعلًا: عقد بلا بنود كانت
        # قيمته تُخفَّض إلى ما دون شهادات معتمدة عليه، فصار المستند يقول إن
        # العقد أصغر من الأعمال التي اعتُمدت عليه (M-022).
        if self.instance is not None and "amount" in attrs and amount is not None:
            from .services import approved_certificates_total

            approved = approved_certificates_total(self.instance)
            if Decimal(str(amount)) < approved:
                raise serializers.ValidationError(
                    {"amount": f"قيمة العقد لا تقل عن الأعمال المعتمدة على العقد ({approved})."}
                )
        return attrs

    def get_outstanding(self, obj):
        from .services import subcontractor_outstanding

        return str(subcontractor_outstanding(obj.company, obj))

    def create(self, validated_data):
        lines = validated_data.pop("lines", [])
        contract = super().create(validated_data)
        for line in lines:
            SubcontractorContractLine.objects.create(contract=contract, **line)
        number_on_draft_exit(contract, "subcontractor_contract_counter", "SC")
        return contract

    def update(self, instance, validated_data):
        lines = validated_data.pop("lines", None)
        if lines is not None and instance.status != SubcontractorContract.Status.DRAFT:
            raise serializers.ValidationError("لا يمكن تعديل بنود عقد غير مسودة.")
        contract = super().update(instance, validated_data)
        if lines is not None:
            contract.lines.all().delete()
            for line in lines:
                SubcontractorContractLine.objects.create(contract=contract, **line)
        number_on_draft_exit(contract, "subcontractor_contract_counter", "SC")
        return contract


class SubcontractorPaymentSerializer(
    DisplayNumberMixin,
    CompanyCurrencyGuardMixin,
    CompanyScopedRelatedFieldsMixin,
    serializers.ModelSerializer,
):
    contract_number = serializers.CharField(source="contract.display_number", read_only=True)
    subcontractor_name = serializers.CharField(source="contract.subcontractor.name", read_only=True)
    certified_amount = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    # قيد الدفعة هو قيد حركة الخزينة المرتبطة بها (post_treasury_transaction)،
    # وليس قيدًا بمصدر منفصل — فيُقرأ من الحركة.
    journal_entry = serializers.SerializerMethodField()
    journal_number = serializers.SerializerMethodField()

    class Meta:
        model = SubcontractorPayment
        fields = [
            "id",
            "company",
            "branch",
            "contract",
            "contract_number",
            "subcontractor_name",
            "certificate",
            "treasury_account",
            "treasury_transaction",
            "reversal_transaction",
            "number",
            "payment_date",
            "amount",
            "retention_held",
            "certified_amount",
            "journal_entry",
            "journal_number",
            "notes",
            "status",
        ]
        read_only_fields = [
            "company",
            "treasury_transaction",
            "reversal_transaction",
            "number",
            "status",
        ]

    def get_journal_entry(self, obj):
        txn = obj.treasury_transaction
        return txn.journal_entry_id if txn is not None else None

    def get_journal_number(self, obj):
        txn = obj.treasury_transaction
        entry = txn.journal_entry if txn is not None else None
        return entry.number if entry is not None else None

    def validate(self, attrs):
        # الشهادة من عقد الدفعة نفسه — شهادة عقد آخر كانت تُسدَّد من
        # مستحق عقد لا يخصها (والخدمة ترفضها، والرفض هنا أبكر وأوضح).
        contract = attrs.get("contract", getattr(self.instance, "contract", None))
        certificate = attrs.get("certificate", getattr(self.instance, "certificate", None))
        if contract is not None and certificate is not None and certificate.contract_id != contract.pk:
            raise serializers.ValidationError({"certificate": "الشهادة تخص عقدًا آخر غير عقد الدفعة."})
        return attrs


class SubcontractorRetentionReleaseSerializer(
    DisplayNumberMixin,
    CompanyCurrencyGuardMixin,
    CompanyScopedRelatedFieldsMixin,
    serializers.ModelSerializer,
):
    """صرف محجوز ضمان مقاول باطن — إنشاء عبر الخدمة وقراءة فقط بعدها."""

    contract_number = serializers.CharField(source="contract.display_number", read_only=True)
    subcontractor_name = serializers.CharField(source="contract.subcontractor.name", read_only=True)
    retention_held = serializers.SerializerMethodField()

    class Meta:
        model = SubcontractorRetentionRelease
        fields = [
            "id",
            "company",
            "branch",
            "contract",
            "contract_number",
            "subcontractor_name",
            "treasury_account",
            "treasury_transaction",
            "number",
            "release_date",
            "amount",
            "retention_held",
            "notes",
            "created_at",
        ]
        read_only_fields = ["company", "branch", "treasury_transaction", "number", "created_at"]

    def get_retention_held(self, obj):
        from .services import subcontractor_retention_held

        return str(subcontractor_retention_held(obj.contract))


class SubcontractorCertificateLineSerializer(
    CompanyCurrencyGuardMixin, CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer
):
    """بند شهادة مقاول باطن — يُدخل من الشاشة/API مع الشهادة نفسها.

    الخدمة (create_subcontractor_certificate) كانت تدعم البنود منذ
    M-025، لكن السيريالايزر كان بلا حقل lines والـViewSet لا يمررها،
    فشهادة عقد ببنود تُرفض عند الاعتماد بلا أي طريق لإدخال بنودها.
    """

    amount = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    contract_line_description = serializers.CharField(source="contract_line.description", read_only=True)

    class Meta:
        model = SubcontractorCertificateLine
        fields = [
            "id",
            "contract_line",
            "contract_line_description",
            "description",
            "quantity",
            "unit_price",
            "amount",
        ]


class SubcontractorCertificateSerializer(
    DisplayNumberMixin,
    CompanyCurrencyGuardMixin,
    CompanyScopedRelatedFieldsMixin,
    serializers.ModelSerializer,
):
    contract_number = serializers.CharField(source="contract.display_number", read_only=True)
    lines = SubcontractorCertificateLineSerializer(many=True, required=False)

    class Meta:
        model = SubcontractorCertificate
        fields = [
            "id",
            "company",
            "contract",
            "contract_number",
            "number",
            "certificate_date",
            "amount",
            "tax_rate",
            "withholding_rate",
            "tax_amount",
            "withholding_amount",
            "retention_amount",
            "notes",
            "status",
            "journal_entry",
            "lines",
        ]
        read_only_fields = [
            "company",
            "number",
            "status",
            "journal_entry",
            "tax_amount",
            "withholding_amount",
            "retention_amount",
        ]


class BillingLineSerializer(CompanyCurrencyGuardMixin, CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    amount = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    boq_code = serializers.CharField(source="boq_item.code", read_only=True)
    boq_description = serializers.CharField(source="boq_item.description", read_only=True)

    class Meta:
        model = BillingLine
        fields = [
            "id",
            "billing",
            "boq_item",
            "boq_code",
            "boq_description",
            "executed_quantity",
            "unit_price",
            "amount",
        ]
        extra_kwargs = {"billing": {"required": False}}

    def validate(self, attrs):
        boq_item = attrs.get("boq_item", getattr(self.instance, "boq_item", None))
        billing = attrs.get("billing", getattr(self.instance, "billing", None))
        if boq_item is not None and billing is not None and boq_item.project_id != billing.project_id:
            raise serializers.ValidationError({"boq_item": "بند المقايسة يخص مشروعًا آخر."})
        unit_price = attrs.get("unit_price", getattr(self.instance, "unit_price", None))
        if boq_item is not None and unit_price is not None and Decimal(str(unit_price)) != boq_item.unit_price:
            raise serializers.ValidationError(
                {"unit_price": f"سعر السطر يجب أن يطابق سعر المقايسة ({boq_item.unit_price})."}
            )
        return attrs


class ProgressBillingSerializer(
    DisplayNumberMixin,
    CompanyCurrencyGuardMixin,
    CompanyScopedRelatedFieldsMixin,
    serializers.ModelSerializer,
):
    project_name = serializers.CharField(source="project.name", read_only=True)
    contract_number = serializers.CharField(source="contract.display_number", read_only=True)
    lines = BillingLineSerializer(many=True, required=False)
    adjustments = serializers.ListField(child=serializers.DictField(), required=False, write_only=True)
    applied_adjustments = serializers.SerializerMethodField()
    collected = serializers.SerializerMethodField()
    outstanding = serializers.SerializerMethodField()
    retention_remaining = serializers.SerializerMethodField()
    collection_state = serializers.SerializerMethodField()

    class Meta:
        model = ProgressBilling
        fields = [
            "id",
            "company",
            "project",
            "project_name",
            "contract",
            "contract_number",
            "kind",
            "number",
            "billing_date",
            "retention_rate",
            "tax_rate",
            "wht_rate",
            "amount",
            "late_penalty_amount",
            "advance_deducted",
            "retention_amount",
            "net_amount",
            "adjustments_total",
            "tax_total",
            "wht_amount",
            "adjustments",
            "applied_adjustments",
            "journal_entry",
            "status",
            "lines",
            "collected",
            "outstanding",
            "retention_remaining",
            "collection_state",
        ]
        read_only_fields = [
            "company",
            "amount",
            "late_penalty_amount",
            "advance_deducted",
            "retention_amount",
            "net_amount",
            "adjustments_total",
            "tax_total",
            "wht_amount",
            "adjustments",
            "applied_adjustments",
            "journal_entry",
            "status",
            "collected",
            "outstanding",
            "retention_remaining",
        ]
        extra_kwargs = {"number": {"required": False}}

    def get_applied_adjustments(self, obj):
        return ContractingInvoiceAdjustmentSerializer(obj.adjustments.all(), many=True).data

    def get_collected(self, obj):
        from .services import billing_collected

        return str(billing_collected(obj))

    def get_outstanding(self, obj):
        from .services import billing_outstanding

        return str(billing_outstanding(obj))

    def get_retention_remaining(self, obj):
        from .services import retention_remaining

        return str(retention_remaining(obj))

    def get_collection_state(self, obj):
        # مقاولات ١٣: «مدفوع» ومحجوزه قائم حالة مضللة — تُعرض صراحة.
        from .services import billing_outstanding, retention_remaining

        if obj.status == obj.Status.PAID and retention_remaining(obj) > 0:
            return "محصّل عدا المحجوز"
        if obj.status in (obj.Status.APPROVED, obj.Status.PAID) and billing_outstanding(obj) <= 0:
            return "محصّل بالكامل"
        return obj.get_status_display()

    def validate_adjustments(self, value):
        for entry in value or []:
            if not isinstance(entry, dict) or entry.get("item") is None:
                raise serializers.ValidationError("كل بند يجب أن يحدد البند (item).")
            amount = entry.get("amount")
            if amount is None:
                continue
            if isinstance(amount, bool):
                raise serializers.ValidationError("مبلغ البند غير صالح — أدخل رقمًا.")
            try:
                parsed = Decimal(str(amount))
            except (InvalidOperation, ValueError, TypeError) as exc:
                raise serializers.ValidationError("مبلغ البند غير صالح — أدخل رقمًا.") from exc
            if not parsed.is_finite():
                raise serializers.ValidationError("مبلغ البند غير صالح — أدخل رقمًا.")
            if parsed < 0:
                raise serializers.ValidationError("مبلغ البند لا يكون سالبًا.")
        return value

    def validate(self, attrs):
        # المستخلص غير المسودة (معتمَد/مدفوع/مقدَّم) له قيد مرحّل:
        # لا نقل لمشروع/عقد آخر ولا تغيير تاريخ أو نسبة محجوز —
        # وإلا اختلف المستند عن قيده وتقارير المشروع (نسبة المحجوز
        # المتغيرة بعد الاعتماد كانت تترك المحجوز المخزَّن مضللًا).
        if self.instance is not None and self.instance.status != ProgressBilling.Status.DRAFT:
            locked = {
                "project": "المشروع",
                "contract": "العقد",
                "kind": "نوع المستخلص",
                "billing_date": "تاريخ المستخلص",
                "retention_rate": "نسبة محجوز الضمان",
                "tax_rate": "نسبة الضريبة",
                "wht_rate": "نسبة الخصم من المنبع",
            }
            for field, label in locked.items():
                if field in attrs:
                    new = attrs[field]
                    old = getattr(self.instance, field)
                    new_id = getattr(new, "pk", new)
                    old_id = getattr(old, "pk", old)
                    if new_id != old_id:
                        raise serializers.ValidationError(
                            {field: f"لا يمكن تغيير {label} لمستخلص غير مسودة — اعكسه أولًا."}
                        )
        project = attrs.get("project", getattr(self.instance, "project", None))
        contract = attrs.get("contract", getattr(self.instance, "contract", None))
        # توريث نسبة المحجوز من العقد عند الإنشاء (مقاولات ٤): الافتراضي
        # ٥٪ كان يخالف عقد ١٠٪ ولا يُكتشف إلا عند الاعتماد.
        if self.instance is None and "retention_rate" not in attrs and contract is not None:
            attrs["retention_rate"] = contract.retention_rate
        if project is not None and contract is not None and contract.project_id != project.pk:
            raise serializers.ValidationError({"contract": "العقد يخص مشروعًا آخر."})
        if project is not None:
            for line in attrs.get("lines") or []:
                boq_item = line.get("boq_item") if isinstance(line, dict) else None
                if boq_item is not None and boq_item.project_id != project.pk:
                    raise serializers.ValidationError({"lines": "بند مقايسة يخص مشروعًا آخر."})
        # بند ٦٨: مستخلص ختامي واحد لكل عقد (القيد في القاعدة، والرسالة هنا).
        kind = attrs.get("kind", getattr(self.instance, "kind", None))
        if kind == ProgressBilling.Kind.FINAL and contract is not None:
            clash = ProgressBilling.objects.filter(contract=contract, kind=ProgressBilling.Kind.FINAL).exclude(
                status=ProgressBilling.Status.REVERSED
            )
            if self.instance is not None:
                clash = clash.exclude(pk=self.instance.pk)
            other = clash.first()
            if other is not None:
                raise serializers.ValidationError(
                    {"kind": f"للعقد مستخلص ختامي بالفعل ({other.display_number}) — اعكسه قبل إنشاء بديله."}
                )
        return attrs

    def create(self, validated_data):
        from django.db import transaction

        from .services import apply_billing_adjustments

        lines = validated_data.pop("lines", [])
        adjustments = validated_data.pop("adjustments", None)
        with transaction.atomic():
            billing = super().create(validated_data)
            for line in lines:
                BillingLine.objects.create(billing=billing, **line)
            try:
                apply_billing_adjustments(billing, adjustments)
            except ValueError as exc:
                raise serializers.ValidationError(str(exc)) from exc
        return billing

    def update(self, instance, validated_data):
        from django.db import transaction

        from .services import apply_billing_adjustments

        lines = validated_data.pop("lines", None)
        adjustments = validated_data.pop("adjustments", None)
        if lines is not None and instance.status != ProgressBilling.Status.DRAFT:
            raise serializers.ValidationError("لا يمكن تعديل سطور مستخلص غير مسودة.")
        if adjustments is not None and instance.status != ProgressBilling.Status.DRAFT:
            raise serializers.ValidationError("لا يمكن تعديل بنود مستخلص غير مسودة.")
        with transaction.atomic():
            billing = super().update(instance, validated_data)
            if lines is not None:
                billing.lines.all().delete()
                for line in lines:
                    BillingLine.objects.create(billing=billing, **line)
            if adjustments is not None:
                try:
                    apply_billing_adjustments(billing, adjustments)
                except ValueError as exc:
                    raise serializers.ValidationError(str(exc)) from exc
        return billing


class BillingCollectionSerializer(
    DisplayNumberMixin,
    CompanyCurrencyGuardMixin,
    CompanyScopedRelatedFieldsMixin,
    serializers.ModelSerializer,
):
    billing_number = serializers.CharField(source="billing.display_number", read_only=True)

    class Meta:
        model = BillingCollection
        fields = [
            "id",
            "company",
            "branch",
            "billing",
            "billing_number",
            "treasury_account",
            "treasury_transaction",
            "reversal_transaction",
            "number",
            "collection_date",
            "amount",
            "notes",
            "status",
        ]
        read_only_fields = [
            "company",
            "treasury_transaction",
            "reversal_transaction",
            "number",
            "status",
        ]

    def validate(self, attrs):
        # نفس ضوابط الخدمة مبكرًا: فرع التحصيل يتبع شركة المستخلص
        # ويطابق فرع المشروع وفرع الخزينة (إن حُددا).
        billing = attrs.get("billing") or getattr(self.instance, "billing", None)
        branch = attrs.get("branch") or getattr(self.instance, "branch", None)
        treasury = attrs.get("treasury_account") or getattr(self.instance, "treasury_account", None)
        if billing is not None and branch is not None:
            if branch.company_id != billing.company_id:
                raise serializers.ValidationError("فرع التحصيل لا يتبع شركة المستخلص.")
            project_branch_id = billing.project.branch_id
            if project_branch_id is not None and branch.pk != project_branch_id:
                raise serializers.ValidationError("فرع التحصيل لا يطابق فرع المشروع.")
        if branch is not None and treasury is not None and treasury.branch_id is not None:
            if treasury.branch_id != branch.pk:
                raise serializers.ValidationError("فرع التحصيل لا يطابق فرع حساب الخزينة.")
        return attrs


class RetentionReleaseSerializer(
    CompanyCurrencyGuardMixin, CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer
):
    billing_number = serializers.CharField(source="billing.display_number", read_only=True)

    class Meta:
        model = RetentionRelease
        fields = [
            "id",
            "company",
            "billing",
            "billing_number",
            "release_date",
            "amount",
            "journal_entry",
            "status",
        ]
        read_only_fields = ["company", "journal_entry", "status"]
        extra_kwargs = {"release_date": {"required": False}}


class MaterialIssueSerializer(
    DisplayNumberMixin, CompanyCurrencyGuardMixin, CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer
):
    project_name = serializers.CharField(source="project.name", read_only=True)
    product_name = serializers.CharField(source="product.name", read_only=True)

    journal_number = serializers.CharField(source="journal_entry.number", read_only=True, default=None)

    class Meta:
        model = MaterialIssue
        fields = [
            "id",
            "company",
            "branch",
            "project",
            "project_name",
            "product",
            "product_name",
            "warehouse",
            "quantity",
            "unit_cost",
            "total_cost",
            "returned_quantity",
            "remaining_quantity",
            "issue_date",
            "journal_entry",
            "journal_number",
            "number",
            "notes",
            "status",
        ]
        read_only_fields = [
            "company",
            "unit_cost",
            "total_cost",
            "returned_quantity",
            "remaining_quantity",
            "journal_entry",
            "number",
            "status",
        ]
        # الفرع غير مطلوب في الطلب: يُشتق من المشروع أو يُملأ من فرع
        # المستخدم في العرض (fill_branch) — ورفض فرع آخر يقع هناك.
        extra_kwargs = {"number": {"required": False}, "branch": {"required": False}}

    def validate(self, attrs):
        # الصرفية المرحّلة لها قيد وحركة مخزون: لا تعديل كمية/
        # مشروع/تاريخ (ولا صنف/فرع) بعد الترحيل — وإلا قالت
        # الصرفية شيئًا والقيد شيئًا آخر.
        if self.instance is not None and self.instance.status != MaterialIssue.Status.DRAFT:
            locked = {
                "quantity": "الكمية",
                "project": "المشروع",
                "issue_date": "التاريخ",
                "product": "الصنف",
                "branch": "الفرع",
                # M-023: المخزن هو مخزن الحركة الفعلية — تغييره بعد الترحيل
                # يجعل المستند يقول مخزنًا والمخزون نقص في غيره.
                "warehouse": "مخزن الصرف",
            }
            for field, label in locked.items():
                if field in attrs:
                    new = attrs[field]
                    old = getattr(self.instance, field)
                    if getattr(new, "pk", new) != getattr(old, "pk", old):
                        raise serializers.ValidationError({field: f"لا يمكن تغيير {label} لصرفية مرحّلة — اعكسها أولًا."})
        return attrs


class ProjectResourceCostSerializer(
    DisplayNumberMixin, CompanyCurrencyGuardMixin, CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer
):
    """تكلفة عمالة/معدات على مشروع — الإنشاء مسودة، والترحيل عبر الخدمة (M-024/ب)."""

    project_name = serializers.CharField(source="project.name", read_only=True)
    kind_display = serializers.CharField(source="get_kind_display", read_only=True)

    class Meta:
        model = ProjectResourceCost
        fields = [
            "id",
            "company",
            "branch",
            "project",
            "project_name",
            "kind",
            "kind_display",
            "description",
            "hours",
            "rate",
            "amount",
            "cost_date",
            "cost_center",
            "treasury_account",
            "treasury_transaction",
            "reversal_transaction",
            "number",
            "notes",
            "status",
            "created_at",
        ]
        read_only_fields = [
            "company",
            "number",
            "amount",
            "treasury_transaction",
            "reversal_transaction",
            "status",
            "created_at",
        ]

    def validate(self, attrs):
        hours = attrs.get("hours", getattr(self.instance, "hours", None))
        rate = attrs.get("rate", getattr(self.instance, "rate", None))
        if hours is not None and hours <= 0:
            raise serializers.ValidationError({"hours": "الساعات يجب أن تكون أكبر من صفر."})
        if rate is not None and rate < 0:
            raise serializers.ValidationError({"rate": "سعر الساعة لا يكون سالبًا."})
        return attrs


class MaterialLossSerializer(
    DisplayNumberMixin, CompanyCurrencyGuardMixin, CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer
):
    """إتلاف/فاقد مواد — الإنشاء مسودة، والترحيل/العكس عبر الخدمة (M-024)."""

    product_name = serializers.CharField(source="product.name", read_only=True)
    project_name = serializers.CharField(source="project.name", read_only=True)
    reason_display = serializers.CharField(source="get_reason_display", read_only=True)

    journal_number = serializers.CharField(source="journal_entry.number", read_only=True, default=None)

    class Meta:
        model = MaterialLoss
        fields = [
            "id",
            "company",
            "branch",
            "project",
            "project_name",
            "product",
            "product_name",
            "quantity",
            "reason",
            "reason_display",
            "loss_date",
            "unit_cost",
            "total_cost",
            "number",
            "notes",
            "status",
            "journal_entry",
            "journal_number",
            "created_at",
        ]
        read_only_fields = ["company", "number", "unit_cost", "total_cost", "status", "journal_entry", "created_at"]

    def validate_quantity(self, value):
        if value is not None and value <= 0:
            raise serializers.ValidationError("الكمية يجب أن تكون أكبر من صفر.")
        return value


class MaterialIssueReturnSerializer(
    DisplayNumberMixin, CompanyCurrencyGuardMixin, CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer
):
    """مستند المرتجع كما يعرضه الخادم — بأرقام المستندات لا بمعرّفاتها."""

    material_issue_number = serializers.CharField(source="material_issue.display_number", read_only=True)
    project_name = serializers.CharField(source="material_issue.project.name", read_only=True)
    product_name = serializers.CharField(source="product.name", read_only=True)
    warehouse_name = serializers.CharField(source="warehouse.name", read_only=True)

    journal_number = serializers.CharField(source="journal_entry.number", read_only=True, default=None)

    class Meta:
        model = MaterialIssueReturn
        fields = [
            "id",
            "company",
            "branch",
            "material_issue",
            "material_issue_number",
            "project_name",
            "product",
            "product_name",
            "quantity",
            "warehouse",
            "warehouse_name",
            "layer_breakdown",
            "total_cost",
            "return_date",
            "journal_entry",
            "journal_number",
            "number",
            "notes",
            "status",
        ]
        read_only_fields = [
            "company",
            "branch",
            "product",
            "layer_breakdown",
            "total_cost",
            "journal_entry",
            "number",
            "status",
        ]


class MaterialIssueReturnCreateSerializer(CompanyCurrencyGuardMixin, serializers.Serializer):
    """جسم طلب المرتجع الجزئي: كمية ومخزن مستلم إلزاميين."""

    quantity = serializers.DecimalField(max_digits=15, decimal_places=3, min_value=Decimal("0.001"))
    warehouse = serializers.PrimaryKeyRelatedField(queryset=Warehouse.objects.all())
    return_date = serializers.DateField(required=False)
    notes = serializers.CharField(required=False, allow_blank=True, default="")


class DirectExpenseSerializer(
    DisplayNumberMixin, CompanyCurrencyGuardMixin, CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer
):
    project_name = serializers.CharField(source="project.name", read_only=True)

    class Meta:
        model = DirectExpense
        fields = [
            "id",
            "company",
            "branch",
            "project",
            "project_name",
            "treasury_account",
            "treasury_transaction",
            "reversal_transaction",
            "cost_center",
            "description",
            "amount",
            "expense_date",
            "number",
            "notes",
            "status",
        ]
        read_only_fields = [
            "company",
            "treasury_transaction",
            "reversal_transaction",
            "number",
            "status",
        ]


class ContractingInvoiceAdjustmentItemSerializer(
    CompanyCurrencyGuardMixin, CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer
):
    customer_name = serializers.CharField(source="customer.name", read_only=True)
    account_name = serializers.CharField(source="account.name_ar", read_only=True)
    kind_display = serializers.CharField(source="get_kind_display", read_only=True)
    calc_type_display = serializers.CharField(source="get_calc_type_display", read_only=True)

    class Meta:
        model = ContractingInvoiceAdjustmentItem
        fields = [
            "id",
            "company",
            "customer",
            "customer_name",
            "name",
            "kind",
            "kind_display",
            "calc_type",
            "calc_type_display",
            "value",
            "account",
            "account_name",
            "tax_rate",
            "apply_by_default",
            "is_active",
            "sort_order",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["company", "created_at", "updated_at"]

    def validate_tax_rate(self, value):
        """نسبة الضريبة بين 0 و100 — فوقها ليست ضريبة بل غلط إدخال."""
        if value is not None and (value < 0 or value > 100):
            raise serializers.ValidationError("نسبة الضريبة يجب أن تكون بين 0 و 100.")
        return value

    def validate(self, attrs):
        customer = attrs.get("customer", getattr(self.instance, "customer", None))
        account = attrs.get("account", getattr(self.instance, "account", None))
        if customer is not None and account is not None and customer.company_id != account.company_id:
            raise serializers.ValidationError({"account": "الحساب تابع لشركة أخرى."})
        if account is not None and not account.is_active:
            raise serializers.ValidationError({"account": "الحساب غير نشط — اختر حسابًا نشطًا."})
        if account is not None and attrs.get("is_active", getattr(self.instance, "is_active", True)):
            from .services import assert_billing_adjustment_account

            try:
                assert_billing_adjustment_account(account, kind=attrs.get("kind", getattr(self.instance, "kind", None)))
            except ValueError as exc:
                raise serializers.ValidationError({"account": str(exc)}) from exc
        value = attrs.get("value", getattr(self.instance, "value", 0))
        if value is not None and value < 0:
            raise serializers.ValidationError({"value": "القيمة لا يمكن أن تكون سالبة."})
        tax_rate = attrs.get("tax_rate", getattr(self.instance, "tax_rate", 0))
        if tax_rate is not None and tax_rate < 0:
            raise serializers.ValidationError({"tax_rate": "نسبة الضريبة لا يمكن أن تكون سالبة."})
        return attrs


class ContractingInvoiceAdjustmentSerializer(
    CompanyCurrencyGuardMixin, CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer
):
    account_name = serializers.CharField(source="account.name_ar", read_only=True)
    kind_display = serializers.CharField(source="get_kind_display", read_only=True)

    class Meta:
        model = ContractingInvoiceAdjustment
        fields = [
            "id",
            "billing",
            "item",
            "name",
            "kind",
            "kind_display",
            "amount",
            "account",
            "account_name",
            "tax_rate",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["billing", "item", "name", "kind", "account", "tax_rate", "created_at", "updated_at"]

    def validate(self, attrs):
        # نفس الفحص على الإنشاء والتعديل: بند جديد على مستخلص معتمد أو
        # مرحّل يغيّر صافيه ومستحقه للتحصيل بلا أي قيد.
        billing = attrs.get("billing", getattr(self.instance, "billing", None))
        if billing is not None and billing.status != ProgressBilling.Status.DRAFT:
            raise serializers.ValidationError("لا يمكن تعديل بند مستخلص غير مسودة.")
        amount = attrs.get("amount", getattr(self.instance, "amount", None))
        if amount is not None and amount < 0:
            raise serializers.ValidationError({"amount": "مبلغ البند لا يكون سالبًا."})
        return attrs


class ContractAdvanceRecoverySerializer(CompanyCurrencyGuardMixin, serializers.ModelSerializer):
    billing_number = serializers.CharField(source="billing.display_number", read_only=True)

    class Meta:
        model = ContractAdvanceRecovery
        fields = ["id", "advance", "billing", "billing_number", "amount", "recovery_date", "status"]
        read_only_fields = fields


class ContractAdvanceSerializer(
    DisplayNumberMixin, CompanyCurrencyGuardMixin, CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer
):
    contract_number = serializers.CharField(source="contract.display_number", read_only=True)
    contract_title = serializers.CharField(source="contract.title", read_only=True)
    recovered_amount = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    refunded_amount = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    remaining_amount = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    recoveries = ContractAdvanceRecoverySerializer(many=True, read_only=True)

    class Meta:
        model = ContractAdvance
        fields = [
            "id",
            "company",
            "branch",
            "contract",
            "contract_number",
            "contract_title",
            "number",
            "advance_date",
            "amount",
            "recovery_rate",
            "treasury_account",
            "treasury_transaction",
            "recovered_amount",
            "refunded_amount",
            "remaining_amount",
            "recoveries",
            "status",
            "notes",
        ]
        read_only_fields = [
            "company",
            "number",
            "treasury_transaction",
            "recovered_amount",
            "refunded_amount",
            "remaining_amount",
            "recoveries",
            "status",
        ]


class ContractAdvanceRefundSerializer(
    CompanyCurrencyGuardMixin, CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer
):
    """رد/تسوية المتبقي من دفعة مقدمة — بلا مبلغ = رد المتبقي كله."""

    advance_number = serializers.CharField(source="advance.display_number", read_only=True)

    class Meta:
        model = ContractAdvanceRefund
        fields = [
            "id",
            "advance",
            "advance_number",
            "treasury_account",
            "treasury_transaction",
            "amount",
            "refund_date",
            "reversed",
            "notes",
            "created_at",
        ]
        read_only_fields = ["treasury_transaction", "reversed", "created_at"]
        extra_kwargs = {
            "amount": {"required": False},
            "refund_date": {"required": False},
            "treasury_account": {"required": False},
        }


class ContractPenaltySettlementSerializer(
    DisplayNumberMixin, CompanyCurrencyGuardMixin, CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer
):
    contract_number = serializers.CharField(source="contract.display_number", read_only=True)
    # رقم القيد: الشاشة بتعرضه وتفتحه بسطوره (قاعدة ٢٧ ديسمبر).
    journal_number = serializers.SerializerMethodField()

    def get_journal_number(self, obj):
        return obj.journal_entry.number if obj.journal_entry_id else None

    class Meta:
        model = ContractPenaltySettlement
        fields = [
            "id",
            "company",
            "contract",
            "contract_number",
            "number",
            "settlement_date",
            "amount",
            "journal_entry",
            "journal_number",
            "status",
            "notes",
        ]
        read_only_fields = ["company", "number", "journal_entry", "journal_number", "status"]
        # بلا مبلغ = تسوية الغرامة المتبقية كلها (الافتراضي في الخدمة).
        extra_kwargs = {"amount": {"required": False}}
