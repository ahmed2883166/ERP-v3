from rest_framework import serializers
from accounting.models import ChartOfAccount
from core.serializers import CompanyScopedRelatedFieldsMixin
from partners.models import Customer, Supplier
from tax.models import TaxCode
from treasury.models import TreasuryAccount
from retail.models import SalesInvoice
from .models import (
    EarlySettlementPolicy,
    Vehicle,
    VehicleEarlySettlement,
    VehicleExpense,
    VehicleInstallment,
    VehicleInstallmentPlan,
    VehicleReservation,
    VehicleTradeIn,
)


def vehicle_label(vehicle):
    """اسم مقروء للعربية: الماركة والموديل، وإلا رقم الشاسيه."""
    if vehicle is None:
        return ""
    label = " ".join(part for part in [vehicle.make, vehicle.model_name] if part).strip()
    return label or vehicle.chassis_number


class VehicleSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    purchase_cost = serializers.DecimalField(max_digits=18, decimal_places=2, read_only=True)
    landed_cost_total = serializers.DecimalField(max_digits=18, decimal_places=2, read_only=True)
    total_cost = serializers.DecimalField(max_digits=18, decimal_places=2, read_only=True)
    # الحجز الفعّال على العربية: الشاشة تحتاج رقمه لتحريره من صف العربية.
    active_reservation = serializers.SerializerMethodField()

    def get_active_reservation(self, obj):
        for reservation in obj.reservations.all():
            if reservation.status == VehicleReservation.Status.ACTIVE:
                return {
                    "id": reservation.pk,
                    "display_number": reservation.display_number,
                    "customer_name": reservation.customer.name,
                    # تاريخ فاضي يبقى null في الـJSON، لا النص "None":
                    # أي شاشة أو تقرير يقرأ الحقل بعدين ما يشوفش «None» مطبوعة.
                    "reserved_from": reservation.reserved_from.isoformat() if reservation.reserved_from else None,
                    "reserved_until": reservation.reserved_until.isoformat() if reservation.reserved_until else None,
                    "deposit_amount": str(reservation.deposit_amount),
                }
        return None

    class Meta:
        model = Vehicle
        fields = "__all__"
        read_only_fields = [
            "id",
            "company",
            "status",
            "purchase_invoice_line",
            "sale_invoice_line",
            "created_by",
            "created_at",
            "updated_at",
            "purchase_cost",
            "landed_cost_total",
            "total_cost",
        ]

    def validate_product(self, p):
        if p.tracking_mode != "SERIAL":
            raise serializers.ValidationError("صنف العربية يجب أن يكون متتبعًا بالسيريال.")
        return p

    def validate(self, attrs):
        if (
            self.instance
            and self.instance.status == Vehicle.Status.SOLD
            and any(
                k in attrs for k in ["product", "chassis_number", "make", "model_name", "year", "color", "odometer_km"]
            )
        ):
            raise serializers.ValidationError("لا تُعدَّل عربية مباعة.")
        return super().validate(attrs)


class VehicleExpenseSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    display_number = serializers.CharField(read_only=True)
    # الواجهة كانت تعرض معرّف العربية (2) بدل رقمها: القوائم تحتاج رمزًا مقروءًا.
    vehicle_code = serializers.CharField(source="vehicle.chassis_number", read_only=True)
    vehicle_label = serializers.SerializerMethodField()

    def get_vehicle_label(self, obj):
        return vehicle_label(obj.vehicle)

    class Meta:
        model = VehicleExpense
        fields = "__all__"
        read_only_fields = [
            "id",
            "company",
            "branch",
            "number",
            "display_number",
            "status",
            "landed_cost_document",
            "created_by",
            "created_at",
            "updated_at",
        ]


class VehicleReservationSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    display_number = serializers.CharField(read_only=True)
    # الحجوزات كانت تعرض «العميل: 2» و«العربية: 2» — معرّفات بدل الأسماء.
    customer_name = serializers.CharField(source="customer.name", read_only=True)
    customer_phone = serializers.CharField(source="customer.phone", read_only=True)
    vehicle_code = serializers.CharField(source="vehicle.chassis_number", read_only=True)
    vehicle_label = serializers.SerializerMethodField()
    sale_invoice_number = serializers.SerializerMethodField()

    def get_vehicle_label(self, obj):
        return vehicle_label(obj.vehicle)

    def get_sale_invoice_number(self, obj):
        return obj.sale_invoice.number if obj.sale_invoice_id else ""

    class Meta:
        model = VehicleReservation
        fields = "__all__"
        read_only_fields = [
            "id",
            "company",
            "branch",
            "number",
            "display_number",
            "status",
            "journal_entry",
            "treasury_transaction",
            "reversal_entry",
            "reversal_transaction",
            "deposit_application_entry",
            "created_by",
            "created_at",
            "updated_at",
        ]


class _CompanyScopedInputMixin:
    """تضييق المفاتيح المرجعية في مسلسل إدخال إلى شركة الطلب.

    مسلسلات الإدخال هنا (`serializers.Serializer`) كانت تقبل مفتاح فاتورة أو
    عربية أو حساب خزينة من شركة أخرى لمجرد وجوده: الخدمة تفحص الشركة على
    مستندها (أو على الفرع)، فمستخدم «كل الفروع» في شركة أ كان يقدر ينشئ
    جدول أقساط أو مبادلة أو حجزًا **في دفاتر شركة ب**. التضييق هنا على
    الاستعلام نفسه فيصير المفتاح «غير موجود» عند التحقق.

    لا نستخدم CompanyScopedRelatedFieldsMixin كاملة لأنها ترفض أيضًا أي حقل
    غير معروف في الجسم، ومسلسلات الإدخال تستقبل جسم الشاشة كما هو.
    """

    def get_fields(self):
        fields = super().get_fields()
        from core.serializers import CompanyScopedRelatedFieldsMixin

        company = CompanyScopedRelatedFieldsMixin._company(self)
        scoped = []
        for name, field in fields.items():
            target = getattr(field, "child_relation", field)
            queryset = getattr(target, "queryset", None)
            if queryset is None or not hasattr(queryset.model, "company"):
                continue
            if company is None:
                scoped.append(f"{name}->{queryset.model.__name__}")
                continue
            target.queryset = queryset.filter(company=company)
        if scoped:
            # لا رجوع صامت للسلوك القديم: مسلسل إدخال بمفاتيح شركة بلا سياق
            # طلب كان يقبل مفتاح أي شركة بلا أي خطأ — الغلطة تظهر في أول
            # تشغيل لا في أول تسريب.
            raise AssertionError(
                "مسلسل إدخال بلا سياق شركة (context/request) — مفاتيح مرجعية بلا تضييق شركة: " + ", ".join(scoped)
            )
        return fields


class ReceiveSerializer(_CompanyScopedInputMixin, serializers.Serializer):
    supplier = serializers.PrimaryKeyRelatedField(queryset=Supplier.objects.all(), required=False, allow_null=True)
    supplier_name = serializers.CharField(required=False, allow_blank=True)
    supplier_phone = serializers.CharField(required=False, allow_blank=True)
    supplier_national_id = serializers.CharField(required=False, allow_blank=True)
    purchase_date = serializers.DateField()
    unit_cost = serializers.DecimalField(max_digits=18, decimal_places=2)
    tax_code = serializers.PrimaryKeyRelatedField(queryset=TaxCode.objects.all(), required=False, allow_null=True)
    tax_rate = serializers.DecimalField(max_digits=5, decimal_places=2, required=False)

    def validate(self, attrs):
        if not attrs.get("supplier") and not (attrs.get("supplier_name") or "").strip():
            raise serializers.ValidationError({"supplier": "حدّد موردًا أو اكتب اسم بائع العربية."})
        return attrs


class SellSerializer(_CompanyScopedInputMixin, serializers.Serializer):
    customer = serializers.PrimaryKeyRelatedField(queryset=Customer.objects.all())
    sale_price = serializers.DecimalField(max_digits=18, decimal_places=2)
    sale_date = serializers.DateField()
    payment_method = serializers.ChoiceField(choices=["CASH", "CREDIT", "CHEQUES"], default="CASH")
    treasury_account = serializers.PrimaryKeyRelatedField(
        queryset=TreasuryAccount.objects.all(), required=False, allow_null=True
    )
    tax_code = serializers.PrimaryKeyRelatedField(queryset=TaxCode.objects.all(), required=False, allow_null=True)
    tax_rate = serializers.DecimalField(max_digits=5, decimal_places=2, required=False)


