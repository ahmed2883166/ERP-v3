from rest_framework import viewsets
from rest_framework.views import APIView
from rest_framework.filters import SearchFilter
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from core.permissions import (
    BranchScopedMixin,
    CompanyScopedMixin,
    branch_from_request,
    company_from_request,
    write_branch_from_request,
)
from decimal import Decimal

from django.utils.dateparse import parse_date

from core.clock import today as clock_today
from .models import (
    Vehicle,
    VehicleExpense,
    VehicleInstallment,
    VehicleInstallmentPlan,
    VehicleReservation,
    VehicleTradeIn,
)
from .serializers import (
    ConvertReservationSerializer,
    EarlySettlementPolicySerializer,
    SettleEarlySerializer,
    VehicleEarlySettlementSerializer,
    CreateInstallmentPlanSerializer,
    CreateTradeInSerializer,
    PayInstallmentSerializer,
    ReverseTradeInSerializer,
    VehicleInstallmentPlanSerializer,
    VehicleInstallmentSerializer,
    VehicleTradeInSerializer,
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
        "pay": POST,
        "aging": READ,
        "due": READ,
        "overdue": READ,
        "trade_in_report": READ,
        "early_settlement_preview": READ,
        "early_settlement": POST,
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
        s = ReceiveSerializer(data=request.data, context=self.get_serializer_context())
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
        s = SellSerializer(data=request.data, context=self.get_serializer_context())
        s.is_valid(raise_exception=True)
        return self.run(services.sell_vehicle, self.get_object(), **s.validated_data)

    @action(detail=True, methods=["post"], url_path="reverse-sale")
    def reverse_sale(self, request, pk=None):
        return self.run(services.reverse_vehicle_sale, self.get_object())

    @action(detail=True, methods=["post"], url_path="write-off")
    def write_off(self, request, pk=None):
        """شطب عربية تالفة (CAR-4): خروج من المخزون بقيد 5200/1200 وسيريال DAMAGED."""
        s = WriteOffSerializer(data=request.data, context=self.get_serializer_context())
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
        s = ReverseWriteOffSerializer(data=request.data, context=self.get_serializer_context())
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
        s = ReserveSerializer(data=request.data, context=self.get_serializer_context())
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
        s = ReserveSerializer(data=request.data, context=self.get_serializer_context())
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
        s = ConvertReservationSerializer(data=request.data, context=self.get_serializer_context())
        s.is_valid(raise_exception=True)
        return self.run(services.convert_reservation_to_sale, self.get_object(), **s.validated_data)

    @action(detail=False, methods=["get"])
    def expired(self, request):
        return Response(
            self.get_serializer(
                services.expired_reservations(self.get_company(), branch_from_request(request)), many=True
            ).data
        )


class VehicleInstallmentPlanViewSet(Base):
    """جداول أقساط بيع العربيات (بند ٥٣) — إنشاء على فاتورة مرحّلة وقراءة."""

    queryset = VehicleInstallmentPlan.objects.select_related("invoice", "customer", "vehicle").all()
    serializer_class = VehicleInstallmentPlanSerializer
    http_method_names = ["get", "post", "head", "options"]
    filter_backends = [SearchFilter]
    search_fields = ["number", "customer__name", "invoice__number"]

    def get_queryset(self):
        qs = super().get_queryset()
        status = (self.request.query_params.get("status") or "").strip()
        if status:
            if status not in VehicleInstallmentPlan.Status.values:
                raise ValidationError({"status": "حالة جدول غير معروفة."})
            qs = qs.filter(status=status)
        customer = (self.request.query_params.get("customer") or "").strip()
        if customer.isdigit():
            qs = qs.filter(customer_id=int(customer))
        return qs.prefetch_related("installments")

    def create(self, request, *args, **kwargs):
        s = CreateInstallmentPlanSerializer(data=request.data, context=self.get_serializer_context())
        s.is_valid(raise_exception=True)
        d = dict(s.validated_data)
        invoice = d.pop("invoice")
        try:
            plan = services.create_installment_plan(
                invoice,
                user=request.user,
                branch_scope=write_branch_from_request(request),
                **d,
            )
        except ValueError as e:
            raise ValidationError({"detail": str(e)}) from e
        return Response(self.get_serializer(plan).data, status=201)

    @action(detail=True, methods=["get"], url_path="early-settlement-preview")
    def early_settlement_preview(self, request, pk=None):
        """أرقام تعجيل السداد قبل الترحيل — من سياسة الشركة على المتبقي."""
        plan = self.get_object()
        return Response(services.early_settlement_quote(plan))

    @action(detail=True, methods=["post"], url_path="early-settlement")
    def early_settlement(self, request, pk=None):
        """ترحيل تعجيل السداد: تصفية المتبقي وإقفال الجدول وقيد الأثر."""
        s = SettleEarlySerializer(data=request.data)
        s.is_valid(raise_exception=True)
        try:
            doc = services.settle_early(
                self.get_object(),
                user=request.user,
                branch_scope=write_branch_from_request(request),
                **s.validated_data,
            )
        except ValueError as e:
            raise ValidationError({"detail": str(e)}) from e
        return Response(VehicleEarlySettlementSerializer(doc).data, status=201)


class EarlySettlementPolicyView(APIView):
    """سياسة تعجيل سداد أقساط العربيات — قراءة وتعديل على مستوى الشركة."""

    permission_map = {"get": READ, "patch": EDIT, "put": EDIT}

    def get(self, request):
        company = company_from_request(request)
        return Response(EarlySettlementPolicySerializer(services.early_settlement_policy(company)).data)

    def _save(self, request, partial):
        company = company_from_request(request)
        row = services.early_settlement_policy(company)
        serializer = EarlySettlementPolicySerializer(row, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        serializer.save(updated_by=request.user)
        return Response(EarlySettlementPolicySerializer(row).data)

    def patch(self, request):
        return self._save(request, partial=True)

    def put(self, request):
        return self._save(request, partial=False)


class VehicleInstallmentViewSet(Base):
    """أقساط العربيات: القائمة والمستحق والمتأخر وسداد القسط (بند ٥٣)."""

    # الشركة والفرع على الخطة لا على القسط: `Base` يفلتر بـ`company` ثم
    # `branch`، والنموذج لا يحملهما — فكان الطلب يقع FieldError و500 على
    # القائمة والتفاصيل وسداد القسط (`get_object` يمر بنفس الـqueryset)،
    # فالشاشة بلا أقساط ولا سداد. المسار عبر الخطة هو مصدر النطاق الوحيد.
    company_field = "plan__company"
    branch_field = "plan__branch"

    queryset = VehicleInstallment.objects.select_related(
        "plan__customer", "plan__invoice", "plan__company", "plan__branch"
    ).all()
    serializer_class = VehicleInstallmentSerializer
    http_method_names = ["get", "post", "head", "options"]
    filter_backends = [SearchFilter]
    search_fields = ["plan__customer__name", "plan__invoice__number", "plan__number"]

    def get_queryset(self):
        qs = super().get_queryset()
        params = self.request.query_params
        plan = (params.get("plan") or "").strip()
        if plan.isdigit():
            qs = qs.filter(plan_id=int(plan))
        customer = (params.get("customer") or "").strip()
        if customer.isdigit():
            qs = qs.filter(plan__customer_id=int(customer))
        status = (params.get("status") or "").strip()
        if status:
            if status not in VehicleInstallment.Status.values:
                raise ValidationError({"status": "حالة قسط غير معروفة."})
            qs = qs.filter(status=status)
        if (params.get("overdue") or "").lower() in ("1", "true", "yes"):
            qs = qs.filter(status__in=["PENDING", "PARTIAL"], due_date__lt=clock_today())
        return qs

    @action(detail=True, methods=["post"])
    def pay(self, request, pk=None):
        s = PayInstallmentSerializer(data=request.data, context=self.get_serializer_context())
        s.is_valid(raise_exception=True)
        try:
            payment = services.pay_installment(
                self.get_object(),
                user=request.user,
                branch_scope=write_branch_from_request(request),
                **s.validated_data,
            )
        except ValueError as e:
            raise ValidationError({"detail": str(e)}) from e
        installment = payment.installment
        installment.refresh_from_db()
        data = self.get_serializer(installment).data
        data["receipt_number"] = payment.receipt.number if payment.receipt_id else None
        data["interest_entry"] = (
            payment.interest_txn.journal_entry.number
            if payment.interest_txn_id and payment.interest_txn.journal_entry_id
            else None
        )
        return Response(data, status=201)

    @staticmethod
    def _as_of(request):
        """تاريخ التقرير من الطلب — نص ISO يُحوَّل تاريخًا، والافتراضي اليوم."""
        raw = request.query_params.get("as_of")
        if not raw:
            return clock_today()
        parsed = parse_date(raw)
        if parsed is None:
            raise ValidationError({"as_of": "تاريخ غير صحيح (YYYY-MM-DD)."})
        return parsed

    # الزخرفة كانت على `_as_of` (staticmethod) بدل `aging`، فضاع المسار:
    # الشاشة تنادي /installments/aging/ فترجع 404 وتقرير أعمار الأقساط
    # لا يظهر أصلًا. الزخرفة الآن على الفعل نفسه.
    @action(detail=False, methods=["get"])
    def aging(self, request):
        return Response(
            services.installment_aging(self.get_company(), self._as_of(request), branch=branch_from_request(request))
        )

    @action(detail=False, methods=["get"])
    def due(self, request):
        as_of = self._as_of(request)
        days = request.query_params.get("days") or 30
        try:
            days = int(days)
        except (TypeError, ValueError):
            raise ValidationError({"days": "عدد الأيام رقم صحيح."}) from None
        return Response(
            services.due_installments(self.get_company(), as_of, days=days, branch=branch_from_request(request))
        )

    @action(detail=False, methods=["get"])
    def overdue(self, request):
        as_of = self._as_of(request)
        rows = services.due_installments(self.get_company(), as_of, days=0, branch=branch_from_request(request))
        rows["rows"] = [row for row in rows["rows"] if row["days_late"] > 0]
        rows["total"] = str(sum((Decimal(row["remaining"]) for row in rows["rows"]), Decimal("0")))
        return Response(rows)


class VehicleTradeInViewSet(Base):
    """مبادلات العربيات (بند ٥٤): إنشاء، عكس، وتقرير التقييم."""

    queryset = VehicleTradeIn.objects.select_related(
        "customer", "old_vehicle", "new_vehicle", "sale_invoice", "purchase_invoice"
    ).all()
    serializer_class = VehicleTradeInSerializer
    http_method_names = ["get", "post", "head", "options"]
    filter_backends = [SearchFilter]
    search_fields = ["old_vehicle__chassis_number", "customer__name", "sale_invoice__number"]

    def create(self, request, *args, **kwargs):
        s = CreateTradeInSerializer(data=request.data, context=self.get_serializer_context())
        s.is_valid(raise_exception=True)
        d = dict(s.validated_data)
        invoice = d.pop("sale_invoice")
        try:
            doc = services.create_trade_in(
                invoice,
                user=request.user,
                branch_scope=write_branch_from_request(request),
                **d,
            )
        except ValueError as e:
            raise ValidationError({"detail": str(e)}) from e
        return Response(self.get_serializer(doc).data, status=201)

    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        s = ReverseTradeInSerializer(data=request.data, context=self.get_serializer_context())
        s.is_valid(raise_exception=True)
        try:
            doc = services.reverse_trade_in(
                self.get_object(),
                user=request.user,
                branch_scope=write_branch_from_request(request),
                **s.validated_data,
            )
        except ValueError as e:
            raise ValidationError({"detail": str(e)}) from e
        return Response(self.get_serializer(doc).data)

    @action(detail=False, methods=["get"], url_path="report")
    def trade_in_report(self, request):
        return Response(
            services.trade_in_report(
                self.get_company(),
                date_from=request.query_params.get("date_from") or None,
                date_to=request.query_params.get("date_to") or None,
                branch=branch_from_request(request),
            )
        )
