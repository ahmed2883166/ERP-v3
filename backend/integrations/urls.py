from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import (
    AttendanceSettingsView,
    EInvoiceRecordViewSet,
    EInvoiceSubmissionViewSet,
    IntegrationSettingsView,
    RawPunchViewSet,
    ZakatReturnViewSet,
)

router = DefaultRouter()
router.register("einvoice-records", EInvoiceRecordViewSet, basename="einvoice-record")
router.register("einvoice-submissions", EInvoiceSubmissionViewSet, basename="einvoice-submission")
router.register("zakat-returns", ZakatReturnViewSet, basename="zakat-return")
router.register("punches", RawPunchViewSet, basename="raw-punch")

urlpatterns = [
    path("settings/", IntegrationSettingsView.as_view(), name="integration-settings"),
    path("attendance-settings/", AttendanceSettingsView.as_view(), name="attendance-settings"),
    path("", include(router.urls)),
]
