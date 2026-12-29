"""واجهات القطاع الطبي — التدفقات الكاملة (المرحلة 6).

كل مستند مرحّل لا يُحذف — العكس فقط. أخطاء الخدمات تتحول إلى 400.
"""

import functools

from core.document_guards import assert_not_treasury_linked
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from accounting.models import JournalEntry
from django.db.models import CharField, Count, OuterRef, Prefetch, Q, Subquery
from django.db.models.functions import Cast
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.filters import SearchFilter
from rest_framework.response import Response
from rest_framework.views import APIView

from core.confirmations import coerce_confirm_flag
from core.list_filters import filter_by_date_range, filter_by_status
from core.permissions import BranchScopedMixin, CompanyScopedMixin, branch_from_request, write_branch_from_request
from core.permissions import company_from_request
from hr.models import Employee

from .models import (
    InsuranceOpeningReceivable,
    Appointment,
    ClaimsProvision,
    InsuranceClaim,
    LabOrder,
    MedicalInvoiceAdjustment,
    MedicalInvoiceAdjustmentItem,
    MedicalPackage,
    Patient,
    PatientAdvance,
    PatientAdvanceAllocation,
    PatientPackage,
    Prescription,
    PrescriptionLine,
    Visit,
    VisitInvoice,
    VisitPayment,
)
from .scoping import scope_patients
from .serializers import (
    ClaimsProvisionRequestSerializer,
    ClaimsProvisionSerializer,
    DoctorSerializer,
    InsuranceOpeningReceivableSerializer,
    AppointmentSerializer,
    InsuranceClaimSerializer,
    LabOrderSerializer,
    MedicalInvoiceAdjustmentItemSerializer,
    MedicalInvoiceAdjustmentSerializer,
    MedicalPackageSerializer,
    PatientAdvanceAllocateRequestSerializer,
    PatientAdvanceAllocationSerializer,
    PatientAdvanceCreateSerializer,
    PatientAdvanceRefundRequestSerializer,
    PatientAdvanceSerializer,
    PatientPackageSellSerializer,
    PatientPackageSerializer,
    PatientSerializer,
    PrescriptionLineSerializer,
    PrescriptionSerializer,
    VisitInvoiceSerializer,
    VisitPaymentSerializer,
    VisitSerializer,
    MedicalSettingsSerializer,
)
from .services import (
    allocate_patient_advance,
    cancel_appointment,
    cancel_lab_order,
    cancel_visit,
    ensure_visit_accepts_prescription,
    collect_visit_payment,
    confirm_appointment,
    create_patient_advance,
    create_visit,
    create_visit_invoice,
    decide_insurance_claim,
    dispense_prescription,
    dispute_insurance_claim,
    mark_no_show,
    pending_batch_layers_missing,
    post_claims_provision,
    post_visit_invoice,
    refund_patient_advance,
    refresh_visit_invoice_totals,
    record_lab_result,
    resubmit_insurance_claim,
    reverse_patient_advance,
    reverse_patient_advance_allocation,
    reverse_patient_package,
    settle_expired_patient_package,
    reverse_visit_invoice,
    reverse_visit_payment,
    settle_insurance_claim,
    collect_insurance_opening_receivable,
    create_insurance_opening_receivable,
    reverse_insurance_opening_receivable,
    sell_patient_package,
    submit_insurance_claim,
    update_draft_invoice,
    medical_settings,
)

READ = ("medical", "view")
EDIT = {
    "list": READ,
    "retrieve": READ,
    "create": ("medical", "create"),
    "update": ("medical", "edit"),
    "partial_update": ("medical", "edit"),
    "destroy": ("medical", "delete"),
}


def _int_param(value, field):
    """معرّف رقمي من query params — نص غير رقمي يرد 400 لا 500."""
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise DRFValidationError({field: "قيمة غير صالحة."}) from exc


def _flag(value) -> bool:
    """قيمة منطقية من جسم الطلب: تقبل true و"true" و"1"."""
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes")
    return bool(value)


def _service_error(func):
    """غلاف يحول ValidationError من الخدمات إلى 400 بدل 500."""

    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except DjangoValidationError as exc:
            raise DRFValidationError(
                exc.message_dict if hasattr(exc, "message_dict") else "؛ ".join(exc.messages)
            ) from exc
        except ValueError as exc:
            raise DRFValidationError(str(exc)) from exc

    return wrapper


class PatientViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    """ملفات المرضى — ملف واحد للشركة، ظهوره لفرع بحسب علاقته به.

    لا يُقسَّم الملف بين الفروع (تاريخ طبي واحد)، ولا يُعرض لفرع بلا
    علاقة به: فرع يرى ملف أُنشئ فيه، أو له زيارة فيه، أو موعد مع طبيب
    منه. انظر medical/scoping.py.
    """

    queryset = Patient.objects.all()
    serializer_class = PatientSerializer
    filter_backends = [SearchFilter]
    search_fields = ["name", "phone", "national_id", "insurance_company", "emergency_contact_phone"]
    permission_map = EDIT

    def get_queryset(self):
        return scope_patients(super().get_queryset(), self.request)

    def perform_create(self, serializer):
        # الفرع الذي فُتح فيه الملف يُسجَّل من الفرع النشط/فرع المستخدم،
        # ولا يُطلب من العميل ولا يقيّد ظهور الملف.
        serializer.save(
            company=self.get_company(),
            created_by=self.request.user,
            created_in_branch=branch_from_request(self.request),
        )

    def perform_destroy(self, instance):
        if instance.visits.exists() or instance.appointments.exists():
            raise DRFValidationError("لا يمكن حذف مريض له مواعيد أو زيارات مسجلة.")
        instance.delete()