class ReserveSerializer(_CompanyScopedInputMixin, serializers.Serializer):
    vehicle = serializers.PrimaryKeyRelatedField(queryset=Vehicle.objects.all())
    customer = serializers.PrimaryKeyRelatedField(queryset=Customer.objects.all())
    deposit_amount = serializers.DecimalField(max_digits=18, decimal_places=2)
    reserved_from = serializers.DateField(required=False)
    reserved_until = serializers.DateField()
    treasury_account = serializers.PrimaryKeyRelatedField(queryset=TreasuryAccount.objects.all())
    # حساب العربون اختياري: فارغ = جذر شجرة «إيرادات مقدمة من العملاء» (2140).
    deposit_account = serializers.PrimaryKeyRelatedField(
        queryset=ChartOfAccount.objects.all(), required=False, allow_null=True
    )

    def validate(self, attrs):
        start = attrs.get("reserved_from")
        if start and attrs["reserved_until"] and start > attrs["reserved_until"]:
            raise serializers.ValidationError({"reserved_until": "تاريخ نهاية الحجز يجب أن يكون بعد تاريخ بدايته."})
        return attrs


class ConvertReservationSerializer(_CompanyScopedInputMixin, serializers.Serializer):
    """بيانات البيع عند تحويل حجز قائم — العميل من الحجز نفسه لا من الطلب."""

    sale_price = serializers.DecimalField(max_digits=18, decimal_places=2)
    sale_date = serializers.DateField()
    payment_method = serializers.ChoiceField(choices=["CASH", "CREDIT", "CHEQUES"], default="CASH")
    treasury_account = serializers.PrimaryKeyRelatedField(
        queryset=TreasuryAccount.objects.all(), required=False, allow_null=True
    )
    tax_code = serializers.PrimaryKeyRelatedField(queryset=TaxCode.objects.all(), required=False, allow_null=True)
    tax_rate = serializers.DecimalField(max_digits=5, decimal_places=2, required=False)


class WriteOffSerializer(serializers.Serializer):
    """شطب عربية تالفة: السبب إلزامي والتاريخ افتراضيًا اليوم."""

    reason = serializers.CharField()
    write_off_date = serializers.DateField(required=False)


class ReverseWriteOffSerializer(serializers.Serializer):
    """عكس شطب عربية تالفة: سبب مكتوب إلزامي (تدقيق العكس)."""

    reason = serializers.CharField()


class EarlySettlementPolicySerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    """سياسة تعجيل السداد للشركة — وضع ونسبة وحسابا الأثر."""

    mode_label = serializers.CharField(source="get_mode_display", read_only=True)
    discount_account_code = serializers.CharField(source="discount_account.code", read_only=True, default=None)
    discount_account_name = serializers.CharField(source="discount_account.name_ar", read_only=True, default=None)
    penalty_account_code = serializers.CharField(source="penalty_account.code", read_only=True, default=None)
    penalty_account_name = serializers.CharField(source="penalty_account.name_ar", read_only=True, default=None)

    class Meta:
        model = EarlySettlementPolicy
        fields = [
            "id",
            "company",
            "mode",
            "mode_label",
            "rate",
            "discount_account",
            "discount_account_code",
            "discount_account_name",
            "penalty_account",
            "penalty_account_code",
            "penalty_account_name",
            "updated_at",
        ]
        read_only_fields = ["id", "company", "updated_at"]


