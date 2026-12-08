"""واجهات النواة: المصادقة، الإعداد الأولي، وCRUD الشركات والفروع."""

import hashlib
import ipaddress
import logging

from django.conf import settings
from django.core.cache import cache
from django.db import connection, transaction
from rest_framework import status, viewsets
from rest_framework.authtoken.models import Token
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import Branch, Company, Currency, FiscalYear, PasswordResetToken, Period, User
from .permissions import BranchScopedMixin, CompanyScopedMixin, can_view_all_branches
from .serializers import (
    BranchSerializer,
    CompanySerializer,
    CurrencySerializer,
    FiscalYearSerializer,
    PeriodSerializer,
    UserCreateSerializer,
    UserSerializer,
)
from audit.services import audit_changes, audit_snapshot, log_action

from .services import build_periods, create_company_with_setup

logger = logging.getLogger(__name__)

_BRANCH_AUDIT_FIELDS = ("company_id", "name", "address", "phone", "is_main")
_USER_AUDIT_FIELDS = (
    "username",
    "first_name",
    "last_name",
    "email",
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
        company=getattr(instance, "company", None),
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


def _rate_limited(key, limit, timeout=3600):
    """عداد حد معدل ذري قدر الإمكان (add/incr) — True عند التجاوز."""
    digest = hashlib.sha256(key.encode()).hexdigest()
    cache_key = f"rate-limit:{digest}"
    try:
        if cache.add(cache_key, 1, timeout=timeout):
            return False
        try:
            count = cache.incr(cache_key)
        except ValueError:
            cache.set(cache_key, 1, timeout=timeout)
            return False
        return count > limit
    except Exception:
        logger.exception("تعذّر فحص حد المعدل")
        return False


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def me(request):
    """بيانات المستخدم الحالي."""
    return Response(UserSerializer(request.user).data)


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
    if len(new_password) < 6:
        return Response({"detail": "كلمة المرور الجديدة 6 أحرف فأكثر."}, status=status.HTTP_400_BAD_REQUEST)
    if confirm_password is not None and confirm_password != new_password:
        return Response({"detail": "تأكيد كلمة المرور غير مطابق."}, status=status.HTTP_400_BAD_REQUEST)
    with transaction.atomic():
        user.set_password(new_password)
        user.save(update_fields=["password"])
        Token.objects.filter(user=user).delete()
        token = Token.objects.create(user=user)
        log_action(
            user=user,
            company=user.company,
            action="update",
            resource_type="user",
            object_id=user.pk,
            label=user.username,
            details={"event": "password_changed"},
        )
    return Response({"token": token.key, "user": UserSerializer(user).data})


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

    @transaction.atomic
    def post(self, request):
        # حد معدل لكل IP: الإعداد الأولي عملية نادرة، والمحاولات
        # المتكررة محاولة استيلاء أو إساءة.
        if _rate_limited(f"setup:{_client_ip(request)}", limit=10):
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
            if not username or len(password) < 6:
                return Response(
                    {"detail": "اسم المستخدم وكلمة مرور (6 أحرف فأكثر) مطلوبان."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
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

        # الأنشطة المسموحة فقط
        from modules.services import VALID_ACTIVITIES

        activities = [a for a in activities if a in VALID_ACTIVITIES]

        # فصل الأدوار مفعّل افتراضيًا: من أنشأ المستند لا يعتمده، فيلزم
        # مستخدم ثانٍ من اليوم الأول. يُختار صراحة في الإعداد حتى لا
        # يفاجأ المحاسب الوحيد عند أول اعتماد؛ إيقافه اختيار واعٍ.
        prevent_self_approval = company_data.get("prevent_self_approval", True)
        if not isinstance(prevent_self_approval, bool):
            return Response(
                {"detail": "إعداد منع اعتماد المنشئ لمستنده يجب أن يكون true أو false."},
                status=status.HTTP_400_BAD_REQUEST,
            )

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
        # بذرة الأدوار الافتراضية + إسناد دور المدير للمستخدم المنشئ
        from permissions.services import assign_role, seed_default_roles

        roles = seed_default_roles(company)
        assignment = assign_role(user, roles["admin"], company, branch)
        if branch is not None:
            log_action(
                user=user,
                company=company,
                action="create",
                resource_type="branch",
                object_id=branch.pk,
                label=branch.name,
                details={"snapshot": audit_snapshot(branch, _BRANCH_AUDIT_FIELDS), "event": "setup_main_branch"},
            )
        log_action(
            user=user,
            company=company,
            action="update" if existing_admin is not None else "create",
            resource_type="user",
            object_id=user.pk,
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
        token, _ = Token.objects.get_or_create(user=user)
        warnings = []
        if company.prevent_self_approval:
            warnings.append(
                "الشركة تمنع اعتماد من أنشأ المستند بنفسه — أنشئ مستخدمًا ثانيًا "
                "بصلاحية الاعتماد قبل أول اعتماد، أو أوقف «منع اعتماد المنشئ "
                "لمستنده» من صفحة الشركات والفروع إن كان المحاسب واحدًا."
            )
        return Response(
            {
                "token": token.key,
                "company": CompanySerializer(company).data,
                "user": UserSerializer(user).data,
                "warnings": warnings,
            },
            status=status.HTTP_201_CREATED,
        )


class CompanyViewSet(viewsets.ModelViewSet):
    pagination_class = None  # قائمة مرجعية صغيرة — بلا تصفح
    queryset = Company.objects.all()
    serializer_class = CompanySerializer
    permission_map = {
        "list": ("core", "view"),
        "retrieve": ("core", "view"),
        "create": ("core", "manage"),
        "update": ("core", "manage"),
        "partial_update": ("core", "manage"),
        "destroy": ("core", "manage"),
    }

    def get_queryset(self):
        user = self.request.user
        if user.is_superuser:
            return Company.objects.all()
        if user.company_id:
            return Company.objects.filter(pk=user.company_id)
        return Company.objects.none()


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
        "list": ("core", "view"),
        "retrieve": ("core", "view"),
        "create": ("core", "manage"),
        "update": ("core", "manage"),
        "partial_update": ("core", "manage"),
        "destroy": ("core", "manage"),
        "set_branch": ("core", "view"),
        "reset_password": ("core", "manage"),
    }

    def get_queryset(self):
        return self.apply_branch_filter(super().get_queryset())

    def get_serializer_class(self):
        if self.action == "create":
            return UserCreateSerializer
        return UserSerializer

    def perform_create(self, serializer):
        user = serializer.save(company=self.get_company())
        _log_admin_change(
            self.request,
            action="create",
            resource_type="user",
            instance=user,
            label=user.username,
            details={"snapshot": audit_snapshot(user, _USER_AUDIT_FIELDS)},
        )

    def perform_update(self, serializer):
        old = audit_snapshot(serializer.instance, _USER_AUDIT_FIELDS)
        user = serializer.save()
        _log_admin_change(
            self.request,
            action="update",
            resource_type="user",
            instance=user,
            label=user.username,
            details={"changes": audit_changes(old, audit_snapshot(user, _USER_AUDIT_FIELDS))},
        )

    def perform_destroy(self, instance):
        _log_admin_change(
            self.request,
            action="delete",
            resource_type="user",
            instance=instance,
            label=instance.username,
            details={"snapshot": audit_snapshot(instance, _USER_AUDIT_FIELDS)},
        )
        instance.delete()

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
        if (
            request.user.branch_id is not None
            and request.user.branch_id != branch.pk
            and not can_view_all_branches(request.user, company)
        ):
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
        password = (request.data.get("password") or "").strip()
        if len(password) < 6:
            return Response(
                {"detail": "كلمة المرور المؤقتة 6 أحرف فأكثر."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        with transaction.atomic():
            user.set_password(password)
            user.save(update_fields=["password"])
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
                details={"event": "password_reset_by_admin"},
            )
        return Response({"detail": f"تم تعيين كلمة مرور مؤقتة للمستخدم {user.username}."})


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
        "close": ("accounting", "post"),
        "reopen": ("accounting", "post"),
    }

    def perform_create(self, serializer):
        # السنة المنشأة عبر API تُبنى فتراتها الشهرية دائمًا (12 فترة
        # لسنة كاملة) — لا سنة بلا فترات كما كان الحفظ المباشر يفعل.
        with transaction.atomic():
            fy = serializer.save(company=self.get_company())
            build_periods(fy)

    @action(detail=True, methods=["get"])
    def preview_close(self, request, pk=None):
        """معاينة قيد الإقفال قبل تنفيذه (بلا ترحيل)."""
        from accounting.closing import preview_close

        fy = self.get_object()
        try:
            data = preview_close(self.get_company(), fy)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(data)

    @action(detail=True, methods=["post"])
    def close(self, request, pk=None):
        """إقفال السنة المالية: قيد إقفال + غلق السنة وفتراتها.

        يُعاد فحص الموانع هنا أيضًا (وليس في المعاينة فقط) — فإن وُجد
        مانع يُرفض الإقفال وتُعاد قائمة الموانع كاملة مع الرد.
        """
        from accounting.closing import close_fiscal_year, pre_close_check

        fy = self.get_object()
        try:
            fy, entry = close_fiscal_year(self.get_company(), fy, user=request.user)
        except ValueError as exc:
            return Response(
                {"detail": str(exc), "blockers": pre_close_check(self.get_company(), fy)},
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

        fy = self.get_object()
        period = None
        period_id = request.data.get("period") if hasattr(request, "data") else None
        if period_id:
            period = fy.periods.filter(pk=period_id).first()
            if period is None:
                return Response({"detail": "الفترة المطلوبة لا تنتمي إلى هذه السنة المالية."}, status=400)
        try:
            fy = reopen_fiscal_year(self.get_company(), fy, user=request.user, period=period)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(FiscalYearSerializer(fy).data)


class PeriodViewSet(CompanyScopedMixin, viewsets.ReadOnlyModelViewSet):
    pagination_class = None  # قائمة مرجعية صغيرة — بلا تصفح
    queryset = Period.objects.select_related("fiscal_year")
    permission_map = {"list": ("accounting", "view"), "retrieve": ("accounting", "view")}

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


# رد عام دائمًا حتى لا يُكشف وجود الحساب أو بريده.
_FORGOT_GENERIC = (
    "إذا كان الحساب موجودًا وله بريد إلكتروني مسجل، ستصلك رسالة لإعادة تعيين كلمة المرور. "
    "إن لم تصلك الرسالة، اطلب من مدير النظام إعادة تعيين كلمة المرور من صفحة المستخدمين."
)


@api_view(["POST"])
@permission_classes([AllowAny])
def forgot_password(request):
    """طلب رابط إعادة تعيين كلمة المرور بالبريد — رد عام دائمًا."""
    import hashlib
    import secrets
    from datetime import timedelta

    from django.conf import settings
    from django.db.models import Q
    from django.utils import timezone

    identifier = (request.data.get("identifier") or "").strip()
    # حد إساءة: 5 طلبات/ساعة لكل معرّف + IP عميل حقيقي (XFF من
    # بروكسي موثوق فقط)، والرد يبقى عامًا دائمًا.
    if _rate_limited(f"forgot-password:{identifier.lower()}|{_client_ip(request)}", limit=5):
        return Response({"detail": _FORGOT_GENERIC})
    if identifier:
        user = (
            User.objects.filter(Q(username__iexact=identifier) | Q(email__iexact=identifier), is_active=True)
            .exclude(email="")
            .select_related("company")
            .first()
        )
        smtp_unconfigured = (
            settings.EMAIL_BACKEND.endswith("smtp.EmailBackend")
            and not settings.EMAIL_HOST_USER
            and settings.EMAIL_HOST in ("", "localhost")
        )
        if user is not None and user.company_id and not smtp_unconfigured:
            raw_token = secrets.token_urlsafe(32)
            PasswordResetToken.objects.filter(user=user, used_at__isnull=True).update(used_at=timezone.now())
            PasswordResetToken.objects.create(
                user=user,
                token_hash=hashlib.sha256(raw_token.encode()).hexdigest(),
                expires_at=timezone.now() + timedelta(hours=1),
            )
            link = request.build_absolute_uri(f"/reset-password?token={raw_token}")
            from notifications.services import send_notification_email

            sent = send_notification_email(
                company=user.company,
                to=user.email,
                subject="إعادة تعيين كلمة مرور ERP-v3",
                body=(
                    f"مرحبًا {user.first_name or user.username}،\n\n"
                    "طلبت إعادة تعيين كلمة المرور. افتح الرابط التالي خلال ساعة واحدة:\n"
                    f"{link}\n\n"
                    "الرابط يعمل مرة واحدة فقط. إن لم تطلب ذلك، تجاهل هذه الرسالة."
                ),
                event="password_reset",
                related_type="user",
                related_id=user.pk,
            )
            if not sent:
                # لا ابتلاع صامت: الرد يبقى عامًا للمستخدم، والفشل
                # يُسجَّل للمدير (EmailLog يحمل التفاصيل أيضًا).
                logger.error(
                    "فشل إرسال بريد إعادة تعيين كلمة المرور للمستخدم %s (شركة %s)",
                    user.pk,
                    user.company_id,
                )
    return Response({"detail": _FORGOT_GENERIC})


@api_view(["POST"])
@permission_classes([AllowAny])
def reset_password(request):
    """تعيين كلمة مرور جديدة برمز البريد — أحادي الاستخدام ومنتهي الصلاحية."""
    import hashlib

    from django.utils import timezone

    raw_token = (request.data.get("token") or "").strip()
    new_password = request.data.get("new_password") or ""
    confirm_password = request.data.get("confirm_password")
    if len(new_password) < 6:
        return Response({"detail": "كلمة المرور الجديدة 6 أحرف فأكثر."}, status=status.HTTP_400_BAD_REQUEST)
    if confirm_password is not None and confirm_password != new_password:
        return Response({"detail": "تأكيد كلمة المرور غير مطابق."}, status=status.HTTP_400_BAD_REQUEST)
    token_hash = hashlib.sha256(raw_token.encode()).hexdigest() if raw_token else ""
    with transaction.atomic():
        # RISK-018: قفل صف الرمز داخل المعاملة — طلبان متزامنان بالرمز
        # نفسه يتسلسلان والثاني يرى used_at فيُرفض.
        reset = (
            PasswordResetToken.objects.select_for_update(of=("self",))
            .select_related("user")
            .filter(token_hash=token_hash, used_at__isnull=True, expires_at__gt=timezone.now())
            .first()
        )
        if reset is None:
            return Response(
                {"detail": "رابط إعادة التعيين غير صالح أو منتهي الصلاحية. اطلب رابطًا جديدًا أو راجع مدير النظام."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        user = reset.user
        user.set_password(new_password)
        user.save(update_fields=["password"])
        reset.used_at = timezone.now()
        reset.save(update_fields=["used_at"])
        PasswordResetToken.objects.filter(user=user, used_at__isnull=True).update(used_at=timezone.now())
        Token.objects.filter(user=user).delete()
        log_action(
            user=user,
            company=user.company,
            action="update",
            resource_type="user",
            object_id=user.pk,
            label=user.username,
            details={"event": "password_reset_by_email"},
        )
    return Response({"detail": "تم تعيين كلمة المرور الجديدة. سجّل دخولك بها الآن."})
