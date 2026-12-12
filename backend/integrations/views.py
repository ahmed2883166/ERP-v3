"""واجهات جاهزية الربط — كلها اختيارية ولا تمس مسار الفوترة/الحضور."""

from django.db.models import Q
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from core.permissions import (
    BranchScopedMixin,
    CompanyScopedMixin,
    assert_company_wide_admin,
    assert_treasury_in_branch,
    branch_from_request,
    company_from_request,
)

from .models import EInvoiceRecord, EInvoiceSubmission, RawPunch, ZakatReturn
from .serializers import (
    AttendanceSettingsSerializer,
    EInvoiceRecordSerializer,
    EInvoiceSubmissionSerializer,
    IntegrationSettingsSerializer,
    RawPunchSerializer,
    ZakatReturnSerializer,
)
from .services import (
    IntegrationUnavailable,
    approve_zakat,
    commit_punches,
    compute_zakat,
    get_attendance_settings,
    get_settings,
    parse_punch_rows,
    pay_zakat,
    payload_preview,
    preview_punches,
    process_submission,
    queue_submission,
    unmatched_punch_codes,
    zakat_components_from_books,
)

TAX_READ = ("tax", "view")
TAX_MANAGE = ("tax", "manage")
HR_READ = ("hr", "view")
HR_EDIT = ("hr", "edit")


def _company_or_400(request):
    company = company_from_request(request)
    if company is None:
        return None, Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
    return company, None


class IntegrationSettingsView(APIView):
    permission_map = {"get": TAX_READ, "patch": TAX_MANAGE}

    def get(self, request):
        company, error = _company_or_400(request)
        if error:
            return error
        return Response(IntegrationSettingsSerializer(get_settings(company)).data)

    def patch(self, request):
        company, error = _company_or_400(request)
        if error:
            return error
        # إعدادات الربط (هيئة الفاتورة الإلكترونية/المفتاح/السر) للشركة كلها:
        # تغييرها من فرع واحد يغيّر إرسال فواتير كل الفروع، فلا تكفيها
        # صلاحية tax:manage وحدها — نفس حارس الإعدادات المحاسبية.
        assert_company_wide_admin(request.user, company, action="تعديل إعدادات الربط")
        serializer = IntegrationSettingsSerializer(get_settings(company), data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)