class VehicleEarlySettlementSerializer(serializers.ModelSerializer):
    """مستند تعجيل سداد جدول أقساط — للعرض بعد التسوية."""

    plan_number = serializers.CharField(source="plan.display_number", read_only=True)
    invoice_number = serializers.CharField(source="plan.invoice.number", read_only=True)
    customer_name = serializers.CharField(source="plan.customer.name", read_only=True)
    receipt_number = serializers.CharField(source="receipt.number", read_only=True, default=None)
    adjustment_entry_number = serializers.CharField(source="adjustment_entry.number", read_only=True, default=None)
    interest_entry_number = serializers.SerializerMethodField()
    penalty_entry_number = serializers.SerializerMethodField()

    def _entry_number(self, txn):
        if txn is None or txn.journal_entry_id is None:
            return None
        return txn.journal_entry.number

    def get_interest_entry_number(self, obj):
        return self._entry_number(obj.interest_txn) if obj.interest_txn_id else None

    def get_penalty_entry_number(self, obj):
        return self._entry_number(obj.penalty_txn) if obj.penalty_txn_id else None

    class Meta:
        model = VehicleEarlySettlement
        fields = "__all__"
        # مستند للعرض بعد التسوية: كل الحقول للقراءة. `fields = "__all__"`
        # نصٌّ لا قائمة، وDRF يرفض تمريره في read_only_fields.
        read_only_fields = [field.name for field in VehicleEarlySettlement._meta.fields]


class SettleEarlySerializer(serializers.Serializer):
    """مدخلات تعجيل السداد: خزينة وتاريخ — والأرقام من سياسة الشركة."""

    treasury_account = serializers.PrimaryKeyRelatedField(queryset=TreasuryAccount.objects.all())
    settlement_date = serializers.DateField()
    notes = serializers.CharField(required=False, allow_blank=True)


class VehicleInstallmentPlanSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    """جدول أقساط عربية (بند ٥٣) — للعرض والقراءة، والإنشاء عبر الخدمة."""

    invoice_number = serializers.CharField(source="invoice.number", read_only=True)
    invoice_total = serializers.DecimalField(source="invoice.total", max_digits=18, decimal_places=2, read_only=True)
    customer_name = serializers.CharField(source="customer.name", read_only=True)
    vehicle_label = serializers.SerializerMethodField()
    total_amount = serializers.DecimalField(max_digits=18, decimal_places=2, read_only=True)
    paid_amount = serializers.DecimalField(max_digits=18, decimal_places=2, read_only=True)
    remaining_amount = serializers.DecimalField(max_digits=18, decimal_places=2, read_only=True)
    paid_count = serializers.SerializerMethodField()
    next_due_date = serializers.SerializerMethodField()
    early_settlement_number = serializers.SerializerMethodField()
    early_settlement_date = serializers.SerializerMethodField()
    early_settlement_total = serializers.SerializerMethodField()

    def get_early_settlement_number(self, obj):
        doc = getattr(obj, "early_settlement", None)
        return doc.display_number if doc is not None else None

    def get_early_settlement_date(self, obj):
        doc = getattr(obj, "early_settlement", None)
        return doc.settlement_date.isoformat() if doc is not None else None

    def get_early_settlement_total(self, obj):
        doc = getattr(obj, "early_settlement", None)
        return str(doc.total_paid) if doc is not None else None

    def get_vehicle_label(self, obj):
        return vehicle_label(obj.vehicle)

    def get_paid_count(self, obj):
        return obj.installments.filter(status="PAID").count()

    def get_next_due_date(self, obj):
        row = obj.installments.exclude(status="PAID").order_by("sequence").first()
        return row.due_date.isoformat() if row else None

    class Meta:
        model = VehicleInstallmentPlan
        fields = "__all__"
        read_only_fields = ["id", "company", "branch", "number", "created_by", "created_at", "updated_at"]


class VehicleInstallmentSerializer(serializers.ModelSerializer):
    plan_number = serializers.CharField(source="plan.display_number", read_only=True)
    invoice_number = serializers.CharField(source="plan.invoice.number", read_only=True)
    customer_id = serializers.IntegerField(source="plan.customer_id", read_only=True)
    customer_name = serializers.CharField(source="plan.customer.name", read_only=True)
    paid_amount = serializers.DecimalField(max_digits=18, decimal_places=2, read_only=True)
    remaining_amount = serializers.DecimalField(max_digits=18, decimal_places=2, read_only=True)
    days_late = serializers.SerializerMethodField()

    def get_days_late(self, obj):
        from core.clock import today as clock_today

        return obj.days_late(clock_today())

    class Meta:
        model = VehicleInstallment
        fields = [
            "id",
            "plan",
            "plan_number",
            "invoice_number",
            "customer_id",
            "customer_name",
            "sequence",
            "due_date",
            "principal_amount",
            "interest_amount",
            "amount",
            "paid_principal",
            "paid_interest",
            "paid_amount",
            "remaining_amount",
            "paid_at",
            "status",
            "days_late",
        ]
        read_only_fields = fields


