from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import (
    ServiceBillingCycleViewSet,
    ServiceContractViewSet,
    ServiceOrderViewSet,
    ServiceReportsView,
    ServiceWorkOrderMaterialViewSet,
    TechnicianLaborView,
)

router = DefaultRouter()
router.register("contracts", ServiceContractViewSet, basename="service-contract")
router.register("orders", ServiceOrderViewSet, basename="service-order")
router.register("materials", ServiceWorkOrderMaterialViewSet, basename="service-material")
router.register("billing-cycles", ServiceBillingCycleViewSet, basename="service-billing-cycle")

urlpatterns = [
    path("reports/", ServiceReportsView.as_view(), name="service-reports"),
    path("technician-labor/", TechnicianLaborView.as_view(), name="service-technician-labor"),
    path("", include(router.urls)),
]
