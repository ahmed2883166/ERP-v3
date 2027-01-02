from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .numbering_api import LastNumberedDateView
from .search import GlobalSearchView
from .views import (
    BranchViewSet,
    csp_report,
    CompanyViewSet,
    CurrencyViewSet,
    FiscalYearViewSet,
    PeriodViewSet,
    UserViewSet,
)

router = DefaultRouter()
router.register("companies", CompanyViewSet, basename="company")
router.register("branches", BranchViewSet, basename="branch")
router.register("users", UserViewSet, basename="user")
router.register("currencies", CurrencyViewSet, basename="currency")
router.register("fiscal-years", FiscalYearViewSet, basename="fiscal-year")
router.register("periods", PeriodViewSet, basename="period")

urlpatterns = [
    # تقارير CSP: يستقبلها المتصفح بلا مصادقة (Report-Only: تسجيل فقط).
    path("csp-report/", csp_report, name="csp-report"),
    # بحث عام (Ctrl+K) — قراءة فقط، الصلاحيات داخل العرض لكل نوع.
    path("global-search/", GlobalSearchView.as_view(), name="global-search"),
    # أقدم تاريخ مسموح للترحيل لكل نوع مستند — تنبيه الشاشة قبل الحفظ.
    path("last-numbered-date/", LastNumberedDateView.as_view(), name="last-numbered-date"),
    path("", include(router.urls)),
]
