from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import (
    AppointmentViewSet,
    InsuranceClaimViewSet,
    LabOrderViewSet,
    PatientViewSet,
    PrescriptionLineViewSet,
    PrescriptionViewSet,
    VisitInvoiceViewSet,
    VisitPaymentViewSet,
    VisitViewSet,
)

router = DefaultRouter()
router.register("patients", PatientViewSet)
router.register("appointments", AppointmentViewSet)
router.register("visits", VisitViewSet)
router.register("prescriptions", PrescriptionViewSet)
router.register("prescription-lines", PrescriptionLineViewSet)
router.register("lab-orders", LabOrderViewSet)
router.register("visit-invoices", VisitInvoiceViewSet)
router.register("visit-payments", VisitPaymentViewSet)
router.register("insurance-claims", InsuranceClaimViewSet)

urlpatterns = [path("", include(router.urls))]
