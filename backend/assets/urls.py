from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import (
    AssetAdjustmentViewSet,
    AssetCategoryViewSet,
    AssetComponentViewSet,
    AssetCountViewSet,
    AssetDepreciationViewSet,
    AssetDisposalViewSet,
    AssetImpairmentReversalViewSet,
    AssetInsuranceClaimViewSet,
    AssetMovementViewSet,
    AssetPhysicalInventoryViewSet,
    AssetProductionViewSet,
    AssetReplacementViewSet,
    AssetViewSet,
    DepreciationRunView,
    RegisterReconciliationView,
    RegisterReportView,
)

router = DefaultRouter()
router.register("categories", AssetCategoryViewSet, basename="asset-category")
router.register("assets", AssetViewSet, basename="asset")
router.register("components", AssetComponentViewSet, basename="asset-component")
router.register("depreciations", AssetDepreciationViewSet, basename="asset-depreciation")
router.register("disposals", AssetDisposalViewSet, basename="asset-disposal")
router.register("replacements", AssetReplacementViewSet, basename="asset-replacement")
router.register("adjustments", AssetAdjustmentViewSet, basename="asset-adjustment")
router.register("impairment-reversals", AssetImpairmentReversalViewSet, basename="asset-impairment-reversal")
router.register("insurance-claims", AssetInsuranceClaimViewSet, basename="asset-insurance-claim")
router.register("productions", AssetProductionViewSet, basename="asset-production")
router.register("counts", AssetCountViewSet, basename="asset-count")
router.register("movements", AssetMovementViewSet, basename="asset-movement")
router.register("physical-inventories", AssetPhysicalInventoryViewSet, basename="asset-physical-inventory")

urlpatterns = [
    path("", include(router.urls)),
    path("depreciation-runs/", DepreciationRunView.as_view(), name="asset-depreciation-run"),
    path("reports/register/", RegisterReportView.as_view(), name="asset-register-report"),
    path(
        "reports/register/reconciliation/",
        RegisterReconciliationView.as_view(),
        name="asset-register-reconciliation",
    ),
]
