"""واجهات النواة: المصادقة، الإعداد الأولي، وCRUD الشركات والفروع."""

import contextlib
import ipaddress
import json
import logging

from django.conf import settings
from django.db import connection, transaction
from django.views.decorators.csrf import csrf_exempt
from django.db.models import ProtectedError
from rest_framework import status, viewsets
from rest_framework.authtoken.models import Token
from rest_framework.decorators import (
    action,
    api_view,
    authentication_classes,
    permission_classes,
)
from rest_framework.exceptions import APIException, PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from . import entitlements
from .models import (
    Branch,
    Company,
    CspReport,
    Currency,
    FiscalYear,
    PasswordResetToken,
    Period,
    User,
)
from .password_policy import password_refusal
from .permissions import (
    BranchScopedMixin,
    CompanyScopedMixin,
    assert_company_wide_admin,
    assert_owner,
    can_view_all_branches,
    company_owner_id,
)
from .serializers import (
    BranchSerializer,
    assert_user_branch_within_actor,
    CompanySerializer,
    CurrencySerializer,
    FiscalYearSerializer,
    PeriodSerializer,
    UserCreateSerializer,
    UserLookupSerializer,
    UserSerializer,
)
from audit.services import audit_changes, audit_snapshot, audit_values, log_action


from .services import (
    SELF_APPROVAL_LOCKED_NOTICE,
    enforce_self_approval_on_second_user,
    backdate_payroll_rulesets,
    build_periods,
    rebuild_periods,
    create_company_with_full_setup,
    create_company_with_setup,
    fiscal_year_delete_blockers,
)
from .session_auth import (
    MODE_SESSION,
    auth_mode_for,
    auth_payload,
    end_session,
    has_session,
    keep_current_session,
    start_session,
)

logger = logging.getLogger(__name__)


def _confirm_list(value):
    """قائمة تأكيد من نص أو قائمة: النص الواحد عنصر واحد، لا حروفه."""
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    return [str(item) for item in value]


def _truthy(value):
    """قراءة علم من حمولة الطلب: JSON قد يرسل true أو "true" أو "1"."""
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    return str(value).strip().lower() in ("1", "true", "yes", "on")


_BRANCH_AUDIT_FIELDS = ("company_id", "name", "address", "phone", "is_main")
# حقول «بيانات الشركة» التي تُقرأ في سطر تعديل واحد: ترويسة كل مستند
# وإقرار ضريبي تعتمد عليها. حقول فصل الأدوار وأجر التأمين لها سطورها
# المستقلة، فلا تُكرَّر هنا.
_COMPANY_AUDIT_FIELDS = (
    "name",
    "name_en",
    "tax_number",
    "phone",
    "email",
    "address",
    "currency_id",
    "country",
    "default_cost_method",
    "activities",
)
_FISCAL_YEAR_AUDIT_FIELDS = ("company_id", "name", "start_date", "end_date", "is_closed")
_USER_AUDIT_FIELDS = (
    "username",
    "first_name",
    "last_name",
    "email",
    "email_verified",
    "pending_email",
    "phone",
    "role",
    "company_id",
    "branch_id",
    "is_active",
    "is_staff",
    "is_superuser",
    "theme",
)


def _log_admin_change(request, *, action, resource_type, instance, label, details):
    """سجل إداري داخل معاملة الطلب؛ فشله يتراجع بالتغيير نفسه."""
    return log_action(
        user=request.user,
        # كائن الشركة نفسه لا يملك حقل company: بلا هذا السطر تُسجَّل تغييرات
        # إعدادات الشركة بلا شركة، فلا تظهر في سجل تدقيق الشركة أصلًا.
        company=getattr(instance, "company", None) or (instance if isinstance(instance, Company) else None),
        action=action,
        resource_type=resource_type,
        object_id=instance.pk,
        label=label,
        details={
            **details,
            "actor_id": request.user.pk,
            "actor_username": request.user.username,
        },
    )


def _client_ip(request):
    """IP العميل: X-Forwarded-For فقط من بروكسي موثوق صراحة.

    REMOTE_ADDR هو الأصل دائمًا؛ ولا تُقرأ الترويسة إلا إذا كان
    REMOTE_ADDR ضمن TRUSTED_PROXY_IPS (IP أو CIDR)، فيؤخذ أول عنوان
    صالح فيها. أي تزوير من عميل مباشر يُتجاهل.
    """
    remote = (request.META.get("REMOTE_ADDR") or "").strip()
    forwarded = (request.META.get("HTTP_X_FORWARDED_FOR") or "").strip()
    if not forwarded or not remote:
        return remote
    try:
        remote_ip = ipaddress.ip_address(remote)
    except ValueError:
        return remote
    trusted = False
    for entry in getattr(settings, "TRUSTED_PROXY_IPS", []) or []:
        try:
            network = ipaddress.ip_network(entry, strict=False)
        except ValueError:
            continue
        if remote_ip.version == network.version and remote_ip in network:
            trusted = True
            break
    if not trusted:
        return remote
    for candidate in forwarded.split(","):
        candidate = candidate.strip()
        try:
            return str(ipaddress.ip_address(candidate))
        except ValueError:
            continue
    return remote


class RateLimitUnavailable(APIException):
    """مخزن حد المعدل تعطّل — المستدعي يرفض الطلب صراحة (fail-closed).

    APIException (503) كي تُرفض صراحة أيضًا المسارات التي تستدعي
    _rate_limited دون التقاط (نسيت كلمة المرور وتغيير البريد بعد الدمج):
    DRF يحوّلها إلى 503 بدل 500 أو سماح صامت.
    """

    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    default_detail = "الخدمة غير متاحة مؤقتًا. حاول مرة أخرى بعد دقائق."
    default_code = "rate_limit_unavailable"


def _rate_limit_unavailable_response():
    response = Response(
        {"detail": "الخدمة غير متاحة مؤقتًا. حاول مرة أخرى بعد دقائق."},
        status=status.HTTP_503_SERVICE_UNAVAILABLE,
    )
    response["Retry-After"] = "60"
    return response


def _rate_limited(key, limit, timeout=3600):
    """عدّاد حد معدل مشترك (قاعدة البيانات) — True عند التجاوز.

    فشل المخزن يرفع RateLimitUnavailable بدل السماح الصامت القديم
    (كان يسجّل الخطأ ويرجع False). والمخزن قاعدة البيانات لا الذاكرة
    المحلية، فالعدّاد مشترك بين كل عمليات التطبيق.
    """
    from .login_security import hit_rate_limit

    try:
        return hit_rate_limit(key, limit, timeout)
    except Exception as exc:
        logger.exception("تعذّر فحص حد المعدل")
        raise RateLimitUnavailable from exc


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def me(request):
    """بيانات المستخدم الحالي."""
    return Response(UserSerializer(request.user).data)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def logout(request):
    """تسجيل الخروج: يُنهي الجلسة أو يُبطل الرمز — لا الاثنين معًا بلا داعٍ.

    خروج المتصفح (جلسة كوكي) يُنهي جلسته وحدها: رموز الأجهزة الأخرى على
    الحساب نفسه (نقاط البيع والتكاملات) تبقى صالحة، فخروج المدير من
    المتصفح لم يكن يجب أن يُخرج كاشير POS. وخروج عميل الرمز يُبطل رمزه
    كما كان (وهو اعتماده الوحيد).
    """
    user = request.user
    # عميل الرمز: الخروج يُبطل رمزه (اعتماده الوحيد). مصادق بجلسة: يُنهي
    # جلسته فقط — والرمز لا يُمسّ ولو وُجد على الحساب لأجهزة أخرى.
    token_authenticated = isinstance(request.auth, Token)
    had_session = has_session(request)
    end_session(request)
    if token_authenticated or not had_session:
        Token.objects.filter(user=user).delete()
    return Response(status=status.HTTP_204_NO_CONTENT)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def change_password(request):
    """تغيير المستخدم كلمة مروره بنفسه مع تدوير توكن الجلسة."""
    user = request.user
    current_password = request.data.get("current_password") or ""
    new_password = request.data.get("new_password") or ""
    confirm_password = request.data.get("confirm_password")
    if not user.check_password(current_password):
        return Response({"detail": "كلمة المرور الحالية غير صحيحة."}, status=status.HTTP_400_BAD_REQUEST)
    refusal = password_refusal(new_password, user=user)
    if refusal:
        return Response({"detail": refusal}, status=status.HTTP_400_BAD_REQUEST)
    if confirm_password is not None and confirm_password != new_password:
        return Response({"detail": "تأكيد كلمة المرور غير مطابق."}, status=status.HTTP_400_BAD_REQUEST)
    if user.must_change_password and new_password == current_password:
        return Response({"detail": "يجب أن تختلف كلمة المرور الجديدة عن المؤقتة."}, status=status.HTTP_400_BAD_REQUEST)
    with transaction.atomic():
        user.set_password(new_password)
        user.must_change_password = False
        user.save(update_fields=["password", "must_change_password"])
        Token.objects.filter(user=user).delete()
        # تدوير الجلسة: جلسة هذا الجهاز تبقى، وجلسات الأجهزة الأخرى تُقطع
        # تلقائيًا (بصمة كلمة المرور مخزّنة في الجلسة) — وهو مقابل إبطال
        # الرمز القديم في المسار القديم.
        keep_current_session(request, user)
        log_action(
            user=user,
            company=user.company,
            action="update",
            resource_type="user",
            object_id=user.pk,
            branch=getattr(user, "branch", None),
            label=user.username,
            details={"event": "password_changed"},
        )
    return Response(auth_payload(request, user))


@api_view(["PATCH"])
@permission_classes([IsAuthenticated])
def update_theme(request):
    """حفظ ثيم المستخدم الحالي ليتبعه على أي جهاز."""
    theme = request.data.get("theme") or ""
    if theme not in User.Theme.values:
        return Response({"detail": "الثيم غير معروف."}, status=status.HTTP_400_BAD_REQUEST)
    request.user.theme = theme
    request.user.save(update_fields=["theme"])
    return Response(UserSerializer(request.user).data)


