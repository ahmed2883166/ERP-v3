"""واجهات جاهزية الربط — كلها اختيارية ولا تمس مسار الفوترة/الحضور."""

from core.clock import local_date
from django.db.models import Q
from django.utils import timezone
from django.http import HttpResponse
from rest_framework import status, viewsets
from rest_framework.exceptions import ValidationError
from rest_framework.throttling import SimpleRateThrottle
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from audit.mixins import AuditLogMixin
from audit.services import audit_values, log_action
from core.api_guards import CountryFeatureViewMixin
from core.permissions import (
    BranchScopedMixin,
    CompanyScopedMixin,
    CompanyWideWriteMixin,
    assert_company_wide_admin,
    assert_treasury_in_branch,
    branch_from_request,
    company_from_request,
)

from django.db import transaction

from accounting.models import ChartOfAccount

from .models import (
    DeviceToken,
    EInvoiceRecord,
    EInvoiceSubmission,
    RawPunch,
    ZakatAccountRole,
    ZakatReturn,
    ZakatReturnAdjustment,
)
from .serializers import (
    AttendanceSettingsSerializer,
    DeviceTokenSerializer,
    EInvoiceRecordSerializer,
    EInvoiceSubmissionSerializer,
    IntegrationSettingsSerializer,
    RawPunchSerializer,
    ZakatReturnAdjustmentSerializer,
    ZakatReturnSerializer,
)
from .services import (
    MAX_DEVICE_ROWS,
    IntegrationUnavailable,
    ingest_device_punches,
    issue_device_token,
    match_raw_punch,
    parse_iclock_attlog,
    resolve_device_token,
    approve_zakat,
    cancel_zakat_payment,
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
    ZAKAT_ROLE_LABELS,
    ZakatMappingMissing,
    confirm_zakat_mapping,
    zakat_components_from_books,
    zakat_mapping_confirmed,
    zakat_roles_by_account,
)

# الحقول التي تُحسب آليًا على الإقرار وتُحفظ معه بعد كل حساب.
ZAKAT_COMPUTED_FIELDS = [
    "rate_days",
    "rate",
    "adjusted_profit",
    "raw_base",
    "minimum_applied",
    "base",
    "amount",
]

TAX_READ = ("tax", "view")
TAX_MANAGE = ("tax", "manage")
HR_READ = ("hr", "view")
HR_EDIT = ("hr", "edit")


