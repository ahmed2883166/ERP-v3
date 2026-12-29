from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import (
    AppointmentViewSet,
    ClaimsProvisionViewSet,
    DoctorViewSet,
    InsuranceClaimViewSet,
    InsuranceOpeningReceivableViewSet,
    LabOrderViewSet,
    MedicalInvoiceAdjustmentItemViewSet,
    MedicalInvoiceAdjustmentViewSet,
    MedicalPackageViewSet,
    MedicalSettingsView,
    PatientAdvanceViewSet,
    PatientPackageViewSet,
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
router.register(
    "insurance-opening-receivables", InsuranceOpeningReceivableViewSet, basename="medical-insurance-opening"
)
router.register("invoice-adjustment-items", MedicalInvoiceAdjustmentItemViewSet, basename="medical-adjustment-item")
router.register("invoice-adjustments", MedicalInvoiceAdjustmentViewSet, basename="medical-adjustment")
router.register("visit-payments", VisitPaymentViewSet)
router.register("insurance-claims", InsuranceClaimViewSet)
# بند ٥١ — الباقات والسلف ومخصص المطالبات والأطباء.
router.register("packages", MedicalPackageViewSet, basename="medical-package")
router.register("patient-packages", PatientPackageViewSet, basename="medical-patient-package")
router.register("patient-advances", PatientAdvanceViewSet, basename="medical-patient-advance")
router.register("claims-provisions", ClaimsProvisionViewSet, basename="medical-claims-provision")
router.register("doctors", DoctorViewSet, basename="medical-doctor")

urlpatterns = [
    path("settings/", MedicalSettingsView.as_view()),
    path("", include(router.urls)),
]
