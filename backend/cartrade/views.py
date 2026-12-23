from rest_framework import viewsets
from rest_framework.filters import SearchFilter
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from core.permissions import CompanyScopedMixin, BranchScopedMixin, branch_from_request, write_branch_from_request
from .models import Vehicle, VehicleExpense, VehicleReservation
from .serializers import (
    ConvertReservationSerializer,
    ReceiveSerializer,
    ReserveSerializer,
    SellSerializer,
    ReverseWriteOffSerializer,
    WriteOffSerializer,
    VehicleExpenseSerializer,
    VehicleReservationSerializer,
    VehicleSerializer,
)
from . import services

READ = ("cartrade", "view")
CREATE = ("cartrade", "create")
EDIT = ("cartrade", "edit")
DELETE = ("cartrade", "delete")
POST = ("cartrade", "post")
REVERSE = ("cartrade", "reverse")
APPROVE = ("cartrade", "approve")


class Base(CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "create": CREATE,
        "update": EDIT,
        "partial_update": EDIT,
        "destroy": DELETE,
        "post": POST,
        "reverse": REVERSE,
        "approve": APPROVE,
        "receive": POST,
        "sell": POST,
        "reverse_sale": REVERSE,
        "write_off": POST,
        "reverse_write_off": REVERSE,
        "reserve": POST,
        "cancel": REVERSE,
        "cancel_vehicle": EDIT,
        "convert": POST,
        "expired": READ,
        "profitability": READ,
    }

    def get_queryset(self):
        return self.apply_branch_filter(super().get_queryset())

    def perform_create(self, serializer):
        branch = (
            serializer.validated_data.get("branch")
            or getattr(serializer.validated_data.get("vehicle"), "branch", None)
            or self.get_branch_for_create()
        )
        if branch is None:
            raise ValidationError({"branch": "الفرع إلزامي."})
        scope = write_branch_from_request(self.request)
        if scope and branch.pk != scope.pk:
            raise ValidationError({"branch": "الفرع خارج نطاقك."})
        serializer.save(company=self.get_company(), branch=branch, created_by=self.request.user)

    def perform_update(self, serializer):
        if getattr(serializer.instance, "status", None) not in (None, "DRAFT", "AVAILABLE", "RESERVED"):
            raise ValidationError("لا يُعدَّل مستند مرحّل/مباع.")
        serializer.save()

    def perform_destroy(self, instance):
        if getattr(instance, "status", None) not in (None, "DRAFT", "CANCELLED"):
            raise ValidationError("لا يُحذف إلا مسودة/ملغى.")
        instance.delete()

    def run(self, fn, obj, **kw):
        try:
            result = fn(obj, user=self.request.user, branch_scope=write_branch_from_request(self.request), **kw)
        except ValueError as e:
            raise ValidationError({"detail": str(e)}) from e
        return Response(self.get_serializer(result).data)


