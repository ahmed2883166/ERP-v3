"""واجهات النقل كوسيط — الانتقالات والمال عبر services.py فقط."""

import datetime
import functools
import os

from core.document_guards import assert_not_treasury_linked
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import Prefetch, Q
from django.db.models.deletion import ProtectedError
from django.http import FileResponse
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound
from rest_framework.exceptions import PermissionDenied
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.filters import SearchFilter
from rest_framework.response import Response
from rest_framework.views import APIView

from audit.history import DocumentHistoryMixin
from audit.mixins import AuditLogMixin
from core.list_filters import filter_by_date_range, filter_by_status
from core.models import Company
from core.permissions import (
    BranchScopedMixin,
    CompanyScopedMixin,
    branch_from_request,
    can_view_all_branches,
    fill_branch,
)
from partners.models import Supplier
from reports.exporting import export_response
from retail.models import SalesInvoice
from retail.serializers import SalesInvoiceSerializer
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
from .serializers import (
    CustodyAdvanceRefundSerializer,
    CenterSerializer,
    CitySerializer,
    CommissionTypeSerializer,
    GovernorateSerializer,
    DriverCustodySerializer,
    DriverSerializer,
    InsuranceReleaseSerializer,
    OwnerAdvanceSerializer,
    OwnerAgreementSerializer,
    OwnerClaimSerializer,
    OwnerProfileSerializer,
    InsuranceReleaseCreateSerializer,
    OwnerSettlementCreateSerializer,
    OwnerSettlementSerializer,
    RoutePriceSerializer,
    ShipperProfileSerializer,
    ShipmentSerializer,
    TransportInvoiceAdjustmentItemSerializer,
    TransportInvoiceAdjustmentSerializer,
    TripExpenseSerializer,
    TripSerializer,
    VehicleSerializer,
    WaybillExtraChargeSerializer,
    WaybillSerializer,
)
from .services import (
    create_insurance_release_draft,
    create_owner_advance_draft,
    post_insurance_release,
    post_owner_advance,
    approve_claim,
    create_invoice_from_waybills,
    create_owner_settlement,
    issue_driver_custody,
    issue_owner_advance,
    logistics_reports,
    post_legacy_savings_reclassification,
    preview_legacy_savings_reclassification,
    shipper_collections_report,
    reject_claim,
    release_insurance,
    release_waybill_invoice,
    reverse_driver_custody,
    reverse_insurance_release,
    reverse_owner_advance,
    settle_owner_claim,
    create_custody_advance_refund,
    reverse_custody_advance_refund,
    reverse_owner_claim,
    reverse_owner_claim_settlement,
    reverse_owner_settlement,
    reverse_trip_expense,
    reverse_waybill_delivery,
    transition_waybill,
    trip_expense_default_account,
    trip_profitability_report,
    waybill_profit_report,
    unbilled_revenue_report,
    vehicle_alerts,
    owners_aging_report,
)

READ = ("logistics", "view")
CREATE = ("logistics", "create")
EDIT = ("logistics", "edit")
DELETE = ("logistics", "delete")
POST = ("logistics", "post")
REVERSE = ("logistics", "reverse")
APPROVE = ("logistics", "approve")
BASE = {"list": READ, "retrieve": READ, "create": CREATE, "update": EDIT, "partial_update": EDIT, "destroy": DELETE}


def _explicit_confirmation(value) -> bool:
    """تأكيد صريح فقط: 1/true/yes (بعد trim وتصغير الحروف).

    أي قيمة أخرى — «false»، «0»، نص فارغ، أو غياب القيمة — تعني «لا تأكيد»،
    فلا يتحول التأكيد إلى نقيضه بقيمة نصية غير فاضية.
    """
    return str(value or "").strip().lower() in {"1", "true", "yes"}


