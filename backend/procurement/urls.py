from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import (
    CustomerRefundViewSet,
    LandedCostViewSet,
    PurchaseRequisitionViewSet,
    PurchaseServiceAcceptanceViewSet,
    SupplierRefundViewSet,
)

router = DefaultRouter()
router.register("requisitions", PurchaseRequisitionViewSet)
router.register("landed-costs", LandedCostViewSet)
router.register("customer-refunds", CustomerRefundViewSet)
router.register("supplier-refunds", SupplierRefundViewSet)
router.register("service-acceptances", PurchaseServiceAcceptanceViewSet)

urlpatterns = [
    path("", include(router.urls)),
]
