from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import AlertsView, DashboardAlertCardsView, DueBoardView, TaxFilingRecordViewSet, TaxFilingSettingViewSet

router = DefaultRouter()
router.register("tax-settings", TaxFilingSettingViewSet, basename="tax-filing-setting")
router.register("tax-filings", TaxFilingRecordViewSet, basename="tax-filing-record")

urlpatterns = [
    path("", include(router.urls)),
    path("list/", AlertsView.as_view(), name="alerts-list"),
    path("dashboard-cards/", DashboardAlertCardsView.as_view(), name="alerts-dashboard-cards"),
    path("dues/", DueBoardView.as_view(), name="alerts-dues"),
]
