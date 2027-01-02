from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import (
    CustodyAdvanceRefundViewSet,
    CenterViewSet,
    CityViewSet,
    GovernorateViewSet,
    LocationTreeView,
    CommissionTypeViewSet,
    DriverCustodyViewSet,
    DriverViewSet,
    InsuranceReleaseViewSet,
    LogisticsReportsView,
    LogisticsUnbilledRevenueView,
    OwnerAdvanceViewSet,
    OwnerAgreementViewSet,
    OwnerProfileViewSet,
    OwnerClaimViewSet,
    OwnerSettlementViewSet,
    RoutePriceViewSet,
    ShipperProfileViewSet,
    ShipmentViewSet,
    TransportInvoiceAdjustmentItemViewSet,
    TransportInvoiceAdjustmentViewSet,
    TripExpenseViewSet,
    TripProfitabilityView,
    OwnersAgingView,
    ShipperCollectionsView,
    WaybillProfitView,
    TripViewSet,
    VehicleAlertsView,
    VehicleViewSet,
    WaybillExtraChargeViewSet,
    WaybillViewSet,
)

router = DefaultRouter()
router.register("cities", CityViewSet)
router.register("governorates", GovernorateViewSet)
router.register("centers", CenterViewSet)
router.register("vehicles", VehicleViewSet)
router.register("drivers", DriverViewSet)
router.register("shipments", ShipmentViewSet)
router.register("trips", TripViewSet)
router.register("trip-expenses", TripExpenseViewSet, basename="trip-expense")
router.register("shipper-profiles", ShipperProfileViewSet)
router.register("owner-profiles", OwnerProfileViewSet)
router.register("owner-agreements", OwnerAgreementViewSet)
router.register("commission-types", CommissionTypeViewSet)
router.register("route-prices", RoutePriceViewSet)
router.register("waybills", WaybillViewSet)
router.register("waybill-additions", WaybillExtraChargeViewSet)
router.register("extra-charges", WaybillExtraChargeViewSet, basename="extra-charge")
router.register("claims", OwnerClaimViewSet)
router.register("custody-advance-refunds", CustodyAdvanceRefundViewSet, basename="custody-advance-refund")
router.register("driver-custodies", DriverCustodyViewSet)
router.register("owner-advances", OwnerAdvanceViewSet)
router.register("owner-settlements", OwnerSettlementViewSet)
router.register("insurance-releases", InsuranceReleaseViewSet)
router.register("invoice-adjustment-items", TransportInvoiceAdjustmentItemViewSet, basename="invoice-adjustment-item")
router.register("invoice-adjustments", TransportInvoiceAdjustmentViewSet, basename="invoice-adjustment")

urlpatterns = [
    path("locations/tree/", LocationTreeView.as_view(), name="logistics-location-tree"),
    path("reports/", LogisticsReportsView.as_view()),
    path("reports/unbilled/", LogisticsUnbilledRevenueView.as_view(), name="logistics-unbilled"),
    path("reports/trip-profitability/", TripProfitabilityView.as_view(), name="logistics-trip-profitability"),
    path("reports/waybill-profit/", WaybillProfitView.as_view(), name="logistics-waybill-profit"),
    path("reports/owners-aging/", OwnersAgingView.as_view(), name="logistics-owners-aging"),
    path(
        "reports/shipper-collections/",
        ShipperCollectionsView.as_view(),
        name="logistics-shipper-collections",
    ),
    path("vehicle-alerts/", VehicleAlertsView.as_view(), name="logistics-vehicle-alerts"),
    path("", include(router.urls)),
]
