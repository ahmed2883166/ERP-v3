from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import (
    TaxCodeViewSet,
    VatFilingPenaltyPolicyView,
    WhtSettlementViewSet,
    VatReturnViewSet,
    WithholdingTaxRateViewSet,
    WithholdingTaxReportView,
)

router = DefaultRouter()
router.register("tax-codes", TaxCodeViewSet, basename="tax-code")
router.register("wht-rates", WithholdingTaxRateViewSet, basename="wht-rate")
router.register("vat-returns", VatReturnViewSet, basename="vat-return")
router.register("wht-settlements", WhtSettlementViewSet, basename="wht-settlement")

urlpatterns = [
    path("", include(router.urls)),
    path("wht-report/", WithholdingTaxReportView.as_view(), name="wht-report"),
    path(
        "vat-filing-penalty-policy/",
        VatFilingPenaltyPolicyView.as_view(),
        name="vat-filing-penalty-policy",
    ),
]
