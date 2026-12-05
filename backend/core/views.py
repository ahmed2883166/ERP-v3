"""واجهات النواة: المصادقة، الإعداد الأولي، وCRUD الشركات والفروع."""

from django.db import transaction
from rest_framework import status, viewsets
from rest_framework.authtoken.models import Token
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import Branch, Company, Currency, FiscalYear, Period, User
from .permissions import CompanyScopedMixin
from .serializers import (
    BranchSerializer,
    CompanySerializer,
    CurrencySerializer,
    FiscalYearSerializer,
    PeriodSerializer,
    UserCreateSerializer,
    UserSerializer,
)
from .services import create_company_with_setup


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def me(request):
    """بيانات المستخدم الحالي."""
    return Response(UserSerializer(request.user).data)


class SetupView(APIView):
    """معالج الإعداد الأولي: شركة + مدير + أنشطة → تفعيل الموديولات.

    POST /api/setup/
    {
      "company": {"name": "...", "tax_number": "", "phone": "", "email": "",
                  "address": "", "currency_code": "EGP"},
      "admin": {"username": "admin", "password": "********", "first_name": "أحمد"},
      "activities": ["retail"]
    }
    """

    permission_classes = [AllowAny]

    @transaction.atomic
    def post(self, request):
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

        company = create_company_with_setup(
            name=name,
            currency_code=company_data.get("currency_code") or "EGP",
            country=company_data.get("country") or "EG",
            tax_number=company_data.get("tax_number") or "",
            phone=company_data.get("phone") or "",
            email=company_data.get("email") or "",
            address=company_data.get("address") or "",
            activities=activities,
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
        assign_role(user, roles["admin"], company, branch)
        # بذرة الموارد البشرية للشركة: مجموعة قواعد افتراضية + عناصر المرتبات
        # القانونية (ضريبة/تأمينات) حسب بلد الشركة — قبل أي احتساب مرتبات.
        from hr.services import seed_company_hr_defaults

        seed_company_hr_defaults(company)
        token, _ = Token.objects.get_or_create(user=user)
        return Response(
            {
                "token": token.key,
                "company": CompanySerializer(company).data,
                "user": UserSerializer(user).data,
            },
            status=status.HTTP_201_CREATED,
        )


class CompanyViewSet(viewsets.ModelViewSet):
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


class UserViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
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

    def get_serializer_class(self):
        if self.action == "create":
            return UserCreateSerializer
        return UserSerializer

    @action(detail=False, methods=["post"], url_path="set-branch")
    def set_branch(self, request):
        """تعيين الفرع الافتراضي للمستخدم الحالي (يستخدمه مبدّل الفروع)."""
        branch_id = request.data.get("branch")
        if branch_id in (None, "", "all", 0, "0"):
            request.user.branch = None
            request.user.save(update_fields=["branch"])
            return Response({"branch": None})
        company = request.user.company
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        branch = company.branches.filter(pk=branch_id).first()
        if branch is None:
            return Response({"detail": "الفرع غير موجود في شركتك."}, status=status.HTTP_400_BAD_REQUEST)
        request.user.branch = branch
        request.user.save(update_fields=["branch"])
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
        user.set_password(password)
        user.save(update_fields=["password"])
        return Response({"detail": f"تم تعيين كلمة مرور مؤقتة للمستخدم {user.username}."})


class CurrencyViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = Currency.objects.all()
    serializer_class = CurrencySerializer
    permission_map = {"list": ("core", "view"), "retrieve": ("core", "view")}


class FiscalYearViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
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
        try:
            fy = reopen_fiscal_year(self.get_company(), fy, user=request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(FiscalYearSerializer(fy).data)


class PeriodViewSet(CompanyScopedMixin, viewsets.ReadOnlyModelViewSet):
    queryset = Period.objects.select_related("fiscal_year")
    permission_map = {"list": ("accounting", "view"), "retrieve": ("accounting", "view")}

    def get_queryset(self):
        qs = super().get_queryset()
        fy = self.request.query_params.get("fiscal_year")
        if fy:
            qs = qs.filter(fiscal_year_id=fy)
        return qs

    serializer_class = PeriodSerializer