class CsidRegistrationView(APIView):
    """تسجيل CSID عند ZATCA: امتثال ثم إنتاج، بالـOTP وبلا إعادة أسرار في الرد."""

    permission_map = {"post": TAX_MANAGE}

    def post(self, request):
        company, error = _company_or_400(request)
        if error:
            return error
        assert_company_wide_admin(request.user, company, action="تسجيل شهادة الربط (CSID)")
        settings_obj = get_settings(company)
        if settings_obj.authority != "zatca":
            return Response({"detail": "تسجيل CSID يخصّ الربط السعودي (ZATCA) فقط."}, status=status.HTTP_400_BAD_REQUEST)
        otp = str(request.data.get("otp") or "").strip()
        if not otp:
            return Response({"detail": "أدخل رمز التحقق (OTP) من بوابة فاتورة."}, status=status.HTTP_400_BAD_REQUEST)
        if not settings_obj.private_key:
            return Response(
                {"detail": "أدخل المفتاح الخاص أولًا — يُستخدم لتوليد طلب الشهادة (CSR)."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        compliance = bool(request.data.get("compliance", True))
        from .clients import TransportError, ZatcaClient, generate_csr
        from .crypto import CryptoError

        try:
            csr = generate_csr(
                settings_obj.private_key,
                common_name=settings_obj.device_id or settings_obj.tax_registration_number or company.name,
                organization=company.name or "Admrail",
            )
            result = ZatcaClient(settings_obj).request_csid(csr, otp=otp, compliance=compliance)
        except CryptoError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except TransportError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_502_BAD_GATEWAY)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        # تُحفظ الشهادة والسرّ مشفّرين؛ الرد يعيد الحالة فقط بلا أي سر.
        settings_obj.certificate = result["certificate"]
        settings_obj.client_secret = result["secret"]
        settings_obj.save(update_fields=["certificate", "client_secret", "updated_at"])
        return Response(
            {
                "status": "ok",
                "compliance": compliance,
                "request_id": result.get("request_id", ""),
                "has_certificate": bool(settings_obj.certificate),
                "ready_to_submit": settings_obj.ready_to_submit,
            },
            status=status.HTTP_200_OK,
        )


class EInvoiceRecordViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ReadOnlyModelViewSet):
    """سجلات الفاتورة الإلكترونية — نطاق الشركة والفرع معًا.

    السجل تابع لفاتورة بيع، والفرع فرع تلك الفاتورة (سجل واحد لكل
    فاتورة): محاسب فرع لا يقرأ سجل فاتورة فرع آخر ولا يعاينها ولا
    يرسلها. صاحب «كل الفروع» يرى الشركة كلها كما كان.
    """

    queryset = EInvoiceRecord.objects.select_related("sales_invoice", "sales_invoice__branch").all()
    serializer_class = EInvoiceRecordSerializer
    branch_field = "sales_invoice__branch"
    permission_map = {
        "list": TAX_READ,
        "retrieve": TAX_READ,
        "preview": TAX_READ,
        "queue": TAX_MANAGE,
        "submissions": TAX_READ,
    }

    def get_queryset(self):
        return self.apply_branch_filter(super().get_queryset())

    def _invoice(self, request):
        """الفاتورة المطلوبة داخل نطاق الفرع — فرع آخر 404 كسجل غير موجود.

        المعاينة والإرسال يأخذان رقم الفاتورة في جسم الطلب، فلا يمرّان
        بمرشّح القائمة؛ الفحص هنا هو نقطة المرور الوحيدة لهذين
        الإجراءين، وهو نفسه نطاق القائمة (فرع الفاتورة).
        """
        from retail.models import SalesInvoice

        company, error = _company_or_400(request)
        if error:
            return None, error
        invoice = SalesInvoice.objects.filter(company=company, pk=request.data.get("sales_invoice")).first()
        if invoice is None:
            return None, Response({"detail": "الفاتورة غير موجودة."}, status=status.HTTP_404_NOT_FOUND)
        branch = branch_from_request(request)
        if branch is not None and invoice.branch_id != branch.pk:
            return None, Response({"detail": "الفاتورة غير موجودة."}, status=status.HTTP_404_NOT_FOUND)
        return invoice, None

    @action(detail=False, methods=["post"])
    def preview(self, request):
        """معاينة/تصدير الحمولة الرسمية — تعمل والربط معطّل."""
        invoice, error = self._invoice(request)
        if error:
            return error
        record, payload = payload_preview(invoice, authority=request.data.get("authority") or None)
        return Response(
            {
                "record": EInvoiceRecordSerializer(record).data,
                "payload": payload,
                "qr_payload": record.qr_payload,
            }
        )

    @action(detail=False, methods=["post"])
    def queue(self, request):
        invoice, error = self._invoice(request)
        if error:
            return error
        try:
            submission = queue_submission(invoice)
        except (IntegrationUnavailable, ValueError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(EInvoiceSubmissionSerializer(submission).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["get"])
    def submissions(self, request, pk=None):
        record = self.get_object()
        return Response(EInvoiceSubmissionSerializer(record.submissions.all(), many=True).data)


class EInvoiceSubmissionViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ReadOnlyModelViewSet):
    queryset = EInvoiceSubmission.objects.select_related("record", "record__sales_invoice").all()
    serializer_class = EInvoiceSubmissionSerializer
    company_field = "record__company"
    branch_field = "record__sales_invoice__branch"
    permission_map = {"list": TAX_READ, "retrieve": TAX_READ, "process": TAX_MANAGE}

    def get_queryset(self):
        return self.apply_branch_filter(super().get_queryset())

    @action(detail=True, methods=["post"])
    def process(self, request, pk=None):
        try:
            submission = process_submission(self.get_object())
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(EInvoiceSubmissionSerializer(submission).data)


class ZakatReturnViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = ZakatReturn.objects.all()
    serializer_class = ZakatReturnSerializer
    permission_map = {
        "list": TAX_READ,
        "retrieve": TAX_READ,
        "create": TAX_MANAGE,
        "update": TAX_MANAGE,
        "partial_update": TAX_MANAGE,
        "destroy": TAX_MANAGE,
        "approve": TAX_MANAGE,
        "pay": TAX_MANAGE,
        "report": TAX_READ,
        "from_books": TAX_READ,
    }

    def perform_create(self, serializer):
        from rest_framework.exceptions import ValidationError

        # الفترة لا تتكرر: القيد في القاعدة يرمي IntegrityError (500)،
        # والرسالة هنا توضح السبب.
        period_start = serializer.validated_data.get("period_start")
        period_end = serializer.validated_data.get("period_end")
        company = self.get_company()
        if company is not None and period_start and period_end:
            if ZakatReturn.objects.filter(company=company, period_start=period_start, period_end=period_end).exists():
                raise ValidationError(
                    {"period_start": "يوجد إقرار زكاة مسجَّل لنفس الفترة — عدّله بدلًا من إنشاء إقرار ثانٍ."}
                )
        obj = serializer.save(company=company, created_by=self.request.user)
        compute_zakat(obj)
        obj.save(update_fields=["base", "amount"])

    def perform_destroy(self, instance):
        from rest_framework.exceptions import ValidationError

        # إقرار معتمد أو مسدد لا يُحذف: قيد الاستحقاق وحركة الخزينة
        # مرتبطان به، وحذفه يتركهما بلا مستند يفسّرهما.
        if instance.status != ZakatReturn.Status.DRAFT:
            raise ValidationError("لا يمكن حذف إقرار معتمد أو مسدد — اعكسه أولًا.")
        instance.delete()

    def perform_update(self, serializer):
        if serializer.instance.status != ZakatReturn.Status.DRAFT:
            from rest_framework.exceptions import ValidationError

            raise ValidationError("لا يمكن تعديل إقرار معتمد أو مسدد.")
        obj = serializer.save()
        compute_zakat(obj)
        obj.save(update_fields=["base", "amount"])

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        try:
            obj = approve_zakat(self.get_object(), user=request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(ZakatReturnSerializer(obj).data)

    @action(detail=True, methods=["post"])
    def pay(self, request, pk=None):
        from treasury.models import TreasuryAccount

        obj = self.get_object()
        treasury = TreasuryAccount.objects.filter(company=obj.company, pk=request.data.get("treasury_account")).first()
        if treasury is None:
            return Response({"detail": "اختر حساب خزينة صالحًا."}, status=status.HTTP_400_BAD_REQUEST)
        # نطاق الفرع والحساب النشط قبل السداد: مستخدم محدود بفرع لا يسدد
        # من خزينة فرع آخر، والحساب الموقوف لا يُخصم منه.
        assert_treasury_in_branch(treasury, branch_from_request(request))
        if not treasury.is_active:
            return Response({"detail": "حساب الخزينة المختار غير نشط."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            obj = pay_zakat(obj, treasury, user=request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(ZakatReturnSerializer(obj).data)

    @action(detail=True, methods=["get"])
    def report(self, request, pk=None):
        obj = self.get_object()
        return Response(
            {
                "company": obj.company.name,
                "period_start": obj.period_start,
                "period_end": obj.period_end,
                "components": {
                    "equity": str(obj.equity),
                    "long_term_liabilities": str(obj.long_term_liabilities),
                    "provisions": str(obj.provisions),
                    "fixed_assets": str(obj.fixed_assets),
                    "long_term_investments": str(obj.long_term_investments),
                    "adjustments": str(obj.adjustments),
                },
                "base": str(obj.base),
                "rate": str(obj.rate),
                "amount": str(obj.amount),
                "status": obj.status,
            }
        )

    @action(detail=False, methods=["get"], url_path="from-books")
    def from_books(self, request):
        import datetime

        company, error = _company_or_400(request)
        if error:
            return error
        try:
            as_of = datetime.date.fromisoformat(request.query_params.get("as_of", ""))
        except ValueError:
            return Response({"detail": "as_of بصيغة YYYY-MM-DD."}, status=status.HTTP_400_BAD_REQUEST)
        return Response({k: str(v) for k, v in zakat_components_from_books(company, as_of).items()})


class AttendanceSettingsView(APIView):
    permission_map = {"get": HR_READ, "patch": HR_EDIT}

    def get(self, request):
        company, error = _company_or_400(request)
        if error:
            return error
        return Response(AttendanceSettingsSerializer(get_attendance_settings(company)).data)

    def patch(self, request):
        company, error = _company_or_400(request)
        if error:
            return error
        serializer = AttendanceSettingsSerializer(get_attendance_settings(company), data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)


class RawPunchViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ReadOnlyModelViewSet):
    """البصمات الخام بنطاق الفرع: فرع الموظف المطابَق أو فرع الاستيراد."""

    queryset = RawPunch.objects.select_related("employee", "branch").all()
    serializer_class = RawPunchSerializer
    permission_map = {
        "list": HR_READ,
        "retrieve": HR_READ,
        "preview": HR_EDIT,
        "commit": HR_EDIT,
        "device_push": HR_EDIT,
        "unmatched": HR_READ,
    }

    def get_queryset(self):
        qs = super().get_queryset()
        branch = self.get_active_branch()
        if branch is None:
            return qs
        # البصمات بلا فرع غير مرئية، وكذلك بيانات موظف نُقل إلى فرع آخر.
        return qs.filter(branch=branch).filter(Q(employee__isnull=True) | Q(employee__branch=branch))

    def _rows(self, request):
        return parse_punch_rows(
            rows=request.data.get("rows"),
            csv_text=request.data.get("csv_text", ""),
            xlsx_base64=request.data.get("xlsx_base64", ""),
        )

    @action(detail=False, methods=["post"])
    def preview(self, request):
        company, error = _company_or_400(request)
        if error:
            return error
        result = preview_punches(company, self._rows(request), branch=branch_from_request(request))
        result.pop("_parsed", None)
        return Response(result)

    @action(detail=False, methods=["post"])
    def commit(self, request):
        company, error = _company_or_400(request)
        if error:
            return error
        return Response(
            commit_punches(company, self._rows(request), user=request.user, branch=branch_from_request(request))
        )

    @action(detail=False, methods=["post"], url_path="device-push")
    def device_push(self, request):
        """شكل واجهة جاهز لدفع جهاز بصمة مستقبلي (نفس مسار الاستيراد)."""
        company, error = _company_or_400(request)
        if error:
            return error
        return Response(
            commit_punches(
                company,
                self._rows(request),
                source=RawPunch.Source.DEVICE,
                user=request.user,
                branch=branch_from_request(request),
            )
        )

    @action(detail=False, methods=["get"])
    def unmatched(self, request):
        company, error = _company_or_400(request)
        if error:
            return error
        return Response({"unmatched_codes": unmatched_punch_codes(self.get_queryset())})
