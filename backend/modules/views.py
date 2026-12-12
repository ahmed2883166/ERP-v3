"""واجهات محرك الموديولات: الأنشطة، الموديولات المتاحة، التفعيل، القوائم.

ملاحظة: لا نضع permission_classes هنا — تُطبَّق الافتراضيات
(IsAuthenticated + ModulePermission)، والتفعيل يتطلب ("core","manage").
"""

from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from core.permissions import assert_company_wide_admin, company_from_request

from .models import ActivityType, Module
from .serializers import ActivityTypeSerializer, ModuleSerializer
from .services import (
    activate_activity,
    activate_module,
    deactivate_module,
    get_company_menus,
)


def _resolve_company(request):
    """الشركة النشطة للطلب.

    كان هنا احتياطي يقرأ ?company=<id> من أي مستخدم مسجّل، فصار مستخدم
    شركةٍ يقرأ تفعيل موديولات شركةٍ أخرى عبر /modules/available/. الاحتياطي
    أُزيل: company_from_request تتعامل مع ?company= للمشرف العام وحده،
    وغيره يبقى على شركته (وإن لم تكن له شركة فلا شركة).
    """
    return company_from_request(request)


class ActivityListView(APIView):
    # قائمة الأنشطة مرجعية عامة (شاشة إنشاء الشركة قبل تسجيل الدخول) —
    # AllowAny لهذا الـ view وحده، وباقي الواجهات على الافتراضيات.
    permission_classes = [AllowAny]

    def get(self, request):
        from licensing.limits import allowed_activities

        queryset = ActivityType.objects.all()
        allowed = allowed_activities()
        if allowed is not None:
            # الترخيص هو من يحدد: لا يُعرض إلا ما يسمح به.
            queryset = queryset.filter(code__in=allowed)
        return Response(ActivityTypeSerializer(queryset, many=True).data)


class AvailableModulesView(APIView):
    """كل الموديولات مع حالة تفعيلها للشركة: GET ?company=<id>"""

    module_permission_exempt = True

    def get(self, request):
        company = _resolve_company(request)
        modules = Module.objects.filter(is_available=True).order_by("is_core", "code")
        data = ModuleSerializer(modules, many=True, context={"company": company}).data
        return Response(data)


class ActivateModuleView(APIView):
    required_permission = ("core", "manage")

    def post(self, request):
        company = _resolve_company(request)
        code = (request.data.get("code") or "").strip()
        if company is None or not code:
            return Response(
                {"detail": "الشركة وكود الموديول مطلوبان."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        # تفعيل/تعطيل موديول يغيّر شاشات الشركة كلها وقواعدها المحاسبية،
        # فلا يكفيه core:manage من فرع واحد.
        assert_company_wide_admin(request.user, company, action="تفعيل الموديولات")
        try:
            activate_module(company, code)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response({"ok": True, "code": code, "is_active": True})


class DeactivateModuleView(APIView):
    required_permission = ("core", "manage")

    def post(self, request):
        company = _resolve_company(request)
        code = (request.data.get("code") or "").strip()
        if company is None or not code:
            return Response(
                {"detail": "الشركة وكود الموديول مطلوبان."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        # تفعيل/تعطيل موديول يغيّر شاشات الشركة كلها وقواعدها المحاسبية،
        # فلا يكفيه core:manage من فرع واحد.
        assert_company_wide_admin(request.user, company, action="تفعيل الموديولات")
        try:
            deactivate_module(company, code)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response({"ok": True, "code": code, "is_active": False})


class ActivateActivityView(APIView):
    """تفعيل نشاط كامل: POST {company, activity}"""

    required_permission = ("core", "manage")

    def post(self, request):
        company = _resolve_company(request)
        activity = (request.data.get("activity") or "").strip()
        if company is None or not activity:
            return Response(
                {"detail": "الشركة والنشاط مطلوبان."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        assert_company_wide_admin(request.user, company, action="تفعيل الأنشطة")
        try:
            activate_activity(company, activity)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        if activity not in (company.activities or []):
            company.activities = sorted(set(list(company.activities or []) + [activity]))
            company.save(update_fields=["activities"])
        return Response({"ok": True, "activity": activity})


class MyMenusView(APIView):
    """قوائم التنقل للشركة من موديولاتها المفعّلة: GET ?company=<id>"""

    required_permission = ("core", "view")

    def get(self, request):
        company = _resolve_company(request)
        if company is None:
            return Response([])
        return Response(get_company_menus(company))
