from rest_framework import serializers
from accounting.models import ChartOfAccount
from core.serializers import CompanyScopedRelatedFieldsMixin
from partners.models import Customer, Supplier
from tax.models import TaxCode
from treasury.models import TreasuryAccount
from .models import Vehicle, VehicleExpense, VehicleReservation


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


class ReceiveSerializer(serializers.Serializer):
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


class SellSerializer(serializers.Serializer):
    customer = serializers.PrimaryKeyRelatedField(queryset=Customer.objects.all())
    sale_price = serializers.DecimalField(max_digits=18, decimal_places=2)
    sale_date = serializers.DateField()
    payment_method = serializers.ChoiceField(choices=["CASH", "CREDIT", "CHEQUES"], default="CASH")
    treasury_account = serializers.PrimaryKeyRelatedField(
        queryset=TreasuryAccount.objects.all(), required=False, allow_null=True
    )
    tax_code = serializers.PrimaryKeyRelatedField(queryset=TaxCode.objects.all(), required=False, allow_null=True)
    tax_rate = serializers.DecimalField(max_digits=5, decimal_places=2, required=False)


class ReserveSerializer(serializers.Serializer):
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


class ConvertReservationSerializer(serializers.Serializer):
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