class SetupView(APIView):
    """معالج الإعداد الأولي: شركة + مدير + أنشطة → تفعيل الموديولات.

    POST /api/setup/
    {
      "company": {"name": "...", "tax_number": "", "phone": "", "email": "",
                  "address": "", "currency_code": "EGP",
                  "prevent_self_approval": true},
      "admin": {"username": "admin", "password": "********", "first_name": "أحمد"},
      "activities": ["retail"]
    }
    """

    permission_classes = [AllowAny]

    def get(self, request):  # noqa: ARG002
        """خيارات معالج الإعداد: البلدان المتاحة والعملات.

        المعالج يعمل قبل تسجيل الدخول، فلا يستطيع قراءة `/api/countries/options/`
        (تحتاج صلاحية). القائمة هنا بيانات مرجعية فقط: بلد له حزمة قواعد،
        واسم عملة — بلا أي بيانات شركة.
        """
        from countries.services import selectable_country_options

        return Response(
            {
                "countries": selectable_country_options(),
                "currencies": list(Currency.objects.values("code", "name_ar", "symbol")),
            }
        )

    @transaction.atomic
    def post(self, request):
        # حد معدل لكل IP: الإعداد الأولي عملية نادرة، والمحاولات
        # المتكررة محاولة استيلاء أو إساءة.
        try:
            setup_limited = _rate_limited(f"setup:{_client_ip(request)}", limit=10)
        except RateLimitUnavailable:
            return _rate_limit_unavailable_response()
        if setup_limited:
            return Response(
                {"detail": "محاولات إعداد كثيرة — انتظر ثم حاول لاحقًا."},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )
        # قفل استشاري على مستوى المعاملة: طلبا إعداد متزامنان
        # يتسلسلان، والثاني يعيد فحص وجود شركة بعد القفل فيُرفض —
        # فلا تُنشأ شركتان/مديران في أول تشغيل.
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", ["erp-v3-one-time-setup"])
        data = request.data
        company_data = data.get("company") or {}
        admin_data = data.get("admin") or {}
        activities = data.get("activities") or []

        name = (company_data.get("name") or "").strip()
        username = (admin_data.get("username") or "").strip()
        password = admin_data.get("password") or ""
        if not name:
            return Response({"detail": "اسم الشركة مطلوب."}, status=status.HTTP_400_BAD_REQUEST)
        # مسار المدير الحالي: بعد التصفير يبقى حساب المدير بلا شركة،
        # فينشئ شركته الجديدة بحسابه نفسه (بلا مستخدم جديد) — يُرسل
        # admin فارغًا مع تسجيل دخول. أي حالة أخرى تتطلب بيانات مدير جديد.
        existing_admin = None
        if not username and not password:
            if not request.user.is_authenticated:
                return Response(
                    {"detail": "اسم المستخدم وكلمة مرور (6 أحرف فأكثر) مطلوبان."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            existing_admin = request.user
            if existing_admin.company_id is not None:
                return Response(
                    {"detail": "لديك شركة بالفعل — لا يمكن إنشاء شركة ثانية من هنا."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if not (existing_admin.is_superuser or existing_admin.role == User.Role.ADMIN):
                return Response(
                    {"detail": "حسابك الحالي ليس مدير شركة."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        else:
            if not username or not password:
                return Response(
                    {"detail": "اسم المستخدم وكلمة مرور (6 أحرف فأكثر) مطلوبان."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            # كلمة مرور المدير الأول تمر بمدققات Django فوق الحد الأدنى
            # القديم — لا فحص طول وحده.
            refusal = password_refusal(password, user=User(username=username))
            if refusal:
                return Response({"detail": refusal}, status=status.HTTP_400_BAD_REQUEST)
            if User.objects.filter(username=username).exists():
                return Response(
                    {"detail": "اسم المستخدم موجود بالفعل."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        # إغلاق ثغرة الإعداد: لا يجوز إنشاء شركة جديدة بمدير جديد متى
        # وُجدت أي شركة — وإلا استطاع أي شخص إنشاء شركة ومدير على
        # السيرفر. الاستثناء الوحيد هو مسار ما بعد التصفير (مدير مسجّل
        # دخوله بلا شركة — existing_admin)، وهو مفحوص أعلاه.
        if existing_admin is None and Company.objects.exists():
            return Response(
                {"detail": "النظام تم إعداده بالفعل — لا يمكن إنشاء شركة جديدة من هنا."},
                status=status.HTTP_403_FORBIDDEN,
            )

        # الترخيص: إنشاء شركة يحتاج مفتاحًا موقّعًا من المورّد يحدد الأنشطة
        # والفروع والمستخدمين. الفحص هنا لا يتخطاه DEBUG — تخطيه بمفتاح
        # LICENSE_ENFORCEMENT=off الصريح وحده.
        #
        # المفتاح يُتحقق منه هنا (فلا يُنشأ شيء بمفتاح باطل)، ويُجهَّز في ملف
        # مؤقت بعد كل فحوص الإدخال وقبل إنشاء الشركة مباشرة: إعداد يُرفض قبل
        # ذلك لا يترك أي ملف على الجهاز، وترخيص سليم سابق لا يُمسح.
        license_text = ""
        license_obj = None
        staged_license = None
        if entitlements.enforcement_on():
            try:
                license_text = data.get("license") or ""
                license_obj = entitlements.parse_key(license_text)
            except entitlements.EntitlementError as exc:
                return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)

        # الأنشطة المسموحة فقط
        from modules.services import VALID_ACTIVITIES

        activities = [a for a in activities if a in VALID_ACTIVITIES]
        allowed_activities = entitlements.activity_limit(license_obj)
        if allowed_activities is not None:
            refused = [a for a in activities if a not in allowed_activities]
            if refused:
                return Response(
                    {"detail": "ترخيصك لا يشمل هذه الأنشطة: " + "، ".join(sorted(refused))},
                    status=status.HTTP_403_FORBIDDEN,
                )

        # فصل الأدوار مفعّل افتراضيًا: من أنشأ المستند لا يعتمده، فيلزم
        # مستخدم ثانٍ من اليوم الأول. يُختار صراحة في الإعداد حتى لا
        # يفاجأ المحاسب الوحيد عند أول اعتماد؛ إيقافه اختيار واعٍ.
        prevent_self_approval = company_data.get("prevent_self_approval", True)
        if not isinstance(prevent_self_approval, bool):
            return Response(
                {"detail": "إعداد منع اعتماد المنشئ لمستنده يجب أن يكون true أو false."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if entitlements.enforcement_on():
            try:
                staged_license = entitlements.stage_key(license_text)
            except entitlements.EntitlementError as exc:
                return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)

        # الترخيص المُتحقَّق منه يُعتمد داخل هذه الكتلة وحدها (بلا ملف)، ويُكتب
        # على القرص آخر خطوة بعد نجاح الإعداد كله. فلو فشل التفعيل بعد التحقق:
        # لا شركة (التراجع في transaction.atomic)، ولا ترخيص جديد فعّال،
        # ولا مسح لترخيص سليم كان على الجهاز.
        try:
            with entitlements.pending_license(license_obj) if license_obj is not None else contextlib.nullcontext():
                company = create_company_with_setup(
                    name=name,
                    currency_code=company_data.get("currency_code") or "EGP",
                    country=company_data.get("country") or "EG",
                    tax_number=company_data.get("tax_number") or "",
                    phone=company_data.get("phone") or "",
                    email=company_data.get("email") or "",
                    address=company_data.get("address") or "",
                    activities=activities,
                    prevent_self_approval=prevent_self_approval,
                    fiscal_year_start_month=company_data.get("fiscal_year_start_month") or 1,
                )

                # دليل الحسابات الافتراضي
                from accounting.services import seed_default_chart

                seed_default_chart(company)

                # تفعيل موديولات النواة + موديولات الأنشطة المختارة
                from modules.services import activate_activity, activate_core_modules

                activate_core_modules(company)
                for activity in activities:
                    activate_activity(company, activity)

                branch = company.branches.filter(is_main=True).first()
                if existing_admin is not None:
                    # المدير الحالي (بعد التصفير): ربط حسابه بالشركة الجديدة.
                    user = existing_admin
                    user.company = company
                    user.branch = branch
                    user.save(update_fields=["company", "branch"])
                else:
                    user = User.objects.create_user(
                        username=username,
                        password=password,
                        first_name=admin_data.get("first_name") or "",
                        last_name=admin_data.get("last_name") or "",
                        email=admin_data.get("email") or "",
                        role=User.Role.ADMIN,
                        company=company,
                        branch=branch,
                        is_staff=True,
                        is_superuser=False,
                    )
                # مالك الشركة = الحساب الذي أُنشئت به (أو المدير العائد بعد التصفير):
                # تفعيل الموديولات والأنشطة مقصور عليه وحده، لا على أي مدير شركة لاحق.
                # الحساب يبقى بلا صلاحيات المشرف العام (is_superuser=False) عمدًا:
                # المصادقة الثنائية إلزامية للمشرف العام وكانت ستوقف كل تثبيت جديد.
                company.owner = user
                company.save(update_fields=["owner"])

                # بذرة الأدوار الافتراضية + إسناد دور المدير للمستخدم المنشئ
                from permissions.services import assign_role, seed_default_roles

                roles = seed_default_roles(company)
                # دور المدير على مستوى الشركة (بلا فرع) — «كل الفروع» لا تُقيَّد بفرع.
                assignment = assign_role(user, roles["admin"], company, None)
                if branch is not None:
                    log_action(
                        user=user,
                        company=company,
                        action="create",
                        resource_type="branch",
                        object_id=branch.pk,
                        branch=getattr(branch, "branch", None),
                        label=branch.name,
                        details={
                            "snapshot": audit_snapshot(branch, _BRANCH_AUDIT_FIELDS),
                            "event": "setup_main_branch",
                        },
                    )
                log_action(
                    user=user,
                    company=company,
                    action="update" if existing_admin is not None else "create",
                    resource_type="user",
                    object_id=user.pk,
                    branch=getattr(user, "branch", None),
                    label=user.username,
                    details={
                        "event": "setup_admin_linked" if existing_admin is not None else "setup_admin_created",
                        "company_id": company.pk,
                        "branch_id": branch.pk if branch else None,
                        "activities": activities,
                    },
                )
                log_action(
                    user=user,
                    company=company,
                    action="create",
                    resource_type="user_role",
                    object_id=assignment.pk,
                    branch=getattr(assignment, "branch", None),
                    label=f"{user.username} — {roles['admin'].name_ar}",
                    details={
                        "snapshot": {
                            "user_id": user.pk,
                            "username": user.username,
                            "role_id": roles["admin"].pk,
                            "role_code": roles["admin"].code,
                            "company_id": company.pk,
                            "branch_id": branch.pk if branch else None,
                        }
                    },
                )
                # بذرة الموارد البشرية للشركة: مجموعة قواعد افتراضية + عناصر المرتبات
                # القانونية (ضريبة/تأمينات) حسب بلد الشركة — قبل أي احتساب مرتبات.
                from hr.services import seed_company_hr_defaults

                seed_company_hr_defaults(company)

                # نجح الإعداد كله: الترخيص يُثبَّت الآن — آخر خطوة، فتصبح
                # الشركة والترخيص متطابقين. الكتابة ذرّية (os.replace).
                if staged_license is not None:
                    entitlements.commit_key(staged_license)
                    staged_license = None
        except Exception:
            # إعداد فشل: لا ترخيص مجهّز يبقى، والملف الرسمي لم يُلمس أصلًا،
            # فترخيص سليم سابق يبقى كما هو.
            entitlements.discard_key(staged_license)
            raise
        warnings = []
        if company.prevent_self_approval:
            warnings.append(
                "الشركة تمنع اعتماد من أنشأ المستند بنفسه — أنشئ مستخدمًا ثانيًا "
                "بصلاحية الاعتماد قبل أول اعتماد، أو أوقف «منع اعتماد المنشئ "
                "لمستنده» من صفحة الشركات والفروع إن كان المحاسب واحدًا."
            )
        # الواجهة تخرج من الإعداد بجلسة كوكي؛ أي عميل آخر برمز كما كان.
        if auth_mode_for(request) == MODE_SESSION:
            start_session(request, user)
        payload = {
            "company": CompanySerializer(company).data,
            "user": UserSerializer(user).data,
            "warnings": warnings,
        }
        payload.update({k: v for k, v in auth_payload(request, user).items() if k != "user"})
        return Response(payload, status=status.HTTP_201_CREATED)


# صلاحية إنشاء شركة جديدة — نقطة الفحص الوحيدة في المسار كله.
#
# قرار أحمد (١٣/١٢/٢٠٢٦): المشرف العام وحده، كما كانت القاعدة بعد إغلاق
# ثغرة الشركات اليتيمة. لو فُتحت لمدير شركة لاحقًا فتُضاف صلاحية مخصصة
# هنا وحده، ولا يتفرّع الشرط في المسارات.
COMPANY_CREATE_DENIED = "إنشاء شركة جديدة متاح للمشرف العام وحده."


def can_create_company(user):
    """هل يحق لهذا المستخدم إنشاء شركة جديدة؟ (المشرف العام وحده حاليًا.)"""
    return bool(user is not None and user.is_authenticated and user.is_superuser)


class CompanyViewSet(viewsets.ModelViewSet):
    pagination_class = None  # قائمة مرجعية صغيرة — بلا تصفح
    queryset = Company.objects.all()
    serializer_class = CompanySerializer
    permission_map = {
        "list": ("core", "view"),
        "retrieve": ("core", "view"),
        "create": ("core", "manage"),
        "create_with_setup": ("core", "manage"),
        "eligible_managers": ("core", "manage"),
        "update": ("core", "manage"),
        "partial_update": ("core", "manage"),
        "destroy": ("core", "manage"),
        "logo": ("core", "manage"),
        "transfer_ownership": ("core", "manage"),
    }

    def perform_create(self, serializer):
        """إنشاء شركة: للمشرف العام وحده، ويُسجَّل في التدقيق.

        مدير الشركة يملك core:manage لكنه يدير شركته لا غير. بلا هذا
        الحارس كان يستطيع إنشاء صفوف شركات يتيمة: بلا فرع ولا مستخدم
        ولا دليل حسابات، وبلا أي أثر في سجل التدقيق — صفوف لا يراها هو
        نفسه (قائمته محدودة بشركته) ولا يستفيد منها أحد. الشركة الكاملة
        (دليل حسابات + فرع رئيسي + مدير) تُنشأ من مسار الإعداد الأولي.
        """
        if not can_create_company(self.request.user):
            raise PermissionDenied(COMPANY_CREATE_DENIED)
        company = serializer.save()
        _log_admin_change(
            self.request,
            action="create",
            resource_type="company",
            instance=company,
            label=company.name,
            details={
                "event": "company_create",
                "snapshot": {
                    "id": company.pk,
                    "name": company.name,
                    "currency_id": company.currency_id,
                    "country": company.country,
                    "tax_number": company.tax_number,
                },
            },
        )

    # حدود التحقق من مدخلات إنشاء الشركة.
    # العملات: القياسية الست أو عملة معرّفة في القاعدة — لا كود حر يُنشئ
    # عملة وهمية بصمت.
    STANDARD_CURRENCIES = ("EGP", "USD", "SAR", "AED", "KWD", "EUR")
    # طول الرقم الضريبي الرسمي: مصر 9 أرقام، السعودية 15 رقمًا (ضريبة القيمة المضافة).
    # الأطوال انتقلت إلى حزمة البلد (countries.services.tax_number_length)، وهذا
    # الجدول بقي **جسرًا مؤقتًا** لبلد بلا حزمة بعد (السعودية حتى مرحلتها).
    TAX_NUMBER_LENGTHS = {"EG": 9, "SA": 15}

    def _validate_company_setup(self, data):
        """يتحقق من حمولة إنشاء الشركة، ويعيد (المدخلات النظيفة، الأخطاء).

        كل رفض برسالة عربية تسمّي الحقل والقيمة الصحيحة، فلا يُنشأ شيء
        على مدخلات ناقصة ثم يُكتشف الخلل بعد الإنشاء.
        """
        errors = {}
        cleaned = {}

        name = str(data.get("name") or "").strip()
        if not name:
            errors["name"] = "اسم الشركة مطلوب."
        elif len(name) > 255:
            errors["name"] = "اسم الشركة أطول من 255 حرفًا."
        elif Company.objects.filter(name__iexact=name).exists():
            errors["name"] = "توجد شركة بهذا الاسم بالفعل — الاسم المكرر يخلط بين الشركتين."
        else:
            cleaned["name"] = name

        from countries.services import is_selectable_country

        country = str(data.get("country") or Company.Country.EGYPT).strip().upper()
        if not is_selectable_country(country):
            errors["country"] = "بلد غير مدعوم — اختر بلدًا له حزمة ضرائب ومرتبات."
        else:
            cleaned["country"] = country

        currency_code = str(data.get("currency_code") or "EGP").strip().upper()
        known_currencies = set(self.STANDARD_CURRENCIES) | set(Currency.objects.values_list("code", flat=True))
        if currency_code not in known_currencies:
            errors["currency_code"] = "عملة غير معروفة — اختر عملة من القائمة."
        else:
            cleaned["currency_code"] = currency_code

        tax_number = str(data.get("tax_number") or "").strip()
        if tax_number:
            digits = tax_number.replace("-", "").replace(" ", "")
            from countries.services import tax_number_length

            expected = tax_number_length(cleaned.get("country") or country)
            if not digits.isdigit():
                errors["tax_number"] = "الرقم الضريبي أرقام فقط."
            elif expected is not None and len(digits) != expected:
                errors["tax_number"] = f"الرقم الضريبي في هذا البلد {expected} أرقام."
            else:
                cleaned["tax_number"] = digits
        else:
            cleaned["tax_number"] = ""

        email = str(data.get("email") or "").strip()
        if email and "@" not in email:
            errors["email"] = "بريد إلكتروني غير صالح."
        else:
            cleaned["email"] = email

        cleaned["phone"] = str(data.get("phone") or "").strip()
        cleaned["address"] = str(data.get("address") or "").strip()

        prevent_self_approval = data.get("prevent_self_approval", True)
        if not isinstance(prevent_self_approval, bool):
            errors["prevent_self_approval"] = "إعداد منع اعتماد المنشئ لمستنده يجب أن يكون true أو false."
        else:
            cleaned["prevent_self_approval"] = prevent_self_approval

        # شهر بداية السنة المالية: ١ يناير افتراضيًا، ويقبل ٧ (يوليو) فتُبذر
        # السنة الأولى ١/٧–٣٠/٦ بدل سنة ميلادية تتعارض معها.
        raw_start_month = data.get("fiscal_year_start_month", 1)
        try:
            start_month = int(raw_start_month if raw_start_month not in (None, "") else 1)
        except (TypeError, ValueError):
            start_month = None
        if start_month is None or not 1 <= start_month <= 12:
            errors["fiscal_year_start_month"] = "شهر بداية السنة المالية يجب أن يكون بين ١ و١٢."
        else:
            cleaned["fiscal_year_start_month"] = start_month

        from modules.services import VALID_ACTIVITIES

        raw_activities = data.get("activities") or []
        if not isinstance(raw_activities, list):
            errors["activities"] = "قائمة الأنشطة غير صالحة."
        else:
            unknown = [str(a) for a in raw_activities if a not in VALID_ACTIVITIES]
            if unknown:
                errors["activities"] = "أنشطة غير معروفة: " + "، ".join(unknown)
            else:
                cleaned["activities"] = list(dict.fromkeys(raw_activities))

        manager_spec = data.get("manager") or {}
        manager_data = data.get("manager_data") or {}
        shape_error = False
        if not isinstance(manager_spec, dict):
            errors["manager"] = "بيانات المدير غير صالحة."
            manager_spec = {}
            shape_error = True
        if not isinstance(manager_data, dict):
            errors["manager_data"] = "بيانات المدير الجديد غير صالحة."
            manager_data = {}
            shape_error = True
        if shape_error:
            return cleaned, errors
        if not manager_spec and not manager_data:
            errors["manager"] = "حدد مدير الشركة — مستخدمًا موجودًا أو حسابًا جديدًا."
        elif manager_spec and manager_data:
            errors["manager"] = "اختر مديرًا موجودًا أو مديرًا جديدًا — لا الاثنين."
        elif manager_spec:
            user = None
            user_id = manager_spec.get("user_id")
            username = str(manager_spec.get("username") or "").strip()
            if user_id not in (None, ""):
                try:
                    user = User.objects.filter(pk=int(user_id)).first()
                except (TypeError, ValueError):
                    user = None
            elif username:
                user = User.objects.filter(username=username).first()
            if user is None:
                errors["manager"] = "المستخدم المختار غير موجود."
            elif user.is_superuser:
                errors["manager"] = "لا يُربط حساب المشرف العام مديرًا لشركة."
            elif not user.is_active:
                errors["manager"] = "حساب المستخدم المختار موقوف."
            elif user.company_id is not None:
                errors["manager"] = "المستخدم مرتبط بشركة أخرى — اختر مستخدمًا بلا شركة أو أنشئ مديرًا جديدًا."
            else:
                cleaned["manager"] = user
        else:
            username = str(manager_data.get("username") or "").strip()
            password = str(manager_data.get("password") or "")
            if not username:
                errors["manager_username"] = "اسم مستخدم المدير مطلوب."
            elif User.objects.filter(username=username).exists():
                errors["manager_username"] = "اسم المستخدم موجود بالفعل."
            else:
                refusal = password_refusal(password, user=User(username=username))
                if refusal:
                    errors["manager_password"] = refusal
                else:
                    cleaned["manager_data"] = {
                        "username": username,
                        "password": password,
                        "first_name": str(manager_data.get("first_name") or "").strip(),
                        "last_name": str(manager_data.get("last_name") or "").strip(),
                        "email": str(manager_data.get("email") or "").strip(),
                    }
        return cleaned, errors

    @action(detail=True, methods=["post"], url_path="transfer-ownership")
    def transfer_ownership(self, request, pk=None):
        """نقل ملكية الشركة إلى مدير آخر من **نفس** الشركة.

        POST /api/core/companies/{id}/transfer-ownership/
        {"user": <id المدير الجديد>, "password": "<كلمة سر المالك الحالي>"}

        الملكية كانت تُكتب مرة واحدة عند إنشاء الشركة وبلا أي مسار نقل:
        لو ساب المالك الشركة أو ضاع حسابه، لا أحد يفعّل موديولًا (الحارس
        مالك أو مشرف عام فقط). النقل هنا: المالك الحالي (أو المشرف العام)
        وحده، بتأكيد كلمة السر، ولمدير نشط داخل الشركة نفسها — لا نقل
        لحساب شركة أخرى ولا بلا تأكيد، وكل نقل يُسجّل في التدقيق بمن ولمن
        ومتى.
        """
        company = self.get_object()
        assert_owner(request.user, company, action="نقل ملكية الشركة")
        try:
            target_id = int(request.data.get("user"))
        except (TypeError, ValueError):
            raise ValidationError({"user": "اختر المدير الذي ستنتقل إليه الملكية."}) from None
        password = str(request.data.get("password") or "")
        if not password:
            raise ValidationError({"password": "تأكيد كلمة السر مطلوب لنقل الملكية."})
        if not request.user.check_password(password):
            raise ValidationError({"password": "كلمة السر غير صحيحة — لم تُنقل الملكية."})
        target = User.objects.filter(pk=target_id).first()
        if target is None:
            raise ValidationError({"user": "المستخدم غير موجود."})
        if not target.is_active:
            raise ValidationError({"user": "لا تُنقل الملكية إلى حساب معطّل."})
        if target.company_id != company.pk:
            raise ValidationError({"user": "الملكية تُنقل إلى مستخدم داخل الشركة نفسها فقط."})
        if target.role != User.Role.ADMIN:
            raise ValidationError({"user": "الملكية تُنقل إلى مدير شركة (دور مدير)."})
        previous_owner_id = company_owner_id(company)
        if previous_owner_id == target.pk:
            raise ValidationError({"user": "هذا الحساب مالك الشركة بالفعل."})
        with transaction.atomic():
            company.owner = target
            company.save(update_fields=["owner"])
            _log_admin_change(
                request,
                action="update",
                resource_type="company",
                instance=company,
                label=company.name,
                details={
                    "event": "company_owner_transfer",
                    "from_user_id": previous_owner_id,
                    "from_username": (
                        User.objects.filter(pk=previous_owner_id).values_list("username", flat=True).first()
                        if previous_owner_id
                        else None
                    ),
                    "to_user_id": target.pk,
                    "to_username": target.username,
                },
            )
        return Response(CompanySerializer(company, context={"request": request}).data)

    @action(detail=False, methods=["get"], url_path="eligible-managers")
    def eligible_managers(self, request):
        """مستخدمون بلا شركة يصلح ربطهم مديرًا لشركة جديدة.

        الحارس نفسه: المشرف العام وحده — مدير شركة لا يحتاج قائمة حسابات
        الشركات الأخرى ولا يجوز أن يراها.
        """
        if not can_create_company(request.user):
            raise PermissionDenied(COMPANY_CREATE_DENIED)
        users = (
            User.objects.filter(company__isnull=True, is_active=True, is_superuser=False)
            .order_by("username")
            .values("id", "username", "first_name", "last_name", "email")
        )
        return Response(list(users))

    @action(detail=False, methods=["post"], url_path="create-with-setup")
    def create_with_setup(self, request):
        """إنشاء شركة كاملة (إعداد كامل) من داخل البرنامج.

        POST /api/core/companies/create-with-setup/
        {
          "name": "...", "currency_code": "EGP", "country": "EG",
          "tax_number": "", "phone": "", "email": "", "address": "",
          "activities": ["retail"], "prevent_self_approval": true,
          "manager": {"user_id": 5}              // مستخدم قائم بلا شركة
          // أو "manager_data": {"username": "...", "password": "..."}
        }

        عكس POST /core/companies/ الذي يُنشئ صف شركة وحده: هنا تُبنى الشركة
        بكل بنيتها في معاملة واحدة (فرع رئيسي، سنة مالية وفتراتها، دليل
        حسابات، موديولات النواة والأنشطة، أكواد الضريبة، بذرة المرتبات،
        مدير الشركة والأدوار). فشل أي خطوة يرجّع الكل — لا صف شركة يتيم.
        """
        if not can_create_company(request.user):
            raise PermissionDenied(COMPANY_CREATE_DENIED)
        data = request.data if hasattr(request.data, "get") else {}
        cleaned, errors = self._validate_company_setup(data)
        if errors:
            return Response(errors, status=status.HTTP_400_BAD_REQUEST)

        result = create_company_with_full_setup(actor=request.user, **cleaned)
        company = result["company"]
        branch = result["branch"]
        manager = result["manager"]
        _log_admin_change(
            request,
            action="create",
            resource_type="company",
            instance=company,
            label=company.name,
            details={
                "event": "company_create",
                "source": "create_with_setup",
                "snapshot": {
                    "id": company.pk,
                    "name": company.name,
                    "currency_id": company.currency_id,
                    "country": company.country,
                    "tax_number": company.tax_number,
                    "activities": company.activities,
                },
                "manager_id": manager.pk,
                "manager_created": result["manager_created"],
            },
        )

        from accounting.models import ChartOfAccount
        from modules.services import get_active_modules

        fiscal_year = company.fiscal_years.order_by("-start_date").first()
        warnings = []
        if company.prevent_self_approval:
            warnings.append(
                "الشركة تمنع اعتماد من أنشأ المستند بنفسه — أنشئ مستخدمًا ثانيًا بصلاحية "
                "الاعتماد قبل أول اعتماد، أو أوقف «منع اعتماد المنشئ لمستنده» من صفحة "
                "الشركات والفروع إن كان المحاسب واحدًا."
            )
        return Response(
            {
                "company": CompanySerializer(company).data,
                "branch": {"id": branch.pk, "name": branch.name, "is_main": True} if branch else None,
                "manager": {
                    "id": manager.pk,
                    "username": manager.username,
                    "created": result["manager_created"],
                },
                "fiscal_year": (
                    {
                        "id": fiscal_year.pk,
                        "name": fiscal_year.name,
                        "periods": fiscal_year.periods.count(),
                    }
                    if fiscal_year
                    else None
                ),
                "accounts": ChartOfAccount.objects.filter(company=company).count(),
                "modules": [module.code for module in get_active_modules(company)],
                "warnings": warnings,
            },
            status=status.HTTP_201_CREATED,
        )

    def get_queryset(self):
        user = self.request.user
        if user.is_superuser:
            return Company.objects.all()
        if user.company_id:
            return Company.objects.filter(pk=user.company_id)
        return Company.objects.none()

    # حدود شعار الشركة: صورة فقط، وبحجم يسمح بطبعه دون إثقال الورقة.
    LOGO_MAX_BYTES = 1024 * 1024
    # الصيغ المقبولة تُحدَّد من بايتات الملف نفسها لا من الترويسة: ملف
    # يُرسل بترويسة image/png ومحتواه SVG (أو HTML) كان يُقبل ويُحفظ
    # ويُعاد إرساله داخل ورقة الطباعة، فينفّذ ما فيه من سكربت في
    # سياق الصفحة. SVG مستبعد أصلًا: صيغة قابلة للتنفيذ لا صورة.
    LOGO_TYPES = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}
    LOGO_SIGNATURES = (
        (b"\x89PNG\r\n\x1a\n", "image/png", ".png"),
        (b"\xff\xd8\xff", "image/jpeg", ".jpg"),
    )

    @classmethod
    def _sniff_logo(cls, upload):
        """نوع الصورة من أول بايتاتها: (content_type، الامتداد) أو None."""
        head = upload.read(32)
        upload.seek(0)
        if b"<svg" in head.lower() or head.lstrip().startswith((b"<?xml", b"<")):
            return None
        for signature, content_type, extension in cls.LOGO_SIGNATURES:
            if head.startswith(signature):
                return content_type, extension
        if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
            return "image/webp", ".webp"
        return None

    @action(detail=True, methods=["post", "delete"], url_path="logo")
    def logo(self, request, pk=None):
        """رفع شعار الشركة (multipart: file) أو حذفه.

        الشعار يُطبع في ترويسة كل مستند وتقرير، ويُقرأ من الخادم ويُرسل
        داخل ورقة الطباعة نفسها (base64) — فلا رابط عام ولا صلاحية ملف
        إضافية تُفتح لعرضه.
        """
        company = self.get_object()
        # الشعار في ترويسة كل مستند لكل الفروع: تغييره إجراء على كيان
        # الشركة، فلا يكفيه core:manage من دور فرعي (تقرير 16 ديسمبر، ٦/٥).
        assert_company_wide_admin(request.user, company, action="تعديل شعار الشركة")
        if request.method == "DELETE":
            if company.logo:
                company.logo.delete(save=True)
            log_action(
                user=request.user,
                company=company,
                action="update",
                resource_type="company_logo",
                object_id=company.pk,
                label=f"حذف شعار {company.name}",
            )
            return Response({"logo": None})

        upload = request.FILES.get("file")
        if upload is None:
            return Response({"detail": "أرسل الصورة في الحقل file."}, status=status.HTTP_400_BAD_REQUEST)
        content_type = (getattr(upload, "content_type", "") or "").split(";")[0].strip().lower()
        sniffed = self._sniff_logo(upload)
        if sniffed is None:
            return Response(
                {"detail": "صيغة غير مدعومة — الصور المقبولة PNG أو JPG أو WEBP (SVG غير مقبول)."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        sniffed_type, extension = sniffed
        if content_type and content_type != sniffed_type:
            # الترويسة تخالف المحتوى: الملف ليس الصورة التي يدّعيها.
            return Response(
                {"detail": "محتوى الملف لا يطابق نوعه — أرسل صورة PNG أو JPG أو WEBP."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        content_type = sniffed_type
        if upload.size > self.LOGO_MAX_BYTES:
            return Response({"detail": "حجم الشعار أكبر من 1 ميجابايت."}, status=status.HTTP_400_BAD_REQUEST)
        if company.logo:
            company.logo.delete(save=False)
        company.logo.save(f"company-{company.pk}-logo{extension}", upload, save=True)
        log_action(
            user=request.user,
            company=company,
            action="update",
            resource_type="company_logo",
            object_id=company.pk,
            label=f"رفع شعار {company.name}",
            details={"content_type": content_type, "bytes": upload.size},
        )
        return Response({"logo": company.logo.url if company.logo else None})

    def destroy(self, request, *args, **kwargs):
        """حذف شركة: للمشرف العام وحده، ويُسجَّل قبل الحذف.

        شركة عليها سجلات مرتبطة (إدارات/موظفون/مستندات) يرفضها الحذف
        في قاعدة البيانات بـ ProtectedError — تُترجم إلى 400 عربي واضح
        بدل 500. السجل والحذف داخل معاملة واحدة: فشل الحذف يتراجع
        بالسجل، فلا يبقى في التدقيق أثر حذف لم يحدث.
        """
        if not request.user.is_superuser:
            raise PermissionDenied("حذف الشركة متاح للمشرف العام وحده.")
        instance = self.get_object()
        try:
            with transaction.atomic():
                _log_admin_change(
                    request,
                    action="delete",
                    resource_type="company",
                    instance=instance,
                    label=instance.name,
                    details={
                        "event": "company_delete",
                        "snapshot": {
                            "id": instance.pk,
                            "name": instance.name,
                            "tax_number": instance.tax_number,
                            "country": instance.country,
                        },
                    },
                )
                instance.delete()
        except ProtectedError as exc:
            raise ValidationError(
                {
                    "detail": "لا يمكن حذف الشركة لوجود سجلات مرتبطة بها (إدارات/موظفون/مستندات)؛ "
                    "أفرغ بياناتها أو أوقف استخدامها بدل حذفها."
                }
            ) from exc
        return Response(status=status.HTTP_204_NO_CONTENT)

    def perform_update(self, serializer):
        # بيانات الشركة (الاسم، الرقم الضريبي، العملة، الأنشطة، السياسات) تظهر
        # في ترويسة كل مستند وأساس كل إقرار لكل الفروع — تعديلها يحتاج
        # الصلاحية من دور عام على الشركة، لا من دور مقيّد بفرع واحد.
        from permissions.services import permission_is_company_wide

        if not permission_is_company_wide(self.request.user, serializer.instance, "core", "manage"):
            raise PermissionDenied(
                "بيانات الشركة تخص الشركة كلها — تعديلها يحتاج صلاحية core:manage "
                "من دور عام غير مقيّد بفرع، لا من دور فرعي."
            )
        # تغيير «منع اعتماد المنشئ لمستنده» مقيّد بالمشرف العام في المسلسل،
        # ويُسجَّل هنا سطر تدقيق مستقل يسمّي القيمة القديمة والجديدة
        # والفاعل: إضعاف ضابط فصل الأدوار حادثة تُقرأ وحدها في سجل
        # التدقيق، لا تُطوى داخل تعديل عام للشركة.
        company = serializer.instance
        old_value = company.prevent_self_approval
        old_insurance = (company.insurance_wage_policy, company.insurance_review_month)
        old_company = audit_values(company, _COMPANY_AUDIT_FIELDS)
        company = serializer.save()
        if (company.insurance_wage_policy, company.insurance_review_month) != old_insurance:
            _log_admin_change(
                self.request,
                action="update",
                resource_type="company",
                instance=company,
                label=company.name,
                details={
                    "event": "insurance_wage_settings_changed",
                    "field": "insurance_wage_policy",
                    "old_policy": old_insurance[0],
                    "new_policy": company.insurance_wage_policy,
                    "old_review_month": old_insurance[1],
                    "new_review_month": company.insurance_review_month,
                },
            )
        if company.prevent_self_approval != old_value:
            _log_admin_change(
                self.request,
                action="update",
                resource_type="company",
                instance=company,
                label=company.name,
                details={
                    "event": "prevent_self_approval_changed",
                    "field": "prevent_self_approval",
                    "old_value": old_value,
                    "new_value": company.prevent_self_approval,
                },
            )
        # بيانات الشركة نفسها (الاسم، الرقم الضريبي، العنوان، العملة، البلد،
        # طريقة التقييم، الأنشطة): تغييرها يغيّر ترويسة كل مستند وأساس كل
        # إقرار، فلكل تغيير سطر تدقيق بمن ومتى وقبل/بعد.
        changes = audit_changes(old_company, audit_values(company, _COMPANY_AUDIT_FIELDS))
        if changes:
            _log_admin_change(
                self.request,
                action="update",
                resource_type="company",
                instance=company,
                label=company.name,
                details={"event": "company_updated", "changes": changes},
            )


class BranchViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    pagination_class = None  # قائمة مرجعية صغيرة — بلا تصفح
    queryset = Branch.objects.select_related("company")
    serializer_class = BranchSerializer
    permission_map = {
        "list": ("core", "view"),
        "retrieve": ("core", "view"),
        "create": ("core", "create"),
        "update": ("core", "edit"),
        "partial_update": ("core", "edit"),
        "destroy": ("core", "delete"),
    }

    def perform_create(self, serializer):
        # الفرع وحدة تنظيم للشركة كلها: إنشاؤه وتعديله وحذفه يمسّ عمل كل
        # الفروع، فلا تكفيه صلاحية core:create/edit/delete وحدها.
        assert_company_wide_admin(self.request.user, self.get_company(), action="إدارة الفروع")
        # العدّ والإنشاء في قفل واحد: طلبان متوازيان كانا يتجاوزان حد الترخيص.
        with entitlements.limit_lock(self.get_company()):
            try:
                entitlements.assert_can_add_branch(self.get_company(), user=self.request.user)
            except entitlements.EntitlementError as exc:
                raise PermissionDenied(str(exc))
            branch = serializer.save(company=self.get_company())
        _log_admin_change(
            self.request,
            action="create",
            resource_type="branch",
            instance=branch,
            label=branch.name,
            details={"snapshot": audit_snapshot(branch, _BRANCH_AUDIT_FIELDS)},
        )

    def perform_update(self, serializer):
        assert_company_wide_admin(self.request.user, self.get_company(), action="إدارة الفروع")
        old = audit_snapshot(serializer.instance, _BRANCH_AUDIT_FIELDS)
        branch = serializer.save()
        _log_admin_change(
            self.request,
            action="update",
            resource_type="branch",
            instance=branch,
            label=branch.name,
            details={"changes": audit_changes(old, audit_snapshot(branch, _BRANCH_AUDIT_FIELDS))},
        )

    def perform_destroy(self, instance):
        assert_company_wide_admin(self.request.user, self.get_company(), action="إدارة الفروع")
        # حارس حذف الفرع: إسنادات الأدوار المرتبطة به تمنع الحذف — حذفه
        # يجعل أدوار أصحابها عامة على الشركة كلها (فرع الإسناد يصبح NULL).
        from permissions.services import PermissionEscalation, assert_branch_unassigned

        try:
            assert_branch_unassigned(instance)
        except PermissionEscalation as exc:
            raise PermissionDenied(str(exc)) from None
        # حارس المستندات: الفرع الذي عليه أي سجل (أصل، فاتورة، حركة، موظف)
        # لا يُحذف — الحذف كان يمحو كل ما يشير إليه بـCASCADE (أصل بـ100,000
        # يختفي مع فرعه). الحذف الصحيح: انقل المستندات إلى فرع آخر أولًا.
        from .services import branch_documents

        documents = branch_documents(instance)
        if documents:
            listed = "، ".join(f"{name} ({count})" for name, count in list(documents.items())[:5])
            raise ValidationError(
                {
                    "detail": (
                        f"لا يمكن حذف الفرع «{instance.name}» — عليه مستندات: {listed}. "
                        "انقل هذه المستندات إلى فرع آخر أولًا، أو أوقف استخدام الفرع بدل حذفه."
                    )
                }
            )
        # السجل قبل الحذف داخل معاملة الطلب: فشل الحذف يتراجع به،
        # وفشل السجل يمنع الحذف.
        _log_admin_change(
            self.request,
            action="delete",
            resource_type="branch",
            instance=instance,
            label=instance.name,
            details={"snapshot": audit_snapshot(instance, _BRANCH_AUDIT_FIELDS)},
        )
        instance.delete()


class UserViewSet(BranchScopedMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = User.objects.select_related("company", "branch")
    permission_map = {
        # القائمة نفسها تبقى لـcore:view لأن شاشات أخرى (سجل التدقيق)
        # تحتاج اختيار مستخدم، لكن الرد وقتها محدود بالهوية والاسم فقط
        # عبر UserLookupSerializer. بطاقة المستخدم الكاملة للإدارة.
        "list": ("core", "view"),
        "retrieve": ("core", "manage"),
        "create": ("core", "manage"),
        "update": ("core", "manage"),
        "partial_update": ("core", "manage"),
        "destroy": ("core", "manage"),
        "set_branch": ("core", "view"),
        "reset_password": ("core", "manage"),
        "cancel_email_change": ("core", "manage"),
    }

    def get_queryset(self):
        return self.apply_branch_filter(super().get_queryset().prefetch_related("user_roles__role"))

    def list(self, request, *args, **kwargs):
        """قائمة المستخدمين ليست للمشاهد (م١١ — قرار أحمد ٣٠/١٢).

        المشاهد لا يحتاج معرفة زملائه ولا صلاحياتهم، والقائمة كانت تظهر له
        (بالاسم فقط) لأنها مبنية على ``core:view``. الحجب هنا في الـendpoint
        نفسه، لا في الواجهة وحدها، فلا يمرّ طلب مباشر.
        """
        from rest_framework.exceptions import PermissionDenied as _Denied

        # فحص نطاق الفرع أولًا: مستخدم بلا فرع يأخذ رسالته الصريحة
        # («غير مرتبط بفرع») لا رسالة الصلاحية — الرسالتان صحيحتان، والأسبق
        # أوضح للمستخدم في حالته.
        self.get_queryset()
        user = request.user
        # قرار أحمد (٢/١): قائمة المستخدمين للمدير أو من يملك إدارة
        # المستخدمين، لا لكل من يملك عرض النواة. الشاشات التي تحتاج اختيار
        # مستخدم (سجل التدقيق) لها مسار البحث المصغّر، لا هذه القائمة.
        from permissions.services import user_has_permission_in_request

        if not getattr(user, "is_superuser", False):
            is_admin = getattr(user, "role", None) in (User.Role.ADMIN, User.Role.HR)
            can_manage = user_has_permission_in_request(request, self.get_company(), "core", "manage")
            if not (is_admin or can_manage):
                raise _Denied("قائمة المستخدمين متاحة لمدير النظام ومسؤول إدارة المستخدمين فقط.")
        return super().list(request, *args, **kwargs)

    def get_serializer_class(self):
        if self.action == "create":
            return UserCreateSerializer
        if self.action == "list":
            from permissions.services import user_has_permission_in_request

            if not user_has_permission_in_request(self.request, self.get_company(), "core", "manage"):
                return UserLookupSerializer
        return UserSerializer

    def create(self, request, *args, **kwargs):
        """إنشاء مستخدم + إعلان إغلاق الاعتماد الذاتي في نفس الرد.

        الشاشة تحتاج أن تقول للمدير إن الحماية رجعت لوحدها؛ إعلان في الرد
        أوضح من تنبيه لاحق لا يعرف سببه.
        """
        self._self_approval_locked = False
        response = super().create(request, *args, **kwargs)
        if getattr(self, "_self_approval_locked", False):
            response.data["self_approval_locked"] = True
            response.data["notice_ar"] = SELF_APPROVAL_LOCKED_NOTICE
        return response

    def perform_create(self, serializer):
        # العدّ والإنشاء في قفل واحد: طلبان متوازيان كانا يتجاوزان حد الترخيص.
        with entitlements.limit_lock(self.get_company()):
            try:
                entitlements.assert_can_add_user(self.get_company(), user=self.request.user)
            except entitlements.EntitlementError as exc:
                raise PermissionDenied(str(exc))
            user = serializer.save(company=self.get_company())
        # مستخدم ثانٍ نشط: منع الاعتماد الذاتي يرجع تلقائيًا (سياسة الشركة
        # تغيّرت بالنيابة عن المالك، فتُسجَّل في التدقيق وتُعلَن له في الرد).
        self._self_approval_locked = enforce_self_approval_on_second_user(self.get_company(), actor=self.request.user)
        _log_admin_change(
            self.request,
            action="create",
            resource_type="user",
            instance=user,
            label=user.username,
            details={"snapshot": audit_snapshot(user, _USER_AUDIT_FIELDS)},
        )

    def perform_update(self, serializer):
        instance = serializer.instance
        # نفس حارس الحساب العام: تعديل بطاقة حساب على مستوى الشركة
        # (بياناته/أدواره) من مستخدم مقيّد بفرع استيلاء مثل تصفير كلمة المرور.
        # استثناء مقصود: ربط الحساب العام بفرع المدير نفسه وحده (استكمال
        # التعيين) — ينظّمه assert_user_branch_within_actor أدناه.
        if set(serializer.validated_data) != {"branch"}:
            self._assert_admin_account_guard(instance, verb="تعديله", closing_account=False)
        # فرع المستخدم: نفس شروط إجراء set-branch، فلا يكون تعديل البطاقة
        # طريقًا لتجاوز حارس مبدّل الفروع (نقل النفس أو مستخدم لفرع آخر).
        if "branch" in serializer.validated_data and serializer.validated_data["branch"] != instance.branch:
            # ربط حساب عام بفرع المدير نفسه (استكمال التعيين) يمر من هنا بلا
            # حارس الحساب العام أعلاه؛ وبعده يصبح الحساب داخل نطاقه فيصفّر
            # كلمة مروره ويدخل به — استيلاء بخطوتين. فيُشترط ألا يكسب بالربط
            # صلاحية لا يملكها أصلًا.
            if instance.branch_id is None:
                from permissions.services import PermissionEscalation
                from permissions.services import assert_binding_keeps_actor_scope as assert_binding_scope

                try:
                    assert_binding_scope(self.request.user, instance, self.get_company())
                except PermissionEscalation as exc:
                    raise PermissionDenied(str(exc)) from None
            assert_user_branch_within_actor(
                self.request.user,
                instance.company,
                serializer.validated_data.get("branch"),
                target=instance,
            )
        # الإيقاف مسار إغلاق حساب: يُحرس مثل الحذف تمامًا.
        new_active = serializer.validated_data.get("is_active", instance.is_active)
        was_active = instance.is_active
        if instance.is_active and not new_active:
            self._assert_admin_account_guard(instance, verb="إيقافه")
        old = audit_snapshot(instance, _USER_AUDIT_FIELDS)
        if not was_active and new_active:
            # إعادة التفعيل تستهلك مقعد ترخيص كما يستهلكه الإنشاء: كان
            # الحارس على الإنشاء وحده، فإيقاف حساب ثم ملء مقعده ثم إعادته
            # كان يتجاوز حد المستخدمين بلا أي فحص. القفل والفحص والحفظ في
            # معاملة واحدة، فلا يتجاوز طلبان متوازيان الحد نفسه.
            with entitlements.limit_lock(self.get_company()):
                try:
                    entitlements.assert_can_activate_user(self.get_company(), user=self.request.user)
                except entitlements.EntitlementError as exc:
                    raise PermissionDenied(str(exc)) from None
                user = serializer.save()
        else:
            user = serializer.save()
        revoked = None
        if was_active and not user.is_active:
            # الإلغاء نفسه يحدث في core.signals عند الحفظ (فيغطي كل
            # المسارات: الواجهة، لوحة الإدارة، أي حفظ مباشر)، والعدد
            # المحفوظ على الكائن يُقرأ هنا لسطر التدقيق.
            revoked = getattr(user, "_revoked_credentials_count", 0)
        details = {"changes": audit_changes(old, audit_snapshot(user, _USER_AUDIT_FIELDS))}
        if revoked is not None:
            details.update(
                {
                    "event": "credentials_revoked",
                    "reason": "user_deactivated",
                    "tokens_revoked": revoked,
                }
            )
        # إعادة تفعيل حساب ثانٍ = شركة صارت متعددة المستخدمين: نفس إغلاق
        # الاعتماد الذاتي الذي يفعله الإنشاء، وإلا بقيت الشركة مفتوحة على
        # الاعتماد الذاتي بفتح حساب قديم بدل إنشاء جديد.
        self._self_approval_locked = enforce_self_approval_on_second_user(self.get_company(), actor=self.request.user)
        _log_admin_change(
            self.request,
            action="update",
            resource_type="user",
            instance=user,
            label=user.username,
            details=details,
        )

    def perform_destroy(self, instance):
        # الحذف مسار إغلاق حساب: يُحرس مثل الإيقاف، ومعه منع حذف آخر مدير.
        self._assert_admin_account_guard(instance, verb="حذفه")
        _log_admin_change(
            self.request,
            action="delete",
            resource_type="user",
            instance=instance,
            label=instance.username,
            details={"snapshot": audit_snapshot(instance, _USER_AUDIT_FIELDS)},
        )
        instance.delete()

    def _assert_admin_account_guard(self, target, *, verb, closing_account=True):
        """حارس حساب المشرف العام/المدير: لا يمسّه إلا مدير آخر، ولا يُحذف
        أو يُوقف آخر مدير نشط.

        closing_account=False لإعادة تعيين كلمة المرور: إعادة التعيين لا
        تُنقص عدد المديرين، وهي طريق استعادة المدير الوحيد المقفل حسابه،
        فلا يمنعها حارس «آخر مدير» — الحارس الباقي هو حارس الهوية وحده.
        """
        from permissions.services import (
            PermissionEscalation,
            assert_can_manage_admin_account,
            assert_not_last_admin,
        )

        company = self.get_company()
        # حساب على مستوى الشركة (بلا فرع) يظهر في نطاق كل فرع بقاعدة
        # الصفوف بلا فرع، لكن إدارته تبقى لمدير الشركة: مدير فرع يصفّر
        # كلمة مرور حساب عام فيدخل به ويرى كل الفروع — استيلاء كامل.
        if (
            getattr(target, "branch_id", None) is None
            and getattr(target, "pk", None) != getattr(self.request.user, "pk", None)
            and not can_view_all_branches(self.request.user, company)
        ):
            raise PermissionDenied("حساب على مستوى الشركة لا يديره مستخدم مقيّد بفرع — يعدّله مدير الشركة.")
        try:
            assert_can_manage_admin_account(self.request.user, target, company, verb=verb)
            if closing_account:
                assert_not_last_admin(target, company)
        except PermissionEscalation as exc:
            raise PermissionDenied(str(exc)) from None

    @action(detail=False, methods=["post"], url_path="set-branch")
    def set_branch(self, request):
        """تعيين الفرع الافتراضي للمستخدم الحالي (يستخدمه مبدّل الفروع)."""
        branch_id = request.data.get("branch")
        company = request.user.company
        old_branch_id = request.user.branch_id
        if branch_id in (None, "", "all", 0, "0"):
            # «كل الفروع» لمدير الشركة/صلاحية branch:all فقط؛ غيره
            # يبقى على فرعه الحالي ولا يُصفَّر فرعه فيرى الكل.
            if not can_view_all_branches(request.user, company):
                own = request.user.branch
                return Response({"branch": own.pk if own else None, "branch_name": own.name if own else None})
            request.user.branch = None
            request.user.save(update_fields=["branch"])
            if old_branch_id is not None:
                _log_admin_change(
                    request,
                    action="update",
                    resource_type="user",
                    instance=request.user,
                    label=request.user.username,
                    details={
                        "event": "active_branch_changed",
                        "changes": [{"field": "branch_id", "old": old_branch_id, "new": None}],
                    },
                )
            return Response({"branch": None})
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            branch_id = int(branch_id)
        except (TypeError, ValueError):
            return Response({"detail": "قيمة الفرع غير صالحة."}, status=status.HTTP_400_BAD_REQUEST)
        branch = company.branches.filter(pk=branch_id).first()
        if branch is None:
            return Response({"detail": "الفرع غير موجود في شركتك."}, status=status.HTTP_400_BAD_REQUEST)
        if request.user.branch_id != branch.pk and not can_view_all_branches(request.user, company):
            # يشمل حسابًا بلا فرع: لا يختار لنفسه فرعًا من فروغ الشركة —
            # الربط بالفرع قرار مدير الشركة (core:manage).
            if request.user.branch_id is None:
                return Response(
                    {"detail": "حسابك غير مرتبط بفرع؛ اطلب من المدير ربطه بفرع."},
                    status=status.HTTP_403_FORBIDDEN,
                )
            return Response(
                {"detail": "لا يمكنك تغيير فرعك النشط — يغيّره مدير الشركة."},
                status=status.HTTP_403_FORBIDDEN,
            )
        request.user.branch = branch
        request.user.save(update_fields=["branch"])
        if old_branch_id != branch.pk:
            _log_admin_change(
                request,
                action="update",
                resource_type="user",
                instance=request.user,
                label=request.user.username,
                details={
                    "event": "active_branch_changed",
                    "changes": [{"field": "branch_id", "old": old_branch_id, "new": branch.pk}],
                },
            )
        return Response({"branch": branch.pk, "branch_name": branch.name})

    @action(detail=True, methods=["post"], url_path="reset-password")
    def reset_password(self, request, pk=None):
        """إعادة تعيين كلمة مرور مستخدم (المدير فقط): يضع كلمة مرور
        مؤقتة يرسلها المدير للمستخدم خارج النظام."""
        user = self.get_object()
        # كلمة المرور مفتاح الحساب: إعادة تعيينها لحساب المشرف العام أو المدير
        # بصلاحية core:manage وحدها استيلاء على الحساب، فتمر بحارس الهوية —
        # بلا حارس «آخر مدير»، لأن الاستعادة لا تُغلق باب الإدارة.
        self._assert_admin_account_guard(user, verb="إعادة تعيين كلمة مروره", closing_account=False)
        password = (request.data.get("password") or "").strip()
        refusal = password_refusal(password, user=user)
        if refusal:
            return Response({"detail": refusal}, status=status.HTTP_400_BAD_REQUEST)
        with transaction.atomic():
            user.set_password(password)
            user.must_change_password = True
            user.save(update_fields=["password", "must_change_password"])
            # T4: جلسات المستخدم القديمة تنتهي فورًا — التوكنات
            # القائمة لا تبقى صالحة بعد إعادة تعيين المدير لكلمة المرور.
            Token.objects.filter(user=user).delete()
            PasswordResetToken.objects.filter(user=user, used_at__isnull=True).delete()
            _log_admin_change(
                request,
                action="update",
                resource_type="user",
                instance=user,
                label=user.username,
                details={"event": "password_reset_by_admin", "must_change_password": True},
            )
        return Response({"detail": f"تم تعيين كلمة مرور مؤقتة للمستخدم {user.username}."})

    @action(detail=True, methods=["post"], url_path="cancel-email-change")
    def cancel_email_change(self, request, pk=None):
        """إلغاء تغيير بريد معلّق (المدير فقط).

        الطريق المسدود لو كُتب البريد الجديد خطأ أو تعذّر على صاحبه فتحه:
        يُلغى المعلّق، ويبقى البريد الفعّال كما هو، ويمكن للمدير تعيين
        كلمة مرور مؤقتة بدل انتظار رابط بالبريد.
        """
        from .email_change import EmailChangeError, cancel_pending_email

        user = self.get_object()
        # نفس حارس حساب المدير الذي يحكم إعادة تعيين كلمة المرور: إلغاء
        # تغيير بريد معلّق لحساب المدير بصلاحية core:manage وحدها يقطع على
        # صاحبه استكمال تصحيح بريده، ويُبقي الحساب على عنوان قديم لا يملكه
        # أو يمنع استعادته — تدخّل في حساب لا يملكه الفاعل (L-010).
        self._assert_admin_account_guard(user, verb="إلغاء تغيير بريده المعلّق", closing_account=False)
        try:
            cancelled = cancel_pending_email(user, actor=request.user)
        except EmailChangeError as exc:
            return Response({"detail": exc.message}, status=status.HTTP_400_BAD_REQUEST)
        return Response(
            {
                "detail": f"أُلغي تغيير البريد المعلّق ({cancelled}). البريد الفعّال: {user.email or 'لا يوجد'}.",
                "pending_email": "",
                "email": user.email,
            }
        )


class CurrencyViewSet(viewsets.ReadOnlyModelViewSet):
    pagination_class = None  # قائمة مرجعية صغيرة — بلا تصفح
    queryset = Currency.objects.all()
    serializer_class = CurrencySerializer
    permission_map = {"list": ("core", "view"), "retrieve": ("core", "view")}


class FiscalYearViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    pagination_class = None  # قائمة مرجعية صغيرة — بلا تصفح
    queryset = FiscalYear.objects.select_related("company", "closing_entry")
    serializer_class = FiscalYearSerializer
    permission_map = {
        "list": ("accounting", "view"),
        "retrieve": ("accounting", "view"),
        "create": ("accounting", "create"),
        "update": ("accounting", "edit"),
        "partial_update": ("accounting", "edit"),
        "destroy": ("accounting", "delete"),
        # الإقفال وإعادة الفتح من صلاحية الإدارة (ترحيل محاسبي) — ليس
        # المدير المالي وحده، وليس المحاسب العادي بلا صلاحية ترحيل.
        "preview_close": ("accounting", "view"),
        # لوحة «قبل ما تقفل السنة» تجمع موانع الشركة كلها ومبالغها، فنفس
        # حارس المعاينة: عرض محاسبي + إدارة على مستوى الشركة.
        "pre_close_board": ("accounting", "view"),
        "close": ("accounting", "post"),
        "reopen": ("accounting", "post"),
    }

    def perform_create(self, serializer):
        # سنة مالية واحدة للشركة كلها (وفتراتها): إدارتها ليست عمل فرع.
        assert_company_wide_admin(self.request.user, self.get_company(), action="إدارة السنوات المالية")
        # السنة المنشأة عبر API تُبنى فتراتها الشهرية دائمًا (12 فترة
        # لسنة كاملة) — لا سنة بلا فترات كما كان الحفظ المباشر يفعل.
        with transaction.atomic():
            fy = serializer.save(company=self.get_company())
            build_periods(fy)
            # بند ٤٨: سنة أقدم تُنشأ من الشاشة كانت تسيب قواعد المرتبات سارية
            # من سنة البذر فتُرفض دورات السنوات الأقدم — نفس ما تفعله
            # create_fiscal_year، وإلا اختلف السلوك بين الشاشة والأمر.
            backdate_payroll_rulesets(self.get_company(), fy.start_date)
            _log_admin_change(
                self.request,
                action="create",
                resource_type="fiscal_year",
                instance=fy,
                label=fy.name,
                details={
                    "event": "fiscal_year_created",
                    "snapshot": audit_values(fy, _FISCAL_YEAR_AUDIT_FIELDS),
                },
            )

    def perform_update(self, serializer):
        assert_company_wide_admin(self.request.user, self.get_company(), action="إدارة السنوات المالية")
        # حدود السنة المالية تحكم الفترات والإقفال والتقارير: تغييرها حدث
        # يُقرأ وحده في سجل التدقيق بقيمه القديمة والجديدة. اللقطة القديمة
        # تُقرأ من قاعدة البيانات: مسلسل السنة ينسخ القيم الجديدة على
        # `instance` أثناء التحقق، فلا تصلح قراءته لقطةً لما قبل الحفظ.
        old = audit_values(FiscalYear.objects.get(pk=serializer.instance.pk), _FISCAL_YEAR_AUDIT_FIELDS)
        old_bounds = (old.get("start_date"), old.get("end_date"))
        with transaction.atomic():
            fy = serializer.save()
            # تغيير الحدود يغيّر عدد الأشهر: بلا إعادة بناء تبقى فترات خارج
            # السنة الجديدة (تقبل ترحيلًا لا تغطيه) أو أشهر بلا فترة (يرفض
            # الترحيل فيها). الحارس في المسلسل يضمن ألّا قيود مرحّلة خارج
            # الحدود الجديدة وألّا فترة مقفلة.
            if (fy.start_date, fy.end_date) != old_bounds:
                rebuild_periods(fy)
        changes = audit_changes(old, audit_values(fy, _FISCAL_YEAR_AUDIT_FIELDS))
        if changes:
            _log_admin_change(
                self.request,
                action="update",
                resource_type="fiscal_year",
                instance=fy,
                label=fy.name,
                details={"event": "fiscal_year_updated", "changes": changes},
            )

    def perform_destroy(self, instance):
        assert_company_wide_admin(self.request.user, self.get_company(), action="إدارة السنوات المالية")
        # حذف السنة يُسقط فتراتها ولا يحذف قيودها، فتترك القيود المرحّلة
        # بلا فترة وينكسر الإقفال الشهري للسنة كلها — يُرفض 400 مع سبب
        # عربي واضح بدل حذف ناجح لا رجعة فيه. سنة بلا قيود/إقفال تبقى
        # قابلة للحذف.
        blockers = fiscal_year_delete_blockers(instance)
        if blockers:
            raise ValidationError({"detail": " ".join(blockers)})
        _log_admin_change(
            self.request,
            action="delete",
            resource_type="fiscal_year",
            instance=instance,
            label=instance.name,
            details={
                "event": "fiscal_year_deleted",
                "snapshot": audit_values(instance, _FISCAL_YEAR_AUDIT_FIELDS),
            },
        )
        instance.delete()

    @action(detail=True, methods=["get"])
    def preview_close(self, request, pk=None):
        """معاينة قيد الإقفال قبل تنفيذه (بلا ترحيل).

        نفس حارس `close`: المعاينة ترجع أرقام قيد الإقفال للشركة كلها،
        فمحاسب فرع بصلاحية عرض محاسبي كان يقرأ إجماليات كل الفروع.
        """
        assert_company_wide_admin(self.request.user, self.get_company(), action="إقفال السنة المالية")
        from accounting.closing import preview_close

        fy = self.get_object()
        # HR-18: تجاوز صريح لأشهر بلا دورة مرتبات (مرتبات مش على النظام).
        confirm = request.query_params.getlist("confirm_no_payroll_months") or request.data.get(
            "confirm_no_payroll_months"
        )
        try:
            data = preview_close(
                self.get_company(),
                fy,
                confirmed_no_payroll_months=confirm,
                confirmed_leave_provision_unposted=_truthy(
                    request.query_params.get("confirm_leave_provision_unposted")
                ),
                confirmed_logistics_waybills_open=_truthy(request.query_params.get("confirm_logistics_waybills_open")),
                confirmed_logistics_insurance_draft=_truthy(
                    request.query_params.get("confirm_logistics_insurance_draft")
                ),
                confirmed_bank_reconciliation_unreconciled=_truthy(
                    request.query_params.get("confirm_bank_reconciliation_unreconciled")
                ),
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(data)

    @action(detail=True, methods=["get"])
    def pre_close_board(self, request, pk=None):
        """لوحة «قبل ما تقفل السنة»: كل ما هو معلّق قبل الإقفال في مكان واحد.

        لا فحص جديد هنا: الموانع هي موانع المعاينة نفسها (pre_close_check
        ومانعا السنة الجارية/السنة الأقدم) والتنبيهات غير المانعة، مجمَّعة
        بعددها ومبلغها ومسار شاشتها. نفس حارس المعاينة: الأرقام للشركة
        كلها، فمحاسب فرع لا يقرؤها.
        """
        assert_company_wide_admin(self.request.user, self.get_company(), action="إقفال السنة المالية")
        from accounting.pre_close_board import pre_close_board

        fy = self.get_object()
        confirm = request.query_params.getlist("confirm_no_payroll_months") or request.data.get(
            "confirm_no_payroll_months"
        )
        try:
            data = pre_close_board(
                self.get_company(),
                fy,
                confirmed_no_payroll_months=confirm,
                confirmed_leave_provision_unposted=_truthy(
                    request.query_params.get("confirm_leave_provision_unposted")
                ),
                confirmed_logistics_waybills_open=_truthy(request.query_params.get("confirm_logistics_waybills_open")),
                confirmed_logistics_insurance_draft=_truthy(
                    request.query_params.get("confirm_logistics_insurance_draft")
                ),
                confirmed_bank_reconciliation_unreconciled=_truthy(
                    request.query_params.get("confirm_bank_reconciliation_unreconciled")
                ),
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(data)

    @action(detail=True, methods=["post"])
    def close(self, request, pk=None):
        """إقفال السنة المالية: قيد إقفال + غلق السنة وفتراتها.

        يُعاد فحص الموانع هنا أيضًا (وليس في المعاينة فقط) — فإن وُجد
        مانع يُرفض الإقفال وتُعاد قائمة الموانع كاملة مع الرد.
        """
        from accounting.closing import close_fiscal_year, pre_close_check, pre_close_notices

        assert_company_wide_admin(self.request.user, self.get_company(), action="إقفال السنة المالية")
        fy = self.get_object()
        # الإقفال المبكر لسنة لم تنتهِ: يُمرَّر المعامل الصريح فقط إن أرسله
        # الطلب؛ والخدمة ترفضه لغير المشرف العام.
        try:
            fy, entry = close_fiscal_year(
                self.get_company(),
                fy,
                user=request.user,
                allow_early_close=_truthy(request.data.get("allow_early_close")),
                # HR-18: تأكيد صريح من المستخدم بأشهر بلا دورة مرتبات.
                # نص واحد ⇒ عنصر واحد: لفّ النص كان يمرّر حروفه شهرًا شهرًا.
                confirm_no_payroll_months=_confirm_list(request.data.get("confirm_no_payroll_months")),
                confirm_leave_provision_unposted=_truthy(request.data.get("confirm_leave_provision_unposted")),
                confirm_logistics_waybills_open=_truthy(request.data.get("confirm_logistics_waybills_open")),
                confirm_logistics_insurance_draft=_truthy(request.data.get("confirm_logistics_insurance_draft")),
                # تأكيد صريح مُسجَّل: إقفال سنة وحساب بنك بلا مطابقة كشف متاحة.
                confirm_bank_reconciliation_unreconciled=_truthy(
                    request.data.get("confirm_bank_reconciliation_unreconciled")
                ),
            )
        except ValueError as exc:
            return Response(
                {
                    "detail": str(exc),
                    "blockers": pre_close_check(self.get_company(), fy),
                    "notices": pre_close_notices(self.get_company(), fy),
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(
            {
                **FiscalYearSerializer(fy).data,
                "closing_entry_number": entry.number if entry else None,
            }
        )

    @action(detail=True, methods=["post"])
    def reopen(self, request, pk=None):
        """إعادة فتح سنة مقفلة: عكس قيد الإقفال + فتح السنة وفتراتها."""
        from accounting.closing import reopen_fiscal_year

        assert_company_wide_admin(self.request.user, self.get_company(), action="إعادة فتح السنة المالية")
        fy = self.get_object()
        period = None
        period_id = request.data.get("period") if hasattr(request, "data") else None
        if period_id:
            period = fy.periods.filter(pk=period_id).first()
            if period is None:
                return Response({"detail": "الفترة المطلوبة لا تنتمي إلى هذه السنة المالية."}, status=400)
        try:
            from core.confirmations import budget_overrun_confirmed

            fy = reopen_fiscal_year(
                self.get_company(),
                fy,
                user=request.user,
                period=period,
                reason=request.data.get("reason") if hasattr(request, "data") else "",
                # تأكيد تجاوز الموازنة يُقرأ من الطلب (ترويسة أو حقل) ويُمرَّر
                # صراحةً لعكس قيد الإقفال. إعادة الفتح محصورة أصلًا على مدير
                # الشركة كلها (assert_company_wide_admin)، فمدير لا يحمل
                # `budgets:override` لم يبق مساره مسدودًا. بلا التأكيد يبقى
                # الحاجز قائمًا فيرد 409 برسالة تسمّي سطر الموازنة.
                confirm_budget_overrun=budget_overrun_confirmed(),
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(FiscalYearSerializer(fy).data)


class PeriodViewSet(CompanyScopedMixin, viewsets.ReadOnlyModelViewSet):
    pagination_class = None  # قائمة مرجعية صغيرة — بلا تصفح
    queryset = Period.objects.select_related("fiscal_year")
    permission_map = {
        "list": ("accounting", "view"),
        "retrieve": ("accounting", "view"),
        # قفل الشهر وإعادة فتحه ترحيل محاسبي بإذن إداري: نفس صلاحية
        # إقفال السنة، لا صلاحية محاسب عادي.
        "close": ("accounting", "post"),
        "reopen": ("accounting", "post"),
    }

    def get_queryset(self):
        # Period لا يحمل company مباشرة — الشركة عبر fiscal_year،
        # فلا نمر بفلترة CompanyScopedMixin (كانت ترفع FieldError/500).
        company = self.get_company()
        if company is None:
            return Period.objects.none()
        qs = Period.objects.select_related("fiscal_year").filter(fiscal_year__company=company)
        fy = self.request.query_params.get("fiscal_year")
        if fy:
            try:
                qs = qs.filter(fiscal_year_id=int(fy))
            except (TypeError, ValueError):
                return Period.objects.none()
        return qs

    serializer_class = PeriodSerializer

    @action(detail=True, methods=["post"])
    def close(self, request, pk=None):
        """قفل فترة شهرية: بعدها يُرفض أي ترحيل أو عكس بتاريخ داخلها.

        لا قيود إقفال ولا أرصدة تُنشأ — قفل ترحيل فقط؛ post_journal هو
        الذي يقرأ is_closed ويرفض. الإقفال السنوي يبقى على السنة المالية.
        """
        from audit.services import log_action

        assert_company_wide_admin(request.user, self.get_company(), action="قفل الفترة المحاسبية")
        period = self.get_object()
        if period.fiscal_year.is_closed:
            return Response(
                {"detail": "السنة المالية مقفلة — قفل الفترات جزء من إقفال السنة نفسها."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if period.is_closed:
            return Response({"detail": "الفترة مقفلة بالفعل."}, status=status.HTTP_400_BAD_REQUEST)
        period.is_closed = True
        period.closed_by_year_close = False
        period.save(update_fields=["is_closed", "closed_by_year_close"])
        log_action(
            user=request.user,
            company=self.get_company(),
            action="close",
            resource_type="accounting_period",
            object_id=period.pk,
            label=f"قفل الفترة {period.name}",
            details={
                "event": "period_closed",
                "period": period.pk,
                "start_date": str(period.start_date),
                "end_date": str(period.end_date),
            },
        )
        return Response(PeriodSerializer(period).data)

    @action(detail=True, methods=["post"])
    def reopen(self, request, pk=None):
        """إعادة فتح فترة مقفلة يدويًا — بإذن إداري وتُسجَّل في التدقيق.

        تُرفض إن كان بعد الفترة أي ترحيل: فتح فترة سابقة بعد الترحيل في
        فترة لاحقة يسمح بقيد يُدرج خلف أرصدة أُغلقت وتقارير نُشرت. إعادة
        الفتح تسير من الأحدث إلى الأقدم.
        """
        from accounting.models import JournalEntry
        from audit.services import log_action

        assert_company_wide_admin(request.user, self.get_company(), action="إعادة فتح الفترة المحاسبية")
        period = self.get_object()
        if period.fiscal_year.is_closed:
            return Response(
                {"detail": "السنة المالية مقفلة — أعد فتح السنة المالية أولًا."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if period.closed_by_year_close:
            return Response(
                {"detail": "هذه الفترة أُغلقت بإقفال السنة المالية — أعد فتح السنة نفسها."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not period.is_closed:
            return Response({"detail": "الفترة مفتوحة بالفعل."}, status=status.HTTP_400_BAD_REQUEST)
        later = (
            JournalEntry.objects.filter(
                company=period.fiscal_year.company,
                status=JournalEntry.Status.POSTED,
                entry_date__gt=period.end_date,
            )
            .order_by("entry_date")
            .values_list("entry_date", flat=True)
            .first()
        )
        # M-028: إعادة فتح فترة بعد ترحيل لاحق ليست مستحيلة، لكنها لا تقع
        # صامتة. المسار العادي هو فتح الفترات من الأحدث إلى الأقدم؛ وإن
        # أراد المحاسب فتحها رغم وجود ترحيل لاحق (تصحيح قيد في شهر قديم
        # بدون فتح كل الشهور التالية) فيلزمه تأكيد صريح وسبب مكتوب،
        # والاثنان يُسجَّلان في التدقيق. الرفض المطلق كان يقفل الشهر على
        # المحاسب في أي تصحيح بسيط بعد أول ترحيل في الشهر التالي.
        override = None
        if later is not None:
            confirmed = str(request.data.get("confirm_later_postings", "")).strip().lower() in ("1", "true", "yes")
            reason = (request.data.get("reason") or "").strip()
            if not confirmed:
                return Response(
                    {
                        "detail": (
                            "لا يمكن إعادة فتح الفترة: توجد قيود مرحّلة بعدها "
                            f"(أقدمها بتاريخ {later}). أعد فتح الفترات اللاحقة من الأحدث إلى الأقدم أولًا، "
                            "أو أعد فتحها بتأكيد صريح (confirm_later_postings) مع سبب مكتوب في reason."
                        ),
                        "later_entry_date": str(later),
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if not reason:
                return Response(
                    {"detail": "إعادة فتح فترة بعد ترحيل لاحق تحتاج سببًا مكتوبًا في reason."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            override = {"later_entry_date": str(later), "reason": reason}
        period.is_closed = False
        period.save(update_fields=["is_closed"])
        log_action(
            user=request.user,
            company=self.get_company(),
            action="reopen",
            resource_type="accounting_period",
            object_id=period.pk,
            label=f"إعادة فتح الفترة {period.name}",
            details={
                "event": "period_reopened",
                "period": period.pk,
                "start_date": str(period.start_date),
                "end_date": str(period.end_date),
                **({"later_posting_override": override} if override else {}),
            },
        )
        return Response(PeriodSerializer(period).data)


CSP_REPORT_MAX_BYTES = 16384
# مسار عام بلا مصادقة: بلا حد لكل طلب ولكل IP يملأ أي عابر القاعدة.
CSP_REPORT_MAX_BODIES = 20
CSP_REPORT_RATE_LIMIT = 60
CSP_REPORT_RATE_WINDOW_SECONDS = 60
# حقول التقرير الخام التي تُحفظ كما هي، وباقي المفاتيح يُسقط.
CSP_REPORT_RAW_MAX_KEYS = 20
CSP_REPORT_RAW_MAX_CHARS = 512


def _bounded_raw(body):
    """تقرير خام محدود الحجم: مفاتيح معدودة وقيم نصية مقصوصة."""
    bounded = {}
    for key, value in list(body.items())[:CSP_REPORT_RAW_MAX_KEYS]:
        if isinstance(value, (str, int, float, bool)) or value is None:
            bounded[str(key)[:64]] = str(value)[:CSP_REPORT_RAW_MAX_CHARS] if isinstance(value, str) else value
    return bounded


def _csp_report_fields(body):
    """توحيد تنسيقين: report-uri القديم (شرطات) وreport-to الحديث (camelCase)."""
    if not isinstance(body, dict):
        return None
    line = body.get("line-number", body.get("lineNumber"))
    try:
        line_number = int(line) if line is not None else None
    except (TypeError, ValueError):
        line_number = None
    return {
        "document_uri": str(body.get("document-uri") or body.get("documentURL") or "")[:512],
        "blocked_uri": str(body.get("blocked-uri") or body.get("blockedURL") or "")[:512],
        "violated_directive": str(body.get("violated-directive") or "")[:255],
        "effective_directive": str(body.get("effective-directive") or body.get("effectiveDirective") or "")[:255],
        "disposition": str(body.get("disposition") or "")[:32],
        "source_file": str(body.get("source-file") or body.get("sourceFile") or "")[:512],
        "line_number": line_number,
    }


@csrf_exempt
@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
def csp_report(request):
    """يستقبل تقارير CSP من المتصفح ويسجّلها في قاعدة البيانات.

    المتصفح يرسل بلا مصادقة ولا رمز CSRF، والرد دائمًا 204: لا نريد أن
    يعيد المتصفح المحاولة ولا أن يتحول تقرير تالف إلى خطأ في السجلات.
    """
    payload = None
    try:
        payload = json.loads(request.body[:CSP_REPORT_MAX_BYTES] or b"{}")
    except (ValueError, UnicodeDecodeError):
        payload = None
    bodies = []
    if isinstance(payload, dict) and isinstance(payload.get("csp-report"), dict):
        bodies.append(payload["csp-report"])
    elif isinstance(payload, list):
        for item in payload:
            if isinstance(item, dict) and isinstance(item.get("body"), dict):
                bodies.append(item["body"])
    user_agent = (request.META.get("HTTP_USER_AGENT") or "")[:255]
    # حد لكل IP قبل التخزين: المسار عام، فتقرير متكرر من مصدر واحد لا يستهلك
    # مساحة القاعدة. تجاوز الحد لا يُخزَّن ولا يغيّر الرد (204 دائمًا).
    over_limit = False
    try:
        from core.login_security import hit_rate_limit

        # خلف Caddy يكون REMOTE_ADDR حاوية واحدة لكل المستخدمين، فحدّ واحد
        # يستنفده أي مستخدم ويمنع تقارير الباقين. _client_ip يقرأ
        # X-Forwarded-For من بروكسي موثوق فقط.
        client_ip = (_client_ip(request) or "").strip() or "unknown"
        over_limit = hit_rate_limit(f"csp:{client_ip}", CSP_REPORT_RATE_LIMIT, CSP_REPORT_RATE_WINDOW_SECONDS)
    except Exception:  # pragma: no cover - مخزن العدّاد ساقط: نسجّل بلا حد
        logging.getLogger("erp.csp").exception("تعذّر فحص حد تقارير CSP")
    rows = []
    for body in bodies[:CSP_REPORT_MAX_BODIES] if not over_limit else []:
        fields = _csp_report_fields(body)
        if fields is None:
            continue
        rows.append(CspReport(user_agent=user_agent, raw=_bounded_raw(body), **fields))
    if rows:
        try:
            CspReport.objects.bulk_create(rows)
            logging.getLogger("erp.csp").warning(
                "CSP violation report received: %s", rows[0].effective_directive or rows[0].violated_directive
            )
        except Exception:  # pragma: no cover - السجل لا يجوز أن يسقط الطلب
            logging.getLogger("erp.csp").exception("تعذّر تخزين تقرير CSP")
    return Response(status=status.HTTP_204_NO_CONTENT)
