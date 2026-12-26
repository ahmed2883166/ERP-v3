"""حراس واجهات API للبنود المرتبطة بالبلد.

إخفاء بند من القائمة ليس حماية: من يعرف المسار يصل إليه. هذا الملف يقرر
ردّ السيرفر، ويقرأ البند من ``core/country_features`` وحده.

السلوك المتفق عليه (قرار صاحب النظام):

  * ``list``: **لا خطأ أبدًا بسبب بلد الشركة** — القائمة تُفلتر فترجع
    فارغة (200). شاشة بتُفتح بلا بيانات أهون من شاشة بتفشل.
  * ``create``: 400 بالرسالة العربية (كتابة بند ليس من بنود بلد الشركة).
  * أي إجراء على كائن أو إجراء آخر (retrieve/update/destroy/أفعال مخصصة):
    403 بالرسالة العربية — الكائن موجود لكنه ليس من بلد الشركة.

الاستخدام في ViewSet:

    class ZakatReturnViewSet(CountryFeatureViewMixin, CompanyScopedMixin, viewsets.ModelViewSet):
        country_feature = "zakat"

والاستخدام في APIView بلا مزيج:
    error = country_feature_block(company, "withholding")
    if error is not None:
        return error
"""

from rest_framework.exceptions import APIException

from .activity_scope import ActivityScopeError, assert_activity_active
from .country_features import (
    country_feature_reason,
    is_feature_available,
)


class CountryFeatureBlocked(APIException):
    """كتابة على بند ليس من بنود بلد الشركة — 400 برسالة عربية."""

    status_code = 400
    default_detail = "هذا البند غير متاح لبلد الشركة."
    default_code = "country_feature_blocked"


class CountryFeatureForbidden(APIException):
    """كائن/إجراء على بند ليس من بنود بلد الشركة — 403 برسالة عربية."""

    status_code = 403
    default_detail = "هذا الكائن يخص بندًا ليس من بنود بلد الشركة."
    default_code = "country_feature_forbidden"


class ModuleInactive(APIException):
    """طلب على شاشة موديولها غير مفعّل للشركة — 403 برسالة عربية."""

    status_code = 403
    default_detail = "هذه الشاشة تخص موديولًا غير مفعّل للشركة."
    default_code = "module_inactive"


def module_inactive_reason(module_code):
    """رسالة رفض واحدة لتعطيل الموديول — مصدرها الوحيد هنا.

    الرسالة تقول السبب الحقيقي (الموديول معطّل) لا «ليس لديك صلاحية»،
    وإلا بحث المستخدم عن صلاحية لا تُصلح شيئًا.
    """
    from modules.models import Module

    module = Module.objects.filter(code=module_code).first()
    label = module.name_ar if module is not None else module_code
    return f"وحدة «{label}» غير مفعّلة لهذه الشركة — فعّلها من شاشة الوحدات."


def assert_screen_module_active(company, path=None, module_code=None):
    """يرفض شاشة موديولها غير مفعّل للشركة (403).

    الموديول المالك يُقرأ من مصدرين أحدهما معلن أصلًا في الشاشة:
      * ``module_code`` — نشاط الشاشة (``required_activity``)، وأكواد
        أنشطة النواة الخمسة تساوي أكواد موديولاتها (retail/logistics/…)،
        فكل تقرير نشاط — قديم أو جديد — داخل الحارس بلا سطر جديد.
      * مسار الشاشة — من بند قائمتها (``"module"`` في module_meta)،
        فيُخفى البند ويُرفض من التعريف الواحد نفسه.
    """
    if company is None:
        return
    from .activity_scope import screen_module_for_path

    module_code = module_code or screen_module_for_path(path)
    if not module_code:
        return
    from permissions.services import module_is_active_for_permissions

    if module_is_active_for_permissions(company, module_code):
        return
    raise ModuleInactive(module_inactive_reason(module_code))


class ActivityBlocked(APIException):
    """طلب على شاشة نشاط غير مفعّل للشركة — 400 برسالة عربية."""

    status_code = 400
    default_detail = "هذه الشاشة تخص نشاطًا غير مفعّل للشركة."
    default_code = "activity_blocked"


def assert_country_feature(company, feature_code):
    """يرفع CountryFeatureForbidden إن كان البند ليس من بنود بلد الشركة."""
    if company is None or not feature_code:
        return
    if not is_feature_available(company.country, feature_code):
        raise CountryFeatureForbidden(country_feature_reason(company.country, feature_code))


def assert_company_activity(company, activity):
    """يرفع ActivityBlocked إن كان نشاط الشاشة غير مفعّل للشركة."""
    if company is None or not activity:
        return
    try:
        assert_activity_active(company, activity)
    except ActivityScopeError as exc:
        raise ActivityBlocked(str(exc)) from None


def country_feature_block(company, feature_code):
    """رد 403 جاهز أو None — للـAPIView التي لا تستخدم المزيج."""
    from rest_framework import status
    from rest_framework.response import Response

    if company is None or not feature_code:
        return None
    if is_feature_available(company.country, feature_code):
        return None
    return Response(
        {"detail": country_feature_reason(company.country, feature_code)},
        status=status.HTTP_403_FORBIDDEN,
    )


class CountryFeatureViewMixin:
    """يحمي أعمال ViewSet ببند واحد من جدول بنود البلد.

    الفحص بعد ``super().initial()`` أي بعد المصادقة والصلاحيات: الطلب غير
    المسجّل يبقى 401/403 كما هو، ثم يُقرر رد البند بحسب الإجراء.
    """

    country_feature = None
    # تُضبط في initial: False = البند ليس من بنود بلد الشركة.
    _country_feature_allowed = True

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        feature_code = getattr(self, "country_feature", None)
        get_company = getattr(self, "get_company", None)
        company = get_company() if callable(get_company) else None
        self._country_feature_allowed = True
        if not feature_code or company is None:
            return
        if is_feature_available(company.country, feature_code):
            return
        self._country_feature_allowed = False
        action = getattr(self, "action", None)
        # القائمة لا تفشل أبدًا بسبب البلد: تُفلتر في get_queryset فترجع فارغة.
        if action == "list":
            return
        reason = country_feature_reason(company.country, feature_code)
        if action == "create":
            raise CountryFeatureBlocked(reason)
        raise CountryFeatureForbidden(reason)

    def get_queryset(self):
        queryset = super().get_queryset()
        if getattr(self, "_country_feature_allowed", True):
            return queryset
        return queryset.none()
