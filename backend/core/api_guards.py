"""حراس واجهات API للبنود المرتبطة بالبلد.

إخفاء بند من القائمة ليس حماية: من يعرف المسار يصل إليه. هذا الملف يرفض
الطلب كله على السيرفر برسالة عربية واضحة (400) حين لا يكون البند من بنود
بلد الشركة، ويقرأ البند من ``core/country_features`` وحده.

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
from .country_features import CountryFeatureError, assert_feature_available


class CountryFeatureBlocked(APIException):
    """طلب على بند لا يخص بلد الشركة — 400 برسالة عربية.

    APIException لا ValidationError: الأولى تُصدر ``{"detail": "..."}``
    (نفس شكل بقية رسائل الواجهة)، والثانية تُصدر قائمة.
    """

    status_code = 400
    default_detail = "هذا البند غير متاح لبلد الشركة."
    default_code = "country_feature_blocked"


class ActivityBlocked(APIException):
    """طلب على شاشة نشاط غير مفعّل للشركة — 400 برسالة عربية."""

    status_code = 400
    default_detail = "هذه الشاشة تخص نشاطًا غير مفعّل للشركة."
    default_code = "activity_blocked"


def assert_company_activity(company, activity):
    """يرفع ActivityBlocked إن كان نشاط الشاشة غير مفعّل للشركة."""
    if company is None or not activity:
        return
    try:
        assert_activity_active(company, activity)
    except ActivityScopeError as exc:
        raise ActivityBlocked(str(exc)) from None


def activity_block(company, activity):
    """رد 400 جاهز أو None — للـAPIView التي لا تستخدم المزيج."""
    from rest_framework import status
    from rest_framework.response import Response

    if company is None or not activity:
        return None
    try:
        assert_activity_active(company, activity)
    except ActivityScopeError as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    return None


def assert_country_feature(company, feature_code):
    """يرفع CountryFeatureBlocked إن كان البند ليس من بنود بلد الشركة."""
    if company is None or not feature_code:
        return
    try:
        assert_feature_available(company.country, feature_code)
    except CountryFeatureError as exc:
        raise CountryFeatureBlocked(str(exc)) from None


def country_feature_block(company, feature_code):
    """رد 400 جاهز أو None — للـAPIView التي لا تستخدم المزيج."""
    from rest_framework import status
    from rest_framework.response import Response

    if company is None or not feature_code:
        return None
    try:
        assert_feature_available(company.country, feature_code)
    except CountryFeatureError as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    return None


class ActivityGateViewMixin:
    """يحمي ViewSet بشاشة نشاط: الوصول مرفوض إن لم يكن النشاط مفعّلًا."""

    required_activity = None

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        get_company = getattr(self, "get_company", None)
        company = get_company() if callable(get_company) else None
        assert_company_activity(company, getattr(self, "required_activity", None))


class CountryFeatureViewMixin:
    """يحمي كل أعمال ViewSet ببند واحد من جدول بنود البلد.

    الفحص بعد ``super().initial()`` أي بعد المصادقة والصلاحيات: الطلب
    غير المسجّل يبقى 401/403 كما هو، والمسجّل على بند ليس من بلده 400.
    """

    country_feature = None

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        get_company = getattr(self, "get_company", None)
        company = get_company() if callable(get_company) else None
        assert_country_feature(company, getattr(self, "country_feature", None))
