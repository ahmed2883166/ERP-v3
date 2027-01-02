"""واجهات محرك الموديولات: الأنشطة، الموديولات المتاحة، التفعيل، القوائم.

ملاحظة: لا نضع permission_classes هنا — تُطبَّق الافتراضيات
(IsAuthenticated + ModulePermission). التفعيل والإيقاف يتطلبان
`modules:manage` (والعرض `modules:view`)، فوق حارسي النطاق والملكية.
"""

from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from audit.services import log_action
from core.entitlements import EntitlementError
from core.permissions import assert_company_wide_admin, assert_owner, company_from_request

from .models import ActivityType, Module
from .serializers import ActivityTypeSerializer, ModuleSerializer
from .services import (
    activate_activity,
    activate_module,
    deactivate_module,
    get_company_menus,
    is_module_active,
)


def _log_module_change(request, company, code, *, old_value, new_value, event):
    """سطر تدقيق لتفعيل/تعطيل موديول: يغيّر شاشات الشركة وقواعدها."""
    return log_action(
        user=request.user,
        company=company,
        action="update",
        resource_type="company_module",
        object_id=company.pk,
        label=code,
        details={
            "event": event,
            "module": code,
            "old_value": old_value,
            "new_value": new_value,
            "actor_id": request.user.pk,
            "actor_username": request.user.username,
        },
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
        return Response(ActivityTypeSerializer(ActivityType.objects.all(), many=True).data)


class AvailableModulesView(APIView):
    """كل الموديولات مع حالة تفعيلها للشركة: GET ?company=<id>"""

    module_permission_exempt = True

    def get(self, request):
        company = _resolve_company(request)
        modules = Module.objects.filter(is_available=True).order_by("is_core", "code")
        if company is not None:
            # الموديول المخصص لبلاد أخرى لا يُعرض لغيرها (والسيرفر يرفض
            # تفعيله أيضًا في ActivateModuleView).
            from core.country_features import module_supports_country

            from .registry import REGISTRY_BY_CODE

            modules = [
                module
                for module in modules
                if module_supports_country(company.country, REGISTRY_BY_CODE.get(module.code) or {})
            ]
        # سياق واحد للقائمة كلها: مجموعة المفعّل وأنشطة الشركة تُحسب مرة
        # واحدة بدل استعلامين لكل موديول (٩٠ استعلامًا ل٣٩ موديولًا).
        context = {"company": company}
        if company is not None:
            from core.activity_scope import company_activities

            from .models import CompanyModule

            context["active_module_ids"] = set(
                CompanyModule.objects.filter(company=company, is_active=True).values_list("module_id", flat=True)
            )
            context["activities"] = company_activities(company)
        data = ModuleSerializer(modules, many=True, context=context).data
        return Response(data)


class ActivateModuleView(APIView):
    required_permission = ("modules", "manage")
    # مسار تفعيل: نطاق الشركة (assert_company_wide_admin) + الملكية (assert_owner).
    owner_only = True

    def post(self, request):
        company = _resolve_company(request)
        code = (request.data.get("code") or "").strip()
        if company is None or not code:
            return Response(
                {"detail": "الشركة وكود الموديول مطلوبان."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        # تفعيل/تعطيل موديول يغيّر شاشات الشركة كلها وقواعدها المحاسبية،
        # فلا تكفيه modules:manage من فرع واحد.
        assert_company_wide_admin(request.user, company, action="تفعيل الموديولات")
        # وقرار ترخيص لا قرار تشغيل: مالك الشركة أو المشرف العام وحده.
        assert_owner(request.user, company, action="تفعيل الموديولات")
        was_active = is_module_active(company, code)
        try:
            activate_module(company, code)
        except EntitlementError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        _log_module_change(request, company, code, old_value=was_active, new_value=True, event="module_activated")
        return Response({"ok": True, "code": code, "is_active": True})


class DeactivateModuleView(APIView):
    required_permission = ("modules", "manage")
    owner_only = True

    def post(self, request):
        company = _resolve_company(request)
        code = (request.data.get("code") or "").strip()
        if company is None or not code:
            return Response(
                {"detail": "الشركة وكود الموديول مطلوبان."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        # تفعيل/تعطيل موديول يغيّر شاشات الشركة كلها وقواعدها المحاسبية،
        # فلا تكفيه modules:manage من فرع واحد.
        assert_company_wide_admin(request.user, company, action="تفعيل الموديولات")
        assert_owner(request.user, company, action="إيقاف الموديولات")
        was_active = is_module_active(company, code)
        try:
            deactivate_module(company, code)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        _log_module_change(request, company, code, old_value=was_active, new_value=False, event="module_deactivated")
        return Response({"ok": True, "code": code, "is_active": False})


class ActivateActivityView(APIView):
    """تفعيل نشاط كامل: POST {company, activity}"""

    required_permission = ("modules", "manage")
    owner_only = True

    def post(self, request):
        company = _resolve_company(request)
        activity = (request.data.get("activity") or "").strip()
        if company is None or not activity:
            return Response(
                {"detail": "الشركة والنشاط مطلوبان."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        assert_company_wide_admin(request.user, company, action="تفعيل الأنشطة")
        assert_owner(request.user, company, action="تفعيل الأنشطة")
        old_activities = list(company.activities or [])
        try:
            activate_activity(company, activity)
        except EntitlementError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        if activity not in (company.activities or []):
            company.activities = sorted(set(list(company.activities or []) + [activity]))
            company.save(update_fields=["activities"])
        log_action(
            user=request.user,
            company=company,
            action="update",
            resource_type="company_activity",
            object_id=company.pk,
            label=activity,
            details={
                "event": "activity_activated",
                "activity": activity,
                "old_value": old_activities,
                "new_value": list(company.activities or []),
                "actor_id": request.user.pk,
                "actor_username": request.user.username,
            },
        )
        return Response({"ok": True, "activity": activity})


class InactiveMenuPathsView(APIView):
    """GET /api/modules/inactive-menus/ — مسارات شاشات الموديولات غير المفعّلة.

    التوجيه فقط: الواجهة تحوّل الزائر لصفحة «النشاط غير مفعّل» بدل عرض شاشة
    فاضية يرد عليها الـAPI بـ403.
    """

    required_permission = ("core", "view")

    def get(self, request):
        from modules.services import get_inactive_menu_paths

        company = _resolve_company(request)
        if company is None:
            return Response([])
        return Response(get_inactive_menu_paths(company))


class MyMenusView(APIView):
    """قوائم التنقل للمستخدم من موديولات شركته المفعّلة: GET ?company=<id>

    L-015: القائمة تُصفّى على السيرفر بصلاحية الطالب — المستخدم لا يستلم
    أسماء شاشات لا يملك فتحها، ولا يُعتمد على الواجهة في الإخفاء.
    """

    required_permission = ("core", "view")

    def get(self, request):
        company = _resolve_company(request)
        if company is None:
            return Response([])
        return Response(get_company_menus(company, user=request.user))
