from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import (
    AttendanceSettingsView,
    ComplianceCheckView,
    ConnectionTestView,
    CsidRegistrationView,
    DevicePunchIngestView,
    DeviceTokenViewSet,
    IclockView,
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
router.register("device-tokens", DeviceTokenViewSet, basename="device-token")

urlpatterns = [
    path("settings/", IntegrationSettingsView.as_view(), name="integration-settings"),
    path("settings/register-csid/", CsidRegistrationView.as_view(), name="register-csid"),
    path("settings/compliance-check/", ComplianceCheckView.as_view(), name="compliance-check"),
    path("settings/test-connection/", ConnectionTestView.as_view(), name="test-connection"),
    path("attendance-settings/", AttendanceSettingsView.as_view(), name="attendance-settings"),
    # مسارات عامة للأجهزة: التوكن هو المصادقة الوحيدة، بلا جلسة مستخدم.
    path("device/punches/", DevicePunchIngestView.as_view(), name="device-punches"),
    path("iclock/cdata/", IclockView.as_view(), name="iclock-cdata"),
    path("", include(router.urls)),
]
