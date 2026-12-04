from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import (
    AssetCategoryViewSet, AssetComponentViewSet, AssetDepreciationViewSet,
    AssetDisposalViewSet, AssetReplacementViewSet, AssetViewSet,
    DepreciationRunView, RegisterReportView,
)

router = DefaultRouter()
router.register("categories", AssetCategoryViewSet, basename="asset-category")
router.register("assets", AssetViewSet, basename="asset")
router.register("components", AssetComponentViewSet, basename="asset-component")
router.register("depreciations", AssetDepreciationViewSet,
                basename="asset-depreciation")
router.register("disposals", AssetDisposalViewSet, basename="asset-disposal")
router.register("replacements", AssetReplacementViewSet,
                basename="asset-replacement")

urlpatterns = [
    path("", include(router.urls)),
    path("depreciation-runs/", DepreciationRunView.as_view(),
         name="asset-depreciation-run"),
    path("reports/register/", RegisterReportView.as_view(),
         name="asset-register-report"),
]
