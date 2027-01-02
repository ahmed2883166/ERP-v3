import datetime
import os
from decimal import Decimal, ROUND_HALF_UP

from django.db import IntegrityError, transaction
from rest_framework import serializers
from rest_framework.reverse import reverse

from accounting.models import ChartOfAccount
from core.models import Branch
from core.numbering import display_number
from core.serializers import CompanyScopedRelatedFieldsMixin
from core.clock import today as clock_today
from core.permissions import default_branch_for_create
from partners.models import Supplier
from treasury.models import TreasuryAccount
from .models import (
    CustodyAdvanceRefund,
    Center,
    City,
    CommissionType,
    Driver,
    DriverCustody,
    Governorate,
    InsuranceRelease,
    OwnerAdvance,
    OwnerAgreement,
    OwnerClaim,
    OwnerClaimSettlement,
    OwnerProfile,
    OwnerSettlement,
    RoutePrice,
    ShipperProfile,
    Shipment,
    TransportInvoiceAdjustment,
    TransportInvoiceAdjustmentItem,
    Trip,
    TripExpense,
    Vehicle,
    Waybill,
    WaybillExtraCharge,
)
from .normalization import clean_city_name, normalize_city_name
from .services import (
    assert_no_overlapping_owner_agreement,
    assert_owner_not_frozen,
    owner_profile_for,
    compute_waybill_amounts,
    insurance_balance,
    lookup_route_price,
    owner_claim_shipper_outstanding,
    post_trip_expense,
    refresh_waybill_snapshots,
)


def _company(serializer, attrs):
    if serializer.instance is not None:
        return serializer.instance.company
    if attrs.get("company") is not None:
        return attrs["company"]
    request = serializer.context.get("request")
    user = getattr(request, "user", None)
    if user is not None and getattr(user, "is_superuser", False):
        cid = request.query_params.get("company") or request.data.get("company")
        if cid:
            from core.models import Company

            return Company.objects.filter(pk=cid).first()
    return getattr(user, "company", None)


def _check(company, field, obj):
    if company is not None and obj is not None and obj.company_id != company.pk:
        raise serializers.ValidationError({field: "يجب أن يتبع نفس الشركة."})


def _check_branch(branch, field, obj):
    """فرع المستند يطابق فرع مرجعه (عربية/سائق/بوليصة) — لا مستند عابر للفروع.

    المرجع بلا فرع (قديم) أو المستند بلا فرع لا يُفحص، فيبقى الحكم على
    حدود الشركة وحدها كما كان. فحص الفرع في المسلسل لا في الواجهة وحدها
    لأن كل مسارات الإنشاء تمر من هنا.
    """
    obj_branch_id = getattr(obj, "branch_id", None)
    if branch is None or obj is None or obj_branch_id is None:
        return
    if obj_branch_id != branch.pk:
        raise serializers.ValidationError({field: "يجب أن يتبع نفس الفرع."})


def _branch_scope(serializer):
    """(فرع الفاعل النشط، هل يملك «كل الفروع») — من الطلب لا من البيانات المُرسلة."""
    request = serializer.context.get("request")
    if request is None:
        return None, True
    from core.permissions import branch_from_request, can_view_all_branches

    user = getattr(request, "user", None)
    return branch_from_request(request), can_view_all_branches(user, _company(serializer, {}))


def _check_branch_move(serializer, attrs):
    """نقل مستند قائم إلى فرع آخر (أو إلى بلا فرع): لصاحب «كل الفروع» وحده.

    بدونه يملك مستخدم فرعٍ نقلَ مركبة/سائق/سعر خط/رحلة إلى فرع آخر أو
    إلغاء فرعه، فتظهر في كل الفروع بعد أن كانت محصورة في فرعه.
    """
    if serializer.instance is None or "branch" not in attrs:
        return
    sent = attrs.get("branch")
    sent_id = None if sent is None else sent.pk
    if sent_id == getattr(serializer.instance, "branch_id", None):
        return
    _active, all_branches = _branch_scope(serializer)
    if not all_branches:
        raise serializers.ValidationError({"branch": "لا يمكن تغيير فرع المستند بعد إنشائه."})


class GovernorateSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    """محافظة في شجرة المواقع — التكرار مرفوض برسالة عربية (400)."""

    centers_count = serializers.SerializerMethodField()

    class Meta:
        model = Governorate
        fields = ["id", "company", "name", "is_active", "centers_count", "created_at"]
        read_only_fields = ["company", "created_at"]

    def get_centers_count(self, obj):
        return obj.centers.count()

    def validate_name(self, value):
        name = clean_city_name(value)
        if not name:
            raise serializers.ValidationError("اسم المحافظة مطلوب.")
        return name

    def validate(self, attrs):
        attrs = super().validate(attrs)
        name = attrs.get("name")
        if name is None and self.instance is not None:
            name = self.instance.name
        normalized = normalize_city_name(name)
        company = _company(self, attrs)
        center = attrs.get("center", getattr(self.instance, "center", None) if self.instance else None)
        if center is not None:
            _check(company, "center", center)
        if company is not None and normalized:
            duplicates = Governorate.objects.filter(company=company, normalized_name=normalized)
            if self.instance is not None:
                duplicates = duplicates.exclude(pk=self.instance.pk)
            existing = duplicates.first()
            if existing is not None:
                raise serializers.ValidationError(
                    {"name": f"المحافظة «{existing.name}» موجودة بالفعل في القائمة — لا تُضاف مرتين."}
                )
        return attrs

    def _save_unique(self, save):
        try:
            with transaction.atomic():
                return save()
        except IntegrityError:
            raise serializers.ValidationError(
                {"name": "هذه المحافظة موجودة بالفعل في القائمة — لا تُضاف مرتين."}
            ) from None

    def create(self, validated_data):
        return self._save_unique(lambda: super(GovernorateSerializer, self).create(validated_data))

    def update(self, instance, validated_data):
        return self._save_unique(lambda: super(GovernorateSerializer, self).update(instance, validated_data))


class CenterSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    """مركز تابع لمحافظة — التكرار داخل المحافظة نفسها مرفوض برسالة عربية."""

    governorate_name = serializers.CharField(source="governorate.name", read_only=True)
    cities_count = serializers.SerializerMethodField()

    class Meta:
        model = Center
        fields = [
            "id",
            "company",
            "governorate",
            "governorate_name",
            "name",
            "is_active",
            "cities_count",
            "created_at",
        ]
        read_only_fields = ["company", "created_at"]

    def get_cities_count(self, obj):
        return obj.cities.count()

    def validate_name(self, value):
        name = clean_city_name(value)
        if not name:
            raise serializers.ValidationError("اسم المركز مطلوب.")
        return name

    def validate(self, attrs):
        attrs = super().validate(attrs)
        company = _company(self, attrs)
        governorate = attrs.get("governorate", getattr(self.instance, "governorate", None))
        if governorate is None:
            raise serializers.ValidationError({"governorate": "المحافظة مطلوبة."})
        _check(company, "governorate", governorate)
        name = attrs.get("name")
        if name is None and self.instance is not None:
            name = self.instance.name
        normalized = normalize_city_name(name)
        if company is not None and normalized:
            duplicates = Center.objects.filter(company=company, governorate=governorate, normalized_name=normalized)
            if self.instance is not None:
                duplicates = duplicates.exclude(pk=self.instance.pk)
            existing = duplicates.first()
            if existing is not None:
                raise serializers.ValidationError(
                    {"name": f"المركز «{existing.name}» موجود بالفعل في هذه المحافظة — لا يُضاف مرتين."}
                )
        return attrs

    def _save_unique(self, save):
        try:
            with transaction.atomic():
                return save()
        except IntegrityError:
            raise serializers.ValidationError(
                {"name": "هذا المركز موجود بالفعل في هذه المحافظة — لا يُضاف مرتين."}
            ) from None

    def create(self, validated_data):
        return self._save_unique(lambda: super(CenterSerializer, self).create(validated_data))

    def update(self, instance, validated_data):
        return self._save_unique(lambda: super(CenterSerializer, self).update(instance, validated_data))


class CitySerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    """بلد في قائمة الشركة — التكرار مرفوض برسالة عربية (400).

    المقارنة على الاسم المطبَّع لا على النص كما كُتب: «القاهرة» و«القاهره»
    و«القاهرة » بلد واحد. القيد الفريد في قاعدة البيانات يبقى الصمام الأخير
    أمام طلبين متزامنين، وIntegrityError منه يُترجم 400 لا 500.
    """

    class Meta:
        model = City
        fields = ["id", "company", "name", "center", "center_name", "governorate_name", "is_active", "created_at"]
        read_only_fields = ["company", "created_at"]

    center_name = serializers.CharField(source="center.name", read_only=True, default=None)
    governorate_name = serializers.CharField(source="center.governorate.name", read_only=True, default=None)

    def validate_name(self, value):
        name = clean_city_name(value)
        if not name:
            raise serializers.ValidationError("اسم البلد مطلوب.")
        return name

    def validate(self, attrs):
        attrs = super().validate(attrs)
        name = attrs.get("name")
        if name is None and self.instance is not None:
            name = self.instance.name
        normalized = normalize_city_name(name)
        company = self._company()
        center = attrs.get("center", getattr(self.instance, "center", None) if self.instance else None)
        if center is not None:
            _check(company, "center", center)
        # التكرار يُرفض داخل المركز نفسه فقط: نفس اسم البلد في مركز آخر مسموح
        # (قرار أحمد ٢ يناير) — والقائمة تعرض محافظة ← مركز ← بلد فيميّزها المستخدم.
        if company is not None and normalized:
            duplicates = City.objects.filter(company=company, center=center, normalized_name=normalized)
            if self.instance is not None:
                duplicates = duplicates.exclude(pk=self.instance.pk)
            existing = duplicates.first()
            if existing is not None:
                raise serializers.ValidationError(
                    {"name": f"البلد «{existing.name}» موجود بالفعل في نفس المركز — لا يُضاف مرتين فيه."}
                )
        return attrs

    def _save_unique(self, save):
        # نقطة حفظ داخلية: طلبان متزامنان يمرّان فحص التفرّد معًا، فيرفع
        # القيد الفريد IntegrityError — يُترجم 400 بدل 500، والمعاملة
        # الخارجية تبقى سليمة.
        try:
            with transaction.atomic():
                return save()
        except IntegrityError:
            raise serializers.ValidationError({"name": "هذا البلد موجود بالفعل في القائمة — لا يُضاف مرتين."}) from None

    def create(self, validated_data):
        return self._save_unique(lambda: super(CitySerializer, self).create(validated_data))

    def update(self, instance, validated_data):
        return self._save_unique(lambda: super(CitySerializer, self).update(instance, validated_data))


class VehicleSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    owner_name = serializers.CharField(source="owner.name", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)

    class Meta:
        model = Vehicle
        fields = [
            "id",
            "company",
            "owner",
            "owner_name",
            "branch",
            "branch_name",
            "plate_number",
            "model",
            "driver_name",
            "vehicle_type",
            "capacity_kg",
            "status",
            "license_expiry",
            "insurance_policy_no",
            "insurance_expiry",
            "odometer_km",
            "maintenance_interval_km",
            "last_maintenance_km",
        ]
        read_only_fields = ["company"]

    def validate(self, attrs):
        attrs = default_branch_for_create(self, attrs)
        c = _company(self, attrs)
        _check(c, "owner", attrs.get("owner", getattr(self.instance, "owner", None)))
        _check(c, "branch", attrs.get("branch", getattr(self.instance, "branch", None)))
        _check_branch_move(self, attrs)
        return attrs


class DriverSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    owner_name = serializers.CharField(source="owner.name", read_only=True)
    vehicle_plate = serializers.CharField(source="vehicle.plate_number", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    custody_balance = serializers.SerializerMethodField()

    class Meta:
        model = Driver
        fields = [
            "id",
            "company",
            "owner",
            "owner_name",
            "vehicle",
            "vehicle_plate",
            "branch",
            "branch_name",
            "name",
            "phone",
            "license_number",
            "is_active",
            "custody_balance",
        ]
        read_only_fields = ["company"]

    def get_custody_balance(self, obj):
        return str(
            sum((c.remaining for c in obj.custodies.exclude(status="REVERSED")), Decimal("0")).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
        )

    def validate(self, attrs):
        attrs = default_branch_for_create(self, attrs)
        c = _company(self, attrs)
        owner = attrs.get("owner", getattr(self.instance, "owner", None))
        vehicle = attrs.get("vehicle", getattr(self.instance, "vehicle", None))
        branch = attrs.get("branch", getattr(self.instance, "branch", None))
        _check(c, "owner", owner)
        _check(c, "vehicle", vehicle)
        _check(c, "branch", branch)
        _check_branch(branch, "vehicle", vehicle)
        _check_branch_move(self, attrs)
        if vehicle is not None and owner is not None and vehicle.owner_id not in (None, owner.pk):
            raise serializers.ValidationError({"vehicle": "العربية تابعة لصاحب عربية آخر."})
        return attrs


# منتج الشحنة/وصف حمولتها: الاسم المعتمد على موديل الشحنة هو product_name،
# ومعاه product (FK اختياري) كبديل. أي اسم آخر يضاف هنا بلا تعديل البوليصة،
# والنسخ من الشحنة يبقى يعمل لو موديل الشحنة لسه بلا هذه الحقول.
_SHIPMENT_CARGO_FIELDS = ("product_name", "cargo_description", "goods_description")


def shipment_route(shipment):
    """(من, إلى) كما هما على الشحنة.

    موديل الشحنة عنده from_city/to_city (FK للبلاد/المدن) وorigin/destination
    القديمان؛ نقرأ الـFK إن وُجد ونرجع للنص القديم لو الحقل لسه فاضي، فلا
    تنكسر البوليصة على أي من الحالتين.
    """
    origin = getattr(shipment, "from_city", None) or getattr(shipment, "origin", "")
    destination = getattr(shipment, "to_city", None) or getattr(shipment, "destination", "")
    return str(origin or ""), str(destination or "")


def shipment_cargo(shipment):
    """منتج/وصف حمولة الشحنة كما هو على الشحنة (فارغ إن لم يكن للموديل حقل بعد)."""
    for field in _SHIPMENT_CARGO_FIELDS:
        value = getattr(shipment, field, None)
        if value:
            return str(value)
    product = getattr(shipment, "product", None)
    return str(product) if product else ""


class OwnerVehicleSerializer(serializers.ModelSerializer):
    """عربية في قائمة صاحبها: بيانات المركبة نفسها من Vehicle، بلا تكرار."""

    status_display = serializers.CharField(source="get_status_display", read_only=True)
    has_movements = serializers.BooleanField(read_only=True)

    class Meta:
        model = Vehicle
        fields = [
            "id",
            "plate_number",
            "vehicle_type",
            "capacity_kg",
            "status",
            "status_display",
            "has_movements",
        ]


class OwnerProfileSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    owner_name = serializers.CharField(source="owner.name", read_only=True)
    owner_phone = serializers.CharField(source="owner.phone", read_only=True)
    country_display = serializers.CharField(source="get_country_display", read_only=True)
    membership_type_display = serializers.CharField(source="get_membership_type_display", read_only=True)
    effective_commission_rate = serializers.DecimalField(max_digits=5, decimal_places=2, read_only=True)
    center_name = serializers.CharField(source="center.name", read_only=True, default=None)
    city_name = serializers.CharField(source="city.name", read_only=True, default=None)
    location_label = serializers.CharField(read_only=True)
    # اسم الناقل يُكتب على الطرف نفسه (Supplier.name): الناقل مورّد في هذا
    # النظام (البوالص والتسويات تُشير إليه)، فالشاشة تكتب اسمه مرة واحدة هنا
    # بدل ما تطلب من المستخدم ينشئ مورّدًا في شاشة أخرى الأول.
    carrier_name = serializers.CharField(
        required=False, allow_blank=False, write_only=True, max_length=255, trim_whitespace=True
    )
    vehicles = serializers.SerializerMethodField()
    vehicles_count = serializers.SerializerMethodField()

    class Meta:
        model = OwnerProfile
        fields = [
            "id",
            "company",
            "owner",
            "owner_name",
            "owner_phone",
            "carrier_name",
            "country",
            "country_display",
            "center",
            "center_name",
            "city",
            "city_name",
            "location_label",
            "membership_type",
            "membership_type_display",
            "membership_number",
            "membership_date",
            "freeze_date",
            "member_commission_rate",
            "non_member_commission_rate",
            "effective_commission_rate",
            "notes",
            "vehicles",
            "vehicles_count",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["company", "created_at", "updated_at"]
        extra_kwargs = {"owner": {"required": False, "allow_null": True}}

    def _vehicles(self, obj):
        # عربيات صاحب العربية من Vehicle (مالكها) لا من قائمة مخزَّنة هنا.
        return [v for v in obj.owner.vehicles.all() if v.company_id == obj.company_id]

    def get_vehicles(self, obj):
        return OwnerVehicleSerializer(self._vehicles(obj), many=True).data

    def get_vehicles_count(self, obj):
        return len(self._vehicles(obj))

    def validate(self, attrs):
        # نسبة عمولة الطرف تُحسب منها عمولة البوليصة، فنسبة فوق 100% أو سالبة
        # تُرفض هنا لا تُحفظ ثم تُخرج عمولة أكبر من المستحق.
        for field, label in (
            ("member_commission_rate", "نسبة عمولة العضو"),
            ("non_member_commission_rate", "نسبة عمولة غير العضو"),
        ):
            value = attrs.get(field, getattr(self.instance, field, None) if self.instance else None)
            if value is not None and (value < 0 or value > 100):
                raise serializers.ValidationError({field: f"{label} يجب أن تكون بين 0 و100."})
        # بلا فرع: ملف التعريف يخصّ صاحب العربية على مستوى الشركة، لا مستندًا فرعيًا.
        company = _company(self, attrs)
        if company is not None:
            attrs["company"] = company
        # الموقع: مركز أو بلد — واحد منهما لا الاثنان، وكلاهما من نفس الشركة.
        center = attrs.get("center", getattr(self.instance, "center", None) if self.instance else None)
        city = attrs.get("city", getattr(self.instance, "city", None) if self.instance else None)
        if center is not None and city is not None:
            raise serializers.ValidationError({"city": "اختر المركز أو البلد، لا الاثنين معًا."})
        _check(company, "center", center)
        _check(company, "city", city)
        carrier_name = attrs.pop("carrier_name", None)
        owner = attrs.get("owner", getattr(self.instance, "owner", None))
        if carrier_name is not None and carrier_name.strip():
            if self.instance is None and owner is None:
                attrs["owner"] = self._resolve_owner(company, carrier_name.strip())
            else:
                attrs["carrier_name"] = carrier_name.strip()
        elif self.instance is None and owner is None:
            raise serializers.ValidationError({"carrier_name": "اسم الناقل مطلوب."})
        _check(company, "owner", attrs.get("owner", owner))
        return attrs

    @staticmethod
    def _resolve_owner(company, name):
        """الناقل مورّد في هذا النظام: الاسم يُطابق مورّدًا موجودًا أو يُنشئه.

        المطابقة بالاسم غير الحساس لحالة الأحرف: كتابة الاسم نفسه مرتين لا
        تُنشئ مورّدًا ثانيًا. المورّد الذي له ملف ناقل بالفعل يُرفض برسالة
        واضحة بدل إنشاء ملف ثانٍ لصاحب واحد (OneToOne).
        """
        if company is None:
            raise serializers.ValidationError({"carrier_name": "الشركة مطلوبة."})
        existing = Supplier.objects.filter(company=company, name__iexact=name).first()
        if existing is not None:
            if OwnerProfile.objects.filter(owner=existing).exists():
                raise serializers.ValidationError(
                    {"carrier_name": f"الناقل «{existing.name}» مسجَّل بالفعل — عدّله من جدول الناقلين."}
                )
            return existing
        return Supplier.objects.create(company=company, name=name)

    def create(self, validated_data):
        validated_data.pop("carrier_name", None)
        return super().create(validated_data)

    def update(self, instance, validated_data):
        name = validated_data.pop("carrier_name", None)
        profile = super().update(instance, validated_data)
        if name:
            owner = profile.owner
            owner.name = name
            owner.save(update_fields=["name"])
        return profile


class ShipmentSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    """الشحنة: الشركة المشحون لها فوق، وتحتها من/إلى من قائمة البلاد + السعر + المنتج.

    - «من/إلى» بلد من `City` (نفس الشركة)، ونص `origin/destination` مرآة لاسمه.
    - المنتج صنف مسجل (وبيجيب كود ضريبته) أو اسم نصي حر.
    - الحالة الضريبية محسوبة: بلا كود ضريبة = معفوّ.
    """

    customer_name = serializers.CharField(source="customer.name", read_only=True)
    from_city_name = serializers.CharField(source="from_city.name", read_only=True)
    to_city_name = serializers.CharField(source="to_city.name", read_only=True)
    tax_code_name = serializers.CharField(source="tax_code.name", read_only=True)
    tax_rate = serializers.DecimalField(source="tax_code.rate", max_digits=5, decimal_places=2, read_only=True)
    tax_category = serializers.CharField(source="tax_code.category", read_only=True)
    is_tax_exempt = serializers.BooleanField(read_only=True)
    tax_status_display = serializers.SerializerMethodField()

    class Meta:
        model = Shipment
        fields = [
            "id",
            "company",
            "customer",
            "customer_name",
            "from_city",
            "from_city_name",
            "to_city",
            "to_city_name",
            "origin",
            "destination",
            "product",
            "product_name",
            "tax_code_name",
            "tax_rate",
            "tax_category",
            "is_tax_exempt",
            "tax_status_display",
            "weight",
            "price",
            "shipment_date",
            "status",
            "created_at",
        ]
        read_only_fields = ["company", "created_at"]

    def get_tax_status_display(self, obj) -> str:
        """خاضع بكذا٪ ولا معفوّ — من كود ضريبة المنتج، لا نسبة في الشاشة."""
        code = obj.tax_code
        if code is None:
            return "معفى"
        if code.category == "EXEMPT":
            return "معفى"
        return f"خاضع للضريبة {code.rate}%"

    # حقول الواقعة المالية للشحنة: بعد وجود بوليصة عليها صارت هذه القيم
    # منسوخة في مستند مرحّل، فتعديلها يجعل الشحنة والبوليصة تختلفان.
    _LOCKED_WHEN_WAYBILLED = {
        "customer",
        "from_city",
        "to_city",
        "origin",
        "destination",
        "product",
        "price",
        "weight",
    }

    def validate(self, attrs):
        attrs = super().validate(attrs)
        inst = self.instance
        if inst is not None:
            if inst.status in (Shipment.Status.DELIVERED, Shipment.Status.CANCELLED):
                # القفل شامل حتى الملاحظات: الشحنة المنتهية واقعة مسجّلة،
                # وأي تعديل عليها (ولو نصيًا) يغيّر مستندًا مُثبتًا.
                raise serializers.ValidationError(
                    "شحنة مسلَّمة أو ملغاة لا تُعدَّل — حتى ملاحظاتها؛ أنشئ شحنة جديدة بدل تغيير واقعة منتهية."
                )
            # البوليصة الملغاة لا تُقفل الشحنة: شحنة أُلغيت بوليصتها تبقى
            # قابلة للتصحيح بدل قفل أبدي. والمقارنة على القيمة المتغيّرة
            # فعلًا، فحفظ النموذج كاملًا بعد إصدار البوليصة لا يفشل.
            has_waybill = Waybill.objects.filter(shipment=inst).exclude(status=Waybill.Status.CANCELLED).exists()
            if has_waybill:
                changed = [
                    field
                    for field in self._LOCKED_WHEN_WAYBILLED
                    if field in attrs
                    and getattr(attrs[field], "pk", attrs[field])
                    != getattr(getattr(inst, field), "pk", getattr(inst, field))
                ]
                if changed:
                    raise serializers.ValidationError(
                        "الشحنة صدرت لها بوليصة: لا تُعدَّل بياناتها (العميل/المسار/السعر/المنتج/الوزن)."
                    )
        from_city = attrs.get("from_city", getattr(self.instance, "from_city", None))
        to_city = attrs.get("to_city", getattr(self.instance, "to_city", None))
        if from_city is not None and to_city is not None and from_city.pk == to_city.pk:
            raise serializers.ValidationError(
                {"to_city": "«إلى» لازم تكون بلدًا مختلفًا عن «من» — اختر بلد وصول غير بلد الشحن."}
            )
        product = attrs.get("product", getattr(self.instance, "product", None))
        name = (attrs.get("product_name") or getattr(self.instance, "product_name", "") or "").strip()
        if product is None and not name:
            raise serializers.ValidationError({"product_name": "اسم المنتج مطلوب — اختر منتجًا مسجلًا أو اكتب اسمه."})
        if not name and product is not None:
            attrs["product_name"] = product.name
        return attrs

    # الحقول التي تنسخها البوليصة من الشحنة لحظة إنشائها (الشحنة مصدرها).
    # تعديلها بعد وجود بوليصة يجعل مستندين يتكلمان عن واقعة واحدة برقمين
    # مختلفين، والبوليصة هي التي تحمل الإيراد والتكلفة.
    WAYBILL_COPIED_FIELDS = (
        "customer",
        "from_city",
        "to_city",
        "origin",
        "destination",
        "product",
        "product_name",
        "weight",
        "price",
    )

    def _save_shipment(self, save):
        try:
            with transaction.atomic():
                return save()
        except IntegrityError:
            raise serializers.ValidationError(
                {"detail": "تعذّر حفظ الشحنة — تحقق من بلد الشحن وبلد الوصول والمنتج."}
            ) from None

    def create(self, validated_data):
        return self._save_shipment(lambda: super(ShipmentSerializer, self).create(validated_data))

    def update(self, instance, validated_data):
        from .models import Waybill

        # البوليصة الملغاة لا تُقفل الشحنة: الإلغاء يُفرج الواقعة، والبوليصة
        # الملغاة لا تحمل إيرادًا ولا تكلفة — إبقاؤها قفلًا يمنع تصحيح الشحنة
        # أو إصدار بوليصة جديدة لها بلا أي مستند يمنع.
        if Waybill.objects.filter(shipment=instance).exclude(status=Waybill.Status.CANCELLED).exists():
            changed = [
                field
                for field in self.WAYBILL_COPIED_FIELDS
                if field in validated_data and validated_data[field] != getattr(instance, field)
            ]
            if changed:
                raise serializers.ValidationError(
                    "هذه الشحنة لها بوليصة — لا تُعدَّل بياناتها المنسوخة في البوليصة. "
                    "عدّل البوليصة، أو احذفها وهي مسودة ثم عدّل الشحنة."
                )
        return self._save_shipment(lambda: super(ShipmentSerializer, self).update(instance, validated_data))


class TripSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    customer_name = serializers.CharField(source="customer.name", read_only=True)
    vehicle_plate = serializers.CharField(source="vehicle.plate_number", read_only=True)
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    driver_display = serializers.SerializerMethodField()

    class Meta:
        model = Trip
        fields = [
            "id",
            "company",
            "branch",
            "branch_name",
            "vehicle",
            "vehicle_plate",
            "driver",
            "driver_name",
            "customer",
            "customer_name",
            "origin",
            "destination",
            "trip_date",
            "status",
            "status_display",
            "driver_display",
            "revenue",
            "distance_km",
            "created_at",
        ]
        read_only_fields = ["company", "created_at"]

    def get_driver_display(self, obj):
        """اسم السائق: السائق المسجَّل، وإلا الاسم المكتوب على الرحلة."""
        return obj.driver.name if obj.driver_id else (obj.driver_name or "")

    def validate(self, attrs):
        attrs = default_branch_for_create(self, attrs)
        c = _company(self, attrs)
        inst = self.instance
        branch = attrs.get("branch", getattr(inst, "branch", None))
        vehicle = attrs.get("vehicle", getattr(inst, "vehicle", None))
        driver = attrs.get("driver", getattr(inst, "driver", None))
        _check(c, "branch", branch)
        _check(c, "vehicle", vehicle)
        _check(c, "driver", driver)
        _check(c, "customer", attrs.get("customer", getattr(inst, "customer", None)))
        revenue = attrs.get("revenue", getattr(inst, "revenue", Decimal("0")))
        if revenue is not None and revenue < 0:
            raise serializers.ValidationError({"revenue": "إيراد الرحلة لا يكون سالبًا."})
        distance = attrs.get("distance_km", getattr(inst, "distance_km", Decimal("0")))
        if distance is not None and distance < 0:
            raise serializers.ValidationError({"distance_km": "مسافة الرحلة لا تكون سالبة."})
        # العربية والسائق على فرع الرحلة نفسه: رحلة على فرع بمركبة فرع آخر
        # تخلط تشغيل فرعين في مستند واحد.
        _check_branch(branch, "vehicle", vehicle)
        _check_branch(branch, "driver", driver)
        _check_branch_move(self, attrs)
        # رحلة عليها مصروفات مرحّلة لا تُنقل لفرع آخر: قيد المصروف وُسِّم
        # على فرعها القديم، فيظهر الإيراد في فرع والمصروف في فرع آخر
        # (تقرير ربحية الرحلات لكل فرع يرى نصف الحقيقة).
        if (
            inst is not None
            and "branch" in attrs
            and attrs.get("branch") is not None
            and attrs["branch"].pk != getattr(inst, "branch_id", None)
            and TripExpense.objects.filter(trip=inst, status=TripExpense.Status.POSTED).exists()
        ):
            raise serializers.ValidationError(
                {"branch": "الرحلة عليها مصروفات مرحّلة على فرعها الحالي — لا تُنقل لفرع آخر فينفصل الإيراد عن المصروف."}
            )
        # الحالة مسار أمامي: COMPLETED نهائية. الرجوع منها إلى PLANNED أو
        # IN_PROGRESS يعيد فتح رحلة قُرئ إيرادها وصُرفت مصروفاتها، فتُحسب
        # مرتين في تقارير الربحية. التصحيح بعكس المصروفات أو بإلغاء صريح.
        if inst is not None and "status" in attrs and attrs["status"] != inst.status:
            if inst.status == Trip.Status.COMPLETED and attrs["status"] in (
                Trip.Status.PLANNED,
                Trip.Status.IN_PROGRESS,
            ):
                raise serializers.ValidationError(
                    {"status": "الرحلة مكتملة — لا تعود مخططة أو جارية. اعكس مصروفاتها أو ألغِها صراحةً."}
                )
        # رحلة عليها مصروفات مرحّلة: الإيراد والحالة والعربية والسائق والعميل
        # والتاريخ صارت لقطات رُحّل عليها المصروف، فتعديلها يجعل تقرير
        # ربحية الرحلات/العربيات يخالف الدفتر (رحلة ملغاة بإيراد 1 ومصروف
        # 3,000 مرحّل على عربية لم تنفذها). الإلغاء يحتاج عكس المصروف أولًا.
        if inst is not None and TripExpense.objects.filter(trip=inst, status=TripExpense.Status.POSTED).exists():
            protected = ("revenue", "vehicle", "driver", "customer", "trip_date")
            changed = [field for field in protected if field in attrs and attrs.get(field) != getattr(inst, field)]
            cancelling = (
                "status" in attrs and attrs["status"] == Trip.Status.CANCELLED and inst.status != Trip.Status.CANCELLED
            )
            if cancelling:
                changed.append("status")
            if changed:
                raise serializers.ValidationError(
                    {
                        changed[0]: "الرحلة عليها مصروفات مرحّلة — لا يمكن تعديل إيرادها أو حالتها أو عربيتها"
                        " أو سائقها أو عميلها أو تاريخها. اعكس المصروفات أولًا."
                    }
                )
        return attrs


class ShipperProfileSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    customer_name = serializers.CharField(source="customer.name", read_only=True)
    delegate_name = serializers.CharField(source="delegate.full_name_ar", read_only=True)

    class Meta:
        model = ShipperProfile
        fields = [
            "id",
            "company",
            "customer",
            "customer_name",
            "delegate",
            "delegate_name",
            "notes",
            "is_active",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["company", "created_at", "updated_at"]

    def validate(self, attrs):
        c = _company(self, attrs)
        _check(c, "customer", attrs.get("customer", getattr(self.instance, "customer", None)))
        _check(c, "delegate", attrs.get("delegate", getattr(self.instance, "delegate", None)))
        return attrs


class OwnerAgreementSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    owner_name = serializers.CharField(source="owner.name", read_only=True)
    withholding_type_display = serializers.CharField(source="get_withholding_type_display", read_only=True)
    insurance_balance = serializers.SerializerMethodField()

    class Meta:
        model = OwnerAgreement
        fields = [
            "id",
            "company",
            "owner",
            "owner_name",
            "valid_from",
            "valid_to",
            "withholding_type",
            "withholding_type_display",
            "withholding_rate",
            "withholding_fixed",
            "release_month",
            "release_day",
            "enforce_release_date",
            "notes",
            "is_active",
            "insurance_balance",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["company", "created_at", "updated_at"]

    def get_insurance_balance(self, obj):
        return str(insurance_balance(obj.owner, obj.company))

    def validate(self, attrs):
        c = _company(self, attrs)
        owner = attrs.get("owner", getattr(self.instance, "owner", None))
        _check(c, "owner", owner)
        month = attrs.get("release_month", getattr(self.instance, "release_month", 12))
        day = attrs.get("release_day", getattr(self.instance, "release_day", 31))
        if not (1 <= month <= 12 and 1 <= day <= 31):
            raise serializers.ValidationError("تاريخ صرف التأمين/الادخار غير صحيح.")
        self._check_overlap(c, owner, attrs, self.instance)
        return attrs

    @staticmethod
    def _check_overlap(company, owner, validated_data, instance=None):
        valid_from = validated_data.get("valid_from", getattr(instance, "valid_from", None))
        valid_to = validated_data.get("valid_to", getattr(instance, "valid_to", None))
        if valid_from and valid_to and valid_to < valid_from:
            raise serializers.ValidationError({"valid_to": "نهاية سريان الاتفاق لا تسبق بدايته."})
        is_active = validated_data.get("is_active", getattr(instance, "is_active", True))
        if company is not None and owner is not None and is_active:
            try:
                assert_no_overlapping_owner_agreement(
                    company,
                    owner,
                    valid_from=valid_from,
                    valid_to=valid_to,
                    exclude_pk=getattr(instance, "pk", None),
                )
            except ValueError as exc:
                raise serializers.ValidationError({"owner": str(exc)}) from None

    @transaction.atomic
    def create(self, validated_data):
        company, owner = validated_data["company"], validated_data["owner"]
        Supplier.objects.select_for_update().get(pk=owner.pk)
        self._check_overlap(company, owner, validated_data)
        return super().create(validated_data)

    @transaction.atomic
    def update(self, instance, validated_data):
        locked = OwnerAgreement.objects.select_for_update().get(pk=instance.pk)
        owner = validated_data.get("owner", locked.owner)
        # A reassignment shares the same ordered supplier locks as other writes.
        list(Supplier.objects.filter(pk__in=[locked.owner_id, owner.pk]).order_by("pk").select_for_update())
        self._check_overlap(locked.company, owner, validated_data, locked)
        return super().update(locked, validated_data)


class RoutePriceSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    """سعر الشركة على خط: بلد من + بلد إلى + فترة سريان بلا تداخل.

    سعران ساريان لنفس (الشركة المشحون لها، الخط، نوع العربية) في نفس
    التاريخ يعني بوليصة بسعرين — يُرفض 400، والفترة الفارغة الطرف تبقى
    مفتوحة (بلا بداية = من الأزل، بلا نهاية = حتى إشعار آخر).
    """

    shipper_name = serializers.CharField(source="shipper.name", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    from_city_name = serializers.CharField(source="from_city.name", read_only=True)
    to_city_name = serializers.CharField(source="to_city.name", read_only=True)

    class Meta:
        model = RoutePrice
        fields = [
            "id",
            "company",
            "branch",
            "branch_name",
            "shipper",
            "shipper_name",
            "from_city",
            "from_city_name",
            "to_city",
            "to_city_name",
            "origin",
            "destination",
            "vehicle_type",
            "price",
            "effective_from",
            "effective_to",
            "is_active",
            "notes",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["company", "created_at", "updated_at"]

    def validate(self, attrs):
        attrs = default_branch_for_create(self, attrs)
        c = _company(self, attrs)
        _check(c, "shipper", attrs.get("shipper", getattr(self.instance, "shipper", None)))
        _check(c, "branch", attrs.get("branch", getattr(self.instance, "branch", None)))
        _check_branch_move(self, attrs)
        start = attrs.get("effective_from", getattr(self.instance, "effective_from", None))
        end = attrs.get("effective_to", getattr(self.instance, "effective_to", None))
        if start and end and end < start:
            raise serializers.ValidationError({"effective_to": "تاريخ انتهاء السعر قبل بدايته."})
        # نطاق السعر: صفر أو سالب يعني بوليصة بسعر بلا معنى تُرحَّل بلا إيراد.
        # الفحص على القيمة المُرسَلة فقط: صف قديم مخزَّن بسعر صفر يبقى قابلًا
        # لتعديل اسمه أو تعطيله — البيانات القديمة ما تتحبسش.
        sent = self.initial_data if hasattr(self.initial_data, "get") else {}
        price = attrs.get("price", getattr(self.instance, "price", None))
        if "price" in sent and price is not None and price <= 0:
            raise serializers.ValidationError({"price": "سعر الخط يجب أن يكون أكبر من صفر."})
        self._reject_priced_waybills(attrs)
        self._reject_overlap(attrs, c, start, end)
        return attrs

    # حقول هوية السعر: البوليصة تحمل مفتاح هذا الصف و«سعر الخط» الذي سُعّرت
    # به. تعديلها على صف استُخدم يغيّر أساس بوالص صادرة بأثر رجعي — الرقم
    # في البوليصة يبقى والرقم في سعر الخط يتغيّر، فيظهر «سعر معدّل» لم يحدث.
    PRICING_IDENTITY_FIELDS = ("price", "shipper", "from_city", "to_city", "vehicle_type", "effective_from")

    def _reject_priced_waybills(self, attrs):
        if self.instance is None:
            return
        changed = [field for field in self.PRICING_IDENTITY_FIELDS if field in attrs]
        if not changed:
            return
        from .models import Waybill

        if Waybill.objects.filter(route_price=self.instance).exists():
            raise serializers.ValidationError(
                "سعر الخط مستخدم في بوالص صادرة — لا تُعدَّل قيمته أو هويته. "
                "أنهِ سريانه بتاريخ («ساري إلى») أو أضف سعرًا جديدًا بتاريخ سريان لاحق."
            )

    def _reject_overlap(self, attrs, company, start, end):
        """سعران ساريان لنفس الخط في نفس الوقت: 400 برسالة عربية."""
        if company is None:
            return
        shipper = attrs.get("shipper", getattr(self.instance, "shipper", None))
        if shipper is None:
            return
        from_city = attrs.get("from_city", getattr(self.instance, "from_city", None))
        to_city = attrs.get("to_city", getattr(self.instance, "to_city", None))
        vehicle_type = attrs.get("vehicle_type", getattr(self.instance, "vehicle_type", ""))
        # مفتاح التداخل يشمل الفرع والنوع: سعران لفرعين مختلفين على نفس الخط
        # ليسا تداخلًا (كل فرع يسعّر خطه، وlookup_route_price يختار بفرعه)،
        # وكان الحارس يرفض الثاني بلا سبب.
        branch = attrs.get("branch", getattr(self.instance, "branch", None))
        rows = RoutePrice.objects.filter(company=company, shipper=shipper, is_active=True)
        rows = rows.filter(branch=branch) if branch is not None else rows.filter(branch__isnull=True)
        if vehicle_type:
            rows = rows.filter(vehicle_type=vehicle_type)
        if self.instance is not None:
            rows = rows.exclude(pk=self.instance.pk)
        origin_text = normalize_city_name(
            attrs.get("origin") or (from_city.name if from_city else "") or getattr(self.instance, "origin", "")
        )
        dest_text = normalize_city_name(
            attrs.get("destination") or (to_city.name if to_city else "") or getattr(self.instance, "destination", "")
        )
        new_start = start or datetime.date.min
        new_end = end or datetime.date.max
        for row in rows:
            same_origin = (
                row.from_city_id is not None and from_city is not None and row.from_city_id == from_city.pk
            ) or normalize_city_name(row.origin) == origin_text
            same_destination = (
                row.to_city_id is not None and to_city is not None and row.to_city_id == to_city.pk
            ) or normalize_city_name(row.destination) == dest_text
            if not (same_origin and same_destination):
                continue
            row_start = row.effective_from or datetime.date.min
            row_end = row.effective_to or datetime.date.max
            if new_start <= row_end and row_start <= new_end:
                raise serializers.ValidationError(
                    {
                        "effective_from": (
                            f"يوجد سعر سارٍ لنفس الخط في هذه الفترة "
                            f"({row.origin} → {row.destination}) — عدّل السعر القائم أو أنشئ فترة لا تتداخل معه."
                        )
                    }
                )


class WaybillExtraChargeSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    kind_display = serializers.CharField(source="get_kind_display", read_only=True)
    bearer_display = serializers.CharField(source="get_bearer_display", read_only=True)
    paid_by_display = serializers.CharField(source="get_paid_by_display", read_only=True)
    reimburse_to_display = serializers.CharField(source="get_reimburse_to_display", read_only=True)
    # الإيصال يُرفع فقط؛ يُقرأ باسمه ورابط تنزيل مقيّد بنطاق البوليصة،
    # لا بمسار التخزين الداخلي.
    receipt = serializers.FileField(required=False, allow_null=True, write_only=True)
    receipt_name = serializers.SerializerMethodField()
    receipt_download_url = serializers.SerializerMethodField()

    class Meta:
        model = WaybillExtraCharge
        fields = [
            "id",
            "waybill",
            "kind",
            "kind_display",
            "description",
            "amount",
            "bearer",
            "bearer_display",
            "charge_date",
            "paid_by",
            "paid_by_display",
            "reimburse_to",
            "reimburse_to_display",
            "receipt",
            "receipt_name",
            "receipt_download_url",
            "notes",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["created_at", "updated_at"]

    def validate(self, attrs):
        wb = attrs.get("waybill", getattr(self.instance, "waybill", None))
        if wb is not None and wb.status in (
            Waybill.Status.DELIVERED,
            Waybill.Status.INVOICED,
            Waybill.Status.SETTLED,
            Waybill.Status.CANCELLED,
        ):
            raise serializers.ValidationError("لا يمكن تعديل إضافات بوليصة مسلمة/مفوترة/مسوّاة/ملغاة.")
        # نقل الإضافة إلى بوليصة أخرى: البوليصة الحالية تُفحص أيضًا. كانت
        # الفحوص على البوليصة الجديدة وحدها، فنقل إضافة من بوليصة مسلّمة
        # إلى مسودة يمحوها من أرقام المسلّمة بعد قيدها (والعكس يضيف
        # إضافة إلى أرقام بوليصة مسلّمة).
        current = getattr(self.instance, "waybill", None)
        if current is not None and wb is not None and current.pk != wb.pk and current.status != Waybill.Status.DRAFT:
            raise serializers.ValidationError(
                {"waybill": "لا يمكن نقل إضافة من بوليصة مسلمة/مفوترة/مسوّاة/ملغاة — أرقامها قُيّدت بالفعل."}
            )
        amount = attrs.get("amount", getattr(self.instance, "amount", None))
        if amount is not None and amount <= 0:
            raise serializers.ValidationError({"amount": "المبلغ يجب أن يكون أكبر من صفر."})
        bearer = attrs.get("bearer", getattr(self.instance, "bearer", WaybillExtraCharge.Bearer.CLIENT))
        reimburse = attrs.get("reimburse_to", getattr(self.instance, "reimburse_to", "OWNER_DRIVER"))
        if bearer in (WaybillExtraCharge.Bearer.CLIENT, WaybillExtraCharge.Bearer.USER) and reimburse != "OWNER_DRIVER":
            raise serializers.ValidationError(
                {"reimburse_to": "الإضافة على الشركة أو علينا يجب تعويض صاحب العربية/السائق في التسوية."}
            )
        if bearer == WaybillExtraCharge.Bearer.OWNER and reimburse != "NONE":
            raise serializers.ValidationError({"reimburse_to": "الإضافة على صاحب العربية خصم موثق بلا تعويض."})
        # مصفوفة «من يتحمل × من دفع»: المحرك يعالج فقط التركيبات التي
        # يعرف لها من يُفوتر ومن يُعوَّض وهل خرج نقد. التركيبات الأخرى
        # (دفعناها عن الشركة/علينا، أو دفعت الشركة إضافة على المالك) كانت
        # تُقيَّد كأن غير الدافع دفعها فيضيع النقد أو يُدفع مرتين.
        paid_by = attrs.get("paid_by", getattr(self.instance, "paid_by", "DRIVER"))
        supported = {
            WaybillExtraCharge.Bearer.CLIENT: {"DRIVER", "OWNER"},
            WaybillExtraCharge.Bearer.USER: {"DRIVER", "OWNER"},
            WaybillExtraCharge.Bearer.OWNER: {"OWNER", "DRIVER", "USER"},
        }
        if paid_by not in supported[bearer]:
            raise serializers.ValidationError(
                {
                    "paid_by": (
                        "التركيبة غير مدعومة محاسبيًا: «يتحمله» مع «دفعها» بهذا الشكل لا يعرف النظام "
                        "لمن تُفوتر ولا من يُعوَّض. سجّل الإضافة بمن دفعها فعلًا، أو سدّدها في الخزينة "
                        "بمستند مستقل."
                    )
                }
            )
        if (
            attrs.get("kind", getattr(self.instance, "kind", None)) == WaybillExtraCharge.Kind.OTHER
            and not (attrs.get("description", getattr(self.instance, "description", "")) or "").strip()
        ):
            raise serializers.ValidationError({"description": "اكتب بيان الإضافة الأخرى."})
        return attrs

    def create(self, validated_data):
        obj = super().create(validated_data)
        refresh_waybill_snapshots(obj.waybill)
        obj.waybill.save()
        return obj

    def update(self, instance, validated_data):
        obj = super().update(instance, validated_data)
        refresh_waybill_snapshots(obj.waybill)
        obj.waybill.save()
        return obj

    def get_receipt_name(self, obj):
        return os.path.basename(obj.receipt.name) if obj.receipt else None

    def get_receipt_download_url(self, obj):
        if not obj.receipt:
            return None
        path = reverse("waybillextracharge-receipt", args=[obj.pk])
        request = self.context.get("request")
        return request.build_absolute_uri(path) if request is not None else path

    def validate_receipt(self, upload):
        """الإيصال مرفق كبقية المرفقات: أنواع آمنة، فحص محتوى، وحد 10 ميجابايت.

        كان الحقل يقبل أي ملف بأي حجم وبأي امتداد — مسار رفع بلا فحص.
        """
        from attachments.models import ALLOWED_EXTENSIONS, MAX_SIZE_BYTES
        from attachments.views import _content_matches_extension

        if upload is None:
            return upload
        ext = os.path.splitext(upload.name)[1].lstrip(".").lower()
        if ext not in ALLOWED_EXTENSIONS:
            raise serializers.ValidationError(
                f"نوع الملف غير مسموح ({ext}). الأنواع المسموحة: {', '.join(sorted(ALLOWED_EXTENSIONS))}."
            )
        if not _content_matches_extension(upload, ext):
            raise serializers.ValidationError("محتوى الملف لا يطابق نوعه المعلن.")
        if upload.size > MAX_SIZE_BYTES:
            raise serializers.ValidationError("حجم الملف يتجاوز 10 ميجابايت.")
        return upload


class WaybillSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    shipper_name = serializers.CharField(source="shipper.name", read_only=True)
    owner_name = serializers.CharField(source="owner.name", read_only=True)
    vehicle_plate = serializers.CharField(source="vehicle.plate_number", read_only=True)
    driver_name = serializers.CharField(source="driver.name", read_only=True)
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    pricing_mode_display = serializers.CharField(source="get_pricing_mode_display", read_only=True)
    withholding_type_display = serializers.CharField(source="get_withholding_type_display", read_only=True)
    invoice_number = serializers.CharField(source="sales_invoice.number", read_only=True)
    invoice_status = serializers.CharField(source="sales_invoice.status", read_only=True)
    shipment_label = serializers.SerializerMethodField()
    settlement_number = serializers.CharField(source="settlement.number", read_only=True)
    extra_charges = WaybillExtraChargeSerializer(many=True, read_only=True)
    additions = WaybillExtraChargeSerializer(many=True, read_only=True, source="extra_charges")
    additions_subtotal = serializers.SerializerMethodField()
    client_total = serializers.SerializerMethodField()
    grand_total = serializers.SerializerMethodField()
    owner_gross = serializers.SerializerMethodField()
    extras_client = serializers.SerializerMethodField()
    extras_owner = serializers.SerializerMethodField()
    extras_user = serializers.SerializerMethodField()

    class Meta:
        model = Waybill
        fields = [
            "id",
            "company",
            "branch",
            "branch_name",
            "number",
            "shipment",
            "shipment_label",
            "shipper",
            "shipper_name",
            "delegate",
            "delegate_name",
            "owner",
            "owner_name",
            "vehicle",
            "vehicle_plate",
            "driver",
            "driver_name",
            "origin",
            "destination",
            "pickup_date",
            "delivery_date",
            "cargo_description",
            "pieces",
            "weight",
            "volume",
            "route_price",
            "client_price",
            "price_overridden",
            "owner_price",
            "pricing_mode",
            "pricing_mode_display",
            "commission_rate",
            "commission_amount",
            "profit_amount",
            "tax_rate",
            "withholding_type",
            "withholding_type_display",
            "withholding_rate",
            "withholding_amount",
            "status",
            "status_display",
            "sales_invoice",
            "invoice_number",
            "invoice_status",
            "invoiced_at",
            "settlement",
            "settlement_number",
            "settled_at",
            "owner_journal",
            "delivered_at",
            "notes",
            "extra_charges",
            "additions",
            "additions_subtotal",
            "client_total",
            "grand_total",
            "owner_gross",
            "extras_client",
            "extras_owner",
            "extras_user",
            "created_by",
            "created_at",
            "updated_at",
        ]
        extra_kwargs = {
            # هذه الثلاثة تُقرأ من الشحنة حين تُختار، فليست مطلوبة في الطلب؛
            # إلزامها لمن لا شحنة له يجري في validate بعد النسخ.
            "shipper": {"required": False},
            "origin": {"required": False},
            "destination": {"required": False},
            # صاحب العربية يُقرأ من رقم اللوحة (قرار ٢ يناير): الشاشة لا تسأل
            # عنه، وvalidate يملؤه من المركبة أو يرفض لو اللوحة بلا صاحب.
            "owner": {"required": False},
            "driver": {"required": False},
            # رسالة التكرار تُصاغ في validate برسالة عربية واضحة (وتستثني
            # البوليصة نفسها عند التعديل)؛ القيد في قاعدة البيانات يبقى حارسًا.
            "shipment": {"validators": []},
        }
        read_only_fields = [
            "company",
            "number",
            "delegate_name",
            "commission_amount",
            "profit_amount",
            "withholding_type",
            "withholding_rate",
            "withholding_amount",
            "status",
            "sales_invoice",
            "invoiced_at",
            "settlement",
            "settled_at",
            "owner_journal",
            "delivered_at",
            "created_by",
            "created_at",
            "updated_at",
        ]

    def _amounts(self, obj):
        try:
            return compute_waybill_amounts(obj)
        except ValueError:
            return {
                "additions_subtotal": Decimal("0"),
                "client_total": Decimal("0"),
                "grand_total": Decimal("0"),
                "owner_gross": Decimal("0"),
                "extras": {"CLIENT": Decimal("0"), "OWNER": Decimal("0"), "USER": Decimal("0")},
            }

    def get_shipment_label(self, obj):
        shipment = obj.shipment
        return f"{shipment.origin} ← {shipment.destination}" if shipment is not None else ""

    def get_additions_subtotal(self, obj):
        return str(self._amounts(obj)["additions_subtotal"])

    def get_client_total(self, obj):
        return str(self._amounts(obj)["client_total"])

    def get_grand_total(self, obj):
        return str(self._amounts(obj)["grand_total"])

    def get_owner_gross(self, obj):
        return str(self._amounts(obj)["owner_gross"])

    def get_extras_client(self, obj):
        return str(self._amounts(obj)["extras"]["CLIENT"])

    def get_extras_owner(self, obj):
        return str(self._amounts(obj)["extras"]["OWNER"])

    def get_extras_user(self, obj):
        return str(self._amounts(obj)["extras"]["USER"])

    def validate(self, attrs):
        attrs = default_branch_for_create(self, attrs)
        company = _company(self, attrs)
        if company is not None:
            attrs["company"] = company
        inst = self.instance
        if inst is not None and inst.status in (
            Waybill.Status.DELIVERED,
            Waybill.Status.INVOICED,
            Waybill.Status.SETTLED,
            Waybill.Status.CANCELLED,
        ):
            # البوليصة بعد التسليم مستند مغلق: التاريخ والحمولة والقطع
            # جزء من الواقعة المسلَّمة (والفاتورة والمستخلص بُنيَا عليها)،
            # فتعديلها لاحقًا يغيّر مستندًا مُثبتًا بلا أثر عكسي.
            protected = {
                "branch",
                "shipment",
                "shipper",
                "delegate",
                "owner",
                "vehicle",
                "driver",
                "origin",
                "destination",
                "pickup_date",
                "delivery_date",
                "cargo_description",
                "pieces",
                "weight",
                "volume",
                "route_price",
                "client_price",
                "owner_price",
                "pricing_mode",
                "commission_rate",
                "tax_rate",
            }
            if protected.intersection(attrs):
                raise serializers.ValidationError("لا يمكن تعديل بيانات بوليصة مسلمة/مفوترة/مسوّاة/ملغاة.")
        # البوليصة من شحنة: الشحنة هي مصدر بياناتها (الشركة المشحون لها، من/إلى،
        # السعر، المنتج) — تُنسخ هنا ولا تُقبل من الطلب. سعر صاحب العربية وحده
        # يُدخَل في البوليصة، والباقي قراءة فقط فلا يختلف مستندان على نفس الواقعة.
        shipment = attrs.get("shipment", getattr(inst, "shipment", None))
        if inst is not None and "shipment" in attrs and attrs.get("shipment") != inst.shipment:
            raise serializers.ValidationError({"shipment": "لا تُغيَّر شحنة البوليصة بعد إنشائها."})
        price_from_shipment = False
        if shipment is not None:
            _check(company, "shipment", shipment)
            duplicate = Waybill.objects.filter(shipment=shipment)
            if inst is not None:
                duplicate = duplicate.exclude(pk=inst.pk)
            if duplicate.exists():
                raise serializers.ValidationError(
                    {"shipment": "هذه الشحنة لها بوليصة بالفعل — بوليصة واحدة لكل شحنة لمكان واحد."}
                )
            if shipment.customer_id:
                if attrs.get("shipper") not in (None, shipment.customer):
                    raise serializers.ValidationError(
                        {"shipper": "الشركة المشحون لها تُقرأ من الشحنة — لا تُعدَّل في البوليصة."}
                    )
                attrs["shipper"] = shipment.customer
            shipment_origin, shipment_destination = shipment_route(shipment)
            for field, label, value in (
                ("origin", "من", shipment_origin),
                ("destination", "إلى", shipment_destination),
            ):
                if attrs.get(field) not in (None, "", value):
                    raise serializers.ValidationError({field: f"«{label}» تُقرأ من الشحنة — لا تُعدَّل في البوليصة."})
                attrs[field] = value
            if shipment.price is not None:
                sent_price = attrs.get("client_price")
                if sent_price not in (None, "") and Decimal(str(sent_price)) != shipment.price:
                    raise serializers.ValidationError(
                        {"client_price": "سعر الشركة يُقرأ من الشحنة — لا يُعدَّل في البوليصة."}
                    )
                attrs["client_price"] = shipment.price
                price_from_shipment = True
            if shipment.weight is not None and attrs.get("weight") in (None, ""):
                attrs["weight"] = shipment.weight
            cargo = shipment_cargo(shipment)
            if cargo:
                if attrs.get("cargo_description") not in (None, "", cargo):
                    raise serializers.ValidationError(
                        {"cargo_description": "وصف الحمولة يُقرأ من الشحنة — لا يُعدَّل في البوليصة."}
                    )
                attrs["cargo_description"] = cargo
        vals = {
            f: attrs.get(f, getattr(inst, f, None))
            for f in (
                "branch",
                "shipper",
                "delegate",
                "owner",
                "vehicle",
                "driver",
                "origin",
                "destination",
                "pickup_date",
                "client_price",
                "owner_price",
                "pricing_mode",
                "commission_rate",
            )
        }
        if inst is None:
            # بلا شحنة: هذه الثلاثة تُرسل في الطلب كما كانت قبل شاشة الشحنة.
            missing = {
                field: "هذا الحقل مطلوب." for field in ("shipper", "origin", "destination") if not vals.get(field)
            }
            if missing:
                raise serializers.ValidationError(missing)
        # صاحب العربية يُقرأ من اللوحة: المستخدم بيكتب رقم السيارة فقط، والطرف
        # بيظهر تحته. لو اللوحة مش مربوطة بصاحب، الحفظ يُرفض برسالة واضحة بدل
        # بوليصة بلا طرف مالي.
        if vals.get("owner") is None and vals.get("vehicle") is not None:
            if vals["vehicle"].owner_id is None:
                raise serializers.ValidationError(
                    {"vehicle": "اللوحة دي مش مربوطة بصاحب عربية — اربطها من شاشة «العربيات والسائقون» الأول."}
                )
            vals["owner"] = vals["vehicle"].owner
            attrs["owner"] = vals["owner"]
        for f in ("branch", "shipper", "delegate", "owner", "vehicle", "driver"):
            _check(company, f, vals[f])
        # العربية والسائق على فرع البوليصة نفسه: بلا هذا كان يمكن إنشاء بوليصة
        # فرعٍ بمركبة/سائق فرع آخر أو بلا فرع أصلًا.
        _check_branch(vals["branch"], "vehicle", vals["vehicle"])
        _check_branch(vals["branch"], "driver", vals["driver"])
        if (
            vals["vehicle"] is not None
            and vals["owner"] is not None
            and vals["vehicle"].owner_id not in (None, vals["owner"].pk)
        ):
            raise serializers.ValidationError({"vehicle": "العربية تابعة لصاحب عربية آخر."})
        if (
            vals["driver"] is not None
            and vals["owner"] is not None
            and vals["driver"].owner_id not in (None, vals["owner"].pk)
        ):
            raise serializers.ValidationError({"driver": "السائق تابع لصاحب عربية آخر."})
        explicit = "client_price" in attrs and attrs.get("client_price") not in (None, "")
        if price_from_shipment:
            # السعر جاء من الشحنة لا من سعر الخط: لا يُستبدل بسعر الخط أدناه،
            # ويُعلَّم «معدّلًا» فقط إن خالف سعر الخط (سعر الشحنة هو الحاكم).
            explicit = True
        frozen_financials = inst is not None and inst.status in (
            Waybill.Status.CONFIRMED,
            Waybill.Status.IN_TRANSIT,
        )
        if frozen_financials:
            # السعر المتفق عليه مجمّد: تعديل تاريخ التحميل (أو غيره من
            # بيانات التشغيل) لا يعيد اشتقاق سعر الخط ولا يغيّر السعر.
            # وإرسال route_price صريحًا يُرفض برسالة، لا يُشال بصمت فيرجع
            # 200 بلا أثر ويظن العميل أن السعر تغيّر.
            if "route_price" in attrs:
                raise serializers.ValidationError(
                    {"route_price": "سعر الخط مجمّد بعد تأكيد البوليصة — ألغِ البوليصة أو أنشئ بوليصة جديدة."}
                )
        elif company is not None and vals["shipper"] is not None and vals["origin"] and vals["destination"]:
            route = lookup_route_price(
                company=company,
                shipper=vals["shipper"],
                origin=vals["origin"],
                destination=vals["destination"],
                vehicle_type=vals["vehicle"].vehicle_type if vals["vehicle"] else "",
                on_date=vals["pickup_date"],
                branch=vals["branch"],
            )
            if route is not None:
                attrs["route_price"] = route
                if not explicit and (inst is None or not inst.client_price):
                    attrs["client_price"] = route.price
                    vals["client_price"] = route.price
                    attrs["price_overridden"] = False
                elif explicit:
                    attrs["price_overridden"] = Decimal(str(attrs["client_price"])) != route.price
            elif explicit:
                attrs["route_price"] = None
                attrs["price_overridden"] = True
        if price_from_shipment and not frozen_financials:
            # سعر الشحنة هو الحاكم: لا يوصف بأنه «معدّل يدويًا» إلا إذا خالف
            # سعر خط مسجّلًا فعليًا.
            route_price = attrs.get("route_price")
            attrs["price_overridden"] = route_price is not None and (
                Decimal(str(attrs["client_price"])) != route_price.price
            )
        # نسبة العمولة الافتراضية من صاحب العربية حسب نوع عضويته: الشاشة
        # لا تعيد كتابة نسبة موجودة على الطرف، والنسبة المرسلة صراحةً تُحترم.
        mode = attrs.get("pricing_mode") or Waybill.PricingMode.SPREAD
        if mode == Waybill.PricingMode.COMMISSION and not attrs.get("commission_rate"):
            profile = owner_profile_for(company, vals["owner"])
            if profile is not None and profile.effective_commission_rate:
                attrs["commission_rate"] = profile.effective_commission_rate
                vals["commission_rate"] = profile.effective_commission_rate
        probe = Waybill(
            company=company,
            shipper=vals["shipper"],
            owner=vals["owner"],
            origin=vals["origin"] or "",
            destination=vals["destination"] or "",
            client_price=vals["client_price"] or Decimal("0"),
            owner_price=vals["owner_price"] or Decimal("0"),
            pricing_mode=vals["pricing_mode"] or Waybill.PricingMode.SPREAD,
            commission_rate=vals["commission_rate"] or Decimal("0"),
        )
        if inst is not None:
            probe.pk = inst.pk
        day = attrs.get("pickup_date") or (inst.pickup_date if inst is not None else None)
        try:
            assert_owner_not_frozen(company, vals["owner"], day or clock_today())
        except ValueError as exc:
            raise serializers.ValidationError(str(exc)) from exc
        try:
            compute_waybill_amounts(probe)
        except ValueError as exc:
            raise serializers.ValidationError(str(exc)) from exc
        return attrs

    def create(self, validated_data):
        from django.db import IntegrityError, transaction

        with transaction.atomic():
            # بلا رقم: الرقم يُمنح عند أول خروج من المسودة (التأكيد)
            # في logistics.services.transition_waybill.
            wb = Waybill(**validated_data)
            refresh_waybill_snapshots(wb)
            try:
                with transaction.atomic():
                    wb.save()
            except IntegrityError as exc:
                # طلبان متزامنان لنفس الشحنة: القيد الفريد في القاعدة هو
                # الحكم الأخير، ورسالته العربية لا خطأ خادم.
                if (
                    validated_data.get("shipment_id")
                    and Waybill.objects.filter(shipment_id=validated_data["shipment_id"]).exists()
                ):
                    raise serializers.ValidationError(
                        {"shipment": "هذه الشحنة لها بوليصة بالفعل — بوليصة واحدة لكل شحنة لمكان واحد."}
                    ) from exc
                raise
            return wb

    # بوليصة تم تسليمها/فوترتها/تسويتها مستند منتهٍ: تعديل ملحوظاتها كان
    # يعيد حساب الاحتجاز من اتفاقية صاحب العربية النشطة اليوم، فيتغيّر
    # مبلغ قديم مسجَّل (450 صار 1,800) بلا أي مستند يفسّره. التعديل بعد
    # الإغلاق يقتصر على البيانات الوصفية، والحقول المالية مقفولة.
    _CLOSED_STATUSES = (
        Waybill.Status.DELIVERED,
        Waybill.Status.INVOICED,
        Waybill.Status.SETTLED,
        Waybill.Status.CANCELLED,
    )
    _FINANCIAL_FIELDS = (
        "client_price",
        "owner_price",
        "route_price",
        "pricing_mode",
        "commission_rate",
        "tax_rate",
        "withholding_type",
        "withholding_rate",
        "withholding_amount",
        "shipper",
        "owner",
        # المندوب: عمولات المندوب تُنسب إليه وتُحسب من البوليصة، فتغييره
        # بعد التأكيد ينقل عمولة مستند مؤكد إلى مندوب آخر بلا أثر.
        "delegate",
        # الفرع: نقله بعد التأكيد يغيّر قيده وتقرير فرعه وفاتورته.
        "branch",
        # الشحنة مصدر بيانات البوليصة المالية (العميل/المسار/السعر).
        "shipment",
    )

    def _changed_fields(self, instance, validated_data):
        """الحقول التي أرسلها العميل فعلًا وتغيّرت قيمتها.

        المقارنة على `self.initial_data` لا على `validated_data`: الأخير
        يحتوي حقولًا مشتقة (سعر الخط يُعاد حسابه من تاريخ التحميل) فكان
        يرفض تعديلًا مشروعًا بحجة تغيير مالي لم يرسله العميل. والمقارنة
        بالقيمة الفعلية تسمح بحفظ النموذج كاملًا بلا تغيير.
        """
        sent = self.initial_data if hasattr(self.initial_data, "get") else {}
        changed = []
        for field in self._FINANCIAL_FIELDS:
            if field not in sent:
                continue
            new_value = validated_data.get(field, getattr(instance, field))
            current = getattr(instance, field)
            if getattr(new_value, "pk", new_value) != getattr(current, "pk", current):
                changed.append(field)
        return changed

    def update(self, instance, validated_data):
        # قفل مالي من التأكيد: بعد التأكيد صار على الشركة التزام بسعر متفق
        # عليه مع صاحب العربية، وتعديل السعر/العمولة/الاحتجاز/الطرف المالي
        # أو الفرع/الشحنة عبر الـAPI كان يغيّر مستندًا مؤكدًا حتى التسليم.
        # بيانات التشغيل (ومنها تاريخ التحميل) تبقى قابلة للتعديل، لكن سعر
        # الخط نفسه مجمّد فلا يُعاد اشتقاقه من التاريخ الجديد.
        if instance.status in (Waybill.Status.CONFIRMED, Waybill.Status.IN_TRANSIT):
            if self._changed_fields(instance, validated_data):
                raise serializers.ValidationError(
                    "البوليصة مؤكدة — لا تُعدَّل قيمها المالية أو فرعها أو شحنتها بعد التأكيد. "
                    "ألغِ البوليصة أو أنشئ بوليصة جديدة."
                )
        if instance.status in self._CLOSED_STATUSES:
            changed = self._changed_fields(instance, validated_data)
            if changed:
                raise serializers.ValidationError(
                    f"البوليصة {instance.get_status_display()} — لا تُعدَّل قيمها المالية بعد الإغلاق."
                )
            # بلا refresh_waybill_snapshots: لقطات الاحتجاز والربح تبقى كما
            # كانت وقت التسليم/التسوية، فلا تغيّرها اتفاقية اليوم.
            for f, v in validated_data.items():
                setattr(instance, f, v)
            instance.save()
            return instance
        for f, v in validated_data.items():
            setattr(instance, f, v)
        refresh_waybill_snapshots(instance)
        instance.save()
        return instance


class OwnerClaimSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    owner_name = serializers.CharField(source="owner.name", read_only=True)
    waybill_number = serializers.SerializerMethodField()
    shipper_name = serializers.CharField(source="waybill.shipper.name", read_only=True)
    kind_display = serializers.CharField(source="get_kind_display", read_only=True)
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    remaining = serializers.DecimalField(max_digits=14, decimal_places=2, read_only=True)
    shipper = serializers.SerializerMethodField()
    shipper_settlement = serializers.SerializerMethodField()
    shipper_settlements = serializers.SerializerMethodField()
    shipper_remaining = serializers.SerializerMethodField()
    # رقم القيد معرّفه: الشاشة كانت بتعرض الحالة بس، والقيد مالوش طريق (٢٨ ديسمبر).
    journal_number = serializers.SerializerMethodField()

    def get_journal_number(self, obj):
        return obj.journal_entry.number if obj.journal_entry_id else None

    def get_shipper(self, obj):
        """الشركة المشحون لها (معرّفها) — لاختيار فاتورة الخصم في شاشة المطالبات."""
        return obj.waybill.shipper_id if obj.waybill_id else None

    def _posted_settlements(self, obj):
        if not obj.pk:
            return []
        if not hasattr(obj, "_posted_shipper_settlements"):
            obj._posted_shipper_settlements = list(obj.settlements.filter(status=OwnerClaimSettlement.Status.POSTED))
        return obj._posted_shipper_settlements

    def get_shipper_settlements(self, obj):
        return [
            {
                "id": settlement.pk,
                "method": settlement.method,
                "method_display": settlement.get_method_display(),
                "amount": str(settlement.amount),
                "write_off": str(settlement.write_off),
                "settlement_date": settlement.settlement_date,
                "sales_invoice": settlement.sales_invoice_id,
                # قيد السداد وقيد شطب الفرق — كلاهما يُفتح من سطر السداد نفسه.
                "journal_entry": settlement.journal_entry_id,
                "journal_number": settlement.journal_entry.number if settlement.journal_entry_id else None,
                "write_off_journal_entry": settlement.write_off_journal_entry_id,
                "write_off_journal_number": (
                    settlement.write_off_journal_entry.number if settlement.write_off_journal_entry_id else None
                ),
            }
            for settlement in self._posted_settlements(obj)
        ]

    def get_shipper_settlement(self, obj):
        rows = self.get_shipper_settlements(obj)
        return rows[0] if rows else None

    def get_shipper_remaining(self, obj):
        if obj.destination != OwnerClaim.Destination.SHIPPER:
            return "0.00"
        return f"{owner_claim_shipper_outstanding(obj, posted_settlements=self._posted_settlements(obj)):.2f}"

    def get_waybill_number(self, obj):
        # بوليصة مسودة بلا رقم تظهر «مسودة #<المعرّف>» لا فراغًا.
        return display_number(obj.waybill) if obj.waybill_id else ""

    class Meta:
        model = OwnerClaim
        fields = [
            "id",
            "company",
            "branch",
            "waybill",
            "waybill_number",
            "shipper",
            "shipper_name",
            "owner",
            "owner_name",
            "kind",
            "kind_display",
            "amount",
            "amount_applied",
            "remaining",
            "shipper_settlement",
            "shipper_settlements",
            "shipper_remaining",
            "reason",
            "deduction_source",
            "destination",
            "status",
            "status_display",
            "claim_date",
            "journal_entry",
            "journal_number",
            "approved_by",
            "approved_at",
            "created_by",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "company",
            "amount_applied",
            "status",
            "journal_entry",
            "journal_number",
            "approved_by",
            "approved_at",
            "created_by",
            "created_at",
            "updated_at",
        ]

    def validate(self, attrs):
        attrs = default_branch_for_create(self, attrs)
        c = _company(self, attrs)
        wb = attrs.get("waybill", getattr(self.instance, "waybill", None))
        owner = attrs.get("owner", getattr(self.instance, "owner", None))
        branch = attrs.get("branch", getattr(self.instance, "branch", None))
        _check(c, "waybill", wb)
        _check(c, "owner", owner)
        _check(c, "branch", branch)
        # مطالبة فرعٍ على بوليصة فرع آخر تُعتمد وتُخصم من تسوية لا تخصها.
        _check_branch(branch, "waybill", wb)
        if wb is not None and owner is not None and wb.owner_id != owner.pk:
            raise serializers.ValidationError({"owner": "صاحب العربية لا يطابق بوليصة المطالبة."})
        if self.instance is not None and self.instance.status != OwnerClaim.Status.DRAFT:
            raise serializers.ValidationError("لا يمكن تعديل مطالبة معتمدة/مخصومة/مرفوضة.")
        return attrs


class DriverCustodySerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    driver_name = serializers.CharField(source="driver.name", read_only=True)
    owner_name = serializers.CharField(source="owner.name", read_only=True)
    waybill_number = serializers.SerializerMethodField()
    remaining = serializers.DecimalField(max_digits=14, decimal_places=2, read_only=True)
    status_display = serializers.CharField(source="get_status_display", read_only=True)

    def get_waybill_number(self, obj):
        return display_number(obj.waybill) if obj.waybill_id else ""

    class Meta:
        model = DriverCustody
        fields = [
            "id",
            "company",
            "branch",
            "waybill",
            "waybill_number",
            "driver",
            "driver_name",
            "owner",
            "owner_name",
            "amount",
            "amount_recovered",
            "remaining",
            "custody_date",
            "treasury_account",
            "treasury_transaction",
            "status",
            "status_display",
            "notes",
            "created_by",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "company",
            "amount_recovered",
            "treasury_transaction",
            "status",
            "created_by",
            "created_at",
            "updated_at",
        ]


class OwnerAdvanceSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    owner_name = serializers.CharField(source="owner.name", read_only=True)
    remaining = serializers.DecimalField(max_digits=14, decimal_places=2, read_only=True)
    status_display = serializers.CharField(source="get_status_display", read_only=True)

    def validate(self, attrs):
        # مبلغ المستند المرحّل لا يُعدَّل: الأثر المحاسبي وقع بالمبلغ الأصلي،
        # وأي تغيير لاحق يمرّ بالعكس ثم مستند جديد — لا بتعديل صامت.
        instance = self.instance
        if instance is not None and instance.status != OwnerAdvance.Status.DRAFT:
            for field in ("amount", "owner", "advance_date", "treasury_account"):
                if field in attrs and attrs[field] != getattr(instance, field):
                    raise serializers.ValidationError({field: "لا يُعدَّل مستند مرحّل — اعكسه ثم أنشئ مستندًا جديدًا."})
        return attrs

    class Meta:
        model = OwnerAdvance
        fields = [
            "id",
            "company",
            "branch",
            "owner",
            "owner_name",
            "amount",
            "amount_recovered",
            "remaining",
            "advance_date",
            "treasury_account",
            "treasury_transaction",
            "status",
            "status_display",
            "notes",
            "created_by",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "company",
            "amount_recovered",
            "treasury_transaction",
            "status",
            "created_by",
            "created_at",
            "updated_at",
        ]


class OwnerSettlementCreateSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """تسوية صاحب العربية: الحمولة تُفحص كمسلسل قبل الخدمة.

    كان الـView يقرأ `request.data` مباشرة: بلا تحقق على مستوى الحقل، حقل
    مجهول يمرّ صامتًا، وصاحب عربية أو خزينة بلا فحص ملكية على مستوى الحقل.
    الخدمة تبقى صاحبة قواعد التسوية (البوالص، الخصومات، الصافي).
    """

    # صدى الشركة: الشاشات ترسل company مع الحفظ؛ تُقبل المطابقة وتُسقَط.
    company = serializers.PrimaryKeyRelatedField(read_only=True)
    owner = serializers.PrimaryKeyRelatedField(
        queryset=Supplier.objects.all(), error_messages={"does_not_exist": "صاحب العربية غير موجود."}
    )
    branch = serializers.PrimaryKeyRelatedField(queryset=Branch.objects.all(), required=False, allow_null=True)
    treasury_account = serializers.PrimaryKeyRelatedField(
        queryset=TreasuryAccount.objects.all(), required=False, allow_null=True
    )
    settlement_date = serializers.DateField(required=False, allow_null=True)
    waybill_ids = serializers.ListField(child=serializers.IntegerField(), allow_empty=False)
    # عناصر الخصم: معرّف وحده أو {id, amount} — الشكلان يقبلهما خدمة التسوية.
    claims = serializers.ListField(child=serializers.JSONField(), required=False, allow_empty=True)
    custodies = serializers.ListField(child=serializers.JSONField(), required=False, allow_empty=True)
    advances = serializers.ListField(child=serializers.JSONField(), required=False, allow_empty=True)
    notes = serializers.CharField(required=False, allow_blank=True, default="")
    # نسبة خصم المنبع على هذه التسوية؛ غيابها يعني نسبة الشركة (إعدادات
    # المحاسبة). صفر = بلا خصم منبع لهذه التسوية.
    wht_rate = serializers.DecimalField(
        max_digits=5, decimal_places=2, min_value=Decimal("0"), max_value=Decimal("100"), required=False
    )
    # سقف الخصم: ما لم يُخصم كاملًا يُبلَّغ صراحةً؛ ولا يمرّ ترحيل بمبالغ
    # أقل من المطلوب إلا بتأكيد صريح. والترتيب اختياري (كامل بلا تكرار).
    allow_partial_deductions = serializers.BooleanField(required=False, allow_null=True, default=None)
    deduction_priority = serializers.ListField(
        child=serializers.ChoiceField(choices=["claims", "custodies", "advances"]),
        required=False,
        allow_empty=False,
    )

    def validate_deduction_priority(self, value):
        if sorted(value) != sorted({"claims", "custodies", "advances"}):
            raise serializers.ValidationError("ترتيب الأولوية يشمل المطالبات والعهد والدفعات مرة واحدة لكل نوع.")
        return value

    def validate_waybill_ids(self, value):
        if not value:
            raise serializers.ValidationError("اختر بوليصة واحدة على الأقل للتسوية.")
        return value

    def _validate_items(self, value):
        for item in value:
            if isinstance(item, dict):
                if "id" not in item:
                    raise serializers.ValidationError("كل عنصر خصم يحتاج معرّفًا (id).")
            elif not isinstance(item, int) or isinstance(item, bool):
                raise serializers.ValidationError("عنصر الخصم معرّف رقمي أو كائن فيه id.")
        return value

    def validate_claims(self, value):
        return self._validate_items(value)

    def validate_custodies(self, value):
        return self._validate_items(value)

    def validate_advances(self, value):
        return self._validate_items(value)

    def validate(self, attrs):
        company = self._company()
        if company is not None:
            owner = attrs.get("owner")
            if owner is not None and owner.company_id != company.pk:
                raise serializers.ValidationError({"owner": "صاحب العربية ليس من شركة الطلب."})
            treasury = attrs.get("treasury_account")
            if treasury is not None and treasury.company_id != company.pk:
                raise serializers.ValidationError({"treasury_account": "حساب الخزينة ليس من شركة الطلب."})
        return attrs


class InsuranceReleaseCreateSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """الإفراج عن مستحقات التأمين: الحمولة تُفحص كمسلسل قبل الخدمة."""

    company = serializers.PrimaryKeyRelatedField(read_only=True)
    owner = serializers.PrimaryKeyRelatedField(
        queryset=Supplier.objects.all(), error_messages={"does_not_exist": "صاحب العربية غير موجود."}
    )
    branch = serializers.PrimaryKeyRelatedField(queryset=Branch.objects.all(), required=False, allow_null=True)
    treasury_account = serializers.PrimaryKeyRelatedField(queryset=TreasuryAccount.objects.all())
    amount = serializers.DecimalField(max_digits=14, decimal_places=2, min_value=Decimal("0.01"))
    release_date = serializers.DateField(required=False, allow_null=True)
    notes = serializers.CharField(required=False, allow_blank=True, default="")
    # صرف التأمين كمسودة: نفس حقل الدفعة المقدمة، وكان الفرع في الشاشة
    # يقرأه قبل التحقق فلا يصل إليه أبدًا (مسار ميت). إعلانه هنا يجعله
    # مقبولًا ويُرحَّل عبر post_document بعد المراجعة.
    as_draft = serializers.BooleanField(required=False, default=False)
    # T-07: صرف تأمين (2320) أو ادخار (2321) — كلٌّ من رصيده.
    kind = serializers.ChoiceField(choices=["INSURANCE", "SAVINGS"], required=False, default="INSURANCE")

    def validate(self, attrs):
        company = self._company()
        if company is not None:
            owner = attrs.get("owner")
            if owner is not None and owner.company_id != company.pk:
                raise serializers.ValidationError({"owner": "صاحب العربية ليس من شركة الطلب."})
            treasury = attrs.get("treasury_account")
            if treasury is not None and treasury.company_id != company.pk:
                raise serializers.ValidationError({"treasury_account": "حساب الخزينة ليس من شركة الطلب."})
        return attrs


class OwnerSettlementSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    owner_name = serializers.CharField(source="owner.name", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    waybills = serializers.SerializerMethodField()
    deductions = serializers.SerializerMethodField()
    journal_number = serializers.SerializerMethodField()

    def get_journal_number(self, obj):
        return obj.journal_entry.number if obj.journal_entry_id else None

    class Meta:
        model = OwnerSettlement
        fields = [
            "id",
            "company",
            "branch",
            "branch_name",
            "number",
            "owner",
            "owner_name",
            "settlement_date",
            "treasury_account",
            "gross_entitlement",
            "commission_total",
            "withholding_total",
            "insurance_total",
            "savings_total",
            "wht_rate",
            "wht_base",
            "wht_amount",
            "custody_total",
            "claims_total",
            "advances_total",
            "owner_extras_total",
            "net_paid",
            "status",
            "status_display",
            "journal_entry",
            "journal_number",
            "treasury_transaction",
            "notes",
            "waybills",
            "deductions",
            "created_by",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields

    def get_waybills(self, obj):
        return [
            {
                "id": l.waybill_id,
                "number": l.waybill.number,
                "shipper": l.waybill.shipper.name,
                "route": f"{l.waybill.origin} → {l.waybill.destination}",
                "entitlement": str(l.entitlement),
                "withholding": str(l.withholding),
                "owner_extras": str(l.owner_extras),
                "additions_subtotal": str(compute_waybill_amounts(l.waybill)["additions_subtotal"]),
                "reversed": l.reversed_at is not None,
            }
            for l in obj.lines.select_related("waybill__shipper").all()
        ]

    def get_deductions(self, obj):
        return [
            {
                "id": d.pk,
                "kind": d.kind,
                "amount": str(d.amount),
                "claim": d.claim_id,
                "custody": d.custody_id,
                "advance": d.advance_id,
                "reversed": d.reversed_at is not None,
            }
            for d in obj.deductions.all()
        ]


class CustodyAdvanceRefundSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    kind_display = serializers.CharField(source="get_kind_display", read_only=True)

    class Meta:
        model = CustodyAdvanceRefund
        fields = [
            "id",
            "branch",
            "kind",
            "kind_display",
            "custody",
            "advance",
            "amount",
            "refund_date",
            "treasury_account",
            "status",
            "status_display",
            "reversed_at",
            "notes",
            "created_at",
        ]
        read_only_fields = ["status", "reversed_at", "created_at"]


class InsuranceReleaseSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    owner_name = serializers.CharField(source="owner.name", read_only=True)
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    insurance_balance = serializers.SerializerMethodField()

    def validate(self, attrs):
        # نفس قاعدة الدفعة المقدمة: مستند صرف التأمين المرحّل لا يُعدَّل مبلغه.
        instance = self.instance
        if instance is not None and instance.status != InsuranceRelease.Status.DRAFT:
            for field in ("amount", "owner", "release_date", "treasury_account"):
                if field in attrs and attrs[field] != getattr(instance, field):
                    raise serializers.ValidationError({field: "لا يُعدَّل مستند مرحّل — اعكسه ثم أنشئ مستندًا جديدًا."})
        return attrs

    class Meta:
        model = InsuranceRelease
        fields = [
            "id",
            "company",
            "branch",
            "owner",
            "owner_name",
            "kind",
            "amount",
            "release_date",
            "treasury_account",
            "treasury_transaction",
            "status",
            "status_display",
            "notes",
            "insurance_balance",
            "created_by",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["company", "treasury_transaction", "status", "created_by", "created_at", "updated_at"]

    def get_insurance_balance(self, obj):
        return str(insurance_balance(obj.owner, obj.company))


class TransportInvoiceAdjustmentItemSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    customer_name = serializers.CharField(source="customer.name", read_only=True)
    account_name = serializers.CharField(source="account.name_ar", read_only=True)
    kind_display = serializers.CharField(source="get_kind_display", read_only=True)
    calc_type_display = serializers.CharField(source="get_calc_type_display", read_only=True)

    class Meta:
        model = TransportInvoiceAdjustmentItem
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

    # نوع الحساب المسموح بحسب نوع البند: إضافة على الفاتورة إيراد أو خصم
    # (تخفيض التزام)، وخصم منها يخفّض إيرادًا أو يحمّل مصروفًا. حساب أصل أو
    # حقوق ملكية هنا يقيّد بند الفاتورة على حساب لا علاقة له بها.
    _ALLOWED_ACCOUNT_KINDS = {
        TransportInvoiceAdjustmentItem.Kind.ADDITION: {
            ChartOfAccount.Kind.REVENUE,
            ChartOfAccount.Kind.LIABILITY,
        },
        TransportInvoiceAdjustmentItem.Kind.DEDUCTION: {
            ChartOfAccount.Kind.REVENUE,
            ChartOfAccount.Kind.EXPENSE,
        },
    }

    def validate(self, attrs):
        c = _company(self, attrs)
        _check(c, "customer", attrs.get("customer", getattr(self.instance, "customer", None)))
        _check(c, "account", attrs.get("account", getattr(self.instance, "account", None)))
        value = attrs.get("value", getattr(self.instance, "value", 0))
        if value is not None and value < 0:
            raise serializers.ValidationError({"value": "القيمة لا يمكن أن تكون سالبة."})
        kind = attrs.get("kind", getattr(self.instance, "kind", None))
        calc_type = attrs.get("calc_type", getattr(self.instance, "calc_type", None))
        account = attrs.get("account", getattr(self.instance, "account", None))
        # قاعدة الصفر على القيمة القادمة في الطلب أو عند الإنشاء فقط: صف
        # قديم مخزَّن بصفر (من قبل الضابط) لازم يبقى قابلًا لتعديل اسمه،
        # وإلا استحال إصلاحه من الشاشة.
        sent = self.initial_data if hasattr(self.initial_data, "get") else {}
        if value is not None and value == 0 and (self.instance is None or "value" in sent):
            raise serializers.ValidationError(
                {"value": "قيمة البند لا تكون صفرًا — صحّح القيمة المخزَّنة أو أدخل قيمة أكبر من صفر."}
            )
        # سقف النسبة: نسبة من قيمة النقل لا تتجاوز 100%، والنسبة غير الرقمية
        # أو السالبة مرفوضة أصلًا أعلاه.
        if calc_type == TransportInvoiceAdjustmentItem.CalcType.PERCENT and value is not None and value > 100:
            raise serializers.ValidationError({"value": "نسبة البند لا تتجاوز 100% من قيمة النقل."})
        tax_rate = attrs.get("tax_rate", getattr(self.instance, "tax_rate", 0))
        if tax_rate is not None and not (0 <= tax_rate <= 100):
            raise serializers.ValidationError({"tax_rate": "نسبة الضريبة بين 0 و100."})
        if kind in self._ALLOWED_ACCOUNT_KINDS and account is not None:
            if account.kind not in self._ALLOWED_ACCOUNT_KINDS[kind]:
                allowed = "، ".join(sorted(self._ALLOWED_ACCOUNT_KINDS[kind]))
                raise serializers.ValidationError(
                    {"account": f"حساب البند يجب أن يكون من نوع: {allowed} — لا {account.get_kind_display()}."}
                )
        return attrs


class TransportInvoiceAdjustmentSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    account_name = serializers.CharField(source="account.name_ar", read_only=True)
    kind_display = serializers.CharField(source="get_kind_display", read_only=True)

    class Meta:
        model = TransportInvoiceAdjustment
        fields = [
            "id",
            "invoice",
            "item",
            "name",
            "kind",
            "kind_display",
            "amount",
            "calc_type",
            "value",
            "account",
            "account_name",
            "tax_rate",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "invoice",
            "item",
            "name",
            "kind",
            "calc_type",
            "value",
            "account",
            "tax_rate",
            "created_at",
            "updated_at",
        ]


class TripExpenseSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    """مصروف رحلة — الإنشاء عبر خدمة post_trip_expense وحدها.

    لا يُسمح بإنشاء صف بلا قيد: `create` هنا يمرّر البيانات للخدمة التي
    ترحّل القيد (خزينة أو مستحق) وتحدّث عدّاد العربية في معاملة واحدة،
    فلا يوجد مسار يكتب مصروفًا بلا أثره المحاسبي.
    """

    branch_name = serializers.CharField(source="branch.name", read_only=True)
    vehicle_plate = serializers.CharField(source="vehicle.plate_number", read_only=True)
    kind_display = serializers.CharField(source="get_kind_display", read_only=True)
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    payment_source_display = serializers.CharField(source="get_payment_source_display", read_only=True)
    account_code = serializers.CharField(source="account.code", read_only=True)
    owner_warning = serializers.SerializerMethodField()

    def get_owner_warning(self, obj) -> str:
        """تحذير ظاهر: التزام مستحق بلا صاحب لن يظهر في أي تسوية مع مالك."""
        if obj.payment_source == TripExpense.PaymentSource.ACCRUED and obj.owner_id is None:
            return (
                "المصروف مستحق بلا صاحب عربية — للربط والتقارير فقط، ولا يُخصم في تسوية أي مالك؛ اربطه بصاحبه عند توفره."
            )
        return ""

    account_name = serializers.CharField(source="account.name_ar", read_only=True)
    treasury_account_name = serializers.CharField(source="treasury_account.name", read_only=True, default=None)
    trip_route = serializers.SerializerMethodField()
    trip_date = serializers.DateField(source="trip.trip_date", read_only=True, default=None)
    # الحساب اختياري في الطلب: غيابه يعني ربط «مصروفات الرحلات» للشركة،
    # والخدمة ترفض العملية برسالة تسمّي الربط إن لم يكن مربوطًا.
    account = serializers.PrimaryKeyRelatedField(
        queryset=ChartOfAccount.objects.all(),
        required=False,
        allow_null=True,
    )

    owner_name = serializers.CharField(source="owner.name", read_only=True)

    class Meta:
        model = TripExpense
        fields = [
            "id",
            "company",
            "branch",
            "branch_name",
            "trip",
            "trip_route",
            "trip_date",
            "vehicle",
            "vehicle_plate",
            "kind",
            "kind_display",
            "description",
            "amount",
            "expense_date",
            "odometer_km",
            "account",
            "account_code",
            "owner",
            "owner_name",
            "account_name",
            "payment_source",
            "payment_source_display",
            "owner_warning",
            "treasury_account",
            "treasury_account_name",
            "journal_entry",
            "status",
            "status_display",
            "notes",
            "created_at",
        ]
        read_only_fields = [
            "company",
            "branch",
            "vehicle",
            "journal_entry",
            "status",
            "created_at",
        ]

    def get_trip_route(self, obj):
        trip = obj.trip
        return f"{trip.origin} → {trip.destination}"

    def validate(self, attrs):
        company = self._company()
        trip = attrs.get("trip") or getattr(self.instance, "trip", None)
        if trip is not None and company is not None and trip.company_id != company.pk:
            raise serializers.ValidationError({"trip": "الرحلة يجب أن تتبع نفس الشركة."})
        amount = attrs.get("amount", getattr(self.instance, "amount", None))
        if amount is not None and amount <= 0:
            raise serializers.ValidationError({"amount": "مبلغ المصروف يجب أن يكون أكبر من صفر."})
        odometer = attrs.get("odometer_km", getattr(self.instance, "odometer_km", None))
        if odometer is not None and odometer < 0:
            raise serializers.ValidationError({"odometer_km": "قراءة العداد لا تكون سالبة."})
        # صاحب المصروف يخصّ المستحق فقط: «دفعه» على مصروف مدفوع من الخزينة
        # ادعاء كاذب بأن أحدهم دفع. مصروف مستحق بلا صاحب صريح يأخذ صاحب
        # عربية الرحلة، وإن كانت المركبة بلا صاحب يُسجّل بلا صاحب مع تحذير
        # في `owner_warning` (لا يُقفل المسار على مركبات بلا صاحب).
        payment_source = attrs.get("payment_source", TripExpense.PaymentSource.TREASURY)
        if attrs.get("owner") and payment_source != TripExpense.PaymentSource.ACCRUED:
            raise serializers.ValidationError({"owner": "صاحب المصروف يُحدَّد للمصروف المستحق فقط."})
        return attrs

    def create(self, validated_data):
        company = self._company()
        request = self.context.get("request")
        actor = getattr(request, "user", None) if request is not None else None
        branch = None
        if request is not None and hasattr(request, "query_params"):
            from core.permissions import branch_from_request

            branch = branch_from_request(request)
        expense = post_trip_expense(
            company=company,
            branch=validated_data.get("branch") or branch,
            trip=validated_data["trip"],
            kind=validated_data.get("kind", TripExpense.Kind.FUEL),
            amount=validated_data["amount"],
            expense_date=validated_data.get("expense_date"),
            account=validated_data.get("account"),
            payment_source=validated_data.get("payment_source", TripExpense.PaymentSource.TREASURY),
            treasury_account=validated_data.get("treasury_account"),
            description=validated_data.get("description", ""),
            odometer_km=validated_data.get("odometer_km"),
            notes=validated_data.get("notes", ""),
            actor=actor,
            owner=validated_data.get("owner"),
        )
        return expense


class CommissionTypeSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    """نوع عمولة: الاسم وطريقة الحساب والاتجاه والطبيعة والحساب من دليل الشركة.

    الحساب إلزامي ويجب أن يتبع شركة النوع وأن يوافق طبيعته، ولا يُنشئ
    البرنامج حسابًا بنفسه: الطلب بلا حساب (أو بحساب شركة أخرى) يُرفض 400.
    """

    # رسائل عربية صريحة: الحساب إلزامي، والبرنامج لا ينشئ حسابًا بدلًا من المفقود.
    account = serializers.PrimaryKeyRelatedField(
        queryset=ChartOfAccount.objects.all(),
        required=True,
        allow_null=False,
        error_messages={
            "required": "اختر حسابًا من دليل الحسابات — البرنامج لا ينشئ حسابات بنفسه.",
            "null": "اختر حسابًا من دليل الحسابات — البرنامج لا ينشئ حسابات بنفسه.",
            "does_not_exist": "الحساب المختار غير موجود في دليل حسابات هذه الشركة.",
            "incorrect_type": "الحساب المختار غير صالح.",
        },
    )
    account_name = serializers.CharField(source="account.name_ar", read_only=True)
    account_code = serializers.CharField(source="account.code", read_only=True)
    account_kind = serializers.CharField(source="account.kind", read_only=True)
    calc_method_display = serializers.CharField(source="get_calc_method_display", read_only=True)
    direction_display = serializers.CharField(source="get_direction_display", read_only=True)
    nature_display = serializers.CharField(source="get_nature_display", read_only=True)

    class Meta:
        model = CommissionType
        fields = [
            "id",
            "company",
            "name",
            "calc_method",
            "calc_method_display",
            "rate",
            "amount",
            "direction",
            "direction_display",
            "nature",
            "nature_display",
            "account",
            "account_name",
            "account_code",
            "account_kind",
            "is_active",
            "notes",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["company", "created_at", "updated_at"]

    def validate(self, attrs):
        from .commissions import validate_commission_type

        company = _company(self, attrs)
        account = attrs.get("account", getattr(self.instance, "account", None))
        if account is None:
            raise serializers.ValidationError(
                {"account": "اختر حسابًا من دليل الحسابات — البرنامج لا ينشئ حسابات بنفسه."}
            )
        _check(company, "account", account)
        name = (attrs.get("name", getattr(self.instance, "name", "")) or "").strip()
        if not name:
            raise serializers.ValidationError({"name": "اسم نوع العمولة مطلوب."})
        attrs["name"] = name
        duplicates = CommissionType.objects.filter(company=company, name__iexact=name)
        if self.instance is not None:
            duplicates = duplicates.exclude(pk=self.instance.pk)
        if duplicates.exists():
            raise serializers.ValidationError({"name": "يوجد نوع عمولة بنفس الاسم في هذه الشركة."})
        # الطريقة تحدد الحقل الفعّال: النسبة تُصفّر المبلغ، والمبلغ المقطوع يُصفّر النسبة.
        calc_method = attrs.get("calc_method", getattr(self.instance, "calc_method", None))
        if calc_method == CommissionType.CalcMethod.PERCENT:
            attrs["amount"] = Decimal("0")
        elif calc_method == CommissionType.CalcMethod.FIXED:
            attrs["rate"] = Decimal("0")
        candidate = CommissionType(
            company=company,
            account=account,
            name=name,
            calc_method=calc_method,
            rate=attrs.get("rate", getattr(self.instance, "rate", 0)),
            amount=attrs.get("amount", getattr(self.instance, "amount", 0)),
            direction=attrs.get("direction", getattr(self.instance, "direction", None)),
            nature=attrs.get("nature", getattr(self.instance, "nature", None)),
        )
        try:
            validate_commission_type(candidate)
        except ValueError as exc:
            raise serializers.ValidationError(str(exc)) from exc
        return attrs
