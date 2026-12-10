from django.urls import include, path
from rest_framework.routers import DefaultRouter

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
    path("", include(router.urls)),
]
