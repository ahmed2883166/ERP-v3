from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import AppointmentViewSet, PatientViewSet, VisitViewSet

router = DefaultRouter()
router.register("patients", PatientViewSet)
router.register("appointments", AppointmentViewSet)
router.register("visits", VisitViewSet)

urlpatterns = [path("", include(router.urls))]