def _strict_bool(value):
    """قراءة منطقية صارمة: `bool("false")` في بايثون True، وهو ما كان
    يحوّل طلب شهادة امتثال إلى طلب إنتاج. غير المفهوم يعيد None (400)."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "1", "yes", "on"}:
            return True
        if lowered in {"false", "0", "no", "off"}:
            return False
    if isinstance(value, int):
        return bool(value)
    return None


def _bearer_token(request, *, allow_query=False) -> str:
    """التوكن من الترويسة، ومن الرابط فقط لمسار الجهاز (iclock).

    أجهزة ZKTeco لا ترسل ترويسات، فمسار `iclock` يبقى يقبل `?token=`.
    أما مسار الاستقبال الحديث (JSON/CSV) فيقبل الترويسة وحدها: توكن في
    الرابط يتسرب إلى سجلات الخادم والوكيل والـReferer بلا داعٍ.
    """
    header = request.headers.get("Authorization", "")
    if header.lower().startswith("bearer "):
        return header.split(" ", 1)[1].strip()
    if not allow_query:
        return ""
    return (request.query_params.get("token") or "").strip()


class DeviceIngestThrottle(SimpleRateThrottle):
    """حدّ معدل على مسارات البصمات — كانت مفتوحة بلا حد إطلاقًا."""

    scope = "device_punch_ingest"

    def get_cache_key(self, request, view):
        token = _bearer_token(request, allow_query=True)
        ident = token[:16] if token else self.get_ident(request)
        return self.cache_format % {"scope": self.scope, "ident": ident}


def _device_rows(request):
    """صفوف البصمات من JSON (مصفوفة/كائن/غلاف) أو CSV نصي."""
    content_type = (request.content_type or "").lower()
    if "csv" in content_type or "text/plain" in content_type:
        from .services import parse_punch_rows

        return parse_punch_rows(csv_text=request.body.decode("utf-8", errors="replace"))
    data = request.data
    if isinstance(data, dict):
        for key in ("rows", "punches", "records", "data"):
            if isinstance(data.get(key), list):
                return data[key]
        return [data] if data else []
    if isinstance(data, list):
        return data
    return []


class DevicePunchIngestView(APIView):
    """استقبال بصمات أي جهاز أو برنامج وسيط — بتوكن الشركة، بلا جلسة مستخدم."""

    authentication_classes = []
    permission_classes = []
    throttle_classes = [DeviceIngestThrottle]

    def post(self, request):
        device = resolve_device_token(_bearer_token(request))
        if device is None:
            return Response({"detail": "توكن الجهاز غير صالح أو ملغى."}, status=status.HTTP_401_UNAUTHORIZED)
        rows = _device_rows(request)
        if not rows:
            return Response({"detail": "لا توجد بصمات في الطلب."}, status=status.HTTP_400_BAD_REQUEST)
        if len(rows) > MAX_DEVICE_ROWS:
            return Response(
                {"detail": f"الحد الأقصى {MAX_DEVICE_ROWS} بصمة في الطلب الواحد — قسّمها على دفعات."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        result = ingest_device_punches(device, rows)
        result.pop("_parsed", None)
        return Response({"device": device.label, **result}, status=status.HTTP_201_CREATED)


class IclockView(APIView):
    """مسار ZKTeco (iclock/ADMS): مصافحة ثم استقبال ATTLOG، بردود نصية كما يتوقع الجهاز."""

    authentication_classes = []
    permission_classes = []
    throttle_classes = [DeviceIngestThrottle]

    def _device(self, request):
        device = resolve_device_token(_bearer_token(request, allow_query=True))
        if device is None:
            return None
        serial = (request.query_params.get("SN") or "").strip()
        # توكن مربوط برقم تسلسلي لا يُقبل بلا رقم مطابق: إغفال SN كان
        # يمرّ فيُستخدم التوكن من أي جهاز.
        if device.serial_number and serial != device.serial_number:
            return None
        return device

    def get(self, request):
        device = self._device(request)
        if device is None:
            return HttpResponse("ERROR: invalid token", status=401, content_type="text/plain")
        serial = (request.query_params.get("SN") or device.serial_number or device.prefix).strip()
        body = (
            f"GET OPTION FROM: {serial}\n"
            "Stamp=9999\nOpStamp=9999\nErrorDelay=60\nDelay=30\n"
            "TransTimes=00:00;14:05\nTransInterval=1\nTransFlag=1111000000\n"
            "Realtime=1\nEncrypt=0\n"
        )
        return HttpResponse(body, content_type="text/plain")

    def post(self, request):
        device = self._device(request)
        if device is None:
            return HttpResponse("ERROR: invalid token", status=401, content_type="text/plain")
        text = request.body.decode("utf-8", errors="replace")
        rows = parse_iclock_attlog(text)
        if not rows:
            # المصافحة/الاستعلامات الدورية تصل كـPOST فارغ: رد OK بلا كتابة.
            return HttpResponse("OK", content_type="text/plain")
        result = ingest_device_punches(device, rows)
        return HttpResponse(f"OK: {result['created']}", content_type="text/plain")


class DeviceTokenViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    """توكنات أجهزة البصمة لكل شركة — الإنشاء يعيد التوكن مرة واحدة.

    التوكن يقبل فرعًا (اختياريًا). توكن الفرع لا يراه ولا يلغيه مستخدم فرع
    آخر: كان مستخدم مقيد بالفرع الرئيسي يرى توكن جهاز فرع ثانٍ ويوقفه
    (تقرير 16 ديسمبر، ٦/٥). توكن بلا فرع جهاز يخدم الشركة كلها، فلا ينشئه
    ولا يلغيه إلا صاحب صلاحية كل الفروع.
    """

    queryset = DeviceToken.objects.all()
    serializer_class = DeviceTokenSerializer
    branch_field = "branch"
    http_method_names = ["get", "post", "delete", "head", "options"]
    permission_map = {"list": HR_READ, "retrieve": HR_READ, "create": HR_EDIT, "destroy": HR_EDIT}

    def get_queryset(self):
        # نطاق الفرع على القائمة والتفاصيل معًا: توكن فرع آخر يرد 404
        # كأنه غير موجود، فلا يُلغى بمعرفة معرّفه.
        return self.apply_branch_filter(super().get_queryset().select_related("branch"))

    def create(self, request, *args, **kwargs):
        company, error = _company_or_400(request)
        if error:
            return error
        label = str(request.data.get("label") or "").strip()
        if not label:
            return Response({"detail": "اسم الجهاز مطلوب."}, status=status.HTTP_400_BAD_REQUEST)
        branch = branch_from_request(request)
        if branch is None:
            # توكن بلا فرع يقبل بصمات كل الفروع — قرار على مستوى الشركة.
            assert_company_wide_admin(request.user, company, action="إنشاء توكن جهاز على مستوى الشركة")
        device, raw = issue_device_token(
            company, label=label, branch=branch, serial_number=request.data.get("serial_number", "")
        )
        payload = DeviceTokenSerializer(device).data
        payload["token"] = raw
        # توكن جهاز يفتح مسار بصمات الشركة: إنشاؤه وإلغاؤه حدث تدقيق (16 ديسمبر، ٦/٩).
        log_action(
            user=request.user,
            company=company,
            action="create",
            resource_type="device_token",
            object_id=device.pk,
            label=device.label,
            details={"branch": device.branch_id},
            branch=device.branch,
        )
        return Response(payload, status=status.HTTP_201_CREATED)

    def destroy(self, request, *args, **kwargs):
        # الإلغاء لا يحذف: البصمات القديمة تبقى منسوبة للجهاز في السجل.
        device = self.get_object()
        if device.branch_id is None:
            # إيقاف جهاز يخدم كل الفروع يقطع بصمات الشركة كلها.
            assert_company_wide_admin(request.user, device.company, action="إلغاء توكن جهاز على مستوى الشركة")
        device.active = False
        device.save(update_fields=["active"])
        log_action(
            user=request.user,
            company=device.company,
            action="deactivate",
            resource_type="device_token",
            object_id=device.pk,
            label=device.label,
            details={"branch": device.branch_id},
            branch=device.branch,
        )
        return Response(status=status.HTTP_204_NO_CONTENT)


def _company_or_400(request):
    company = company_from_request(request)
    if company is None:
        return None, Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
    return company, None


# حقول الربط غير السرية التي تُسجَّل في التدقيق — الأسرار لا تُكتب في السجل.
# أسماء الحقول الحقيقية على النموذج: "auto_submit" و"tax_number" لم يكونا
# حقلين قائمين، فتغيير الرقم الضريبي أو معرّف الجهاز لم يُسجَّل في التدقيق.
INTEGRATION_AUDIT_FIELDS = (
    "authority",
    "environment",
    "enabled",
    "client_id",
    "tax_registration_number",
    "device_id",
    "api_base_url",
)


class IntegrationSettingsView(APIView):
    permission_map = {"get": TAX_READ, "patch": TAX_MANAGE}

    def get(self, request):
        company, error = _company_or_400(request)
        if error:
            return error
        return Response(
            IntegrationSettingsSerializer(get_settings(company), context={"company": company, "request": request}).data
        )

    def patch(self, request):
        company, error = _company_or_400(request)
        if error:
            return error
        # إعدادات الربط (هيئة الفاتورة الإلكترونية/المفتاح/السر) للشركة كلها:
        # تغييرها من فرع واحد يغيّر إرسال فواتير كل الفروع، فلا تكفيها
        # صلاحية tax:manage وحدها — نفس حارس الإعدادات المحاسبية.
        assert_company_wide_admin(request.user, company, action="تعديل إعدادات الربط")
        serializer = IntegrationSettingsSerializer(
            get_settings(company), data=request.data, partial=True, context={"company": company, "request": request}
        )
        before = audit_values(serializer.instance, INTEGRATION_AUDIT_FIELDS)
        serializer.is_valid(raise_exception=True)
        settings_obj = serializer.save()
        log_action(
            user=request.user,
            company=company,
            action="update",
            resource_type="integration_settings",
            object_id=settings_obj.pk,
            label="إعدادات الربط",
            details={
                "changes": [
                    {"key": key, "old": before.get(key), "new": value}
                    for key, value in audit_values(settings_obj, INTEGRATION_AUDIT_FIELDS).items()
                    if before.get(key) != value
                ]
            },
        )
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
        compliance = _strict_bool(request.data.get("compliance", True))
        if compliance is None:
            return Response(
                {"detail": "قيمة compliance يجب أن تكون true أو false."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        # شهادة الامتثال لا تحلّ محل شهادة إنتاج قائمة: طلب امتثال بعد
        # الإنتاج كان يستبدل شهادة الإنتاج وسرّها بشهادة امتثال صامتة.
        if compliance and settings_obj.environment == settings_obj.Environment.PRODUCTION:
            return Response(
                {"detail": "الربط في بيئة الإنتاج — لا يمكن تسجيل شهادة امتثال فوق شهادة الإنتاج."},
                status=status.HTTP_400_BAD_REQUEST,
            )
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
        # البيئة تتبع الشهادة المسجَّلة: امتثال ثم إنتاج، لا العكس.
        settings_obj.certificate = result["certificate"]
        settings_obj.client_secret = result["secret"]
        # شهادة الامتثال شهادة اختبار، وشهادة الإنتاج شهادة إنتاج.
        settings_obj.environment = (
            settings_obj.Environment.SANDBOX if compliance else settings_obj.Environment.PRODUCTION
        )
        update_fields = ["certificate", "client_secret", "environment", "updated_at"]
        # تاريخ كل شهادة يغذّي خطوات الإعداد: «تم» تُبنى على شهادة صدرت
        # فعلًا، لا على وجود حقل ممتلئ.
        if compliance:
            settings_obj.csid_compliance_issued_at = timezone.now()
            update_fields.append("csid_compliance_issued_at")
        else:
            settings_obj.csid_production_issued_at = timezone.now()
            update_fields.append("csid_production_issued_at")
        settings_obj.save(update_fields=update_fields)
        log_action(
            user=request.user,
            company=company,
            action="update",
            resource_type="integration_settings",
            object_id=settings_obj.pk,
            label=f"تسجيل شهادة ربط (CSID) — {'امتثال' if compliance else 'إنتاج'}",
            details={"environment": settings_obj.environment, "request_id": result.get("request_id", "")},
        )
        return Response(
            {
                "status": "ok",
                "compliance": compliance,
                "request_id": result.get("request_id", ""),
                "has_certificate": bool(settings_obj.certificate),
                "ready_to_submit": settings_obj.ready_to_submit,
                "setup_state": settings_obj.setup_state,
            },
            status=status.HTTP_200_OK,
        )


class ComplianceCheckView(APIView):
    """فحص امتثال ZATCA بعيّنة فاتورة — خطوة إلزامية قبل شهادة الإنتاج.

    الرسائل تعود كما وردت من الجهة (كود + نص) ليصلح المستخدم السبب من
    الشاشة، وتُخزَّن بلا أسرار.
    """

    permission_map = {"post": TAX_MANAGE}

    def post(self, request):
        company, error = _company_or_400(request)
        if error:
            return error
        assert_company_wide_admin(request.user, company, action="فحص امتثال الفاتورة الإلكترونية")
        invoice = None
        raw_invoice = request.data.get("sales_invoice")
        if raw_invoice not in (None, ""):
            from retail.models import SalesInvoice

            invoice = SalesInvoice.objects.filter(company=company, pk=raw_invoice).first()
            if invoice is None:
                return Response({"detail": "الفاتورة غير موجودة."}, status=status.HTTP_404_NOT_FOUND)
        from .clients import TransportError
        from .crypto import CryptoError
        from .services import IntegrationUnavailable, run_compliance_check

        try:
            settings_obj, result = run_compliance_check(company, invoice=invoice)
        except (IntegrationUnavailable, ValueError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except CryptoError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except TransportError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_502_BAD_GATEWAY)
        log_action(
            user=request.user,
            company=company,
            action="update",
            resource_type="integration_settings",
            object_id=settings_obj.pk,
            label="فحص امتثال ZATCA",
            details={
                "status": result["status"],
                "errors": len(result["errors"]),
                "warnings": len(result["warnings"]),
            },
        )
        return Response(
            {
                "status": result["status"],
                "passed": result["passed"],
                "errors": result["errors"],
                "warnings": result["warnings"],
                "compliance_check_status": settings_obj.compliance_check_status,
                "checked_at": settings_obj.compliance_checked_at,
                "setup_state": settings_obj.setup_state,
            },
            status=status.HTTP_200_OK,
        )


class ConnectionTestView(APIView):
    """تحقق من الاتصال بلا إرسال مستند — ETA: طلب توكن فقط.

    طلب التوكن يثبت صحة معرّف العميل والسر والمضيف. ZATCA لا توفر نداءً
    محايدًا بلا مستند، فتحققها الحقيقي هو فحص الامتثال.
    """

    permission_map = {"post": TAX_MANAGE}

    def post(self, request):
        company, error = _company_or_400(request)
        if error:
            return error
        assert_company_wide_admin(request.user, company, action="اختبار اتصال الربط")
        settings_obj = get_settings(company)
        if settings_obj.authority != "eta":
            return Response(
                {
                    "detail": "ZATCA لا توفر نداء تحقق محايد — استخدم «فحص الامتثال» بعيّنة فاتورة للتحقق الفعلي.",
                    "ok": False,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not (settings_obj.client_id and settings_obj.client_secret):
            return Response({"detail": "أدخل معرّف العميل والسر أولًا."}, status=status.HTTP_400_BAD_REQUEST)
        from .clients import EtaClient, TransportError

        try:
            EtaClient(settings_obj).get_token()
        except TransportError as exc:
            return Response({"detail": str(exc), "ok": False}, status=status.HTTP_502_BAD_GATEWAY)
        return Response(
            {
                "ok": True,
                "detail": "تم الحصول على توكن من مصلحة الضرائب — بيانات الاعتماد صحيحة.",
                "setup_state": settings_obj.setup_state,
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
        "resubmit": TAX_MANAGE,
        "refresh_status": TAX_MANAGE,
    }

    def get_queryset(self):
        queryset = self.apply_branch_filter(super().get_queryset())
        # قايمة «المرفوضة» وغيرها: ترشيح بالحالة من نفس نطاق الفرع،
        # وحالة غير معروفة تُرفض بخطأ واضح بدل قائمة فارغة مضللة.
        wanted = (self.request.query_params.get("status") or "").strip()
        if wanted:
            allowed = {choice for choice, _label in EInvoiceRecord.Status.choices}
            if wanted not in allowed:
                raise ValidationError({"status": f"حالة غير معروفة: {wanted}."})
            queryset = queryset.filter(status=wanted)
        return queryset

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
        authority = request.data.get("authority") or None
        # جهة غير معروفة كانت ترمي KeyError (500)؛ الآن 400 برسالة.
        if authority is not None and authority not in ("eta", "zatca"):
            return Response({"detail": "الجهة يجب أن تكون eta أو zatca."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            record, payload = payload_preview(invoice, authority=authority)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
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

    @action(detail=True, methods=["post"], url_path="refresh-status")
    def refresh_status(self, request, pk=None):
        """تحديث حالة السجل من آخر محاولة إرسال — بلا نجاح مفترض."""
        from .clients import TransportError
        from .services import refresh_submission_status

        record = self.get_object()
        submission = record.submissions.order_by("-created_at").first()
        if submission is None:
            return Response({"detail": "لا يوجد إرسال لهذا السجل بعد."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            submission = refresh_submission_status(submission)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except TransportError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_502_BAD_GATEWAY)
        record.refresh_from_db()
        return Response(
            {
                "record": EInvoiceRecordSerializer(record).data,
                "submission": EInvoiceSubmissionSerializer(submission).data,
            }
        )

    @action(detail=True, methods=["post"])
    def resubmit(self, request, pk=None):
        """إعادة إرسال فاتورة مرفوضة بعد إصلاحها — بحمولة مبنية من جديد.

        الحمولة المخزّنة في الطلب المرفوض تخصّ الفاتورة **قبل** الإصلاح،
        فإعادة إرسالها كما هي تعيد نفس الرفض. الإجراء يبني الحمولة من
        بيانات الفاتورة الحالية (بنودها وأرقامها الضريبية) في طلب جديد.
        """
        record = self.get_object()
        if record.status != EInvoiceRecord.Status.REJECTED:
            return Response(
                {"detail": "إعادة الإرسال للفواتير المرفوضة فقط — استخدم طلب إرسال جديد لغيرها."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            submission = queue_submission(record.sales_invoice)
        except (IntegrationUnavailable, ValueError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(EInvoiceSubmissionSerializer(submission).data, status=status.HTTP_201_CREATED)


class EInvoiceSubmissionViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ReadOnlyModelViewSet):
    queryset = EInvoiceSubmission.objects.select_related("record", "record__sales_invoice").all()
    serializer_class = EInvoiceSubmissionSerializer
    company_field = "record__company"
    branch_field = "record__sales_invoice__branch"
    permission_map = {
        "list": TAX_READ,
        "retrieve": TAX_READ,
        "process": TAX_MANAGE,
        "refresh_status": TAX_MANAGE,
    }

    def get_queryset(self):
        return self.apply_branch_filter(super().get_queryset())

    @action(detail=True, methods=["post"])
    def process(self, request, pk=None):
        try:
            submission = process_submission(self.get_object())
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(EInvoiceSubmissionSerializer(submission).data)

    @action(detail=True, methods=["post"], url_path="refresh-status")
    def refresh_status(self, request, pk=None):
        """متابعة حالة المستند عند الجهة — لا نجاح مفترض بعد الإرسال."""
        from .clients import TransportError
        from .services import refresh_submission_status

        try:
            submission = refresh_submission_status(self.get_object())
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except TransportError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_502_BAD_GATEWAY)
        return Response(EInvoiceSubmissionSerializer(submission).data)


class ZakatReturnViewSet(
    AuditLogMixin, CountryFeatureViewMixin, CompanyWideWriteMixin, CompanyScopedMixin, viewsets.ModelViewSet
):
    """إقرارات الزكاة — بند خليجي: شركة مصر تُرفض على السيرفر (400) لا تُخفى واجهتها فقط.

    الإقرار للشركة كلها بلا فرع: إنشاؤه أو اعتماده أو سداده من مستخدم فرعي
    يحرّك التزامًا وخزينة على مستوى الشركة، فلا تكفيه صلاحية tax:manage
    (تقرير 16 ديسمبر، ٦/٥).
    """

    country_feature = "zakat"
    # إقرار زكاة التزام مالي: إنشاؤه/تعديله/حذفه حدث تدقيق (16 ديسمبر، ٦/٩).
    audit_resource_type = "zakat_return"
    audit_fields = ("period_start", "period_end", "base", "rate", "amount", "status")
    queryset = ZakatReturn.objects.all()
    serializer_class = ZakatReturnSerializer
    settings_action = "تعديل إقرار زكاة"
    permission_map = {
        "list": TAX_READ,
        "retrieve": TAX_READ,
        "create": TAX_MANAGE,
        "update": TAX_MANAGE,
        "partial_update": TAX_MANAGE,
        "destroy": TAX_MANAGE,
        "approve": TAX_MANAGE,
        "pay": TAX_MANAGE,
        "cancel_payment": TAX_MANAGE,
        "report": TAX_READ,
        "from_books": TAX_READ,
        # سطور التعديل وخريطة الحسابات تغيّر رقم الإقرار: tax:manage.
        "adjustments": TAX_MANAGE,
        "mapping": TAX_MANAGE,
    }

    def perform_create(self, serializer):
        from rest_framework.exceptions import ValidationError

        self.assert_company_wide_write("إنشاء إقرار زكاة")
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
        obj.save(update_fields=ZAKAT_COMPUTED_FIELDS)
        self.log_audit("create", obj)

    def perform_destroy(self, instance):
        from rest_framework.exceptions import ValidationError

        self.assert_company_wide_write("حذف إقرار زكاة")
        # إقرار معتمد أو مسدد لا يُحذف: قيد الاستحقاق وحركة الخزينة
        # مرتبطان به، وحذفه يتركهما بلا مستند يفسّرهما.
        if instance.status != ZakatReturn.Status.DRAFT:
            raise ValidationError("لا يمكن حذف إقرار معتمد أو مسدد — اعكسه أولًا.")
        self.log_audit("delete", instance)
        instance.delete()

    def perform_update(self, serializer):
        self.assert_company_wide_write("تعديل إقرار زكاة")
        if serializer.instance.status != ZakatReturn.Status.DRAFT:
            from rest_framework.exceptions import ValidationError

            raise ValidationError("لا يمكن تعديل إقرار معتمد أو مسدد.")
        before = audit_values(serializer.instance, self.audit_fields)
        obj = serializer.save()
        compute_zakat(obj)
        obj.save(update_fields=ZAKAT_COMPUTED_FIELDS)
        self.log_audit("update", obj, before=before)

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        self.assert_company_wide_write("اعتماد إقرار زكاة")
        try:
            obj = approve_zakat(self.get_object(), user=request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(ZakatReturnSerializer(obj).data)

    @action(detail=True, methods=["post"])
    def pay(self, request, pk=None):
        from treasury.models import TreasuryAccount

        # السداد يبقى بصلاحية tax:manage ونطاق الفرع: محاسب الفرع يسدد من
        # خزينة فرعه (assert_treasury_in_branch أدناه)، ولا يسدد من خزينة
        # فرع آخر. اشتراط كل الفروع هنا كان سيمنع سدادًا مشروعًا كان يعمل.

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
            obj = pay_zakat(
                obj,
                treasury,
                user=request.user,
                payment_date=request.data.get("payment_date"),
                amount=request.data.get("amount"),
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(ZakatReturnSerializer(obj).data)

    @action(detail=True, methods=["post"], url_path="cancel-payment")
    def cancel_payment(self, request, pk=None):
        """إلغاء دفعة سداد: {treasury_transaction, reason} — عكسها وإرجاع المتبقي."""
        from treasury.models import TreasuryTransaction

        obj = self.get_object()
        txn = (
            TreasuryTransaction.objects.select_related("treasury_account")
            .filter(company=obj.company, pk=request.data.get("treasury_transaction"))
            .first()
        )
        if txn is None:
            return Response({"detail": "حركة السداد غير موجودة على هذا الإقرار."}, status=status.HTTP_400_BAD_REQUEST)
        assert_treasury_in_branch(txn.treasury_account, branch_from_request(request))
        try:
            obj = cancel_zakat_payment(obj, txn, reason=request.data.get("reason"), user=request.user)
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
        period_start = None
        raw_start = request.query_params.get("period_start", "")
        if raw_start:
            try:
                period_start = datetime.date.fromisoformat(raw_start)
            except ValueError:
                return Response({"detail": "period_start بصيغة YYYY-MM-DD."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            components = zakat_components_from_books(company, as_of, period_start)
        except ZakatMappingMissing as exc:
            return Response(
                {"detail": str(exc), "missing_roles": exc.missing_roles}, status=status.HTTP_400_BAD_REQUEST
            )
        return Response({k: str(v) for k, v in components.items()})

    @action(detail=True, methods=["post"])
    def adjustments(self, request, pk=None):
        """استبدال سطور تعديل نتيجة النشاط (المادة 23/3) لإقرار مسودة.

        المعدّل = الدفتري + مجموع السطور، ويُعاد حساب الوعاء والمبلغ بعده.
        """
        self.assert_company_wide_write("تعديل سطور تعديل زكوي")
        obj = self.get_object()
        if obj.status != ZakatReturn.Status.DRAFT:
            return Response(
                {"detail": "لا يمكن تعديل سطور إقرار معتمد أو مسدد — اعكسه أولًا."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        lines = request.data.get("lines")
        if not isinstance(lines, list):
            return Response({"detail": "أرسل السطور في قائمة lines."}, status=status.HTTP_400_BAD_REQUEST)
        serializer = ZakatReturnAdjustmentSerializer(data=lines, many=True)
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            obj.adjustment_lines.all().delete()
            ZakatReturnAdjustment.objects.bulk_create(
                [ZakatReturnAdjustment(zakat_return=obj, **row) for row in serializer.validated_data]
            )
            compute_zakat(obj)
            obj.save(update_fields=ZAKAT_COMPUTED_FIELDS)
        self.log_audit("update", obj)
        return Response(ZakatReturnSerializer(obj).data)

    @action(detail=False, methods=["get", "post"], url_path="mapping")
    def mapping(self, request):
        """خريطة الحسابات الزكوية للشركة: قراءة الأدوار وضبطها وتأكيدها."""
        company, error = _company_or_400(request)
        if error:
            return error
        if request.method == "GET":
            return Response(self._mapping_payload(company))

        self.assert_company_wide_write("ضبط خريطة الحسابات الزكوية")
        roles = request.data.get("roles")
        if roles is not None:
            if not isinstance(roles, dict):
                return Response({"detail": "أرسل الأدوار في كائن roles."}, status=status.HTTP_400_BAD_REQUEST)
            valid = set(ZakatAccountRole.Role.values)
            account_ids = []
            for key, role in roles.items():
                try:
                    account_ids.append(int(key))
                except (TypeError, ValueError):
                    return Response({"detail": f"حساب غير صالح: {key}"}, status=status.HTTP_400_BAD_REQUEST)
                if role and role not in valid:
                    return Response({"detail": f"دور غير معروف: {role}"}, status=status.HTTP_400_BAD_REQUEST)
            accounts = {a.pk: a for a in ChartOfAccount.objects.filter(company=company, pk__in=account_ids)}
            if len(accounts) != len(set(account_ids)):
                return Response({"detail": "حساب لا يتبع نفس الشركة."}, status=status.HTTP_400_BAD_REQUEST)
            with transaction.atomic():
                for account_id, role in roles.items():
                    account = accounts[int(account_id)]
                    if role:
                        ZakatAccountRole.objects.update_or_create(
                            company=company, account=account, defaults={"role": role}
                        )
                    else:
                        ZakatAccountRole.objects.filter(company=company, account=account).delete()
        if request.data.get("confirm"):
            confirm_zakat_mapping(company, request.user)
        return Response(self._mapping_payload(company))

    def _mapping_payload(self, company):
        roles = zakat_roles_by_account(company)
        accounts = ChartOfAccount.objects.filter(
            company=company, kind__in=[ChartOfAccount.Kind.ASSET, ChartOfAccount.Kind.LIABILITY]
        ).order_by("code")
        return {
            "confirmed": zakat_mapping_confirmed(company),
            "roles": [{"value": value, "label": label} for value, label in ZakatAccountRole.Role.choices],
            "missing_roles": [label for role, label in ZAKAT_ROLE_LABELS.items() if role not in set(roles.values())],
            "accounts": [
                {
                    "id": account.pk,
                    "code": account.code,
                    "name": account.name_ar,
                    "kind": account.kind,
                    "role": roles.get(account.pk, ""),
                }
                for account in accounts
            ],
        }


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
        # الوردية والسماح إعداد شركة واحد يطبّقه كل فرع على حساب حضوره
        # (تقرير 16 ديسمبر، ٦/٥).
        assert_company_wide_admin(request.user, company, action="تعديل إعدادات الحضور")
        serializer = AttendanceSettingsSerializer(get_attendance_settings(company), data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        settings_obj = serializer.save()
        # إعداد الحضور يطبّقه كل فرع على حساب موظفيه: تغييره حدث تدقيق (16 ديسمبر، ٦/٩).
        log_action(
            user=request.user,
            company=company,
            action="update",
            resource_type="attendance_settings",
            object_id=settings_obj.pk,
            label="إعدادات الحضور",
        )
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
        "unmatched_rows": HR_READ,
        "match": HR_EDIT,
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

    @action(detail=False, methods=["get"], url_path="unmatched-rows")
    def unmatched_rows(self, request):
        """البصمات غير المطابقة نفسها (لا الأكواد وحدها) لشاشة المطابقة."""
        company, error = _company_or_400(request)
        if error:
            return error
        punches = self.get_queryset().filter(employee__isnull=True).order_by("-punched_at")[:500]
        return Response(
            {
                "count": punches.count() if hasattr(punches, "count") else len(punches),
                "rows": [
                    {
                        "id": punch.pk,
                        "device_code": punch.device_code,
                        "punched_at": punch.punched_at,
                        "punch_type": punch.punch_type,
                        "branch": punch.branch_id,
                        "branch_name": punch.branch.name if punch.branch else "",
                        "source": punch.source,
                    }
                    for punch in punches
                ],
            }
        )

    @action(detail=True, methods=["post"])
    def match(self, request, pk=None):
        """ربط بصمة غير مطابقة بموظف، ثم إعادة تجميع حضوره في يومها."""
        punch = self.get_object()
        if punch.employee_id is not None:
            return Response({"detail": "البصمة مطابقة بالفعل."}, status=status.HTTP_400_BAD_REQUEST)
        employee_id = request.data.get("employee")
        if not employee_id:
            return Response({"detail": "اختر الموظف."}, status=status.HTTP_400_BAD_REQUEST)
        from hr.models import Employee

        # نطاق الفرع: مستخدم محدود بفرع لا يربط بصمة بموظف فرع آخر.
        employees = Employee.objects.filter(pk=employee_id, company=punch.company)
        branch = branch_from_request(request)
        if branch is not None:
            employees = employees.filter(branch=branch)
        employee = employees.first()
        if employee is None:
            return Response({"detail": "الموظف غير موجود في هذه الشركة."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            record = match_raw_punch(punch, employee, user=request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(
            {
                "punch_id": punch.pk,
                "employee": employee.pk,
                "employee_name": employee.full_name_ar,
                "attendance_record": record.pk if record else None,
                "work_date": local_date(punch.punched_at),
            }
        )