class VehicleViewSet(Base):
    queryset = (
        Vehicle.objects.select_related(
            "company", "branch", "product", "purchase_invoice_line__invoice", "sale_invoice_line__invoice"
        )
        .prefetch_related("reservations__customer")
        .all()
    )
    serializer_class = VehicleSerializer
    # فلترة الخادم: كانت الشاشة تجيب كل العربيات وتفلتر في المتصفح، فمع ٢٠٠
    # عربية يبقى التحميل زائدًا والترقيم بلا معنى.
    filter_backends = [SearchFilter]
    search_fields = ["chassis_number", "make", "model_name", "color", "engine_number"]

    def get_queryset(self):
        qs = super().get_queryset()
        status = (self.request.query_params.get("status") or "").strip()
        if not status:
            return qs
        if status not in Vehicle.Status.values:
            raise ValidationError({"status": "حالة عربية غير معروفة."})
        return qs.filter(status=status)

    @action(detail=True, methods=["post"])
    def receive(self, request, pk=None):
        s = ReceiveSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = dict(s.validated_data)
        vehicle = self.get_object()
        if not d.get("supplier"):
            d["supplier"] = services.get_or_create_individual_supplier(
                company=vehicle.company,
                name=d.pop("supplier_name", ""),
                phone=d.pop("supplier_phone", ""),
                national_id=d.pop("supplier_national_id", ""),
                user=request.user,
            )
        else:
            d.pop("supplier_name", None)
            d.pop("supplier_phone", None)
            d.pop("supplier_national_id", None)
        return self.run(services.receive_vehicle_purchase, vehicle, **d)

    @action(detail=True, methods=["post"])
    def sell(self, request, pk=None):
        s = SellSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        return self.run(services.sell_vehicle, self.get_object(), **s.validated_data)

    @action(detail=True, methods=["post"], url_path="reverse-sale")
    def reverse_sale(self, request, pk=None):
        return self.run(services.reverse_vehicle_sale, self.get_object())

    @action(detail=True, methods=["post"], url_path="write-off")
    def write_off(self, request, pk=None):
        """شطب عربية تالفة (CAR-4): خروج من المخزون بقيد 5200/1200 وسيريال DAMAGED."""
        s = WriteOffSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        try:
            vehicle, value, entry = services.write_off_damaged_vehicle(
                self.get_object(),
                user=request.user,
                branch_scope=write_branch_from_request(request),
                **s.validated_data,
            )
        except ValueError as e:
            raise ValidationError({"detail": str(e)}) from e
        data = self.get_serializer(vehicle).data
        data["write_off_value"] = str(value)
        data["journal_entry"] = entry.number if entry is not None else None
        return Response(data)

    @action(detail=True, methods=["post"], url_path="reverse-write-off")
    def reverse_write_off(self, request, pk=None):
        """عكس شطب عربية تالفة: صلاحية عكس + سبب مكتوب + تدقيق."""
        s = ReverseWriteOffSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        try:
            vehicle, value = services.reverse_write_off_damaged_vehicle(
                self.get_object(),
                user=request.user,
                branch_scope=write_branch_from_request(request),
                **s.validated_data,
            )
        except ValueError as e:
            raise ValidationError({"detail": str(e)}) from e
        data = self.get_serializer(vehicle).data
        data["reversed_value"] = str(value)
        return Response(data)

    @action(detail=True, methods=["post"])
    def reserve(self, request, pk=None):
        s = ReserveSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        try:
            result = services.reserve_vehicle(
                self.get_object(),
                user=request.user,
                branch_scope=write_branch_from_request(request),
                **s.validated_data,
            )
        except ValueError as e:
            raise ValidationError({"detail": str(e)}) from e
        return Response(VehicleReservationSerializer(result).data, status=201)

    @action(detail=True, methods=["post"], url_path="cancel")
    def cancel_vehicle(self, request, pk=None):
        return self.run(services.cancel_vehicle, self.get_object())

    @action(detail=False, methods=["get"])
    def profitability(self, request):
        return Response(
            services.vehicle_profitability(
                self.get_company(),
                branch=branch_from_request(request),
                date_from=request.query_params.get("date_from") or None,
                date_to=request.query_params.get("date_to") or None,
            )
        )


class VehicleExpenseViewSet(Base):
    queryset = VehicleExpense.objects.select_related("vehicle", "supplier", "landed_cost_document").all()
    serializer_class = VehicleExpenseSerializer

    @action(detail=True, methods=["post"])
    def post(self, request, pk=None):
        return self.run(services.post_vehicle_expense, self.get_object())

    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        return self.run(services.reverse_vehicle_expense, self.get_object())


class VehicleReservationViewSet(Base):
    queryset = VehicleReservation.objects.select_related("vehicle", "customer", "treasury_account").all()
    serializer_class = VehicleReservationSerializer
    http_method_names = ["get", "post", "head", "options"]

    def create(self, request, *args, **kwargs):
        """الحجز يُنشأ عبر خدمة الحجز: تربط العربون بالخزينة وتقفل العربية.

        الإنشاء الافتراضي كان يحفظ المستند وحده بلا عربون ولا تغيير حالة العربية.
        """
        s = ReserveSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = dict(s.validated_data)
        vehicle = d.pop("vehicle")
        try:
            doc = services.reserve_vehicle(
                vehicle, user=request.user, branch_scope=write_branch_from_request(request), **d
            )
        except ValueError as e:
            raise ValidationError({"detail": str(e)}) from e
        return Response(self.get_serializer(doc).data, status=201)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        return self.run(services.cancel_reservation, self.get_object())

    @action(detail=True, methods=["post"])
    def convert(self, request, pk=None):
        s = ConvertReservationSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        return self.run(services.convert_reservation_to_sale, self.get_object(), **s.validated_data)

    @action(detail=False, methods=["get"])
    def expired(self, request):
        return Response(
            self.get_serializer(
                services.expired_reservations(self.get_company(), branch_from_request(request)), many=True
            ).data
        )