def _err(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except DjangoValidationError as exc:
            raise DRFValidationError(
                exc.message_dict if hasattr(exc, "message_dict") else "؛ ".join(exc.messages)
            ) from exc
        except ValueError as exc:
            raise DRFValidationError(str(exc)) from exc

    return wrapper


def _date(value, field):
    if value in (None, ""):
        return None
    try:
        return datetime.date.fromisoformat(str(value))
    except ValueError as exc:
        raise DRFValidationError({field: "تاريخ غير صحيح."}) from exc


class CityViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    """قائمة أسماء البلاد — مصدر «من/إلى» في كل شاشات النقل.

    البلد الواحد مرة واحدة لكل شركة: التكرار (ولو بفرق مسافة أو حالة
    حرف أو همزة) يُرفض 400 برسالة عربية من المسلسل. البلد يتبع مركزًا في
    شجرة المواقع، ويُرشَّح بـ?center= من شاشة الشجرة.
    """

    queryset = City.objects.select_related("center", "center__governorate").all()
    serializer_class = CitySerializer
    permission_map = BASE
    filter_backends = [SearchFilter]
    search_fields = ["name"]

    def get_queryset(self):
        qs = super().get_queryset()
        center = self.request.query_params.get("center")
        return qs.filter(center_id=center) if center else qs

    def perform_create(self, serializer):
        serializer.save(company=self.get_company())

    def destroy(self, request, *args, **kwargs):
        """البلد المستخدم في مستند لا يُحذف — رسالة عربية بدل 500."""
        city = self.get_object()
        try:
            return super().destroy(request, *args, **kwargs)
        except ProtectedError:
            raise DRFValidationError(
                {"detail": f"البلد «{city.name}» مستخدم في شحنات أو بوالص أو أسعار خطوط — لا يُحذف."}
            ) from None


class GovernorateViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    """المحافظات — المستوى الأول في شجرة المواقع."""

    queryset = Governorate.objects.all()
    serializer_class = GovernorateSerializer
    permission_map = BASE
    filter_backends = [SearchFilter]
    search_fields = ["name"]

    def perform_create(self, serializer):
        serializer.save(company=self.get_company())

    def destroy(self, request, *args, **kwargs):
        """محافظة عليها مراكز لا تُحذف — تُحذف مراكزها أولًا صريحًا."""
        governorate = self.get_object()
        count = governorate.centers.count()
        if count:
            raise DRFValidationError(
                {"detail": f"المحافظة «{governorate.name}» عليها {count} مركز — احذف مراكزها أولًا."}
            )
        return super().destroy(request, *args, **kwargs)


class CenterViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    """المراكز — المستوى الثاني، تابعة لمحافظة، وتُرشَّح بـ?governorate=."""

    queryset = Center.objects.select_related("governorate").all()
    serializer_class = CenterSerializer
    permission_map = BASE
    filter_backends = [SearchFilter]
    search_fields = ["name", "governorate__name"]

    def get_queryset(self):
        qs = super().get_queryset()
        governorate = self.request.query_params.get("governorate")
        return qs.filter(governorate_id=governorate) if governorate else qs

    def perform_create(self, serializer):
        serializer.save(company=self.get_company())

    def destroy(self, request, *args, **kwargs):
        """مركز عليه بلاد لا يُحذف — البلاد تُنقل أو تُحذف أولًا."""
        center = self.get_object()
        count = center.cities.count()
        if count:
            raise DRFValidationError(
                {"detail": f"المركز «{center.name}» عليه {count} بلد — احذف بلاده أو انقلها أولًا."}
            )
        return super().destroy(request, *args, **kwargs)


class LocationTreeView(CompanyScopedMixin, APIView):
    """شجرة المواقع: محافظة ← مركز ← بلد في رد واحد.

    البلدان القديمة (بلا مركز) تُعاد في ``unassigned_cities`` فلا تختفي
    من الشجرة — الشاشة تعرضها في مجموعة «بلاد بلا مركز».
    """

    permission_map = {"get": READ}

    def get(self, request):
        company = self.get_company()
        centers = Center.objects.filter(company=company).order_by("name")
        cities = City.objects.filter(company=company).order_by("name")
        by_center = {}
        unassigned = []
        for city in cities:
            row = {"id": city.id, "name": city.name, "is_active": city.is_active}
            if city.center_id:
                by_center.setdefault(city.center_id, []).append(row)
            else:
                unassigned.append(row)
        by_governorate = {}
        for center in centers:
            by_governorate.setdefault(center.governorate_id, []).append(
                {
                    "id": center.id,
                    "name": center.name,
                    "is_active": center.is_active,
                    "cities": by_center.get(center.id, []),
                }
            )
        governorates = [
            {
                "id": gov.id,
                "name": gov.name,
                "is_active": gov.is_active,
                "centers": by_governorate.get(gov.id, []),
            }
            for gov in Governorate.objects.filter(company=company).order_by("name")
        ]
        return Response({"governorates": governorates, "unassigned_cities": unassigned})


class VehicleViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    queryset = Vehicle.objects.select_related("owner", "branch").all()
    serializer_class = VehicleSerializer
    permission_map = BASE
    filter_backends = [SearchFilter]
    search_fields = ["plate_number", "model", "vehicle_type", "owner__name"]

    def get_queryset(self):
        qs = self.apply_branch_filter(super().get_queryset())
        owner = self.request.query_params.get("owner")
        return qs.filter(owner_id=owner) if owner else qs

    def perform_create(self, serializer):
        # فرع المستند إلزامي: مركبة بلا فرع تظهر في كل الفروع.
        fill_branch(serializer, self)
        serializer.save(company=self.get_company())

    def destroy(self, request, *args, **kwargs):
        """حذف العربية مسموح بشرط ألا يكون عليها حركة واحدة.

        العربية التي عليها بوالص أو رحلات أو مصروفات رحلات تبقى في السجل
        التاريخي، فتُعلَّم «غير مفعّلة» بدل حذفها — والحكم هنا على الخادم
        لا على الشاشة وحدها، لأن كل مسارات الحذف تمر من هنا.
        """
        vehicle = self.get_object()
        counts = vehicle.movement_counts()
        if any(counts.values()):
            labels = {"waybills": "بوالص", "trips": "رحلات", "trip_expenses": "مصروفات رحلات"}
            parts = "، ".join(f"{labels.get(key, key)}: {value}" for key, value in counts.items() if value)
            raise DRFValidationError(
                {
                    "detail": (
                        f"العربية «{vehicle.plate_number}» عليها حركات ({parts}) — "
                        "لا تُحذف. علّمها «غير مفعّلة» بدل الحذف."
                    )
                }
            )
        try:
            return super().destroy(request, *args, **kwargs)
        except ProtectedError:
            raise DRFValidationError(
                {"detail": f"العربية «{vehicle.plate_number}» مستخدمة في مستندات أخرى — علّمها «غير مفعّلة» بدل الحذف."}
            ) from None


class DriverViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    queryset = Driver.objects.select_related("owner", "vehicle", "branch").prefetch_related("custodies").all()
    serializer_class = DriverSerializer
    permission_map = BASE
    filter_backends = [SearchFilter]
    search_fields = ["name", "phone", "license_number", "owner__name"]

    def get_queryset(self):
        qs = self.apply_branch_filter(super().get_queryset())
        owner = self.request.query_params.get("owner")
        return qs.filter(owner_id=owner) if owner else qs

    def perform_create(self, serializer):
        fill_branch(serializer, self)
        serializer.save(company=self.get_company())


def _linked_waybill(instance):
    """البوليصة المرتبطة بالشحنة إن وُجدت — بلا اعتماد على اسم العلاقة العكسية.

    الشحنة ← البوليصة علاقة واحدة-لواحد تُعرَّف على موديل البوليصة
    (`Waybill.shipment`). الشحنة هنا تفحص علاقاتها العكسية بنفسها بدل
    اسم محدَّد، فلا يتوقف الحارس على اسم `related_name` ولا على ترتيب
    دمج الترحيلات.
    """
    for relation in instance._meta.related_objects:
        if relation.related_model.__name__ != "Waybill":
            continue
        value = getattr(instance, relation.get_accessor_name(), None)
        if value is None:
            continue
        exists = getattr(value, "exists", None)
        if callable(exists):
            if exists():
                return value
        else:
            return value
    return None


class ShipmentViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = Shipment.objects.select_related("customer").all()
    serializer_class = ShipmentSerializer
    permission_map = BASE

    def perform_create(self, serializer):
        serializer.save(company=self.get_company())

    def perform_destroy(self, instance):
        assert_not_treasury_linked(instance)
        # شحنة عليها بوليصة لا تُحذف: البوليصة مستند مالي مرتبط بها، وحذف
        # الشحنة تحتها يفصل المستند عن أصله. الرفض هنا 400 برسالة عربية
        # قبل أن يصل الأمر إلى قيد PROTECT في قاعدة البيانات.
        if _linked_waybill(instance) is not None:
            raise DRFValidationError({"detail": "الشحنة عليها بوليصة — احذف البوليصة الأولى ثم احذف الشحنة."})
        super().perform_destroy(instance)


class TripViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    def perform_destroy(self, instance):
        assert_not_treasury_linked(instance)
        return super().perform_destroy(instance)

    queryset = Trip.objects.select_related("branch", "vehicle", "driver").all()
    serializer_class = TripSerializer
    permission_map = BASE

    def get_queryset(self):
        return self.apply_branch_filter(super().get_queryset())

    def perform_create(self, serializer):
        # الرحلة على فرع المستند نفسه: مركبة وسائق الرحلة من هذا الفرع
        # (يفحصهما المسلسل) والفرع يُملأ من فرع الطلب إن لم يُرسل.
        fill_branch(serializer, self)
        serializer.save(company=self.get_company())


class OwnerProfileViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    """أصحاب العربيات: ملف تعريف لكل صاحب (بلده وملاحظاته) وعربياته تحته.

    العربيات تُقرأ من Vehicle (مالكها) — لا قائمة مخزَّنة هنا، فلا تتعارض
    نسختان من نفس العربية. البلد حقل واحد على الملف يُقرأ من مصدر البلاد
    الوحيد في النظام (Company.Country) عبر إجراء countries أدناه.
    """

    queryset = (
        OwnerProfile.objects.select_related(
            "owner", "center", "center__governorate", "city", "city__center", "city__center__governorate"
        )
        .prefetch_related("owner__vehicles")
        .all()
    )
    serializer_class = OwnerProfileSerializer
    permission_map = {**BASE, "countries": READ}
    filter_backends = [SearchFilter]
    search_fields = ["owner__name", "owner__phone", "country"]

    def perform_create(self, serializer):
        serializer.save(company=self.get_company())

    @action(detail=False, methods=["get"])
    def countries(self, request):
        """خيارات بلد صاحب العربية — مصدر البلاد الوحيد في النظام اليوم."""
        return Response([{"value": code, "label": label} for code, label in Company.Country.choices])


class ShipperProfileViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = ShipperProfile.objects.select_related("customer", "delegate").all()
    serializer_class = ShipperProfileSerializer
    permission_map = BASE
    filter_backends = [SearchFilter]
    search_fields = ["customer__name", "delegate__full_name_ar"]

    def perform_create(self, serializer):
        serializer.save(company=self.get_company())


class OwnerAgreementViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = OwnerAgreement.objects.select_related("owner").all()
    serializer_class = OwnerAgreementSerializer
    permission_map = BASE
    filter_backends = [SearchFilter]
    search_fields = ["owner__name"]

    def perform_create(self, serializer):
        serializer.save(company=self.get_company())


class CommissionTypeViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    """أنواع العمولات: إعداد على مستوى الشركة (لا فرع) — اتجاه وطبيعة وحساب."""

    queryset = CommissionType.objects.select_related("account").all()
    serializer_class = CommissionTypeSerializer
    permission_map = BASE
    filter_backends = [SearchFilter]
    search_fields = ["name", "account__name_ar", "account__code"]

    def get_queryset(self):
        qs = super().get_queryset()
        direction = self.request.query_params.get("direction")
        if direction:
            qs = qs.filter(direction=direction)
        active = self.request.query_params.get("is_active")
        if active in ("true", "1"):
            qs = qs.filter(is_active=True)
        elif active in ("false", "0"):
            qs = qs.filter(is_active=False)
        return qs

    def perform_create(self, serializer):
        serializer.save(company=self.get_company())


class RoutePriceViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    queryset = RoutePrice.objects.select_related("shipper", "branch").all()
    serializer_class = RoutePriceSerializer
    permission_map = BASE
    filter_backends = [SearchFilter]
    search_fields = ["shipper__name", "origin", "destination", "vehicle_type"]

    def get_queryset(self):
        qs = self.apply_branch_filter(super().get_queryset())
        for param, field in (
            ("shipper", "shipper_id"),
            ("origin", "origin__icontains"),
            ("destination", "destination__icontains"),
        ):
            value = self.request.query_params.get(param)
            if value:
                qs = qs.filter(**{field: value})
        return filter_by_date_range(qs, self.request, "effective_from")

    def perform_create(self, serializer):
        fill_branch(serializer, self)
        serializer.save(company=self.get_company())


class WaybillViewSet(DocumentHistoryMixin, AuditLogMixin, CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    audit_resource_type = "waybill"
    history_resource_type = "waybill"
    audit_label_field = "number"
    audit_fields = (
        "number",
        "pickup_date",
        "delivery_date",
        "shipper",
        "owner",
        "vehicle",
        "driver",
        "origin",
        "destination",
        "cargo_description",
        "client_price",
        "owner_price",
        "notes",
    )
    queryset = (
        Waybill.objects.select_related(
            "branch", "shipper", "delegate", "owner", "vehicle", "driver", "sales_invoice", "settlement"
        )
        .prefetch_related("extra_charges")
        .all()
    )
    serializer_class = WaybillSerializer
    filter_backends = [SearchFilter]
    search_fields = [
        "number",
        "shipper__name",
        "delegate_name",
        "owner__name",
        "origin",
        "destination",
        "cargo_description",
    ]
    permission_map = {
        **BASE,
        "confirm": EDIT,
        "start_transit": EDIT,
        "deliver": POST,
        "cancel": EDIT,
        "reverse_delivery": EDIT,
        "create_invoice": POST,
        "release_invoice": POST,
        "history": READ,
        "available_shipments": READ,
    }

    def get_queryset(self):
        qs = self.apply_branch_filter(super().get_queryset())
        qs = filter_by_status(qs, self.request)
        qs = filter_by_date_range(qs, self.request, "pickup_date")
        for param, field in (
            ("shipper", "shipper_id"),
            ("delegate", "delegate_id"),
            ("owner", "owner_id"),
            ("driver", "driver_id"),
            ("vehicle", "vehicle_id"),
            ("origin", "origin__icontains"),
            ("destination", "destination__icontains"),
        ):
            value = self.request.query_params.get(param)
            if value:
                qs = qs.filter(**{field: value})
        if self.request.query_params.get("uninvoiced") in ("1", "true"):
            qs = qs.filter(status__in=(Waybill.Status.DELIVERED, Waybill.Status.SETTLED), sales_invoice__isnull=True)
        if self.request.query_params.get("unsettled") in ("1", "true"):
            qs = qs.filter(status__in=(Waybill.Status.DELIVERED, Waybill.Status.INVOICED), settlement__isnull=True)
        return qs

    def perform_create(self, serializer):
        fill_branch(serializer, self)
        serializer.save(company=self.get_company(), created_by=self.request.user)
        self.log_audit("create", serializer.instance)

    @action(detail=False, methods=["get"], url_path="available-shipments")
    def available_shipments(self, request):
        """الشحنات التي بلا بوليصة بعد: مصدر اختيار الشحنة في شاشة البوليصة.

        الفلتر على الخادم لا في الواجهة وحدها: الشحنة التي أخذت بوليصة
        تخرج من القائمة فورًا، ولا يعتمد على تنزيل كل الشحنات في المتصفح.
        """
        qs = Shipment.objects.filter(company=self.get_company(), waybill__isnull=True)
        qs = qs.select_related("customer")
        search = request.query_params.get("search")
        if search:
            qs = qs.filter(
                Q(origin__icontains=search) | Q(destination__icontains=search) | Q(customer__name__icontains=search)
            )
        rows = [
            {
                "id": s.pk,
                "customer": s.customer_id,
                "customer_name": s.customer.name if s.customer_id else "",
                "origin": s.origin,
                "destination": s.destination,
                "price": str(s.price),
                "weight": str(s.weight),
                "shipment_date": s.shipment_date.isoformat() if s.shipment_date else None,
                "status": s.status,
            }
            for s in qs.order_by("-id")[:500]
        ]
        return Response(rows)

    def perform_destroy(self, instance):
        assert_not_treasury_linked(instance)
        if instance.status != Waybill.Status.DRAFT:
            raise DRFValidationError("لا يمكن حذف بوليصة ليست مسودة — ألغها بدل الحذف.")
        instance.delete()

    def _response(self, waybill):
        fresh = self.get_queryset().get(pk=waybill.pk)
        return Response(self.get_serializer(fresh).data)

    @action(detail=True, methods=["post"])
    @_err
    def confirm(self, request, pk=None):
        return self._response(
            transition_waybill(
                self.get_object().pk, Waybill.Status.CONFIRMED, company=self.get_company(), actor=request.user
            )
        )

    @action(detail=True, methods=["post"], url_path="start-transit")
    @_err
    def start_transit(self, request, pk=None):
        return self._response(
            transition_waybill(
                self.get_object().pk, Waybill.Status.IN_TRANSIT, company=self.get_company(), actor=request.user
            )
        )

    @action(detail=True, methods=["post"])
    @_err
    def deliver(self, request, pk=None):
        # خزينة الصرف مطلوبة فقط لو البوليصة فيها مصروفات دفعتناها عن صاحب
        # العربية: الحركة النقدية تُقيَّد على الخزينة لا على حساب مصروف مستحق.
        treasury_id = request.data.get("treasury_account") or None
        return self._response(
            transition_waybill(
                self.get_object().pk,
                Waybill.Status.DELIVERED,
                company=self.get_company(),
                actor=request.user,
                delivery_date=_date(request.data.get("delivery_date"), "delivery_date"),
                treasury_account=treasury_id,
                # لا نحوّلها إلى bool هنا: None تعني «اقرأ تأكيد الطلب» كما في
                # بقية مسارات الصرف، وbool(None)=False كانت تلغي الترويسة (L-027).
                confirm_negative_treasury=request.data.get("confirm_negative_treasury"),
                confirm_negative_profit=_explicit_confirmation(
                    request.data.get("confirm_negative_profit") or request.headers.get("X-Confirm-Negative-Profit")
                ),
            )
        )

    @action(detail=True, methods=["post"])
    @_err
    def cancel(self, request, pk=None):
        return self._response(
            transition_waybill(
                self.get_object().pk, Waybill.Status.CANCELLED, company=self.get_company(), actor=request.user
            )
        )

    @action(detail=True, methods=["post"], url_path="reverse-delivery")
    @_err
    def reverse_delivery(self, request, pk=None):
        """T-04: عكس تسليم بوليصة سُلّمت بالخطأ — يعكس قيود التسليم ويعيدها «في الطريق»."""
        return self._response(
            reverse_waybill_delivery(
                self.get_object().pk,
                company=self.get_company(),
                actor=request.user,
                reason=request.data.get("reason"),
                entry_date=_date(request.data.get("entry_date"), "entry_date"),
            )
        )

    @action(detail=False, methods=["post"], url_path="create-invoice")
    @_err
    def create_invoice(self, request):
        company = self.get_company()
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        invoice = create_invoice_from_waybills(
            company=company,
            waybill_ids=request.data.get("waybill_ids") or request.data.get("waybills"),
            invoice_date=_date(request.data.get("invoice_date"), "invoice_date"),
            actor=request.user,
            adjustments=request.data.get("adjustments") if "adjustments" in request.data else None,
            # نطاق الفاعل لا أرقام البوالص المرسلة: بلا هذا تُفوتر بوالص فرع
            # آخر وتُعلَّم مفوترة هناك بمعرفة أرقامها وحدها.
            branch=self.get_active_branch(),
        )
        return Response(SalesInvoiceSerializer(invoice).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"], url_path="release-invoice")
    @_err
    def release_invoice(self, request, pk=None):
        return self._response(
            release_waybill_invoice(self.get_object().pk, company=self.get_company(), actor=request.user)
        )


class WaybillExtraChargeViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    queryset = WaybillExtraCharge.objects.select_related("waybill", "waybill__shipper", "waybill__owner").all()
    serializer_class = WaybillExtraChargeSerializer
    company_field = "waybill__company"
    branch_field = "waybill__branch"
    permission_map = {**BASE, "receipt": READ}

    def get_queryset(self):
        qs = self.apply_branch_filter(super().get_queryset())
        waybill = self.request.query_params.get("waybill")
        return qs.filter(waybill_id=waybill) if waybill else qs

    def perform_create(self, serializer):
        waybill = serializer.validated_data["waybill"]
        if waybill.company_id != self.get_company().pk:
            raise DRFValidationError({"waybill": "البوليصة لا تتبع هذه الشركة."})
        branch = self.get_active_branch()
        if branch is not None and waybill.branch_id not in (None, branch.pk):
            raise DRFValidationError({"waybill": "البوليصة لا تتبع الفرع النشط."})
        serializer.save()

    def perform_destroy(self, instance):
        assert_not_treasury_linked(instance)
        if instance.waybill.status in (
            Waybill.Status.DELIVERED,
            Waybill.Status.INVOICED,
            Waybill.Status.SETTLED,
            Waybill.Status.CANCELLED,
        ):
            raise DRFValidationError("لا يمكن حذف إضافة من بوليصة مسلمة/مفوترة/مسوّاة/ملغاة.")
        waybill = instance.waybill
        instance.delete()
        from .services import refresh_waybill_snapshots

        refresh_waybill_snapshots(waybill)
        waybill.save()

    @action(detail=True, methods=["get"])
    def receipt(self, request, pk=None):
        """تنزيل إيصال الإضافة — بنفس نطاق الشركة والفرع للبوليصة، لا مسار media."""
        charge = self.get_object()
        if not charge.receipt:
            raise NotFound("لا يوجد إيصال مرفق بهذه الإضافة.")
        try:
            handle = charge.receipt.open("rb")
        except (FileNotFoundError, OSError):
            # الصف موجود والملف مفقود من التخزين: 404 صريح لا 500.
            raise NotFound("ملف الإيصال غير موجود على التخزين — أبلغ مدير النظام.") from None
        return FileResponse(
            handle,
            as_attachment=True,
            filename=os.path.basename(charge.receipt.name),
        )


class OwnerClaimViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    queryset = OwnerClaim.objects.select_related(
        "branch", "waybill__shipper", "owner", "journal_entry"
    ).prefetch_related(
        Prefetch(
            "settlements",
            queryset=OwnerClaimSettlement.objects.filter(status=OwnerClaimSettlement.Status.POSTED).select_related(
                "journal_entry", "write_off_journal_entry"
            ),
            to_attr="_posted_shipper_settlements",
        )
    )
    serializer_class = OwnerClaimSerializer
    filter_backends = [SearchFilter]
    search_fields = ["owner__name", "waybill__number", "waybill__shipper__name", "reason"]
    permission_map = {
        **BASE,
        "approve": APPROVE,
        "reject": APPROVE,
        "reverse": REVERSE,
        "settle": APPROVE,
        "reverse_settlement": REVERSE,
    }

    def get_queryset(self):
        qs = self.apply_branch_filter(super().get_queryset())
        qs = filter_by_status(qs, self.request)
        qs = filter_by_date_range(qs, self.request, "claim_date")
        for param, field in (("owner", "owner_id"), ("waybill", "waybill_id"), ("kind", "kind")):
            value = self.request.query_params.get(param)
            if value:
                qs = qs.filter(**{field: value})
        return qs

    def perform_create(self, serializer):
        fill_branch(serializer, self)
        serializer.save(company=self.get_company(), created_by=self.request.user)

    def perform_destroy(self, instance):
        assert_not_treasury_linked(instance)
        if instance.status != OwnerClaim.Status.DRAFT:
            raise DRFValidationError("لا يمكن حذف مطالبة ليست مسودة.")
        instance.delete()

    @action(detail=True, methods=["post"])
    @_err
    def approve(self, request, pk=None):
        claim = approve_claim(self.get_object().pk, company=self.get_company(), actor=request.user)
        return Response(self.get_serializer(claim).data)

    @action(detail=True, methods=["post"])
    @_err
    def reject(self, request, pk=None):
        claim = reject_claim(self.get_object().pk, company=self.get_company(), actor=request.user)
        return Response(self.get_serializer(claim).data)

    @action(detail=True, methods=["post"])
    @_err
    def reverse(self, request, pk=None):
        claim = reverse_owner_claim(self.get_object().pk, company=self.get_company(), actor=request.user)
        return Response(self.get_serializer(claim).data)

    @action(detail=True, methods=["post"], url_path="reverse-settlement")
    @_err
    def reverse_settlement(self, request, pk=None):
        """عكس سداد المطالبة للشركة المشحون لها — يعيد فتحها للسداد الصحيح."""
        claim = self.get_object()
        settlements = claim.settlements.filter(status=OwnerClaimSettlement.Status.POSTED)
        settlement_id = request.data.get("settlement")
        if settlement_id is not None:
            try:
                settlement_id = int(settlement_id)
            except (TypeError, ValueError):
                raise DRFValidationError({"settlement": "معرّف السداد غير صحيح."}) from None
            settlements = settlements.filter(pk=settlement_id)
        candidates = list(settlements[:2])
        if not candidates:
            raise DRFValidationError("المطالبة ليس لها تسوية قائمة لعكسها.")
        if len(candidates) > 1:
            raise DRFValidationError("حدد السداد المطلوب عكسه؛ للمطالبة أكثر من سداد قائم.")
        settlement = candidates[0]
        settlement = reverse_owner_claim_settlement(settlement.pk, company=self.get_company(), actor=request.user)
        return Response(
            {
                "id": settlement.pk,
                "claim": claim.pk,
                "status": settlement.status,
                "amount": str(settlement.amount),
                "method": settlement.method,
            }
        )

    @action(detail=True, methods=["post"])
    @_err
    def settle(self, request, pk=None):
        """تسوية المطالبة المستحقة للشركة: خصم على فاتورة نقل أو صرف من الخزينة."""
        company = self.get_company()
        claim = self.get_object()
        invoice = None
        if request.data.get("sales_invoice"):
            invoice = SalesInvoice.objects.filter(pk=request.data.get("sales_invoice"), company=company).first()
            if invoice is None:
                raise DRFValidationError({"sales_invoice": "الفاتورة غير موجودة في هذه الشركة."})
        treasury = None
        if request.data.get("treasury_account"):
            treasury = TreasuryAccount.objects.filter(
                pk=request.data.get("treasury_account"), company=company, is_active=True
            ).first()
            if treasury is None:
                raise DRFValidationError({"treasury_account": "حساب الخزينة غير موجود أو غير نشط."})
        try:
            settlement = settle_owner_claim(
                claim.pk,
                company=company,
                method=request.data.get("method"),
                amount=request.data.get("amount"),
                settlement_date=request.data.get("settlement_date"),
                treasury_account=treasury,
                invoice=invoice,
                write_off=bool(request.data.get("write_off")),
                notes=request.data.get("notes") or "",
                actor=request.user,
            )
        except PermissionDenied as exc:
            # بوابة الاعتماد سجّلت قرار الرفض في التدقيق قبل الرفع؛ الردّ هنا
            # بدل تمرير الاستثناء يثبّت سطر التدقيق مع رفض الطلب (403).
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        claim.refresh_from_db()
        return Response(
            {
                "id": settlement.pk,
                "claim": claim.pk,
                "claim_status": claim.status,
                "method": settlement.method,
                "amount": str(settlement.amount),
                "write_off": str(settlement.write_off),
                "journal_entry": settlement.journal_entry_id,
                "treasury_transaction": settlement.treasury_transaction_id,
                "sales_invoice": settlement.sales_invoice_id,
            },
            status=status.HTTP_201_CREATED,
        )


class DriverCustodyViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    queryset = DriverCustody.objects.select_related("branch", "waybill", "driver", "owner", "treasury_account").all()
    serializer_class = DriverCustodySerializer
    http_method_names = ["get", "post", "head", "options"]
    permission_map = {"list": READ, "retrieve": READ, "create": POST, "reverse": REVERSE}

    def get_queryset(self):
        qs = self.apply_branch_filter(super().get_queryset())
        qs = filter_by_status(qs, self.request)
        for param, field in (("driver", "driver_id"), ("owner", "owner_id"), ("waybill", "waybill_id")):
            value = self.request.query_params.get(param)
            if value:
                qs = qs.filter(**{field: value})
        return qs

    @_err
    def create(self, request, *args, **kwargs):
        company = self.get_company()
        driver = Driver.objects.filter(pk=request.data.get("driver"), company=company).first()
        owner = Supplier.objects.filter(pk=request.data.get("owner"), company=company).first()
        waybill = None
        if request.data.get("waybill"):
            waybill = Waybill.objects.filter(pk=request.data.get("waybill"), company=company).first()
            if waybill is None:
                raise DRFValidationError({"waybill": "البوليصة غير موجودة."})
            owner = owner or waybill.owner
            driver = driver or waybill.driver
        treasury = TreasuryAccount.objects.filter(
            pk=request.data.get("treasury_account"), company=company, is_active=True
        ).first()
        if driver is None or owner is None or treasury is None:
            raise DRFValidationError("اختر السائق وصاحب العربية وحساب الخزينة.")
        branch = (
            branch_from_request(request)
            or (waybill.branch if waybill else None)
            or getattr(request.user, "branch", None)
        )
        custody = issue_driver_custody(
            company=company,
            branch=branch,
            waybill=waybill,
            driver=driver,
            owner=owner,
            amount=request.data.get("amount"),
            custody_date=_date(request.data.get("custody_date"), "custody_date"),
            treasury_account=treasury,
            notes=request.data.get("notes") or "",
            actor=request.user,
        )
        return Response(self.get_serializer(custody).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    @_err
    def reverse(self, request, pk=None):
        custody = reverse_driver_custody(self.get_object().pk, company=self.get_company(), actor=request.user)
        return Response(self.get_serializer(custody).data)


class OwnerAdvanceViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    queryset = OwnerAdvance.objects.select_related("branch", "owner", "treasury_account").all()
    serializer_class = OwnerAdvanceSerializer
    http_method_names = ["get", "post", "head", "options"]
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "create": POST,
        "post_document": POST,
        "reverse": REVERSE,
    }

    def get_queryset(self):
        qs = self.apply_branch_filter(super().get_queryset())
        qs = filter_by_status(qs, self.request)
        owner = self.request.query_params.get("owner")
        return qs.filter(owner_id=owner) if owner else qs

    @_err
    def create(self, request, *args, **kwargs):
        company = self.get_company()
        owner = Supplier.objects.filter(pk=request.data.get("owner"), company=company).first()
        treasury = TreasuryAccount.objects.filter(
            pk=request.data.get("treasury_account"), company=company, is_active=True
        ).first()
        if owner is None or treasury is None:
            raise DRFValidationError("اختر صاحب العربية وحساب الخزينة.")
        create = create_owner_advance_draft if request.data.get("as_draft") else None
        if create is not None:
            # مسودة صريحة: تُنشأ بلا حركة خزينة ولا أثر محاسبي، وتُرحَّل لاحقًا
            # بصلاحية وفصل أدوار (الصرف فوق الحد يحتاج اعتمادًا قبل الترحيل).
            draft = create(
                company=company,
                branch=branch_from_request(request) or getattr(request.user, "branch", None),
                owner=owner,
                amount=request.data.get("amount"),
                advance_date=_date(request.data.get("advance_date"), "advance_date"),
                treasury_account=treasury,
                notes=request.data.get("notes") or "",
                actor=request.user,
            )
            return Response(self.get_serializer(draft).data, status=status.HTTP_201_CREATED)
        advance = issue_owner_advance(
            company=company,
            branch=branch_from_request(request) or getattr(request.user, "branch", None),
            owner=owner,
            amount=request.data.get("amount"),
            advance_date=_date(request.data.get("advance_date"), "advance_date"),
            treasury_account=treasury,
            notes=request.data.get("notes") or "",
            actor=request.user,
        )
        return Response(self.get_serializer(advance).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    @_err
    def post_document(self, request, pk=None):
        """ترحيل مسودة الدفعة المقدمة — فصل الأدوار وبوابة الحد."""
        try:
            advance = post_owner_advance(self.get_object().pk, company=self.get_company(), actor=request.user)
        except PermissionDenied as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        return Response(self.get_serializer(advance).data)

    @action(detail=True, methods=["post"])
    @_err
    def reverse(self, request, pk=None):
        advance = reverse_owner_advance(self.get_object().pk, company=self.get_company(), actor=request.user)
        return Response(self.get_serializer(advance).data)


def _partial_deductions_allowed(request, data):
    """تأكيد الخصم الجزئي: من حقل الطلب أو من ترويسة نافذة التأكيد.

    الحقل None يعني «لم يُرسل» — لا يُترجم إلى False صريح، وإلا صار كل
    عميل لا يعرف الحقل ممنوعًا من الترحيل الجزئي بلا نافذة تأكيد.
    """
    value = data.get("allow_partial_deductions")
    if value is not None:
        return bool(value)
    header = str(request.headers.get("X-Confirm-Partial-Deductions", "")).strip().lower()
    return header in {"1", "true", "yes"}


class OwnerSettlementViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    queryset = (
        OwnerSettlement.objects.select_related("branch", "owner", "treasury_account", "journal_entry")
        .prefetch_related("lines__waybill__shipper", "deductions")
        .all()
    )
    serializer_class = OwnerSettlementSerializer
    http_method_names = ["get", "post", "head", "options"]
    permission_map = {"list": READ, "retrieve": READ, "create": POST, "reverse": REVERSE}

    def get_queryset(self):
        qs = self.apply_branch_filter(super().get_queryset())
        qs = filter_by_status(qs, self.request)
        qs = filter_by_date_range(qs, self.request, "settlement_date")
        owner = self.request.query_params.get("owner")
        return qs.filter(owner_id=owner) if owner else qs

    @_err
    def create(self, request, *args, **kwargs):
        company = self.get_company()
        serializer = OwnerSettlementCreateSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        owner = data["owner"]
        treasury = data.get("treasury_account")
        branch = data.get("branch") or branch_from_request(request) or getattr(request.user, "branch", None)
        # فرع التسوية من الطلب يُفحص بنفس قاعدة الفرع النشط: فرع الشركة
        # وحده يكفي للربط، لا للعمل فيه — كان طلب فرع آخر يُنشئ التسوية
        # ويصرفها ثم يُرجع 404 عند إعادة القراءة بنطاق الفرع.
        if branch is not None and branch.company_id != company.pk:
            raise DRFValidationError({"branch": "الفرع غير موجود."})
        if (
            branch is not None
            and not can_view_all_branches(request.user, company)
            and branch.pk != getattr(request.user, "branch_id", None)
        ):
            raise PermissionDenied("ليس لديك صلاحية العمل في فرع آخر.")
        if treasury is not None and not treasury.is_active:
            raise DRFValidationError({"treasury_account": "حساب الخزينة غير نشط."})
        settlement = create_owner_settlement(
            company=company,
            branch=branch,
            owner=owner,
            waybill_ids=data["waybill_ids"],
            settlement_date=data.get("settlement_date"),
            treasury_account=treasury,
            claim_items=data.get("claims"),
            custody_items=data.get("custodies"),
            advance_items=data.get("advances"),
            notes=data.get("notes") or "",
            actor=request.user,
            allow_partial_deductions=_partial_deductions_allowed(request, data),
            deduction_priority=data.get("deduction_priority"),
            wht_rate=data.get("wht_rate"),
        )
        fresh = self.get_queryset().get(pk=settlement.pk)
        payload = self.get_serializer(fresh).data
        # البنود التي لم تُخصم كاملًا تُعاد صراحةً مع التسوية (لا صامتة).
        payload["deduction_shortfalls"] = getattr(settlement, "deduction_shortfalls", [])
        return Response(payload, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    @_err
    def reverse(self, request, pk=None):
        settlement = reverse_owner_settlement(self.get_object().pk, company=self.get_company(), actor=request.user)
        return Response(self.get_serializer(settlement).data)


class CustodyAdvanceRefundViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    """رد نقدي لعهدة سائق أو دفعة مقدمة (BUG-M067) — إنشاء وعكس فقط.

    المستند عليه فرع (فرع العهدة/الدفعة المقدمة)، فقائمته تُصفّى بالفرع:
    بلا التصفية كان مستخدم فرع يقرأ ردودًا نقدية لفرع آخر بمبالغها وسائقيها
    وأصحاب عربياتها.
    """

    serializer_class = CustodyAdvanceRefundSerializer
    permission_map = {"list": READ, "retrieve": READ, "create": CREATE, "reverse": CREATE}
    http_method_names = ["get", "post", "head", "options"]

    def get_queryset(self):
        qs = CustodyAdvanceRefund.objects.filter(company=self.get_company())
        qs = self.apply_branch_filter(qs)
        return qs.select_related("custody__driver", "advance__owner", "treasury_account").order_by("-id")

    @_err
    def create(self, request, *args, **kwargs):
        data = request.data
        treasury = TreasuryAccount.objects.filter(
            pk=data.get("treasury_account"), company=self.get_company(), is_active=True
        ).first()
        if treasury is None:
            raise DRFValidationError({"treasury_account": "حساب الخزينة غير موجود أو غير نشط."})
        refund = create_custody_advance_refund(
            company=self.get_company(),
            kind=data.get("kind"),
            amount=data.get("amount"),
            refund_date=_date(data.get("refund_date"), "refund_date"),
            treasury_account=treasury,
            custody_id=data.get("custody"),
            advance_id=data.get("advance"),
            notes=data.get("notes") or "",
            actor=request.user,
        )
        return Response(self.get_serializer(refund).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    @_err
    def reverse(self, request, pk=None):
        refund = reverse_custody_advance_refund(self.get_object().pk, company=self.get_company(), actor=request.user)
        return Response(self.get_serializer(refund).data)


class InsuranceReleaseViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    queryset = InsuranceRelease.objects.select_related("branch", "owner", "treasury_account").all()
    serializer_class = InsuranceReleaseSerializer
    http_method_names = ["get", "post", "head", "options"]
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "create": POST,
        "post_document": POST,
        "reverse": REVERSE,
        "legacy_savings_preview": READ,
        "legacy_savings_reclassify": POST,
    }

    def get_queryset(self):
        qs = self.apply_branch_filter(super().get_queryset())
        owner = self.request.query_params.get("owner")
        return qs.filter(owner_id=owner) if owner else qs

    @_err
    def create(self, request, *args, **kwargs):
        company = self.get_company()
        serializer = InsuranceReleaseCreateSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        treasury = data["treasury_account"]
        if not treasury.is_active:
            raise DRFValidationError({"treasury_account": "حساب الخزينة غير نشط."})
        # فرع الصرف يُفحص بنفس قاعدة التسوية: فرع الشركة وحده يكفي للربط،
        # لا للعمل فيه — كان طلب فرع آخر يصرف من خزينة فرع آخر ثم يُرجع
        # 404 عند إعادة القراءة بنطاق الفرع.
        branch = data.get("branch") or branch_from_request(request) or getattr(request.user, "branch", None)
        if branch is not None and branch.company_id != company.pk:
            raise DRFValidationError({"branch": "الفرع غير موجود."})
        if (
            branch is not None
            and not can_view_all_branches(request.user, company)
            and branch.pk != getattr(request.user, "branch_id", None)
        ):
            raise PermissionDenied("ليس لديك صلاحية العمل في فرع آخر.")
        if request.data.get("as_draft"):
            draft = create_insurance_release_draft(
                company=company,
                branch=branch,
                owner=data["owner"],
                amount=data["amount"],
                release_date=data.get("release_date"),
                treasury_account=treasury,
                notes=data.get("notes") or "",
                actor=request.user,
                kind=data.get("kind") or "INSURANCE",
            )
            return Response(self.get_serializer(draft).data, status=status.HTTP_201_CREATED)
        release = release_insurance(
            company=company,
            branch=branch,
            owner=data["owner"],
            amount=data["amount"],
            release_date=data.get("release_date"),
            treasury_account=treasury,
            notes=data.get("notes") or "",
            actor=request.user,
            kind=data.get("kind") or "INSURANCE",
        )
        return Response(self.get_serializer(release).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    @_err
    def post_document(self, request, pk=None):
        """ترحيل مسودة صرف التأمين — فصل الأدوار وبوابة الحد."""
        try:
            release = post_insurance_release(self.get_object().pk, company=self.get_company(), actor=request.user)
        except PermissionDenied as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        return Response(self.get_serializer(release).data)

    @action(detail=True, methods=["post"])
    @_err
    def reverse(self, request, pk=None):
        release = reverse_insurance_release(self.get_object().pk, company=self.get_company(), actor=request.user)
        return Response(self.get_serializer(release).data)

    @action(detail=False, methods=["get"], url_path="legacy-savings/preview")
    @_err
    def legacy_savings_preview(self, request):
        """بند ٦٥: معاينة إعادة تصنيف ادخار ما قبل فصل ٢٣٢٠/٢٣٢١ — بلا ترحيل."""
        company = self.get_company()
        owner = None
        owner_id = request.query_params.get("owner")
        if owner_id:
            from partners.models import Supplier

            owner = Supplier.objects.filter(pk=owner_id, company=company).first()
            if owner is None:
                raise DRFValidationError({"owner": "صاحب العربية غير موجود في هذه الشركة."})
        as_of = _date(request.query_params.get("as_of"), "as_of")
        return Response(preview_legacy_savings_reclassification(company, owner=owner, as_of=as_of))

    @action(detail=False, methods=["post"], url_path="legacy-savings/reclassify")
    @_err
    def legacy_savings_reclassify(self, request):
        """بند ٦٥: ترحيل قيد إعادة التصنيف بعد تأكيد صريح، بالمبلغ المعروض."""
        company = self.get_company()
        row = request.data.get("row") or {}
        if not isinstance(row, dict) or not row.get("owner_id"):
            raise DRFValidationError(
                {"row": "أرسل صف المعاينة كما هو (فيه owner_id والمبلغ والاتجاه) — الترحيل لا يعيد حساب المبلغ."}
            )
        confirmed = request.data.get("confirmed") is True
        entry = post_legacy_savings_reclassification(
            company,
            row=row,
            actor=request.user,
            entry_date=_date(request.data.get("entry_date"), "entry_date"),
            confirmed=confirmed,
        )
        amount = "0"
        if entry.lines.exists():
            amount = str(entry.lines.first().debit)
        return Response(
            {"journal_entry_id": entry.pk, "entry_date": str(entry.entry_date), "amount": amount},
            status=status.HTTP_201_CREATED,
        )


class TripExpenseViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    """مصروفات الرحلات — الإنشاء عبر الخدمة (قيد + خزينة) والعكس صريح."""

    queryset = TripExpense.objects.select_related(
        "branch", "trip", "vehicle", "account", "treasury_account", "journal_entry"
    ).all()
    serializer_class = TripExpenseSerializer
    http_method_names = ["get", "post", "head", "options"]
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "create": POST,
        "reverse": REVERSE,
        "defaults": READ,
    }
    filter_backends = [SearchFilter]
    search_fields = ["description", "vehicle__plate_number", "trip__origin", "trip__destination"]

    def get_queryset(self):
        qs = self.apply_branch_filter(super().get_queryset())
        qs = filter_by_status(qs, self.request)
        qs = filter_by_date_range(qs, self.request, field="expense_date")
        for param, field in (("trip", "trip_id"), ("vehicle", "vehicle_id"), ("kind", "kind")):
            value = self.request.query_params.get(param)
            if value:
                qs = qs.filter(**{field: value})
        return qs

    @_err
    def create(self, request, *args, **kwargs):
        # الإنشاء يمر بخدمة post_trip_expense: القيد وحركة الخزينة وتحديث
        # العدّاد في معاملة واحدة، وأخطاء القواعد تصل 400 برسالتها.
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        expense = serializer.save()
        return Response(self.get_serializer(expense).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    @_err
    def reverse(self, request, pk=None):
        expense = reverse_trip_expense(self.get_object().pk, company=self.get_company(), actor=request.user)
        return Response(self.get_serializer(expense).data)

    @action(detail=False, methods=["get"])
    def defaults(self, request):
        """الحساب الافتراضي لمصروف الرحلة (ربط «مصروفات الرحلات») للواجهة."""
        company = self.get_company()
        account = trip_expense_default_account(company) if company else None
        return Response(
            {
                "account": (
                    {"id": account.pk, "code": account.code, "name": account.name_ar} if account is not None else None
                ),
                "kinds": [{"value": value, "label": label} for value, label in TripExpense.Kind.choices],
                "payment_sources": [
                    {"value": value, "label": label} for value, label in TripExpense.PaymentSource.choices
                ],
            }
        )


class TripProfitabilityView(CompanyScopedMixin, APIView):
    """ربحية الرحلات: إيراد كل رحلة مقابل مصروفاتها المرحّلة، وتكلفة الكيلومتر."""

    permission_map = {"get": READ}

    def get(self, request):
        company = self.get_company()
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        return Response(
            trip_profitability_report(
                company,
                branch=branch_from_request(request),
                date_from=_date(request.query_params.get("date_from"), "date_from"),
                date_to=_date(request.query_params.get("date_to"), "date_to"),
            )
        )


class VehicleAlertsView(CompanyScopedMixin, APIView):
    """تنبيهات رخصة/تأمين/صيانة العربيات — محسوبة عند القراءة."""

    permission_map = {"get": READ}

    def get(self, request):
        company = self.get_company()
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        alerts = vehicle_alerts(company, branch=branch_from_request(request))
        return Response({"count": len(alerts), "alerts": alerts})


class LogisticsReportsView(CompanyScopedMixin, APIView):
    permission_map = {"get": READ}

    def get(self, request):
        company = self.get_company()
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        branch = branch_from_request(request)
        payload = logistics_reports(
            company,
            branch=branch,
            date_from=_date(request.query_params.get("date_from"), "date_from"),
            date_to=_date(request.query_params.get("date_to"), "date_to"),
        )
        exported = export_response(request, payload, "logistics-reports", company=company, branch=branch)
        return exported if exported is not None else Response(payload)


class ShipperCollectionsView(CompanyScopedMixin, APIView):
    """تحصيل الشركات المشحون لها: أعمار وكشف ومطابقة 2120 (M-064)."""

    permission_map = {"get": READ}

    def get(self, request):
        company = self.get_company()
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        branch = branch_from_request(request)
        payload = shipper_collections_report(
            company,
            branch=branch,
            date_from=_date(request.query_params.get("date_from"), "date_from"),
            date_to=_date(request.query_params.get("date_to"), "date_to"),
        )
        exported = export_response(request, payload, "shipper-collections", company=company, branch=branch)
        return exported if exported is not None else Response(payload)


class OwnersAgingView(CompanyScopedMixin, APIView):
    """أعمار أصحاب العربيات: رصيد 2120 وشرائحه لكل صاحب (قراءة فقط)."""

    permission_map = {"get": READ}

    def get(self, request):
        company = self.get_company()
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        branch = branch_from_request(request)
        payload = owners_aging_report(
            company,
            branch=branch,
            date_from=_date(request.query_params.get("date_from"), "date_from"),
            date_to=_date(request.query_params.get("date_to"), "date_to"),
        )
        exported = export_response(request, payload, "owners-aging", company=company, branch=branch)
        return exported if exported is not None else Response(payload)


class WaybillProfitView(CompanyScopedMixin, APIView):
    """تقرير ربح البوليصة: رقم الدفتر معتمد، وربح المستند للمقارنة."""

    permission_map = {"get": READ}

    def get(self, request):
        company = self.get_company()
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        branch = branch_from_request(request)
        payload = waybill_profit_report(
            company,
            branch=branch,
            date_from=_date(request.query_params.get("date_from"), "date_from"),
            date_to=_date(request.query_params.get("date_to"), "date_to"),
        )
        exported = export_response(request, payload, "waybill-profit", company=company, branch=branch)
        return exported if exported is not None else Response(payload)


class LogisticsUnbilledRevenueView(CompanyScopedMixin, APIView):
    """الإيراد غير المفوتر والتكلفة المستحقة كما في تاريخ."""

    permission_map = {"get": READ}

    def get(self, request):
        company = self.get_company()
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        branch = branch_from_request(request)
        payload = unbilled_revenue_report(
            company,
            as_of_date=_date(request.query_params.get("as_of"), "as_of"),
            branch=branch,
        )
        exported = export_response(request, payload, "logistics-unbilled", company=company, branch=branch)
        return exported if exported is not None else Response(payload)


class TransportInvoiceAdjustmentItemViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    def perform_destroy(self, instance):
        assert_not_treasury_linked(instance)
        return super().perform_destroy(instance)

    queryset = TransportInvoiceAdjustmentItem.objects.select_related("customer", "account").all()
    serializer_class = TransportInvoiceAdjustmentItemSerializer
    permission_map = BASE

    def get_queryset(self):
        qs = super().get_queryset()
        customer = self.request.query_params.get("customer")
        return qs.filter(customer_id=customer) if customer else qs

    def perform_create(self, serializer):
        serializer.save(company=self.get_company())


class TransportInvoiceAdjustmentViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    queryset = TransportInvoiceAdjustment.objects.select_related("invoice", "item", "account").all()
    serializer_class = TransportInvoiceAdjustmentSerializer
    company_field = "invoice__company"
    # الإضافة/الخصم تتبع فرع فاتورتها: بلا هذا كان تعديل/حذف مسودة إضافة
    # فرع آخر متاحًا بمعرفة رقمها.
    branch_field = "invoice__branch"
    permission_map = BASE
    http_method_names = ["get", "patch", "delete", "head", "options"]

    def get_queryset(self):
        qs = self.apply_branch_filter(super().get_queryset())
        invoice = self.request.query_params.get("invoice")
        return qs.filter(invoice_id=invoice) if invoice else qs

    def _recompute(self, invoice):
        from retail.services import compute_invoice_totals

        compute_invoice_totals(invoice)
        if invoice.total < 0:
            raise DRFValidationError({"amount": "إجمالي الفاتورة بعد الخصومات سالب."})
        invoice.save(
            update_fields=[
                "subtotal",
                "discount_total",
                "tax_total",
                "total",
                "subtotal_fc",
                "discount_total_fc",
                "tax_total_fc",
                "total_fc",
                "wht_amount",
                "wht_amount_fc",
            ]
        )

    def perform_update(self, serializer):
        if serializer.instance.invoice.status != "DRAFT":
            raise DRFValidationError({"detail": "لا يمكن تعديل إضافة/خصم فاتورة غير مسودة."})
        instance = serializer.save()
        self._recompute(instance.invoice)

    def perform_destroy(self, instance):
        assert_not_treasury_linked(instance)
        if instance.invoice.status != "DRAFT":
            raise DRFValidationError({"detail": "لا يمكن حذف إضافة/خصم فاتورة غير مسودة."})
        invoice = instance.invoice
        instance.delete()
        self._recompute(invoice)
