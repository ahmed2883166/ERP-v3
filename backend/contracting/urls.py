from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import (
    BOQItemViewSet,
    ContractViewSet,
    ProgressBillingViewSet,
    ProjectViewSet,
    SubcontractorViewSet,
)

router = DefaultRouter()
router.register("projects", ProjectViewSet, basename="project")
router.register("contracts", ContractViewSet, basename="contract")
router.register("boq-items", BOQItemViewSet, basename="boq-item")
router.register("subcontractors", SubcontractorViewSet, basename="subcontractor")
router.register("billings", ProgressBillingViewSet, basename="billing")

urlpatterns = [path("", include(router.urls))]