class AppointmentViewSet(BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    branch_field = "doctor__branch"
    queryset = Appointment.objects.select_related("patient", "doctor", "department").all()
    serializer_class = AppointmentSerializer
    filter_backends = [SearchFilter]
    search_fields = ["patient__name", "patient__phone", "doctor__full_name_ar", "doctor__full_name_en"]
    permission_map = {
        **EDIT,
        "confirm": ("medical", "edit"),
        "cancel": ("medical", "edit"),
        "no_show": ("medical", "edit"),
    }

    def get_queryset(self):
        qs = super().get_queryset()
        qs = filter_by_status(qs, self.request)
        # appointment_date حقل DateTime — الفلترة على الجزء التاريخي
        # حتى لا يستبعد date_to مواعيد اليوم نفسه بعد منتصف الليل.
        qs = filter_by_date_range(qs, self.request, "appointment_date__date")
        return self.apply_branch_filter(qs)

    # الإنشاء والتعديل داخل معاملة واحدة تشمل فحص التداخل في
    # الـSerializer والحفظ معًا، فيبقى قفل الطبيب (advisory) محتجزًا
    # حتى الالتزام ولا يتسلل حجز متزامن متداخل بين الفحص والحفظ.
    def create(self, request, *args, **kwargs):
        with transaction.atomic():
            return super().create(request, *args, **kwargs)

    def update(self, request, *args, **kwargs):
        with transaction.atomic():
            return super().update(request, *args, **kwargs)

    def perform_create(self, serializer):
        serializer.save(company=self.get_company(), created_by=self.request.user)

    def perform_destroy(self, instance):
        if instance.status != Appointment.Status.BOOKED:
            raise DRFValidationError("لا يمكن حذف موعد ليس محجوزًا — ألغه بدلًا من ذلك.")
        instance.delete()

    @_service_error
    @action(detail=True, methods=["post"])
    def confirm(self, request, pk=None):
        appt = confirm_appointment(self.get_object().pk, company=self.get_company(), actor=request.user)
        return Response(self.get_serializer(appt).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        appt = cancel_appointment(self.get_object().pk, company=self.get_company(), actor=request.user)
        return Response(self.get_serializer(appt).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def no_show(self, request, pk=None):
        appt = mark_no_show(self.get_object().pk, company=self.get_company(), actor=request.user)
        return Response(self.get_serializer(appt).data)


class VisitViewSet(BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = Visit.objects.select_related("patient", "appointment", "doctor", "branch").all()
    serializer_class = VisitSerializer
    filter_backends = [SearchFilter]
    search_fields = [
        "number",
        "patient__name",
        "patient__phone",
        "diagnosis",
        "diagnosis_code",
        "doctor__full_name_ar",
        "doctor__full_name_en",
    ]
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "create": ("medical", "create"),
        "update": ("medical", "edit"),
        "partial_update": ("medical", "edit"),
        "destroy": ("medical", "delete"),
        "cancel": ("medical", "edit"),
        "create_invoice": ("medical", "create"),
    }

    def get_queryset(self):
        qs = super().get_queryset()
        qs = filter_by_status(qs, self.request)
        qs = filter_by_date_range(qs, self.request, "visit_date")
        return self.apply_branch_filter(qs)

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            visit = create_visit(
                company=self.get_company(),
                branch=serializer.validated_data["branch"],
                patient=serializer.validated_data["patient"],
                doctor=serializer.validated_data["doctor"],
                visit_date=serializer.validated_data["visit_date"],
                appointment=serializer.validated_data.get("appointment"),
                diagnosis_code=serializer.validated_data.get("diagnosis_code", ""),
                diagnosis=serializer.validated_data.get("diagnosis", ""),
                temperature=serializer.validated_data.get("temperature"),
                pulse=serializer.validated_data.get("pulse"),
                blood_pressure=serializer.validated_data.get("blood_pressure", ""),
                weight_kg=serializer.validated_data.get("weight_kg"),
                notes=serializer.validated_data.get("notes", ""),
                user=request.user,
                branch_scope=write_branch_from_request(request),
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        headers = self.get_success_headers(serializer.data)
        return Response(self.get_serializer(visit).data, status=status.HTTP_201_CREATED, headers=headers)

    def perform_update(self, serializer):
        instance = serializer.instance
        if instance.status != Visit.Status.OPEN:
            raise DRFValidationError("لا يمكن تعديل زيارة ليست مفتوحة.")
        # تغيير فرع الزيارة بعد وجود فاتورة يترك الفاتورة في فرع آخر، فيُسجَّل
        # القيد في فرع والزيارة في فرع، وتختفي الفاتورة من قائمة فرع الزيارة.
        new_branch = serializer.validated_data.get("branch")
        if new_branch is not None and new_branch.pk != instance.branch_id:
            if VisitInvoice.objects.filter(visit=instance).exists():
                raise DRFValidationError("لا يمكن تغيير فرع زيارة لها فاتورة — اعكس الفاتورة أولًا.")
        # زيارة نُفِّذ فيها عمل طبي (روشتة أو فحص بنتيجة): تغيير المريض أو
        # الطبيب أو التاريخ ينسخ عملًا نُفِّذ لشخص في زيارة شخص آخر، ويُصدر
        # فاتورة على من لم يُخدم. التصحيح: إلغاء الزيارة وعمل زيارة جديدة.
        executed = []
        if hasattr(instance, "prescription"):
            executed.append("روشتة")
        if instance.lab_orders.exclude(status=LabOrder.Status.CANCELLED).exists():
            executed.append("فحص")
        if executed:
            changed = [
                field
                for field in ("patient", "doctor", "visit_date", "branch")
                if field in serializer.validated_data
                and getattr(serializer.validated_data[field], "pk", serializer.validated_data[field])
                != getattr(instance, f"{field}_id", getattr(instance, field))
            ]
            if changed:
                raise DRFValidationError(
                    "لا يمكن تغيير المريض أو الطبيب أو التاريخ أو الفرع بعد تنفيذ عمل طبي على الزيارة "
                    f"({' و'.join(executed)}) — ألغِ الزيارة واعمل زيارة جديدة."
                )
        serializer.save()

    def perform_destroy(self, instance):
        if instance.status != Visit.Status.OPEN:
            raise DRFValidationError("لا يمكن حذف زيارة ليست مفتوحة — ألغها بدلًا من ذلك.")
        if hasattr(instance, "invoice"):
            raise DRFValidationError("لا يمكن حذف زيارة لها فاتورة.")
        # دواء صُرف من المخزون: حذف الزيارة يمسح الروشتة وسطورها بقاعدة
        # CASCADE، ويبقى قيد تكلفة الدواء (5000) في الدفتر بلا مستند
        # مصدر. نفس حارس عكس الفاتورة: تُلغى الزيارة ولا تُحذف.
        # فحص بنتيجة مسجَّلة: حذف الزيارة يمسح طلب الفحص ونتيجته بقاعدة
        # CASCADE — سجل طبي نُفِّذ لشخص يختفي بلا أثر. الزيارة تُلغى ولا تُحذف.
        if (
            instance.lab_orders.exclude(status=LabOrder.Status.CANCELLED)
            .filter(Q(status=LabOrder.Status.RESULT_READY) | ~Q(result_text=""))
            .exists()
        ):
            raise DRFValidationError("لا يمكن حذف زيارة لها فحص بنتيجة مسجَّلة — ألغِ الزيارة بدل الحذف.")
        if PrescriptionLine.objects.filter(prescription__visit=instance, dispensed=True).exists():
            raise DRFValidationError(
                "لا يمكن حذف زيارة صُرف لها دواء من المخزون — قيد تكلفة الدواء يبقى بلا مستند. ألغِ الزيارة بدلًا من ذلك."
            )
        instance.delete()

    @_service_error
    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        visit = cancel_visit(self.get_object().pk, company=self.get_company(), actor=request.user)
        return Response(self.get_serializer(visit).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def create_invoice(self, request, pk=None):
        visit = self.get_object()
        examination_fee = request.data.get("examination_fee")
        # بند ٥١: زيارة مغطاة بباقة — رسوم الكشف صفر لأنها مدفوعة مقدمًا،
        # فلا تُطلب من الشاشة، والإيراد يُعترف به عند استهلاك الباقة.
        package = None
        package_id = request.data.get("package")
        if package_id not in (None, "", "null"):
            package = PatientPackage.objects.filter(
                pk=package_id, company=self.get_company(), patient=visit.patient
            ).first()
            if package is None:
                raise DRFValidationError("الباقة غير موجودة أو لمريض آخر.")
        if examination_fee is None:
            if package is None:
                raise DRFValidationError("رسوم الكشف مطلوبة.")
            examination_fee = 0
        invoice = create_visit_invoice(
            company=self.get_company(),
            branch=visit.branch,
            visit=visit,
            invoice_date=request.data.get("invoice_date") or visit.visit_date,
            examination_fee=examination_fee,
            notes=request.data.get("notes", ""),
            user=request.user,
            adjustments=request.data.get("adjustments"),
            branch_scope=write_branch_from_request(request),
            package=package,
        )
        return Response(VisitInvoiceSerializer(invoice).data, status=status.HTTP_201_CREATED)


class PrescriptionViewSet(BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    branch_field = "visit__branch"
    # قيد الصرف بمصدره (prescription_dispense) — Subquery واحد للقائمة.
    _DISPENSE_ENTRY = JournalEntry.objects.filter(
        source_type="prescription_dispense",
        source_id=Cast(OuterRef("pk"), output_field=CharField()),
    ).order_by("-id")

    queryset = (
        Prescription.objects.select_related("visit")
        .prefetch_related("lines")
        .annotate(
            dispense_journal_id=Subquery(_DISPENSE_ENTRY.values("id")[:1]),
            dispense_journal_number=Subquery(_DISPENSE_ENTRY.values("number")[:1]),
        )
    )
    serializer_class = PrescriptionSerializer
    filter_backends = [SearchFilter]
    search_fields = ["visit__patient__name", "visit__number"]
    permission_map = {
        **EDIT,
        "dispense": ("medical", "post"),
        # التحذير قبل الصرف والعدّاد قراءة فقط — لا صلاحية إجراء إضافية.
        "dispense_precheck": ("medical", "view"),
        "flagged_count": ("medical", "view"),
    }
    # الحقل المباشر لا الزيارة (نفس سبب LabOrderViewSet).
    company_field = "company"

    def get_queryset(self):
        qs = super().get_queryset()
        qs = filter_by_status(qs, self.request)
        qs = self.apply_branch_filter(qs)
        # فلتر «صرف بتشغيلة معلّمة»: روشتات فيها بنود صُرفت بلا طبقات تكلفة.
        if self.request.query_params.get("flagged") in ("1", "true", "True"):
            qs = qs.filter(lines__has_missing_batch_layers=True).distinct()
        return qs

    def perform_create(self, serializer):
        serializer.save(company=self.get_company(), created_by=self.request.user)

    def _check_draft(self, prescription):
        if prescription.status != Prescription.Status.DRAFT:
            raise DRFValidationError("لا يمكن تعديل روشتة ليست مسودة.")

    def perform_update(self, serializer):
        self._check_draft(serializer.instance)
        serializer.save()

    def perform_destroy(self, instance):
        self._check_draft(instance)
        instance.delete()

    @action(detail=True, methods=["get"])
    def dispense_precheck(self, request, pk=None):
        """تحذير **قبل** الصرف: تشغيلات بلا طبقات تكلفة في هذه الروشتة."""
        rx = self.get_object()
        lines = list(rx.lines.select_related("product").order_by("id"))
        batches = pending_batch_layers_missing(self.get_company(), rx.visit.branch, lines)
        return Response({"requires_confirmation": bool(batches), "batches": batches})

    @action(detail=False, methods=["get"])
    def flagged_count(self, request, pk=None):
        """عدد الروشتات اللي فيها تشغيلات صُرفت بلا طبقات — عدّاد الشاشة."""
        qs = self.filter_queryset(self.get_queryset()).filter(lines__has_missing_batch_layers=True)
        return Response({"count": qs.distinct().count()})

    @action(detail=True, methods=["post"])
    def dispense(self, request, pk=None):
        prescription = self.get_object()
        # تحذير قبل الترحيل: تشغيلة بلا طبقات تكلفة لا تعدّي صامتة — تأكيد
        # صريح بعد ما يشوف المستخدم أسماء التشغيلات.
        lines = list(prescription.lines.select_related("product").order_by("id"))
        missing = pending_batch_layers_missing(self.get_company(), prescription.visit.branch, lines)
        if missing and coerce_confirm_flag(request.data.get("confirm_missing_batch_layers")) is not True:
            names = "، ".join(f"{row['batch_number']} ({row['medicine_name']})" for row in missing)
            return Response(
                {
                    # الرسالة تقول السبب والإجراء، مش بس توقف الشغل: التشغيلة
                    # اتستلمت قبل تسجيل تكلفتها، والحل إما مراجعة إيصال
                    # الاستلام/تسجيل التكلفة، أو تأكيد الصرف مع تعليم الشريحة.
                    "detail": (
                        f"التشغيلات التالية اتستلمت قبل تسجيل طبقة تكلفتها: {names}. "
                        "راجع إيصال الاستلام أو سجّل تكلفة التشغيلة، أو أكّد الصرف للمتابعة "
                        "(هيتسجّل تعليم على البند للمراجعة)."
                    ),
                    "batches": missing,
                },
                status=status.HTTP_409_CONFLICT,
            )
        try:
            rx = dispense_prescription(prescription.pk, company=self.get_company(), actor=request.user)
        except (ValueError, DjangoValidationError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(rx).data)


class PrescriptionLineViewSet(BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    branch_field = "prescription__visit__branch"
    queryset = PrescriptionLine.objects.select_related("prescription", "product")
    serializer_class = PrescriptionLineSerializer
    filter_backends = [SearchFilter]
    search_fields = ["medicine_name", "product__name"]
    permission_map = EDIT
    company_field = "prescription__visit__company"

    def get_queryset(self):
        return self.apply_branch_filter(super().get_queryset())

    def _check_draft(self, prescription):
        if prescription.status != Prescription.Status.DRAFT:
            raise DRFValidationError("لا يمكن تعديل سطور روشتة ليست مسودة.")

    def _assert_visit_accepts(self, prescription):
        try:
            ensure_visit_accepts_prescription(prescription.visit)
        except ValueError as exc:
            raise DRFValidationError(str(exc)) from exc

    def perform_create(self, serializer):
        prescription = serializer.validated_data["prescription"]
        self._check_draft(prescription)
        # حالة الزيارة أيضًا: سطر جديد على روشتة زيارة ملغاة أو مفوترة كان
        # يمر (الفحص على الروشتة وحدها)، فيبقى سطر لا يُصرف ولا يُفوتر.
        self._assert_visit_accepts(prescription)
        serializer.save()

    def perform_update(self, serializer):
        self._check_draft(serializer.instance.prescription)
        # الروشتة الهدف بعد التعديل قد تكون غير مسودة: نقل سطر إلى روشتة
        # مصروفة كان يمر لأن الفحص على الروشتة القديمة وحدها.
        target = serializer.validated_data.get("prescription") or serializer.instance.prescription
        self._check_draft(target)
        self._assert_visit_accepts(target)
        serializer.save()

    def perform_destroy(self, instance):
        self._check_draft(instance.prescription)
        instance.delete()


class LabOrderViewSet(BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    branch_field = "visit__branch"
    queryset = LabOrder.objects.select_related("visit").all()
    serializer_class = LabOrderSerializer
    filter_backends = [SearchFilter]
    search_fields = ["test_name", "visit__patient__name", "visit__number"]
    permission_map = {
        **EDIT,
        "record_result": ("medical", "edit"),
        "cancel": ("medical", "edit"),
    }
    # الحقل المباشر لا الزيارة: المستند يحمل شركته، والفلترة بالزيارة كانت
    # عزلًا بالتبعية — صف تنفصل فيه الشركتان (تصحيح يدوي/استرجاع نسخة)
    # يختفي من شركته ويظهر لشركة الزيارة.
    company_field = "company"

    def get_queryset(self):
        qs = super().get_queryset()
        qs = filter_by_status(qs, self.request)
        return self.apply_branch_filter(qs)

    def perform_create(self, serializer):
        serializer.save(company=self.get_company(), created_by=self.request.user)

    def perform_destroy(self, instance):
        if instance.status != LabOrder.Status.ORDERED:
            raise DRFValidationError("لا يمكن حذف طلب فحص ليس مطلوبًا — ألغه بدلًا من ذلك.")
        if instance.invoice_lines.exists():
            raise DRFValidationError("لا يمكن حذف طلب فحص مرتبط بفاتورة.")
        instance.delete()

    @_service_error
    @action(detail=True, methods=["post"])
    def record_result(self, request, pk=None):
        order = record_lab_result(
            self.get_object().pk,
            request.data.get("result_text", ""),
            attachment_ref=request.data.get("attachment_ref", ""),
            company=self.get_company(),
            actor=request.user,
        )
        return Response(self.get_serializer(order).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        order = cancel_lab_order(self.get_object().pk, company=self.get_company(), actor=request.user)
        return Response(self.get_serializer(order).data)


class MedicalInvoiceAdjustmentItemViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    """بنود الإضافة/الخصم — تتبع ظهور ملف مريضها (البند يخص مريضًا واحدًا)."""

    queryset = MedicalInvoiceAdjustmentItem.objects.select_related("patient", "account").all()
    serializer_class = MedicalInvoiceAdjustmentItemSerializer
    permission_map = EDIT

    def get_queryset(self):
        qs = scope_patients(super().get_queryset(), self.request, prefix="patient__")
        patient = self.request.query_params.get("patient")
        return qs.filter(patient_id=_int_param(patient, "patient")) if patient else qs

    def perform_create(self, serializer):
        serializer.save(company=self.get_company())

    def perform_destroy(self, instance):
        assert_not_treasury_linked(instance)
        if instance.applied_adjustments.exists():
            raise DRFValidationError("البند مستخدم على فواتير — لا يُحذف، أوقفه بدلًا من حذفه.")
        instance.delete()


class MedicalInvoiceAdjustmentViewSet(BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    """بنود فاتورة الزيارة — تُعزل بفرع الفاتورة نفسها لا بشركتها وحدها.

    تعديل أو حذف بند فاتورة مسودة في فرع آخر كان يمر بفحص الشركة
    فقط، فيتغيّر إجمالي فاتورة فرع آخر من خارجه.
    """

    branch_field = "invoice__branch"
    queryset = MedicalInvoiceAdjustment.objects.select_related("invoice", "item", "account").all()
    serializer_class = MedicalInvoiceAdjustmentSerializer
    permission_map = EDIT
    company_field = "invoice__company"

    def get_queryset(self):
        qs = self.apply_branch_filter(super().get_queryset())
        invoice = self.request.query_params.get("invoice")
        return qs.filter(invoice_id=_int_param(invoice, "invoice")) if invoice else qs

    def create(self, request, *args, **kwargs):
        """لا مسار POST: كل حقول البند مشتقة من بند الإضافة/الخصم.

        `invoice` و`item` و`name` و`kind` و`account` و`tax_rate` كلها للقراءة
        فقط (تُملأ من بند الإضافة/الخصم لحظة إنشاء الفاتورة)، فالحفظ كان يقع
        بلا `invoice` → IntegrityError = 500 على كل طلب. البنود تُحدَّد في
        `adjustments` عند `POST /visits/{id}/create_invoice/`، وأي مسار إضافة
        لفاتورة قائمة يحتاج قرارًا في الحقول القابلة للكتابة.
        """
        return Response(
            {"detail": ("بنود الإضافة/الخصم تُحدَّد عند إنشاء فاتورة الزيارة (adjustments)، ولا تُضاف إلى فاتورة قائمة.")},
            status=status.HTTP_400_BAD_REQUEST,
        )

    def _recompute(self, invoice):
        refresh_visit_invoice_totals(invoice)
        invoice.save(update_fields=("adjustments_total", "tax_total", "total_amount"))

    def perform_update(self, serializer):
        instance = serializer.save()
        self._recompute(instance.invoice)

    def perform_destroy(self, instance):
        assert_not_treasury_linked(instance)
        if instance.invoice.status != VisitInvoice.Status.DRAFT:
            raise DRFValidationError("لا يمكن حذف بند فاتورة غير مسودة.")
        invoice = instance.invoice
        instance.delete()
        self._recompute(invoice)


class VisitInvoiceViewSet(BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = VisitInvoice.objects.select_related("visit__patient", "company", "journal_entry").prefetch_related(
        "lines"
    )
    serializer_class = VisitInvoiceSerializer
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "create": ("medical", "create"),
        "update": ("medical", "edit"),
        "partial_update": ("medical", "edit"),
        "destroy": ("medical", "delete"),
        "post": ("medical", "post"),
        "reverse": ("medical", "reverse"),
        "collect": ("medical", "post"),
        "submit_claim": ("medical", "post"),
    }
    # L-029: تعديل المسودة قبل الترحيل (رسوم الكشف والملاحظة) — لا بعد الترحيل.
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]

    def get_queryset(self):
        return self.apply_branch_filter(super().get_queryset())

    def create(self, request, *args, **kwargs):
        # إنشاء الفاتورة يتم من الزيارة نفسها (POST /visits/{id}/create_invoice/).
        return Response(
            {"detail": "فاتورة الزيارة تُنشأ من الزيارة نفسها."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    @_service_error
    def partial_update(self, request, *args, **kwargs):
        """تعديل مسودة: رسوم الكشف و/أو الملاحظة، ثم إعادة حساب الإجمالي."""
        invoice = update_draft_invoice(
            self.get_object().pk,
            company=self.get_company(),
            examination_fee=request.data.get("examination_fee"),
            notes=request.data.get("notes"),
            actor=request.user,
        )
        return Response(self.get_serializer(invoice).data)

    def perform_destroy(self, instance):
        assert_not_treasury_linked(instance)
        if instance.status != VisitInvoice.Status.DRAFT:
            raise DRFValidationError("لا يمكن حذف فاتورة غير مسودة — اعكسها بقيد عكسي.")
        instance.delete()

    @_service_error
    @action(detail=True, methods=["post"])
    def post(self, request, pk=None):
        invoice = post_visit_invoice(self.get_object().pk, company=self.get_company(), actor=request.user)
        return Response(self.get_serializer(invoice).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        # عكس فاتورة فيها دواء مصروف يحتاج شطبًا صريحًا بسببه (MD-01)؛
        # بدونه يُرفض العكس برسالته.
        invoice = reverse_visit_invoice(
            self.get_object().pk,
            company=self.get_company(),
            actor=request.user,
            write_off_dispensed_medicine=_flag(request.data.get("write_off_dispensed_medicine")),
            write_off_reason=request.data.get("write_off_reason") or "",
        )
        return Response(self.get_serializer(invoice).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def collect(self, request, pk=None):
        invoice = self.get_object()
        serializer = VisitPaymentSerializer(data={**request.data, "invoice": invoice.pk})
        serializer.is_valid(raise_exception=True)
        payment = collect_visit_payment(
            company=self.get_company(),
            branch=serializer.validated_data["branch"],
            invoice=invoice,
            treasury_account=serializer.validated_data["treasury_account"],
            payment_date=serializer.validated_data["payment_date"],
            amount=serializer.validated_data["amount"],
            kind=serializer.validated_data["kind"],
            notes=serializer.validated_data.get("notes", ""),
            user=request.user,
        )
        return Response(VisitPaymentSerializer(payment).data, status=status.HTTP_201_CREATED)

    @_service_error
    @action(detail=True, methods=["post"])
    def submit_claim(self, request, pk=None):
        claim = submit_insurance_claim(
            self.get_object().pk,
            company=self.get_company(),
            actor=request.user,
            submitted_date=request.data.get("submitted_date"),
        )
        return Response(InsuranceClaimSerializer(claim).data, status=status.HTTP_201_CREATED)


class InsuranceOpeningReceivableViewSet(BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    """ذمم التأمين الافتتاحية (MED-M5) — 1120 بتفصيل مريض وشركة تأمين."""

    queryset = InsuranceOpeningReceivable.objects.select_related("patient", "branch").all()
    serializer_class = InsuranceOpeningReceivableSerializer
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "create": ("medical", "post"),
        "update": ("medical", "edit"),
        "partial_update": ("medical", "edit"),
        "destroy": ("medical", "delete"),
        "reverse": ("medical", "reverse"),
        "collect": ("medical", "post"),
    }
    http_method_names = ["get", "post", "head", "options"]

    def get_queryset(self):
        return self.apply_branch_filter(super().get_queryset())

    @_service_error
    @action(detail=True, methods=["post"])
    def collect(self, request, pk=None):
        from treasury.models import TreasuryAccount

        treasury = TreasuryAccount.objects.filter(
            pk=request.data.get("treasury_account"), company=self.get_company()
        ).first()
        if treasury is None:
            return Response({"detail": "حساب الخزينة مطلوب ومن نفس الشركة."}, status=status.HTTP_400_BAD_REQUEST)
        row = collect_insurance_opening_receivable(
            self.get_object().pk,
            company=self.get_company(),
            treasury_account=treasury,
            amount=request.data.get("amount"),
            payment_date=request.data.get("payment_date"),
            actor=request.user,
        )
        return Response(self.get_serializer(row).data)

    @_service_error
    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        row = create_insurance_opening_receivable(
            company=self.get_company(),
            branch=data["branch"],
            patient=data["patient"],
            insurance_company=data.get("insurance_company", ""),
            amount=data.get("amount"),
            as_of_date=data.get("as_of_date"),
            policy_number=data.get("policy_number", ""),
            notes=data.get("notes", ""),
            actor=request.user,
        )
        return Response(self.get_serializer(row).data, status=status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        return Response(
            {"detail": "الذمة الافتتاحية لا تُعدَّل — اعكسها وأدخل رصيدًا صحيحًا."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    def perform_destroy(self, instance):
        raise DRFValidationError("لا يمكن حذف ذمة افتتاحية — اعكسها بقيد عكسي وسبب.")

    @_service_error
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        row = reverse_insurance_opening_receivable(
            self.get_object().pk,
            company=self.get_company(),
            actor=request.user,
            reason=request.data.get("reason"),
        )
        return Response(self.get_serializer(row).data)


class VisitPaymentViewSet(BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = VisitPayment.objects.select_related("invoice", "branch", "treasury_account").all()
    serializer_class = VisitPaymentSerializer
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "create": ("medical", "post"),
        "update": ("medical", "edit"),
        "partial_update": ("medical", "edit"),
        "destroy": ("medical", "delete"),
        "reverse": ("medical", "reverse"),
        # تسوية باقة منتهية تُرحّل قيدًا (اعتراف إيراد أو رد نقدي).
        "settle_expired": ("medical", "post"),
        # التسوية الجماعية: نفس صلاحية الترحيل — تُرحّل قيودًا لكل باقة منتهية.
        "settle_expired_packages": ("medical", "post"),
    }
    http_method_names = ["get", "post", "delete", "head", "options"]

    def get_queryset(self):
        return self.apply_branch_filter(super().get_queryset())

    def create(self, request, *args, **kwargs):
        # التحصيل يتم من الفاتورة نفسها (POST /visit-invoices/{id}/collect/).
        return Response(
            {"detail": "التحصيل يتم من فاتورة الزيارة نفسها."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    def perform_destroy(self, instance):
        raise DRFValidationError("لا يمكن حذف تحصيل مسجل — اعكسه بحركة عكسية.")

    @_service_error
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        # get_object بالأسفل: عزل الشركة والفرع = 404 قبل العكس
        payment = reverse_visit_payment(self.get_object().pk, company=self.get_company(), actor=request.user)
        return Response(self.get_serializer(payment).data)


class InsuranceClaimViewSet(BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    branch_field = "invoice__branch"
    queryset = InsuranceClaim.objects.select_related("invoice__visit__patient", "company", "journal_entry").all()
    serializer_class = InsuranceClaimSerializer
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "create": ("medical", "post"),
        "update": ("medical", "edit"),
        "partial_update": ("medical", "edit"),
        "destroy": ("medical", "delete"),
        "decide": ("medical", "approve"),
        "dispute": ("medical", "approve"),
        "resubmit": ("medical", "post"),
        "settle": ("medical", "approve"),
    }
    http_method_names = ["get", "post", "delete", "head", "options"]

    def get_queryset(self):
        return self.apply_branch_filter(super().get_queryset())

    def create(self, request, *args, **kwargs):
        # المطالبة تُقدَّم من الفاتورة نفسها (POST /visit-invoices/{id}/submit_claim/).
        return Response(
            {"detail": "المطالبة تُقدَّم من فاتورة الزيارة نفسها."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    def perform_destroy(self, instance):
        raise DRFValidationError("لا يمكن حذف مطالبة تأمين مسجلة.")

    @_service_error
    @action(detail=True, methods=["post"])
    def decide(self, request, pk=None):
        claim = decide_insurance_claim(
            self.get_object().pk,
            request.data.get("decision"),
            approved_amount=request.data.get("approved_amount"),
            notes=request.data.get("decision_notes", ""),
            company=self.get_company(),
            actor=request.user,
            decision_date=request.data.get("decision_date"),
        )
        return Response(self.get_serializer(claim).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def dispute(self, request, pk=None):
        claim = dispute_insurance_claim(
            self.get_object().pk,
            notes=request.data.get("decision_notes", ""),
            company=self.get_company(),
            actor=request.user,
        )
        return Response(self.get_serializer(claim).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def resubmit(self, request, pk=None):
        claim = resubmit_insurance_claim(
            self.get_object().pk,
            company=self.get_company(),
            actor=request.user,
            submitted_date=request.data.get("submitted_date"),
        )
        return Response(self.get_serializer(claim).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def settle(self, request, pk=None):
        claim = settle_insurance_claim(
            self.get_object().pk,
            company=self.get_company(),
            actor=request.user,
            settlement_date=request.data.get("settlement_date"),
        )
        return Response(self.get_serializer(claim).data)


# ---------------------------------------------------------------------------
# بند ٥١ — الباقات والسلف ومخصص المطالبات
# ---------------------------------------------------------------------------


class MedicalPackageViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    """تعريفات الباقات — تُعدَّل بحرية ما دامت لم تُبع، والباقي بلقطات."""

    queryset = MedicalPackage.objects.all()
    serializer_class = MedicalPackageSerializer
    filter_backends = [SearchFilter]
    search_fields = ["name", "description"]
    permission_map = EDIT

    def get_queryset(self):
        qs = super().get_queryset()
        active = (self.request.query_params.get("is_active") or "").strip().lower()
        if active in ("1", "true", "yes"):
            qs = qs.filter(is_active=True)
        return qs

    def perform_create(self, serializer):
        serializer.save(company=self.get_company(), created_by=self.request.user)

    def perform_destroy(self, instance):
        assert_not_treasury_linked(instance)
        if instance.sales.exists():
            raise DRFValidationError("الباقة مبيعة لمرضى — أوقفها بدل حذفها.")
        instance.delete()


class PatientPackageViewSet(BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    """الباقات المشتراة: البيع والرصيد المتبقي للمريض وعكس البيع."""

    # قيد انتهاء/تسوية الباقة بمصدره — Subquery واحد للقائمة كلها.
    _EXPIRY_ENTRY = JournalEntry.objects.filter(
        source_type="patient_package_expiry",
        source_id=Cast(OuterRef("pk"), output_field=CharField()),
    ).order_by("-id")

    queryset = (
        PatientPackage.objects.select_related("patient", "package", "branch", "journal_entry")
        .prefetch_related("consumptions__journal_entry")
        .annotate(
            expiry_journal_id=Subquery(_EXPIRY_ENTRY.values("id")[:1]),
            expiry_journal_number=Subquery(_EXPIRY_ENTRY.values("number")[:1]),
        )
    )
    serializer_class = PatientPackageSerializer
    filter_backends = [SearchFilter]
    search_fields = ["number", "patient__name", "patient__phone", "package__name"]
    http_method_names = ["get", "post", "head", "options"]
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "create": ("medical", "create"),
        "reverse": ("medical", "reverse"),
        # تسوية باقة منتهية تُرحّل قيدًا (اعتراف إيراد أو رد نقدي).
        "settle_expired": ("medical", "post"),
        # التسوية الجماعية: نفس صلاحية الترحيل — تُرحّل قيدًا لكل باقة منتهية.
        "settle_expired_packages": ("medical", "post"),
    }

    def get_queryset(self):
        qs = self.apply_branch_filter(super().get_queryset())
        patient_id = self.request.query_params.get("patient")
        if patient_id:
            qs = qs.filter(patient_id=_int_param(patient_id, "patient"))
        status_param = self.request.query_params.get("status")
        if status_param:
            qs = qs.filter(status=status_param)
        return qs

    @_service_error
    def create(self, request, *args, **kwargs):
        payload = PatientPackageSellSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        data = payload.validated_data
        sale = sell_patient_package(
            company=self.get_company(),
            branch=data["branch"],
            patient=data["patient"],
            package=data["package"],
            treasury_account=data["treasury_account"],
            purchase_date=data.get("purchase_date"),
            notes=data.get("notes", ""),
            created_by=request.user,
            confirm_negative_treasury=_flag(request.data.get("confirm_negative_treasury")),
            ledger_account=data.get("ledger_account"),
        )
        return Response(PatientPackageSerializer(sale).data, status=status.HTTP_201_CREATED)

    @_service_error
    @action(detail=False, methods=["post"], url_path="settle-expired-packages")
    def settle_expired_packages(self, request):
        """تسوية كل الباقات المنتهية بمتبقٍّ في الشركة حسب سياستها.

        نفس خدمة أمر الإدارة (`settle_expired_packages_by_policy`): تُعيد
        عدد ما سُوّي فقط، وإعادة التشغيل آمنة (الباقة تصير EXPIRED فلا
        تُلتقط ثانية). تسجيل من نفّذها يأتي من المستخدم الحالي.
        """
        from .services import settle_expired_packages_by_policy

        settled = settle_expired_packages_by_policy(
            self.get_company(), as_of=request.data.get("as_of") or None, actor=request.user
        )
        return Response({"settled": len(settled), "ids": [sale.pk for sale in settled]})

    @_service_error
    @action(detail=True, methods=["post"], url_path="settle-expired")
    def settle_expired(self, request, pk=None):
        """تسوية باقة انتهت صلاحيتها: اعتراف بالمتبقي إيرادًا أو رده نقدًا."""
        treasury_account = None
        treasury_id = request.data.get("treasury_account")
        if treasury_id:
            from treasury.models import TreasuryAccount

            treasury_account = TreasuryAccount.objects.filter(company=self.get_company(), pk=treasury_id).first()
            if treasury_account is None:
                return Response({"detail": "حساب الخزينة غير موجود."}, status=status.HTTP_400_BAD_REQUEST)
        sale = settle_expired_patient_package(
            self.get_object().pk,
            company=self.get_company(),
            mode=request.data.get("mode") or "",
            actor=request.user,
            treasury_account=treasury_account,
            settlement_date=request.data.get("settlement_date") or None,
            notes=request.data.get("notes") or "",
            confirm_negative_treasury=_flag(request.data.get("confirm_negative_treasury")),
        )
        return Response(self.get_serializer(sale).data)

    @_service_error
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        sale = reverse_patient_package(
            self.get_object().pk,
            company=self.get_company(),
            actor=request.user,
            reason=request.data.get("reason") or "",
            confirm_negative_treasury=_flag(request.data.get("confirm_negative_treasury")),
        )
        return Response(self.get_serializer(sale).data)


class PatientAdvanceViewSet(BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    """سلف المرضى — نفس نمط سلف العملاء في retail: إنشاء وتخصيص ورد وعكس."""

    # قيد فرق العملة المحقق بمصدره (patient_advance_allocation_fx) — Subquery
    # واحد للتخصيصات كلها، فمافيش استعلام لكل سطر.
    _FX_ENTRY = JournalEntry.objects.filter(
        source_type="patient_advance_allocation_fx",
        source_id=Cast(OuterRef("pk"), output_field=CharField()),
    ).order_by("-id")

    queryset = PatientAdvance.objects.select_related("patient", "branch", "treasury_account").prefetch_related(
        Prefetch(
            "allocations",
            queryset=PatientAdvanceAllocation.objects.annotate(
                fx_journal_id=Subquery(_FX_ENTRY.values("id")[:1]),
                fx_journal_number=Subquery(_FX_ENTRY.values("number")[:1]),
            ).select_related("journal_entry"),
        )
    )
    serializer_class = PatientAdvanceSerializer
    filter_backends = [SearchFilter]
    search_fields = ["number", "patient__name", "patient__phone"]
    http_method_names = ["get", "post", "head", "options"]
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "create": ("medical", "create"),
        "allocate": ("medical", "post"),
        "refund": ("medical", "post"),
        "reverse": ("medical", "reverse"),
        "reverse_allocation": ("medical", "reverse"),
    }

    def get_queryset(self):
        qs = self.apply_branch_filter(super().get_queryset())
        patient_id = self.request.query_params.get("patient")
        if patient_id:
            qs = qs.filter(patient_id=_int_param(patient_id, "patient"))
        status_param = self.request.query_params.get("status")
        if status_param:
            qs = qs.filter(status=status_param)
        return qs

    @_service_error
    def create(self, request, *args, **kwargs):
        payload = PatientAdvanceCreateSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        data = payload.validated_data
        advance = create_patient_advance(
            company=self.get_company(),
            branch=data["branch"],
            patient=data["patient"],
            treasury_account=data["treasury_account"],
            amount=data["amount"],
            advance_date=data.get("advance_date"),
            notes=data.get("notes", ""),
            created_by=request.user,
            confirm_negative_treasury=_flag(request.data.get("confirm_negative_treasury")),
            ledger_account=data.get("ledger_account"),
        )
        return Response(PatientAdvanceSerializer(advance).data, status=status.HTTP_201_CREATED)

    @_service_error
    @action(detail=True, methods=["post"])
    def allocate(self, request, pk=None):
        payload = PatientAdvanceAllocateRequestSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        data = payload.validated_data
        allocation = allocate_patient_advance(
            self.get_object(),
            invoice=data["invoice"],
            amount=data.get("amount"),
            allocation_date=data.get("allocation_date"),
            notes=data.get("notes", ""),
            created_by=request.user,
        )
        return Response(PatientAdvanceAllocationSerializer(allocation).data, status=status.HTTP_201_CREATED)

    @_service_error
    @action(detail=True, methods=["post"])
    def refund(self, request, pk=None):
        payload = PatientAdvanceRefundRequestSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        data = payload.validated_data
        refund = refund_patient_advance(
            self.get_object(),
            amount=data["amount"],
            refund_date=data.get("refund_date"),
            treasury_account=data.get("treasury_account"),
            notes=data.get("notes", ""),
            created_by=request.user,
            confirm_negative_treasury=_flag(request.data.get("confirm_negative_treasury")),
        )
        return Response({"id": refund.pk, "amount": str(refund.amount)}, status=status.HTTP_201_CREATED)

    @_service_error
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        advance = reverse_patient_advance(
            self.get_object().pk,
            company=self.get_company(),
            actor=request.user,
            reason=request.data.get("reason") or "",
            confirm_negative_treasury=_flag(request.data.get("confirm_negative_treasury")),
        )
        return Response(self.get_serializer(advance).data)

    @_service_error
    @action(detail=True, methods=["post"], url_path="allocations/(?P<allocation_id>[0-9]+)/reverse")
    def reverse_allocation(self, request, pk=None, allocation_id=None):
        allocation = PatientAdvanceAllocation.objects.filter(pk=allocation_id, advance=self.get_object()).first()
        if allocation is None:
            return Response({"detail": "التخصيص غير موجود على هذه السلفة."}, status=status.HTTP_404_NOT_FOUND)
        allocation = reverse_patient_advance_allocation(
            allocation,
            created_by=request.user,
            reason=request.data.get("reason") or "",
        )
        return Response(PatientAdvanceAllocationSerializer(allocation).data)


class ClaimsProvisionViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    """مخصص مطالبات التأمين (2150): تقدير دوري بالفرق وحده."""

    queryset = ClaimsProvision.objects.select_related("journal_entry").all()
    serializer_class = ClaimsProvisionSerializer
    http_method_names = ["get", "post", "head", "options"]
    permission_map = {"list": READ, "retrieve": READ, "create": ("medical", "post")}

    @_service_error
    def create(self, request, *args, **kwargs):
        payload = ClaimsProvisionRequestSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        data = payload.validated_data
        provision = post_claims_provision(
            company=self.get_company(),
            as_of_date=data.get("as_of_date"),
            pct=data["pct"],
            notes=data.get("notes", ""),
            actor=request.user,
        )
        return Response(ClaimsProvisionSerializer(provision).data, status=status.HTTP_201_CREATED)

    def perform_destroy(self, instance):
        raise DRFValidationError("المخصص مستند مرحّل — لا يُحذف؛ أعِد التقدير بنسبة أقل.")


class DoctorViewSet(
    BranchScopedMixin,
    CompanyScopedMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    viewsets.GenericViewSet,
):
    """أطباء العيادة = موظفو HR بعلامة طبيب (بند ٥١ / بند ٦٥).

    لا جدول أطباء منفصل: العقد والمرتب والحضور في سجل الموظف نفسه، وهذا
    المسار يعرض الأطباء مع عدد زياراتهم وتخصصهم للشاشة الطبية، ويعدّل
    الحقول الطبية وحدها (تخصص · عيادة · رسوم · هاتف · بريد · علامة طبيب).
    الإنشاء يبقى في شاشة الموظفين: طبيب بلا عقد ولا مرتب سجل ناقص.
    """

    serializer_class = DoctorSerializer
    filter_backends = [SearchFilter]
    search_fields = ["full_name_ar", "full_name_en", "code", "medical_specialty"]
    permission_map = {"list": READ, "retrieve": READ, "partial_update": ("medical", "edit")}

    def get_serializer_class(self):
        if self.action == "partial_update":
            from .serializers import DoctorUpdateSerializer

            return DoctorUpdateSerializer
        return DoctorSerializer

    def partial_update(self, request, *args, **kwargs):
        # الحفظ جزئي على الحقول الستة في `DoctorUpdateSerializer` وحدها:
        # تحقق الـserializer على تلك الحقول، ثم `save()` على سجل الموظف.
        # لا `full_clean()` هنا (hr/models.py لا يستدعيه)، فلا تحقق HR كامل
        # على بقية الحقول — وهذا مقصود: الشاشة لا تعدّل غير الحقول الطبية.
        serializer = self.get_serializer(self.get_object(), data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(DoctorSerializer(self.get_object(), context={"request": request}).data)

    def get_queryset(self):
        return (
            self.apply_branch_filter(Employee.objects.filter(company=self.get_company(), is_doctor=True))
            .select_related("branch", "department")
            .annotate(visits_count=Count("medical_visits", distinct=True))
            .order_by("full_name_ar")
        )


class MedicalSettingsView(APIView):
    """إعدادات الموديول الطبي: قراءة وتعديل سياسة انتهاء الباقة."""

    permission_map = {"get": READ, "patch": ("medical", "edit"), "put": ("medical", "edit")}

    def get(self, request):
        company = company_from_request(request)
        return Response(MedicalSettingsSerializer(medical_settings(company)).data)

    def _save(self, request, partial):
        company = company_from_request(request)
        row = medical_settings(company)
        serializer = MedicalSettingsSerializer(row, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)

    def patch(self, request):
        return self._save(request, partial=True)

    def put(self, request):
        return self._save(request, partial=False)