class CreateInstallmentPlanSerializer(_CompanyScopedInputMixin, serializers.Serializer):
    """مدخلات بناء جدول الأقساط على فاتورة بيع مرحّلة."""

    invoice = serializers.PrimaryKeyRelatedField(queryset=SalesInvoice.objects.all())
    installments_count = serializers.IntegerField(min_value=1, max_value=120)
    first_due_date = serializers.DateField()
    down_payment = serializers.DecimalField(max_digits=18, decimal_places=2, required=False, default=0)
    finance_charge = serializers.DecimalField(max_digits=18, decimal_places=2, required=False, default=0)
    interest_rate = serializers.DecimalField(max_digits=7, decimal_places=4, required=False, default=0)
    interest_method = serializers.ChoiceField(choices=["NONE", "FLAT", "DECLINING"], required=False, default="NONE")
    frequency_months = serializers.IntegerField(min_value=1, max_value=12, required=False, default=1)
    vehicle = serializers.PrimaryKeyRelatedField(queryset=Vehicle.objects.all(), required=False, allow_null=True)
    notes = serializers.CharField(required=False, allow_blank=True)


class PayInstallmentSerializer(_CompanyScopedInputMixin, serializers.Serializer):
    treasury_account = serializers.PrimaryKeyRelatedField(queryset=TreasuryAccount.objects.all())
    payment_date = serializers.DateField()
    amount = serializers.DecimalField(max_digits=18, decimal_places=2, required=False, allow_null=True)


class VehicleTradeInSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    """مبادلة عربية (بند ٥٤)."""

    customer_name = serializers.CharField(source="customer.name", read_only=True)
    old_vehicle_chassis = serializers.CharField(source="old_vehicle.chassis_number", read_only=True)
    old_vehicle_label = serializers.SerializerMethodField()
    new_vehicle_chassis = serializers.SerializerMethodField()
    sale_invoice_number = serializers.CharField(source="sale_invoice.number", read_only=True)
    purchase_invoice_number = serializers.CharField(source="purchase_invoice.number", read_only=True)
    net_applied = serializers.DecimalField(max_digits=18, decimal_places=2, read_only=True)
    negative_equity = serializers.DecimalField(max_digits=18, decimal_places=2, read_only=True)
    appraisal_variance = serializers.DecimalField(max_digits=18, decimal_places=2, read_only=True)

    def get_old_vehicle_label(self, obj):
        return vehicle_label(obj.old_vehicle)

    def get_new_vehicle_chassis(self, obj):
        return obj.new_vehicle.chassis_number if obj.new_vehicle_id else ""

    class Meta:
        model = VehicleTradeIn
        fields = "__all__"


class CreateTradeInSerializer(_CompanyScopedInputMixin, serializers.Serializer):
    sale_invoice = serializers.PrimaryKeyRelatedField(queryset=SalesInvoice.objects.all())
    old_vehicle = serializers.PrimaryKeyRelatedField(queryset=Vehicle.objects.all())
    appraised_value = serializers.DecimalField(max_digits=18, decimal_places=2)
    trade_in_value = serializers.DecimalField(max_digits=18, decimal_places=2)
    appraisal_date = serializers.DateField()
    appraiser = serializers.CharField(required=False, allow_blank=True)
    appraisal_notes = serializers.CharField(required=False, allow_blank=True)
    lien_amount = serializers.DecimalField(max_digits=18, decimal_places=2, required=False, default=0)
    lien_holder = serializers.CharField(required=False, allow_blank=True)
    treasury_account = serializers.PrimaryKeyRelatedField(
        queryset=TreasuryAccount.objects.all(), required=False, allow_null=True
    )
    notes = serializers.CharField(required=False, allow_blank=True)
    allow_above_appraisal = serializers.BooleanField(required=False, default=False)


class ReverseTradeInSerializer(serializers.Serializer):
    reason = serializers.CharField(required=False, allow_blank=True)
